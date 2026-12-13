# -*- coding: utf-8 -*-
"""Plain or compressed OpenFOAM field files, read the way v13 reads them (FF-0809).

v13's `IFstream` opens ``<file>`` and, when it is missing, ``<file>.gz``
(src/OpenFOAM/db/IOstreams/Fstreams/IFstream.C:55-71), so every v13 utility
reads a case written with ``writeCompression on``.  FoamFlow itself writes
``writeCompression off`` (openfoam/system/control_dict.py), so .gz fields come
from cases written outside FoamFlow; every result reader finds and opens field
files through this module so those cases read the same.

Qt-free and dependency-free.
"""
from __future__ import annotations

import gzip
import os
from pathlib import Path
from typing import Optional

GZ = '.gz'
_MAGIC = b'\x1f\x8b'


def fieldPath(directory, name: str) -> Optional[Path]:
    """``directory/name``, else ``directory/name.gz`` (IFstream's order), else None."""
    plain = Path(directory) / name
    if plain.is_file():
        return plain
    compressed = Path(directory) / (name + GZ)
    if compressed.is_file():
        return compressed
    return None


def hasField(directory, name: str) -> bool:
    return fieldPath(directory, name) is not None


def fieldName(fileName: str) -> str:
    """The object name of a field file name (``U.gz`` -> ``U``)."""
    return fileName[:-len(GZ)] if fileName.endswith(GZ) else fileName


def fieldFiles(directory) -> list[Path]:
    """The field files in ``directory`` (sorted by object name, case-insensitive),
    one per object: the plain file wins over its .gz twin."""
    try:
        files = [p for p in Path(directory).iterdir() if p.is_file()]
    except OSError:
        return []
    chosen: dict[str, Path] = {}
    for p in files:
        name = fieldName(p.name)
        if name not in chosen or not p.name.endswith(GZ):
            chosen[name] = p
    return [chosen[n] for n in sorted(chosen, key=str.lower)]


def fieldNames(directory) -> list[str]:
    return [fieldName(p.name) for p in fieldFiles(directory)]


def _compressed(path: Path) -> bool:
    if str(path).endswith(GZ):
        return True
    try:
        with open(path, 'rb') as fh:
            return fh.read(2) == _MAGIC
    except OSError:
        return False


def openField(path):
    """A binary file object over the (decompressed) content of ``path``.
    A plain path that is missing falls back to ``path.gz``."""
    path = Path(path)
    if not path.is_file() and not str(path).endswith(GZ):
        alt = Path(str(path) + GZ)
        if alt.is_file():
            path = alt
    if _compressed(path):
        return gzip.open(path, 'rb')
    return open(path, 'rb')


def readHead(path, size: int = 8192) -> bytes:
    """The first ``size`` decompressed bytes (the FoamFile header and a bit more)."""
    with openField(path) as fh:
        return fh.read(size)


def readBytes(path) -> bytes:
    with openField(path) as fh:
        return fh.read()


def readText(path, limit: Optional[int] = None) -> Optional[str]:
    """The decompressed text of ``path`` (or ``path.gz``), None when unreadable or,
    with ``limit``, larger than ``limit`` bytes on disk."""
    path = Path(path)
    if not path.is_file() and not str(path).endswith(GZ) and Path(str(path) + GZ).is_file():
        path = Path(str(path) + GZ)
    try:
        if limit is not None and os.path.getsize(path) > limit:
            return None
        return readBytes(path).decode('utf-8', errors='replace')
    except (OSError, EOFError, gzip.BadGzipFile):
        return None
