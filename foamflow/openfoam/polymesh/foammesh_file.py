# -*- coding: utf-8 -*-
"""Read a ``.foammesh``: FoamMesh's single encrypted hand-over file (HO3 G1).

FoamMesh's hand-off format note (G1) holds the format;
it is repeated here so this reader stands on its own::

    offset  size  field
    0       8     magic        b"FOAMMESH"
    8       2     container    1                     uint16, little-endian
    10      2     flags        bit 0 = the setup block has items
                               bit 1 = the geometry came from a .foamcad
    12      4     keyId        which content key     uint32, little-endian
    16      8     noncePrefix  random per file
    24      4     chunkSize    plaintext bytes per chunk, uint32 little-endian
    28      ...   chunks       AES-256-GCM ciphertext of one chunk + 16-byte tag

* Every chunk but the last holds exactly ``chunkSize`` plaintext bytes, the
  last 0 to ``chunkSize``; there is always one chunk at least. Chunk *i*
  starts at byte ``28 + i * (chunkSize + 16)``.
* Nonce of chunk *i*: ``noncePrefix`` + *i* as uint32 big-endian.
* Associated data of chunk *i*: the 28 header bytes + *i* as uint32
  big-endian + one byte, 1 for the last chunk and 0 otherwise.
* The plaintext is a streamed zip archive; ``handoff.json`` comes first.

The reader streams: the zip reader sees a seekable view of the plaintext that
decrypts one chunk at a time and keeps only a few, behind a buffered reader so
that a read ending on a chunk edge is never taken for the end of the file.

Nothing is trusted because it decrypted (the key is in open-source code):
every entry name, every manifest path and every mesh file's checksum and size
is checked. Every refusal raises :class:`FoamMeshFileError`, whose ``reason``
is the sentence a person reads, before anything is written into a project.

A FoamMesh project file (container 2) carries the same hand-off as one of its parts; :mod:`foammesh_project_file`
finds that part and this reader opens it like a file of its own.

No Qt, and nothing imported from FoamMesh.
"""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import struct
import tempfile
import zipfile

MAGIC = b'FOAMMESH'
CONTAINER_VERSION = 1
SUFFIX = '.foammesh'

FLAG_HAS_SETUP = 0x0001
FLAG_FROM_FOAMCAD = 0x0002

HEADER = struct.Struct('<8sHHI8sI')
HEADER_BYTES = HEADER.size           # 28
TAG_BYTES = 16
MIN_CHUNK_BYTES = 1024
MAX_CHUNK_BYTES = 64 * 1024 * 1024
_MAX_CHUNKS = 1 << 32

MANIFEST_ENTRY = 'handoff.json'
PROVENANCE_ENTRY = 'provenance.json'
QUALITY_ENTRIES = {'checkMesh': 'quality/checkMesh.json', 'layers': 'quality/layers.json'}
SCHEMA_NAME = 'foammesh-handoff'
#: Manifest versions this reader opens (G3: version 2, and version 1 still read).
READ_MANIFEST_VERSIONS = (1, 2)
OPENFOAM_ROOT = 'openfoam'
SU2_ROOT = 'su2'
MESH_ROOTS = (OPENFOAM_ROOT, SU2_ROOT)
#: What is read from a project's 'mesh' part (zip root); the first four must be there.
MESH_PART_FILES = ('constant/polyMesh/boundary', 'constant/polyMesh/faces', 'constant/polyMesh/owner',
                   'constant/polyMesh/points', 'constant/polyMesh/neighbour')

#: Decrypted chunks kept at once: the zip directory and the entry in hand.
_CACHED_CHUNKS = 4
_READ_BUFFER_BYTES = 64 * 1024
_COPY_BYTES = 1 << 20

DAMAGED = 'This .foammesh is damaged or was changed outside FoamMesh, so it was not opened.'
SU2_MESH = ('This file holds an SU2 mesh. Open it in SU2Flow, or export the OpenFOAM mesh from '
            'FoamMesh.')


class FoamMeshFileError(Exception):
    """A ``.foammesh`` refused. ``reason`` is for a person; ``code`` is stable for callers and tests."""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _default_keys() -> dict:
    from foamflow.openfoam.polymesh.foammesh_keys import CONTENT_KEYS
    return CONTENT_KEYS


def check_key(key_id: int, keys: dict, name: str) -> None:
    """Refuse the file *name* when the content key it was written with is not in *keys*."""
    if key_id not in keys:
        raise FoamMeshFileError(
            'unknown_key',
            f'{name} was written with content key {key_id}, which this FoamFlow does not have. '
            f'Update FoamFlow to open it.')


def _nonce(prefix: bytes, index: int) -> bytes:
    return prefix + struct.pack('>I', index)


def _associated(header: bytes, index: int, last: bool) -> bytes:
    return header + struct.pack('>IB', index, 1 if last else 0)


def plain_relative_path(name) -> str | None:
    """*name* as a plain relative POSIX path, or None when it is empty, absolute, holds ``:`` or ``..``."""
    text = str(name).replace('\\', '/')
    if not text or text.startswith('/') or ':' in text:
        return None
    parts = [p for p in text.split('/')]
    if any(p in ('', '.', '..') for p in parts[:-1]) or parts[-1] in ('.', '..'):
        return None
    parts = [p for p in parts if p]
    return '/'.join(parts) if parts else None


class _DecryptedView(io.RawIOBase):
    """The plaintext as a seekable read-only stream, decrypted one chunk at a time."""

    def __init__(self, stream, cipher, header: bytes, prefix: bytes, chunk_bytes: int, body_bytes: int):
        super().__init__()
        self._stream = stream
        self._cipher = cipher
        self._header = header
        self._prefix = prefix
        self._chunk = chunk_bytes
        self._stored = chunk_bytes + TAG_BYTES
        full, rest = divmod(body_bytes, self._stored)
        if (full == 0 and rest == 0) or 0 < rest < TAG_BYTES:
            raise FoamMeshFileError('damaged', DAMAGED)
        self.chunks = full + (1 if rest else 0)
        if self.chunks > _MAX_CHUNKS:
            raise FoamMeshFileError('damaged', DAMAGED)
        self._last_plain = (rest - TAG_BYTES) if rest else chunk_bytes
        self.length = (self.chunks - 1) * chunk_bytes + self._last_plain
        self._position = 0
        self._cache: OrderedDict = OrderedDict()

    def decrypt(self, index: int) -> bytes:
        """Chunk *index* decrypted and checked, not cached."""
        last = index == self.chunks - 1
        size = (self._last_plain if last else self._chunk) + TAG_BYTES
        self._stream.seek(HEADER_BYTES + index * self._stored)
        data = self._stream.read(size)
        try:
            if len(data) != size:
                raise ValueError('short read')
            return self._cipher.decrypt(_nonce(self._prefix, index), data,
                                        _associated(self._header, index, last))
        except Exception as error:  # noqa: BLE001 - InvalidTag and short reads alike
            raise FoamMeshFileError('damaged', DAMAGED) from error

    def chunk(self, index: int) -> bytes:
        found = self._cache.get(index)
        if found is not None:
            self._cache.move_to_end(index)
            return found
        plain = self.decrypt(index)
        self._cache[index] = plain
        while len(self._cache) > _CACHED_CHUNKS:
            self._cache.popitem(last=False)
        return plain

    @property
    def cached_chunks(self) -> int:
        return len(self._cache)

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._position, io.SEEK_END: self.length}[whence]
        self._position = max(0, base + offset)
        return self._position

    def readinto(self, target) -> int:
        if self._position >= self.length:
            return 0
        index, inside = divmod(self._position, self._chunk)
        piece = self.chunk(index)[inside:inside + len(target)]
        target[:len(piece)] = piece
        self._position += len(piece)
        return len(piece)


class FoamMeshFile:
    """An open, checked ``.foammesh``. Use :meth:`open` (or :func:`open_foammesh`)."""

    def __init__(self):            # use FoamMeshFile.open
        self.path = Path()
        self.flags = 0
        self.key_id = 0
        self.chunk_bytes = 0
        self.manifest: dict = {}
        self.provenance: dict | None = None
        self.mesh_root = OPENFOAM_ROOT
        self._stream = None
        self._view = None
        self._zip = None
        self._prefix = ''              # container 2: what stands before every hand-off entry name
        self._entries: dict = {}       # hand-off entry name -> ZipInfo
        self.from_mesh_part = False    # container 2 without a hand-off: the mesh came from the 'mesh' part

    # ------------------------------------------------------------------ opening
    @classmethod
    def open(cls, path, keys: dict | None = None, *, verify: bool = True) -> 'FoamMeshFile':
        """Open and check the file at *path*. ``keys``: ``{keyId: 32 bytes}``, default the shipped table.

        Checks the header, every chunk's tag (``verify``), every entry name, the manifest, every manifest
        path, and that each mesh file is in the archive at the size the manifest gives. The checksums are
        checked as the mesh is unpacked (:meth:`extract_openfoam`)."""
        self = cls()
        self.path = Path(path)
        keys = dict(_default_keys() if keys is None else keys)
        name = self.path.name
        try:
            self._stream = open(self.path, 'rb')
        except OSError as error:
            raise FoamMeshFileError('unreadable', f'{name} could not be read: {error.strerror or error}.') \
                from error
        try:
            header = self._stream.read(HEADER_BYTES)
            if len(header) < HEADER_BYTES or header[:8] != MAGIC:
                raise FoamMeshFileError('not_a_foammesh_file', f'{name} is not a FoamMesh file (.foammesh).')
            body = os.fstat(self._stream.fileno()).st_size - HEADER_BYTES
            version, project_flags = struct.unpack_from('<HH', header, 8)
            from foamflow.openfoam.polymesh import foammesh_project_file as project
            if version == project.PROJECT_CONTAINER:
                self._stream = project.handoff_part(self._stream, name, keys)
                self.from_mesh_part = getattr(self._stream, 'kind', project.HANDOFF_PART) == project.MESH_PART
                self._prefix = '' if self.from_mesh_part else project.HANDOFF_PREFIX
                header = self._stream.read(HEADER_BYTES)
                body = self._stream.length - HEADER_BYTES
            _magic, version, self.flags, self.key_id, prefix, chunk_bytes = HEADER.unpack(header)
            if self._prefix:
                self.flags |= project_flags & FLAG_FROM_FOAMCAD
            elif self.from_mesh_part:
                self.flags = project_flags & FLAG_FROM_FOAMCAD
            if version != CONTAINER_VERSION:
                raise FoamMeshFileError(
                    'unsupported_container',
                    f'{name} was written in .foammesh container version {version}; this FoamFlow reads '
                    f'versions {CONTAINER_VERSION} and {project.PROJECT_CONTAINER}. Update FoamFlow to open it.')
            check_key(self.key_id, keys, name)
            if not MIN_CHUNK_BYTES <= chunk_bytes <= MAX_CHUNK_BYTES:
                raise FoamMeshFileError(
                    'bad_chunk_size',
                    f'{name} gives a chunk size of {chunk_bytes} bytes, outside 1 KiB to 64 MiB, so it is '
                    f'damaged and was not opened.')
            self.chunk_bytes = chunk_bytes
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            self._view = _DecryptedView(self._stream, AESGCM(keys[self.key_id]), header, prefix,
                                        chunk_bytes, body)
            if verify:
                self.verify()
            else:
                self._view.chunk(self._view.chunks - 1)
            try:
                # The view answers a read with what is left of one chunk, as a raw stream may; zipfile takes
                # a short read for the end of the file. The buffer reads on to the length asked for.
                self._zip = zipfile.ZipFile(io.BufferedReader(self._view, _READ_BUFFER_BYTES), 'r')
            except (zipfile.BadZipFile, EOFError, ValueError) as error:
                raise FoamMeshFileError('damaged', DAMAGED) from error
            self._checkEntryNames()
            if self.from_mesh_part:
                self._entries = {f'{OPENFOAM_ROOT}/{i.filename}': i for i in self._zip.infolist()
                                 if i.filename in MESH_PART_FILES}
                if not all(f in self._zip.NameToInfo for f in MESH_PART_FILES[:4]):
                    raise FoamMeshFileError('no_handoff', project.no_handoff_reason(name))
                self._synthesizeManifest()
                return self
            self._entries = {i.filename[len(self._prefix):]: i for i in self._zip.infolist()
                             if i.filename.startswith(self._prefix)}
            if self._prefix and not self.names():
                raise FoamMeshFileError('no_handoff', project.no_handoff_reason(name))
            self._readManifest()
        except BaseException:
            self.close()
            raise
        return self

    def verify(self) -> None:
        """Check every chunk's tag, one at a time; raises ``damaged`` at the first bad one."""
        for index in range(self._view.chunks):
            self._view.decrypt(index)

    def _checkEntryNames(self) -> None:
        for info in self._zip.infolist():
            if plain_relative_path(info.filename.rstrip('/')) is None:
                raise FoamMeshFileError(
                    'unsafe_entry_name',
                    f'{self.path.name} holds the entry {info.filename!r}, which is not a plain relative path, '
                    f'so it was not opened.')

    def _readManifest(self) -> None:
        name = self.path.name
        if MANIFEST_ENTRY not in self._entries:
            raise FoamMeshFileError(
                'no_manifest', f'{name} holds no {MANIFEST_ENTRY}, so it is not a FoamMesh hand-over and was '
                f'not opened.')
        manifest = self._readJson(MANIFEST_ENTRY)
        if not isinstance(manifest, dict) or manifest.get('schema') != SCHEMA_NAME:
            raise FoamMeshFileError(
                'manifest_invalid', f'The {MANIFEST_ENTRY} in {name} is not a FoamMesh hand-off manifest '
                f'(schema {SCHEMA_NAME}), so it was not opened.')
        version = manifest.get('schemaVersion')
        if version not in READ_MANIFEST_VERSIONS:
            raise FoamMeshFileError(
                'unsupported_manifest',
                f'{name} holds manifest version {version}; this FoamFlow reads versions '
                f'{" and ".join(map(str, READ_MANIFEST_VERSIONS))}. Update FoamFlow to open it.')
        mesh = manifest.get('mesh')
        if not isinstance(mesh, dict):
            raise FoamMeshFileError('manifest_invalid', f'The {MANIFEST_ENTRY} in {name} has no mesh section, '
                                    f'so it was not opened.')
        root = mesh.get('root')
        if root is None:      # version 1: the format says which mesh
            root = SU2_ROOT if (mesh.get('format') == SU2_ROOT or manifest.get('target') == SU2_ROOT) \
                else OPENFOAM_ROOT
        if root not in MESH_ROOTS:
            raise FoamMeshFileError('manifest_invalid', f'The {MANIFEST_ENTRY} in {name} names the mesh root '
                                    f'{root!r}; FoamFlow knows {" and ".join(MESH_ROOTS)}.')
        files = mesh.get('files') or {}
        if not isinstance(files, dict):
            raise FoamMeshFileError('manifest_invalid', f'The mesh file list in {name} is not a table, so it '
                                    f'was not opened.')
        for relative, record in files.items():
            if plain_relative_path(relative) is None:
                raise FoamMeshFileError(
                    'unsafe_manifest_path',
                    f'The manifest of {name} lists the mesh file {relative!r}, which is not a plain relative '
                    f'path, so it was not opened.')
            entry = f'{root}/{plain_relative_path(relative)}'
            info = self._entries.get(entry)
            if info is None:
                raise FoamMeshFileError(
                    'mesh_file_missing',
                    f'{relative} is listed in the manifest of {name} but is not in the file, so the mesh was not '
                    f'accepted.')
            size = record.get('bytes') if isinstance(record, dict) else None
            if not isinstance(record, dict) or not isinstance(record.get('sha256'), str) \
                    or not isinstance(size, int) or info.file_size != size:
                raise FoamMeshFileError('mesh_changed', self._changed(relative))
        self.manifest = manifest
        self.mesh_root = root
        if PROVENANCE_ENTRY in self._entries:
            provenance = self._readJson(PROVENANCE_ENTRY)
            self.provenance = provenance if isinstance(provenance, dict) else None

    def _synthesizeManifest(self) -> None:
        """A minimal manifest for a project's 'mesh' part, which carries none: the polyMesh files only, with
        no checksums (the container's tags authenticate them), no patches, regions or setup. Patch names and
        types come from the polyMesh boundary file as for any mesh."""
        self.manifest = {'schema': SCHEMA_NAME, 'schemaVersion': 2,
                         'mesh': {'root': OPENFOAM_ROOT, 'format': OPENFOAM_ROOT, 'files': {}},
                         'source': 'foammesh-project-mesh-part'}
        self.mesh_root = OPENFOAM_ROOT
        self.provenance = None

    def _changed(self, relative: str) -> str:
        return (f'{relative} in {self.path.name} is not the file its manifest describes (its checksum or size '
                f'differs), so the mesh was not accepted.')

    def _readJson(self, entry: str):
        try:
            return json.loads(self.read(entry).decode('utf-8'))
        except (ValueError, UnicodeDecodeError) as error:
            raise FoamMeshFileError('damaged', f'{entry} in {self.path.name} is not valid JSON, so it was not '
                                    f'opened.') from error

    # ------------------------------------------------------------------ header
    @property
    def has_setup(self) -> bool:
        return bool(self.flags & FLAG_HAS_SETUP)

    @property
    def from_foamcad(self) -> bool:
        return bool(self.flags & FLAG_FROM_FOAMCAD)

    # ------------------------------------------------------------------ entries
    def names(self) -> list:
        return [n for n, i in self._entries.items() if not i.is_dir()]

    def __contains__(self, name) -> bool:
        return name in self._entries

    def _info(self, name: str) -> zipfile.ZipInfo:
        try:
            return self._entries[name]
        except KeyError:
            raise FoamMeshFileError('missing_entry', f'{self.path.name} holds no {name}.') from None

    def openEntry(self, name: str):
        """A readable stream of the entry *name*, decrypted as it is read."""
        return self._zip.open(self._info(name), 'r')

    def read(self, name: str) -> bytes:
        try:
            with self.openEntry(name) as source:
                return source.read()
        except (zipfile.BadZipFile, EOFError) as error:
            raise FoamMeshFileError('damaged', DAMAGED) from error

    def quality(self, which: str) -> dict | None:
        """``quality/checkMesh.json`` (``which='checkMesh'``) or ``quality/layers.json`` (``'layers'``); None
        when FoamMesh wrote none."""
        entry = QUALITY_ENTRIES.get(which)
        if entry is None:
            raise ValueError(f'which must be one of {sorted(QUALITY_ENTRIES)}')
        if entry not in self._entries:
            return None
        found = self._readJson(entry)
        return found if isinstance(found, dict) else None

    # ------------------------------------------------------------------ unpacking
    def extract_openfoam(self, case_dir) -> list:
        """Unpack the OpenFOAM mesh under *case_dir* (``constant/...``); returns the written relative paths.

        Every file of ``mesh.files`` (and every other entry under ``openfoam/constant/``) is unpacked into a
        staging folder inside *case_dir*; each listed file's SHA-256 and size are compared with the manifest.
        Only when all match are the files moved into place (an existing file at the same path is replaced).
        On any refusal nothing under *case_dir* changes."""
        if self.mesh_root != OPENFOAM_ROOT:
            raise FoamMeshFileError('su2_mesh', SU2_MESH)
        case_dir = Path(case_dir)
        case_dir.mkdir(parents=True, exist_ok=True)
        files = {plain_relative_path(k): v for k, v in
                 ((self.manifest.get('mesh') or {}).get('files') or {}).items()}
        # FoamMesh also packs files its manifest does not list (constant/regionProperties, the zone files of
        # a multi-region mesh, as of 2026-12-06). They are authenticated by the container's tags; they are
        # unpacked too, but only under constant/.
        prefix = f'{OPENFOAM_ROOT}/'
        unlisted = [n[len(prefix):] for n in self.names()
                    if n.startswith(prefix + 'constant/') and n[len(prefix):] not in files]
        staging = Path(tempfile.mkdtemp(prefix='.foammesh_unpack_', dir=case_dir))
        written = []
        try:
            for relative in list(files) + unlisted:
                record = files.get(relative)
                target = staging.joinpath(*relative.split('/'))
                target.parent.mkdir(parents=True, exist_ok=True)
                digest, size = hashlib.sha256(), 0
                try:
                    with self.openEntry(f'{OPENFOAM_ROOT}/{relative}') as source, open(target, 'wb') as out:
                        while True:
                            block = source.read(_COPY_BYTES)
                            if not block:
                                break
                            digest.update(block)
                            size += len(block)
                            out.write(block)
                except (zipfile.BadZipFile, EOFError) as error:
                    raise FoamMeshFileError('damaged', DAMAGED) from error
                if record is not None and (digest.hexdigest(), size) != (record.get('sha256'), record.get('bytes')):
                    raise FoamMeshFileError('mesh_changed', self._changed(relative))
                written.append(relative)
            for relative in written:
                final = case_dir.joinpath(*relative.split('/'))
                final.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staging.joinpath(*relative.split('/')), final)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return written

    # ------------------------------------------------------------------ closing
    def close(self) -> None:
        try:
            if self._zip is not None:
                self._zip.close()
        finally:
            self._zip = None
            if self._stream is not None:
                self._stream.close()
                self._stream = None

    def __enter__(self) -> 'FoamMeshFile':
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def open_foammesh(path, keys: dict | None = None) -> FoamMeshFile:
    """Open and check the ``.foammesh`` at *path* (see :meth:`FoamMeshFile.open`)."""
    return FoamMeshFile.open(path, keys)


def is_foammesh_file(path) -> bool:
    """Whether the file at *path* starts as a ``.foammesh`` does."""
    try:
        with open(path, 'rb') as stream:
            return stream.read(len(MAGIC)) == MAGIC
    except OSError:
        return False
