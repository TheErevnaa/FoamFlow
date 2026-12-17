"""Standalone polyMesh reader / writer for moving-body remeshing.

Reads and writes constant/polyMesh (or constant/<region>/polyMesh) as the
contracts.PolyMeshTopology. No Qt, no CoreDB. Numpy does the bulk parsing, so
a 1M-cell mesh reads in seconds.

Supported on read: ASCII and binary (FF-1114r), plain or ``.gz``; ``faceList``
and ``faceCompactList`` faces; uniform ``N{v}`` list shorthand; cellZones,
faceZones (with flipMap) and pointZones when present. Each file is read in the
format its own header names (v13 IOobjectReadHeader.C:80), so a mixed case
(ASCII constant/polyMesh, binary ``<time>/polyMesh/points``) reads.

Binary layout (v13, IOobjectWriteHeader.C:46-63, UListIO.C:96-162): the header
and every word stay text; a contiguous list is ``N`` + ``(`` + N raw items +
``)`` whatever its size. OpenFOAM 13 (Foundation) writes no ``arch`` entry, so
32-bit labels and 64-bit little-endian scalars are assumed (etc/bashrc:85, 89);
an ``arch`` entry, when present, is honoured. ``bool`` (faceZone flipMap) is one
byte (contiguous<bool>, contiguous.H:60). A binary ``faceList`` is not written
by v13 (CompactIOList.C:366-412 writes faceCompactList in binary) but is read.
BinaryMeshError is raised only for an ``arch`` whose label or scalar width
FoamFlow does not read.

Read prefers ``<file>`` over ``<file>.gz`` when both exist.

Writing is ASCII. Writing never deletes anything: ``write_polymesh`` writes the
zone files only for non-empty zone dicts and leaves any existing zone file for
an empty dict untouched (so a stale zone file may survive; remove it yourself if
wanted). Files are written uncompressed; an old ``.gz`` twin is not removed.
"""
from __future__ import annotations

import gzip
import os
import re
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh.contracts import Patch, PolyMeshTopology


class BinaryMeshError(ValueError):
    """A binary mesh file whose ``arch`` (label or scalar width) FoamFlow does not read."""


class PolyMeshFormatError(ValueError):
    """A polyMesh file could not be parsed."""


_BOUNDARY_SKIP = ('type', 'startFace', 'nFaces')

# OpenFOAM 13 writes no ``arch`` entry; its build is WM_LABEL_SIZE=32, WM_PRECISION_OPTION=DP (etc/bashrc:85, 89).
DEFAULT_ARCH = 'LSB;label=32;scalar=64'
_LABEL_CODES = {'32': 'i4', '64': 'i8'}
_SCALAR_CODES = {'32': 'f4', '64': 'f8'}


# --------------------------------------------------------------------------
# Low-level text helpers
# --------------------------------------------------------------------------

def mesh_dir(case_dir, region: str = '') -> str:
    base = os.path.join(str(case_dir), 'constant')
    if region:
        base = os.path.join(base, region)
    return os.path.join(base, 'polyMesh')


def _find_file(directory: str, name: str) -> Optional[str]:
    p = os.path.join(directory, name)
    if os.path.isfile(p):
        return p
    if os.path.isfile(p + '.gz'):
        return p + '.gz'
    return None


def _read_bytes(path: str) -> bytes:
    with open(path, 'rb') as fh:
        raw = fh.read()
    if path.endswith('.gz') or raw[:2] == b'\x1f\x8b':
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError) as ex:
            raise PolyMeshFormatError(f'{path}: not a readable gzip file ({ex})') from ex
    return raw


def _read_text(path: str) -> str:
    """The file as text, one character per byte (latin-1), so a binary block keeps its byte offsets."""
    return _read_bytes(path).decode('latin-1')


_HEADER_RE = re.compile(r'FoamFile\s*\{(.*?)\}', re.S)
_BLOCK_COMMENT_RE = re.compile(r'/\*.*?\*/', re.S)
_LINE_COMMENT_RE = re.compile(r'//[^\n]*')
_HEADER_ENTRY_RE = re.compile(r'([A-Za-z_]\w*)\s+("[^"]*"|[^;"]*)\s*;')


def _parse_header(text: str, path: str):
    """-> (header dict, index just after the header's closing brace)."""
    m = _HEADER_RE.search(text)
    if not m:
        raise PolyMeshFormatError(f'{path}: no FoamFile header')
    header = {}
    for km in _HEADER_ENTRY_RE.finditer(m.group(1)):    # quote-aware: arch "LSB;label=32;scalar=64" holds ';'
        header[km.group(1)] = km.group(2).strip().strip('"')
    return header, m.end()


def _strip_comments(text: str) -> str:
    return _LINE_COMMENT_RE.sub(' ', _BLOCK_COMMENT_RE.sub(' ', text))


def _is_binary(header: dict) -> bool:
    return header.get('format', 'ascii') == 'binary'


def _split_header(text: str, path: str):
    """-> (header dict, body text with comments removed). Text files only: a binary body cannot have its comments
    stripped (a raw block may hold ``//`` bytes); binary files go through ``_load`` / ``_BinaryReader``."""
    header, end = _parse_header(text, path)
    if _is_binary(header):
        raise BinaryMeshError(f'{path} is binary; read it with polymesh_io.read_label_list / read_polymesh')
    return header, _strip_comments(text[end:])


_COUNT_OPEN_RE = re.compile(r'(\d+)\s*([({])')


def _numbers(chunk: str, dtype):
    chunk = chunk.replace('(', ' ').replace(')', ' ')
    if not chunk.strip():
        return np.empty(0, dtype=dtype)
    arr = np.fromstring(chunk, dtype=np.float64 if dtype is float else np.int64, sep=' ')
    return arr.astype(dtype, copy=False)


def _uniform_value(val: str, dtype, path: str):
    val = val.strip()
    v = {'true': 1, 'false': 0, 'on': 1, 'off': 0, 'yes': 1, 'no': 0}.get(val)
    if v is None:
        try:
            v = float(val) if dtype is float else int(val)
        except ValueError:
            raise PolyMeshFormatError(f'{path}: bad uniform list value {val!r}') from None
    return v


def _read_flat_list(body: str, pos: int, dtype, path: str, scalar_type=None):
    """Parse ``N(...)`` or ``N{v}`` at/after pos. -> (array, end position)."""
    m = _COUNT_OPEN_RE.search(body, pos)
    if not m:
        raise PolyMeshFormatError(f'{path}: list not found')
    n = int(m.group(1))
    if m.group(2) == '{':
        end = body.index('}', m.end())
        return np.full(n, _uniform_value(body[m.end():end], dtype, path), dtype=dtype), end + 1
    end = body.index(')', m.end())
    arr = _numbers(body[m.end():end], dtype)
    if arr.size != n:
        raise PolyMeshFormatError(f'{path}: expected {n} entries, found {arr.size}')
    return arr, end + 1


# -- binary files -----------------------------------------------------------

_WS = ' \t\r\n\f\v'
_WORD_RE = re.compile(r'[^ \t\r\n\f\v(){};]+')
_TEXT_LABELS_RE = re.compile(r'[ \t\r\n\f\v0-9-]*')


class _BinaryReader:
    """Token reader over a ``format binary`` OpenFOAM file.

    ``text`` is ``raw`` decoded as latin-1 (same offsets). Words, counts and brackets are read as text; a
    contiguous list (``N`` ``(`` raw ``)``, v13 UListIO.C:96-162) is read with numpy from ``raw``. The reader
    never scans into a raw block: it reads a block by its count, then checks the closing ``)``."""

    def __init__(self, raw: bytes, text: str, header: dict, pos: int, path: str):
        self.raw, self.text, self.pos, self.path = raw, text, pos, path
        arch = header.get('arch') or DEFAULT_ARCH
        order = '>' if arch.strip().upper().startswith('MSB') else '<'
        lm = re.search(r'label\s*=\s*(\d+)', arch)
        sm = re.search(r'scalar\s*=\s*(\d+)', arch)
        lw, sw = (lm.group(1) if lm else '32'), (sm.group(1) if sm else '64')
        if lw not in _LABEL_CODES or sw not in _SCALAR_CODES:
            raise BinaryMeshError(
                f'{path}: binary arch "{arch}" is not read by FoamFlow (labels and scalars of 32 or 64 bits are). '
                'Set writeFormat ascii in system/controlDict and run foamFormatConvert.')
        self.label = np.dtype(order + _LABEL_CODES[lw])
        self.scalar = np.dtype(order + _SCALAR_CODES[sw])
        self.boolean = np.dtype('u1')          # contiguous<bool>: one byte each (v13 contiguous.H:60)

    def _fail(self, what: str):
        raise PolyMeshFormatError(f'{self.path}: {what} at byte {self.pos}')

    def skip(self) -> None:
        t, n, i = self.text, len(self.text), self.pos
        while i < n:
            c = t[i]
            if c in _WS:
                i += 1
            elif t.startswith('//', i):
                j = t.find('\n', i)
                i = n if j < 0 else j + 1
            elif t.startswith('/*', i):
                j = t.find('*/', i + 2)
                i = n if j < 0 else j + 2
            else:
                break
        self.pos = i

    def peek(self) -> str:
        self.skip()
        return self.text[self.pos] if self.pos < len(self.text) else ''

    def word(self) -> str:
        self.skip()
        m = _WORD_RE.match(self.text, self.pos)
        if not m:
            self._fail('word expected')
        self.pos = m.end()
        return m.group(0)

    def expect(self, ch: str) -> None:
        if self.peek() != ch:
            self._fail(f'"{ch}" expected')
        self.pos += 1

    def count_open(self):
        """Read ``[type words] N (`` or ``N {``. -> (N, bracket); the position is just after the bracket."""
        for _ in range(4):
            tok = self.word()
            if tok.isdigit():
                br = self.peek()
                if tok == '0' and br not in '({':
                    # an empty contiguous list in binary is the count alone, no brackets: v13 UListIO.C:158-162
                    # writes `nl << size << nl` and the raw bytes only `if (L.size())` (R11.14 A2.2 merge)
                    return 0, ''
                if br not in '({' or not br:
                    self._fail(f'"(" expected after the count {tok}')
                self.pos += 1
                return int(tok), br
        self._fail('list count expected')

    def block(self, n: int, dtype, ncomp: int = 1) -> np.ndarray:
        """``n * ncomp`` raw items of ``dtype`` at the position, then ``)``."""
        nbytes = n * ncomp * dtype.itemsize
        start = self.pos
        if start + nbytes >= len(self.raw) or self.raw[start + nbytes] != 0x29:
            raise PolyMeshFormatError(f'{self.path}: binary list of {n} entries is truncated or not closed')
        arr = np.frombuffer(self.raw, dtype=dtype, count=n * ncomp, offset=start)
        self.pos = start + nbytes + 1
        return arr

    def uniform(self, n: int, dtype, out_dtype):
        end = self.text.find('}', self.pos)
        if end < 0:
            self._fail('"}" expected')
        val = _uniform_value(self.text[self.pos:end], float if out_dtype is np.float64 else int, self.path)
        self.pos = end + 1
        return np.full(n, val, dtype=out_dtype)

    def list(self, dtype, out_dtype, ncomp: int = 1, text_items: bool = False) -> np.ndarray:
        """One list as ``out_dtype``. ``text_items``: the items may be text tokens although the file is binary
        (a v13 topoSet writes its labelHashSet with ``os << label``, which is text, HashTableIO.C:224-251)."""
        n, br = self.count_open()
        if not br:                       # empty binary list (count_open)
            return np.empty(0, dtype=out_dtype)
        if br == '{':
            return self.uniform(n, dtype, out_dtype)
        if text_items:
            close = self.text.find(')', self.pos)
            seg = self.text[self.pos:close] if close >= 0 else ''
            if close >= 0 and _TEXT_LABELS_RE.fullmatch(seg) and len(seg.split()) == n:
                self.pos = close + 1
                return np.array(seg.split(), dtype=out_dtype) if n else np.empty(0, dtype=out_dtype)
        return self.block(n, dtype, ncomp).astype(out_dtype)

    def skip_statement(self) -> None:
        """Skip a text ``key value;`` remainder (brackets balanced)."""
        t, n, depth = self.text, len(self.text), 0
        i = self.pos
        while i < n:
            c = t[i]
            if c in '({':
                depth += 1
            elif c in ')}':
                depth -= 1
                if depth < 0:
                    break
            elif c == ';' and depth == 0:
                i += 1
                break
            i += 1
        self.pos = i


def _load(path: str):
    """-> (header, source): source is the comment-free body text of an ASCII file or a ``_BinaryReader``."""
    raw = _read_bytes(path)
    text = raw.decode('latin-1')
    header, end = _parse_header(text, path)
    if _is_binary(header):
        return header, _BinaryReader(raw, text, header, end, path)
    return header, _strip_comments(text[end:])


def _read_label_file(directory: str, name: str) -> np.ndarray:
    path = _find_file(directory, name)
    if path is None:
        raise FileNotFoundError(os.path.join(directory, name))
    _, src = _load(path)
    if isinstance(src, _BinaryReader):
        return src.list(src.label, np.int64)
    arr, _ = _read_flat_list(src, 0, np.int64, path)
    return arr


def read_label_list(path) -> np.ndarray:
    """A labelList file (owner, neighbour, cellLevel, a cellSet, a layer record) as int64; ASCII or binary, plain
    or ``.gz``; the FoamFile header is optional for ASCII. A binary file's items may be raw labels (labelList) or
    text (a v13 topoSet, whose labels are written as text even in a binary file)."""
    path = str(path)
    raw = _read_bytes(path)
    text = raw.decode('latin-1')
    if _HEADER_RE.search(text):
        header, end = _parse_header(text, path)
        if _is_binary(header):
            src = _BinaryReader(raw, text, header, end, path)
            return src.list(src.label, np.int64, text_items=True)
        body = _strip_comments(text[end:])
    else:
        body = _strip_comments(text)
    arr, _ = _read_flat_list(body, 0, np.int64, path)
    return arr


def _read_points(directory: str) -> np.ndarray:
    path = _find_file(directory, 'points')
    if path is None:
        raise FileNotFoundError(os.path.join(directory, 'points'))
    _, body = _load(path)
    if isinstance(body, _BinaryReader):
        n, br = body.count_open()
        if br != '(':
            raise PolyMeshFormatError(f'{path}: no point list')
        return body.block(n, body.scalar, 3).astype(np.float64).reshape(n, 3)
    m = _COUNT_OPEN_RE.search(body)
    if not m:
        raise PolyMeshFormatError(f'{path}: no point list')
    n = int(m.group(1))
    end = body.rindex(')')
    arr = _numbers(body[m.end():end], float)
    if arr.size != 3 * n:
        raise PolyMeshFormatError(f'{path}: expected {n} points, found {arr.size // 3}')
    return arr.reshape(n, 3)


def _compact_faces(offsets: np.ndarray, data: np.ndarray, path: str) -> list:
    if offsets.size and (offsets[0] != 0 or offsets[-1] != data.size or np.any(np.diff(offsets) < 0)):
        raise PolyMeshFormatError(f'{path}: face offsets do not match the {data.size} face points')
    return [data[offsets[i]:offsets[i + 1]] for i in range(offsets.size - 1)]


def _read_binary_faces(path: str, header: dict, src: _BinaryReader) -> list:
    if header.get('class') == 'faceCompactList':
        offsets = src.list(src.label, np.int64)
        data = src.list(src.label, np.int64)
        return _compact_faces(offsets, data, path)
    # a binary faceList (non-contiguous List<face>): N ( k(raw) k(raw) ... )
    n, br = src.count_open()
    if br != '(':
        raise PolyMeshFormatError(f'{path}: no face list')
    faces = [src.list(src.label, np.int64) for _ in range(n)]
    src.expect(')')
    return faces


def _read_faces(directory: str) -> list:
    path = _find_file(directory, 'faces')
    if path is None:
        raise FileNotFoundError(os.path.join(directory, 'faces'))
    header, body = _load(path)
    if isinstance(body, _BinaryReader):
        return _read_binary_faces(path, header, body)
    if header.get('class') == 'faceCompactList':
        offsets, pos = _read_flat_list(body, 0, np.int64, path)
        data, _ = _read_flat_list(body, pos, np.int64, path)
        return [data[offsets[i]:offsets[i + 1]] for i in range(offsets.size - 1)]
    m = _COUNT_OPEN_RE.search(body)
    if not m:
        raise PolyMeshFormatError(f'{path}: no face list')
    n = int(m.group(1))
    end = body.rindex(')')
    flat = _numbers(body[m.end():end], np.int64)
    # flat = [k0, a.., k1, b.., ...]
    faces = []
    if n and flat.size == n * (int(flat[0]) + 1) and np.all(flat[::int(flat[0]) + 1] == flat[0]):
        k = int(flat[0])
        block = flat.reshape(n, k + 1)[:, 1:]
        faces = [block[i] for i in range(n)]
    else:
        pos = 0
        for _ in range(n):
            k = int(flat[pos])
            faces.append(flat[pos + 1:pos + 1 + k])
            pos += k + 1
        if pos != flat.size:
            raise PolyMeshFormatError(f'{path}: trailing data after {n} faces')
    return faces


# -- brace-aware dictionary scanning (boundary and zones) -------------------

def _match_brace(s: str, i: int) -> int:
    """s[i] == '{' -> index of matching '}' (quotes respected)."""
    depth, in_q = 0, False
    for j in range(i, len(s)):
        c = s[j]
        if in_q:
            if c == '"' and s[j - 1] != '\\':
                in_q = False
        elif c == '"':
            in_q = True
        elif c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return j
    raise PolyMeshFormatError('unbalanced braces')


def _named_blocks(s: str):
    """Yield (name, inner text) for each ``name { ... }`` at top level of s."""
    i, n = 0, len(s)
    while i < n:
        j = s.find('{', i)
        if j < 0:
            return
        name = s[i:j].replace('(', ' ').split()
        name = name[-1] if name else ''
        k = _match_brace(s, j)
        yield name.strip('"'), s[j + 1:k]
        i = k + 1


def _statements(inner: str):
    """Split a dict body into (key, value-text) pairs, nested dicts kept whole."""
    i, n = 0, len(inner)
    while i < n:
        while i < n and inner[i].isspace():
            i += 1
        if i >= n:
            return
        m = re.compile(r'[^\s;{}]+').match(inner, i)
        if not m:
            i += 1
            continue
        key = m.group(0)
        i = m.end()
        while i < n and inner[i].isspace():
            i += 1
        if i < n and inner[i] == '{':
            k = _match_brace(inner, i)
            yield key, inner[i:k + 1]
            i = k + 1
            continue
        start, depth, in_q = i, 0, False
        while i < n:
            c = inner[i]
            if in_q:
                if c == '"' and inner[i - 1] != '\\':
                    in_q = False
            elif c == '"':
                in_q = True
            elif c in '({':
                depth += 1
            elif c in ')}':
                depth -= 1
            elif c == ';' and depth <= 0:
                break
            i += 1
        yield key, inner[start:i].strip()
        i += 1


def _read_boundary(directory: str) -> list:
    path = _find_file(directory, 'boundary')
    if path is None:
        raise FileNotFoundError(os.path.join(directory, 'boundary'))
    # polyMesh/boundary is a non-contiguous list of dictionaries: text even when its header says binary
    text = _read_text(path)
    _, end = _parse_header(text, path)
    body = _strip_comments(text[end:])
    patches = []
    for name, inner in _named_blocks(body):
        d = dict(_statements(inner))
        if 'type' not in d or 'startFace' not in d or 'nFaces' not in d:
            raise PolyMeshFormatError(f'{path}: patch {name!r} lacks type/startFace/nFaces')
        entries = {k: v for k, v in d.items() if k not in _BOUNDARY_SKIP}
        patches.append(Patch(name=name, type=d['type'], startFace=int(d['startFace']),
                             nFaces=int(d['nFaces']), entries=entries))
    return patches


def _binary_zones(src: _BinaryReader, path: str, label_key: str, with_flip: bool) -> dict:
    """``N ( name { [type ...;] <label_key> List<label> M(raw); [flipMap List<bool> M(raw);] } ... )``
    (v13 ZoneList.C:651-669, faceZone.C:804-813)."""
    n, br = src.count_open()
    if br != '(':
        raise PolyMeshFormatError(f'{path}: no zone list')
    out = {}
    for _ in range(n):
        zname = src.word().strip('"')
        src.expect('{')
        labels = flips = None
        while True:
            c = src.peek()
            if c == '}' or not c:
                break
            key = src.word()
            if key == label_key:
                labels = src.list(src.label, np.int64)
                src.expect(';')
            elif key == 'flipMap':
                flips = src.list(src.boolean, np.int64).astype(bool)
                src.expect(';')
            else:
                src.skip_statement()
        src.expect('}')
        if labels is None:
            raise PolyMeshFormatError(f'{path}: zone {zname!r} has no {label_key}')
        if with_flip:
            out[zname] = (labels, np.zeros(labels.size, dtype=bool) if flips is None else flips)
        else:
            out[zname] = labels
    return out


def read_zone_file(path, label_key: str = 'cellLabels', with_flip: bool = False) -> dict:
    """A cellZones / faceZones / pointZones file, ASCII or binary, plain or ``.gz``: {name: labels} or, with
    ``with_flip``, {name: (labels, flipMap)}."""
    path = str(path)
    _, body = _load(path)
    if isinstance(body, _BinaryReader):
        return _binary_zones(body, path, label_key, with_flip)
    out = {}
    for zname, inner in _named_blocks(body):
        k = inner.find(label_key)
        if k < 0:
            raise PolyMeshFormatError(f'{path}: zone {zname!r} has no {label_key}')
        labels, _ = _read_flat_list(inner, k + len(label_key), np.int64, path)
        if with_flip:
            f = inner.find('flipMap')
            if f < 0:
                flips = np.zeros(labels.size, dtype=bool)
            else:
                flips, _ = _read_flat_list(inner, f + len('flipMap'), np.int64, path)
                flips = flips.astype(bool)
            out[zname] = (labels, flips)
        else:
            out[zname] = labels
    return out


def _read_zone_file(directory: str, name: str, label_key: str, with_flip: bool) -> dict:
    path = _find_file(directory, name)
    if path is None:
        return {}
    return read_zone_file(path, label_key, with_flip)


# --------------------------------------------------------------------------
# Public read
# --------------------------------------------------------------------------

def read_polymesh(case_dir, region: str = '') -> PolyMeshTopology:
    """Read constant/[<region>/]polyMesh of ``case_dir`` (ASCII or binary, optionally .gz)."""
    d = mesh_dir(case_dir, region)
    points = _read_points(d)
    faces = _read_faces(d)
    owner = _read_label_file(d, 'owner')
    neighbour = _read_label_file(d, 'neighbour')
    patches = _read_boundary(d)
    return PolyMeshTopology(
        points=points, faces=faces, owner=owner, neighbour=neighbour, patches=patches,
        cellZones=_read_zone_file(d, 'cellZones', 'cellLabels', False),
        faceZones=_read_zone_file(d, 'faceZones', 'faceLabels', True),
        pointZones=_read_zone_file(d, 'pointZones', 'pointLabels', False),
    )


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

_BANNER = """/*--------------------------------*- C++ -*----------------------------------*\\
  =========                 |
  \\\\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox
   \\\\    /   O peration     | Website:  https://openfoam.org
    \\\\  /    A nd           | Version:  13
     \\\\/     M anipulation  |
\\*---------------------------------------------------------------------------*/
"""
_RULE = "// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //\n"
_END = "\n// ************************************************************************* //\n"


def _header(cls: str, obj: str, location: str, note: str = '') -> str:
    note_line = f'    note        "{note}";\n' if note else ''
    return (_BANNER + 'FoamFile\n{\n    format      ascii;\n'
            f'    class       {cls};\n{note_line}    location    "{location}";\n'
            f'    object      {obj};\n}}\n' + _RULE + '\n')


def _location(region: str) -> str:
    return 'constant/' + (region + '/' if region else '') + 'polyMesh'


def _label_lines(arr) -> str:
    a = np.asarray(arr, dtype=np.int64)
    return '\n'.join(map(str, a.tolist()))


def _write(path: str, text: str) -> None:
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)


def _write_points(d, mesh, loc):
    pts = np.asarray(mesh.points, dtype=np.float64)
    lines = '\n'.join('(%s %s %s)' % (repr(x), repr(y), repr(z)) for x, y, z in pts.tolist())
    _write(os.path.join(d, 'points'),
           _header('vectorField', 'points', loc) + f'\n{pts.shape[0]}\n(\n{lines}\n)\n' + _END)


def _write_faces(d, mesh, loc):
    lines = '\n'.join('%d(%s)' % (len(f), ' '.join(map(str, np.asarray(f).tolist())))
                      for f in mesh.faces)
    _write(os.path.join(d, 'faces'),
           _header('faceList', 'faces', loc) + f'\n{len(mesh.faces)}\n(\n{lines}\n)\n' + _END)


def _write_label_list(d, name, arr, loc, note):
    a = np.asarray(arr, dtype=np.int64)
    _write(os.path.join(d, name),
           _header('labelList', name, loc, note) + f'\n{a.size}\n(\n{_label_lines(a)}\n)\n' + _END)


def _write_boundary(d, mesh, loc):
    out = [f'{len(mesh.patches)}\n(\n']
    for p in mesh.patches:
        out.append(f'    {p.name}\n    {{\n        type            {p.type};\n')
        for k, v in (p.entries or {}).items():
            v = str(v).strip()
            if v.startswith('{'):
                out.append(f'        {k}\n        {v}\n')
            else:
                out.append(f'        {k:<15} {v};\n')
        out.append(f'        nFaces          {int(p.nFaces)};\n'
                   f'        startFace       {int(p.startFace)};\n    }}\n')
    out.append(')\n')
    _write(os.path.join(d, 'boundary'), _header('polyBoundaryMesh', 'boundary', loc) + '\n' + ''.join(out) + _END)


def _zone_text(cls, obj, loc, zones, label_key, flips):
    out = [f'{len(zones)}\n(\n']
    for name, val in zones.items():
        labels, flip = val if flips else (val, None)
        a = np.asarray(labels, dtype=np.int64)
        out.append(f'{name}\n{{\n{label_key}      List<label> \n{a.size}\n(\n{_label_lines(a)}\n)\n;\n')
        if flips:
            fl = np.asarray(flip, dtype=bool)
            if fl.size != a.size:
                raise ValueError(f'zone {name!r}: flipMap length {fl.size} != {a.size} labels')
            body = ' '.join('1' if x else '0' for x in fl.tolist())
            out.append(f'flipMap         List<bool> \n{fl.size}\n(\n{body}\n)\n;\n')
        out.append('}\n')
    out.append(')\n')
    return _header(cls, obj, loc) + '\n' + ''.join(out) + _END


def write_zones(mesh_directory, cellZones=None, faceZones=None, pointZones=None,
                region: str = '') -> None:
    """Write zone files into an existing polyMesh directory.

    Only the non-empty dicts passed are written (cellZones: name -> cell ids;
    faceZones: name -> (face ids, flipMap); pointZones: name -> point ids).
    Points, faces, owner, neighbour and boundary are not touched; nothing is
    deleted. ``region`` only affects the ``location`` entry in the header.
    """
    d = str(mesh_directory)
    loc = _location(region)
    os.makedirs(d, exist_ok=True)
    if cellZones:
        _write(os.path.join(d, 'cellZones'),
               _zone_text('cellZoneList', 'cellZones', loc, cellZones, 'cellLabels', False))
    if faceZones:
        _write(os.path.join(d, 'faceZones'),
               _zone_text('faceZoneList', 'faceZones', loc, faceZones, 'faceLabels', True))
    if pointZones:
        _write(os.path.join(d, 'pointZones'),
               _zone_text('pointZoneList', 'pointZones', loc, pointZones, 'pointLabels', False))


def write_polymesh(mesh: PolyMeshTopology, case_dir, region: str = '') -> str:
    """Write ``mesh`` as ASCII constant/[<region>/]polyMesh; returns the directory.

    Zone files are written only for non-empty zone dicts. Existing files that
    are not rewritten (e.g. a zone file when the matching dict is empty) are
    left in place; nothing is deleted.
    """
    d = mesh_dir(case_dir, region)
    os.makedirs(d, exist_ok=True)
    loc = _location(region)
    note = (f'nPoints: {mesh.nPoints} nCells: {mesh.nCells} '
            f'nFaces: {mesh.nFaces} nInternalFaces: {mesh.nInternalFaces}')
    _write_points(d, mesh, loc)
    _write_faces(d, mesh, loc)
    _write_label_list(d, 'owner', mesh.owner, loc, note)
    _write_label_list(d, 'neighbour', mesh.neighbour, loc, note)
    _write_boundary(d, mesh, loc)
    write_zones(d, mesh.cellZones, mesh.faceZones, mesh.pointZones, region=region)
    return d
