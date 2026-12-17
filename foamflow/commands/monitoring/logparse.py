# -*- coding: utf-8 -*-
"""The OpenFOAM 13 solver log, parsed by value (pure: no Qt, no window).

One :class:`SolverLog` reads a log file incrementally: each :meth:`feed`
parses only the bytes appended since the last call (a partial last line is
held back until its newline arrives; a file that shrank or was replaced is
parsed again from byte 0). :func:`parse_text` parses a text at once (tests).

What it keeps, per solved time step (``Time = ...`` line):

* residuals per (region, field): first initial residual, last final
  residual, summed iterations, number of solves, and every solve
  (``outer``: the ``PIMPLE: Iteration n`` it belongs to);
* Courant number (mean, max) and interface Courant number per region;
* time-step continuity errors (sum local, global, cumulative; the last of
  the step) per region;
* ``deltaT``; ``ExecutionTime`` and ``ClockTime``.

Log formats (OpenFOAM-13, ``applications/solvers/foamMultiRun``,
``regionSolvers.C:156-193``): in a multi-region run every line a region
writes is prefixed with the region name padded with spaces, the global lines
(``Time = ``, ``ExecutionTime``) with spaces only. ``Courant Number`` and
``deltaT`` are written before the ``Time = `` line of the step they belong
to (``preSolve`` / ``adjustDeltaT``), so they are held until that line.

Divergence signs counted on every line: non-finite numbers (``nan``,
``inf``), ``bounding <field>`` lines, and residual lines with a non-finite
value; each with its last occurrence (line number, time, region, text).
Line numbers count from 0, as the text pages of the command layer.
"""
from __future__ import annotations

import codecs
import io
import math
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

_NUM = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|[+-]?(?:nan|inf(?:inity)?)'
_REGION = r'(?:(?P<region>[A-Za-z_][\w.\-]*)\s+)?'

RE_TIME = re.compile(r'^\s*Time\s*=\s*(?P<time>' + _NUM + r')\s*(?P<unit>[A-Za-z]\w*)?\s*$', re.IGNORECASE)  # D-CAD
RE_SOLVE = re.compile(
    r'^\s*' + _REGION + r'(?P<solver>[A-Za-z_]\w*):\s+Solving for\s+(?P<field>[^,\s]+),\s*'
    r'Initial residual\s*=\s*(?P<initial>' + _NUM + r'),\s*'
    r'Final residual\s*=\s*(?P<final>' + _NUM + r'),\s*'
    r'No Iterations\s+(?P<iters>\d+)', re.IGNORECASE)
RE_INTERFACE_COURANT = re.compile(
    r'^\s*' + _REGION + r'Interface Courant Number mean:\s*(?P<mean>' + _NUM + r')\s+max:\s*(?P<max>' + _NUM + r')',
    re.IGNORECASE)
RE_COURANT = re.compile(
    r'^\s*' + _REGION + r'Courant Number mean:\s*(?P<mean>' + _NUM + r')\s+max:\s*(?P<max>' + _NUM + r')',
    re.IGNORECASE)
RE_CONTINUITY = re.compile(
    r'^\s*' + _REGION + r'time step continuity errors(?:\s*\([^)]*\))?\s*:\s*'
    r'sum local\s*=\s*(?P<local>' + _NUM + r'),\s*global\s*=\s*(?P<global>' + _NUM + r'),\s*'
    r'cumulative\s*=\s*(?P<cumulative>' + _NUM + r')', re.IGNORECASE)
RE_DELTA_T = re.compile(r'^\s*' + _REGION + r'deltaT\s*=\s*(?P<dt>' + _NUM + r')\s*$')
RE_EXEC = re.compile(r'^\s*ExecutionTime\s*=\s*(?P<exec>' + _NUM + r')\s*s\s+ClockTime\s*=\s*(?P<clock>' + _NUM
                     + r')\s*s')
RE_OUTER = re.compile(r'^\s*' + _REGION + r'(?:PIMPLE|SIMPLE):\s*Iteration\s+(?P<n>\d+)', re.IGNORECASE)
RE_END = re.compile(r'^\s*End\s*$')
RE_BOUNDING = re.compile(r'^\s*' + _REGION + r'bounding\s+(?P<field>[^,\s]+),', re.IGNORECASE)
RE_NONFINITE = re.compile(r'(?<![\w.])[+-]?(?:nan|inf(?:inity)?)(?![\w])', re.IGNORECASE)
RE_EXEC_HEADER = re.compile(r'^Exec\s*:\s*(?P<exec>.*\S)\s*$')
RE_NPROCS = re.compile(r'^nProcs\s*:\s*(?P<n>\d+)\s*$')
RE_MODE = re.compile(r'Operating solver in (?P<mode>steady-state|transient) mode', re.IGNORECASE)

READ_CHUNK = 4 * 1024 * 1024


def number(text) -> float:
    """float of a log number; 'nan', '-nan', 'inf' give the non-finite floats."""
    try:
        return float(text)
    except (TypeError, ValueError):
        return math.nan


def finite(value) -> bool:
    return value is not None and math.isfinite(value)


@dataclass
class Solve:
    region: str
    field: str
    solver: str
    outer: int
    initial: float
    final: float
    iterations: int
    line: int


@dataclass
class Step:
    time: float
    line: int
    delta_t: Optional[float] = None
    courant: dict = field(default_factory=dict)            # region -> (mean, max)
    interface_courant: dict = field(default_factory=dict)  # region -> (mean, max)
    continuity: dict = field(default_factory=dict)         # region -> (local, global, cumulative)
    execution_time: Optional[float] = None
    clock_time: Optional[float] = None
    outer_iterations: int = 0
    solves: list = field(default_factory=list)             # of Solve
    closed: bool = False                                   # its ExecutionTime line was read

    def residuals(self) -> dict:
        """(region, field) -> {initial, final, iterations, solves}: first initial residual of the
        step, last final residual, iterations summed over the step's solves."""
        out = {}
        for s in self.solves:
            key = (s.region, s.field)
            r = out.get(key)
            if r is None:
                out[key] = {'initial': s.initial, 'final': s.final, 'iterations': s.iterations, 'solves': 1}
            else:
                r['final'] = s.final
                r['iterations'] += s.iterations
                r['solves'] += 1
        return out


@dataclass
class Sign:
    """Occurrences of one divergence sign."""
    lines: list = field(default_factory=list)              # line numbers
    last: Optional[dict] = None

    def add(self, line: int, time, region: str, text: str, **extra) -> None:
        self.lines.append(line)
        self.last = dict({'line': line, 'time': time, 'region': region, 'text': text[:500]}, **extra)

    def count(self, since_line: int = 0) -> int:
        if since_line <= 0:
            return len(self.lines)
        import bisect
        return len(self.lines) - bisect.bisect_left(self.lines, since_line)


class SolverLog:
    """A solver log parsed incrementally (see the module docstring)."""

    def __init__(self, path: Optional[Path] = None):
        self.path = None if path is None else Path(path)
        self._reset()

    def _reset(self) -> None:
        self.offset = 0
        self._file_id = None
        self._decoder = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder('utf-8')(errors='ignore'),
                                                     translate=True)
        self._partial = ''
        self.lines = 0                       # complete lines parsed
        self.solver = ''                     # the Exec line
        self.n_procs: Optional[int] = None
        self.mode = ''                       # 'steady' | 'transient' | ''
        self.regions: list = []              # in order of first appearance ('' for unprefixed lines)
        self.steps: list = []
        self.ended = False                   # an 'End' line after the last step
        self._pending: dict = {}             # Courant / deltaT written before the next Time line
        self._outer = 0
        self.nonfinite = Sign()
        self.nonfinite_residuals = Sign()
        self.bounding = Sign()
        self.bounding_by_field: dict = {}    # 'region:field' or 'field' -> count

    # ------------------------------------------------------------------ input
    def feed(self, opener=open) -> bool:
        """Parse what was appended to the file; True when bytes were read."""
        try:
            st = self.path.stat()
        except OSError:
            return False
        file_id = (st.st_dev, st.st_ino)
        if st.st_size < self.offset or (self._file_id is not None and file_id != self._file_id):
            self._reset()
        self._file_id = file_id
        if st.st_size == self.offset:
            return False
        read = False
        with opener(self.path, 'rb') as f:
            f.seek(self.offset)
            while data := f.read(READ_CHUNK):
                read = True
                self.offset += len(data)
                self.feed_text(self._decoder.decode(data))
        return read

    def feed_text(self, text: str) -> None:
        lines = (self._partial + text).split('\n')
        self._partial = lines.pop()
        for line in lines:
            self._line(line)

    def close_text(self) -> None:
        """Parse a held-back last line (a text given whole, not a growing file)."""
        if self._partial:
            line, self._partial = self._partial, ''
            self._line(line)

    # ------------------------------------------------------------------ parsing
    def _region(self, name) -> str:
        name = name or ''
        if name not in self.regions:
            self.regions.append(name)
        return name

    @property
    def current(self) -> Optional[Step]:
        return self.steps[-1] if self.steps else None

    def _time(self):
        step = self.current
        return None if step is None else step.time

    def _line(self, line: str) -> None:
        n = self.lines
        self.lines += 1
        line = line.rstrip('\r')
        if not line.strip():
            return
        step = self.current
        m = RE_SOLVE.match(line)
        if m:
            if step is None:
                return                       # before the first time step (initialisation)
            region = self._region(m.group('region'))
            s = Solve(region, m.group('field'), m.group('solver'), self._outer, number(m.group('initial')),
                      number(m.group('final')), int(m.group('iters')), n)
            step.solves.append(s)
            if not (math.isfinite(s.initial) and math.isfinite(s.final)):
                self.nonfinite_residuals.add(n, step.time, region, line.strip(), field=s.field)
            self._signs(n, line, region)
            return
        m = RE_TIME.match(line)
        if m:
            step = Step(time=number(m.group('time')), line=n)
            pending, self._pending = self._pending, {}
            step.delta_t = pending.get('delta_t')
            for key in ('courant', 'interface_courant'):
                values = pending.get(key, {})
                if len(values) > 1:
                    values.pop('', None)     # the start-up line of a multi-region run, before its region lines
                for region in values:
                    self._region(region)
                getattr(step, key).update(values)
            self.steps.append(step)
            self._outer = 0
            self.ended = False
            return
        open_step = step is not None and not step.closed
        for regex, key in ((RE_INTERFACE_COURANT, 'interface_courant'), (RE_COURANT, 'courant')):
            m = regex.match(line)
            if m:
                value = (number(m.group('mean')), number(m.group('max')))
                region = m.group('region') or ''
                if open_step:
                    getattr(step, key)[self._region(region)] = value
                else:
                    self._pending.setdefault(key, {})[region] = value
                self._signs(n, line, region)
                return
        m = RE_DELTA_T.match(line)
        if m:
            if open_step:
                step.delta_t = number(m.group('dt'))
            else:
                self._pending['delta_t'] = number(m.group('dt'))
            self._signs(n, line, m.group('region') or '')
            return
        m = RE_CONTINUITY.match(line)
        if m:
            if step is not None:
                region = self._region(m.group('region'))
                step.continuity[region] = (number(m.group('local')), number(m.group('global')),
                                           number(m.group('cumulative')))
                self._signs(n, line, region)
            return
        m = RE_EXEC.match(line)
        if m:
            if step is not None:
                step.execution_time = number(m.group('exec'))
                step.clock_time = number(m.group('clock'))
                step.closed = True
            return
        m = RE_OUTER.match(line)
        if m:
            self._outer = int(m.group('n'))
            if step is not None:
                step.outer_iterations = max(step.outer_iterations, self._outer)
            return
        if RE_END.match(line):
            self.ended = True
            return
        m = RE_BOUNDING.match(line)
        if m:
            region = m.group('region') or ''
            key = f'{region}:{m.group("field")}' if region else m.group('field')
            self.bounding_by_field[key] = self.bounding_by_field.get(key, 0) + 1
            self.bounding.add(n, self._time(), region, line.strip(), field=m.group('field'))
            self._signs(n, line, region)
            return
        if not self.steps:
            m = RE_EXEC_HEADER.match(line)
            if m and not self.solver:
                self.solver = m.group('exec')
                return
            m = RE_NPROCS.match(line)
            if m and self.n_procs is None:
                self.n_procs = int(m.group('n'))
                return
            m = RE_MODE.search(line)
            if m:
                self.mode = 'steady' if m.group('mode').lower().startswith('steady') else 'transient'
                return
        self._signs(n, line, '')

    def _signs(self, n: int, line: str, region: str) -> None:
        if RE_NONFINITE.search(line):
            self.nonfinite.add(n, self._time(), region, line.strip())

    # ------------------------------------------------------------------ reads
    def index_after(self, since_time=None, since_row=None) -> int:
        """Index of the first step after ``since_time`` (strictly greater) or at
        ``since_row``; 0 when both are None."""
        start = 0
        if since_row is not None:
            start = max(0, int(since_row))
        if since_time is not None:
            t = float(since_time)
            while start < len(self.steps) and not (self.steps[start].time > t):
                start += 1
        return start


# --------------------------------------------------------------------- cache of parsed logs
_CACHE: dict = {}
_CACHE_MAX = 8
_lock = threading.Lock()


def parsed(path: Path) -> SolverLog:
    """The log at ``path`` parsed up to its current end (appended bytes only
    since the previous call for the same file)."""
    key = str(Path(path).resolve())
    with _lock:
        log = _CACHE.pop(key, None) or SolverLog(Path(path))
        _CACHE[key] = log                    # most recent last
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        log.feed()
        return log


def clear_cache() -> None:
    with _lock:
        _CACHE.clear()


def parse_text(text: str) -> SolverLog:
    log = SolverLog()
    log.feed_text(text)
    log.close_text()
    return log


# --------------------------------------------------------------------- finding the case and its log
LOG_NAMES = ('stdout.log',)
STDERR_NAME = 'stderr.log'
TUTORIAL_LOG_PREFIXES = ('log.foamRun', 'log.foamMultiRun')


def find_log(case: Path) -> Optional[Path]:
    """The solver log of ``case``: FoamFlow's ``stdout.log`` (serial, parallel and
    remesh runs all write it at the case root), else the newest
    ``log.foamRun*`` / ``log.foamMultiRun*`` (a case run by its Allrun)."""
    for name in LOG_NAMES:
        p = case / name
        if p.is_file():
            return p
    found = []
    for prefix in TUTORIAL_LOG_PREFIXES:
        found.extend(p for p in case.glob(prefix + '*') if p.is_file())
    if not found:
        return None
    return max(found, key=lambda p: p.stat().st_mtime)


def stderr_log(case: Path, log: Optional[Path]) -> Optional[Path]:
    """``stderr.log`` beside a FoamFlow ``stdout.log`` (a tutorial log holds both streams)."""
    if log is None or log.name != 'stdout.log':
        return None
    p = case / STDERR_NAME
    return p if p.is_file() else None


def read_tail(path: Path, max_bytes: int = 262144) -> tuple:
    """(text, cut) of the last ``max_bytes`` of ``path``; the first, partial line
    is dropped when the read starts inside the file."""
    with open(path, 'rb') as f:
        f.seek(0, 2)
        size = f.tell()
        start = max(0, size - max_bytes)
        f.seek(start)
        data = f.read()
    text = data.decode('utf-8', errors='ignore').replace('\r\n', '\n')
    cut = start > 0
    if cut:
        nl = text.find('\n')
        text = text[nl + 1:] if nl != -1 else ''
    return text, cut


def count_lines(path: Path) -> int:
    """Number of newline characters in ``path`` (complete lines)."""
    n = 0
    with open(path, 'rb') as f:
        while data := f.read(READ_CHUNK):
            n += data.count(b'\n')
    return n


# --------------------------------------------------------------------- controlDict and time folders
_TOP_KEY = r'^{key}\s+(?P<value>[^;]+);'


def control_dict_value(case: Path, key: str) -> Optional[str]:
    """A top-level entry of ``system/controlDict`` (first occurrence at column 0)."""
    p = case / 'system' / 'controlDict'
    try:
        text = p.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return None
    m = re.search(_TOP_KEY.format(key=re.escape(key)), text, re.MULTILINE)
    return m.group('value').strip() if m else None


def _time_dirs(folder: Path) -> list:
    out = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return out
    for p in entries:
        if not p.is_dir():
            continue
        try:
            value = float(p.name)
        except ValueError:
            continue
        if math.isfinite(value):
            out.append(value)
    return out


def written_times(case: Path) -> dict:
    """{'case': [times at the case root], 'processor': [times in processor0], 'n_processors'}."""
    processors = sorted(p for p in case.glob('processor*') if p.is_dir() and p.name[9:].isdigit())
    return {'case': sorted(_time_dirs(case)),
            'processor': sorted(_time_dirs(processors[0])) if processors else [],
            'n_processors': len(processors)}


def mesh_regions(case: Path) -> list:
    """Regions with a mesh of their own (``constant/<region>/polyMesh``)."""
    constant = case / 'constant'
    try:
        return sorted(p.name for p in constant.iterdir() if (p / 'polyMesh').is_dir())
    except OSError:
        return []


__all__ = ['SolverLog', 'Step', 'Solve', 'Sign', 'parsed', 'parse_text', 'clear_cache', 'find_log',
           'stderr_log', 'read_tail', 'count_lines', 'control_dict_value', 'written_times', 'mesh_regions',
           'number', 'finite']
