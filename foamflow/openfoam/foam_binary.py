"""Binary OpenFOAM 13 files: scan, read as arrays, convert to ASCII text, edit in place (R11.14 A2.2).

The v13 binary layout (OpenFOAM-13 tag 20260212):
- The FoamFile header stays text. v13 (Foundation) writes no ``arch`` entry, so a file without one has 32-bit
  labels and 64-bit little-endian scalars (etc/bashrc:85, 89; IOobjectWriteHeader.C:46-63). An ``arch`` entry,
  when present, is honoured.
- Keywords, ``dimensions``, patch types, ``uniform <v>`` values and every single label or scalar stay text
  (OSstream.C:179-184). A list of a *contiguous* type is written ``\\nN\\n(`` + N raw elements + ``)``, for every
  size; a list of size 0 is written ``0`` with no parentheses (UListIO.C:96-162, OSstream.C:195-206).
- A field list carries its compound word first: ``nonuniform List<scalar> N(<raw>)`` (UListIO.C:35-54); this
  holds for ``internalField`` and for every boundaryField ``value``/``refValue``/... entry.
- A plain IOList file (points, owner, neighbour, faces, cellLevel) holds the list at the top level with no
  compound word; faces are ``faceCompactList``: two such lists, the offsets and the point labels
  (CompactIOList.C:366-411, 527-543).
- Non-contiguous lists (words, dictionaries, zone lists, ``polyMesh/boundary``) and ``cellSet`` files (a
  labelHashSet, written label by label: HashTableIO.C:224-245) stay text.

Readers that parse ASCII text use :func:`ascii_text` (a binary file becomes the equivalent ASCII text, an ASCII
file is returned as it is). :class:`BinaryFieldEdit` lets the boundary-condition writers change the text
entries of a binary field (boundaryField, dimensions) while every byte of the binary ``internalField`` stays as
it was.
"""
from __future__ import annotations

import gzip
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np


class FoamBinaryError(ValueError):
    """A binary OpenFOAM file whose layout does not match the v13 binary format."""


# Components per element of the contiguous primitive types (pTraits<T>::nComponents).
_SCALAR_COMPONENTS = {
    'scalar': 1, 'vector': 3, 'symmTensor': 6, 'tensor': 9, 'sphericalTensor': 1, 'diagTensor': 3,
    'vector2D': 2, 'tensor2D': 4, 'symmTensor2D': 3, 'sphericalTensor2D': 1,
    'complex': 2, 'complexVector': 6,
}
_LABEL_COMPONENTS = {'label': 1, 'labelPair': 2, 'labelVector': 3, 'bool': 1}

# Header class of a plain IOList file -> element type of its top-level list(s).
_IOLIST_CLASSES = {
    'vectorField': 'vector', 'pointField': 'vector', 'scalarField': 'scalar',
    'symmTensorField': 'symmTensor', 'tensorField': 'tensor', 'sphericalTensorField': 'sphericalTensor',
    'labelList': 'label', 'labelIOList': 'label', 'faceCompactList': 'label', 'cellCompactList': 'label',
    'boolList': 'bool',
}


@dataclass
class Layout:
    label_bytes: int = 4
    scalar_bytes: int = 8
    order: str = '<'


@dataclass
class Block:
    """One binary list. ``start``/``end``: the bytes of ``N(<raw>)`` (or ``0``); ``data_*``: the raw bytes."""
    start: int
    end: int
    count: int
    type_name: str
    data_start: int
    data_end: int
    compound: bool


@dataclass
class Token:
    kind: str     # word, number, punct, string, blob
    start: int
    end: int
    text: str = ''
    block: Optional[Block] = None


@dataclass
class Scan:
    header: dict
    header_end: int
    binary: bool
    layout: Layout
    tokens: list = field(default_factory=list)

    @property
    def blocks(self) -> list:
        return [t.block for t in self.tokens if t.kind == 'blob']


# --------------------------------------------------------------------------- #
# Header
# --------------------------------------------------------------------------- #
_HDR_RE = re.compile(rb'FoamFile\s*\{(.*?)\}', re.S)
_FORMAT_BINARY_RE = re.compile(rb'format\s+binary\s*;')


def read_bytes(path) -> bytes:
    """The bytes of an OpenFOAM file (``.gz`` decompressed)."""
    path = Path(path)
    raw = path.read_bytes()
    if path.suffix == '.gz' or raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)
    return raw


def parse_header(raw: bytes) -> tuple:
    """(FoamFile entries, offset just after the header block). ({}, 0) when there is no header."""
    m = _HDR_RE.search(raw, 0, min(len(raw), 8192))
    if not m:
        return {}, 0
    text = re.sub(r'//[^\n]*', '', m.group(1).decode('latin-1'))
    hdr = {}
    for entry in re.finditer(r'(?:"[^"]*"|[^";])+', text):
        parts = entry.group(0).strip().split(None, 1)
        if len(parts) == 2:
            hdr[parts[0]] = parts[1].strip().strip('"')
    return hdr, m.end()


def is_binary_bytes(raw: bytes) -> bool:
    hdr, _ = parse_header(raw)
    return hdr.get('format', 'ascii').strip().lower() == 'binary'


def is_binary_file(path) -> bool:
    """True when the file header says ``format binary`` (reads the first 8 kB only)."""
    try:
        path = Path(path)
        if path.suffix == '.gz':
            with gzip.open(path, 'rb') as fh:
                head = fh.read(8192)
        else:
            with open(path, 'rb') as fh:
                head = fh.read(8192)
    except OSError:
        return False
    return is_binary_bytes(head)


def layout_of(hdr: dict) -> Layout:
    """Label/scalar width and byte order; v13 defaults when the header has no ``arch``."""
    arch = hdr.get('arch', '')
    lay = Layout()
    if arch:
        lm = re.search(r'label\s*=\s*(\d+)', arch)
        sm = re.search(r'scalar\s*=\s*(\d+)', arch)
        if lm:
            lay.label_bytes = {'32': 4, '64': 8}.get(lm.group(1), 4)
        if sm:
            sb = {'32': 4, '64': 8, '128': 16}.get(sm.group(1), 8)
            if sb == 16:
                raise FoamBinaryError('binary file written with 128-bit scalars (arch "scalar=128") '
                                      'is not supported')
            lay.scalar_bytes = sb
        lay.order = '>' if arch.strip().upper().startswith('MSB') else '<'
    return lay


def element_info(type_name: str, lay: Layout):
    """(numpy dtype, components, bytes per element) of a contiguous type, or None (not contiguous)."""
    if type_name in _SCALAR_COMPONENTS:
        nc = _SCALAR_COMPONENTS[type_name]
        dt = np.dtype(f'{lay.order}f{lay.scalar_bytes}')
        return dt, nc, nc * lay.scalar_bytes
    if type_name == 'bool':
        return np.dtype('u1'), 1, 1
    if type_name in _LABEL_COMPONENTS:
        nc = _LABEL_COMPONENTS[type_name]
        dt = np.dtype(f'{lay.order}i{lay.label_bytes}')
        return dt, nc, nc * lay.label_bytes
    return None


# --------------------------------------------------------------------------- #
# Tokenizer (text outside the raw blocks; a raw block is one token)
# --------------------------------------------------------------------------- #
_TOKEN_RE = re.compile(
    rb'(?P<lc>//)|(?P<bc>/\*)|(?P<str>")|(?P<list>List<(?P<lt>\w+)>)'
    rb'|(?P<word>[A-Za-z_#$][\w.:<>,+\-]*)|(?P<num>[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)'
    rb'|(?P<p>[{}()\[\];])')
_WS = b' \t\r\n\f\v'


def _skip_ws(raw: bytes, p: int) -> int:
    n = len(raw)
    while p < n and raw[p] in _WS:
        p += 1
    return p


def _blob(raw: bytes, count_start: int, count_end: int, count: int, type_name: str, lay: Layout,
          compound: bool, where: str) -> Optional[Block]:
    """The raw block after the count, or None when the list is text (not contiguous / no raw data)."""
    info = element_info(type_name, lay)
    if info is None:
        return None
    size = info[2]
    p = _skip_ws(raw, count_end)
    if count == 0:
        # v13 writes ``0`` alone; ``0()`` (an ASCII habit) is accepted too.
        if p < len(raw) and raw[p:p + 1] == b'(':
            q = _skip_ws(raw, p + 1)
            if raw[q:q + 1] == b')':
                return Block(count_start, q + 1, 0, type_name, p + 1, p + 1, compound)
        return Block(count_start, count_end, 0, type_name, count_end, count_end, compound)
    if raw[p:p + 1] != b'(':
        return None
    data_start = p + 1
    data_end = data_start + count * size
    if data_end >= len(raw) or raw[data_end:data_end + 1] != b')':
        raise FoamBinaryError(f'{where}: binary list of {count} {type_name} ({size} bytes each) is truncated '
                              'or not closed by ")"')
    return Block(count_start, data_end + 1, count, type_name, data_start, data_end, compound)


def scan(raw: bytes, where: str = '') -> Scan:
    """Tokens of a whole file; every binary list is one ``blob`` token."""
    hdr, pos = parse_header(raw)
    binary = hdr.get('format', 'ascii').strip().lower() == 'binary'
    lay = layout_of(hdr) if binary else Layout()
    out = Scan(hdr, pos, binary, lay)
    top_type = _IOLIST_CLASSES.get(hdr.get('class', '')) if binary else None
    depth = 0
    n = len(raw)
    pending_compound = None      # type name of a List<T> word waiting for its count
    while pos < n:
        m = _TOKEN_RE.search(raw, pos)
        if not m:
            break
        if m.group('lc'):
            e = raw.find(b'\n', m.end())
            pos = n if e < 0 else e + 1
            continue
        if m.group('bc'):
            e = raw.find(b'*/', m.end())
            pos = n if e < 0 else e + 2
            continue
        if m.group('str'):
            e = m.end()
            while e < n and raw[e:e + 1] != b'"':
                e += 2 if raw[e:e + 1] == b'\\' else 1
            out.tokens.append(Token('string', m.start(), e + 1, raw[m.start():e + 1].decode('latin-1')))
            pos = e + 1
            pending_compound = None
            continue
        if m.group('list'):
            pending_compound = m.group('lt').decode('latin-1')
            out.tokens.append(Token('word', m.start(), m.end(), m.group('list').decode('latin-1')))
            pos = m.end()
            continue
        if m.group('word'):
            out.tokens.append(Token('word', m.start(), m.end(), m.group('word').decode('latin-1')))
            pos = m.end()
            pending_compound = None
            continue
        if m.group('num'):
            text = m.group('num').decode('latin-1')
            blk = None
            if binary and text.isdigit():
                if pending_compound is not None:
                    blk = _blob(raw, m.start(), m.end(), int(text), pending_compound, lay, True, where)
                elif top_type is not None and depth == 0:
                    blk = _blob(raw, m.start(), m.end(), int(text), top_type, lay, False, where)
            pending_compound = None
            if blk is not None:
                out.tokens.append(Token('blob', blk.start, blk.end, text, blk))
                pos = blk.end
            else:
                out.tokens.append(Token('number', m.start(), m.end(), text))
                pos = m.end()
            continue
        c = m.group('p').decode('latin-1')
        if c in '{([':
            depth += 1
        elif c in '})]':
            depth = max(0, depth - 1)
        out.tokens.append(Token('punct', m.start(), m.end(), c))
        pos = m.end()
        pending_compound = None
    return out


# --------------------------------------------------------------------------- #
# Arrays and ASCII text
# --------------------------------------------------------------------------- #
def block_array(raw: bytes, blk: Block, lay: Layout) -> np.ndarray:
    """The elements of a binary list: shape (count,) for one component, else (count, components)."""
    dt, nc, _ = element_info(blk.type_name, lay)
    arr = np.frombuffer(raw, dtype=dt, count=blk.count * nc, offset=blk.data_start) if blk.count else \
        np.empty(0, dtype=dt)
    return arr if nc == 1 else arr.reshape(blk.count, nc)


def _render_rows(arr: np.ndarray, type_name: str) -> str:
    if arr.dtype.kind == 'f':
        vals = arr.astype(np.float64)
        fmt = repr
    else:
        vals = arr.astype(np.int64)
        fmt = str
    if vals.ndim == 1:
        return '\n'.join(map(fmt, vals.tolist()))
    return '\n'.join('(' + ' '.join(map(fmt, row)) + ')' for row in vals.tolist())


def render_ascii_list(arr: np.ndarray, type_name: str) -> str:
    """``N\\n(\\n...\\n)`` as OpenFOAM writes an ASCII list (repr: shortest exact text of a double)."""
    count = arr.shape[0] if arr.ndim else 0
    body = _render_rows(arr, type_name)
    return f'{count}\n(\n{body}\n)' if count else '0()'


def ascii_text_of_bytes(raw: bytes, where: str = '', skip=None) -> str:
    """The file as ASCII OpenFOAM text: binary lists become ASCII lists and the header says ``format ascii``.

    An ASCII file is returned decoded (latin-1, byte for byte). ``skip`` (a callable on a Block) leaves the
    chosen lists out: they become ``0()`` (used to parse a field's boundaryField without its large
    internalField)."""
    sc = scan(raw, where) if is_binary_bytes(raw) else None
    if sc is None or not sc.binary:
        return raw.decode('latin-1')
    if sc.header.get('class') == 'faceCompactList':
        return _faces_ascii_text(raw, sc, where)
    parts, prev = [], 0
    for blk in sc.blocks:
        parts.append(raw[prev:blk.start].decode('latin-1'))
        if skip is not None and skip(blk):
            parts.append('0()')
        else:
            parts.append(render_ascii_list(block_array(raw, blk, sc.layout), blk.type_name))
        prev = blk.end
    parts.append(raw[prev:].decode('latin-1'))
    text = ''.join(parts)
    text = re.sub(r'(FoamFile\s*\{[^}]*?)format(\s+)binary\s*;', r'\1format\2ascii;', text, count=1, flags=re.S)
    return re.sub(r'\n[ \t]*arch\s+"[^"]*"\s*;', '', text, count=1)


def compact_faces(raw: bytes, sc: Scan, where: str = '') -> tuple:
    """(offsets, point labels) of a binary ``faceCompactList`` file (int64 arrays)."""
    blocks = sc.blocks
    if len(blocks) != 2:
        raise FoamBinaryError(f'{where}: a binary faceCompactList holds {len(blocks)} lists, 2 expected')
    offsets = block_array(raw, blocks[0], sc.layout).astype(np.int64)
    labels = block_array(raw, blocks[1], sc.layout).astype(np.int64)
    if offsets.size and (offsets[0] != 0 or offsets[-1] != labels.size or np.any(np.diff(offsets) < 0)):
        raise FoamBinaryError(f'{where}: faceCompactList offsets do not match its {labels.size} point labels')
    return offsets, labels


def _faces_ascii_text(raw: bytes, sc: Scan, where: str) -> str:
    """A binary faceCompactList as the ASCII ``faceList`` v13 writes (CompactIOList.C:374-386)."""
    offsets, labels = compact_faces(raw, sc, where)
    nfaces = max(offsets.size - 1, 0)
    rows = []
    for i in range(nfaces):
        f = labels[offsets[i]:offsets[i + 1]].tolist()
        rows.append(f'{len(f)}(' + ' '.join(map(str, f)) + ')')
    head = raw[:sc.header_end].decode('latin-1')
    head = re.sub(r'format(\s+)binary\s*;', r'format\1ascii;', head, count=1)
    head = re.sub(r'class\s+faceCompactList\s*;', 'class       faceList;', head, count=1)
    head = re.sub(r'\n[ \t]*arch\s+"[^"]*"\s*;', '', head, count=1)
    return head + f'\n\n{nfaces}\n(\n' + '\n'.join(rows) + '\n)\n'


def ascii_text(path, where: str = '') -> str:
    """:func:`ascii_text_of_bytes` of a file (``.gz`` read too)."""
    return ascii_text_of_bytes(read_bytes(path), where or str(path))


# --------------------------------------------------------------------------- #
# ASCII lists -> binary (write-back of edited text entries)
# --------------------------------------------------------------------------- #
_ASCII_LIST_RE = re.compile(r'List<(\w+)>\s*(\d+)\s*([({])')
_NUM_RE = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[-+]?(?:nan|inf)', re.I)


def _close_of(text: str, start: int, open_: str, close: str) -> int:
    depth = 0
    for i in range(start, len(text)):
        c = text[i]
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return i
    raise FoamBinaryError(f'unbalanced {open_}{close} in an edited entry')


def ascii_lists_to_binary(text: str, lay: Layout) -> bytes:
    """``text`` (ASCII OpenFOAM entries) with every ``List<T> N(...)`` of a contiguous type written as the v13
    binary list (``N(<raw>)``, or ``0`` for an empty list); the rest encoded latin-1 unchanged."""
    out, pos = [], 0
    for m in _ASCII_LIST_RE.finditer(text):
        if m.start() < pos:
            continue
        tname, count, opener = m.group(1), int(m.group(2)), m.group(3)
        info = element_info(tname, lay)
        if info is None:
            continue
        dt, nc, _ = info
        close_ch = ')' if opener == '(' else '}'
        open_at = m.start(3)
        end = _close_of(text, open_at, opener, close_ch)
        nums = _NUM_RE.findall(text[open_at + 1:end])
        if tname == 'bool':
            nums = ['1' if v in ('true', 'on', 'yes') else v for v in nums]
        if opener == '{':          # N{v}: uniform list shorthand
            if len(nums) != nc:
                raise FoamBinaryError(f'List<{tname}> {count}{{...}} holds {len(nums)} numbers, {nc} expected')
            vals = np.tile(np.asarray(nums, dtype=np.float64), count)
        else:
            if len(nums) != count * nc:
                raise FoamBinaryError(f'List<{tname}> {count}(...) holds {len(nums)} numbers, '
                                      f'{count * nc} expected')
            vals = np.asarray(nums, dtype=np.float64)
        # as v13 writes it: ``List<T> `` then ``\nN\n(<raw>)``, or ``\n0\n`` for an empty list
        out.append(text[pos:m.start(2)].rstrip().encode('latin-1') + b' ')
        if count:
            data = (vals.astype(dt) if dt.kind == 'f' else np.rint(vals).astype(dt)).tobytes()
            out.append(f'\n{count}\n('.encode('latin-1') + data + b')')
        else:
            out.append(b'\n0\n')
        pos = end + 1
    out.append(text[pos:].encode('latin-1'))
    return b''.join(out)


# --------------------------------------------------------------------------- #
# Top-level entries
# --------------------------------------------------------------------------- #
@dataclass
class Entry:
    key: str
    start: int      # first byte of the key
    end: int        # one past the closing ';' or '}'
    value_tokens: list


def top_entries(sc: Scan) -> dict:
    """Top-level ``key value;`` and ``key { ... }`` entries after the header, by key."""
    toks = [t for t in sc.tokens if t.start >= sc.header_end]
    out, i, n = {}, 0, len(toks)
    while i < n:
        t = toks[i]
        if t.kind not in ('word', 'string'):
            i += 1
            continue
        j = i + 1
        depth = 0
        while j < n:
            u = toks[j]
            if u.kind == 'punct':
                if u.text in '{([':
                    depth += 1
                elif u.text in '})]':
                    depth -= 1
                    if depth == 0 and u.text == '}' and toks[i + 1].kind == 'punct' and toks[i + 1].text == '{':
                        break
                elif u.text == ';' and depth == 0:
                    break
            j += 1
        if j >= n:
            break
        out[t.text.strip('"')] = Entry(t.text.strip('"'), t.start, toks[j].end, toks[i + 1:j])
        i = j + 1
    return out


# --------------------------------------------------------------------------- #
# Editing a binary field's text entries
# --------------------------------------------------------------------------- #
_EDITABLE_KEYS = ('dimensions', 'internalField', 'boundaryField', 'sources')


class BinaryFieldEdit:
    """Edit the text entries of a binary field file without touching its binary ``internalField``.

    ``standin_text`` is the file as ASCII text with the internalField list left out (``0()``): small enough
    for PyFoam to parse even at 100 M cells, and with every boundaryField list converted exactly (repr of each
    double). :meth:`write` takes the edited ASCII text (``str(ParsedParameterFile)`` of the stand-in) and
    splices its ``dimensions``, ``boundaryField`` and ``sources`` entries, re-encoded binary, into the original
    bytes. The internalField is copied byte for byte unless it was a text ``uniform`` value."""

    def __init__(self, path):
        self.path = Path(path)
        if self.path.suffix == '.gz':
            raise FoamBinaryError(f'{self.path}: compressed binary fields are not edited')
        self.raw = self.path.read_bytes()
        self.scan = scan(self.raw, str(self.path))
        if not self.scan.binary:
            raise FoamBinaryError(f'{self.path} is not a binary file')
        self.entries = top_entries(self.scan)
        internal = self.entries.get('internalField')
        self._internal_blobs = {t.block.start for t in (internal.value_tokens if internal else ())
                                if t.kind == 'blob'}
        self.internal_is_text = internal is not None and not self._internal_blobs
        self.standin_text = ascii_text_of_bytes(self.raw, str(self.path),
                                                skip=lambda b: b.start in self._internal_blobs)

    def write(self, edited_text: str) -> bool:
        """Splice the edited entries back; True when the file changed."""
        ed_raw = edited_text.encode('latin-1')
        ed_scan = scan(ed_raw)
        ed_entries = top_entries(ed_scan)
        keys = [k for k in _EDITABLE_KEYS if k in ed_entries]
        if not self.internal_is_text:
            keys = [k for k in keys if k != 'internalField']
        lay = self.scan.layout
        replacements, additions = [], []
        for key in keys:
            new_text = edited_text[ed_entries[key].start:ed_entries[key].end]
            new_bytes = ascii_lists_to_binary(new_text, lay)
            old = self.entries.get(key)
            if old is None:
                additions.append(new_bytes)
            elif self.raw[old.start:old.end] != new_bytes:
                replacements.append((old.start, old.end, new_bytes))
        if not replacements and not additions:
            return False
        data = self.raw
        for start, end, new in sorted(replacements, reverse=True):
            data = data[:start] + new + data[end:]
        if additions:
            tail = b''.join(b'\n' + a + b'\n' for a in additions)
            marker = data.rfind(b'// *****')
            data = data + tail if marker < 0 else data[:marker] + tail.lstrip(b'\n') + b'\n' + data[marker:]
        _atomic_write(self.path, data)
        self.raw = data
        return True


def _atomic_write(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def splice_ascii_into_binary(raw: bytes, edited_ascii: str, keys=('boundaryField',)) -> bytes:
    """``raw`` (a binary field) with the ``keys`` entries taken from ``edited_ascii`` (re-encoded binary)."""
    sc = scan(raw)
    entries = top_entries(sc)
    ed_entries = top_entries(scan(edited_ascii.encode('latin-1')))
    data = raw
    for key in sorted((k for k in keys if k in ed_entries and k in entries),
                      key=lambda k: entries[k].start, reverse=True):
        new = ascii_lists_to_binary(edited_ascii[ed_entries[key].start:ed_entries[key].end], sc.layout)
        data = data[:entries[key].start] + new + data[entries[key].end:]
    return data
