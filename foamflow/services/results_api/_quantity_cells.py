# -*- coding: utf-8 -*-
"""Volume reports over a saved cell selection, computed in Python.

A Volume report whose options hold ``over = 'selection'`` and
``selection = 'scaffold:<uuid>'`` is not run by a function object: the saved
selection (a ``derivedScaffold`` record with ``operation = 'cellSelection'``
whose ``params`` is ``cell_selection.encode(definition)``) is evaluated on
the mesh read at each time with the pure whole-cell evaluator
(``foamflow.base.selection.cell_selection_eval``), and the report rows are
computed from the selected cells.  Every other report goes to the wrapped
``_quantity.compute`` untouched.

Whole-cell semantics: a matching cell counts with its full VTK geometric
volume.

Rows: selected cells, scoped cells, selected volume [m³], scoped volume [m³],
fraction of scope [%]; for a field the volume-weighted average and the volume
integral, and the report type's own value when it is another one.  Report
types offered on a selection: volumeAverage, volumeIntegral, sum, average,
minimum, maximum, minimumMagnitude, maximumMagnitude.  Density-weighted types,
the coefficient of variation and the uniformity index are refused with a
reason.

States (as the evaluator gives them): ``empty`` gives count 0, volume 0,
fraction 0 (when the scope has volume), mean None, integral and sum 0;
``unavailable`` gives every quantity None and the reason.  An unknown value is
never 0.

``install()`` wraps ``_quantity.compute`` (and the volume planner, so that a
selection report validates without a function object, and the On text).  It
writes no file.
"""
from __future__ import annotations

import logging
import math
import uuid as _uuid
from dataclasses import dataclass, field as _dc_field
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from foamflow.base.selection import cell_selection as cs
from foamflow.base.selection import cell_selection_eval as cse
from foamflow.services.results_api import _quantity as qc

logger = logging.getLogger(__name__)

SELECTION = 'selection'                 # the third value of the Volume report's "over"
OPERATION = 'cellSelection'             # derivedScaffold.operation of a saved selection
TOKEN_PREFIX = 'scaffold:'
VOLUME_UNIT = 'm³'
FRACTION_UNIT = '%'

SUPPORTED_TYPES = ('volumeAverage', 'volumeIntegral', 'sum', 'average', 'minimum', 'maximum',
                   'minimumMagnitude', 'maximumMagnitude')
TYPE_TEXT = {
    'volumeAverage': 'Volume-weighted average',
    'volumeIntegral': 'Volume integral',
    'sum': 'Sum over cells',
    'average': 'Cell average',
    'minimum': 'Minimum',
    'maximum': 'Maximum',
    'minimumMagnitude': 'Minimum magnitude',
    'maximumMagnitude': 'Maximum magnitude',
}
_DENSITY = ('A density-weighted report needs the density of every cell and is not computed over a '
            'cell selection in this version; choose the volume-weighted average or the volume integral.')
REFUSED_TYPES = {
    'weightedSum': _DENSITY,
    'weightedAverage': _DENSITY,
    'weightedVolumeAverage': _DENSITY,
    'weightedVolumeIntegral': _DENSITY,
    'cov': ('The coefficient of variation is not computed over a cell selection in this version; '
            'choose the volume-weighted average, the minimum or the maximum.'),
    'uniformityIndex': ('The uniformity index is not computed over a cell selection in this version; '
                        'choose the volume-weighted average, the minimum or the maximum.'),
}
_COMPONENTS = {'': '', 'MAGNITUDE': 'magnitude', 'X': 'x', 'Y': 'y', 'Z': 'z'}


@dataclass(frozen=True)
class FieldChoice:
    """The field a selection report reduces: the cell array of the reader
    output, its component, the text shown and the name units are read for."""
    array: str
    component: str = ''                 # '' | 'magnitude' | 'x' | 'y' | 'z'
    text: str = ''
    unitName: str = ''                  # 'mag(U)', 'Ux', 'T' ... (fieldDimensions reads it)


@dataclass
class Measurement:
    """One time of a selection report (numbers in the field file's units)."""
    time: Optional[float]
    status: str                         # the selection's: 'ok' | 'empty' | 'unavailable'
    reason: str = ''
    selectedCount: Optional[int] = None
    scopedCount: Optional[int] = None
    selectedVolume: Optional[float] = None
    scopedVolume: Optional[float] = None
    fractionPercent: Optional[float] = None
    mean: Optional[float] = None
    integral: Optional[float] = None
    value: Optional[float] = None       # the report type's value
    fieldStatus: str = ''               # '' (no field) | 'ok' | 'empty' | 'unavailable'
    fieldReason: str = ''
    signature: str = ''
    notes: list = _dc_field(default_factory=list)

    @property
    def why(self) -> str:
        return self.reason or self.fieldReason


# ---------------------------------------------------------------------------
# options
# ---------------------------------------------------------------------------

def isSelectionReport(kind: str, options: dict) -> bool:
    return kind == 'volume' and str((options or {}).get('over') or '').strip() == SELECTION


def selectionId(options: dict) -> str:
    """The uuid of ``options['selection']`` (``scaffold:<uuid>``)."""
    token = str((options or {}).get('selection') or '').strip()
    if not token:
        raise qc.QuantityRefusal('Select the cell selection to report over.')
    if not token.startswith(TOKEN_PREFIX):
        raise qc.QuantityRefusal(f'The cell selection reference {token!r} is not "scaffold:<id>".')
    ident = token[len(TOKEN_PREFIX):].strip()
    try:
        return str(_uuid.UUID(ident))
    except ValueError:
        raise qc.QuantityRefusal(f'The cell selection reference {token!r} does not hold an id.') from None


def findRecord(ident: str):
    """The saved scaffold record ``ident`` (None when there is none)."""
    try:
        return qc._scaffold(ident)
    except Exception:                    # no case open, store unreadable
        logger.debug('cell selection %s: scaffold lookup failed', ident, exc_info=True)
        return None


def loadSelection(options: dict):
    """(name, uuid, CellSelectionDefinition) of the selection the options name."""
    ident = selectionId(options)
    record = findRecord(ident)
    if record is None:
        raise qc.QuantityRefusal('The selected cell selection no longer exists; select another.')
    if str(getattr(record, 'operation', '') or '') != OPERATION:
        raise qc.QuantityRefusal(f'{getattr(record, "name", ident)} is not a cell selection.')
    try:
        defn = cs.decode(str(getattr(record, 'params', '') or ''))
    except cs.DefinitionFormatError as e:
        raise qc.QuantityRefusal(f'{record.name}: {e}') from None
    problems = cs.validate(defn)
    if problems:
        raise qc.QuantityRefusal(f'{record.name}: ' + ' '.join(problems))
    return str(getattr(record, 'name', '') or ident), ident, defn


def reportType(options: dict) -> str:
    rt = str((options or {}).get('reportType') or 'volumeAverage').strip()
    if rt in SUPPORTED_TYPES:
        return rt
    if rt in REFUSED_TYPES:
        raise qc.QuantityRefusal(REFUSED_TYPES[rt])
    raise qc.QuantityRefusal(f'The report type {rt!r} is not offered over a cell selection; choose one of: '
                             + ', '.join(TYPE_TEXT[t].lower() for t in SUPPORTED_TYPES) + '.')


def resolveField(token: str) -> Optional[FieldChoice]:
    """The field of a report's ``field`` token (``category:codeName:component``);
    None when the report names no field (the selection rows only)."""
    token = str(token or '').strip()
    if not token:
        return None
    from foamflow.base.constants import FieldType, VectorComponent
    cat, code, comp = qc.splitToken(token)
    f = qc.findField(cat, code)
    if f is None:
        raise qc.QuantityRefusal(f'The field {code or token!r} is not available in this case.')
    try:
        from foamflow.base.field import isExpressionField
        if isExpressionField(f):
            raise qc.QuantityRefusal('An expression field is not reported over a cell selection in this version; '
                                     'choose a field the solver writes.')
    except ImportError:
        pass
    from foamflow.openfoam.solver_field import getSolverComponentName, getSolverFieldName
    name = getSolverFieldName(f)
    if f.type != FieldType.VECTOR:
        return FieldChoice(name, '', f.text, name)
    member = comp if comp in VectorComponent.__members__ else 'MAGNITUDE'
    component = _COMPONENTS.get(member, 'magnitude')
    return FieldChoice(name, component, f'{f.text} {dict(qc.COMPONENT_TEXT)[member]}',
                       getSolverComponentName(f, VectorComponent[member]))


def fieldDisplay(unitName: str, region: str, integral: bool = False):
    """(unit, factor) of a field value (``integral``: of its volume integral)
    as the other Volume reports show it (kinematic pressure in Pa ...)."""
    try:
        d = qc.valueDisplay(unitName, region, 'volumeIntegral' if integral else 'volumeAverage')
        return str(d.unit or ''), float(d.factor or 1.0)
    except Exception:                    # a unit problem never stops a report
        logger.debug('cell selection: unit of %s not resolved', unitName, exc_info=True)
        return '', 1.0


# ---------------------------------------------------------------------------
# one time
# ---------------------------------------------------------------------------

def typeValue(op: str, values: np.ndarray, volumes: np.ndarray) -> Optional[float]:
    """The report type's value over the selected cells (float64 values of the
    chosen component); None when it is undefined (no cell)."""
    values = np.asarray(values, dtype=np.float64)
    volumes = np.asarray(volumes, dtype=np.float64)
    if op == 'sum':
        return float(values.sum())
    if op == 'volumeIntegral':
        return float(np.sum(values * volumes))
    if not len(values):
        return None
    if op == 'volumeAverage':
        total = float(volumes.sum())
        return float(np.sum(values * volumes)) / total if total > 0.0 else None
    if op == 'average':
        return float(values.mean())
    if op == 'minimum':
        return float(values.min())
    if op == 'maximum':
        return float(values.max())
    if op == 'minimumMagnitude':
        return float(np.abs(values).min())
    if op == 'maximumMagnitude':
        return float(np.abs(values).max())
    raise ValueError(f'unknown report type {op!r}')


def measure(defn, block, *, field: Optional[FieldChoice] = None, op: str = 'volumeAverage', caseRoot=None,
            time: Optional[float] = None, previousSignature: Optional[str] = None,
            fieldResolver=None) -> Measurement:
    """Evaluate ``defn`` on the reader output ``block`` and reduce ``field``."""
    root = cse.regionRoot(block, defn.region) if block is not None else None
    internal = cse.internalMeshOf(root) if root is not None else None
    ev = cse.evaluate(defn, root, internal, caseRoot=caseRoot, fieldResolver=fieldResolver,
                      previousSignature=previousSignature)
    m = Measurement(time=time, status=ev.status, reason=ev.reason, signature=ev.meshSignature,
                    notes=list(ev.notes))
    if field is not None:
        m.fieldStatus = 'unavailable' if ev.status == 'unavailable' else ''
    if ev.status == 'unavailable':
        return m
    m.selectedCount, m.scopedCount = ev.selectedCount, ev.scopedCount
    m.selectedVolume, m.scopedVolume = ev.selectedVolume, ev.scopedVolume
    m.fractionPercent = None if ev.fraction is None else 100.0 * ev.fraction
    if field is None:
        return m
    red = cse.reduce(ev, internal, field.array, field.component)
    m.fieldStatus, m.fieldReason = red.status, red.reason
    if red.status == 'unavailable':
        return m
    m.mean, m.integral = red.mean, red.integral
    if op == 'volumeAverage':
        m.value = red.mean
    elif op == 'volumeIntegral':
        m.value = red.integral
    else:
        # the same array and point-data policy the reduction used
        values, why = cse._arrayValues(internal, field.array, defn.pointData)
        if values is not None:
            values, why = cse.componentValues(values, field.component, field.text or field.array)
        if values is None:                                   # reduce succeeded, so not expected
            m.fieldStatus, m.fieldReason, m.mean, m.integral = 'unavailable', why, None, None
            return m
        m.value = typeValue(op, np.asarray(values)[ev.cellIds], ev.volumes)
    return m


# ---------------------------------------------------------------------------
# the result table
# ---------------------------------------------------------------------------

def _label(text: str, unit: str) -> str:
    return f'{text} [{unit}]' if unit else text


def _scaled(v, factor):
    return v * factor if isinstance(v, float) and factor != 1.0 else v


@dataclass
class _Columns:
    field: Optional[FieldChoice]
    op: str
    unit: str = ''
    integralUnit: str = ''
    factor: float = 1.0

    def fieldRows(self):
        """[(header, unit, getter)] of the field quantities."""
        if self.field is None:
            return []
        text = self.field.text or self.field.array
        out = [(f'Volume-weighted average of {text}', self.unit, lambda m: _scaled(m.mean, self.factor)),
               (f'Volume integral of {text}', self.integralUnit, lambda m: _scaled(m.integral, self.factor))]
        if self.op not in ('volumeAverage', 'volumeIntegral'):
            out.append((f'{TYPE_TEXT[self.op]} of {text}', self.unit, lambda m: _scaled(m.value, self.factor)))
        return out


SELECTION_ROWS = (('Selected cells', '', 'selectedCount'), ('Scoped cells', '', 'scopedCount'),
                  ('Selected volume', VOLUME_UNIT, 'selectedVolume'), ('Scoped volume', VOLUME_UNIT, 'scopedVolume'),
                  ('Fraction of scope', FRACTION_UNIT, 'fractionPercent'))


def buildResult(name: str, defn, measurements: list, columns: _Columns, *, overTime: bool) -> 'qc.QuantityResult':
    last = measurements[-1]
    rows = [[_label(h, u), getattr(last, attr)] for h, u, attr in SELECTION_ROWS]
    for h, u, get in columns.fieldRows():
        rows.append([_label(h, u), get(last)])
    notes = list(last.notes)
    if last.status == 'unavailable':
        notes.insert(0, f'Unavailable at t = {qc.fmt(last.time)}: {last.reason}')
    elif last.fieldStatus == 'unavailable':
        notes.insert(0, f'{columns.field.text or columns.field.array} is unavailable at t = {qc.fmt(last.time)}: '
                        f'{last.fieldReason}')
    elif last.status == 'empty':
        notes.insert(0, 'No cell matches the selection at this time: the counts and volumes are 0 and the '
                        'averages are undefined.')
    if columns.factor != 1.0 and columns.field is not None:
        notes.append(f'{columns.field.text}: shown in {columns.unit} (stored value × {qc.fmt(columns.factor, 6)}).')
    res = qc.QuantityResult('volume', ['Quantity', 'Value'], ['', ''], rows, time=last.time, notes=notes)
    res.summary = f'{name}: {cs.describe(defn)} (whole cells: a matching cell counts with its full volume)'
    res.lastValue = _lastValue(last, columns)
    res.cellSelection = {'name': name, 'definition': cs.encode(defn), 'text': cs.describe(defn),
                         'status': last.status, 'reason': last.why, 'meshSignature': last.signature}
    res.computedOverTime = bool(overTime)
    if overTime or len(measurements) > 1:
        res.seriesHeaders = ['Time', 'Status', 'Reason'] + [h for h, _u, _a in SELECTION_ROWS]
        res.seriesUnits = ['s', '', ''] + [u for _h, u, _a in SELECTION_ROWS]
        extra = columns.fieldRows()
        res.seriesHeaders += [h for h, _u, _g in extra]
        res.seriesUnits += [u for _h, u, _g in extra]
        for m in measurements:
            status = 'unavailable' if m.status == 'unavailable' or m.fieldStatus == 'unavailable' else m.status
            res.series.append([m.time, status, m.why] + [getattr(m, a) for _h, _u, a in SELECTION_ROWS]
                              + [g(m) for _h, _u, g in extra])
        bad = [m for m in measurements if m.status == 'unavailable' or m.fieldStatus == 'unavailable']
        if bad:
            res.notes.append(f'{len(bad)} of {len(measurements)} times are unavailable (empty cells in the series).')
        res.cellSelectionSeries = [(m.time, m.status, m.why) for m in measurements]
    return res


def _lastValue(m: Measurement, columns: _Columns) -> str:
    if columns.field is None:
        if m.status == 'unavailable':
            return 'V = unavailable'
        return f'V = {qc.fmt(m.selectedVolume)} {VOLUME_UNIT} ({qc.fmt(m.fractionPercent, 4)} %)' \
            if m.fractionPercent is not None else f'V = {qc.fmt(m.selectedVolume)} {VOLUME_UNIT}'
    text = columns.field.text or columns.field.array
    if columns.op != 'volumeAverage':
        text = f'{TYPE_TEXT[columns.op]} of {text}'
    if m.status == 'unavailable' or m.fieldStatus == 'unavailable':
        return f'{text} = unavailable'
    value = _scaled(m.value, columns.factor)
    if value is None:
        return f'{text} = undefined (no cell selected)'
    unit = columns.integralUnit if columns.op == 'volumeIntegral' else columns.unit
    return f'{text} = {qc.fmt(value)}' + (f' {unit}' if unit else '')


# ---------------------------------------------------------------------------
# compute
# ---------------------------------------------------------------------------

PREVIEW = 'Computed in FoamFlow from the saved cell selection (whole cells); no function object is run.'


async def defaultRead(caseRoot, timeValue, region=None):
    """The volume at ``timeValue``: a ``VolumeRef`` held by ``volume_ops`` (the
    shared time cache reads it; FF-1115z, R11.14 A2.4 P5).  An injected ``read``
    may return a reader block instead: it is held for the one measurement."""
    from foamflow.volume_ops._case_volume import volumeAt
    return await volumeAt(Path(caseRoot), timeValue, region or None)


async def measureOn(volume, defn, *, field: Optional[FieldChoice] = None, op: str = 'volumeAverage', caseRoot=None,
                    time: Optional[float] = None, previousSignature: Optional[str] = None,
                    fieldResolver=None) -> Measurement:
    """``measure`` run where ``volume`` (a ``VolumeRef`` or a reader block) is
    held: the ``selection.quantity`` request."""
    from foamflow.volume_ops import request
    from foamflow.volume_ops._case_volume import volumeOf
    from foamflow.volume_ops.number_ops import selectionParams
    params = selectionParams(defn, resolver=fieldResolver, caseRoot=caseRoot, previousSignature=previousSignature,
                             time=time, op=op,
                             field=None if field is None else [field.array, field.component, field.text,
                                                               field.unitName])
    async with volumeOf(volume, str(caseRoot or ''), '' if time is None else str(time)) as ref:
        res = await request('selection.quantity', params, ref)
    return Measurement(**res.value['measurement'])


def _writtenTimes(caseRoot) -> list:
    fn = getattr(qc, 'writtenTimes', None)
    if fn is not None:
        return list(fn(caseRoot))
    from foamflow.services.results_api._quantity_p4 import writtenTimes
    return list(writtenTimes(caseRoot))


def selectedTimes(options: dict, caseRoot, *, overTime: bool = False) -> list:
    """The written time names the report covers: every one over time, the
    report's time selection (latest, one time, a range), else the latest."""
    written = _writtenTimes(caseRoot)
    if not written:
        raise qc.QuantityRefusal('No results are written in this case yet.')
    if overTime:
        return written
    pick = getattr(qc, 'selectedTimes', None)
    chosen = pick('volume', options, written) if pick is not None else None
    return list(chosen) if chosen else [written[-1]]


def _float(t) -> Optional[float]:
    try:
        return float(t)
    except (TypeError, ValueError):
        return None


async def computeSelection(options: dict, *, overTime: bool = False, times=None, read: Optional[Callable] = None,
                           caseRoot=None, fieldResolver=None) -> 'qc.QuantityResult':
    """The Volume report ``options`` over its cell selection.

    ``times``: the time names to evaluate (default: from the options and
    ``overTime``); ``read``: ``async read(caseRoot, time, region)`` returning
    the reader output (default: the shared time cache)."""
    name, _ident, defn = loadSelection(options)
    op = reportType(options)
    fieldChoice = resolveField(options.get('field') or qc.tokenFromOptions(options))
    root = caseRoot if caseRoot is not None else qc.caseRoot()
    if root is None:
        raise qc.QuantityRefusal('Open a case first.')
    names = list(times) if times is not None else selectedTimes(options, root, overTime=overTime)
    if not names:
        raise qc.QuantityRefusal('No time to report at.')
    read = read or defaultRead
    columns = _Columns(fieldChoice, op)
    if fieldChoice is not None:
        columns.unit, columns.factor = fieldDisplay(fieldChoice.unitName or fieldChoice.array, defn.region)
        integralUnit, _f = fieldDisplay(fieldChoice.unitName or fieldChoice.array, defn.region, integral=True)
        columns.integralUnit = integralUnit or (f'{columns.unit}·{VOLUME_UNIT}' if columns.unit else VOLUME_UNIT)
    measurements, previous = [], None
    for t in names:
        tv = _float(t)
        try:
            block = await read(root, t, defn.region or None)
        except Exception as e:                       # the time cannot be read: unavailable, never 0
            logger.debug('cell selection: reading t=%s failed', t, exc_info=True)
            measurements.append(Measurement(time=tv, status='unavailable', reason=f'time {t} could not be read: {e}',
                                            fieldStatus='unavailable' if fieldChoice is not None else ''))
            continue
        m = await measureOn(block, defn, field=fieldChoice, op=op, caseRoot=root, time=tv,
                            previousSignature=previous, fieldResolver=fieldResolver)
        if m.signature:
            previous = m.signature
        measurements.append(m)
    res = buildResult(name, defn, measurements, columns, overTime=overTime or len(names) > 1)
    res.preview = PREVIEW
    if len(names) > 1:
        res.notes.insert(0, f'Range t = {names[0]} … {names[-1]}: {len(names)} written times.')
    unit = str(options.get('displayUnit') or '').strip()
    convert = getattr(qc, 'convertResult', None)
    if unit and convert is not None:
        cells = getattr(res, 'cellSelection', None)
        series = getattr(res, 'cellSelectionSeries', None)
        res = convert(res, unit)
        res.cellSelection = cells
        if series is not None:
            res.cellSelectionSeries = series
    return res


def planSelection(options: dict) -> 'qc.Plan':
    """Check a selection report as the planners check theirs (refusals with the
    reason) and give a Plan with no function object.  ``computeInPython(time,
    overTime)`` on the plan runs it (time: 'latest', a written time name, or
    None with ``overTime``)."""
    loadSelection(options)
    reportType(options)
    resolveField(options.get('field') or qc.tokenFromOptions(options))

    def extract(_outputs, overTime=False):
        raise qc.QuantityRefusal('A report over a cell selection is computed in Python, not from '
                                 'function-object output.')
    planned = qc.Plan({}, [], extract, preview=PREVIEW)

    async def computeInPython(time='latest', overTime=False):
        if overTime or time is None:
            return await computeSelection(options, overTime=True)
        if time == 'latest':
            return await computeSelection(options)
        return await computeSelection(options, times=[str(time)])
    planned.computeInPython = computeInPython
    return planned


# ---------------------------------------------------------------------------
# choices and the On text
# ---------------------------------------------------------------------------

def cellSelectionItems() -> list:
    """[(``scaffold:<uuid>``, name)] of the saved cell selections."""
    try:
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        return [(f'{TOKEN_PREFIX}{s.uuid}', s.name) for s in ScaffoldsDB().getScaffolds().values()
                if str(getattr(s, 'operation', '') or '') == OPERATION]
    except Exception:
        logger.debug('cell selections unavailable', exc_info=True)
        return []


def selectionOnText(options: dict) -> str:
    try:
        record = findRecord(selectionId(options))
    except qc.QuantityRefusal:
        return '—'
    if record is None:
        return '(deleted cell selection)'
    return f'cell selection {record.name}'


# ---------------------------------------------------------------------------
# installation
# ---------------------------------------------------------------------------
_MARK = '__cellSelectionWrapper__'


def install():
    """Wrap ``_quantity.compute``, the volume planner and ``onText`` so a Volume
    report over a cell selection is handled here.  Each wrapper keeps the
    function it wraps in its closure; installing twice wraps once."""
    baseCompute = qc.compute
    if not getattr(baseCompute, _MARK, False):
        async def compute(kind: str, options: dict, *, overTime: bool = False):
            if isSelectionReport(kind, options):
                return await computeSelection(options, overTime=overTime)
            return await baseCompute(kind, options, overTime=overTime)
        setattr(compute, _MARK, True)
        compute.__wrapped__ = baseCompute
        qc.compute = compute

    basePlan = qc.PLANNERS['volume']
    if not getattr(basePlan, _MARK, False):
        def planVolume(options: dict):
            if isSelectionReport('volume', options):
                return planSelection(options)
            return basePlan(options)
        setattr(planVolume, _MARK, True)
        planVolume.__wrapped__ = basePlan
        qc.PLANNERS['volume'] = planVolume
        qc.planVolume = planVolume

    baseOnText = qc.onText
    if not getattr(baseOnText, _MARK, False):
        def onText(kind: str, options: dict) -> str:
            if isSelectionReport(kind, options):
                return selectionOnText(options)
            return baseOnText(kind, options)
        setattr(onText, _MARK, True)
        onText.__wrapped__ = baseOnText
        qc.onText = onText

    qc.cellSelectionItems = cellSelectionItems
    qc.isCellSelectionReport = isSelectionReport
    qc.computeCellSelection = computeSelection
