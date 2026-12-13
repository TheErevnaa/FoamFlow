#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Case-scoped Results media index with signature-based validation."""
from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid5, NAMESPACE_URL

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MediaEntry:
    uid: UUID
    path: Path
    kind: str
    size: int
    modified: float
    valid: bool
    dimensions: tuple[int, int] | None = None

    @property
    def name(self) -> str:
        return self.path.name


def _kind_from_signature(path: Path) -> tuple[str, bool]:
    if path.is_dir():
        try:
            frames = sorted(p for p in path.iterdir() if p.is_file())
        except OSError:
            return 'image/sequence', False
        if not frames:
            return 'image/sequence', False
        kind, valid = _kind_from_signature(frames[0])
        return 'image/sequence', valid and kind == 'image/png'
    try:
        with path.open('rb') as handle:
            head = handle.read(16)
    except OSError:
        return 'missing', False
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png', True
    if head.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg', True
    if head.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif', True
    if head.startswith((b'II*\x00', b'MM\x00*')):
        return 'image/tiff', True
    if len(head) >= 12 and head[4:8] == b'ftyp':
        return 'video/mp4', True
    if head.startswith(b'\x1a\x45\xdf\xa3'):          # EBML (Matroska / WebM)
        return 'video/webm', True
    if len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'AVI ':
        return 'video/x-msvideo', True
    return 'unknown', False


def _image_dimensions(path: Path, kind: str,
                      valid: bool) -> tuple[int, int] | None:
    if not valid or not kind.startswith('image/'):
        return None
    source = path
    if path.is_dir():
        try:
            source = next(p for p in sorted(path.iterdir()) if p.is_file())
        except (OSError, StopIteration):
            return None
    try:
        from PySide6.QtGui import QImageReader
        reader = QImageReader(str(source))
        reader.setDecideFormatFromContent(True)
        size = reader.size()
        if size.isValid():
            return size.width(), size.height()
    except Exception:
        logger.debug('Could not read media dimensions for %s', source,
                     exc_info=True)
    return None


# W4-GFX (MEDIA): a media item's id must survive a rename.  The id used to be
# uuid5(resolved path), so renaming a file gave it a new id and every holder of
# the old id (selection, API callers) lost it.  A hidden sidecar index in the
# media root maps file name -> id; an unindexed file keeps the path-derived id
# (so ids of files never renamed are unchanged).
MEDIA_INDEX_NAME = '.media_index.json'


def _pathUid(path: Path) -> UUID:
    return uuid5(NAMESPACE_URL, str(path.resolve()).lower())


def loadMediaIndex(root: Path) -> dict[str, str]:
    try:
        data = json.loads((Path(root) / MEDIA_INDEX_NAME).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for name, uid in data.items():
        try:
            out[str(name)] = str(UUID(str(uid)))
        except ValueError:
            continue
    return out


def saveMediaIndex(root: Path, index: dict[str, str]) -> None:
    root = Path(root)
    fd, tmp = tempfile.mkstemp(prefix='.media_index.', suffix='.tmp', dir=str(root))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(dict(sorted(index.items())), handle, indent=1)
        os.replace(tmp, root / MEDIA_INDEX_NAME)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def mediaUids(root: Path, names) -> dict[str, UUID]:
    """The id of each name in ``root``: the indexed id, else the path id; an
    unindexed path id an indexed (renamed) item already holds gets a suffix."""
    index = loadMediaIndex(root)
    taken = set(index.values())
    out: dict[str, UUID] = {}
    for name in names:
        if name in index:
            out[name] = UUID(index[name])
            continue
        uid = _pathUid(Path(root) / name)
        n = 1
        while str(uid) in taken:
            uid = uuid5(NAMESPACE_URL, f'{str((Path(root) / name).resolve()).lower()}#{n}')
            n += 1
        out[name] = uid
    return out


class MediaService(QObject):
    mediaCreated = Signal(object)
    mediaRemoved = Signal(object)
    mediaChanged = Signal()

    _instance: 'MediaService | None' = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        super().__init__()
        self._initialized = True

    @staticmethod
    def mediaRoot(case_root: str | Path | None = None) -> Path | None:
        if case_root is None:
            try:
                from foamflow.openfoam.file_system import FileSystem
                case_root = FileSystem.caseRoot()
            except Exception:
                return None
        return Path(case_root) / 'results' / 'media'

    def entries(self, case_root: str | Path | None = None) -> tuple[MediaEntry, ...]:
        root = self.mediaRoot(case_root)
        if root is None or not root.is_dir():
            return ()
        result = []
        try:
            children = tuple(root.iterdir())
        except OSError:
            return ()
        uids = mediaUids(root, [p.name for p in children if not p.name.startswith('.')])
        for path in children:
            if path.name.startswith('.'):
                continue
            kind, valid = _kind_from_signature(path)
            try:
                stat = path.stat()
            except OSError:
                continue
            result.append(MediaEntry(
                uids[path.name], path,
                kind, stat.st_size if path.is_file() else 0,
                stat.st_mtime, valid,
                _image_dimensions(path, kind, valid)))
        return tuple(sorted(result, key=lambda item: (-item.modified, item.name.lower())))

    def announce(self, path: str | Path) -> None:
        value = Path(path)
        self.mediaCreated.emit(value)
        self.mediaChanged.emit()

    def rename(self, entry: MediaEntry, new_name: str) -> Path:
        name = Path(new_name).name.strip()
        if not name:
            raise ValueError('Media name cannot be empty.')
        # GFX-E-19: a rename never changes the file type.  A missing or
        # foreign suffix gets the original one appended (.jpg == .jpeg).
        suffix = entry.path.suffix
        if not entry.path.is_dir() and suffix:
            from foamflow.services.results.capability_inventory import (
                sameMediaType)
            if not sameMediaType(Path(name).suffix, suffix):
                name = name + suffix
        target = entry.path.with_name(name)
        if target.exists():
            raise FileExistsError(target)
        root = entry.path.parent
        index = loadMediaIndex(root)
        uid = mediaUids(root, [entry.path.name])[entry.path.name]
        entry.path.rename(target)
        index.pop(entry.path.name, None)
        index[target.name] = str(uid)
        try:
            saveMediaIndex(root, index)
        except OSError:
            logger.warning('media index not written; %s gets a new id', target,
                           exc_info=True)
        self.mediaChanged.emit()
        return target

    def delete(self, entry: MediaEntry) -> None:
        if entry.path.is_dir():
            root = self.mediaRoot()
            target = entry.path.resolve()
            if root is None or target.parent != root.resolve():
                raise ValueError('Media directory is outside the case media root.')
            shutil.rmtree(target)
        else:
            os.remove(entry.path)
        index = loadMediaIndex(entry.path.parent)
        if index.pop(entry.path.name, None) is not None:
            try:
                saveMediaIndex(entry.path.parent, index)
            except OSError:
                logger.debug('media index not updated', exc_info=True)
        self.mediaRemoved.emit(entry.path)
        self.mediaChanged.emit()
