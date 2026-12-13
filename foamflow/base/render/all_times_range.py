#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Colour range "Automatic · all times" (WP-C follow-up, mockup COLSPEC Range).

``graphic.renderOptions['colormap.range'] == 'global'`` makes the graphic's
colour range the field's min / max over EVERY time directory of the case
(the internal mesh at each time), instead of the current time only.

The range is computed once per (case, field, component, node/cell values,
time list) and cached; a new time directory changes the time list and so
recomputes.  ``DisplayControl._applyAllTimesRange`` applies it to the
graphic (``rangeMin`` / ``rangeMax``) and to its vtkLookupTable.

Moved here from ``view/results/graphics/all_times_range.py`` (Wave 4 GFX,
S-MOVE; the old module re-exports it) for ``results().graphics.value_range``.
"""
from __future__ import annotations

import logging
import math

from foamflow.base.constants import FieldType
from foamflow.base.graphic import props_xml as P
from foamflow.core_utils.util import getScalarRange, getVectorRange

logger = logging.getLogger(__name__)

_CACHE: dict = {}


def wantsAllTimes(graphic) -> bool:
    return P.getStr(getattr(graphic, 'renderOptions', {}) or {}, 'colormap.range', '') == 'global'


def clearCache() -> None:
    _CACHE.clear()


def meshRange(mesh, graphic) -> tuple[float, float]:
    """The graphic's field range on one mesh (NaN, NaN when absent)."""
    if mesh is None:
        return math.nan, math.nan
    useNode = bool(graphic.useNodeValues)
    if graphic.field.type == FieldType.VECTOR:
        rng = getVectorRange(mesh, graphic.field, graphic.fieldComponent, useNode)
    else:
        rng = getScalarRange(mesh, graphic.field, useNode)
    return (rng[0], rng[1]) if rng is not None else (math.nan, math.nan)


def cacheKey(caseKey, graphic, times) -> tuple:
    from foamflow.openfoam.solver_field import getSolverFieldName
    component = getattr(getattr(graphic, 'fieldComponent', None), 'value',
                        getattr(graphic, 'fieldComponent', None))
    return (str(caseKey), getSolverFieldName(graphic.field), str(component),
            bool(graphic.useNodeValues), tuple(str(t) for t in times))


async def allTimesRange(graphic, times=None, readMesh=None, caseKey=None):
    """(min, max) of the graphic's field over ``times``; None when no time
    has the field.  ``readMesh(t)`` (async) returns the internal mesh at t;
    the defaults read the open case through the results time cache."""
    if times is None or readMesh is None or caseKey is None:
        caseKey, times, readMesh = _caseSource(caseKey, times, readMesh)
    key = cacheKey(caseKey, graphic, times) + (_resultsGeneration(),)   # FA-A78-11
    if key in _CACHE:
        return _CACHE[key]
    lo, hi = math.inf, -math.inf
    for t in times:
        try:
            mesh = await readMesh(t)
        except Exception:
            logger.debug('all-times range: t=%s unreadable', t, exc_info=True)
            continue
        a, b = meshRange(mesh, graphic)
        if math.isnan(a) or math.isnan(b):
            continue
        lo, hi = min(lo, a), max(hi, b)
    result = (lo, hi) if lo <= hi else None
    _CACHE[key] = result
    return result


def _caseSource(caseKey, times, readMesh):
    from foamflow.base.render.time_cache import readTime
    from foamflow.services.results.result_files import case_root
    from foamflow.services.results.results_service import ResultsService
    from foamflow_core.openfoam.polymesh import collectInternalMesh
    caseRoot = case_root()
    if times is None:
        times = ResultsService.instance().context(caseRoot).time_values()

    async def read(t):
        block = await readTime(caseRoot, t)
        return await collectInternalMesh(block)
    return caseKey or caseRoot, list(times), readMesh or read


def _resultsGeneration() -> int:
    """FA-A78-11: the results generation (bumped by fields_written / invalidate),
    so a field rewritten at an existing time recomputes the all-times range."""
    try:
        from foamflow.services.results.results_service import ResultsService
        return int(ResultsService.instance().generation)
    except Exception:
        return 0
