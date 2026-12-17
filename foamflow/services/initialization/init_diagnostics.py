#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Diagnostics of an initialized flow field (CS E, deep audit P3-02).

A pure module: no CoreDB, no Qt, no file writes. ``diagnose`` reads one time
directory of a case (the OpenFOAM files ``polyMesh/points``, ``faces``,
``owner``, ``neighbour``, ``boundary`` and the ``U`` and ``phi`` field files,
each ASCII or v13 binary as its own header says: FF-1114u)
and returns an ``InitDiagnostics`` with

* the volume-weighted percentiles P50, P95 and P99 of the speed |U|,
* the peak speed and the centre of the cell where it occurs,
* the volume (and the percentage of the region's volume) where |U| is above a
  caller-supplied threshold,
* the flux balance: the sum of ``phi`` over each boundary patch and the net
  over all patches,
* the maximum Courant number at a caller-supplied time step.

``compare(standard, hybrid)`` puts two results side by side as rows
``(label, standard value, hybrid value, unit)`` for the Standard / Hybrid
preview panel.

Unknown is never 0. When a file is missing, compressed or unreadable, or the case
exists only decomposed, every quantity that needs it is ``None`` and its
``reason`` says why.

Definitions (each one is what a test pins):

* Cell volumes and centres are computed as OpenFOAM's ``primitiveMesh`` does:
  face centre and area vector from the triangles about the face's point
  average, cell volume from the pyramids about the average of the cell's face
  centres.
* A volume-weighted percentile Pq is the smallest cell speed s for which the
  cells with speed <= s hold at least q percent of the region's volume (no
  value between two cells).
* "Above the threshold" is strictly greater than the threshold.
* The Courant number is that of the v13 ``CourantNo`` function object,
  ``Co = 0.5 * sum_faces(|phi_f|) / V * dt`` per cell (divided by a density
  for a mass flux). With no usable ``phi`` (or a mass flux and no density) it
  is an estimate ``0.5 * dt * sum_faces(|U_c . S_f|) / V`` from the cell's own
  velocity and its face areas, flagged ``estimate=True``.
* ``empty`` patches carry no flux in a finite-volume solution; they are left
  out of the balance and named in ``notes``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple, Optional, Sequence

import numpy as np

SPEED_UNIT = 'm/s'
VOLUME_UNIT = 'm³'
PERCENT_UNIT = '%'
COURANT_UNIT = '-'
VOLUME_FLUX_UNIT = 'm³/s'
MASS_FLUX_UNIT = 'kg/s'

VOLUME_FLUX_DIMS = (0, 3, -1, 0, 0, 0, 0)
MASS_FLUX_DIMS = (1, 0, -1, 0, 0, 0, 0)

PERCENTILES = (50.0, 95.0, 99.0)


# ---------------------------------------------------------------------------
# Result model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DiagnosticValue:
    """One reported number. ``value`` is None when unknown and ``reason`` then
    says why; for an estimate ``estimate`` is True and ``reason`` says how it
    was estimated."""
    value: Optional[float]
    unit: str
    reason: str = ''
    estimate: bool = False


@dataclass(frozen=True)
class PatchFlux:
    """The sum of ``phi`` over one boundary patch (positive = out of the domain)."""
    patch: str
    patchType: str
    flux: Optional[float]
    unit: str
    reason: str = ''


@dataclass(frozen=True)
class InitDiagnostics:
    caseDir: str
    time: str
    region: str
    cellCount: Optional[int]
    totalVolume: DiagnosticValue
    speedP50: DiagnosticValue
    speedP95: DiagnosticValue
    speedP99: DiagnosticValue
    peakSpeed: DiagnosticValue
    peakLocation: Optional[tuple]           # (x, y, z) cell centre, or None
    speedThreshold: Optional[float]
    volumeAbove: DiagnosticValue
    fractionAbove: DiagnosticValue          # percent of totalVolume
    patchFluxes: tuple                      # PatchFlux, in boundary-file order
    netFlux: DiagnosticValue
    deltaT: Optional[float]
    courantMax: DiagnosticValue
    courantLocation: Optional[tuple]        # (x, y, z) cell centre, or None
    notes: tuple = field(default_factory=tuple)


class CompareRow(NamedTuple):
    label: str
    standard: Optional[float]
    hybrid: Optional[float]
    unit: str


# ---------------------------------------------------------------------------
# OpenFOAM file reading (ASCII, and v13 binary: FF-1114u)
# ---------------------------------------------------------------------------


class _Unreadable(Exception):
    """A file that cannot be used; the message is the user-facing reason."""


_COMMENTS = re.compile(r'/\*.*?\*/|//[^\n]*', re.S)
_HEADER = re.compile(r'FoamFile\s*\{(.*?)\}', re.S)

# v13 binary layout (FF-1114u): the header and every word stay text; a contiguous list is written
# ``\n<N>\n(`` + N raw elements + ``)`` (UListIO.C:155-161), an empty one as a bare ``0`` with no
# brackets. v13 (Foundation) writes no ``arch`` entry: labels are 32-bit and scalars 64-bit
# little-endian (etc/bashrc WM_LABEL_SIZE=32, WM_PRECISION_OPTION=DP).
_BINARY_ELEMENT = {          # element type -> (numpy dtype, components)
    'scalar': ('<f8', 1), 'vector': ('<f8', 3), 'sphericalTensor': ('<f8', 1),
    'symmTensor': ('<f8', 6), 'tensor': ('<f8', 9), 'label': ('<i4', 1),
}
# list files with no ``List<T>`` word before the count: element type from the header class
_BINARY_LIST_CLASS = {'vectorField': 'vector', 'scalarField': 'scalar', 'labelList': 'label',
                      'faceCompactList': 'label'}
_BINARY_BLOCK = re.compile(r'(?:List<(\w+)>\s*)?(\d+)\s*\(')
_BLOB = '\x00'               # placeholder mark: ``(\x00<k>\x00)`` stands for binary block k


def _binaryBlocks(text: str, raw: bytes, start: int, cls: str, what: str) -> tuple:
    """(text with every raw block replaced by a placeholder, [(type, bytes)]).

    ``text`` is ``raw`` decoded latin-1, so a character index is a byte index."""
    default = _BINARY_LIST_CLASS.get(cls)
    out, blobs, pos, last = [], [], start, 0
    while True:
        m = _BINARY_BLOCK.search(text, pos)
        if not m:
            break
        kind = m.group(1) or default
        if kind not in _BINARY_ELEMENT:          # a text list (List<word>) or a number before text
            pos = m.end()
            continue
        dtype, ncomp = _BINARY_ELEMENT[kind]
        n = int(m.group(2))
        size = n * ncomp * np.dtype(dtype).itemsize
        open_at = m.end() - 1
        close = open_at + 1 + size
        if close >= len(raw) or raw[close:close + 1] != b')':
            raise _Unreadable(f'{what}: binary list of {n} {kind} values is not closed by ")" after '
                              f'{size} bytes (v13 binary: 32-bit labels, 64-bit scalars)')
        out.append(text[last:open_at + 1])
        out.append(f'{_BLOB}{len(blobs)}{_BLOB}')
        blobs.append((kind, raw[open_at + 1:close]))
        last = close
        pos = close + 1
        default = default if cls == 'faceCompactList' else None   # one bare list per list file
    out.append(text[last:])
    return ''.join(out), blobs


def _readFoamFile(path: Path, what: str) -> tuple:
    """(header entries, body text without comments, binary blocks) of an OpenFOAM file.

    In a binary file each raw block is replaced by a placeholder that ``_listAt``
    resolves through the returned block list; an ASCII file has no blocks."""
    if not path.is_file():
        gz = path.with_name(path.name + '.gz')
        if gz.is_file():
            raise _Unreadable(f'{what} is compressed ({gz.name}); only uncompressed files are read here')
        raise _Unreadable(f'{what} is missing ({path.as_posix()})')
    raw = path.read_bytes()
    text = raw.decode('latin-1')
    m = _HEADER.search(text, 0, min(len(text), 8192))
    header = {}
    if m:
        for key, value in re.findall(r'(\w+)\s+([^;]*);', _COMMENTS.sub(' ', m.group(1))):
            header[key] = value.strip().strip('"')
    fmt = header.get('format', 'ascii')
    blobs = []
    if fmt == 'binary':
        text, blobs = _binaryBlocks(text, raw, m.end() if m else 0, header.get('class', ''), what)
    elif fmt != 'ascii':
        raise _Unreadable(f'{what} is written in {fmt} format; only ascii and binary files are read here')
    body = _COMMENTS.sub(' ', text)
    hm = _HEADER.search(body)
    return header, body[hm.end():] if hm else body, blobs


_LIST_START = re.compile(r'\s*(?:List<\w+>\s*)?(\d+)?\s*([({])')


def _matching(text: str, start: int, open_: str, close: str) -> int:
    """Index of the bracket closing the one at ``start``."""
    depth = 0
    for m in re.compile(re.escape(open_) + '|' + re.escape(close)).finditer(text, start):
        depth += 1 if m.group(0) == open_ else -1
        if depth == 0:
            return m.start()
    raise _Unreadable('an unterminated list')


def _numbers(text: str, dtype=float) -> np.ndarray:
    cleaned = text.replace('(', ' ').replace(')', ' ')
    return np.array(cleaned.split(), dtype=dtype)


_EMPTY_BINARY = re.compile(r'\s*(?:List<\w+>\s*)?0(?=\s*(?:;|$))')


def _blobValues(blob: tuple, width: int, what: str, dtype) -> np.ndarray:
    kind, data = blob
    npType, ncomp = _BINARY_ELEMENT[kind]
    if ncomp != width:
        raise _Unreadable(f'{what}: a binary list of {kind} values where {width}-component values are expected')
    values = np.frombuffer(data, dtype=npType).astype(dtype)
    return values.reshape(-1, width) if width > 1 else values


def _listAt(text: str, pos: int, width: int, what: str, dtype=float, blobs=()) -> tuple:
    """(array, end) of the list starting at ``pos``: ``N ( ... )``, ``List<T> N ( ... )``
    or the compact uniform form ``N{value}``. A vector list has shape (N, 3).
    In a binary file the brackets hold a placeholder for an entry of ``blobs``;
    an empty binary list is a bare ``0``."""
    m = _LIST_START.match(text, pos)
    if not m:
        z = _EMPTY_BINARY.match(text, pos)
        if z:
            empty = np.zeros((0, width) if width > 1 else 0, dtype=dtype)
            return empty, z.end()
    if not m:
        raise _Unreadable(f'{what}: no list found')
    count = int(m.group(1)) if m.group(1) is not None else None
    if m.group(2) == '{':
        end = text.index('}', m.end())
        value = _numbers(text[m.end():end], dtype)
        if count is None or value.size != width:
            raise _Unreadable(f'{what}: unreadable uniform list')
        arr = np.tile(value, (count, 1)) if width > 1 else np.full(count, value[0], dtype=dtype)
        return arr, end + 1
    open_at = m.end() - 1
    end = _matching(text, open_at, '(', ')')
    inner = text[open_at + 1:end]
    if inner.startswith(_BLOB):
        values = _blobValues(blobs[int(inner.strip(_BLOB))], width, what, dtype)
        if count is not None and len(values) != count:
            raise _Unreadable(f'{what}: the list says {count} entries but holds {len(values)}')
        return values, end + 1
    values = _numbers(inner, dtype)
    if width > 1:
        if values.size % width:
            raise _Unreadable(f'{what}: the list is not made of {width}-vectors')
        values = values.reshape(-1, width)
    if count is not None and len(values) != count:
        raise _Unreadable(f'{what}: the list says {count} entries but holds {len(values)}')
    return values, end + 1


def _uniformValue(text: str, width: int, what: str) -> np.ndarray:
    values = _numbers(text)
    if values.size != width:
        raise _Unreadable(f'{what}: unreadable uniform value {text.strip()!r}')
    return values


def _fieldEntry(text: str, keyword: str, width: int, what: str, blobs=()):
    """(uniform value | None, list | None) of ``<keyword> uniform v;`` or
    ``<keyword> nonuniform List<T> N (...);`` searched from the start of ``text``."""
    m = re.search(r'\b' + keyword + r'\s+(uniform|nonuniform)\b', text)
    if not m:
        raise _Unreadable(f'{what}: no {keyword} entry')
    if m.group(1) == 'uniform':
        end = text.index(';', m.end())
        return _uniformValue(text[m.end():end], width, what), None
    values, _end = _listAt(text, m.end(), width, what, blobs=blobs)
    return None, values


def _dimensions(header: dict, body: str) -> Optional[tuple]:
    m = re.search(r'\bdimensions\s*\[([^\]]*)\]', body)
    if not m:
        return None
    parts = m.group(1).split()
    try:
        dims = tuple(int(round(float(p))) for p in parts)
    except ValueError:
        compact = m.group(1).replace(' ', '')
        return {'kg/s': MASS_FLUX_DIMS, 'm^3/s': VOLUME_FLUX_DIMS}.get(compact)
    return (dims + (0,) * 7)[:7] if len(dims) in (5, 7) else None


def _boundaryFieldBlocks(body: str) -> dict:
    """{patch name or quoted pattern: entry body} of a field's boundaryField."""
    m = re.search(r'\bboundaryField\s*\{', body)
    if not m:
        return {}
    end = _matching(body, m.end() - 1, '{', '}')
    block = body[m.end():end]
    out, pos = {}, 0
    entry = re.compile(r'\s*("[^"]*"|[^\s{};]+)\s*\{')
    while True:
        em = entry.match(block, pos)
        if not em:
            break
        close = _matching(block, em.end() - 1, '{', '}')
        out[em.group(1)] = block[em.end():close]
        pos = close + 1
    return out


def _patchEntry(blocks: dict, patch: str) -> Optional[str]:
    if patch in blocks:
        return blocks[patch]
    for key, value in blocks.items():
        if key.startswith('"') and re.fullmatch(key.strip('"'), patch):
            return value
    return None


# ---------------------------------------------------------------------------
# Mesh
# ---------------------------------------------------------------------------


@dataclass
class _Patch:
    name: str
    type: str
    nFaces: int
    startFace: int


@dataclass
class _Mesh:
    owner: np.ndarray
    neighbour: np.ndarray
    faceCentres: np.ndarray
    faceAreas: np.ndarray
    cellCentres: np.ndarray
    cellVolumes: np.ndarray
    patches: list

    @property
    def nCells(self) -> int:
        return len(self.cellVolumes)

    @property
    def nInternalFaces(self) -> int:
        return len(self.neighbour)


def _readFaces(path: Path) -> list:
    header, body, blobs = _readFoamFile(path, 'polyMesh/faces')
    if header.get('class') == 'faceCompactList':
        offsets, end = _listAt(body, 0, 1, 'polyMesh/faces', dtype=np.int64, blobs=blobs)
        labels, _ = _listAt(body, end, 1, 'polyMesh/faces', dtype=np.int64, blobs=blobs)
        return [labels[offsets[i]:offsets[i + 1]] for i in range(len(offsets) - 1)]
    if blobs:
        raise _Unreadable('polyMesh/faces: a binary faceList (v13 writes faceCompactList); '
                          'rewrite the mesh with foamFormatConvert')
    m = _LIST_START.match(body)
    if not m or m.group(2) != '(':
        raise _Unreadable('polyMesh/faces: no face list found')
    open_at = m.end() - 1
    end = _matching(body, open_at, '(', ')')
    ints = _numbers(body[open_at + 1:end], np.int64)
    faces, i = [], 0
    while i < len(ints):
        k = int(ints[i])
        faces.append(ints[i + 1:i + 1 + k])
        i += 1 + k
    if m.group(1) is not None and len(faces) != int(m.group(1)):
        raise _Unreadable(f'polyMesh/faces: the list says {m.group(1)} faces but holds {len(faces)}')
    return faces


def _readLabels(path: Path, what: str) -> np.ndarray:
    _h, body, blobs = _readFoamFile(path, what)
    values, _ = _listAt(body, 0, 1, what, dtype=np.int64, blobs=blobs)
    return values


def _readBoundary(path: Path) -> list:
    _h, body, _blobs = _readFoamFile(path, 'polyMesh/boundary')
    patches = []
    for name, entry in re.findall(r'([^\s{}();]+)\s*\{([^}]*)\}', body):
        def get(key, default=None):
            km = re.search(r'\b' + key + r'\s+([^;]+);', entry)
            return km.group(1).strip() if km else default
        try:
            patches.append(_Patch(name, get('type', 'patch'), int(get('nFaces')), int(get('startFace'))))
        except (TypeError, ValueError):
            raise _Unreadable(f'polyMesh/boundary: patch {name} has no nFaces / startFace')
    return patches


def _faceGeometry(points: np.ndarray, faces: list) -> tuple:
    nFaces = len(faces)
    centres = np.zeros((nFaces, 3))
    areas = np.zeros((nFaces, 3))
    sizes = np.array([len(f) for f in faces], dtype=np.int64)
    for k in np.unique(sizes):
        idx = np.nonzero(sizes == k)[0]
        P = points[np.array([faces[i] for i in idx], dtype=np.int64)]      # (n, k, 3)
        if k == 3:
            areas[idx] = 0.5 * np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
            centres[idx] = P.mean(axis=1)
            continue
        c0 = P.mean(axis=1)
        Pn = np.roll(P, -1, axis=1)
        triN = np.cross(Pn - P, c0[:, None, :] - P)                          # 2 x triangle area vectors
        triC = (P + Pn + c0[:, None, :]) / 3.0
        mag = np.linalg.norm(triN, axis=2)
        sumA = mag.sum(axis=1)
        safe = np.where(sumA > 0, sumA, 1.0)
        centres[idx] = np.where((sumA > 0)[:, None], (mag[..., None] * triC).sum(axis=1) / safe[:, None], c0)
        areas[idx] = 0.5 * triN.sum(axis=1)
    return centres, areas


def _cellGeometry(owner, neighbour, faceCentres, faceAreas) -> tuple:
    nInt = len(neighbour)
    nCells = int(max(owner.max(initial=-1), neighbour.max(initial=-1))) + 1
    cSum = np.zeros((nCells, 3))
    count = np.zeros(nCells)
    np.add.at(cSum, owner, faceCentres)
    np.add.at(cSum, neighbour, faceCentres[:nInt])
    np.add.at(count, owner, 1.0)
    np.add.at(count, neighbour, 1.0)
    cEst = cSum / np.maximum(count, 1.0)[:, None]
    pyrO = np.einsum('ij,ij->i', faceAreas, faceCentres - cEst[owner])
    pyrN = np.einsum('ij,ij->i', faceAreas[:nInt], cEst[neighbour] - faceCentres[:nInt])
    vol3 = np.zeros(nCells)
    ctr = np.zeros((nCells, 3))
    np.add.at(vol3, owner, pyrO)
    np.add.at(vol3, neighbour, pyrN)
    np.add.at(ctr, owner, pyrO[:, None] * (0.75 * faceCentres + 0.25 * cEst[owner]))
    np.add.at(ctr, neighbour, pyrN[:, None] * (0.75 * faceCentres[:nInt] + 0.25 * cEst[neighbour]))
    safe = np.where(np.abs(vol3) > 1e-300, vol3, 1.0)
    centres = np.where((np.abs(vol3) > 1e-300)[:, None], ctr / safe[:, None], cEst)
    return centres, np.abs(vol3) / 3.0


def _regionPath(base: Path, region: str) -> Path:
    return base / region if region else base


def _isDecomposed(case: Path) -> bool:
    return any(p.is_dir() for p in case.glob('processor*'))


# FA-A81-7: the last mesh read is kept, keyed on the files it came from, so a
# threshold or region change and the second (Standard) read of a Hybrid run do
# not read the whole mesh again. One entry only: memory stays one mesh.
_meshCache = {'key': None, 'value': None}


def _stamp(path: Path):
    try:
        st = path.stat()
    except OSError:
        return (str(path), None)
    return (str(path), st.st_mtime_ns, st.st_size)


def _readMesh(case: Path, time: str, region: str) -> tuple:
    """(mesh, notes), from the cache when the mesh files are unchanged."""
    meshDir = _regionPath(case / 'constant', region) / 'polyMesh'
    moved = _regionPath(case / time, region) / 'polyMesh' / 'points'
    key = tuple(_stamp(p) for p in (
        moved, moved.with_name('points.gz'), meshDir / 'points', meshDir / 'faces',
        meshDir / 'owner', meshDir / 'neighbour', meshDir / 'boundary'))
    if _meshCache['key'] == key:
        mesh, notes = _meshCache['value']
        return mesh, list(notes)
    mesh, notes = _readMeshUncached(case, time, region)
    _meshCache['key'], _meshCache['value'] = key, (mesh, tuple(notes))
    return mesh, notes


def _readMeshUncached(case: Path, time: str, region: str) -> tuple:
    """(mesh, notes). Raises _Unreadable with the reason."""
    meshDir = _regionPath(case / 'constant', region) / 'polyMesh'
    if not meshDir.is_dir():
        if _isDecomposed(case):
            raise _Unreadable('the case exists only decomposed (processor* folders, no reconstructed '
                              f'{meshDir.relative_to(case).as_posix()}); reconstruct it first')
        raise _Unreadable(f'no mesh: {meshDir.as_posix()} does not exist')
    notes = []
    points = meshDir / 'points'
    moved = _regionPath(case / time, region) / 'polyMesh' / 'points'
    if moved.is_file() or moved.with_name('points.gz').is_file():
        points = moved
        notes.append(f'mesh points read from {time}/polyMesh (moved mesh)')
    _h, body, blobs = _readFoamFile(points, 'polyMesh/points')
    pts, _ = _listAt(body, 0, 3, 'polyMesh/points', blobs=blobs)
    faces = _readFaces(meshDir / 'faces')
    owner = _readLabels(meshDir / 'owner', 'polyMesh/owner')
    neighbour = _readLabels(meshDir / 'neighbour', 'polyMesh/neighbour')
    patches = _readBoundary(meshDir / 'boundary')
    if len(owner) != len(faces):
        raise _Unreadable(f'polyMesh/owner has {len(owner)} entries for {len(faces)} faces')
    if len(faces) and (min(int(f.min()) for f in faces if len(f)) < 0
                       or max(int(f.max()) for f in faces if len(f)) >= len(pts)):
        raise _Unreadable('polyMesh/faces refers to a point that polyMesh/points does not hold')
    fc, fa = _faceGeometry(pts, faces)
    cc, cv = _cellGeometry(owner, neighbour, fc, fa)
    return _Mesh(owner, neighbour, fc, fa, cc, cv, patches), notes


def _fieldPath(case: Path, time: str, region: str, name: str) -> Path:
    timeDir = _regionPath(case / time, region)
    if not (case / time).is_dir():
        if _isDecomposed(case) and (case / 'processor0' / time).is_dir():
            raise _Unreadable(f'{name}: time {time} exists only in the decomposed case; reconstruct it first')
        raise _Unreadable(f'{name}: time directory {time} does not exist')
    return timeDir / name


# ---------------------------------------------------------------------------
# Quantities
# ---------------------------------------------------------------------------


def _unknown(unit: str, reason: str) -> DiagnosticValue:
    return DiagnosticValue(None, unit, reason)


def weightedPercentile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    """The smallest value v for which the entries <= v hold at least q percent
    of the total weight (always one of the values)."""
    order = np.argsort(values, kind='stable')
    cum = np.cumsum(weights[order])
    target = q / 100.0 * cum[-1]
    i = int(np.searchsorted(cum, target * (1.0 - 1e-12), side='left'))
    return float(values[order][min(i, len(order) - 1)])


def _readU(case, time, region, mesh) -> np.ndarray:
    header, body, blobs = _readFoamFile(_fieldPath(case, time, region, 'U'), 'U')
    uniform, values = _fieldEntry(body, 'internalField', 3, 'U', blobs)
    if uniform is not None:
        return np.tile(uniform, (mesh.nCells, 1))
    if len(values) != mesh.nCells:
        raise _Unreadable(f'U holds {len(values)} cell values for {mesh.nCells} cells')
    return values


def _readPhi(case, time, region, mesh) -> tuple:
    """(internal face fluxes, {patch: array | reason str}, dimensions | None)."""
    header, body, blobs = _readFoamFile(_fieldPath(case, time, region, 'phi'), 'phi')
    dims = _dimensions(header, body)
    uniform, values = _fieldEntry(body, 'internalField', 1, 'phi', blobs)
    internal = np.full(mesh.nInternalFaces, uniform[0]) if uniform is not None else values
    if len(internal) != mesh.nInternalFaces:
        raise _Unreadable(f'phi holds {len(internal)} internal face values for {mesh.nInternalFaces} faces')
    blocks = _boundaryFieldBlocks(body)
    patches = {}
    for p in mesh.patches:
        if p.type == 'empty':
            continue
        entry = _patchEntry(blocks, p.name)
        if entry is None:
            patches[p.name] = f'phi has no entry for patch {p.name}'
            continue
        try:
            pu, pv = _fieldEntry(entry, 'value', 1, f'phi on patch {p.name}', blobs)
        except _Unreadable as e:
            patches[p.name] = str(e)
            continue
        arr = np.full(p.nFaces, pu[0]) if pu is not None else pv
        if len(arr) != p.nFaces:
            patches[p.name] = f'phi on patch {p.name} holds {len(arr)} values for {p.nFaces} faces'
            continue
        patches[p.name] = arr
    return internal, patches, dims


def _fluxUnit(dims) -> tuple:
    if dims == VOLUME_FLUX_DIMS:
        return VOLUME_FLUX_UNIT, 'volume'
    if dims == MASS_FLUX_DIMS:
        return MASS_FLUX_UNIT, 'mass'
    return '', 'unknown'


def _nonEmptyBoundary(mesh) -> list:
    return [p for p in mesh.patches if p.type != 'empty']


def _courantFromPhi(mesh, internal, patches, factor) -> np.ndarray:
    total = np.zeros(mesh.nCells)
    a = np.abs(internal)
    np.add.at(total, mesh.owner[:mesh.nInternalFaces], a)
    np.add.at(total, mesh.neighbour, a)
    for p in _nonEmptyBoundary(mesh):
        sl = slice(p.startFace, p.startFace + p.nFaces)
        np.add.at(total, mesh.owner[sl], np.abs(patches[p.name]))
    return 0.5 * total / mesh.cellVolumes * factor


def _courantFromU(mesh, U, dt) -> np.ndarray:
    total = np.zeros(mesh.nCells)
    nInt = mesh.nInternalFaces
    Sf = mesh.faceAreas
    own = mesh.owner
    np.add.at(total, own[:nInt], np.abs(np.einsum('ij,ij->i', U[own[:nInt]], Sf[:nInt])))
    np.add.at(total, mesh.neighbour, np.abs(np.einsum('ij,ij->i', U[mesh.neighbour], Sf[:nInt])))
    for p in _nonEmptyBoundary(mesh):
        sl = slice(p.startFace, p.startFace + p.nFaces)
        np.add.at(total, own[sl], np.abs(np.einsum('ij,ij->i', U[own[sl]], Sf[sl])))
    return 0.5 * dt * total / mesh.cellVolumes


def _location(mesh, i) -> tuple:
    return tuple(float(v) for v in mesh.cellCentres[i])


def diagnose(caseDir, time: str, region: str = '', *, speedThreshold: Optional[float] = None,
             deltaT: Optional[float] = None, density: Optional[float] = None) -> InitDiagnostics:
    """Diagnostics of ``<caseDir>/<time>[/<region>]`` on the reconstructed mesh.

    ``speedThreshold`` [m/s] sets the "volume above"; ``deltaT`` [s] the
    Courant number; ``density`` [kg/m³] turns a mass-flux ``phi`` into a
    volume flux for the Courant number. Never raises for a case it cannot
    read: the quantities are None with a reason."""
    case = Path(caseDir)
    time = str(time)
    notes = []

    def result(**kw):
        base = dict(caseDir=str(caseDir), time=time, region=region, speedThreshold=speedThreshold,
                    deltaT=deltaT, notes=tuple(notes))
        base.update(kw)
        return InitDiagnostics(**base)

    try:
        mesh, meshNotes = _readMesh(case, time, region)
        notes.extend(meshNotes)
    except (_Unreadable, OSError, ValueError, IndexError) as e:
        reason = f'mesh unreadable: {e}'
        speed = _unknown(SPEED_UNIT, reason)
        return result(cellCount=None, totalVolume=_unknown(VOLUME_UNIT, reason),
                      speedP50=speed, speedP95=speed, speedP99=speed, peakSpeed=speed, peakLocation=None,
                      volumeAbove=_unknown(VOLUME_UNIT, reason), fractionAbove=_unknown(PERCENT_UNIT, reason),
                      patchFluxes=(), netFlux=_unknown('', reason),
                      courantMax=_unknown(COURANT_UNIT, reason), courantLocation=None)

    V = mesh.cellVolumes
    totalV = float(V.sum())
    emptyPatches = [p.name for p in mesh.patches if p.type == 'empty']
    if emptyPatches:
        notes.append('empty patches carry no flux and are left out of the balance: ' + ', '.join(emptyPatches))

    # --- speed ---------------------------------------------------------
    U, uReason = None, ''
    try:
        U = _readU(case, time, region, mesh)
    except (_Unreadable, OSError, ValueError, IndexError) as e:
        uReason = str(e)
    if U is not None and mesh.nCells == 0:
        U, uReason = None, 'the mesh has no cells'
    if U is not None and not np.all(np.isfinite(U)):
        U, uReason = None, 'U holds non-finite values'
    if U is not None:
        speeds = np.linalg.norm(U, axis=1)
        p50, p95, p99 = (DiagnosticValue(weightedPercentile(speeds, V, q), SPEED_UNIT) for q in PERCENTILES)
        iPeak = int(np.argmax(speeds))
        peak = DiagnosticValue(float(speeds[iPeak]), SPEED_UNIT)
        peakLocation = _location(mesh, iPeak)
        if speedThreshold is None:
            volumeAbove = _unknown(VOLUME_UNIT, 'no speed threshold given')
            fractionAbove = _unknown(PERCENT_UNIT, 'no speed threshold given')
        else:
            above = float(V[speeds > float(speedThreshold)].sum())
            volumeAbove = DiagnosticValue(above, VOLUME_UNIT)
            fractionAbove = (DiagnosticValue(100.0 * above / totalV, PERCENT_UNIT) if totalV > 0
                             else _unknown(PERCENT_UNIT, 'the region has no volume'))
    else:
        p50 = p95 = p99 = peak = _unknown(SPEED_UNIT, uReason)
        peakLocation = None
        volumeAbove = _unknown(VOLUME_UNIT, uReason)
        fractionAbove = _unknown(PERCENT_UNIT, uReason)

    # --- flux balance --------------------------------------------------
    phi, phiReason = None, ''
    try:
        phi = _readPhi(case, time, region, mesh)
    except (_Unreadable, OSError, ValueError, IndexError) as e:
        phiReason = str(e)
    fluxes = []
    if phi is not None:
        internal, patchValues, dims = phi
        unit, kind = _fluxUnit(dims)
        if kind == 'unknown':
            notes.append('phi has no recognised flux dimensions; the flux unit is unknown')
        for p in _nonEmptyBoundary(mesh):
            v = patchValues[p.name]
            if isinstance(v, str):
                fluxes.append(PatchFlux(p.name, p.type, None, unit, v))
            else:
                fluxes.append(PatchFlux(p.name, p.type, float(v.sum()), unit))
        missing = [f.patch for f in fluxes if f.flux is None]
        if missing:
            net = _unknown(unit, 'phi is unknown on patch(es) ' + ', '.join(missing))
        else:
            net = DiagnosticValue(float(sum(f.flux for f in fluxes)), unit)
    else:
        unit, kind = '', 'unknown'
        fluxes = [PatchFlux(p.name, p.type, None, '', phiReason) for p in _nonEmptyBoundary(mesh)]
        net = _unknown('', phiReason)

    # --- Courant number ------------------------------------------------
    courant, courantLocation = None, None
    if deltaT is None:
        courant = _unknown(COURANT_UNIT, 'no time step given')
    elif not float(deltaT) > 0:
        courant = _unknown(COURANT_UNIT, f'the time step {deltaT} is not positive')
    elif mesh.nCells == 0:
        courant = _unknown(COURANT_UNIT, 'the mesh has no cells')
    else:
        dt = float(deltaT)
        why = ''
        if phi is None:
            why = f'phi unavailable ({phiReason})'
        elif any(f.flux is None for f in fluxes):
            why = 'phi is unknown on some patches'
        elif kind == 'mass' and density is None:
            why = 'phi is a mass flux and no density was given'
        elif kind == 'mass' and not float(density) > 0:
            why = f'the density {density} is not positive'
        elif kind == 'unknown':
            why = 'phi has no recognised flux dimensions'
        if not why:
            factor = dt / float(density) if kind == 'mass' else dt
            co = _courantFromPhi(mesh, phi[0], phi[1], factor)
            i = int(np.argmax(co))
            courant = DiagnosticValue(float(co[i]), COURANT_UNIT)
            courantLocation = _location(mesh, i)
        elif U is not None:
            co = _courantFromU(mesh, U, dt)
            i = int(np.argmax(co))
            courant = DiagnosticValue(float(co[i]), COURANT_UNIT,
                                      f'estimate from the cell velocity and face areas: {why}', estimate=True)
            courantLocation = _location(mesh, i)
        else:
            courant = _unknown(COURANT_UNIT, f'{why}; U unavailable ({uReason})')

    return result(cellCount=mesh.nCells, totalVolume=DiagnosticValue(totalV, VOLUME_UNIT),
                  speedP50=p50, speedP95=p95, speedP99=p99, peakSpeed=peak, peakLocation=peakLocation,
                  volumeAbove=volumeAbove, fractionAbove=fractionAbove,
                  patchFluxes=tuple(fluxes), netFlux=net, courantMax=courant, courantLocation=courantLocation)


# ---------------------------------------------------------------------------
# Standard / Hybrid comparison
# ---------------------------------------------------------------------------


def _row(label: str, a: DiagnosticValue, b: DiagnosticValue) -> CompareRow:
    if a.estimate or b.estimate:
        label += ' (estimate)'
    return CompareRow(label, a.value, b.value, a.unit or b.unit)


def compare(standard: InitDiagnostics, hybrid: InitDiagnostics) -> list:
    """The two results side by side: [CompareRow(label, standard, hybrid, unit)].

    A value is None where that result does not know it; the reason is on the
    result itself. A patch present in only one result has None on the other side."""
    threshold = standard.speedThreshold if standard.speedThreshold is not None else hybrid.speedThreshold
    above = f' |U| > {threshold:g} m/s' if threshold is not None else ' threshold'
    rows = [
        _row('Speed P50', standard.speedP50, hybrid.speedP50),
        _row('Speed P95', standard.speedP95, hybrid.speedP95),
        _row('Speed P99', standard.speedP99, hybrid.speedP99),
        _row('Peak speed', standard.peakSpeed, hybrid.peakSpeed),
        _row('Volume above' + above, standard.volumeAbove, hybrid.volumeAbove),
        _row('Volume fraction above' + above, standard.fractionAbove, hybrid.fractionAbove),
        _row('Net boundary flux', standard.netFlux, hybrid.netFlux),
        _row('Maximum Courant number', standard.courantMax, hybrid.courantMax),
    ]
    sPatches = {f.patch: f for f in standard.patchFluxes}
    hPatches = {f.patch: f for f in hybrid.patchFluxes}
    for name in list(sPatches) + [n for n in hPatches if n not in sPatches]:
        s, h = sPatches.get(name), hPatches.get(name)
        unit = (s.unit if s else '') or (h.unit if h else '')
        rows.append(CompareRow(f'Flux through {name}', s.flux if s else None, h.flux if h else None, unit))
    return rows


__all__ = ['DiagnosticValue', 'PatchFlux', 'InitDiagnostics', 'CompareRow', 'diagnose', 'compare',
           'weightedPercentile']
