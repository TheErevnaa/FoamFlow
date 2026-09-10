# -*- coding: utf-8 -*-
import hashlib
import logging
import os
import shutil
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import List, Dict, Optional

from foamflow.openfoam.file_system import FileSystem
from foamflow.services.workflow_state_service import WorkflowStateService, CanonicalConfigState, ParallelWorkspaceState

logger = logging.getLogger(__name__)

class EditClassification(Enum):
    SHARED_DICT = "SHARED_DICT"
    INVALIDATING = "INVALIDATING"
    MANAGED = "MANAGED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class ClassifiedEdit:
    path: str
    classification: EditClassification


class ManualEditResult:
    def __init__(self, changed: bool, files: List[str] = None,
                 classified: List[ClassifiedEdit] = None):
        self.changed = changed
        self.files = files or []
        self.classified = classified or []

    @property
    def invalidates_parallel(self) -> bool:
        return any(item.classification in (
            EditClassification.INVALIDATING, EditClassification.UNKNOWN)
                   for item in self.classified)

    @property
    def summary(self) -> str:
        if not self.classified:
            return "No manual edits"
        groups = {}
        for item in self.classified:
            groups.setdefault(item.classification.value, []).append(item.path)
        return "; ".join(f"{name}: {', '.join(paths)}" for name, paths in groups.items())

class ManualEditTracker:
    _MANAGED_NAMES = {"decomposeParDict", "topoSetDict"}
    _SHARED_SYSTEM_NAMES = {"controlDict", "fvSchemes", "fvSolution", "fvOptions"}

    @staticmethod
    def classify_path(relative_path: str) -> EditClassification:
        rel = Path(str(relative_path).replace("\\", "/")).as_posix().lstrip("./")
        parts = tuple(part for part in rel.split("/") if part)
        if not parts:
            return EditClassification.UNKNOWN
        if parts[0].startswith("processor"):
            return EditClassification.UNKNOWN
        if parts[-1] in ManualEditTracker._MANAGED_NAMES and parts[0] == "system":
            return EditClassification.MANAGED
        if "polyMesh" in parts or parts[0] == "0":
            return EditClassification.INVALIDATING
        if parts[0] == "system" and parts[-1] in ManualEditTracker._SHARED_SYSTEM_NAMES:
            return EditClassification.SHARED_DICT
        if parts[0] == "constant" and "polyMesh" not in parts:
            return EditClassification.SHARED_DICT
        return EditClassification.UNKNOWN

    @staticmethod
    def capture_baseline() -> Dict[str, str]:
        """Captures the current state of base files as a mapping of relative_path -> file_hash."""
        root = FileSystem.caseRoot()
        if not root:
            return {}
        
        files_hash = {}
        for sub in ("system", "constant", "0"):
            d = root / sub
            if not d.is_dir():
                continue
            for f in d.rglob("*"):
                # is_file() itself raises on a path Windows cannot stat — a WSL
                # symlink/reparse point left in the case dir raises
                # OSError [WinError 1920] "The file cannot be accessed by the
                # system" (test_59 system/blockMeshDict.caseBlocks). That escaped
                # the hashing try/except below and aborted config generation, so
                # the whole per-file step has to be defensive.
                try:
                    if not f.is_file():
                        continue
                    if f.name.endswith((".swp", ".tmp", "~")) or f.name in ("stdout.log", "stderr.log"):
                        continue
                    rel = f.relative_to(root).as_posix()
                    with open(f, "rb") as file_obj:
                        h = hashlib.sha256(file_obj.read()).hexdigest()
                    files_hash[rel] = h
                except OSError:
                    logger.debug("Skipping unstattable manual-edit candidate %s", f, exc_info=True)
                except Exception:
                    logger.debug("Could not hash manual-edit candidate %s", f, exc_info=True)
        return files_hash

    @staticmethod
    def detect_changes() -> ManualEditResult:
        """Compares the current disk state against the saved base_config_hash mapping in metadata."""
        metadata = WorkflowStateService.load_metadata()
        saved_files = metadata.get("manual_edit_baseline_files", {})
        if not saved_files:
            return ManualEditResult(False)

        current_files = ManualEditTracker.capture_baseline()
        changed = []
        
        # Check for modified or deleted files
        for rel, h in saved_files.items():
            if rel not in current_files:
                changed.append(rel)
            elif current_files[rel] != h:
                changed.append(rel)
                
        # Check for added files
        for rel in current_files:
            if rel not in saved_files:
                changed.append(rel)

        changed = sorted(set(path.replace("\\", "/") for path in changed))
        classified = [ClassifiedEdit(path, ManualEditTracker.classify_path(path))
                      for path in changed]
        user_edits = [item for item in classified
                      if item.classification != EditClassification.MANAGED]
        if user_edits:
            metadata["canonical_config_state"] = CanonicalConfigState.MANUAL_EDIT_DETECTED.value
            metadata["manual_edit_files"] = [item.path for item in user_edits]
            metadata["manual_edit_classification"] = {
                item.path: item.classification.value for item in user_edits}
            if any(item.classification in (
                    EditClassification.INVALIDATING, EditClassification.UNKNOWN)
                   for item in user_edits):
                metadata["parallel_workspace_state"] = ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH.value
            WorkflowStateService.save_metadata(metadata)
            WorkflowStateService.write_state_trace()
            return ManualEditResult(True, [item.path for item in user_edits], user_edits)
            
        return ManualEditResult(False, classified=classified)

    @staticmethod
    def backup_baseline():
        """Creates a backup copy of baseline config files under .foamflow/approved_config/baseline/."""
        root = FileSystem.caseRoot()
        if not root:
            return
        backup_dir = root / ".foamflow" / "approved_config" / "baseline"
        if backup_dir.is_dir():
            shutil.rmtree(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        for rel in ManualEditTracker.capture_baseline():
            src = root / rel
            dest = backup_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)

    @staticmethod
    def write_diff() -> Optional[Path]:
        """Generates real unified diff patches and writes them under case/.foamflow/approved_config/patches/."""
        root = FileSystem.caseRoot()
        if not root:
            return None
            
        metadata = WorkflowStateService.load_metadata()
        saved_files = metadata.get("manual_edit_baseline_files", {})
        current_files = ManualEditTracker.capture_baseline()
        
        patches_dir = root / ".foamflow" / "approved_config" / "patches"
        if patches_dir.is_dir():
            shutil.rmtree(patches_dir)
        patches_dir.mkdir(parents=True, exist_ok=True)
        
        baseline_dir = root / ".foamflow" / "approved_config" / "baseline"
        
        import difflib
        for rel, h in saved_files.items():
            file_path = root / rel
            baseline_file = baseline_dir / rel
            
            if rel not in current_files or current_files[rel] != h:
                try:
                    patch_file = patches_dir / f"{Path(rel).name}.patch"
                    patch_file.parent.mkdir(parents=True, exist_ok=True)
                    
                    baseline_lines = []
                    if baseline_file.is_file():
                        with open(baseline_file, "r", encoding="utf-8", errors="ignore") as bf:
                            baseline_lines = bf.readlines()
                            
                    current_lines = []
                    if file_path.is_file():
                        with open(file_path, "r", encoding="utf-8", errors="ignore") as cf:
                            current_lines = cf.readlines()
                            
                    diff = difflib.unified_diff(
                        baseline_lines,
                        current_lines,
                        fromfile=f"baseline/{rel}",
                        tofile=f"current/{rel}"
                    )
                    
                    diff_str = "".join(diff)
                    if diff_str:
                        with open(patch_file, "w", encoding="utf-8") as pf:
                            pf.write(diff_str)
                except Exception as e:
                    logger.error(f"Failed to write patch for {rel}: {e}")
        return patches_dir

    @staticmethod
    def approve() -> bool:
        """Approves manual edits, promoting the current state to approved state."""
        metadata = WorkflowStateService.load_metadata()
        cc_state = WorkflowStateService.get_canonical_config_state()
        if cc_state != CanonicalConfigState.MANUAL_EDIT_DETECTED:
            return False

        detected = ManualEditTracker.detect_changes()
        if any(item.classification in (
                EditClassification.INVALIDATING, EditClassification.UNKNOWN)
               for item in detected.classified):
            return False
        ManualEditTracker.write_diff()

        new_baseline = ManualEditTracker.capture_baseline()
        current_base_hash = WorkflowStateService.compute_base_config_hash()
        
        metadata["manual_edit_baseline_files"] = new_baseline
        metadata["base_config_hash"] = current_base_hash
        metadata["approved_config_hash"] = current_base_hash
        metadata["canonical_config_state"] = CanonicalConfigState.APPROVED.value
        metadata["manual_edit_classification"] = {
            item.path: item.classification.value for item in detected.classified}
        
        WorkflowStateService.save_metadata(metadata)
        
        # Update baseline backup copy
        ManualEditTracker.backup_baseline()
        
        WorkflowStateService.write_state_trace()
        return True

    @staticmethod
    def commit_managed_baseline() -> None:
        """Accept service-authored managed dictionaries after refresh commit."""
        metadata = WorkflowStateService.load_metadata()
        baseline = dict(metadata.get("manual_edit_baseline_files", {}))
        current = ManualEditTracker.capture_baseline()
        managed_paths = set()
        for path in set(baseline) | set(current):
            if ManualEditTracker.classify_path(path) == EditClassification.MANAGED:
                managed_paths.add(path)
        for path in managed_paths:
            if path in current:
                baseline[path] = current[path]
            else:
                baseline.pop(path, None)
        metadata["manual_edit_baseline_files"] = baseline
        WorkflowStateService.save_metadata(metadata)

    @staticmethod
    def reject() -> bool:
        """Rejects manual edits, marking the config state as INVALID."""
        metadata = WorkflowStateService.load_metadata()
        metadata["canonical_config_state"] = CanonicalConfigState.INVALID.value
        WorkflowStateService.save_metadata(metadata)
        WorkflowStateService.write_state_trace()
        return True

    @staticmethod
    def open_base_config_folder():
        root = FileSystem.caseRoot()
        if root:
            if os.name == 'nt':
                os.startfile(root)
            else:
                import subprocess
                subprocess.run(['xdg-open', str(root)])

    @staticmethod
    async def open_wsl_terminal():
        root = FileSystem.caseRoot()
        if root:
            from foamflow_core.run import openTerminal
            await openTerminal(root)
