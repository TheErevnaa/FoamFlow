# -*- coding: utf-8 -*-
"""Evaluate one cell selection at several times (design section 5).

``evaluate_series(defn, times, *, read=readTime, fields=())`` reads each time
with ``read(caseRoot, time, region)`` (injectable), evaluates the selection on
that time's mesh (cell ids are resolved again at every time; a changed mesh
signature adds a note) and reduces the requested fields over the selected
cells.  A time that cannot be read, a missing field or NaN among the selected
cells makes that time ``unavailable`` with a reason, never 0; the series goes
on with the next time.

Whole-cell semantics: a selected cell counts with its full volume.  Writes no
file and no CoreDB.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from foamflow.base.render.time_cache import readTime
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


async def _inVtk(fn):
    from foamflow_core import vtk_threads
    if vtk_threads.vtkThreadLock is None:
        return fn()
    return await vtk_threads.vtk_run_in_thread(fn)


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


async def evaluate_series(defn: CellSelectionDefinition, times, *, read: Callable = readTime, fields=(),
                          caseRoot=None, fieldResolver=None, progress: Optional[Callable] = None) -> list:
    """``[SeriesPoint]``, one per time in ``times`` (in the given order).

    ``read(caseRoot, time, region)`` returns the reader output of that time
    (``region`` is None for a selection without a region name).  A read that
    raises makes that time unavailable with the error as the reason.
    ``progress(fraction)`` is called after each time."""
    fields = tuple(asSeriesField(f) for f in fields)
    times = list(times)
    out = []
    previous = None
    for i, t in enumerate(times):
        try:
            mBlock = await read(caseRoot, t, defn.region or None)
        except Exception as e:      # noqa: BLE001 - one unreadable time is that time's reason
            evaluation = _unavailableEvaluation(defn, f'time {t} could not be read: {e}')
            reductions = tuple(FieldReduction(None, None, f.unit, 'unavailable', evaluation.reason,
                                              f'{f.unit}·m3' if f.unit else 'm3') for f in fields)
            out.append(SeriesPoint(t, evaluation, reductions, None))
        else:
            point = await _inVtk(lambda: evaluateBlock(defn, mBlock, caseRoot=caseRoot,
                                                       fieldResolver=fieldResolver,
                                                       previousSignature=previous, fields=fields))
            point.time = t
            if point.evaluation.meshSignature:
                previous = point.evaluation.meshSignature
            out.append(point)
        if progress is not None:
            progress((i + 1) / len(times))
    return out
