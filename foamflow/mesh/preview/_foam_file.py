"""FoamFile headers, list counts and the ``boundary`` patch table.

Ported from FoamMesh ``core/mesh/poly_mesh_boundary.py`` (header, member and
boundary-table helpers; same owner, same licence) and adapted: errors carry a
stable ``reason`` token that :mod:`.boundary_reader` turns into a typed
:class:`~.boundary_reader.Unsupported` result.

No Qt, no VTK.
"""
from __future__ import annotations

import gzip
import re
from dataclasses import dataclass, field
from pathlib import Path


class PolyMeshReadError(ValueError):
    """A polyMesh file could not be read; ``reason`` is a stable token."""

    def __init__(self, reason: str, message: str, *, path: Path | None = None):
        super().__init__(message)
        self.reason = reason
        self.path = Path(path) if path is not None else None


class PreviewCancelled(Exception):
    """The caller's cancel callback asked the read to stop."""


#: What every header and list count read looks at: the FoamFile header and the
#: list count sit in the first few hundred bytes of every file OpenFOAM writes.
HEAD_BYTES = 64 * 1024

COMMENT_BLOCK = re.compile(rb'/\*.*?\*/', re.DOTALL)
COMMENT_LINE = re.compile(rb'//[^\n]*')
FOAMFILE = re.compile(rb'FoamFile\s*\{(.*?)\}', re.DOTALL)
ENTRY = re.compile(rb'(\w+)\s+([^;]+);')
#: Counts OpenFOAM writes into the ``note`` of the ``owner`` header.
NOTE_COUNT = re.compile(r'(nPoints|nCells|nFaces|nInternalFaces)\s*:\s*(\d+)')
#: ``N{v}``: OpenFOAM's short form of a list whose entries are all ``v``.
UNIFORM = re.compile(rb'\A\s*(\d+)\s*\{([^{}]*)\}')
#: A binary empty list is its count alone: OpenFOAM writes ``0`` and no parens.
BARE_EMPTY = re.compile(rb'\A\s*0\s*\Z')

#: Patch types that are decomposition interfaces, not boundary.
PROCESSOR_TYPES = ('processor', 'processorCyclic')


@dataclass(frozen=True)
class BoundaryPatch:
    """One entry of ``constant/polyMesh/boundary``."""

    name: str
    patch_type: str
    start_face: int
    n_faces: int
    entries: dict = field(default_factory=dict)

    @property
    def end_face(self) -> int:
        return self.start_face + self.n_faces


def member(mesh: Path, name: str) -> Path | None:
    """Locate ``name`` or ``name.gz``; OpenFOAM writes either."""
    for candidate in (mesh / name, mesh / f'{name}.gz'):
        if candidate.is_file():
            return candidate
    return None


def require_member(mesh: Path, name: str) -> Path:
    path = member(mesh, name)
    if path is None:
        raise PolyMeshReadError(
            'incomplete_poly_mesh', f'{mesh} is missing {name}', path=mesh)
    return path


def read_bytes(path: Path) -> bytes:
    if path.suffix == '.gz':
        with gzip.open(path, 'rb') as stream:
            return stream.read()
    return path.read_bytes()


def read_head(path: Path, limit: int = HEAD_BYTES) -> bytes:
    if path.suffix == '.gz':
        with gzip.open(path, 'rb') as stream:
            return stream.read(limit)
    with open(path, 'rb') as stream:
        return stream.read(limit)


def uncompressed_size(path: Path) -> int:
    """Size of a member once read: a ``.gz`` names it in its trailer."""
    size = path.stat().st_size
    if path.suffix != '.gz' or size < 4:
        return size
    with open(path, 'rb') as stream:
        stream.seek(-4, 2)
        # ISIZE is the size modulo 4 GiB; never report less than the file.
        return max(size, int.from_bytes(stream.read(4), 'little'))


def parse_header(raw: bytes, path: Path) -> dict:
    match = FOAMFILE.search(raw)
    if match is None:
        raise PolyMeshReadError(
            'not_a_foam_file', f'{path} has no FoamFile header', path=path)
    return {
        key.decode('ascii'): value.strip().strip(b'"').decode('ascii', 'replace')
        for key, value in ENTRY.findall(match.group(1))}


def header_end(raw: bytes) -> int:
    return FOAMFILE.search(raw).end()


def strip_comments(body: bytes) -> bytes:
    body = COMMENT_BLOCK.sub(b' ', body)
    return COMMENT_LINE.sub(b' ', body)


def leading_count(payload: bytes, path_hint: str) -> tuple[int, int]:
    """Read the ``N`` that precedes every OpenFOAM list, and where ``(`` opens."""
    open_at = payload.find(b'(')
    if open_at < 0:
        raise PolyMeshReadError('malformed_list', f'{path_hint} has no list body')
    head = payload[:open_at].split()
    if not head or not head[-1].isdigit():
        raise PolyMeshReadError('malformed_list', f'{path_hint} has no list length')
    return int(head[-1]), open_at


def list_count(payload: bytes, path_hint: str) -> int:
    """The entry count of a list in any form OpenFOAM writes it."""
    uniform = UNIFORM.match(payload)
    if uniform is not None:
        return int(uniform.group(1))
    if BARE_EMPTY.match(payload):
        return 0
    return leading_count(payload, path_hint)[0]


_SPACE = b' \t\r\n\f\v'


def skip_blank(raw, at: int) -> int:
    """Skip whitespace and comments; return the next significant offset.

    Works on ``bytes`` and on an ``mmap`` alike.
    """
    size = len(raw)
    while at < size:
        byte = raw[at]
        if byte in _SPACE:
            at += 1
        elif raw[at:at + 2] == b'//':
            end = raw.find(b'\n', at)
            at = size if end < 0 else end + 1
        elif raw[at:at + 2] == b'/*':
            end = raw.find(b'*/', at + 2)
            at = size if end < 0 else end + 2
        else:
            break
    return at


def read_count(raw, at: int, hint: str) -> tuple[int, int]:
    """``(count, offset after its digits)`` of the list starting at ``at``.

    A binary body is never comment-stripped (binary data can hold ``//``), so
    only whitespace and comments ahead of the count are skipped.
    """
    at = skip_blank(raw, at)
    end = at
    while end < len(raw) and 48 <= raw[end] <= 57:
        end += 1
    if end == at:
        raise PolyMeshReadError('malformed_list', f'{hint} has no list length')
    return int(raw[at:end]), end


def binary_list_count(raw: bytes, start: int, path_hint: str) -> int:
    """The count ahead of a list whose body may be binary."""
    return read_count(raw, start, path_hint)[0]


def head_member(mesh: Path, name: str) -> tuple[Path, dict, bytes]:
    """``(file, FoamFile header, raw head)`` of one member."""
    path = require_member(mesh, name)
    raw = read_head(path)
    return path, parse_header(raw, path), raw


def head_count(mesh: Path, name: str) -> tuple[Path, dict, int]:
    """``(file, header, list count)`` from the head of a member alone."""
    path, header, raw = head_member(mesh, name)
    start = header_end(raw)
    if header.get('format', 'ascii') == 'ascii':
        count = list_count(strip_comments(raw[start:]), name)
    else:
        count = binary_list_count(raw, start, name)
    if name == 'faces' and header.get('class') == 'faceCompactList':
        # The first list is the offsets, one longer than the faces.
        count = max(count - 1, 0)
    return path, header, count


def note_counts(header: dict) -> dict:
    """``{'nCells': n, ...}`` from an ``owner`` header's ``note``."""
    return {key: int(value)
            for key, value in NOTE_COUNT.findall(header.get('note', ''))}


def read_boundary(mesh: Path) -> tuple[BoundaryPatch, ...]:
    """The patch table. OpenFOAM writes ``boundary`` as text even under a
    ``format binary`` header, so it is read the same way for both."""
    path = require_member(mesh, 'boundary')
    raw = read_bytes(path)
    parse_header(raw, path)
    payload = strip_comments(raw[header_end(raw):])
    try:
        count, open_at = leading_count(payload, 'boundary')
    except PolyMeshReadError as error:
        # A patch table rewritten as a bare ``( ... )`` with no count is read
        # by OpenFOAM to its closing paren; do the same.
        open_at = payload.find(b'(')
        if open_at < 0 or payload[:open_at].split():
            raise error
        count = None
    patches = []
    for name, body in patch_dicts(payload, open_at, path):
        entries = {
            key.decode('ascii'): value.strip().decode('ascii', 'replace')
            for key, value in ENTRY.findall(body)}
        try:
            start_face = int(entries['startFace'])
            n_faces = int(entries['nFaces'])
        except (KeyError, ValueError) as error:
            raise PolyMeshReadError(
                'malformed_boundary',
                f'boundary patch {name.decode("utf-8", "replace")} has no usable '
                'startFace/nFaces', path=path) from error
        patches.append(BoundaryPatch(
            name=name.decode('utf-8', 'replace'),
            patch_type=entries.get('type', 'patch'),
            start_face=start_face, n_faces=n_faces, entries=entries))
    if count is not None and len(patches) != count:
        raise PolyMeshReadError(
            'malformed_boundary',
            f'boundary declares {count} patches but holds {len(patches)}',
            path=path)
    return tuple(patches)


# --------------------------------------------------------------------------- #
# Patch names: OpenFOAM-13 words (fault 13, FF-1114b)
# --------------------------------------------------------------------------- #
#: A token starting with one of these is not a word in OpenFOAM-13
#: (ISstream::read(token&)): punctuation tokens, a string or verbatim/function
#: start, a variable, or a number ('-', '.', digits); plus the quote word::valid
#: refuses.  Every other byte starts a word (``motorBike_frt-fairing:001%1``).
_WORD_FIRST_REFUSED = frozenset(b';()[]{}:,=+*/"\'#$-.0123456789')
#: Bytes word::valid refuses inside a word (besides white space).
_WORD_REFUSED = frozenset(b'"\'/$;{}')
_OPEN, _CLOSE, _BRACE, _BRACE_END = 0x28, 0x29, 0x7b, 0x7d


def read_word(raw, at: int) -> tuple[bytes | None, int]:
    """``(word, offset after it)`` at ``at`` as OpenFOAM-13 reads a word token
    (ISstream::read(word&)): bytes word::valid accepts, a ``(`` opening a group
    that a later ``)`` closes, and a ``)`` with no open ``(`` ending the word.
    ``(None, at)`` when no word starts there."""
    size = len(raw)
    if at >= size or raw[at] in _SPACE or raw[at] in _WORD_FIRST_REFUSED:
        return None, at
    end, depth = at, 0
    while end < size:
        byte = raw[end]
        if byte in _SPACE or byte in _WORD_REFUSED:
            break
        if byte == _OPEN:
            depth += 1
        elif byte == _CLOSE:
            if not depth:
                break
            depth -= 1
        end += 1
    return bytes(raw[at:end]), end


def patch_dicts(payload: bytes, open_at: int, path: Path) -> list[tuple[bytes, bytes]]:
    """``[(name, body)]`` of the ``name { body }`` entries of the patch list that
    opens at ``open_at``, up to its closing ``)``.  Names are OpenFOAM words; a
    body ends at its matching brace."""
    out = []
    at, size = open_at + 1, len(payload)
    while True:
        at = skip_blank(payload, at)
        if at >= size or payload[at] == _CLOSE:
            return out
        name, end = read_word(payload, at)
        if not name:
            raise PolyMeshReadError(
                'malformed_boundary',
                f'boundary has no patch name at {bytes(payload[at:at + 40])!r}', path=path)
        at = skip_blank(payload, end)
        if at >= size or payload[at] != _BRACE:
            raise PolyMeshReadError(
                'malformed_boundary',
                f'boundary patch {name.decode("utf-8", "replace")} has no dictionary', path=path)
        depth, close = 0, at
        while close < size:
            if payload[close] == _BRACE:
                depth += 1
            elif payload[close] == _BRACE_END:
                depth -= 1
                if not depth:
                    break
            close += 1
        if close >= size:
            raise PolyMeshReadError(
                'malformed_boundary',
                f'boundary patch {name.decode("utf-8", "replace")} is not closed', path=path)
        out.append((name, bytes(payload[at + 1:close])))
        at = close + 1
