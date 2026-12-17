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

logger = logging.getLogger(__name__)

_CACHE: dict = {}


def wantsAllTimes(graphic) -> bool:
    return P.getStr(getattr(graphic, 'renderOptions', {}) or {}, 'colormap.range', '') == 'global'


def clearCache() -> None:
    _CACHE.clear()


def rangeParams(graphic) -> dict:
    """The ``range.alltimes`` params of ``graphic`` (plain data)."""
    from foamflow.base.constants import VectorComponent
    from foamflow.openfoam.solver_field import getSolverFieldName
    vector = graphic.field.type == FieldType.VECTOR
    component = None
    if vector:
        component = {VectorComponent.X: 0, VectorComponent.Y: 1,
                     VectorComponent.Z: 2}.get(graphic.fieldComponent, 'magnitude')
    return {'field': getSolverFieldName(graphic.field), 'vector': vector, 'component': component,
            'points': bool(graphic.useNodeValues)}


def meshRange(mesh, graphic) -> tuple[float, float]:
    """The graphic's field range on one mesh (NaN, NaN when absent).

    R11.14 A2.4 P3: the volume operation ``range.alltimes``
    (``foamflow.volume_ops.flow_ops``); ``mesh`` is a ``VolumeRef`` or a grid."""
    if mesh is None:
        return math.nan, math.nan
    from foamflow.volume_ops import flow_ops
    found = flow_ops.call('range.alltimes', rangeParams(graphic), mesh).value
    return found['min'], found['max']


async def _meshRangeAsync(mesh, graphic) -> tuple[float, float]:
    """A held time (VolumeRef): asked where the volume is; anything else: ``meshRange``."""
    from foamflow.volume_ops import flow_ops
    if not flow_ops.isVolumeRef(mesh):
        return meshRange(mesh, graphic)
    found = (await flow_ops.requestOn('range.alltimes', rangeParams(graphic), mesh)).value
    return found['min'], found['max']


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
    if getattr(readMesh, 'serverLoop', False):
        result = await _serverRange(readMesh.caseRoot, graphic, list(times))
        _CACHE[key] = result
        return result
    lo, hi = math.inf, -math.inf
    for t in times:
        try:
            mesh = await readMesh(t)
        except Exception:
            logger.debug('all-times range: t=%s unreadable', t, exc_info=True)
            continue
        try:
            a, b = await _meshRangeAsync(mesh, graphic)
        finally:
            if getattr(readMesh, 'holdsVolumes', False):
                from foamflow import volume_ops
                volume_ops.release(mesh)      # the written time held for this range only
        if math.isnan(a) or math.isnan(b):
            continue
        lo, hi = min(lo, a), max(hi, b)
    result = (lo, hi) if lo <= hi else None
    _CACHE[key] = result
    return result


async def _serverRange(caseRoot, graphic, times):
    """R11.14 A2 switch (FF-1116h): server mode, the loop over the written times
    runs in the data server: one held time gives the ref, one ``range.alltimes``
    request with ``times`` reads each time once there (no window read, no held
    read evicted) and answers the range."""
    from foamflow.volume_ops import client, flow_ops
    if not times:
        return None
    params = rangeParams(graphic)
    params['times'] = [float(t) for t in times]
    from foamflow.base.field import COORDINATE
    from foamflow.openfoam.solver_field import getSolverFieldName
    if graphic.field == COORDINATE:
        params['coordinates'] = getSolverFieldName(COORDINATE)
    ref = None
    for t in reversed(times):           # any readable time gives the ref
        try:
            ref = await flow_ops.holdTime(caseRoot, t)
            break
        except Exception:               # noqa: BLE001 - unreadable times are skipped, as before
            logger.debug('all-times range: t=%s unreadable', t, exc_info=True)
    if ref is None:
        return None
    try:
        try:
            found = (await client.request('range.alltimes', params, ref)).value
        except Exception as error:      # noqa: BLE001 - re-raised as the op raised it
            raise flow_ops._localError(error) from error
    finally:
        flow_ops.releaseTime(ref)
    lo, hi = found['min'], found['max']
    return None if math.isnan(lo) or math.isnan(hi) else (lo, hi)


def _caseSource(caseKey, times, readMesh):
    """R11.14 A2.4 P3: each written time is held by volume_ops
    (``flow_ops.holdTime``), its range asked with ``range.alltimes`` and the
    time released; no volume read or merge in the window."""
    from foamflow.services.results.result_files import case_root
    from foamflow.services.results.results_service import ResultsService
    from foamflow.volume_ops import flow_ops
    caseRoot = case_root()
    if times is None:
        times = ResultsService.instance().context(caseRoot).time_values()

    async def read(t):
        return await flow_ops.holdTime(caseRoot, t)
    read.holdsVolumes = True
    read.serverLoop = flow_ops._serverActive()      # FF-1116h: the loop runs in the data server
    read.caseRoot = caseRoot
    return caseKey or caseRoot, list(times), readMesh or read


def _resultsGeneration() -> int:
    """FA-A78-11: the results generation (bumped by fields_written / invalidate),
    so a field rewritten at an existing time recomputes the all-times range."""
    try:
        from foamflow.services.results.results_service import ResultsService
        return int(ResultsService.instance().generation)
    except Exception:
        return 0
