"""Bounded reads of the ASCII lists of a polyMesh: boundary faces, used points.

Ported from FoamMesh ``core/mesh/poly_mesh_boundary.py`` (the streamed,
vectorised list reads and the boundary-only face read; same owner, same
licence) and adapted:

* the boundary faces are read without tokenising the internal faces: they are
  counted by their closing parens, as in the source;
* points are streamed and only the rows the boundary uses are kept, so memory
  follows the boundary rather than the ``points`` file (the source kept every
  point);
* every streamed loop calls a ``check`` callback so a caller can cancel.

Each read first tries the streamed, vectorised path and falls back to a
token-by-token read whenever the vectorised one cannot be certain it returns
the same thing (an odd character, a comment near the list count, a face not
written ``n(a b c)``). Only a list whose body disagrees with its own count is
refused.

No Qt, no VTK.
"""
from __future__ import annotations

import gzip
import logging
import mmap
from pathlib import Path
from typing import Callable

import numpy as np

from foamflow.mesh.preview import _ascii_scan as _scan
from foamflow.mesh.preview._foam_file import (
    COMMENT_BLOCK, FOAMFILE, HEAD_BYTES, PolyMeshReadError, leading_count, parse_header,
    read_bytes, require_member, strip_comments, uncompressed_size)

logger = logging.getLogger(__name__)

#: The fallback byte scan steps through the internal faces this many bytes at a
#: time, so its memory is one chunk however large the file is.
SCAN_CHUNK = 16 * 1024 * 1024


def _no_check() -> None:
    return None


def numbers(text: bytes, dtype) -> np.ndarray:
    """Parse a whitespace/paren separated numeric list (empty is legitimate)."""
    kind = {np.dtype(np.int64): 'label',
            np.dtype(np.float64): 'scalar'}.get(np.dtype(dtype))
    if kind is not None:
        try:
            return _scan.scan(text, kind)
        except _scan.Irregular:
            pass    # read it token by token below
    tokens = text.replace(b'(', b' ').replace(b')', b' ').split()
    if not tokens:
        return np.empty(0, dtype=dtype)
    cast = int if np.issubdtype(dtype, np.integer) else float
    try:
        return np.fromiter(map(cast, tokens), dtype=dtype, count=len(tokens))
    except ValueError:
        # A stray keyword or a closing banner among the numbers: stop at the
        # first token that is not a number, as OpenFOAM's own parser would.
        kept = []
        for token in tokens:
            try:
                kept.append(cast(token))
            except ValueError:
                break
        return np.fromiter(kept, dtype=dtype, count=len(kept))


# --------------------------------------------------------------------------- #
# Streamed access
# --------------------------------------------------------------------------- #

def _raw_list_open(head: bytes, start: int, hint: str) -> int:
    """Offset of the list's opening paren, stepping over comments."""
    position = start
    while True:
        paren = head.find(b'(', position)
        if paren < 0:
            raise PolyMeshReadError('malformed_list', f'{hint} has no list body')
        block = head.find(b'/*', position, paren)
        line = head.find(b'//', position, paren)
        if block < 0 and line < 0:
            return paren
        if line < 0 or 0 <= block < line:
            end = head.find(b'*/', block + 2)
            if end < 0:
                raise PolyMeshReadError('malformed_list', f'{hint} has no list body')
            position = end + 2
        else:
            end = head.find(b'\n', line)
            position = len(head) if end < 0 else end + 1


def _open_list(mesh: Path, name: str):
    """``(stream, count, first, body_bytes)`` for a streamed read, or None.

    ``first`` is what the head read holds past the list's opening paren; the
    stream is positioned after it. None whenever the token read might see the
    header or the count differently; that read then decides.
    """
    path = require_member(mesh, name)
    stream = gzip.open(path, 'rb') if path.suffix == '.gz' else open(path, 'rb')
    try:
        head = stream.read(HEAD_BYTES)
        match = FOAMFILE.search(head)
        if match is None:
            raise _scan.Irregular('no FoamFile header in the head')
        header = parse_header(head, path)
        if header.get('format', 'ascii') != 'ascii':
            raise _scan.Irregular('not ASCII')
        if name == 'faces' and header.get('class', 'faceList') == 'faceCompactList':
            raise _scan.Irregular('faceCompactList')
        open_at = _raw_list_open(head, match.end(), name)
        # The count and the paren are certain only when no comment is open
        # across either.
        prefix = head[match.end():open_at + 1]
        stripped = strip_comments(prefix)
        if (stripped.find(b'(') != len(stripped) - 1
                or b'/*' in COMMENT_BLOCK.sub(b' ', prefix)):
            raise _scan.Irregular('a comment around the list count')
        count, _open = leading_count(stripped, name)
        body = max(0, uncompressed_size(path) - open_at - 1)
        return stream, count, head[open_at + 1:], body
    except Exception as error:      # the token read refuses it, or reads it
        stream.close()
        logger.debug('streamed read of %s fell back: %s', name, error)
        return None


class _Growing:
    """A flat array appended to in place, grown rarely, trimmed once."""

    def __init__(self, dtype, capacity: int):
        self.array = np.empty(max(int(capacity), 16), dtype=dtype)
        self.size = 0

    def extend(self, values: np.ndarray) -> None:
        end = self.size + values.size
        if end > self.array.size:
            self.array.resize(max(end, int(self.array.size * 1.25)), refcheck=False)
        self.array[self.size:end] = values
        self.size = end

    def done(self) -> np.ndarray:
        if self.array.size != self.size:
            self.array.resize(self.size, refcheck=False)
        return self.array


def _skip_faces_stream(stream, first: bytes, faces: int, check) -> bytes:
    """What follows the ``faces``-th ``)``, counting parens, not tokens."""
    remaining = faces
    data = first
    while remaining > 0:
        check()
        if not data:
            data = stream.read(_scan.BLOCK)
            if not data:
                raise _scan.Irregular('faces ran out while skipping')
        found = data.count(b')')
        if found >= remaining:
            marks = np.flatnonzero(np.frombuffer(data, dtype=np.uint8) == 0x29)
            local = int(marks[remaining - 1]) + 1
            if b'/' in data[:local]:
                raise _scan.Irregular('a comment among the skipped faces')
            return data[local:]
        if b'/' in data:
            raise _scan.Irregular('a comment among the skipped faces')
        remaining -= found
        data = b''
    return data


def _scan_faces(stream, first: bytes, count: int, body: int, check
                ) -> tuple[np.ndarray, np.ndarray]:
    """``(flat vertices, offsets)`` of ``count`` faces written ``n(a b c)``.

    Each face's size is the label right before its ``(``; the sizes must chain
    from the first label to the last, else :class:`Irregular`.
    """
    offsets = np.empty(count + 1, dtype=np.int64)
    offsets[0] = 0
    vertices = None
    expected = seen = faces = 0
    for piece in _scan.pieces(stream, strip_comments=strip_comments, first=first):
        check()
        values, heads = _scan.scan_labels(piece, heads=True)
        at = np.flatnonzero(heads)
        if at.size:
            sizes = values[at]
            following = at + 1 + sizes
            if (seen + int(at[0]) != expected
                    or not np.array_equal(following[:-1], at[1:])):
                raise _scan.Irregular('a face size off the walk')
            if faces + at.size > count:
                raise _scan.Irregular('more faces than declared')
            offsets[faces + 1:faces + 1 + at.size] = sizes
            faces += int(at.size)
            expected = seen + int(following[-1])
            kept = values[~heads]
        else:
            kept = values
        if expected < seen + values.size:
            raise _scan.Irregular('a face without its size')
        seen += int(values.size)
        if vertices is None:
            estimate = body * kept.size // max(1, len(piece))
            vertices = _Growing(np.int64, estimate + estimate // 16)
        vertices.extend(kept)
    if faces != count or expected != seen:
        raise _scan.Irregular('the faces do not match their count')
    np.cumsum(offsets[1:], out=offsets[1:])
    flat = vertices.done() if vertices is not None else np.empty(0, dtype=np.int64)
    return flat, offsets


def _stream_faces(mesh: Path, face_base: int, check):
    """``(flat vertices, offsets)`` from face ``face_base`` on, or None."""
    opened = _open_list(mesh, 'faces')
    if opened is None:
        return None
    stream, count, first, _body = opened
    try:
        with stream:
            if face_base > count:
                raise _scan.Irregular('the boundary starts past the faces')
            if face_base:
                first = _skip_faces_stream(stream, first, face_base, check)
            # The boundary is a small share of the file: size the first
            # allocation from what is left rather than from the whole body.
            return _scan_faces(stream, first, count - face_base,
                               max(1, len(first)), check)
    except _scan.Irregular as error:
        logger.debug('streamed faces read fell back: %s', error)
        return None


def faces_from_flat(flat: np.ndarray, count: int, *, declared: int | None = None
                    ) -> tuple[np.ndarray, np.ndarray]:
    """``(flat vertices, offsets)`` from the tokens of ``count`` faces."""
    declared = count if declared is None else declared
    # One face size throughout (hex or tet meshes): a reshape, not a walk.
    if count and flat.size == count * (1 + flat[0]):
        width = int(flat[0])
        grid = flat.reshape(count, width + 1)
        if np.all(grid[:, 0] == width):
            offsets = np.arange(count + 1, dtype=np.int64) * width
            return np.ascontiguousarray(grid[:, 1:].reshape(-1)), offsets
    # Ragged: walk the sizes over a Python list, then mask the size tokens out.
    data = flat.tolist()
    total = len(data)
    heads = []
    position = 0
    while position < total:
        size = data[position]
        if size < 0 or position + 1 + size > total:
            raise PolyMeshReadError(
                'malformed_list',
                f'faces declares {declared} entries but ran out at '
                f'{declared - count + len(heads)}')
        heads.append(position)
        position += 1 + size
    if len(heads) != count:
        raise PolyMeshReadError(
            'malformed_list',
            f'faces declares {declared} entries but holds '
            f'{declared - count + len(heads)}')
    heads = np.array(heads, dtype=np.int64)
    offsets = np.zeros(count + 1, dtype=np.int64)
    np.cumsum(flat[heads], out=offsets[1:])
    keep = np.ones(total, dtype=bool)
    keep[heads] = False
    return flat[keep], offsets


class _CommentInList(Exception):
    """A comment inside a list body: the byte scan cannot count past it."""


def _open_raw(path: Path):
    """``(buffer, stream)``: mapped when plain, decompressed when ``.gz``."""
    if path.suffix == '.gz':
        return read_bytes(path), None
    stream = open(path, 'rb')
    try:
        if path.stat().st_size == 0:
            return b'', stream
        return mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ), stream
    except BaseException:
        stream.close()
        raise


def _close_raw(buffer, stream) -> None:
    close = getattr(buffer, 'close', None)
    if callable(close):
        close()
    if stream is not None:
        stream.close()


def _raw_member(mesh: Path, name: str):
    """``(buffer, stream, list_open_at, count)`` for one list file."""
    path = require_member(mesh, name)
    buffer, stream = _open_raw(path)
    try:
        head = bytes(buffer[:HEAD_BYTES])
        parse_header(head, path)
        end = FOAMFILE.search(head).end()
        count, _stripped_open = leading_count(strip_comments(head[end:]), name)
        open_at = _raw_list_open(head, end, name)
        return buffer, stream, open_at, count
    except BaseException:
        _close_raw(buffer, stream)
        raise


def _skip_faces(buffer, start: int, faces: int, *, declared: int, check) -> int:
    """Offset just past the ``faces``-th ``)`` at or after ``start``."""
    if faces <= 0:
        return start
    remaining = faces
    position = start
    total = len(buffer)
    carry = b''
    while True:
        check()
        if position >= total:
            raise PolyMeshReadError(
                'malformed_list',
                f'faces declares {declared} entries but ran out at '
                f'{faces - remaining}')
        end = min(total, position + SCAN_CHUNK)
        chunk = bytes(buffer[position:end])
        found = chunk.count(b')')
        if found >= remaining:
            marks = np.flatnonzero(np.frombuffer(chunk, dtype=np.uint8) == 0x29)
            local = int(marks[remaining - 1]) + 1
            chunk = chunk[:local]
        if b'/*' in carry + chunk or b'//' in carry + chunk:
            raise _CommentInList
        if found >= remaining:
            return position + len(chunk)
        remaining -= found
        carry = chunk[-1:]
        position = end


def _read_all_faces_tokens(mesh: Path) -> tuple[np.ndarray, np.ndarray]:
    """Every face, token by token: the slow read for an irregular file."""
    path = require_member(mesh, 'faces')
    raw = read_bytes(path)
    header = parse_header(raw, path)
    payload = strip_comments(raw[FOAMFILE.search(raw).end():])
    if header.get('class', 'faceList') == 'faceCompactList':
        return read_ascii_compact_faces(payload)
    count, open_at = leading_count(payload, 'faces')
    return faces_from_flat(numbers(payload[open_at:], np.int64), count)


def read_ascii_compact_faces(payload: bytes) -> tuple[np.ndarray, np.ndarray]:
    """``(flat vertices, offsets)`` of an ASCII faceCompactList payload."""
    from foamflow.mesh.preview._binary import check_compact

    lists = []
    rest = payload
    for hint in ('faces offsets', 'faces'):
        count, open_at = leading_count(rest, hint)
        close = rest.find(b')', open_at)
        if close < 0:
            raise PolyMeshReadError('malformed_list', f'{hint} has no closing paren')
        values = numbers(rest[open_at + 1:close], np.int64)
        if values.size != count:
            raise PolyMeshReadError(
                'malformed_list',
                f'{hint} declares {count} entries but holds {values.size}')
        lists.append(values)
        rest = rest[close + 1:]
    offsets, flat = lists
    check_compact(offsets, flat, 'faces')
    return flat, offsets


def read_boundary_faces(mesh: Path, face_base: int, *,
                        compact: bool = False,
                        check: Callable[[], None] = _no_check
                        ) -> tuple[np.ndarray, np.ndarray]:
    """``(flat vertices, offsets)`` of the ASCII faces from ``face_base`` on."""
    if compact:
        flat, offsets = _read_all_faces_tokens(mesh)
        lo = offsets[face_base]
        return np.ascontiguousarray(flat[lo:]), offsets[face_base:] - lo
    fast = _stream_faces(mesh, face_base, check)
    if fast is not None:
        return fast
    buffer, stream, open_at, count = _raw_member(mesh, 'faces')
    start = None
    try:
        try:
            start = _skip_faces(buffer, open_at + 1, face_base,
                                declared=count, check=check)
        except _CommentInList:
            start = None
        if start is not None:
            tail = strip_comments(bytes(buffer[start:]))
    finally:
        _close_raw(buffer, stream)
    if start is None:
        # A comment inside the list: rare enough to afford the full read.
        flat, offsets = _read_all_faces_tokens(mesh)
        lo = offsets[face_base]
        return np.ascontiguousarray(flat[lo:]), offsets[face_base:] - lo
    return faces_from_flat(numbers(tail, np.int64), count - face_base,
                           declared=count)


# --------------------------------------------------------------------------- #
# Points
# --------------------------------------------------------------------------- #

def _rows_wanted(base: int, rows: np.ndarray, used: np.ndarray) -> np.ndarray:
    """Rows ``base..base+len(rows)`` whose index is in sorted ``used``."""
    lo = np.searchsorted(used, base)
    hi = np.searchsorted(used, base + rows.shape[0])
    return rows[used[lo:hi] - base]


def read_used_points(mesh: Path, used: np.ndarray, *,
                     check: Callable[[], None] = _no_check) -> np.ndarray:
    """``points[used]`` as ``(len(used), 3)`` float64, streamed.

    ``used`` is sorted and unique. Only one piece's numbers and the kept rows
    exist at once. Every point is ``(x y z)``; the parens are separators.
    """
    opened = _open_list(mesh, 'points')
    if opened is not None:
        stream, count, first, _body = opened
        try:
            with stream:
                kept = []
                carry = np.empty(0, dtype=np.float64)
                base = extra = 0
                for piece in _scan.pieces(stream, strip_comments=strip_comments,
                                          first=first):
                    check()
                    values = _scan.scan_scalars(piece)
                    if base >= count:
                        extra += values.size
                        continue
                    if carry.size:
                        values = np.concatenate([carry, values])
                    whole = values.size - values.size % 3
                    carry = values[whole:]
                    if whole:
                        rows = values[:whole].reshape(-1, 3)
                        if base + rows.shape[0] > count:
                            extra += 3 * (base + rows.shape[0] - count)
                            rows = rows[:count - base]
                        kept.append(_rows_wanted(base, rows, used))
                        base += rows.shape[0]
            if base != count or carry.size or extra:
                raise PolyMeshReadError(
                    'malformed_list',
                    f'points declares {count} entries but holds '
                    f'{base + (carry.size + extra) / 3:g}')
            if not kept:
                return np.empty((0, 3), dtype=np.float64)
            return np.concatenate(kept)
        except _scan.Irregular as error:
            logger.debug('streamed points read fell back: %s', error)
    # Token read of the whole list, then the selection.
    path = require_member(mesh, 'points')
    raw = read_bytes(path)
    payload = strip_comments(raw[FOAMFILE.search(raw).end():])
    count, open_at = leading_count(payload, 'points')
    values = numbers(payload[open_at:], np.float64)
    if values.size != count * 3:
        raise PolyMeshReadError(
            'malformed_list',
            f'points declares {count} entries but holds {values.size / 3:g}')
    return values.reshape(count, 3)[used]


def points_bounds(mesh: Path, *, check: Callable[[], None] = _no_check):
    """``(low, high)`` of every point, streamed, or None when unreadable."""
    opened = _open_list(mesh, 'points')
    if opened is None:
        return None
    stream, count, first, _body = opened
    low = np.full(3, np.inf)
    high = np.full(3, -np.inf)
    carry = np.empty(0, dtype=np.float64)
    try:
        with stream:
            for piece in _scan.pieces(stream, strip_comments=strip_comments,
                                      first=first):
                check()
                values = _scan.scan_scalars(piece)
                if carry.size:
                    values = np.concatenate([carry, values])
                whole = values.size - values.size % 3
                carry = values[whole:]
                if whole:
                    block = values[:whole].reshape(-1, 3)
                    low = np.minimum(low, block.min(axis=0))
                    high = np.maximum(high, block.max(axis=0))
    except _scan.Irregular:
        return None
    if count == 0 or not np.all(np.isfinite(low)):
        return None
    return low, high
