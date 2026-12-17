#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""OpenFOAM function-object output parser (W2-B parser contract).

This module is the ONE place that turns an OpenFOAM 13 ``postProcessing``
time-series file into numbers. The batch reader (reports, Plots page) and the
live reader (solver monitors) share the same tokenizer, so a value means the
same thing on both paths.

Public API
==========

``readPostFile(path: str | os.PathLike) -> pandas.DataFrame``
    Read ONE file (one restart segment). ``path`` may be ``str`` or any
    ``os.PathLike``; it is converted to ``pathlib.Path`` here and nowhere else.

``outputSegments(functionDir: str | os.PathLike, fileName: str) -> list[Path]``
    Every segment file of one quantity, in precedence order: the
    start-time directories ``<functionDir>/<t>/`` sorted by numeric ``t``
    (directories whose name is not a number are ignored), and inside each
    directory ``<fileName>`` first, then OpenFOAM's same-start-time rewrites
    ``<stem>_<t2><suffix>`` sorted by numeric ``t2``.

``combineSegments(frames: Iterable[pandas.DataFrame]) -> pandas.DataFrame``
    Combine segment frames BY ROWS. Overlap precedence is deterministic: the
    later segment (later in ``frames``) wins. Before a non-empty segment is
    appended, every earlier row with ``Time >= `` its first time is dropped
    (a restart from an earlier time supersedes everything after it; the row
    at the restart time itself is the recomputed one). An empty segment drops
    nothing. Columns are the union, in first-seen order; a column absent from
    a segment is NaN there. A time repeated inside one segment keeps its last
    row. The result index is unique and increasing.

``readOutputSeries(path: str | os.PathLike) -> pandas.DataFrame``
    The whole history of the quantity ``path`` belongs to: when the parent
    directory of ``path`` is a numeric time, it is
    ``combineSegments(readPostFile(p) for p in outputSegments(path.parent.parent, path.name))``
    (``path.name`` with any ``_<t>`` rewrite suffix removed); otherwise it is
    ``readPostFile(path)``. Any segment of a quantity therefore yields the
    same frame.

``readFunctionObjectOutput(functionDir, fileName) -> pandas.DataFrame``
    ``combineSegments`` over ``outputSegments(functionDir, fileName)``.

``PostFileFormatError(RuntimeError)``
    Raised for a non-empty file whose header (the LAST ``#`` line before the
    first data row) does not start with ``Time``, or for a COMPLETE data row
    that is not numeric or does not have the shape of the first data row. The
    message names the file and the 1-based line number. ``OSError`` (missing
    or unreadable file) propagates unchanged.

Returned frame
==============

* index: ``float64`` named ``'Time'``; for a single file, rows are in file
  order. ``readOutputSeries``/``combineSegments`` return a unique, increasing
  index.
* values: ``float64`` (``nan``/``inf`` tokens parse as such).
* columns, from the header token and the shape of the value token. Header
  tokens are split on whitespace OUTSIDE parentheses, so
  ``forces(pressure viscous)`` and ``Cl(f)`` stay single tokens:

  ==========================  ==========================================
  value token                 column names
  ==========================  ==========================================
  scalar ``1.5``              ``<name>``  (``Cm``, ``areaAverage(p)``, probe ``0``)
  ``(x y z)``                 ``<name>_x``, ``<name>_y``, ``<name>_z``
  6 numbers (symmTensor)      ``<name>_xx _xy _xz _yy _yz _zz``
  9 numbers (tensor)          ``<name>_xx _xy _xz _yx _yy _yz _zx _zy _zz``
  other n numbers             ``<name>_0`` .. ``<name>_<n-1>``
  ``((a) (b) ...)`` nested    ``<base>_<label>_<component>``; ``base`` and
                              labels come from a ``base(l1 l2 ...)`` header
                              (``forces_pressure_x``, ``moments_viscous_z``),
                              otherwise ``<name>_<i>_<component>``
  ==========================  ==========================================

  A header with ``Time`` alone (single unnamed value) names the value column
  after the file stem. v13 ``forceCoeffs.dat`` therefore gives
  ``Cm Cd Cl Cl(f) Cl(r)``; v13 ``forces.dat`` gives the twelve
  ``{forces,moments}_{pressure,viscous}_{x,y,z}`` columns (plus ``porous`` if
  the file has it). No derived column (totals, magnitudes) is added.

* v13 ``fieldMinMax`` with ``location`` on (its default; GFX-FU-014): the
  header ``Time field min location(min) [processor] max location(max)
  [processor]`` has ONE line per field per time with the field name as text.
  Those lines become ONE row per time; each header name is keyed by the
  field, so ``p`` gives ``min(p)``, ``location(min(p))_x/_y/_z``,
  ``processor(min(p))`` (parallel runs only), ``max(p)``, ... -- the same
  ``min(p)``/``max(p)`` names the ``location off`` layout writes. The field
  set is fixed by the first time; a field missing at a later time is NaN, a
  new one is a ``PostFileFormatError``. The live reader emits a time once
  all its fields arrived.

* v13 per-patch tables (FF-1114e: ``wallHeatFlux``, ``wallShearStress``,
  ``yPlus``, ``wallHeatTransferCoeff``): header ``Time patch <names>``, ONE
  line per patch per time. Folded like ``fieldMinMax`` into one row per
  time, the columns named ``<name>_<patch>`` (``Q_hot``, ``q_hot``,
  ``min_hot``, ``max_hot``). A ``[unit]`` header token belongs to the name
  before it and is dropped (``Q [W]`` -> ``Q``).

* empty file, header-only file: an EMPTY frame (zero rows, index named
  ``'Time'``). Its columns are not guaranteed (shape is unknown without a
  row); callers test ``df.empty``. Never an exception.
* partial trailing write: a final line without a terminating newline is an
  incomplete write and is ignored (a truncated number would otherwise parse
  as a plausible wrong value).

Live reader
===========

``PostFileReader(name, rname, functionName, fileName, extension=None)``
watches ``FileSystem.postProcessingPath(rname)/functionName`` with the same
segment discovery as ``outputSegments``. ``readDataFrame(path)`` returns what
``readPostFile(path)`` returns and remembers how many bytes of complete lines
it consumed; ``openMonitor()`` resumes the current file from that offset, so
``readTailDataFrame()`` returns only NEW complete rows (``None`` when there is
none) with the same column names; a partial last line is held back until its
newline arrives.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd
from PySide6.QtCore import QObject

from foamflow.openfoam.file_system import FileSystem


class PostFileFormatError(RuntimeError):
    """A post-processing file that is not an OpenFOAM time-series table."""


_SUFFIXES = {
    3: ('x', 'y', 'z'),
    6: ('xx', 'xy', 'xz', 'yy', 'yz', 'zz'),
    9: ('xx', 'xy', 'xz', 'yx', 'yy', 'yz', 'zx', 'zy', 'zz'),
}

_LABELLED = re.compile(r'^(?P<base>[^()\s]+)\((?P<labels>[^()]+)\)$')


def _asPath(path) -> Path:
    return path if isinstance(path, Path) else Path(os.fspath(path))


def _splitTokens(text: str) -> list[str]:
    """Split on whitespace that is not inside parentheses."""
    tokens = []
    depth = 0
    current = []
    for ch in text:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth = max(0, depth - 1)
        if depth == 0 and ch.isspace():
            if current:
                tokens.append(''.join(current))
                current = []
        else:
            current.append(ch)
    if current:
        tokens.append(''.join(current))
    return tokens


def _parseValue(token: str):
    """A scalar -> float; a parenthesised group -> list (possibly nested)."""
    token = token.strip()
    if token.startswith('('):
        if not token.endswith(')'):
            raise ValueError(token)
        return [_parseValue(t) for t in _splitTokens(token[1:-1])]
    return float('nan') if token == 'N/A' else float(token)   # N/A: no value (coded fieldMinMax, P-RMEX-24)


def _shape(value):
    if isinstance(value, list):
        return tuple(_shape(v) for v in value)
    return None


def _flatten(value, out: list):
    if isinstance(value, list):
        for v in value:
            _flatten(v, out)
    else:
        out.append(value)
    return out


def _componentNames(n: int) -> tuple:
    return _SUFFIXES.get(n, tuple(str(i) for i in range(n)))


def _columnNames(name: str, value) -> list[str]:
    if not isinstance(value, list):
        return [name]
    if any(isinstance(v, list) for v in value):
        base, labels = name, None
        if m := _LABELLED.match(name):
            candidate = m.group('labels').split()
            if len(candidate) == len(value):
                base, labels = m.group('base'), candidate
        names = []
        for i, sub in enumerate(value):
            label = labels[i] if labels else str(i)
            names.extend(_columnNames(f'{base}_{label}', sub))
        return names
    return [f'{name}_{c}' for c in _componentNames(len(value))]


class _Layout:
    """Column layout fixed by a header and the first data row."""

    def __init__(self, header: list[str], source: str):
        self.header = header
        self.source = source
        self.shapes = None
        self.columns = None

    def parse(self, line: str, lineNo: int):
        tokens = _splitTokens(line)
        if len(tokens) != len(self.header):
            raise PostFileFormatError(
                f'{self.source}:{lineNo}: {len(tokens)} values for {len(self.header)} header columns')
        try:
            values = [_parseValue(t) for t in tokens]
        except ValueError as exc:
            raise PostFileFormatError(f'{self.source}:{lineNo}: not a number: {exc}') from None
        shapes = [_shape(v) for v in values]
        if self.shapes is None:
            self.shapes = shapes
            self.columns = []
            for name, value in zip(self.header[1:], values[1:]):
                self.columns.extend(_columnNames(name, value))
        elif shapes != self.shapes:
            raise PostFileFormatError(f'{self.source}:{lineNo}: row shape differs from the first row')
        if isinstance(values[0], list):
            raise PostFileFormatError(f'{self.source}:{lineNo}: Time is not a scalar')
        return _flatten(values, [])

    def rows(self, line: str, lineNo: int) -> list[list[float]]:
        return [self.parse(line, lineNo)]

    def finish(self, complete: bool = True) -> list[list[float]]:
        return []

    def frame(self, rows: list[list[float]]) -> pd.DataFrame:
        if not rows:
            return _emptyFrame()
        data = np.asarray(rows, dtype=np.float64)
        return pd.DataFrame(data[:, 1:], columns=list(self.columns),
                            index=pd.Index(data[:, 0], name='Time'))


def _emptyFrame() -> pd.DataFrame:
    return pd.DataFrame(index=pd.Index([], dtype=np.float64, name='Time'))


_KEYED_STAT = re.compile(r'^(?P<op>[^()\s]+)\((?P<stat>[^()\s]+)\)$')


def _keyedName(token: str, stat: str, field: str) -> str:
    """``min`` -> ``min(p)``, ``location(min)`` -> ``location(min(p))``,
    ``processor`` after ``max`` -> ``processor(max(p))``."""
    if token == 'processor' and stat:
        return f'processor({stat}({field}))'
    if m := _KEYED_STAT.match(token):
        return f"{m.group('op')}({m.group('stat')}({field}))"
    return f'{token}({field})'


class _KeyedLayout:
    """v13 ``fieldMinMax`` with ``location`` on (its default, GFX-FU-014).

    Header ``Time field min location(min) [processor] max location(max)
    [processor]``; ONE line per field per time, the field name as text. The
    lines of one time are gathered into one row; the columns of each field
    are the header names keyed by the field (see ``_keyedName``), each value
    expanded like any other value token. The field set and order are fixed by
    the first time block; a later field outside it is a format error, a field
    missing at a later time is NaN there. A block is emitted when it holds
    every field, when the time changes, or (``finish``) at the end of a file.
    """

    def __init__(self, header: list[str], source: str):
        self.header = header
        self.source = source
        self.fields = None
        self.columns = None
        self._layouts = {}          # field -> _Layout over Time + its values
        self._time = None
        self._pending = {}          # field -> flattened values (no Time)

    def _layoutFor(self, field: str) -> _Layout:
        layout = self._layouts.get(field)
        if layout is None:
            names, stat = ['Time'], ''
            for token in self.header[2:]:
                if token != 'processor' and not _KEYED_STAT.match(token):
                    stat = token
                names.append(_keyedName(token, stat, field))
            layout = self._layouts[field] = _Layout(names, self.source)
        return layout

    def rows(self, line: str, lineNo: int) -> list[list[float]]:
        tokens = _splitTokens(line)
        if len(tokens) != len(self.header):
            raise PostFileFormatError(
                f'{self.source}:{lineNo}: {len(tokens)} values for {len(self.header)} header columns')
        field = tokens[1]
        if self.fields is not None and field not in self.fields:
            raise PostFileFormatError(f'{self.source}:{lineNo}: field "{field}" is not in the first time block')
        values = self._layoutFor(field).parse(' '.join([tokens[0]] + tokens[2:]), lineNo)
        out = []
        if self._time is not None and values[0] != self._time:
            out.extend(self._flush())
        if field in self._pending:
            raise PostFileFormatError(f'{self.source}:{lineNo}: field "{field}" repeated at one time')
        self._time = values[0]
        self._pending[field] = values[1:]
        if self.fields is not None and len(self._pending) == len(self.fields):
            out.extend(self._flush())
        return out

    def _flush(self) -> list[list[float]]:
        if not self._pending:
            return []
        if self.fields is None:
            self.fields = list(self._pending)
            self.columns = [c for f in self.fields for c in self._layouts[f].columns]
        row = [self._time]
        for f in self.fields:
            values = self._pending.get(f)
            row.extend(values if values is not None else [np.nan] * len(self._layouts[f].columns))
        self._time, self._pending = None, {}
        return [row]

    def finish(self, complete: bool = True) -> list[list[float]]:
        """The held block: always at the end of a whole file (``complete``);
        for a live read only while the field set is still unknown (a file that
        so far holds one block), so a half-written later block is not emitted
        twice."""
        if complete or self.fields is None:
            return self._flush()
        return []

    def frame(self, rows: list[list[float]]) -> pd.DataFrame:
        return _Layout.frame(self, rows)


class _PatchLayout(_KeyedLayout):
    """FF-1114e: v13 per-patch tables (``wallHeatFlux``, ``wallShearStress``,
    ``yPlus``, ``wallHeatTransferCoeff``): header ``Time patch <name>...``, ONE
    line per patch per time with the patch name as text (writeFile
    writeTabbed; e.g. wallHeatFlux.C:51-56). The lines of one time become one
    row; every header name is suffixed with the patch, so wallHeatFlux gives
    ``min_<patch> max_<patch> Q_<patch> q_<patch>`` and a vector value
    expands as usual (``min_<patch>_x``). Block handling as ``_KeyedLayout``:
    the patch set is fixed by the first time."""

    def _layoutFor(self, field: str) -> _Layout:
        layout = self._layouts.get(field)
        if layout is None:
            layout = self._layouts[field] = _Layout(
                ['Time'] + [f'{token}_{field}' for token in self.header[2:]], self.source)
        return layout


def _mergeUnits(tokens: list[str]) -> list[str]:
    """FF-1114e: a ``[unit]`` token belongs to the column before it (v13
    wallHeatFlux.dat: ``min [W/m^2]``, ``Q [W]``); the unit is not part of the
    column name. A unit with blanks (``[kg m/s]``) spans several tokens."""
    names, inUnit = [], False
    for token in tokens:
        if inUnit:
            inUnit = not token.endswith(']')
            continue
        if token.startswith('[') and names:
            inUnit = not token.endswith(']')
            continue
        names.append(token)
    return names


def _headerNames(commentLine: str, stem: str, source: str) -> list[str]:
    names = _mergeUnits(_splitTokens(commentLine.lstrip('#')))
    if not names or names[0] != 'Time':
        raise PostFileFormatError(f'{source}: the last header line does not start with "Time"')
    if len(names) == 1:
        names.append(stem)
    return names


_UNIT_TAIL = re.compile(r'\s*\[[^\[\]]*\]$')


def _tabbedNames(commentLine: str) -> list[str]:
    """FF-1117u: the header split on TABS. v13 writeFile::writeTabbed puts a tab before each name
    (writeFile.C:120-127) and some writers put names with blanks between tabs (rigidBodyState.C:110-114:
    ``Time<tab>Centre of rotation<tab>Orientation<tab>Linear velocity<tab>Angular velocity``). A trailing
    ``[unit]`` is dropped as in ``_mergeUnits``."""
    parts = [p.strip() for p in commentLine.lstrip('#').split('\t')]
    return [_UNIT_TAIL.sub('', p) for p in parts if p]


def _resolveHeader(comments: list[str], tokens: list[str], stem: str, source: str) -> list[str]:
    """FF-1117u: the column names for a file's first data row ``tokens``, from the header lines before it.

    * the LAST ``#`` line names the columns; it must start with ``Time``;
    * whitespace split outside parentheses when that matches the row's token count; otherwise a TAB split
      (rigidBodyState, names with blanks) when that matches;
    * ``# Time`` alone: no value column when the row is the time alone (v13 residuals of a region that
      solves none of the listed fields writes ``Time`` rows only), else one column named after the stem;
    * a name repeated per location (interfaceHeight.C:180-208: ``# Location 0 1 2`` then
      ``# Time hB hL hB hL hB hL``; position.dat ``# Time p p p``) is keyed by the location label from
      the line before: ``hB_0 hL_0 hB_1 ...``, ``p_0`` (-> ``p_0_x``). Other repeated names (volFieldValue
      ``location cell`` per field) stay repeated, as the module contract says (consumers disambiguate:
      _plot_frames._unique_columns, monitors.read_monitor_series)."""
    names = _headerNames(comments[-1], stem, source)
    n = len(tokens)
    if len(_mergeUnits(_splitTokens(comments[-1].lstrip('#')))) == 1:       # '# Time' alone
        return ['Time'] if n == 1 else names
    if names[1] in ('field', 'patch'):              # keyed layouts name their own columns
        return names
    if len(names) != n and '\t' in comments[-1]:
        tabbed = _tabbedNames(comments[-1])
        if len(tabbed) == n and tabbed[0] == 'Time':
            names = tabbed
    values = names[1:]
    if len(set(values)) != len(values) and len(comments) > 1:
        labels = _splitTokens(comments[-2].lstrip('#'))[1:]
        if labels and _splitTokens(comments[-2].lstrip('#'))[0] != 'Time' and len(values) % len(labels) == 0:
            group = len(values) // len(labels)
            values = [f'{v}_{labels[i // group]}' for i, v in enumerate(values)]
    return ['Time'] + values


def _siblingHeader(path: Path, tokens: list[str]) -> list[str] | None:
    """FF-1117u: header lines for a file that has data but no header, borrowed from a sibling file of the
    same function object. v13 cloudInfo writes every cloud's header into the FIRST file
    (cloudInfo.C:52-58 uses ``file()``, not ``file(i)``), so with two clouds ``coalCloud.dat`` holds two
    header blocks and ``limestoneCloud.dat`` none. A sibling (same directory, same suffix, sorted) whose
    last header line resolves to the row's token count is used; None when there is none."""
    try:
        siblings = sorted(p for p in path.parent.iterdir()
                          if p != path and p.is_file() and p.suffix == path.suffix)
    except OSError:
        return None
    for sib in siblings:
        comments = []
        try:
            with open(sib, encoding='utf-8', errors='replace') as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    if not stripped.startswith('#'):
                        break
                    comments.append(stripped)
        except OSError:
            continue
        if not comments:
            continue
        try:
            names = _resolveHeader(comments, tokens, path.stem, str(path))
        except PostFileFormatError:
            continue
        if len(names) == len(tokens):
            return names
    return None


def isPerPatchTable(path) -> bool:
    """FF-1114e: True for a v13 per-patch table (header ``Time patch ...``). ``readPostFile`` folds such a file into
    ``<name>_<patch>`` columns per time; a one-shot report keeps its rows per patch (report_runner.readTableFile)."""
    last = None
    try:
        with open(_asPath(path), encoding='utf-8', errors='replace') as f:
            for line in f:
                stripped = line.strip()
                if not stripped:
                    continue
                if not stripped.startswith('#'):
                    break
                last = stripped
    except OSError:
        return False
    if last is None:
        return False
    names = _mergeUnits(_splitTokens(last.lstrip('#')))
    return len(names) > 2 and names[0] == 'Time' and names[1] == 'patch'


class _TextParser:
    """Incremental parser over complete lines of one file."""

    def __init__(self, path: Path):
        self.path = path
        self.comments = []          # header lines before the first data row (FF-1117u)
        self.layout = None
        self.lineNo = 0

    @property
    def lastComment(self):
        return self.comments[-1] if self.comments else None

    def feed(self, lines: list[str]) -> list[list[float]]:
        rows = []
        for line in lines:
            self.lineNo += 1
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith('#'):
                if self.layout is None:
                    self.comments.append(stripped)
                continue
            if self.layout is None:
                tokens = _splitTokens(stripped)
                if self.lastComment is None:
                    header = _siblingHeader(self.path, tokens)       # FF-1117u: v13 cloudInfo
                    if header is None:
                        raise PostFileFormatError(f'{self.path}:{self.lineNo}: data before any "# Time" header')
                else:
                    header = _resolveHeader(self.comments, tokens, self.path.stem, str(self.path))
                layoutType = _Layout
                if len(header) > 2 and header[1] == 'field':
                    layoutType = _KeyedLayout
                elif len(header) > 2 and header[1] == 'patch':      # FF-1114e
                    layoutType = _PatchLayout
                self.layout = layoutType(header, str(self.path))
            rows.extend(self.layout.rows(stripped, self.lineNo))
        return rows

    def finish(self, complete: bool = True) -> list[list[float]]:
        """Validate a header seen without any row; return rows a layout still
        holds (``_KeyedLayout``)."""
        if self.layout is None:
            if self.lastComment is not None:
                _headerNames(self.lastComment, self.path.stem, str(self.path))
            return []
        return self.layout.finish(complete)

    def frame(self, rows) -> pd.DataFrame:
        if self.layout is None:
            return _emptyFrame()
        return self.layout.frame(rows)


def _completeText(raw: bytes) -> tuple[str, int]:
    """(decoded complete lines, number of bytes they occupy)."""
    end = raw.rfind(b'\n') + 1
    return raw[:end].decode('utf-8', errors='replace'), end


def readPostFile(path) -> pd.DataFrame:
    """Read one OpenFOAM function-object output file. See the module docstring."""
    path = _asPath(path)
    raw = path.read_bytes()
    text, _ = _completeText(raw)
    parser = _TextParser(path)
    rows = parser.feed(text.splitlines())
    rows.extend(parser.finish())
    return parser.frame(rows)


def _timeOf(name: str):
    try:
        value = float(name)
    except ValueError:
        return None
    return value if np.isfinite(value) else None


def _splitRewrite(fileName: str) -> tuple[str, str]:
    p = Path(fileName)
    return p.stem if p.suffix else p.name, p.suffix


def outputSegments(functionDir, fileName: str) -> list[Path]:
    """Every segment file of one quantity, in precedence order."""
    functionDir = _asPath(functionDir)
    if not functionDir.is_dir():
        return []
    stem, suffix = _splitRewrite(fileName)
    dirs = sorted(((t, d) for d in functionDir.iterdir()
                   if d.is_dir() and (t := _timeOf(d.name)) is not None),
                  key=lambda x: x[0])
    segments = []
    for _, d in dirs:
        main = d / fileName
        if main.is_file():
            segments.append(main)
        rewrites = []
        for f in d.glob(f'{stem}_*{suffix}'):
            tail = f.name[len(stem) + 1:len(f.name) - len(suffix)] if suffix else f.name[len(stem) + 1:]
            t = _timeOf(tail)
            if t is not None and f.is_file():
                rewrites.append((t, f))
        segments.extend(f for _, f in sorted(rewrites, key=lambda x: x[0]))
    return segments


def combineSegments(frames: Iterable[pd.DataFrame]) -> pd.DataFrame:
    """Combine restart segments by rows; the later segment wins. See module docstring."""
    combined = None
    for df in frames:
        if df is None or df.empty:
            continue
        if combined is None:
            combined = df
            continue
        start = df.index[0]
        combined = pd.concat([combined[combined.index < start], df], axis=0, sort=False)
    if combined is None:
        return _emptyFrame()
    # within one segment a repeated time keeps its last row
    combined = combined[~combined.index.duplicated(keep='last')].sort_index(kind='stable')
    combined.index.name = 'Time'
    return combined


def readFunctionObjectOutput(functionDir, fileName: str) -> pd.DataFrame:
    return combineSegments(readPostFile(p) for p in outputSegments(functionDir, fileName))


def readOutputSeries(path) -> pd.DataFrame:
    """Whole restart history of the quantity ``path`` is a segment of."""
    path = _asPath(path)
    if _timeOf(path.parent.name) is None:
        return readPostFile(path)
    stem, suffix = _splitRewrite(path.name)
    fileName = path.name
    m = re.match(r'^(?P<base>.+)_(?P<t>[^_]+)$', stem)
    if m and _timeOf(m.group('t')) is not None:
        candidate = m.group('base') + suffix
        if any(path.parent.parent.glob(f'*/{candidate}')):
            fileName = candidate
    return readFunctionObjectOutput(path.parent.parent, fileName)


class PostFileReader(QObject):
    """Live (tailing) reader of one monitor's output. See module docstring."""

    def __init__(self, name, rname, functionName, fileName, extension=None):
        super().__init__()
        self._name = name
        self._path = FileSystem.postProcessingPath(rname) / functionName
        self._fileName = f'{fileName}{extension or ""}'
        self._files = {}            # path -> size seen by changedFiles()
        self._consumed = {}         # path -> bytes of complete lines parsed
        self._parsers = {}          # path -> _TextParser holding the header/layout
        self._currentFilePath = None
        self._currentFile = None

    def changedFiles(self):
        self._currentFilePath = None
        changedFiles = []
        for path in outputSegments(self._path, self._fileName):
            if self._updateFileInfo(path):
                self._currentFilePath = path
                changedFiles.append(path)
        return changedFiles

    def readDataFrame(self, path) -> pd.DataFrame:
        path = _asPath(path)
        raw = path.read_bytes()
        text, consumed = _completeText(raw)
        parser = _TextParser(path)
        rows = parser.feed(text.splitlines())
        rows.extend(parser.finish(complete=False))
        self._parsers[path] = parser
        self._consumed[path] = consumed
        return parser.frame(rows)

    def readTailDataFrame(self):
        if self._currentFile is None:
            return None
        path = self._currentFilePath
        self._currentFile.seek(self._consumed.get(path, 0))
        text, consumed = _completeText(self._currentFile.read())
        if not consumed:
            return None
        parser = self._parsers.setdefault(path, _TextParser(path))
        rows = parser.feed(text.splitlines())
        self._consumed[path] = self._consumed.get(path, 0) + consumed
        if not rows:
            return None
        return parser.frame(rows)

    def openMonitor(self):
        if self._currentFilePath:
            self._currentFile = open(self._currentFilePath, 'rb')

    def closeMonitor(self):
        if self._currentFile:
            self._currentFile.close()
            self._currentFile = None
            try:
                self._files[self._currentFilePath] = self._currentFilePath.stat().st_size
            except OSError:          # FF-0810: the file was deleted under the monitor (stopMonitor raised)
                self._files.pop(self._currentFilePath, None)
            self._currentFilePath = None

    def followNewSegment(self) -> bool:
        """FF-0810: a restart segment that appeared after the monitor attached becomes the followed file (the
        attached one is closed; the new one is read from its start). True when it switched."""
        if self._currentFile is None:
            return False
        new = [p for p in outputSegments(self._path, self._fileName)
               if p not in self._files and p != self._currentFilePath]
        if not new:
            return False
        self.closeMonitor()
        self._currentFilePath = new[-1]
        self._updateFileInfo(new[-1])
        self.openMonitor()
        return True

    def _updateFileInfo(self, path):
        size = path.stat().st_size
        if path not in self._files or size != self._files[path]:
            self._files[path] = size
            return True

        return False
