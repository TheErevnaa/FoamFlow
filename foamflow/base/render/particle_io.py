# -*- coding: utf-8 -*-
"""Project-native reader for OpenFOAM particle (Lagrangian) output.

Graphics fix plan W1-D (GFX-009/012, D-20). Lane 0.5 measured that the installed
VTK reads no OpenFOAM 13 particle output, so particles are read here, directly
from the case files, with numpy only (no vtk, no Qt).

Supported (each one checked against OpenFOAM 13 output in
``tests/test_gfx_particle_capability.py`` / ``tests/test_gfx_particle_reader.py``):

* legacy ``<t>/lagrangian/<cloud>/positions`` (class ``IOPosition``): one
  record ``(b0 b1 b2 b3) celli tetFacei tetPti`` per particle, ASCII or binary;
* pre-OpenFOAM-5 ``positions`` records ``(x y z) celli`` (genuine xyz);
* v13 ``<t>/Lagrangian/<cloud>/{coordinates,cell,face,faceTri}`` with the
  fields stored as ``LagrangianField`` dictionaries, ASCII or binary;
* counted lists ``N(...)``, uniform lists ``N{v}``, empty ``0()`` and the bare
  binary ``0``; ``.gz`` compressed files; ``arch "label=64 scalar=32"`` sizes;
* decomposed cases: ``processor<N>/<t>/...`` merged in processor order, every
  field kept aligned with its particle.

Barycentric coordinates are converted to xyz with the OpenFOAM 13 tet
decomposition (``tetIndices::faceTriIs``): the tet of a particle is
``(cellCentre, p[f[base]], p[f[facePt]], p[f[otherPt]])`` with
``facePt = (tetPt + base) % n``, ``otherPt = (facePt + 1) % n``, the last two
swapped when the particle's cell is not the face owner, and
``x = sum_i b_i * v_i``. Face/cell centres follow ``face::areaAndCentre`` and
``primitiveMesh::makeCellCentresAndVols``; the face base points follow
``polyMeshTetDecomposition::findFaceBasePts`` with ``minTetQuality = small^2``.

Barycentric weights are NEVER returned as xyz: anything this module cannot
convert raises :class:`ParticleFormatError` naming the limitation.

Known limitation (documented, not silent): on a ``cyclic`` patch face the base
point is chosen from the owner side only (OpenFOAM also tests the transformed
neighbour cell); on a hex/prism mesh both choose base point 0.
"""
from __future__ import annotations

import gzip
import logging
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# OpenFOAM constants (src/OpenFOAM/primitives/Scalar/doubleScalar/doubleScalar.H)
_SMALL = 1.0e-15
_VSMALL = 1.0e-300
_ROOT_VSMALL = 1.0e-150
_GREAT = 1.0e15
MIN_TET_QUALITY = _SMALL * _SMALL      # polyMeshTetDecomposition::minTetQuality

LEGACY_DIR = 'lagrangian'
V13_DIR = 'Lagrangian'
CLOUD_PARENTS = (LEGACY_DIR, V13_DIR)
V13_POSITION_FILES = ('coordinates', 'cell', 'face', 'faceTri')
_POSITION_FILES = {'positions', *V13_POSITION_FILES}

NO_IDS_NOTE = ('OpenFOAM v13 Lagrangian output stores no particle ids (origId/origProcId): '
               'particle tracks cannot be stitched by id from this output.')


class ParticleFormatError(ValueError):
    """Particle data this reader cannot convert. The message names the limitation
    and, where one exists, the conversion that makes the data readable."""


class ReadCancelled(Exception):
    """A newer request replaced this read (GH R3D, D-P4). Not a format error."""


def _checkCancelled(cancelled) -> None:
    if cancelled is not None and cancelled():
        raise ReadCancelled()


# ====================================================================== #
# file level
# ====================================================================== #
def findFoamFile(directory: Path, name: str) -> Optional[Path]:
    """``<dir>/<name>`` or its ``.gz`` twin (writeCompression on)."""
    p = Path(directory) / name
    if p.is_file():
        return p
    gz = Path(directory) / (name + '.gz')
    return gz if gz.is_file() else None


def readFoamBytes(path: Path) -> bytes:
    path = Path(path)
    raw = path.read_bytes()
    if path.suffix == '.gz' or raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)
    return raw


_HDR = re.compile(rb'FoamFile\s*\{(.*?)\}', re.S)
_WS_COMMENTS = re.compile(rb'(?:\s|/\*.*?\*/|//[^\n]*)*', re.S)
_NUMBER = re.compile(rb'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[-+]?(?:nan|inf)', re.I)


def parseHeader(raw: bytes) -> Tuple[Dict[str, str], int]:
    """FoamFile dictionary entries and the byte offset just after it."""
    m = _HDR.search(raw, 0, 8192 if len(raw) > 8192 else len(raw))
    if not m:
        m = _HDR.search(raw)
    if not m:
        return {}, 0
    hdr = {}
    text = re.sub(r'//[^\n]*', '', m.group(1).decode('latin-1'))
    # OpenFOAM writes ``arch "LSB;label=32;scalar=64";`` -- the ';' inside the
    # quotes are not entry terminators, so split on unquoted ';' only.
    for entry in re.finditer(r'(?:"[^"]*"|[^";])+', text):
        parts = entry.group(0).strip().split(None, 1)
        if len(parts) == 2:
            hdr[parts[0]] = parts[1].strip().strip('"')
    return hdr, m.end()


def _sizes(hdr: Dict[str, str]) -> Tuple[int, int]:
    """(label bytes, scalar bytes) from the header ``arch`` entry."""
    arch = hdr.get('arch', '')
    lm = re.search(r'label\s*=\s*(\d+)', arch)
    sm = re.search(r'scalar\s*=\s*(\d+)', arch)
    lb = 8 if (lm and lm.group(1) == '64') else 4
    sb = {'32': 4, '64': 8, '128': 16}.get(sm.group(1), 8) if sm else 8
    if sb == 16:
        raise ParticleFormatError(
            'binary file written with 128-bit scalars (arch "scalar=128") is not supported; '
            'rewrite it with foamFormatConvert in an ASCII or 64-bit build')
    return lb, sb


def _isBinary(hdr: Dict[str, str]) -> bool:
    return hdr.get('format', 'ascii').strip().lower() == 'binary'


def _stripCommentsAll(b: bytes) -> bytes:
    b = re.sub(rb'/\*.*?\*/', b'', b, flags=re.S)
    return re.sub(rb'//[^\n]*', b'', b)


_COMMENT_EDGE = 65536


def _stripComments(b: bytes) -> bytes:
    """``b`` without ``/* */`` and ``//`` comments.

    OpenFOAM writes comments only around the data (the separator line after
    the header and the closing line), so a large body is stripped in its first
    and last ``_COMMENT_EDGE`` bytes when the bytes between them hold no
    ``/`` or ``*`` at all; the result is the same as stripping it whole,
    without running the regular expressions over the data (GH R3D, D-P4)."""
    if b'/*' not in b and b'//' not in b:
        return b
    size = len(b)
    if size > 4 * _COMMENT_EDGE:
        nl = b.find(b'\n', _COMMENT_EDGE)
        headEnd = nl + 1 if nl >= 0 else size
        tailStart = max(headEnd, size - _COMMENT_EDGE)
        if (b.find(b'/', headEnd, tailStart) < 0 and b.find(b'*', headEnd, tailStart) < 0):
            head = _stripCommentsAll(b[:headEnd])
            if b'/*' not in head:      # no block comment runs on past the head
                return head + b[headEnd:tailStart] + _stripCommentsAll(b[tailStart:])
    return _stripCommentsAll(b)


_COUNT_OPEN = re.compile(rb'(\d+)\s*([({])')
_BARE_ZERO = re.compile(rb'0(?=\s|;|$)')


def _locateList(body: bytes, pos: int, where: str = ''):
    """At ``pos`` (whitespace/comments allowed) expect ``N(`` / ``N{`` / bare ``0``.

    Returns (count, bracket, index just after the bracket)."""
    pos = _WS_COMMENTS.match(body, pos).end()
    m = _COUNT_OPEN.match(body, pos)
    if m:
        return int(m.group(1)), m.group(2), m.end()
    z = _BARE_ZERO.match(body, pos)
    if z:                         # binary empty list: a bare count, no brackets
        return 0, b'(', z.end()
    raise ParticleFormatError(
        f'{where}: expected a counted list "N(...)" or "N{{value}}" but found '
        f'{body[pos:pos + 30]!r}')


_DT = {('f', 8): '<f8', ('f', 4): '<f4', ('i', 4): '<i4', ('i', 8): '<i8'}


def _dtype(kind: str, hdr) -> Tuple[str, int]:
    lb, sb = _sizes(hdr)
    size = lb if kind == 'i' else sb
    return _DT[(kind, size)], size


#: bytes per numpy text-parse call: each call holds the GIL, so a large list is
#: parsed in pieces and a GUI thread waiting for the GIL runs in between.
_ASCII_CHUNK = 1 << 20
_SPACE_CHARS = b' \t\r\n\v\f'
_NUMBER_CHARS = b'0123456789.+-eEnaifNAIF' + _SPACE_CHARS
_NOT_NUMBER = re.compile(rb'[^0-9.+\-eEnaifNAIF\s]')
_NO_BRACKETS = bytes.maketrans(b'()', b'  ')


def _asciiNumbersFast(body: bytes, start: int, count: int) -> Optional[np.ndarray]:
    """``_asciiNumbers`` with numpy's text parser, or None when the text holds
    anything but plain numbers before ``count`` of them are read (the caller
    then uses the regular-expression reader). Same values: both parsers round
    each decimal string correctly to the nearest double (GH R3D, D-P4)."""
    parts = []
    got = 0
    pos = start
    size = len(body)
    while got < count and pos < size:
        end = min(size, pos + _ASCII_CHUNK)
        while end < size and body[end] not in _SPACE_CHARS:
            end += 1                      # never split a number between two pieces
        piece = body[pos:end].translate(_NO_BRACKETS)
        stop = None
        if piece.translate(None, _NUMBER_CHARS):
            stop = _NOT_NUMBER.search(piece).start()   # first byte that is no part of a number
            piece = piece[:stop]
        space = np.frombuffer(piece, np.uint8) <= 32  # the only bytes <= 32 left are spaces
        words = int(np.count_nonzero(~space[1:] & space[:-1])) + int(len(space) > 0 and not space[0])
        values = np.fromstring(piece, dtype=np.float64, sep=' ') if words else np.zeros(0)
        if len(values) != words:
            return None                   # a word numpy did not read as one number
        parts.append(values)
        got += words
        if stop is not None:
            break
        pos = end
    if got < count:
        return None
    out = np.concatenate(parts) if len(parts) != 1 else parts[0]
    return out[:count]


def _asciiNumbers(body: bytes, start: int, count: int, where: str) -> np.ndarray:
    """The first ``count`` numbers from ``body[start:]`` (brackets ignored)."""
    if count == 0:
        return np.zeros(0)
    fast = _asciiNumbersFast(body, start, count)
    if fast is not None:
        return fast
    out = []
    got = 0
    for m in _NUMBER.finditer(body, start):
        out.append(m.group(0))
        got += 1
        if got == count:
            break
    if got < count:
        raise ParticleFormatError(f'{where}: list holds {got} numbers, {count} expected')
    return np.asarray(out).astype(np.float64)


def readFoamList(path: Path, ncomp: int = 1, kind: str = 'f',
                 expected: Optional[int] = None, raw: Optional[bytes] = None) -> np.ndarray:
    """Read one counted list (plain list file or a field's ``internalField``).

    ``ncomp`` components per element; ``kind`` 'f' (scalar) or 'i' (label).
    ``expected`` is the element count, required only for ``internalField uniform v``.
    Returns float64 (or int64) of shape (n,) or (n, ncomp)."""
    where = str(path)
    if raw is None:
        raw = readFoamBytes(path)
    hdr, end = parseHeader(raw)
    body = raw[end:]
    binary = _isBinary(hdr)
    if not binary:
        body = _stripComments(body)

    pos = 0
    fm = re.compile(rb'internalField\s+(nonuniform|uniform)\s*').search(body)
    if fm:
        if fm.group(1) == b'uniform':
            if expected is None:
                raise ParticleFormatError(f'{where}: uniform internalField without a particle count')
            if binary and ncomp > 1:
                # a binary uniform vector is written as raw bytes inside ( )
                dt, size = _dtype(kind, hdr)
                s = body.index(b'(', fm.end()) + 1
                val = np.frombuffer(body, dtype=dt, count=ncomp, offset=s).astype(
                    np.int64 if kind == 'i' else np.float64)
            else:
                val = _asciiNumbers(body, fm.end(), ncomp, where)
            arr = np.tile(val.reshape(1, ncomp), (expected, 1))
            arr = arr.astype(np.int64) if kind == 'i' else arr
            return arr if ncomp > 1 else arr[:, 0]
        lm = re.compile(rb'List<\w+>\s*').match(body, fm.end())
        pos = lm.end() if lm else fm.end()

    n, br, start = _locateList(body, pos, where)
    if expected is not None and n != expected:
        raise ParticleFormatError(f'{where}: {n} values for {expected} particles')
    if binary:
        dt, size = _dtype(kind, hdr)
        if br == b'{':
            val = np.frombuffer(body, dtype=dt, count=ncomp, offset=start)
            if body[start + ncomp * size:start + ncomp * size + 1] != b'}':
                raise ParticleFormatError(f'{where}: binary uniform list is not closed by "}}"')
            arr = np.tile(val.reshape(1, ncomp), (n, 1))
        else:
            nb = n * ncomp * size
            if n and len(body) < start + nb + 1:
                raise ParticleFormatError(f'{where}: binary list truncated ({n} x {ncomp} x {size} bytes)')
            arr = np.frombuffer(body, dtype=dt, count=n * ncomp, offset=start)
            if n and body[start + nb:start + nb + 1] != b')':
                raise ParticleFormatError(
                    f'{where}: binary list of {n} x {ncomp} values is not closed by ")" '
                    f'(element size {size} bytes; check the header arch entry)')
            arr = arr.reshape(n, ncomp)
        arr = arr.astype(np.int64 if kind == 'i' else np.float64)
    else:
        if br == b'{':
            close = body.index(b'}', start)
            val = _asciiNumbers(body[:close], start, ncomp, where)
            arr = np.tile(val.reshape(1, ncomp), (n, 1))
        else:
            arr = _asciiNumbers(body, start, n * ncomp, where).reshape(n, ncomp)
        if kind == 'i':
            arr = arr.astype(np.int64)
    return arr if ncomp > 1 else arr[:, 0].copy()


def _fieldShape(hdr: Dict[str, str], raw: bytes) -> Optional[Tuple[int, str]]:
    """(ncomp, kind) of a particle field file from its class, or None to skip it."""
    cls = hdr.get('class', '')
    c = cls.lower()
    if c.startswith('lagrangian'):
        c = c[len('lagrangian'):]
    table = {
        'scalarfield': (1, 'f'), 'field<scalar>': (1, 'f'),
        'labelfield': (1, 'i'), 'field<label>': (1, 'i'),
        'vectorfield': (3, 'f'), 'field<vector>': (3, 'f'),
        'symmtensorfield': (6, 'f'), 'tensorfield': (9, 'f'),
        'sphericaltensorfield': (1, 'f'),
    }
    if c in table:
        return table[c]
    return None


# ====================================================================== #
# mesh
# ====================================================================== #
_FIRST_LABEL = re.compile(rb'\s*(\d+)')


def _uniformAsciiFaces(body: bytes, start: int, n: int):
    """(offsets, labels) of an ASCII faceList whose faces all have the size of
    the first one (a hex mesh), read without a per-face loop; None otherwise."""
    m = _FIRST_LABEL.match(body, start)
    if not n or not m:
        return None
    size = int(m.group(1))
    if size < 3:
        return None
    vals = _asciiNumbersFast(body, start, n * (size + 1))
    if vals is None:
        return None
    rows = vals.reshape(n, size + 1)
    if not (rows[:, 0] == size).all():
        return None
    return (np.arange(n + 1, dtype=np.int64) * size,
            rows[:, 1:].astype(np.int64).ravel())


def _readFaces(path: Path):
    """faces -> (offsets[nF+1], flat point labels)."""
    raw = readFoamBytes(path)
    hdr, end = parseHeader(raw)
    body = raw[end:]
    cls = hdr.get('class', '')
    where = str(path)
    if cls == 'faceCompactList' or _isBinary(hdr):
        if cls != 'faceCompactList':
            raise ParticleFormatError(f'{where}: binary faceList is not supported '
                                      '(OpenFOAM writes binary faces as faceCompactList)')
        if _isBinary(hdr):
            dt, size = _dtype('i', hdr)
            n1, _, s1 = _locateList(body, 0, where)
            offs = np.frombuffer(body, dtype=dt, count=n1, offset=s1).astype(np.int64)
            n2, _, s2 = _locateList(body, s1 + n1 * size + 1, where)
            data = np.frombuffer(body, dtype=dt, count=n2, offset=s2).astype(np.int64)
        else:
            body = _stripComments(body)
            n1, _, s1 = _locateList(body, 0, where)
            offs = _asciiNumbers(body, s1, n1, where).astype(np.int64)
            close = body.index(b')', s1)
            n2, _, s2 = _locateList(body, close + 1, where)
            data = _asciiNumbers(body, s2, n2, where).astype(np.int64)
        return offs, data
    body = _stripComments(body)
    n, _, start = _locateList(body, 0, where)
    uniform = _uniformAsciiFaces(body, start, n)
    if uniform is not None:
        return uniform
    toks = body[start:].replace(b'(', b' ').replace(b')', b' ').split()
    offs = np.zeros(n + 1, np.int64)
    data = []
    k = 0
    for i in range(n):
        s = int(toks[k])
        data.extend(toks[k + 1:k + 1 + s])
        k += 1 + s
        offs[i + 1] = offs[i] + s
    return offs, np.asarray(data).astype(np.int64)


def _parseBoundary(path: Path) -> List[dict]:
    if path is None or not Path(path).is_file():
        return []
    raw = readFoamBytes(path)
    _, end = parseHeader(raw)
    body = _stripComments(raw[end:]).decode('latin-1')
    out = []
    for m in re.finditer(r'(\w[\w.:-]*)\s*\{([^{}]*)\}', body):
        name, inner = m.group(1), m.group(2)
        ent = {'name': name}
        for line in inner.split(';'):
            parts = line.strip().split(None, 1)
            if len(parts) == 2:
                ent[parts[0]] = parts[1].strip()
        try:
            ent['startFace'] = int(ent['startFace'])
            ent['nFaces'] = int(ent['nFaces'])
        except (KeyError, ValueError):
            continue
        for k in ('myProcNo', 'neighbProcNo'):
            if k in ent:
                try:
                    ent[k] = int(ent[k])
                except ValueError:
                    ent.pop(k)
        out.append(ent)
    return out


def _tetQuality(a, b, c, d):
    """tetrahedron::quality() for arrays of points (m, 3) -> (m,)."""
    A = b - a
    B = c - a
    C = d - a
    vol = np.einsum('ij,ij->i', np.cross(A, B), C) / 6.0
    ba = np.cross(B, A)
    ca = np.cross(C, A)
    lam = np.einsum('ij,ij->i', C, C) - np.einsum('ij,ij->i', A, C)
    mu = np.einsum('ij,ij->i', B, B) - np.einsum('ij,ij->i', A, B)
    num = lam[:, None] * ba - mu[:, None] * ca
    denom = np.einsum('ij,ij->i', C, ba)
    bad = np.abs(denom) < _ROOT_VSMALL
    safe = np.where(bad, 1.0, denom)
    v = 0.5 * (A + num / safe[:, None])
    R = np.where(bad, np.sqrt(3.0) * _GREAT, np.linalg.norm(v, axis=1))
    R = np.minimum(R, _GREAT)
    return vol / ((8.0 / 27.0) * np.sqrt(3.0) * R ** 3 + _ROOT_VSMALL)


class PolyMesh:
    """Points/faces/owner/neighbour/boundary plus OpenFOAM 13 face and cell
    centres; tet base points are computed lazily for the faces particles use."""

    def __init__(self, files: Dict[str, Path], label: str = ''):
        self.label = label or str(files.get('points', ''))
        self.points = readFoamList(files['points'], 3)
        self.faceOffsets, self.faceData = _readFaces(files['faces'])
        self.owner = readFoamList(files['owner'], 1, 'i')
        self.neighbour = readFoamList(files['neighbour'], 1, 'i')
        self.boundary = _parseBoundary(files.get('boundary'))
        self.nFaces = len(self.faceOffsets) - 1
        self.nInternal = len(self.neighbour)
        if len(self.owner) != self.nFaces:
            raise ParticleFormatError(f'{self.label}: owner has {len(self.owner)} entries '
                                      f'for {self.nFaces} faces')
        self.nCells = int(max(self.owner.max(initial=-1),
                              self.neighbour.max(initial=-1))) + 1
        self.faceSizes = np.diff(self.faceOffsets)
        self._faceGeometry()
        self._cellCentres()
        self._base = np.full(self.nFaces, -2, np.int64)      # -2 = not computed
        self.coupledCentres = None      # callable(face idx array) -> (centres, isOwnerSide) or None

    # ---------------------------------------------------------------- #
    def _groups(self):
        for n in np.unique(self.faceSizes):
            idx = np.nonzero(self.faceSizes == n)[0]
            F = self.faceData[self.faceOffsets[idx][:, None] + np.arange(n)[None, :]]
            yield int(n), idx, F

    def _faceGeometry(self):
        P = self.points
        nf = self.nFaces
        self.fC = np.zeros((nf, 3))
        self.fA = np.zeros((nf, 3))
        for n, idx, F in self._groups():
            p = P[F]                                          # (m, n, 3)
            if n == 3:
                self.fC[idx] = p.mean(1)
                self.fA[idx] = 0.5 * np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
                continue
            pAvg = p.mean(1)                                  # (m, 3)
            nxt = np.roll(p, -1, axis=1)
            a = np.cross(nxt - p, pAvg[:, None, :] - p)       # (m, n, 3)
            sumA = a.sum(1)
            magA = np.linalg.norm(sumA, axis=1)
            sumAHat = sumA / np.where(magA > _VSMALL, magA, 1.0)[:, None]
            an = np.einsum('mnk,mk->mn', a, sumAHat)
            c = p + nxt + pAvg[:, None, :]
            sumAn = an.sum(1)
            sumAnc = np.einsum('mn,mnk->mk', an, c)
            ok = sumAn > _VSMALL
            self.fC[idx] = np.where(ok[:, None],
                                    (1.0 / 3.0) * sumAnc / np.where(ok, sumAn, 1.0)[:, None],
                                    pAvg)
            self.fA[idx] = 0.5 * sumA

    def _cellCentres(self):
        nc = self.nCells
        ni = self.nInternal
        own, nei = self.owner, self.neighbour
        cEst = np.zeros((nc, 3))
        nCF = np.zeros(nc)
        np.add.at(cEst, own, self.fC)
        np.add.at(nCF, own, 1)
        np.add.at(cEst, nei, self.fC[:ni])
        np.add.at(nCF, nei, 1)
        cEst /= np.where(nCF > 0, nCF, 1.0)[:, None]
        cC = np.zeros((nc, 3))
        cV = np.zeros(nc)
        pv = np.einsum('ij,ij->i', self.fA, self.fC - cEst[own])
        pc = 0.75 * self.fC + 0.25 * cEst[own]
        np.add.at(cC, own, pv[:, None] * pc)
        np.add.at(cV, own, pv)
        pv = np.einsum('ij,ij->i', self.fA[:ni], cEst[nei] - self.fC[:ni])
        pc = 0.75 * self.fC[:ni] + 0.25 * cEst[nei]
        np.add.at(cC, nei, pv[:, None] * pc)
        np.add.at(cV, nei, pv)
        ok = np.abs(cV) > _VSMALL
        self.cC = np.where(ok[:, None], cC / np.where(ok, cV, 1.0)[:, None], cEst)
        self.cellVolumes = cV / 3.0

    # ---------------------------------------------------------------- #
    def patchOf(self, faceI: int) -> Optional[dict]:
        for p in self.boundary:
            if p['startFace'] <= faceI < p['startFace'] + p['nFaces']:
                return p
        return None

    def _sharedBase(self, F, ownC, nbrC, tol=MIN_TET_QUALITY):
        """findSharedBasePoint / findBasePoint over a group of equal-size faces.
        ``nbrC`` rows of NaN mean "owner only". Returns base index or -1."""
        m, n = F.shape
        P = self.points
        res = np.full(m, -1, np.int64)
        hasN = ~np.isnan(nbrC[:, 0])
        for b in range(n):
            todo = res < 0
            if not todo.any():
                break
            q = np.full(m, np.inf)
            pb = P[F[:, b]]
            for t in range(1, n - 1):
                fp = (t + b) % n
                op = (fp + 1) % n
                pA = P[F[:, fp]]
                pB = P[F[:, op]]
                q = np.minimum(q, _tetQuality(ownC, pb, pA, pB))
                if hasN.any():
                    qn = _tetQuality(np.where(hasN[:, None], nbrC, ownC), pb, pB, pA)
                    q = np.minimum(q, np.where(hasN, qn, np.inf))
            hit = todo & (q > tol)
            res[hit] = b
        return res

    def basePoints(self, faces: np.ndarray) -> np.ndarray:
        """tetBasePtIs for the given faces (computed once, cached)."""
        faces = np.asarray(faces, np.int64)
        need = np.unique(faces[self._base[faces] == -2])
        if len(need):
            sizes = self.faceSizes[need]
            for n in np.unique(sizes):
                sel = need[sizes == n]
                F = self.faceData[self.faceOffsets[sel][:, None] + np.arange(n)[None, :]]
                ownC = self.cC[self.owner[sel]]
                nbrC = np.full((len(sel), 3), np.nan)
                internal = sel < self.nInternal
                nbrC[internal] = self.cC[self.neighbour[sel[internal]]]
                override = np.full(len(sel), -2, np.int64)
                if self.coupledCentres is not None and (~internal).any():
                    for k in np.nonzero(~internal)[0]:
                        info = self.coupledCentres(int(sel[k]))
                        if info is None:
                            continue
                        kind, value = info
                        if kind == 'nbrCentre':          # owner side of a coupled face
                            nbrC[k] = value
                        elif kind == 'base':             # neighbour side: owner's base given
                            override[k] = value
                res = self._sharedBase(F, ownC, nbrC)
                use = override != -2
                if use.any():
                    ob = override[use]
                    res[use] = np.where(ob >= 1, int(n) - ob, ob)
                self._base[sel] = res
        return self._base[faces]

    def ownerSideBase(self, faceI: int, nbrCentre) -> int:
        """Base point of this mesh's face as the OWNER side of a coupled pair."""
        n = int(self.faceSizes[faceI])
        F = self.faceData[self.faceOffsets[faceI]:self.faceOffsets[faceI] + n][None, :]
        return int(self._sharedBase(F, self.cC[self.owner[[faceI]]],
                                    np.asarray(nbrCentre, float).reshape(1, 3))[0])

    # ---------------------------------------------------------------- #
    def toXyz(self, bary, cells, faces, tetPts, where: str = '') -> np.ndarray:
        bary = np.asarray(bary, np.float64).reshape(-1, 4)
        cells = np.asarray(cells, np.int64)
        faces = np.asarray(faces, np.int64)
        tetPts = np.asarray(tetPts, np.int64)
        n = len(bary)
        if not (len(cells) == len(faces) == len(tetPts) == n):
            raise ParticleFormatError(f'{where}: position arrays have different lengths '
                                      f'({n}, {len(cells)}, {len(faces)}, {len(tetPts)})')
        if n == 0:
            return np.zeros((0, 3))
        if cells.min() < 0 or cells.max() >= self.nCells:
            raise ParticleFormatError(f'{where}: particle cell index outside the mesh '
                                      f'({self.nCells} cells in {self.label}); the cloud '
                                      'does not belong to this mesh')
        if faces.min() < 0 or faces.max() >= self.nFaces:
            raise ParticleFormatError(f'{where}: particle face index outside the mesh '
                                      f'({self.nFaces} faces in {self.label})')
        size = self.faceSizes[faces]
        if tetPts.min() < 1 or (tetPts > size - 2).any():
            raise ParticleFormatError(f'{where}: particle tet point index outside its face')
        base = self.basePoints(faces)
        base = np.where(base < 0, 0, base)
        fp = (tetPts + base) % size
        op = (fp + 1) % size
        swap = self.owner[faces] != cells
        fp2 = np.where(swap, op, fp)
        op2 = np.where(swap, fp, op)
        start = self.faceOffsets[faces]
        P = self.points
        v1 = P[self.faceData[start + base]]
        v2 = P[self.faceData[start + fp2]]
        v3 = P[self.faceData[start + op2]]
        v0 = self.cC[cells]
        return (bary[:, 0:1] * v0 + bary[:, 1:2] * v1 + bary[:, 2:3] * v2 + bary[:, 3:4] * v3)


_MESH_FILES = ('points', 'faces', 'owner', 'neighbour', 'boundary')
_meshCache: 'OrderedDict[tuple, PolyMesh]' = OrderedDict()
_meshLock = threading.RLock()
_MESH_CACHE_SIZE = 8


def meshFiles(baseDir: Path, timeName: Optional[str] = None) -> Optional[Dict[str, Path]]:
    """polyMesh files for ``baseDir`` (case root or processor dir) at a time:
    a file in ``<t>/polyMesh`` (moving / changing mesh) wins over ``constant``."""
    baseDir = Path(baseDir)
    dirs = []
    if timeName:
        dirs.append(baseDir / timeName / 'polyMesh')
    dirs.append(baseDir / 'constant' / 'polyMesh')
    out = {}
    for name in _MESH_FILES:
        for d in dirs:
            f = findFoamFile(d, name)
            if f is not None:
                out[name] = f
                break
    if not all(k in out for k in ('points', 'faces', 'owner', 'neighbour')):
        return None
    return out


def loadMesh(baseDir: Path, timeName: Optional[str] = None) -> PolyMesh:
    files = meshFiles(baseDir, timeName)
    if files is None:
        raise ParticleFormatError(
            f'no polyMesh found under {Path(baseDir) / "constant" / "polyMesh"}: particle '
            'positions are barycentric (cell-relative) and cannot be placed without the mesh')
    key = tuple((k, str(v), os.stat(v).st_mtime_ns, os.stat(v).st_size)
                for k, v in sorted(files.items()))
    with _meshLock:
        mesh = _meshCache.get(key)
        if mesh is not None:
            _meshCache.move_to_end(key)
            return mesh
    mesh = PolyMesh(files, label=str(files['points'].parent))
    _attachCoupling(mesh, Path(baseDir), timeName)
    with _meshLock:
        _meshCache[key] = mesh
        while len(_meshCache) > _MESH_CACHE_SIZE:
            _meshCache.popitem(last=False)
    return mesh


def clearMeshCache():
    with _meshLock:
        _meshCache.clear()


_PROC = re.compile(r'^processor(\d+)$')


def _attachCoupling(mesh: PolyMesh, baseDir: Path, timeName: Optional[str]):
    """Processor patches: the owner side (myProcNo < neighbProcNo) shares its base
    point test with the neighbour processor's cell; the other side takes
    ``n - base`` of the owner side (``polyMeshTetDecomposition::findFaceBasePts``).
    Needs the sibling ``processor<N>`` mesh; without it the owner-only test is used."""
    procPatches = [p for p in mesh.boundary
                   if 'neighbProcNo' in p and 'myProcNo' in p and p['nFaces'] > 0]
    if not procPatches or not _PROC.match(baseDir.name):
        return

    def _sibling(p):
        sib = baseDir.parent / f'processor{p["neighbProcNo"]}'
        files = meshFiles(sib, timeName)
        if files is None:
            return None, None
        # avoid infinite recursion: build sibling without its own coupling
        key = ('raw',) + tuple((k, str(v)) for k, v in sorted(files.items()))
        with _meshLock:
            other = _meshCache.get(key)
        if other is None:
            other = PolyMesh(files, label=str(files['points'].parent))
            with _meshLock:
                _meshCache[key] = other
        me = p['myProcNo']
        name = p['name']
        want = name.replace(f'procBoundary{me}to{p["neighbProcNo"]}',
                            f'procBoundary{p["neighbProcNo"]}to{me}', 1)
        for q in other.boundary:
            if q.get('neighbProcNo') == me and q['nFaces'] == p['nFaces'] and (
                    q['name'] == want or want == name):
                return other, q
        return other, None

    cache = {}

    def coupled(faceI: int):
        p = mesh.patchOf(faceI)
        if p is None or p not in procPatches:
            return None
        key = p['name']
        if key not in cache:
            cache[key] = _sibling(p)
        other, q = cache[key]
        if other is None or q is None:
            return None
        local = faceI - p['startFace']
        oFace = q['startFace'] + local
        nbrCentre = other.cC[other.owner[oFace]]
        if p['myProcNo'] < p['neighbProcNo']:
            return 'nbrCentre', nbrCentre
        ob = other.ownerSideBase(oFace, mesh.cC[mesh.owner[faceI]])
        return 'base', ob

    mesh.coupledCentres = coupled


# ====================================================================== #
# clouds
# ====================================================================== #
@dataclass
class ParticleCloud:
    name: str
    xyz: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))
    scalars: Dict[str, np.ndarray] = field(default_factory=dict)
    vectors: Dict[str, np.ndarray] = field(default_factory=dict)
    labels: Dict[str, np.ndarray] = field(default_factory=dict)
    family: str = ''               # 'legacy' | 'v13' | 'xyz' | ''
    hasIds: bool = False
    notes: List[str] = field(default_factory=list)
    sources: List[Path] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.xyz)


def cloudDirIn(timeDir: Path, cloud: str) -> Tuple[Optional[str], Optional[Path]]:
    """('legacy'|'v13', dir) of a cloud stored in this (root or processor) time dir."""
    timeDir = Path(timeDir)
    d = timeDir / LEGACY_DIR / cloud
    if findFoamFile(d, 'positions') is not None:
        return 'legacy', d
    d = timeDir / V13_DIR / cloud
    if findFoamFile(d, 'coordinates') is not None:
        return 'v13', d
    return None, None


def cloudsIn(timeDir: Path) -> List[str]:
    """Cloud names stored directly in one time dir (``lagrangian`` and ``Lagrangian``)."""
    out = set()
    timeDir = Path(timeDir)
    for parent, marker in ((LEGACY_DIR, 'positions'), (V13_DIR, 'coordinates')):
        lag = timeDir / parent
        try:
            entries = list(lag.iterdir()) if lag.is_dir() else []
        except OSError:
            entries = []
        for c in entries:
            if c.is_dir() and findFoamFile(c, marker) is not None:
                out.add(c.name)
    return sorted(out)


def _closesList(body: bytes, pos: int, where: str) -> None:
    """The byte after the last binary record (whitespace skipped) must close the list."""
    pos = _WS_COMMENTS.match(body, pos).end()
    if body[pos:pos + 1] != b')':
        raise ParticleFormatError(
            f'{where}: binary positions list does not close after the last record; the record '
            'size does not match the header arch entry -- rewrite the case with '
            '"foamFormatConvert" after setting writeFormat ascii')


def _readLegacyPositions(path: Path):
    """IOPosition -> ('bary', bary[n,4], celli, tetFacei, tetPti) or ('xyz', xyz[n,3], celli)."""
    raw = readFoamBytes(path)
    hdr, end = parseHeader(raw)
    body = raw[end:]
    where = str(path)
    if _isBinary(hdr):
        lb, sb = _sizes(hdr)
        n, br, pos = _locateList(body, 0, where)
        if br != b'(':
            raise ParticleFormatError(f'{where}: uniform positions list is not supported')
        if n == 0:
            return 'bary', np.zeros((0, 4)), np.zeros(0, int), np.zeros(0, int), np.zeros(0, int)
        rec = 4 * sb + 3 * lb
        sdt = '<f8' if sb == 8 else '<f4'
        ldt = '<i4' if lb == 4 else '<i8'
        rdt = np.dtype([('b', sdt, (4,)), ('c', ldt), ('f', ldt), ('t', ldt)])
        pos = _WS_COMMENTS.match(body, pos).end()
        if body[pos:pos + 1] != b'(' or body[pos + 1 + rec:pos + 2 + rec] != b')':
            raise ParticleFormatError(
                f'{where}: binary positions record is not "(4 scalars, 3 labels)" '
                f'({rec} bytes); older binary positions records are not supported, '
                'rewrite the case with "foamFormatConvert" after setting writeFormat ascii')
        # records are '(' + rec + ')' separated by whitespace: try a fixed stride
        nxt = _WS_COMMENTS.match(body, pos + rec + 2).end()
        stride = (nxt - pos) if n > 1 else rec + 2
        ok = n == 1 or (body[nxt:nxt + 1] == b'(')
        if ok:
            buf = np.frombuffer(body, np.uint8, count=stride * (n - 1) + rec + 2, offset=pos) \
                if len(body) >= pos + stride * (n - 1) + rec + 2 else None
            ok = buf is not None
        if ok:
            opens = buf[0::stride][:n]
            closes = buf[rec + 1::stride][:n]
            ok = len(opens) == n and len(closes) == n and (opens == ord('(')).all() \
                and (closes == ord(')')).all()
        if ok:
            _closesList(body, pos + stride * (n - 1) + rec + 2, where)
            arr = np.ndarray(n, dtype=rdt, buffer=body, offset=pos + 1,
                             strides=(stride,))
            return ('bary', arr['b'].astype(np.float64), arr['c'].astype(np.int64),
                    arr['f'].astype(np.int64), arr['t'].astype(np.int64))
        bary = np.zeros((n, 4))
        c = np.zeros(n, np.int64)
        tf = np.zeros(n, np.int64)
        tp = np.zeros(n, np.int64)
        for k in range(n):
            pos = _WS_COMMENTS.match(body, pos).end()
            if body[pos:pos + 1] != b'(' or body[pos + 1 + rec:pos + 2 + rec] != b')':
                raise ParticleFormatError(f'{where}: binary positions record {k} is malformed')
            r = np.frombuffer(body, rdt, count=1, offset=pos + 1)[0]
            bary[k], c[k], tf[k], tp[k] = r['b'], r['c'], r['f'], r['t']
            pos += rec + 2
        _closesList(body, pos, where)
        return 'bary', bary, c, tf, tp
    body = _stripComments(body)
    n, br, start = _locateList(body, 0, where)
    if br != b'(':
        raise ParticleFormatError(f'{where}: uniform positions list is not supported')
    if n == 0:
        return 'bary', np.zeros((0, 4)), np.zeros(0, int), np.zeros(0, int), np.zeros(0, int)
    # shape of the first record: k numbers in ( ), then m labels
    m0 = re.compile(rb'\s*\(([^()]*)\)([^()]*)').match(body, start)
    if not m0:
        raise ParticleFormatError(f'{where}: positions records are not "(...) labels"')
    k = len(m0.group(1).split())
    m = len(m0.group(2).split())
    if n == 1:
        m = len(m0.group(2).replace(b';', b' ').split())
        m = min(m, 3 if k == 4 else 1)
    vals = _asciiNumbers(body, start, n * (k + m), where).reshape(n, k + m)
    if k == 4 and m == 3:
        ii = vals[:, 4:7].astype(np.int64)
        return 'bary', vals[:, :4], ii[:, 0], ii[:, 1], ii[:, 2]
    if k == 3 and m >= 1:
        return 'xyz', vals[:, :3], vals[:, 3].astype(np.int64)
    raise ParticleFormatError(
        f'{where}: unrecognised positions record ({k} coordinates + {m} labels); expected '
        '"(b0 b1 b2 b3) celli tetFacei tetPti" (OpenFOAM >= 5) or "(x y z) celli"')


def _readFields(cloudDir: Path, n: int, wanted: Optional[Sequence[str]], cloud: ParticleCloud,
                where: str, cancelled=None):
    names = []
    try:
        entries = sorted(cloudDir.iterdir())
    except OSError:
        entries = []
    for f in entries:
        if not f.is_file():
            continue
        nm = f.name[:-3] if f.name.endswith('.gz') else f.name
        if nm in _POSITION_FILES or nm.startswith('.'):
            continue
        if wanted is not None and nm not in wanted:
            continue
        names.append((nm, f))
    for nm, f in names:
        _checkCancelled(cancelled)
        try:
            raw = readFoamBytes(f)
            hdr, _ = parseHeader(raw)
            shape = _fieldShape(hdr, raw)
            if shape is None:
                continue
            ncomp, kind = shape
            arr = readFoamList(f, ncomp, kind, expected=n, raw=raw)
        except ParticleFormatError as exc:
            cloud.notes.append(f'field "{nm}" skipped: {exc}')
            continue
        except (OSError, ValueError, IndexError) as exc:
            cloud.notes.append(f'field "{nm}" skipped: unreadable ({exc})')
            continue
        if len(arr) != n:
            cloud.notes.append(f'field "{nm}" skipped: {len(arr)} values for {n} particles')
            continue
        if kind == 'i':
            cloud.labels[nm] = arr
        elif ncomp == 3:
            cloud.vectors[nm] = arr
        elif ncomp == 1:
            cloud.scalars[nm] = arr
        # tensors are read for validation only; not exposed


def readCloudDir(timeDir: Path, cloudName: str, wanted: Optional[Sequence[str]] = None,
                 baseDir: Optional[Path] = None, cancelled=None) -> ParticleCloud:
    """One cloud in one root/processor time dir. The mesh is ``<baseDir>/constant/polyMesh``
    (``baseDir`` defaults to the time dir's parent). Empty cloud if absent.

    ``cancelled()`` (optional) is asked between the steps of the read; when it
    returns True the read stops with ReadCancelled (GH R3D, D-P4)."""
    timeDir = Path(timeDir)
    baseDir = Path(baseDir) if baseDir is not None else timeDir.parent
    family, cdir = cloudDirIn(timeDir, cloudName)
    cloud = ParticleCloud(name=cloudName, family=family or '')
    if family is None:
        return cloud
    where = f'{cdir}'
    cloud.sources.append(cdir)
    if family == 'legacy':
        res = _readLegacyPositions(findFoamFile(cdir, 'positions'))
        if res[0] == 'xyz':
            cloud.family = 'xyz'
            cloud.xyz = res[1]
        else:
            _, bary, c, tf, tp = res
            _checkCancelled(cancelled)
            cloud.xyz = (loadMesh(baseDir, timeDir.name).toXyz(bary, c, tf, tp, where)
                         if len(bary) else np.zeros((0, 3)))
    else:
        files = {k: findFoamFile(cdir, k) for k in V13_POSITION_FILES}
        missing = [k for k, v in files.items() if v is None]
        if missing:
            raise ParticleFormatError(f'{where}: v13 cloud is missing {", ".join(missing)}')
        bary = readFoamList(files['coordinates'], 4)
        n = len(bary)
        c = readFoamList(files['cell'], 1, 'i', expected=n)
        tf = readFoamList(files['face'], 1, 'i', expected=n)
        tp = readFoamList(files['faceTri'], 1, 'i', expected=n)
        _checkCancelled(cancelled)
        cloud.xyz = (loadMesh(baseDir, timeDir.name).toXyz(bary, c, tf, tp, where)
                     if n else np.zeros((0, 3)))
        cloud.notes.append(NO_IDS_NOTE)
    _checkCancelled(cancelled)
    _readFields(cdir, len(cloud.xyz), wanted, cloud, where, cancelled)
    ids = cloud.labels.get('origId')
    if ids is not None and len(ids) and int(np.min(ids)) < 0:
        # OpenFOAM 13 foamFormatConvert rewrites a legacy cloud's origId as -1
        # for every particle: an unset id is no id, never one shared track.
        cloud.labels.pop('origId')
        cloud.notes.append(f'{where}: origId is unset (-1); particle identity is not available, '
                           'so tracks cannot be stitched from these time directories')
    cloud.hasIds = 'origId' in cloud.labels
    return cloud


def processorDirs(caseDir: Path) -> List[Path]:
    out = []
    try:
        entries = list(Path(caseDir).iterdir())
    except OSError:
        return []
    for d in entries:
        m = _PROC.match(d.name)
        if m and d.is_dir():
            out.append((int(m.group(1)), d))
    if any(d.name.startswith('processors') and d.is_dir() for d in entries) and not out:
        logger.info('collated processors* layout in %s is not read', caseDir)
    return [d for _, d in sorted(out)]


def collatedLayout(caseDir: Path) -> bool:
    try:
        return any(re.match(r'^processors\d+', d.name) and d.is_dir()
                   for d in Path(caseDir).iterdir())
    except OSError:
        return False


def mergeClouds(name: str, parts: List[ParticleCloud]) -> ParticleCloud:
    """Concatenate per-processor clouds in order; a field missing from any
    non-empty part is dropped (never padded), so every kept field stays aligned."""
    out = ParticleCloud(name=name)
    nonEmpty = [p for p in parts if p.count]
    fams = {p.family for p in parts if p.family}
    out.family = fams.pop() if len(fams) == 1 else ('+'.join(sorted(fams)) if fams else '')
    out.xyz = np.vstack([p.xyz for p in parts]) if parts else np.zeros((0, 3))
    for attr in ('scalars', 'vectors', 'labels'):
        keys = set()
        for p in parts:
            keys |= set(getattr(p, attr))
        merged = {}
        for k in sorted(keys):
            if all(k in getattr(p, attr) for p in nonEmpty):
                chunks = [getattr(p, attr)[k] for p in nonEmpty]
                merged[k] = np.concatenate(chunks) if chunks else np.zeros(0)
            else:
                out.notes.append(f'field "{k}" dropped: absent from some processor directories')
        setattr(out, attr, merged)
    for p in parts:
        for note in p.notes:
            if note not in out.notes:
                out.notes.append(note)
        out.sources.extend(p.sources)
    out.hasIds = bool(nonEmpty) and all(p.hasIds for p in nonEmpty) or (
        not nonEmpty and all(p.hasIds for p in parts) and bool(parts))
    if not out.hasIds and 'origId' in out.labels:
        out.labels.pop('origId', None)
    return out


def readCaseCloud(caseDir: Path, timeName: str, cloudName: str,
                  wanted: Optional[Sequence[str]] = None, cancelled=None) -> ParticleCloud:
    """Cloud at ``<case>/<timeName>``; when the root does not hold it, the
    ``processor*/<timeName>`` clouds are merged in processor order."""
    caseDir = Path(caseDir)
    family, _ = cloudDirIn(caseDir / timeName, cloudName)
    if family is not None:
        return readCloudDir(caseDir / timeName, cloudName, wanted, caseDir, cancelled)
    procs = processorDirs(caseDir)
    parts = []
    for p in procs:
        if cloudDirIn(p / timeName, cloudName)[0] is not None:
            parts.append(readCloudDir(p / timeName, cloudName, wanted, p, cancelled))
    if not parts:
        if collatedLayout(caseDir):
            raise ParticleFormatError(
                f'{caseDir}: collated parallel output (processors<N>/) is not read; '
                'run "reconstructPar" (it reconstructs clouds unless -noLagrangian is '
                'given) or decompose with "-fileHandler uncollated"')
        return ParticleCloud(name=cloudName)
    merged = mergeClouds(cloudName, parts)
    merged.notes.insert(0, f'merged from {len(parts)} processor directories (not reconstructed)')
    return merged


def _timeDirs(base: Path) -> List[Tuple[float, Path]]:
    out = []
    try:
        entries = list(Path(base).iterdir())
    except OSError:
        return []
    for d in entries:
        try:
            t = float(d.name)
        except ValueError:
            continue
        if d.is_dir():
            out.append((t, d))
    return out


def caseCloudTimes(caseDir: Path, cloudName: str) -> List[Tuple[float, str]]:
    """Sorted (time, dirName) at which the cloud exists at the root or in any processor."""
    caseDir = Path(caseDir)
    seen: Dict[float, str] = {}
    for base in [caseDir] + processorDirs(caseDir):
        for t, d in _timeDirs(base):
            if t in seen:
                continue
            if cloudDirIn(d, cloudName)[0] is not None:
                seen[t] = d.name
    return sorted(seen.items())


def caseClouds(caseDir: Path) -> List[str]:
    caseDir = Path(caseDir)
    out = set()
    for base in [caseDir] + processorDirs(caseDir):
        for _, d in _timeDirs(base):
            out.update(cloudsIn(d))
    return sorted(out)
