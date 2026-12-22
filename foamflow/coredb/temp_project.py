#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Temporary (never saved) projects in the system temp folder (STB-13).

A temp project folder is created by FoamFlow as ``foamflow_<random>.foamflow``
in the system temp folder. While a FoamFlow process uses one it writes a marker
file (pid, time) and holds a lock file inside the folder. After a crash the
folder stays behind, mesh and all; ``scanTempProjects`` finds such folders and
``removeStaleTempProjects`` deletes the stale ones.

Deleting user data is the risk here, so a folder is removed only when all of
these hold:
- its name has the app's prefix and suffix and it is a real folder (not a link);
- it holds local.cfg (it is a FoamFlow project);
- its lock file and its project lock can both be taken (no running FoamFlow
  uses it);
- nothing in it changed for STALE_AFTER_DAYS;
- it holds no recovery copy of unsaved changes and no interrupted save.
Links and junctions inside it are unlinked, never followed.
"""

import json
import logging
import os
import stat
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from filelock import FileLock, Timeout

import yaml

from foamflow.core_utils.atomic_io import atomic_write_text, safe_load_yaml_text
from foamflow.coredb.app_settings import AppSettings
from foamflow.coredb.filedb import FileDB

logger = logging.getLogger(__name__)

TEMP_PREFIX = 'foamflow_'
TEMP_SUFFIX = '.foamflow'
MARKER_NAME = '.foamflow_temp_project'
LOCK_NAME = '.foamflow_temp_project.lock'
STALE_AFTER_DAYS = 7

# Never copied when a temp project is saved to its real location.
TEMP_ONLY_NAMES = frozenset({MARKER_NAME, LOCK_NAME})

_REPARSE_POINT = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)


def tempRoot() -> Path:
    return Path(tempfile.gettempdir())


def createTempProjectDirectory() -> Path:
    return Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, suffix=TEMP_SUFFIX))


def claim(directory: Path) -> FileLock:
    """Mark *directory* as a temp project used by this process and hold its
    lock. Release the returned lock when the project closes."""
    directory = Path(directory)
    lock = FileLock(directory / LOCK_NAME)
    lock.acquire(timeout=0)
    try:
        atomic_write_text(directory / MARKER_NAME,
                          json.dumps({'pid': os.getpid(), 'created': time.time()}))
    except OSError:
        logger.warning('Could not write the temp project marker in %s', directory, exc_info=True)
    return lock


def _isLink(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & _REPARSE_POINT)


def _hasAppName(name: str) -> bool:
    return (name.startswith(TEMP_PREFIX) and name.endswith(TEMP_SUFFIX)
            and len(name) > len(TEMP_PREFIX) + len(TEMP_SUFFIX))


@dataclass
class TempScan:
    stale: list = field(default_factory=list)         # folders safe to remove
    recoverable: list = field(default_factory=list)   # (folder, recovery candidate), newest first
    kept: list = field(default_factory=list)          # (folder, reason)


def _projectUuid(directory: Path):
    """case_uuid from local.cfg, or None. Never rewrites the file."""
    try:
        settings = safe_load_yaml_text((directory / 'local.cfg').read_text(encoding='utf-8'))
    except (OSError, yaml.YAMLError, UnicodeDecodeError, ValueError):
        logger.debug('Could not read %s', directory / 'local.cfg', exc_info=True)
        return None
    if isinstance(settings, dict):
        return settings.get('case_uuid')
    return None


def _takeLocks(directory: Path):
    """Take the folder lock and the project lock without waiting. Returns the
    held locks, or None when any of them is held by someone else."""
    held = []
    try:
        lock = FileLock(directory / LOCK_NAME)
        lock.acquire(timeout=0)
        held.append(lock)

        uuid_ = _projectUuid(directory)
        casesPath = AppSettings.casesPath()
        if uuid_ and casesPath is not None and (casesPath / str(uuid_)).is_dir():
            projectLock = FileLock(casesPath / str(uuid_) / 'case.lock')
            projectLock.acquire(timeout=0)
            held.append(projectLock)
        return held
    except (Timeout, OSError):
        _release(held)
        return None


def _release(locks):
    for lock in reversed(locks or []):
        try:
            lock.release()
        except OSError:
            logger.debug('Could not release %s', lock.lock_file, exc_info=True)


def _newestMtime(directory: Path) -> float:
    """Newest mtime of the folder's entries. The folder's own mtime and the
    lock file are left out: taking the lock creates and removes that file."""
    newest = 0.0
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name == LOCK_NAME:
                continue
            try:
                newest = max(newest, entry.stat(follow_symlinks=False).st_mtime)
            except OSError:
                continue
    return newest


def scanTempProjects(root: Path = None, staleAfterDays: float = STALE_AFTER_DAYS, now=None) -> TempScan:
    """Sort the app's temp project folders in *root* (the system temp folder by
    default) into stale, recoverable and kept. Reads only; meant for a worker
    thread."""
    root = Path(root) if root is not None else tempRoot()
    now = time.time() if now is None else now
    result = TempScan()
    try:
        names = [n for n in os.listdir(root) if _hasAppName(n)]
    except OSError:
        logger.warning('Could not list %s', root, exc_info=True)
        return result

    for name in names:
        directory = root / name
        try:
            st = os.lstat(directory)
            if _isLink(st) or not stat.S_ISDIR(st.st_mode):
                result.kept.append((directory, 'not a real folder'))
                continue
            if not (directory / 'local.cfg').is_file():
                result.kept.append((directory, 'not a FoamFlow project'))
                continue

            locks = _takeLocks(directory)
            if locks is None:
                result.kept.append((directory, 'in use'))
                continue
            try:
                recovery = FileDB.newerRecoveryCopy(directory)
                if recovery is not None:
                    result.recoverable.append((directory, recovery))
                    continue
                if FileDB.findRecoveryCandidates(directory):
                    result.kept.append((directory, 'has an interrupted save'))
                    continue
                if now - _newestMtime(directory) < staleAfterDays * 86400:
                    result.kept.append((directory, 'recent'))
                    continue
                result.stale.append(directory)
            finally:
                _release(locks)
        except OSError:
            logger.warning('Could not inspect %s; it is kept', directory, exc_info=True)
            result.kept.append((directory, 'unreadable'))

    result.recoverable.sort(key=lambda item: item[1].mtime, reverse=True)
    return result


def _removeTree(directory: Path, skip=frozenset()) -> int:
    """Delete the contents of *directory* without following links. Returns
    the bytes freed. Entries that cannot be removed are logged and left."""
    freed = 0
    with os.scandir(directory) as entries:
        children = list(entries)
    for entry in children:
        if entry.name in skip:
            continue
        path = entry.path
        try:
            st = os.lstat(path)
            if _isLink(st):
                # A symlink or junction: remove the link itself, never descend.
                if stat.S_ISDIR(st.st_mode) or getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_DIRECTORY:
                    os.rmdir(path)
                else:
                    os.unlink(path)
            elif stat.S_ISDIR(st.st_mode):
                freed += _removeTree(Path(path))
                os.rmdir(path)
            else:
                if not st.st_mode & stat.S_IWRITE:
                    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
                os.unlink(path)
                freed += st.st_size
        except OSError:
            logger.warning('Could not remove %s', path, exc_info=True)
    return freed


def removeTempProject(directory: Path, staleAfterDays: float = STALE_AFTER_DAYS, now=None) -> int:
    """Remove one stale temp project folder, checking it again under its locks.
    Returns the bytes freed (0 when it was kept)."""
    directory = Path(directory)
    now = time.time() if now is None else now
    try:
        st = os.lstat(directory)
    except OSError:
        return 0
    if _isLink(st) or not stat.S_ISDIR(st.st_mode) or not _hasAppName(directory.name):
        return 0
    if not (directory / 'local.cfg').is_file():
        return 0

    locks = _takeLocks(directory)
    if locks is None:
        return 0
    try:
        if FileDB.newerRecoveryCopy(directory) is not None or FileDB.findRecoveryCandidates(directory):
            return 0
        if now - _newestMtime(directory) < staleAfterDays * 86400:
            return 0
        freed = _removeTree(directory, skip={LOCK_NAME})
    finally:
        _release(locks)

    try:
        (directory / LOCK_NAME).unlink(missing_ok=True)
        os.rmdir(directory)
    except OSError:
        logger.warning('Could not remove the folder %s', directory, exc_info=True)
    return freed


def removeStaleTempProjects(folders, staleAfterDays: float = STALE_AFTER_DAYS) -> int:
    """Remove the given stale folders; log each one and the bytes freed."""
    total = 0
    for directory in folders:
        freed = removeTempProject(directory, staleAfterDays)
        if not Path(directory).exists():
            logger.info('Removed the stale temp project %s (%.1f MB)', directory, freed / 1e6)
        total += freed
    if folders:
        logger.info('Temp project sweep: %d folder(s) checked, %.1f MB freed', len(folders), total / 1e6)
    return total


# --------------------------------------------------------------------------- #
# RG-24 (R11.26): a discarded temp project whose folder is still in use.
#
# Opening a project removes the unsaved one before it. A file of it can stay
# open for a moment (a reader thread, the virus scanner), Windows then refuses
# the delete, and because local.cfg was already gone the stale sweep never
# recognised the rest again. local.cfg is now removed last, and a folder that
# could not be removed is tried again in the background.
# --------------------------------------------------------------------------- #
RETRY_AFTER_SECONDS = (2, 10, 60, 300)


def removeDiscarded(directory: Path) -> bool:
    """Delete *directory* and everything in it; True when it is gone. When a
    file cannot be deleted, local.cfg stays, so the folder is still known."""
    directory = Path(directory)
    level = logger.level
    logger.setLevel(logging.ERROR)              # one line about the folder is enough (the caller's)
    try:
        _removeTree(directory, skip={'local.cfg'})
    finally:
        logger.setLevel(level)
    try:
        if any(entry.name != 'local.cfg' for entry in os.scandir(directory)):
            return False
        (directory / 'local.cfg').unlink(missing_ok=True)
        os.rmdir(directory)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def removeLater(directory: Path, allowed, delays=RETRY_AFTER_SECONDS):
    """Try again to remove *directory* after each of *delays* seconds, as long
    as ``allowed()`` still says it may go. Returns the background thread."""
    import threading

    def run():
        for delay in delays:
            time.sleep(delay)
            if not Path(directory).exists() or not allowed():
                return
            if removeDiscarded(directory):
                logger.info('Removed the temp project folder %s', directory)
                return

    thread = threading.Thread(target=run, name='foamflow-temp-folder', daemon=True)
    thread.start()
    return thread
