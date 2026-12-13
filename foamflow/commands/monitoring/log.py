# -*- coding: utf-8 -*-
"""The solver log of the open case, read from the file without the window.

``monitoring.log.read`` reads a byte range of ``stdout.log`` / ``stderr.log``
(the files the solver launch opens with ``'w'`` at the case root for serial,
parallel and remesh runs: ``foamflow_core/run.py:241-242, 335-336``,
``foamflow/services/dynamic_mesh/remesh/run_controller.py:394-395``). One
call reads at most ``max_bytes`` from ``offset`` (a seek, never the whole
file), so its cost does not grow with the log.

A restarted run truncates the same file in place (same file number), so a
size check alone cannot tell a new log that has already grown past the
caller's offset. ``identity`` therefore holds the file number, its creation
time and a digest of the first bytes (up to ``HEAD_BYTES``) with their count;
a caller passes back the identity it saw, and a log whose first bytes differ
(or that is now shorter than ``offset``) is read again from 0 with
``restarted`` true.

``console_log_lines`` is the line-paged form behind ``console.log`` (the
console family): an index of every ``LINE_STEP``-th line's byte offset per
file, extended over new bytes only, so a page costs a seek plus at most
``LINE_STEP`` lines of scanning, not a read of the whole file.
"""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path
from typing import Optional

from ..errors import FieldError, PreconditionFailed, ValidationFailed
from ..operations import TEXT_LINES, Operation, Param

FAMILY = 'monitoring'
STREAMS = ('stdout', 'stderr')
HEAD_BYTES = 4096
MAX_BYTES = 1024 * 1024
DEFAULT_BYTES = 64 * 1024
LINE_STEP = 1000
SCAN_CHUNK = 1024 * 1024


def case_root() -> Path:
    from foamflow.openfoam.file_system import FileSystem
    try:
        root = FileSystem.caseRoot()
    except AttributeError:
        root = None
    if not root:
        raise PreconditionFailed('no case folder is open', reason='no_case_folder')
    return Path(root)


def log_path(stream: str, root: Optional[Path] = None) -> Path:
    return (root or case_root()) / f'{stream}.log'


# --------------------------------------------------------------------------- identity
def _head_digest(f, n: int) -> str:
    f.seek(0)
    return hashlib.sha1(f.read(n)).hexdigest()[:16]


def identity_of(f, st) -> str:
    """``<file number>-<creation ns>-<head bytes>-<head digest>``."""
    n = min(st.st_size, HEAD_BYTES)
    return f'{st.st_ino}-{getattr(st, "st_birthtime_ns", st.st_ctime_ns)}-{n}-{_head_digest(f, n)}'


def same_log(f, st, identity: str) -> bool:
    """True when the open file ``f`` is still the log that ``identity`` was
    taken from (its first bytes are unchanged)."""
    try:
        ino, _ctime, n, digest = identity.rsplit('-', 3)
        n = int(n)
    except ValueError:
        return False
    if str(st.st_ino) != ino or st.st_size < n:
        return False
    return _head_digest(f, n) == digest


# --------------------------------------------------------------------------- byte reads
def _bad(field, code, message):
    return ValidationFailed(errors=[FieldError(field, code, message)])


def read(stream: str = 'stdout', offset: int = 0, max_bytes: int = DEFAULT_BYTES, identity: Optional[str] = None,
         whole_lines: bool = True, root: Optional[Path] = None) -> dict:
    if offset < 0:
        raise _bad('offset', 'out_of_range', 'offset is a byte position >= 0')
    if not 1 <= max_bytes <= MAX_BYTES:
        raise _bad('max_bytes', 'out_of_range', f'1 to {MAX_BYTES}')
    path = log_path(stream, root)
    try:
        f = open(path, 'rb')
    except FileNotFoundError:
        raise PreconditionFailed(f'{path.name} does not exist yet', reason='no_log', stream=stream) from None
    except OSError as e:
        from ..errors import ExecutionFailed
        raise ExecutionFailed(f'{path.name} cannot be read: {e}', reason='os_error', path=str(path)) from e
    with f:
        st = os.fstat(f.fileno())
        restarted = False
        if offset > st.st_size or (identity and not same_log(f, st, identity)):
            restarted, offset = True, 0
        ident = identity_of(f, st)
        f.seek(offset)
        data = f.read(min(max_bytes, max(0, st.st_size - offset)))
    if whole_lines and data and offset + len(data) < st.st_size:
        cut = data.rfind(b'\n')
        if cut >= 0:
            data = data[:cut + 1]            # the partial last line waits for the next call
    nxt = offset + len(data)
    return {'stream': stream, 'path': str(path), 'text': data.decode('utf-8', 'replace'), 'offset': offset,
            'next_offset': nxt, 'size': st.st_size, 'eof': nxt >= st.st_size, 'identity': ident,
            'restarted': restarted}


READ_SCHEMA = {
    'type': 'object',
    'required': ['stream', 'path', 'text', 'offset', 'next_offset', 'size', 'eof', 'identity', 'restarted'],
    'properties': {
        'stream': {'type': 'string', 'enum': list(STREAMS)},
        'path': {'type': 'string', 'description': 'the log file read'},
        'text': {'type': 'string', 'description': 'the bytes read, as UTF-8 text (bad bytes replaced)'},
        'offset': {'type': 'integer', 'description': 'where the read started (0 when restarted)'},
        'next_offset': {'type': 'integer', 'description': 'pass it as offset to read on'},
        'size': {'type': 'integer', 'description': 'the file size when read'},
        'eof': {'type': 'boolean', 'description': 'next_offset reached the size: nothing more yet'},
        'identity': {'type': 'string', 'description': 'pass it back as identity to detect a new log'},
        'restarted': {'type': 'boolean', 'description': 'the log was replaced or truncated since the '
                                                       'identity or offset given: read again from 0'}}}


# --------------------------------------------------------------------------- line pages (console.log)
class LineIndex:
    """Byte offsets of every ``LINE_STEP``-th line of one file, extended over
    the bytes added since the last call."""

    def __init__(self, step: Optional[int] = None):
        self.step = step or LINE_STEP
        self.identity = None
        self.scanned = 0          # bytes indexed
        self.lines = 0            # complete lines in the bytes indexed ('\n' count)
        self.marks = [0]          # marks[k] = offset of line k*step

    def update(self, f, st) -> None:
        if self.identity is None or st.st_size < self.scanned or not same_log(f, st, self.identity):
            self.__init__(self.step)
        self.identity = identity_of(f, st)
        f.seek(self.scanned)
        pos = self.scanned
        while pos < st.st_size:
            chunk = f.read(min(SCAN_CHUNK, st.st_size - pos))
            if not chunk:
                break
            start = 0
            while True:
                j = chunk.find(b'\n', start)
                if j < 0:
                    break
                self.lines += 1
                if self.lines % self.step == 0:
                    self.marks.append(pos + j + 1)
                start = j + 1
            pos += len(chunk)
        self.scanned = pos

    def offset_of(self, f, line: int) -> int:
        k = min(line // self.step, len(self.marks) - 1)
        pos, at = self.marks[k], k * self.step
        f.seek(pos)
        while at < line:
            raw = f.readline()
            if not raw:
                break
            pos += len(raw)
            at += 1
        return pos


_indexes: dict = {}
_index_lock = threading.Lock()


def console_log_lines(stream: str, from_line: int = 0, max_lines: int = 500) -> dict:
    """One ``text_lines`` page of the case's log (``console.log``): 0-based
    line numbers, a negative ``from_line`` counts back from the end."""
    from ..shell import kit
    kit.text_lines([], from_line, max_lines)          # the page checks
    path = log_path(stream)
    try:
        f = open(path, 'rb')
    except FileNotFoundError:
        raise PreconditionFailed(f'{path.name} does not exist yet', reason='no_log', stream=stream) from None
    with f, _index_lock:
        st = os.fstat(f.fileno())
        idx = _indexes.setdefault(str(path), LineIndex())
        idx.update(f, st)
        f.seek(idx.scanned - 1 if idx.scanned else 0)
        tail_partial = idx.scanned > 0 and f.read(1) != b'\n'
        end = idx.lines + (1 if tail_partial else 0)
        start = end + from_line if from_line < 0 else from_line
        start = min(max(start, 0), end)
        f.seek(idx.offset_of(f, start))
        page = []
        while len(page) < max_lines and start + len(page) < end:
            raw = f.readline()
            if not raw:
                break
            text = raw.decode('utf-8', 'ignore')
            page.append(text[:-1].rstrip('\r') if text.endswith('\n') else text)   # '\r\n' as '\n', as before
    nxt = start + len(page)
    return {'lines': page, 'from_line': start, 'next_line': nxt, 'first_line': 0, 'end_line': end,
            'truncated': nxt < end}


def forget_indexes() -> None:
    with _index_lock:
        _indexes.clear()


def console_log_operation(streams=STREAMS) -> Operation:
    """``console.log`` read from the file without the window (it replaced the
    window's ``ConsoleCommandHost.logLines``, which read the whole file for
    every page)."""
    from ..shell import kit

    def console_log(stream, from_line=0, max_lines=500):
        return console_log_lines(stream, from_line, max_lines)
    return Operation('console.log', 'console', console_log, (
        Param('stream', 'string', choices=tuple(streams), description='the case\'s stdout.log or stderr.log'),
        *kit.text_params()), result=TEXT_LINES, text_source=True,
        errors=('precondition_failed', 'validation_failed'), needs_case=False,
        description='The solver log file of the open case as written (not cut to the Console\'s tail), paged; '
                    'read from the file (no window needed), a page costs a seek, not a read of the whole '
                    'file; reason no_log while it does not exist, no_case_folder without a case.',
        source='file:<case>/stdout.log|stderr.log')


# --------------------------------------------------------------------------- operations
def _read_op(stream='stdout', offset=0, max_bytes=DEFAULT_BYTES, identity=None, whole_lines=True):
    return read(stream, offset, max_bytes, identity, whole_lines)


def operations() -> list:
    return [
        Operation('monitoring.log.read', FAMILY, _read_op, (
            Param('stream', 'string', required=False, default='stdout', choices=STREAMS,
                  description="the case's stdout.log (solver output) or stderr.log (its errors)"),
            Param('offset', 'integer', required=False, default=0,
                  description='byte position to read from (0: the start); pass the last next_offset to read on'),
            Param('max_bytes', 'integer', required=False, default=DEFAULT_BYTES,
                  description=f'read at most this many bytes (1-{MAX_BYTES})'),
            Param('identity', 'string', required=False, default=None, nullable=True,
                  description='the identity of the last read: a different log (a new run truncates the '
                              'file) is read again from 0 with restarted true'),
            Param('whole_lines', 'boolean', required=False, default=True,
                  description='stop after the last complete line (a line still being written waits for '
                              'the next call); false returns every byte read')),
                  result='object', result_schema=READ_SCHEMA, needs_case=False,
                  errors=('validation_failed', 'precondition_failed', 'execution_failed'),
                  description='A byte range of the solver log file of the open case, read from the file '
                              'without the window: text, next_offset, eof, size and the file identity '
                              '(restarted says a new or truncated log was read from 0); reason no_log '
                              'while the file does not exist.',
                  source='file:<case>/stdout.log|stderr.log'),
    ]


__all__ = ['read', 'console_log_lines', 'LineIndex', 'identity_of', 'same_log', 'operations', 'STREAMS',
           'TEXT_LINES']


# --------------------------------------------------------------------------- defect stage (tail, cited lines keep their place)
# FF-0263: the whole-file read console.log replaced opened the log in text mode
# (universal newlines), so '\n', '\r\n' and a lone '\r' each ended a line. The
# index and the page reader below keep that rule.
import re as _re

_LINE_END = _re.compile(rb'\r\n|\r|\n')


def _next_lines(f, pos: int, n: int, size: int) -> list:
    """Up to ``n`` lines from byte ``pos`` (a line start) to ``size``:
    ``[(content bytes, next line start)]``; a last line with no end is given
    as it is. A '\r' at the end of the bytes read is a line end only at
    ``size`` (before it, the next byte may be its '\n')."""
    out, buf, base, start = [], b'', pos, 0
    f.seek(pos)
    while len(out) < n:
        m = _LINE_END.search(buf, start)
        if m is not None and not (m.group() == b'\r' and m.end() == len(buf) and base + len(buf) < size):
            out.append((buf[start:m.start()], base + m.end()))
            start = m.end()
            continue
        more = f.read(min(SCAN_CHUNK, size - (base + len(buf))))
        if not more:
            if start < len(buf):
                out.append((buf[start:], base + len(buf)))
            break
        buf, base, start = buf[start:] + more, base + start, 0
    return out


class LineIndex:     # noqa: F811  (FF-0263: replaces the '\n'-only index above)
    """Byte offsets of every ``LINE_STEP``-th line of one file, extended over
    the bytes added since the last call; '\n', '\r\n' and a lone '\r' end a
    line. ``last_end`` is where the line still being written starts."""

    def __init__(self, step: Optional[int] = None):
        self.step = step or LINE_STEP
        self.identity = None
        self.scanned = 0          # bytes indexed
        self.lines = 0            # complete lines in the bytes indexed
        self.marks = [0]          # marks[k] = offset of line k*step
        self.last_end = 0         # the start of the line after the last complete one
        self.cr = False           # the last byte indexed was a '\r' line end ('\n' next joins it)

    def _ended(self, end: int) -> None:
        self.lines += 1
        if self.lines % self.step == 0:
            self.marks.append(end)
        self.last_end = end

    def update(self, f, st) -> None:
        if self.identity is None or st.st_size < self.scanned or not same_log(f, st, self.identity):
            self.__init__(self.step)
        self.identity = identity_of(f, st)
        f.seek(self.scanned)
        pos = self.scanned
        while pos < st.st_size:
            chunk = f.read(min(SCAN_CHUNK, st.st_size - pos))
            if not chunk:
                break
            start = 0
            if self.cr and chunk[:1] == b'\n':        # the '\n' of a '\r\n' split by the reads
                if self.marks[-1] == pos and len(self.marks) > 1:
                    self.marks[-1] = pos + 1
                self.last_end = pos + 1
                start = 1
            self.cr = False
            for m in _LINE_END.finditer(chunk, start):
                self._ended(pos + m.end())
                self.cr = m.group() == b'\r' and m.end() == len(chunk)
            pos += len(chunk)
        self.scanned = pos

    def offset_of(self, f, line: int) -> int:
        k = min(line // self.step, len(self.marks) - 1)
        pos, at = self.marks[k], k * self.step
        if at < line:
            got = _next_lines(f, pos, line - at, self.scanned)
            if got:
                pos = got[-1][1]
        return pos


def console_log_lines(stream: str, from_line: int = 0, max_lines: int = 500) -> dict:     # noqa: F811
    """One ``text_lines`` page of the case's log (``console.log``): 0-based
    line numbers, a negative ``from_line`` counts back from the end; a lone
    '\r' ends a line, as in the whole-file read it replaced (FF-0263)."""
    from ..shell import kit
    kit.text_lines([], from_line, max_lines)          # the page checks
    path = log_path(stream)
    try:
        f = open(path, 'rb')
    except FileNotFoundError:
        raise PreconditionFailed(f'{path.name} does not exist yet', reason='no_log', stream=stream) from None
    with f, _index_lock:
        st = os.fstat(f.fileno())
        idx = _indexes.get(str(path))
        if not isinstance(idx, LineIndex):
            idx = _indexes[str(path)] = LineIndex()
        idx.update(f, st)
        end = idx.lines + (1 if idx.scanned > idx.last_end else 0)
        start = end + from_line if from_line < 0 else from_line
        start = min(max(start, 0), end)
        got = _next_lines(f, idx.offset_of(f, start), min(max_lines, end - start), idx.scanned) \
            if start < end else []
        page = [raw.decode('utf-8', 'ignore') for raw, _next in got]
    nxt = start + len(page)
    return {'lines': page, 'from_line': start, 'next_line': nxt, 'first_line': 0, 'end_line': end,
            'truncated': nxt < end}
