"""Standalone ASCII polyMesh reader / writer for moving-body remeshing.

Reads and writes constant/polyMesh (or constant/<region>/polyMesh) as the
contracts.PolyMeshTopology. No Qt, no CoreDB. Numpy does the bulk parsing, so
a 1M-cell mesh reads in seconds.

Supported on read: ASCII only, plain or ``.gz``; ``faceList`` and
``faceCompactList`` faces; uniform ``N{v}`` list shorthand; cellZones,
faceZones (with flipMap) and pointZones when present. Binary files raise
BinaryMeshError (run ``foamFormatConvert -ascii``).

Read prefers ``<file>`` over ``<file>.gz`` when both exist.

Writing never deletes anything: ``write_polymesh`` writes the zone files only
for non-empty zone dicts and leaves any existing zone file for an empty dict
untouched (so a stale zone file may survive; remove it yourself if wanted).
Files are written uncompressed; an old ``.gz`` twin is not removed.
"""
from __future__ import annotations

import gzip
import os
import re
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh.contracts import Patch, PolyMeshTopology


class BinaryMeshError(ValueError):
    """The mesh (or a zone file) is in binary format."""


class PolyMeshFormatError(ValueError):
    """A polyMesh file could not be parsed."""


_BINARY_MSG = ("{path} is a binary OpenFOAM file; FoamFlow cannot parse binary fields. "
               "Run `foamFormatConvert -ascii` on the case first.")
_BOUNDARY_SKIP = ('type', 'startFace', 'nFaces')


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


def _read_text(path: str) -> str:
    opener = gzip.open if path.endswith('.gz') else open
    with opener(path, 'rb') as fh:
        raw = fh.read()
    return raw.decode('utf-8', errors='replace')


_HEADER_RE = re.compile(r'FoamFile\s*\{(.*?)\}', re.S)
_BLOCK_COMMENT_RE = re.compile(r'/\*.*?\*/', re.S)
_LINE_COMMENT_RE = re.compile(r'//[^\n]*')


def _split_header(text: str, path: str):
    """-> (header dict, body text with comments removed)."""
    m = _HEADER_RE.search(text)
    if not m:
        raise PolyMeshFormatError(f'{path}: no FoamFile header')
    header = {}
    for stmt in m.group(1).split(';'):
        parts = stmt.split(None, 1)
        if len(parts) == 2:
            header[parts[0]] = parts[1].strip().strip('"')
    if header.get('format', 'ascii') == 'binary':
        raise BinaryMeshError(_BINARY_MSG.format(path=path))
    body = text[m.end():]
    body = _BLOCK_COMMENT_RE.sub(' ', body)
    body = _LINE_COMMENT_RE.sub(' ', body)
    return header, body


_COUNT_OPEN_RE = re.compile(r'(\d+)\s*([({])')


def _numbers(chunk: str, dtype):
    chunk = chunk.replace('(', ' ').replace(')', ' ')
    if not chunk.strip():
        return np.empty(0, dtype=dtype)
    arr = np.fromstring(chunk, dtype=np.float64 if dtype is float else np.int64, sep=' ')
    return arr.astype(dtype, copy=False)


def _read_flat_list(body: str, pos: int, dtype, path: str, scalar_type=None):
    """Parse ``N(...)`` or ``N{v}`` at/after pos. -> (array, end position)."""
    m = _COUNT_OPEN_RE.search(body, pos)
    if not m:
        raise PolyMeshFormatError(f'{path}: list not found')
    n = int(m.group(1))
    if m.group(2) == '{':
        end = body.index('}', m.end())
        val = body[m.end():end].strip()
        v = {'true': 1, 'false': 0}.get(val)
        if v is None:
            v = float(val) if dtype is float else int(val)
        return np.full(n, v, dtype=dtype), end + 1
    end = body.index(')', m.end())
    arr = _numbers(body[m.end():end], dtype)
    if arr.size != n:
        raise PolyMeshFormatError(f'{path}: expected {n} entries, found {arr.size}')
    return arr, end + 1


def _read_label_file(directory: str, name: str) -> np.ndarray:
    path = _find_file(directory, name)
    if path is None:
        raise FileNotFoundError(os.path.join(directory, name))
    _, body = _split_header(_read_text(path), path)
    arr, _ = _read_flat_list(body, 0, np.int64, path)
    return arr


def _read_points(directory: str) -> np.ndarray:
    path = _find_file(directory, 'points')
    if path is None:
        raise FileNotFoundError(os.path.join(directory, 'points'))
    _, body = _split_header(_read_text(path), path)
    m = _COUNT_OPEN_RE.search(body)
    if not m:
        raise PolyMeshFormatError(f'{path}: no point list')
    n = int(m.group(1))
    end = body.rindex(')')
    arr = _numbers(body[m.end():end], float)
    if arr.size != 3 * n:
        raise PolyMeshFormatError(f'{path}: expected {n} points, found {arr.size // 3}')
    return arr.reshape(n, 3)


def _read_faces(directory: str) -> list:
    path = _find_file(directory, 'faces')
    if path is None:
        raise FileNotFoundError(os.path.join(directory, 'faces'))
    header, body = _split_header(_read_text(path), path)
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
    _, body = _split_header(_read_text(path), path)
    patches = []
    for name, inner in _named_blocks(body):
        d = dict(_statements(inner))
        if 'type' not in d or 'startFace' not in d or 'nFaces' not in d:
            raise PolyMeshFormatError(f'{path}: patch {name!r} lacks type/startFace/nFaces')
        entries = {k: v for k, v in d.items() if k not in _BOUNDARY_SKIP}
        patches.append(Patch(name=name, type=d['type'], startFace=int(d['startFace']),
                             nFaces=int(d['nFaces']), entries=entries))
    return patches


def _read_zone_file(directory: str, name: str, label_key: str, with_flip: bool) -> dict:
    path = _find_file(directory, name)
    if path is None:
        return {}
    _, body = _split_header(_read_text(path), path)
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


# --------------------------------------------------------------------------
# Public read
# --------------------------------------------------------------------------

def read_polymesh(case_dir, region: str = '') -> PolyMeshTopology:
    """Read constant/[<region>/]polyMesh of ``case_dir`` (ASCII, optionally .gz)."""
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
