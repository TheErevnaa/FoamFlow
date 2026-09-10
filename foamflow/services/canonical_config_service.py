# -*- coding: utf-8 -*-
import logging
import zipfile
from pathlib import Path
from typing import List

from foamflow.openfoam.case_generator import CaseGenerator
from foamflow.openfoam.file_system import FileSystem
from foamflow.coredb.project import Project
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
            from foamflow.openfoam.generation_report import GenerationReport
            generation_report = GenerationReport.begin()
            generator = CaseGenerator()
            await generator.setupCase()
            
            # Compute hashes
            gui_hash = WorkflowStateService.compute_gui_state_hash()
            mesh_hash = WorkflowStateService.compute_mesh_hash()
            base_hash = WorkflowStateService.compute_base_config_hash()
            
            # Capture baseline files for manual edit tracking
            # (file-tree hashing in a worker thread to keep the UI responsive)
            import asyncio
            from foamflow.services.manual_edit_tracker import ManualEditTracker
            baseline_files = await asyncio.to_thread(ManualEditTracker.capture_baseline)
            
            # Update signature metadata
            metadata["gui_state_hash"] = gui_hash
            metadata["mesh_hash"] = mesh_hash
            metadata["base_config_hash"] = base_hash
            metadata["manual_edit_baseline_files"] = baseline_files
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
            
            # Backup baseline copy on disk for change/diff detection
            ManualEditTracker.backup_baseline()
            
            WorkflowStateService.write_state_trace()
            
            return CanonicalConfigResult(
                True, base_config_hash=base_hash,
                warnings=generation_report.warnings)
        except Exception as e:
            import traceback
            traceback.print_exc()
            logger.error(f"Failed to generate config: {e}", exc_info=True)
            return CanonicalConfigResult(False, errors=str(e))
        finally:
            if lock_acquired:
                WorkflowStateService.release_lock()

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
