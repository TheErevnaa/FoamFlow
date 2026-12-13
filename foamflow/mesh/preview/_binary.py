"""Bounded reads of the binary lists of a polyMesh.

Ported from FoamMesh ``core/mesh/poly_mesh_binary.py`` (same owner, same
licence) and connected to the boundary-only read, which the source did not do.
Adapted:

* a plain file is memory-mapped and only the boundary's part of ``faces`` and
  the points the boundary uses are copied out, so memory follows the boundary,
  not the file; a ``.gz`` member is decompressed whole (it cannot be mapped);
* the label width (32/64) and scalar width (64, or 32) come from the FoamFile
  ``arch`` entry; without one, each candidate width must close the list
  exactly where its count says and be followed by what the file allows. A body
  more than one width satisfies is refused (``binary_width_ambiguous``), a
  big-endian ``arch`` is refused (``unsupported_encoding``). Nothing guesses.

What OpenFOAM writes in binary: a list is ``N`` then ``(`` then ``N`` raw
entries then ``)``; an empty list is the bare count ``0``; binary ``faces``
are ``class faceCompactList``: an offsets list of ``nFaces + 1`` labels, then
the flat vertex list.

No Qt, no VTK.
"""
from __future__ import annotations

import mmap
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

import numpy as np

from foamflow.mesh.preview._foam_file import (
    FOAMFILE, HEAD_BYTES, PolyMeshReadError, parse_header, read_bytes,
    read_count, require_member, skip_blank)

LABEL_WIDTHS = (4, 8)
SCALAR_WIDTHS = (8, 4)
_ARCH = re.compile(r'(LSB|MSB)|label\s*=\s*(\d+)|scalar\s*=\s*(\d+)')
_SPACE = b' \t\r\n\f\v'
#: Rows of points gathered per step, so a cancel is seen on a huge mesh.
GATHER_ROWS = 4_000_000


def _no_check() -> None:
    return None


def arch_widths(header: dict, path: Path) -> tuple[int | None, int | None]:
    """``(label bytes, scalar bytes)`` stated by an ``arch`` entry, else None."""
    arch = header.get('arch')
    if not arch:
        return None, None
    label = scalar = None
    for order, label_bits, scalar_bits in _ARCH.findall(arch):
        if order == 'MSB':
            raise PolyMeshReadError(
                'unsupported_encoding',
                f'{path} is written big-endian ({arch}); only little-endian '
                'binary is decoded', path=path)
        if label_bits:
            label = int(label_bits) // 8
        if scalar_bits:
            scalar = int(scalar_bits) // 8
    if label not in (None, *LABEL_WIDTHS) or scalar not in (None, *SCALAR_WIDTHS):
        raise PolyMeshReadError(
            'unsupported_encoding',
            f'{path} states arch {arch!r}; only 32/64-bit labels and '
            '32/64-bit scalars are decoded', path=path)
    return label, scalar


@contextmanager
def open_member(path: Path):
    """``(header, buffer, body start)``; the buffer is an mmap or bytes.

    Every numpy view taken on an mmap must be dropped before the block exits
    (copy what is kept), or closing the map raises ``BufferError``.
    """
    if path.suffix == '.gz':
        raw = read_bytes(path)
        header = parse_header(raw[:HEAD_BYTES], path)
        yield header, raw, FOAMFILE.search(raw).end()
        return
    with open(path, 'rb') as stream:
        if path.stat().st_size == 0:
            raise PolyMeshReadError('not_a_foam_file', f'{path} is empty', path=path)
        buffer = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            head = bytes(buffer[:HEAD_BYTES])
            header = parse_header(head, path)
            yield header, buffer, FOAMFILE.search(head).end()
        finally:
            buffer.close()


def only_blank_after(raw, at: int) -> bool:
    return skip_blank(raw, at) == len(raw)


def locate_list(raw, at: int, *, components: int, widths, hint: str,
                follows: Callable[[int, int], bool]) -> tuple[int, int, int, int]:
    """Locate one binary list starting at or after ``at``.

    Returns ``(body offset, count, width, offset after the list)``.
    ``follows(offset, width)`` says whether what comes after a candidate's
    closing ``)`` is what the file allows there.
    """
    count, at = read_count(raw, at, hint)
    # OpenFOAM writes ``N\\n(``: whitespace only, never a comment, between.
    while at < len(raw) and raw[at] in _SPACE:
        at += 1
    if at >= len(raw) or raw[at:at + 1] != b'(':
        if raw[at:at + 1] == b'{':
            raise PolyMeshReadError(
                'unsupported_encoding',
                f'{hint} is a uniform binary list, which this reader does not '
                'decode')
        if count == 0:
            return at, 0, widths[0], at
        raise PolyMeshReadError(
            'malformed_list', f'{hint} declares {count} entries but has no list body')
    open_at = at + 1
    fits = []
    for width in widths:
        close = open_at + count * components * width
        if raw[close:close + 1] == b')' and follows(close + 1, width):
            fits.append((width, close))
    if count == 0 and fits:
        return open_at, 0, widths[0], fits[0][1] + 1
    if not fits:
        stated = ' or '.join(str(width) for width in widths)
        raise PolyMeshReadError(
            'malformed_list',
            f'{hint} declares {count} entries but its binary body does not '
            f'close after {count} entries of {stated} bytes')
    if len(fits) > 1:
        raise PolyMeshReadError(
            'binary_width_ambiguous',
            f'{hint}: the binary body closes cleanly as both '
            f'{fits[0][0]}- and {fits[1][0]}-byte entries and the header has '
            'no arch entry to say which')
    width, close = fits[0]
    return open_at, count, width, close + 1


def _view(raw, offset: int, count: int, dtype) -> np.ndarray:
    if count == 0:
        return np.empty(0, dtype=dtype)
    return np.frombuffer(raw, dtype=dtype, count=count, offset=offset)


def _label_dtype(width: int) -> str:
    return '<i4' if width == 4 else '<i8'


def _scalar_dtype(width: int) -> str:
    return '<f8' if width == 8 else '<f4'


def _widths(stated: int | None, default) -> tuple:
    return (stated,) if stated is not None else tuple(default)


def check_compact(offsets: np.ndarray, flat: np.ndarray, hint: str) -> None:
    """A faceCompactList's offsets start at 0, never fall, end at the flat size."""
    if offsets.size == 0:
        if flat.size:
            raise PolyMeshReadError('malformed_list', f'{hint} has vertices but no offsets')
        return
    if (offsets[0] != 0 or offsets[-1] != flat.size
            or np.any(np.diff(offsets) < 0)):
        raise PolyMeshReadError(
            'malformed_list',
            f'{hint} offsets do not run from 0 to its {flat.size} vertices')


def read_boundary_faces(mesh: Path, face_base: int, *,
                        check: Callable[[], None] = _no_check
                        ) -> tuple[np.ndarray, np.ndarray, int]:
    """``(flat vertices, offsets, label width)`` of the faces from ``face_base``.

    Only the offsets from ``face_base`` on and the vertices they address are
    copied out of the file.
    """
    path = require_member(mesh, 'faces')
    with open_member(path) as (header, raw, start):
        if header.get('class', 'faceList') != 'faceCompactList':
            raise PolyMeshReadError(
                'unsupported_encoding',
                f'{path} is a binary {header.get("class")}; OpenFOAM writes '
                'binary faces only as faceCompactList', path=path)
        stated, _scalar = arch_widths(header, path)

        def second_list_closes(at: int, width: int) -> bool:
            try:
                _o, _n, _w, end = locate_list(
                    raw, at, components=1, widths=(width,), hint='faces',
                    follows=lambda after, _x: only_blank_after(raw, after))
            except PolyMeshReadError:
                return False
            return end <= len(raw)

        off_at, n_offsets, width, end = locate_list(
            raw, start, components=1, widths=_widths(stated, LABEL_WIDTHS),
            hint='faces offsets', follows=second_list_closes)
        flat_at, n_flat, _w, _end = locate_list(
            raw, end, components=1, widths=(width,), hint='faces',
            follows=lambda at, _x: only_blank_after(raw, at))
        check()
        n_faces = max(n_offsets - 1, 0)
        if face_base > n_faces:
            raise PolyMeshReadError(
                'inconsistent_mesh', f'{path}: the boundary starts past the faces',
                path=path)
        dtype = _label_dtype(width)
        view = _view(raw, off_at, n_offsets, dtype)
        offsets = np.array(view[face_base:], dtype=np.int64)
        first = int(view[0]) if n_offsets else 0
        del view
        if n_offsets and (first != 0 or int(offsets[-1]) != n_flat
                          or np.any(np.diff(offsets) < 0)):
            raise PolyMeshReadError(
                'malformed_list',
                f'faces offsets do not run from 0 to its {n_flat} vertices',
                path=path)
        lo = int(offsets[0]) if offsets.size else 0
        hi = int(offsets[-1]) if offsets.size else 0
        check()
        flat_view = _view(raw, flat_at + lo * width, hi - lo, dtype)
        flat = np.array(flat_view, dtype=np.int64)
        del flat_view
    return flat, offsets - lo, width


def _points_list(raw, start: int, header: dict, path: Path):
    _label, scalar = arch_widths(header, path)
    at, count, width, _end = locate_list(
        raw, start, components=3, widths=_widths(scalar, SCALAR_WIDTHS),
        hint='points', follows=lambda after, _w: only_blank_after(raw, after))
    return at, count, width


def read_used_points(mesh: Path, used: np.ndarray, *,
                     check: Callable[[], None] = _no_check) -> np.ndarray:
    """``points[used]`` as ``(len(used), 3)`` float64, gathered from the map."""
    path = require_member(mesh, 'points')
    with open_member(path) as (header, raw, start):
        at, count, width = _points_list(raw, start, header, path)
        if used.size and int(used[-1]) >= count:
            raise PolyMeshReadError(
                'inconsistent_mesh',
                f'{mesh} addresses point {int(used[-1])} of {count}', path=mesh)
        view = _view(raw, at, count * 3, _scalar_dtype(width)).reshape(-1, 3)
        out = np.empty((used.size, 3), dtype=np.float64)
        for first in range(0, used.size, GATHER_ROWS):
            check()
            part = used[first:first + GATHER_ROWS]
            out[first:first + part.size] = view[part]
        del view
    if not np.all(np.isfinite(out)):
        raise PolyMeshReadError('malformed_list', 'points holds a non-finite coordinate')
    return out


def points_bounds(mesh: Path, *, check: Callable[[], None] = _no_check):
    """``(low, high)`` of every point, from the map in slices, or None."""
    path = require_member(mesh, 'points')
    with open_member(path) as (header, raw, start):
        at, count, width = _points_list(raw, start, header, path)
        if count == 0:
            return None
        view = _view(raw, at, count * 3, _scalar_dtype(width)).reshape(-1, 3)
        low = np.full(3, np.inf)
        high = np.full(3, -np.inf)
        for first in range(0, count, GATHER_ROWS):
            check()
            block = view[first:first + GATHER_ROWS]
            low = np.minimum(low, block.min(axis=0))
            high = np.maximum(high, block.max(axis=0))
            del block
        del view
    return low, high
