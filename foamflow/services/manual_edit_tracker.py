# -*- coding: utf-8 -*-
import hashlib
import logging
import os
import shutil
import threading
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, List, Dict, Optional

from foamflow.openfoam.file_system import FileSystem
from foamflow.services.workflow_state_service import WorkflowStateService, CanonicalConfigState, ParallelWorkspaceState

logger = logging.getLogger(__name__)

# Manual-edit baseline format. Version 1 (no version key) stored
# {relative_path: sha256}; version 2 stores {relative_path: {size, mtime_ns, sha256}}.
BASELINE_VERSION = 2
HASH_CHUNK_BYTES = 1024 * 1024
# Files above this size, and all mesh files, are tracked by size + mtime only.
LARGE_FILE_BYTES = 64 * 1024 * 1024
# A small file modified this close to the capture keeps no mtime in the baseline,
# so a same-size edit within the filesystem clock granularity is still hashed.
RACY_WINDOW_NS = 2_000_000_000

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

    def to_dict(self) -> dict:
        """FF-0272: the result as plain data (workflow.detect_manual_edits answers this)."""
        return {"changed": bool(self.changed), "files": [str(f) for f in self.files],
                "classified": [{"path": str(item.path), "classification": item.classification.value}
                               for item in self.classified],
                "invalidates_parallel": self.invalidates_parallel, "summary": self.summary}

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
    def is_mesh_path(relative_path: str) -> bool:
        """True for mesh files (constant/polyMesh/**, constant/<region>/polyMesh/**).

        The GUI does not write these as dictionaries. They are still tracked,
        because a changed mesh invalidates the decomposition (classify_path ->
        INVALIDATING), but by size + mtime only: never read, never backed up.
        """
        return "polyMesh" in Path(str(relative_path).replace("\\", "/")).parts

    @staticmethod
    def hash_file(path) -> str:
        """SHA-256 of a file, read in 1 MiB chunks (never the whole file at once)."""
        hasher = hashlib.sha256()
        with open(path, "rb") as file_obj:
            while True:
                chunk = file_obj.read(HASH_CHUNK_BYTES)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest()

    @staticmethod
    def _content_tracked(rel: str, size: int) -> bool:
        return not ManualEditTracker.is_mesh_path(rel) and size <= LARGE_FILE_BYTES

    @staticmethod
    def _iter_candidates(root: Path):
        """Yield (relative_path, path, stat) for every tracked case file; never opens one."""
        for sub in ("system", "constant", "0"):
            d = root / sub
            if not d.is_dir():
                continue
            for f in d.rglob("*"):
                # is_file() itself raises on a path Windows cannot stat — a WSL
                # symlink/reparse point left in the case dir raises
                # OSError [WinError 1920] "The file cannot be accessed by the
                # system" (test_59 system/blockMeshDict.caseBlocks). That once
                # aborted config generation, so the per-file step is defensive.
                try:
                    if not f.is_file():
                        continue
                    if f.name.endswith((".swp", ".tmp", "~")) or f.name in ("stdout.log", "stderr.log"):
                        continue
                    st = f.stat()
                except OSError:
                    logger.debug("Skipping unstattable manual-edit candidate %s", f, exc_info=True)
                    continue
                yield f.relative_to(root).as_posix(), f, st

    @staticmethod
    def _entry(rel: str, path: Path, st, now_ns: int) -> Dict[str, Any]:
        """Baseline entry: size + mtime_ns, plus a content hash for small dictionaries."""
        entry = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": None}
        if ManualEditTracker._content_tracked(rel, st.st_size):
            entry["sha256"] = ManualEditTracker.hash_file(path)
            if now_ns - st.st_mtime_ns < RACY_WINDOW_NS:
                entry["mtime_ns"] = None
        return entry

    @staticmethod
    def capture_baseline(root: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
        """Captures the base files as relative_path -> {size, mtime_ns, sha256}.

        Mesh files and files over LARGE_FILE_BYTES carry size + mtime only. Pure
        file work on the given path (no CoreDB, no Qt): safe in a worker thread.
        """
        if root is None:
            root = FileSystem.caseRoot()
        if not root:
            return {}
        root = Path(root)
        now_ns = time.time_ns()
        files = {}
        for rel, f, st in ManualEditTracker._iter_candidates(root):
            try:
                files[rel] = ManualEditTracker._entry(rel, f, st, now_ns)
            except Exception:
                logger.debug("Could not hash manual-edit candidate %s", f, exc_info=True)
        return files

    @staticmethod
    def store_baseline(metadata: Dict[str, Any], baseline: Dict[str, Dict[str, Any]]) -> None:
        metadata["manual_edit_baseline_files"] = baseline
        metadata["manual_edit_baseline_version"] = BASELINE_VERSION

    @staticmethod
    def _is_current_format(metadata: Dict[str, Any], saved: Dict[str, Any]) -> bool:
        if metadata.get("manual_edit_baseline_version") == BASELINE_VERSION:
            return True
        # A capture_baseline() result stored without the version key is still
        # recognisable by its entry shape.
        return all(isinstance(value, dict) for value in saved.values())

    @staticmethod
    def _migrate_baseline(root: Path, saved: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """Convert an old {rel: sha256} baseline to the current format, once.

        Small dictionaries are compared by content hash, exactly as before: a file
        that still matches gets its current size + mtime; one that differs keeps
        the old hash and no stat, so it is still reported as an edit. Mesh and
        large files cannot be verified without reading them: they adopt their
        current size + mtime and are not reported.
        """
        now_ns = time.time_ns()
        migrated = {}
        for rel, old in saved.items():
            if isinstance(old, dict):
                migrated[rel] = old
                continue
            unverified = {"size": None, "mtime_ns": None, "sha256": old}
            path = root / rel
            try:
                st = path.stat()
                if not ManualEditTracker._content_tracked(rel, st.st_size):
                    migrated[rel] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": None}
                    continue
                current = ManualEditTracker._entry(rel, path, st, now_ns)
            except OSError:
                logger.debug("Could not read %s during baseline migration", path, exc_info=True)
                migrated[rel] = unverified
                continue
            migrated[rel] = current if current["sha256"] == old else unverified
        return migrated

    @staticmethod
    def _changed_paths(root: Path, saved: Dict[str, Dict[str, Any]]) -> List[str]:
        """Paths added, deleted or modified since the baseline.

        Size + mtime first; a small file whose stat differs is hashed (chunked)
        and compared, so a touched-but-unchanged file is not an edit. Mesh and
        large files are compared by size + mtime only and are never opened.
        """
        changed = []
        seen = set()
        for rel, path, st in ManualEditTracker._iter_candidates(root):
            seen.add(rel)
            base = saved.get(rel)
            if base is None:
                changed.append(rel)
                continue
            base_mtime = base.get("mtime_ns")
            if base_mtime is not None and base_mtime == st.st_mtime_ns \
                    and base.get("size") == st.st_size:
                continue
            base_hash = base.get("sha256")
            if base_hash is None or not ManualEditTracker._content_tracked(rel, st.st_size):
                changed.append(rel)
                continue
            try:
                if ManualEditTracker.hash_file(path) != base_hash:
                    changed.append(rel)
            except OSError:
                logger.debug("Could not hash manual-edit candidate %s", path, exc_info=True)
                changed.append(rel)
        changed.extend(rel for rel in saved if rel not in seen)
        return sorted(set(path.replace("\\", "/") for path in changed))

    _trace_owed = False

    @staticmethod
    def flush_owed_trace() -> None:
        """Write the state trace a worker-thread detect_changes() deferred.

        The trace snapshot reads CoreDB, so it must run on the GUI thread.
        """
        if ManualEditTracker._trace_owed:
            ManualEditTracker._trace_owed = False
            WorkflowStateService.write_state_trace()

    @staticmethod
    def detect_changes(root: Optional[Path] = None) -> ManualEditResult:
        """Compares the current disk state against the saved baseline in metadata.

        File work only on the case path. When called off the main thread the
        state trace (which reads CoreDB) is deferred to flush_owed_trace().
        """
        if root is None:
            root = FileSystem.caseRoot()
        metadata = WorkflowStateService.load_metadata()
        saved_files = metadata.get("manual_edit_baseline_files", {})
        if not saved_files or not root:
            return ManualEditResult(False)
        root = Path(root)

        if not ManualEditTracker._is_current_format(metadata, saved_files):
            saved_files = ManualEditTracker._migrate_baseline(root, saved_files)
            ManualEditTracker.store_baseline(metadata, saved_files)
            WorkflowStateService.save_metadata(metadata)
            logger.info("Upgraded the manual-edit baseline to version %d.", BASELINE_VERSION)

        changed = ManualEditTracker._changed_paths(root, saved_files)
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
            if threading.current_thread() is threading.main_thread():
                ManualEditTracker._trace_owed = False
                WorkflowStateService.write_state_trace()
            else:
                ManualEditTracker._trace_owed = True
            return ManualEditResult(True, [item.path for item in user_edits], user_edits)

        return ManualEditResult(False, classified=classified)

    @staticmethod
    def backup_baseline(root: Optional[Path] = None):
        """Creates a backup copy of baseline config files under .foamflow/approved_config/baseline/.

        The backup only feeds write_diff(), so mesh files and files over
        LARGE_FILE_BYTES are not copied. File work only: safe in a worker thread.
        """
        if root is None:
            root = FileSystem.caseRoot()
        if not root:
            return
        root = Path(root)
        backup_dir = root / ".foamflow" / "approved_config" / "baseline"
        if backup_dir.is_dir():
            shutil.rmtree(backup_dir)
        backup_dir.mkdir(parents=True, exist_ok=True)
        for rel, src, st in ManualEditTracker._iter_candidates(root):
            if not ManualEditTracker._content_tracked(rel, st.st_size):
                continue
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
        root = Path(root)
        if not ManualEditTracker._is_current_format(metadata, saved_files):
            saved_files = ManualEditTracker._migrate_baseline(root, saved_files)
        changed_files = set(ManualEditTracker._changed_paths(root, saved_files))

        patches_dir = root / ".foamflow" / "approved_config" / "patches"
        if patches_dir.is_dir():
            shutil.rmtree(patches_dir)
        patches_dir.mkdir(parents=True, exist_ok=True)
        
        baseline_dir = root / ".foamflow" / "approved_config" / "baseline"
        
        import difflib
        for rel in saved_files:
            file_path = root / rel
            baseline_file = baseline_dir / rel

            if rel in changed_files:
                # Mesh and large files have no backup copy and are not text
                # dictionaries: no line diff for them.
                try:
                    if ManualEditTracker.is_mesh_path(rel) or (
                            file_path.is_file() and file_path.stat().st_size > LARGE_FILE_BYTES):
                        continue
                except OSError:
                    logger.debug("Could not stat %s for the patch", file_path, exc_info=True)
                    continue
                try:
                    # FF-0910: keyed on the case-relative path, so 0/fluid/T and 0/solid/T keep their own patch
                    patch_file = patches_dir / f"{rel}.patch"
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
        
        ManualEditTracker.store_baseline(metadata, new_baseline)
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
        root = FileSystem.caseRoot()
        if root and not ManualEditTracker._is_current_format(metadata, baseline):
            baseline = ManualEditTracker._migrate_baseline(Path(root), baseline)
        current = ManualEditTracker.capture_baseline(root)
        managed_paths = set()
        for path in set(baseline) | set(current):
            if ManualEditTracker.classify_path(path) == EditClassification.MANAGED:
                managed_paths.add(path)
        for path in managed_paths:
            if path in current:
                baseline[path] = current[path]
            else:
                baseline.pop(path, None)
        ManualEditTracker.store_baseline(metadata, baseline)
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
                subprocess.run(['xdg-open', str(root)], **no_window_kwargs())

    @staticmethod
    async def open_wsl_terminal():
        root = FileSystem.caseRoot()
        if root:
            from foamflow_core.run import openTerminal
            await openTerminal(root)

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
