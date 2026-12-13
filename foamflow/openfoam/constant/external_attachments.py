# -*- coding: utf-8 -*-
"""External data attachments: case-local names, project copies, preflight.

Wave AJ, stream AT.

P1-02  Particle-injection tables are registered under a case-local name that
       no other source's table holds. A table keeps its plain basename unless
       another source already uses it; then it gets ``<stem>_<key><suffix>``,
       where ``key`` is derived from the source path, so the same source always
       gets the same name.
P1-03  Every attachment is copied from its source, or, when the source has
       gone, from the project's own copy (``<project>/attachments/<key>/<name>``,
       refreshed on every successful copy), with a warning that names where the
       copy came from. With neither, the write fails with the name of the file
       instead of leaving a clean case without it or an existing case with
       stale bytes.
"""
from __future__ import annotations

import filecmp
import hashlib
import logging
import os
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

STORE_DIRECTORY_NAME = 'attachments'
INJECTION_TABLE_ROLE_PREFIX = 'injectionTable_'


class MissingAttachmentError(FileNotFoundError):
    """One or more attachment sources are missing and the project holds no copy."""

    def __init__(self, missing):
        self.missing = [(str(target), str(src)) for target, src in missing]
        lines = [f"'{target}' (source {src})" for target, src in self.missing]
        super().__init__(
            'External data file' + ('s' if len(lines) > 1 else '') + ' cannot be written: '
            + '; '.join(lines)
            + '. The source does not exist and the project holds no copy of it. '
              'Restore the file or attach it again (Models > Attached Data Files).')


def target_leaves_case(target) -> bool:
    """True when a target is absolute or climbs out of the case folder with '..'."""
    t = str(target or '').strip().replace('\\', '/')
    if not t:
        return False
    if t.startswith('/') or (len(t) > 1 and t[1] == ':'):
        return True
    return '..' in t.split('/')


class AttachmentTargetOutsideCaseError(ValueError):
    """An attachment target is absolute or climbs out of the case folder (RV-X4-4).

    The entry guard refuses such a target, but an existing or hand-edited project
    can still hold one; generation refuses it instead of writing outside the case."""

    def __init__(self, targets):
        self.targets = [str(t) for t in targets]
        super().__init__(
            'External data file target' + ('s' if len(self.targets) > 1 else '') + ' '
            + ', '.join(f"'{t}'" for t in self.targets)
            + ' must be a relative path inside the case folder. '
              'Correct the target (Models > Attached Data Files).')


def _normalized(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def source_key(src) -> str:
    """A short, stable key for a source path."""
    return hashlib.sha1(_normalized(src).encode('utf-8')).hexdigest()[:8]


def project_root():
    """The project folder of the open case, or None when no case is open.

    The live case is <project>/case and a batch case <project>/batch/<name>.
    """
    from foamflow.openfoam.file_system import FileSystem
    if not FileSystem.hasCase():
        return None
    parent = Path(FileSystem.caseRoot()).resolve().parent
    try:
        from foamflow.case_manager import BATCH_DIRECTORY_NAME
    except Exception:  # noqa: BLE001 -- import-light fallback
        BATCH_DIRECTORY_NAME = 'batch'
    return parent.parent if parent.name == BATCH_DIRECTORY_NAME else parent


def project_copy_path(src, target):
    root = project_root()
    if root is None:
        return None
    return root / STORE_DIRECTORY_NAME / source_key(src) / Path(str(target)).name


def atomic_copy(src, dest) -> None:
    """Copy src over dest so that a failure or cancellation leaves dest as it was."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f'.{dest.name}.{os.getpid()}.part')
    try:
        shutil.copy2(str(src), str(tmp))
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def keep_project_copy(src, target) -> None:
    """Refresh the project's own copy of an attachment (best effort)."""
    dest = project_copy_path(src, target)
    if dest is None:
        return
    try:
        if dest.is_file() and filecmp.cmp(str(src), str(dest), shallow=True):
            return
        atomic_copy(src, dest)
    except OSError as exc:
        logger.warning("Could not keep a project copy of external data file '%s' (source %s): %s",
                       target, src, exc)


def resolve_source(src, target) -> Path:
    """The file to copy for an attachment: its source, else the project copy."""
    src = Path(str(src))
    if src.is_file():
        return src
    copy = project_copy_path(src, target)
    if copy is not None and copy.is_file():
        logger.warning("External data file '%s': the source %s is missing; using the project copy %s, "
                       "taken from that source when it was last available.", target, src, copy)
        return copy
    raise MissingAttachmentError([(target, src)])


def missing_attachments(files=None) -> list:
    """[(target, src)] for every registered attachment that cannot be written."""
    if files is None:
        from foamflow.openfoam.constant.raw_data_file import external_data_files_as_written
        files = external_data_files_as_written()
    missing = []
    for info in files.values():
        src, target = info.get('src', ''), info.get('target', '')
        if Path(src).is_file():
            continue
        copy = project_copy_path(src, target)
        if copy is None or not copy.is_file():
            missing.append((target, src))
    return missing


def check_attachments(files=None) -> None:
    """Raise MissingAttachmentError naming every attachment that cannot be written
    (AttachmentTargetOutsideCaseError first, for a target outside the case folder)."""
    if files is None:
        from foamflow.openfoam.constant.raw_data_file import external_data_files_as_written
        files = external_data_files_as_written()
    if outside := [info.get('target', '') for info in files.values()
                   if target_leaves_case(info.get('target', ''))]:
        raise AttachmentTargetOutsideCaseError(outside)
    if missing := missing_attachments(files):
        raise MissingAttachmentError(missing)


def injection_table_target(src, files: dict) -> str:
    """The case-local name for an injection table read from *src* (P1-02)."""
    source = Path(str(src))
    wanted = _normalized(source)
    for role, info in files.items():
        if role.startswith(INJECTION_TABLE_ROLE_PREFIX) and info.get('target') \
                and _normalized(info.get('src', '')) == wanted:
            return info['target']
    taken = {info.get('target') for info in files.values()}
    if source.name not in taken:
        return source.name
    return f'{source.stem}_{source_key(source)}{source.suffix}'
