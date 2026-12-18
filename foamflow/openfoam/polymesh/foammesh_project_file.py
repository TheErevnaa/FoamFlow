# -*- coding: utf-8 -*-
"""The mesh hand-off inside a FoamMesh project file (``.foammesh`` container 2, FoamMesh 1.1.13).

Since FoamMesh 1.1.13 the ``.foammesh`` a person saves is the whole project. It starts with the same magic
as the stand-alone hand-off (container 1, :mod:`foammesh_file`) and carries that hand-off as one of its
parts. The layout (FoamMesh's hand-off part note, plan 54), little-endian::

    offset  size  field
    0       28    <8sHHIQI  magic, container (2), flags, keyId, slots offset (28), slots length (64)
    28      32    commit slot 0   <QQII  generation, directory offset, directory length,
    60      32    commit slot 1          CRC-32 of the first 20 bytes; then 12 zero bytes
    92      ...   parts and directories, each one container-1 stream

* The slot with the higher generation whose CRC holds names the directory. A slot whose CRC fails was being
  written when a save was killed, so the other one counts. A directory that does not read under a good slot
  is damage: the file is refused, the older state is never shown in its place.
* The directory is a container-1 stream holding ``directory.json``, which gives each part's offset, length
  and stream header.
* A save appends, so the file holds dead bytes; only what the directory points at is read.
* The ``handoff`` part holds the last exported hand-off, every entry under ``foammesh/handoff/``.

No Qt, and nothing imported from FoamMesh.
"""
from __future__ import annotations

import base64
import io
import json
import os
import struct
import zipfile
import zlib

from foamflow.openfoam.polymesh import foammesh_file as ff

PROJECT_CONTAINER = 2
FLAG_PROJECT = 0x0004
HANDOFF_PART = 'handoff'
HANDOFF_PREFIX = 'foammesh/handoff/'
#: The project's own mesh part: a container-1 stream whose zip root holds ``constant/polyMesh/*``. Read when
#: the project holds no ``handoff`` part (the person saved the meshed project but never pressed Open in
#: FoamFlow).
MESH_PART = 'mesh'

PROJECT_HEADER = struct.Struct('<8sHHIQI')
SLOT = struct.Struct('<QQII')
SLOT_BYTES = 32
SLOTS_OFFSET = ff.HEADER_BYTES
SLOTS_LENGTH = 2 * SLOT_BYTES
DATA_OFFSET = SLOTS_OFFSET + SLOTS_LENGTH       # 92
DIRECTORY_ENTRY = 'directory.json'
DIRECTORY_SCHEMA = 'foammesh.project'
DIRECTORY_VERSION = 1
#: A directory larger than this is not one.
_MAX_DIRECTORY_BYTES = 16 * 1024 * 1024


def no_handoff_reason(name: str) -> str:
    return (f'{name} is a FoamMesh project that holds no mesh yet. In FoamMesh, open the Export page and press '
            f'Open in FoamFlow (it writes the hand-off into the project), then open it here.')


def _damaged() -> ff.FoamMeshFileError:
    return ff.FoamMeshFileError('damaged', ff.DAMAGED)


class StreamPart:
    """*length* bytes of *stream* from *base*, read as a file of their own. Closing it closes *stream*."""

    def __init__(self, stream, base: int, length: int):
        self._stream = stream
        self._base = base
        self.length = length
        self._position = 0
        self.kind = HANDOFF_PART     # which project part this is: HANDOFF_PART or MESH_PART

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        start = {io.SEEK_SET: 0, io.SEEK_CUR: self._position, io.SEEK_END: self.length}[whence]
        self._position = max(0, start + offset)
        return self._position

    def read(self, size: int = -1) -> bytes:
        left = max(0, self.length - self._position)
        size = left if size is None or size < 0 else min(size, left)
        self._stream.seek(self._base + self._position)
        data = self._stream.read(size)
        self._position += len(data)
        return data

    def close(self) -> None:
        self._stream.close()


def _newest_slot(stream) -> tuple:
    """``(generation, directory offset, directory length)`` of the newest slot whose CRC holds."""
    stream.seek(SLOTS_OFFSET)
    raw = stream.read(SLOTS_LENGTH)
    good = []
    for at in range(0, SLOTS_LENGTH, SLOT_BYTES):
        chunk = raw[at:at + SLOT.size]
        if len(chunk) < SLOT.size:
            continue
        generation, offset, length, crc = SLOT.unpack(chunk)
        if generation and offset and length and zlib.crc32(chunk[:20]) & 0xFFFFFFFF == crc:
            good.append((generation, offset, length))
    if not good:
        raise _damaged()
    return max(good)


def _read_directory_document(stream, offset: int, length: int, name: str, keys: dict) -> dict:
    """``directory.json`` of the container-1 stream at *offset*."""
    part = StreamPart(stream, offset, length)
    header = part.read(ff.HEADER_BYTES)
    if len(header) < ff.HEADER_BYTES or header[:8] != ff.MAGIC:
        raise _damaged()
    _magic, version, _flags, key_id, prefix, chunk_bytes = ff.HEADER.unpack(header)
    if version != ff.CONTAINER_VERSION or not ff.MIN_CHUNK_BYTES <= chunk_bytes <= ff.MAX_CHUNK_BYTES:
        raise _damaged()
    ff.check_key(key_id, keys, name)
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    view = ff._DecryptedView(part, AESGCM(keys[key_id]), header, prefix, chunk_bytes,
                             length - ff.HEADER_BYTES)
    try:
        with zipfile.ZipFile(io.BufferedReader(view, ff._READ_BUFFER_BYTES), 'r') as archive:
            document = json.loads(archive.read(DIRECTORY_ENTRY).decode('utf-8'))
    except (zipfile.BadZipFile, zlib.error, EOFError, KeyError, ValueError) as error:
        raise _damaged() from error
    if not isinstance(document, dict) or document.get('schema') != DIRECTORY_SCHEMA:
        raise _damaged()
    return document


def handoff_part(stream, name: str, keys: dict) -> StreamPart:
    """The ``handoff`` part of the project file open as *stream*: a complete container-1 stream. When the
    project holds no ``handoff`` part, its ``mesh`` part instead (``part.kind`` says which).

    Raises ``no_handoff`` when the project has no such part, ``unknown_key``, ``unsupported_directory`` or
    ``damaged``."""
    stream.seek(0)
    header = stream.read(ff.HEADER_BYTES)
    size = os.fstat(stream.fileno()).st_size
    _magic, _version, flags, key_id, slots_offset, slots_length = PROJECT_HEADER.unpack(header)
    ff.check_key(key_id, keys, name)
    if not flags & FLAG_PROJECT or slots_offset != SLOTS_OFFSET or slots_length != SLOTS_LENGTH:
        raise _damaged()
    generation, offset, length = _newest_slot(stream)
    if length > _MAX_DIRECTORY_BYTES or offset < DATA_OFFSET or offset + length > size:
        raise _damaged()
    document = _read_directory_document(stream, offset, length, name, keys)
    if document.get('schemaVersion') != DIRECTORY_VERSION:
        raise ff.FoamMeshFileError(
            'unsupported_directory',
            f'{name} holds a project directory of version {document.get("schemaVersion")}; this FoamFlow reads '
            f'version {DIRECTORY_VERSION}. Update FoamFlow to open it.')
    if (document.get('generation') != generation or document.get('directory_offset') != offset
            or document.get('flags') != flags or document.get('key_id') != key_id):
        raise _damaged()
    parts = document.get('parts')
    if not isinstance(parts, dict):
        raise _damaged()
    places = [(offset, offset + length)]
    try:
        for record in parts.values():
            start, end = int(record['offset']), int(record['offset']) + int(record['length'])
            if start < DATA_OFFSET or end <= start or end > size \
                    or any(start < other_end and other_start < end for other_start, other_end in places):
                raise _damaged()
            places.append((start, end))
        kind = HANDOFF_PART
        record = parts.get(HANDOFF_PART)
        if record is None:
            kind = MESH_PART
            record = parts.get(MESH_PART)
        if record is None:
            raise ff.FoamMeshFileError('no_handoff', no_handoff_reason(name))
        part = StreamPart(stream, int(record['offset']), int(record['length']))
        part.kind = kind
        expected = base64.b64decode(record['header'])
    except (KeyError, TypeError, ValueError) as error:
        raise _damaged() from error
    start = part.read(ff.HEADER_BYTES)
    if len(start) < ff.HEADER_BYTES or start != expected or start[:8] != ff.MAGIC \
            or ff.HEADER.unpack(start)[1] != ff.CONTAINER_VERSION:
        raise _damaged()
    part.seek(0)
    return part
