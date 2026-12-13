# -*- coding: utf-8 -*-
"""P1-01 (GUI deep audit 2026-11-13): publish a generated case as one set.

Case generation writes its dictionaries into the live case directory, one
writer after another, and then prunes the stale files of an earlier
configuration. A failure (or a Cancel) part-way used to leave a MIXED case:
new ``constant/g`` beside an old ``system/controlDict``. The next Generate then
read the half-written files as manual edits, because the generation metadata
had never been stamped.

This module keeps the previous generated set aside before the first file is
written, and restores it -- bytes AND modification times, so the manual-edit
tracker sees no change -- when the write, the prune or anything before the
metadata publish fails or is cancelled. On success the files the writers left
are exactly the files the old code left; only the side copy is removed.

The generation scope is the part of the case the writers own: ``system/``,
``constant/`` (mesh files excluded, except every ``polyMesh/boundary`` the
Boundary writer rewrites) and the time directories the generated field files
name (``0/`` and the start time). Mesh files and processor directories are not
copied (they can be very large). They are only watched: if a step after the
writers -- createNonConformalCouples, a parallel initialisation -- changed
them, restoring the dictionaries alone would make a new mismatch, so the
previous set is NOT restored. Then the files on disk are recorded as the
generated baseline (state GENERATED_UNVALIDATED), so they are not reported as
manual edits either.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Dict, Iterable, Optional, Set, Tuple

logger = logging.getLogger(__name__)

BACKUP_DIR = Path('.foamflow') / 'generation_backup'
_SKIP_SUFFIXES = ('.swp', '.tmp', '~')


def _is_link(path: str) -> bool:
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    return bool(isjunction and isjunction(path))


def _is_number(name: str) -> bool:
    try:
        float(name)
    except ValueError:
        return False
    return True


def _stat_key(path: str) -> Optional[Tuple[int, int]]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


class GenerationSnapshot:
    """The previous generated set of one case, kept aside for a rollback."""

    def __init__(self, case_root: Path, times: Iterable[str] = (), include_mesh: bool = False):
        self.case_root = Path(case_root)
        self.times = sorted({'0', *[t for t in times if t]})
        self.include_mesh = include_mesh
        self.backup_root = self.case_root / BACKUP_DIR
        self.files: Dict[str, Tuple[int, int]] = {}     # rel -> (size, mtime_ns), copied aside
        self.dirs: Set[str] = set()                     # directories of the scope that existed
        self.watched: Dict[str, Optional[Tuple[int, int]]] = {}   # rel -> stat, not copied
        self.unreadable: Set[str] = set()               # could not be stat'ed: never touched
        self.taken = False

    # --- scope -------------------------------------------------------------
    def _scope_roots(self):
        yield 'system'
        yield 'constant'
        for t in self.times:
            yield t

    def _backed_up(self, rel_parts) -> bool:
        if 'polyMesh' not in rel_parts:
            return True
        if self.include_mesh:
            return True
        # polyMesh/boundary is a generated dictionary (Boundary writer).
        return rel_parts[-1] == 'boundary' and len(rel_parts) >= 2 and rel_parts[-2] == 'polyMesh'

    def _walk(self, top_rel: str):
        """Yield (rel_dir, [file names]) under case_root/top_rel; links are not entered."""
        top = self.case_root / top_rel
        if not top.is_dir() or _is_link(str(top)):
            return
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames[:] = [d for d in dirnames if not _is_link(os.path.join(dirpath, d))]
            rel_dir = Path(dirpath).relative_to(self.case_root).as_posix()
            yield rel_dir, filenames

    def _scope_files(self):
        """Yield (rel, backed_up) for every regular file of the generation scope."""
        for top in self._scope_roots():
            for rel_dir, names in self._walk(top):
                for name in names:
                    if name.endswith(_SKIP_SUFFIXES):
                        continue
                    full = os.path.join(self.case_root, rel_dir, name)
                    if _is_link(full) or not os.path.isfile(full):
                        continue
                    rel = f'{rel_dir}/{name}'
                    yield rel, self._backed_up(tuple(rel.split('/')))

    def _processor_files(self):
        for entry in sorted(self.case_root.glob('processor[0-9]*')):
            if not entry.is_dir() or _is_link(str(entry)):
                continue
            for sub in ('constant', *self.times):
                for rel_dir, names in self._walk(f'{entry.name}/{sub}'):
                    for name in names:
                        yield f'{rel_dir}/{name}'

    # --- take / restore ----------------------------------------------------
    def take(self) -> None:
        """Copy the scope aside. File work only: safe in a worker thread."""
        if self.backup_root.exists():
            # FA-A57-3: a backup left by a killed Generate is the only copy of the
            # previous set; keep it beside the new one instead of deleting it.
            kept = self.backup_root.with_name(self.backup_root.name + '_leftover')
            shutil.rmtree(kept, ignore_errors=True)
            try:
                os.replace(self.backup_root, kept)
            except OSError:
                shutil.rmtree(self.backup_root, ignore_errors=True)
        self.backup_root.mkdir(parents=True, exist_ok=True)
        for top in self._scope_roots():
            for rel_dir, _names in self._walk(top):
                self.dirs.add(rel_dir)
        for rel, backed_up in self._scope_files():
            src = self.case_root / rel
            key = _stat_key(str(src))
            if key is None:
                self.unreadable.add(rel)
                continue
            if not backed_up:
                self.watched[rel] = key
                continue
            dst = self.backup_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            self.files[rel] = key
        for rel in self._processor_files():
            self.watched[rel] = _stat_key(str(self.case_root / rel))
        self.taken = True

    def irreversible_changes(self):
        """Watched (not copied) files that changed since take(): mesh, processors."""
        changed = []
        current = {}
        for rel, backed_up in self._scope_files():
            if not backed_up:
                current[rel] = _stat_key(str(self.case_root / rel))
        for rel in self._processor_files():
            current[rel] = _stat_key(str(self.case_root / rel))
        for rel in set(current) | set(self.watched):
            if current.get(rel) != self.watched.get(rel):
                changed.append(rel)
        return sorted(changed)

    def restore(self) -> None:
        """Put the scope back as take() found it: bytes and modification times."""
        if not self.taken:
            return
        for rel, backed_up in list(self._scope_files()):
            if not backed_up:
                continue
            if rel not in self.files and rel not in self.unreadable:
                try:
                    (self.case_root / rel).unlink()
                except FileNotFoundError:
                    pass
        for rel, key in self.files.items():
            target = self.case_root / rel
            if _stat_key(str(target)) == key:
                continue
            source = self.backup_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            src_stat = os.stat(source)
            os.utime(target, ns=(src_stat.st_atime_ns, key[1]))
        # Directories the generation created, deepest first, when left empty.
        for top in self._scope_roots():
            created = [rel_dir for rel_dir, _ in self._walk(top) if rel_dir not in self.dirs]
            for rel_dir in sorted(created, key=lambda r: r.count('/'), reverse=True):
                try:
                    (self.case_root / rel_dir).rmdir()
                except OSError:
                    pass

    def discard(self) -> None:
        if self.backup_root.exists():
            shutil.rmtree(self.backup_root, ignore_errors=True)
        try:
            self.backup_root.parent.rmdir()     # .foamflow, only when nothing else is in it
        except OSError:
            pass


class GenerationPublish:
    """One canonical generation: files and metadata are published together.

    ``open`` registers the generation before ``setupCase``; the case writer
    (``publishGeneratedFiles``) takes the snapshot into it just before the first
    file is written. ``commit`` follows the metadata save. ``aclose`` (in a
    ``finally``) restores the previous set unless the generation committed.
    """

    _active: Optional['GenerationPublish'] = None
    _guard = threading.Lock()

    def __init__(self, case_root: Path):
        self.case_root = Path(case_root)
        self.snapshot: Optional[GenerationSnapshot] = None
        self.committed = False

    @classmethod
    def open(cls, case_root) -> Optional['GenerationPublish']:
        if not case_root:
            return None
        with cls._guard:
            cls._active = cls(case_root); cls.lastRollbackFailure = None  # noqa: E702 FA-A64-3
            return cls._active

    @classmethod
    def active_for(cls, case_root) -> Optional['GenerationPublish']:
        active = cls._active
        if active is None or active.committed or not case_root:
            return None
        try:
            same = os.path.normcase(os.path.abspath(active.case_root)) == \
                os.path.normcase(os.path.abspath(case_root))
        except (TypeError, ValueError):
            return None
        return active if same else None

    @classmethod
    def commit(cls, metadata=None) -> None:
        """Mark the generation published. With ``metadata``, first check that the
        saved metadata on disk is the one just stamped (save_metadata only logs
        its own failure); if not, raise so the previous set is restored."""
        active = cls._active
        if active is None:
            return
        if metadata is not None and active.snapshot is not None:   # files were written
            from foamflow.services.workflow_state_service import WorkflowStateService
            saved = WorkflowStateService.load_metadata()
            if saved.get('base_config_hash') != metadata.get('base_config_hash'):
                raise RuntimeError('The generation metadata could not be saved; '
                                   'the previous case files are restored.')
        active.committed = True
        if active.snapshot is not None:
            active.snapshot.discard()

    @classmethod
    async def aclose(cls) -> None:
        import asyncio
        with cls._guard:
            active, cls._active = cls._active, None
        if active is None or active.committed or active.snapshot is None:
            return
        await asyncio.to_thread(active.rollback)

    def rollback(self) -> None:
        snapshot = self.snapshot
        if snapshot is None:
            return
        try:
            changed = snapshot.irreversible_changes()
            if changed:
                logger.error(
                    'P1-01: generation failed after a step changed mesh or processor files '
                    '(%s); the previous generated set cannot be restored without a mismatch, '
                    'so the files on disk are kept and recorded as generated.',
                    ', '.join(changed[:5]) + (' ...' if len(changed) > 5 else ''))
                _recordFilesOnDiskAsGenerated(self.case_root)
            else:
                snapshot.restore()
                logger.info('P1-01: generation failed; the previous generated set is restored.')
        except Exception:
            logger.exception('P1-01: the previous generated set could not be restored; '
                             'its copy is kept in %s', snapshot.backup_root)
            type(self).lastRollbackFailure = str(snapshot.backup_root); return  # noqa: E702 FA-A64-3
        snapshot.discard()


def _recordFilesOnDiskAsGenerated(case_root: Path) -> None:
    """The GUI wrote these files; do not let the next check call them manual edits."""
    from foamflow.services.manual_edit_tracker import ManualEditTracker
    from foamflow.services.workflow_state_service import (
        CanonicalConfigState, ParallelWorkspaceState, WorkflowStateService)
    metadata = WorkflowStateService.load_metadata()
    ManualEditTracker.store_baseline(metadata, ManualEditTracker.capture_baseline(case_root))
    metadata["base_config_hash"] = WorkflowStateService.compute_base_config_hash(case_root)
    metadata["canonical_config_state"] = CanonicalConfigState.GENERATED_UNVALIDATED.value
    metadata["parallel_workspace_state"] = ParallelWorkspaceState.PARALLEL_NEEDS_REFRESH.value
    WorkflowStateService.save_metadata(metadata)


def _generatedTimes(files) -> Set[str]:
    times = set()
    for f in files:
        header = getattr(f, '_header', None)
        if not isinstance(header, dict):
            continue
        first = Path(str(header.get('location', ''))).parts[:1]
        if first and _is_number(first[0]):
            times.add(first[0])
    return times


def _needsMeshCopy(files) -> bool:
    # A mesh sequence (RawMeshSet) copies whole polyMesh directories.
    return any(type(f).__name__ == 'RawMeshSet' for f in files)


def publishGeneratedFiles(generator, prune) -> None:
    """CaseGenerator._generateFiles: write every file, prune, as one staged set.

    Runs in the generation worker thread. On a write or prune error the previous
    set is restored and the error re-raised; on a Cancel it is restored and the
    caller raises CanceledException as before.
    """
    from foamflow.openfoam.file_system import FileSystem

    case_root = FileSystem.caseRoot()
    files = list(generator._files)
    outer = GenerationPublish.active_for(case_root)
    snapshot = None
    if case_root:
        snapshot = GenerationSnapshot(case_root, _generatedTimes(files), _needsMeshCopy(files))
        if outer is not None and outer.snapshot is not None:
            snapshot = outer.snapshot      # a retry inside one generation keeps the first copy
        else:
            snapshot.take()
            if outer is not None:
                outer.snapshot = snapshot

    def _rollback():
        if snapshot is None:
            return
        if outer is not None:
            outer.rollback()
            outer.snapshot = None
        else:
            restorer = GenerationPublish(case_root)
            restorer.snapshot = snapshot
            restorer.rollback()

    try:
        for file in files:
            if generator._canceled:
                break
            file.build().write()
        if not generator._canceled:
            prune()
    except BaseException:
        _rollback()
        raise
    if generator._canceled:
        _rollback()
        return
    if outer is None and snapshot is not None:
        snapshot.discard()


# FA-A64-3: the backup place of a failed rollback, for the generation status.
GenerationPublish.lastRollbackFailure = None
