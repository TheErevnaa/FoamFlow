# -*- coding: utf-8 -*-
"""Evaluate one cell selection at several times (design section 5).

``evaluate_series(defn, times, *, read=None, fields=())`` gets each time's
volume with ``read(caseRoot, time, region)`` (injectable; default: the volume
``volume_ops`` holds for that time, ``_case_volume.volumeAt``), evaluates the selection on
that time's mesh (cell ids are resolved again at every time; a changed mesh
signature adds a note) and reduces the requested fields over the selected
cells.  A time that cannot be read, a missing field or NaN among the selected
cells makes that time ``unavailable`` with a reason, never 0; the series goes
on with the next time.

Whole-cell semantics: a selected cell counts with its full volume.  Writes no
file and no CoreDB.

R11.14 A2.4 P5 (FF-1115z): each time is evaluated by the ``selection.eval``
request where the volume is held; ``read`` may return a ``VolumeRef`` or a
reader block (held for that one request).  ``evaluateBlock`` is what the
request runs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from foamflow.base.selection.cell_selection import CellSelectionDefinition
from foamflow.base.selection.cell_selection_eval import (FieldReduction, SelectionEvaluation, evaluate,
                                                         internalMeshOf, reduce, regionRoot)


@dataclass(frozen=True)
class SeriesField:
    """One field to reduce over the selection.

    ``field``: the cell array name in the mesh; for an expression output give
    ``expressionId`` instead (resolved at each time through the resolver).
    ``unit``: the unit of the field file's values (the mean's unit)."""
    field: str = ''
    component: str = ''
    unit: str = ''
    expressionId: str = ''
    label: str = ''

    def text(self) -> str:
        if self.label:
            return self.label
        name = self.field or f'expression {self.expressionId}'
        if self.component == 'magnitude':
            return f'|{name}|'
        return f'{name}.{self.component}' if self.component else name


@dataclass
class SeriesPoint:
    """The selection at one time: the evaluation and one reduction per field."""
    time: object
    evaluation: SelectionEvaluation
    reductions: tuple = ()
    internal: object = field(default=None, repr=False)   # the mesh it was evaluated on (exports)


def asSeriesField(f) -> SeriesField:
    if isinstance(f, SeriesField):
        return f
    if isinstance(f, str):
        return SeriesField(field=f)
    if isinstance(f, (tuple, list)) and 1 <= len(f) <= 3:
        return SeriesField(*[str(x) for x in f])
    raise TypeError(f'not a field to reduce: {f!r}')


def _unavailableEvaluation(defn, reason) -> SelectionEvaluation:
    from foamflow.base.selection.cell_selection import describe
    from foamflow.base.selection.cell_selection_eval import BASE_UNITS
    return SelectionEvaluation(status='unavailable', reason=reason, units=dict(BASE_UNITS), definition=defn,
                               text=describe(defn))


def _reduceOne(evaluation, internal, f: SeriesField, defn, fieldResolver) -> FieldReduction:
    integralUnit = f'{f.unit}·m3' if f.unit else 'm3'
    name = f.field
    if f.expressionId:
        if fieldResolver is None:
            return FieldReduction(None, None, f.unit, 'unavailable',
                                  f'expression "{f.expressionId}" cannot be resolved here (no expression resolver)',
                                  integralUnit)
        name, why = fieldResolver(f.expressionId)
        if not name:
            return FieldReduction(None, None, f.unit, 'unavailable',
                                  why or f'expression "{f.expressionId}" has no output at this time', integralUnit)
    return reduce(evaluation, internal, name, f.component, unit=f.unit, pointData=defn.pointData)


def evaluateBlock(defn: CellSelectionDefinition, mBlock, *, caseRoot=None, fieldResolver=None,
                  previousSignature: Optional[str] = None, fields=()) -> SeriesPoint:
    """One time: evaluate on ``mBlock`` (a reader output) and reduce ``fields``."""
    fields = tuple(asSeriesField(f) for f in fields)
    root = regionRoot(mBlock, defn.region) if mBlock is not None else None
    internal = internalMeshOf(root) if root is not None else None
    evaluation = evaluate(defn, root, internal, caseRoot=caseRoot, fieldResolver=fieldResolver,
                          previousSignature=previousSignature)
    reductions = tuple(_reduceOne(evaluation, internal, f, defn, fieldResolver) for f in fields)
    return SeriesPoint(None, evaluation, reductions, internal)


async def defaultRead(caseRoot, timeValue, region=None):
    """The ``VolumeRef`` of ``timeValue`` (``volume_ops`` holds it; the time cache reads it)."""
    from pathlib import Path
    from foamflow.volume_ops._case_volume import volumeAt
    return await volumeAt(Path(caseRoot), timeValue, region or None)


def _evaluationOf(numbers: dict, defn) -> SelectionEvaluation:
    import numpy as np
    data = dict(numbers)
    ids = data.pop('cellIds', None)
    volumes = data.pop('volumes', None)
    ev = SelectionEvaluation(**data, definition=defn)
    if ids is not None:
        ev.cellIds = np.asarray(ids, dtype=np.int64)
    if volumes is not None:
        ev.volumes = np.asarray(volumes, dtype=np.float64)
    return ev


async def evaluateOn(volume, defn: CellSelectionDefinition, *, caseRoot=None, fieldResolver=None,
                     previousSignature: Optional[str] = None, fields=(), includeIds: bool = False,
                     time='') -> SeriesPoint:
    """One time: the ``selection.eval`` request on ``volume`` (a ``VolumeRef`` or a reader block).
    ``SeriesPoint.internal`` stays None (the mesh is where the volume is held)."""
    from foamflow.volume_ops import request
    from foamflow.volume_ops._case_volume import volumeOf
    from foamflow.volume_ops.number_ops import selectionParams
    fields = tuple(asSeriesField(f) for f in fields)
    params = selectionParams(defn, resolver=fieldResolver, caseRoot=caseRoot, previousSignature=previousSignature,
                             extraIds=[f.expressionId for f in fields],
                             fields=[[f.field, f.component, f.unit, f.expressionId, f.label] for f in fields],
                             includeIds=bool(includeIds))
    async with volumeOf(volume, str(caseRoot or ''), str(time)) as ref:
        res = await request('selection.eval', params, ref)
    reductions = tuple(FieldReduction(**r) for r in res.value['reductions'])
    return SeriesPoint(None, _evaluationOf(res.value['evaluation'], defn), reductions, None)


async def evaluate_series(defn: CellSelectionDefinition, times, *, read: Optional[Callable] = None, fields=(),
                          caseRoot=None, fieldResolver=None, progress: Optional[Callable] = None,
                          includeIds: bool = False) -> list:
    """``[SeriesPoint]``, one per time in ``times`` (in the given order).

    ``read(caseRoot, time, region)`` returns the volume of that time, a
    ``VolumeRef`` or a reader output (``region`` is None for a selection
    without a region name).  A read that raises makes that time unavailable
    with the error as the reason.  ``progress(fraction)`` is called after each
    time.  ``includeIds``: the evaluations carry the selected cell ids."""
    fields = tuple(asSeriesField(f) for f in fields)
    times = list(times)
    if read is None and len(times) > 1 and _serverSeries():
        out = await _seriesOnServer(defn, times, fields, caseRoot, fieldResolver, progress, includeIds)
        if out is not None:
            return out
    read = read or defaultRead
    out = []
    previous = None
    for i, t in enumerate(times):
        try:
            volume = await read(caseRoot, t, defn.region or None)
        except Exception as e:      # noqa: BLE001 - one unreadable time is that time's reason
            evaluation = _unavailableEvaluation(defn, f'time {t} could not be read: {e}')
            reductions = tuple(FieldReduction(None, None, f.unit, 'unavailable', evaluation.reason,
                                              f'{f.unit}·m3' if f.unit else 'm3') for f in fields)
            out.append(SeriesPoint(t, evaluation, reductions, None))
        else:
            point = await evaluateOn(volume, defn, caseRoot=caseRoot, fieldResolver=fieldResolver,
                                     previousSignature=previous, fields=fields, includeIds=includeIds,
                                     time=t if isinstance(t, (str, int, float)) else '')
            point.time = t
            if point.evaluation.meshSignature:
                previous = point.evaluation.meshSignature
            out.append(point)
        if progress is not None:
            progress((i + 1) / len(times))
    return out


# R11.14 A2 switch (FF-1116l): in server mode the whole series is ONE request
# (``selection.series``): the data server reads each time itself (its warm
# reader, nothing kept), evaluates, sends progress after each time and stops at
# a soft cancel between times.  Local mode keeps the per-time loop above.
def _serverSeries() -> bool:
    """New case-time volumes go to the data server (``client.serverActive``)."""
    from foamflow.volume_ops import client
    return bool(client.serverActive())


async def _seriesOnServer(defn, times, fields, caseRoot, fieldResolver, progress, includeIds):
    """``evaluate_series`` as one ``selection.series`` request on the first
    time's volume; None when that first volume cannot be held (the per-time
    loop then gives each time its own reason)."""
    from foamflow.volume_ops import client, request
    from foamflow.volume_ops.number_ops import selectionParams
    try:
        ref = await defaultRead(caseRoot, times[0], defn.region or None)
    except Exception:       # noqa: BLE001 - the loop reports it per time
        return None
    if not client.isRemote(ref):        # routing is per ref: a volume held here runs the loop
        return None
    params = selectionParams(defn, resolver=fieldResolver, caseRoot=caseRoot,
                             extraIds=[f.expressionId for f in fields],
                             fields=[[f.field, f.component, f.unit, f.expressionId, f.label] for f in fields],
                             includeIds=bool(includeIds), times=[str(t) for t in times])
    res = await request('selection.series', params, ref,
                        progress=(lambda fraction, _text='': progress(fraction)) if progress is not None else None)
    out = []
    for t, answer in zip(times, res.value['points']):
        if 'error' in answer:
            evaluation = _unavailableEvaluation(defn, answer['error'])
            reductions = tuple(FieldReduction(None, None, f.unit, 'unavailable', evaluation.reason,
                                              f'{f.unit}·m3' if f.unit else 'm3') for f in fields)
        else:
            evaluation = _evaluationOf(answer['evaluation'], defn)
            reductions = tuple(FieldReduction(**r) for r in answer['reductions'])
        out.append(SeriesPoint(t, evaluation, reductions, None))
    return out
