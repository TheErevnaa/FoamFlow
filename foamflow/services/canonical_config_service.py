# -*- coding: utf-8 -*-
import asyncio
import logging
import os
import zipfile
from pathlib import Path
from typing import List

from foamflow.openfoam.case_generator import CaseGenerator, isGenerationRefusal
from foamflow.openfoam.file_system import FileSystem
from foamflow.coredb.project import Project
from foamflow.core_utils.atomic_io import ensure_free_space
from foamflow.services.workflow_state_service import WorkflowStateService, CanonicalConfigState, ParallelWorkspaceState

logger = logging.getLogger(__name__)

class CanonicalConfigResult:
    def __init__(self, success: bool, base_config_hash: str = "", errors: str = "",
                 warnings=None):
        self.success = success
        self.base_config_hash = base_config_hash
        self.errors = errors
        self.warnings = list(warnings or [])

class CanonicalConfigService:
    @staticmethod
    def list_generated_files() -> List[Path]:
        try:
            generator = CaseGenerator()
            return generator.get_generated_file_paths()
        except Exception as e:
            logger.error(f"Failed to list generated files: {e}")
            return []

    @staticmethod
    async def generate_from_gui_state(force: bool = False) -> CanonicalConfigResult:
        """Writes the canonical base case configuration to system/, constant/, and 0/."""
        metadata = WorkflowStateService.load_metadata()
        cc_state = WorkflowStateService.get_canonical_config_state()
        if not force and cc_state in (CanonicalConfigState.MANUAL_EDIT_DETECTED, CanonicalConfigState.MANUAL_EDIT_APPROVED):
            return CanonicalConfigResult(False, errors="REGEN_WARNING: GUI regeneration will overwrite approved external manual edits.")

        lock_acquired = False
        await WorkflowStateService.acquire_lock("generate_config")
        lock_acquired = True
        try:
            # STB-19: refuse before the first case file is written, so a full
            # drive cannot leave a half-written case behind.
            await CanonicalConfigService._ensure_space_for_generate(FileSystem.caseRoot())
            from foamflow.openfoam.generation_report import GenerationReport, raise_if_dropped; from foamflow.openfoam.generation_publish import GenerationPublish
            generation_report = GenerationReport.begin()
            generator = CaseGenerator(); GenerationPublish.open(FileSystem.caseRoot())  # P1-01: the writer keeps the previous set aside
            await generator.setupCase()
            await CanonicalConfigService._pre_launch_lint(generation_report)
            raise_if_dropped(generation_report)  # FA-A56-12: a writer dropped content
            # Compute hashes. The GUI-state hash reads CoreDB and stays on the GUI
            # thread; the file-tree passes get the case path and run in a worker.
            import asyncio
            from foamflow.services.manual_edit_tracker import ManualEditTracker
            case_root = FileSystem.caseRoot()
            gui_hash = WorkflowStateService.compute_gui_state_hash()
            mesh_hash = WorkflowStateService.compute_mesh_hash()
            base_hash = await asyncio.to_thread(
                WorkflowStateService.compute_base_config_hash, case_root)
            # Capture baseline files for manual edit tracking
            baseline_files = await asyncio.to_thread(ManualEditTracker.capture_baseline, case_root)
            # Update signature metadata
            metadata["gui_state_hash"] = gui_hash
            metadata["mesh_hash"] = mesh_hash
            metadata["base_config_hash"] = base_hash
            ManualEditTracker.store_baseline(metadata, baseline_files)
            metadata["canonical_config_state"] = CanonicalConfigState.GENERATED_UNVALIDATED.value
            # Stamp the hashing scheme so future algorithm changes re-baseline
            # silently instead of being reported as manual edits (C-6).
            from foamflow.services.workflow_state_service import HASH_ALGO, SIGNATURE_VERSION
            metadata["hash_algo"] = HASH_ALGO
            metadata["signature_version"] = SIGNATURE_VERSION
            
            try:
                metadata["parallel_workspace_state"] = (
                    ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH.value
                    if Project.instance().np > 1
                    else ParallelWorkspaceState.PARALLEL_OFF.value
                )
            except Exception:
                metadata["parallel_workspace_state"] = ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH.value
            
            WorkflowStateService.save_metadata(metadata)
            GenerationPublish.commit(metadata)  # P1-01: files and generation metadata are now published together
            # Backup baseline copy on disk for change/diff detection
            await asyncio.to_thread(ManualEditTracker.backup_baseline, case_root)
            
            WorkflowStateService.write_state_trace()
            
            return CanonicalConfigResult(
                True, base_config_hash=base_hash,
                warnings=generation_report.warnings)
        except Exception as e:
            (logger.warning(f"Generation refused: {e}") if type(e).__name__ == 'GenerationRefused' else logger.error(f"Failed to generate config: {e}", exc_info=not isGenerationRefusal(e)))  # SP-012 (S3): a refusal is its text, a fault keeps its traceback; T8-S5 P-RF1: case_generator.GenerationRefused is a refusal, not a fault
            return CanonicalConfigResult(False, errors=str(e))
        finally:
            # P1-01: unless committed above, restore the previous generated set.
            from foamflow.openfoam.generation_publish import GenerationPublish; await GenerationPublish.aclose()
            if lock_acquired:
                WorkflowStateService.release_lock()

    # STB-19: margin for the newly written dictionaries, logs and metadata.
    GENERATE_SPACE_MARGIN = 256 * 1024 * 1024
    # Files the baseline backup skips (manual_edit_tracker.LARGE_FILE_BYTES).
    BACKUP_FILE_LIMIT = 64 * 1024 * 1024

    @staticmethod
    def _generated_files_size(case_root: Path) -> int:
        """Bytes in system/, constant/ (without polyMesh) and 0/: the files
        generation rewrites and then backs up. The mesh is never walked."""
        total = 0
        for sub in ("system", "constant", "0"):
            for dirpath, dirnames, filenames in os.walk(case_root / sub):
                dirnames[:] = [d for d in dirnames if d != "polyMesh"]
                for name in filenames:
                    try:
                        size = os.stat(os.path.join(dirpath, name)).st_size
                    except OSError:
                        continue
                    if size <= CanonicalConfigService.BACKUP_FILE_LIMIT:
                        total += size
        return total

    @staticmethod
    async def _ensure_space_for_generate(case_root) -> None:
        """Raise InsufficientDiskSpaceError when the case drive cannot take a
        fresh write of the case files plus their baseline backup."""
        if not case_root:
            return
        case_root = Path(case_root)
        size = await asyncio.to_thread(CanonicalConfigService._generated_files_size, case_root)
        needed = CanonicalConfigService.GENERATE_SPACE_MARGIN + 2 * size
        ensure_free_space(case_root, needed, 'write the case files')

    @staticmethod
    def hash_base_config() -> str:
        return WorkflowStateService.compute_base_config_hash()

    @staticmethod
    def snapshot_base_config() -> Path:
        """Zips the canonical serial case and returns the path to the zip."""
        root = FileSystem.caseRoot()
        if not root:
            raise RuntimeError("No case root found.")
            
        zip_dir = root.parent / "workflow_certification" / "generated_case"
        zip_dir.mkdir(parents=True, exist_ok=True)
        zip_path = zip_dir / "canonical_case_snapshot.zip"
        
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for sub in ("system", "constant", "0"):
                d = root / sub
                if not d.is_dir():
                    continue
                for f in d.rglob("*"):
                    if "polyMesh" in f.parts:
                        continue
                    if f.is_file():
                        if f.name.endswith((".swp", ".tmp", "~")):
                            continue
                        zipf.write(f, f.relative_to(root))
        return zip_path

    @staticmethod
    async def _pre_launch_lint(report) -> None:
        """FF-0127: run the pre-launch lint on the case setupCase just wrote.

        This is its only product caller, and it sits between generation and
        launch because the lint reads the generated dictionaries.  A finding is
        published as a generation WARNING rather than refusing the case: over
        the runtime case builders the never-run lint flagged 5 of 27, and its
        manifest check demands a system/<region>/controlDict that v13
        multi-region cases do not have, so refusing would block every CHT case.
        """
        from foamflow.openfoam.backend import get_backend, OpenFoamBackend
        if get_backend() != OpenFoamBackend.OPENFOAM_V13:
            return
        from foamflow.openfoam.v13.case_spec import CaseSpec
        from foamflow.openfoam.validation import pre_launch_lint as lint
        try:
            spec = CaseSpec.from_db()
            findings = await lint.pre_launch_lint(spec, FileSystem.caseRoot())
        except Exception as e:
            logger.warning("Pre-launch check could not run", exc_info=True)
            findings = [f"the check could not run: {e}"]
        for finding in findings:
            report.warn(f"Pre-launch check: {finding}")
