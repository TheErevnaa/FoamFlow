#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Case-scoped Results media index with signature-based validation."""
from __future__ import annotations

import logging
import os
import shutil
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
        for path in children:
            if path.name.startswith('.'):
                continue
            kind, valid = _kind_from_signature(path)
            try:
                stat = path.stat()
            except OSError:
                continue
            result.append(MediaEntry(
                uuid5(NAMESPACE_URL, str(path.resolve()).lower()), path,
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
        target = entry.path.with_name(name)
        if target.exists():
            raise FileExistsError(target)
        entry.path.rename(target)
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
        self.mediaRemoved.emit(entry.path)
        self.mediaChanged.emit()
