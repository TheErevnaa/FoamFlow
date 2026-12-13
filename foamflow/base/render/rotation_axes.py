# -*- coding: utf-8 -*-
"""One axis arrow per rotating part of a .foammesh hand-off, for the 3D view (HO3 wave 4 lane W4B).

Display only: the arrow shows each rotating part's centre and axis (base/boundary/handoff_setup.py
rotatingParts, the same list the Cell Zone Conditions page offers), so the person can see which way the
axis points before choosing MRF or sliding mesh and a speed. Nothing is filled or switched on.

The arrow runs through the part's centre along its axis (right-hand rule: positive speed turns
anticlockwise looking against the arrow). Its length is the part's diameter, else the diagonal of the
zone's measured box, else 1 (model units).
"""
from __future__ import annotations

import logging
import math
from typing import List, Optional

logger = logging.getLogger(__name__)

DEFAULT_LENGTH = 1.0


def _floats(values) -> Optional[List[float]]:
    try:
        out = [float(v) for v in values]
    except (TypeError, ValueError):
        return None
    return out if len(out) == 3 and all(math.isfinite(v) for v in out) else None


def _boxDiagonal(part: dict, caseRoot=None) -> Optional[float]:
    from foamflow.base.boundary import handoff_offers
    try:
        for box in handoff_offers.box_offers(part.get('region', ''), caseRoot):
            if box['kind'] != 'region' and box['name'] == part.get('zone'):
                lo, hi = _floats(box['min']), _floats(box['max'])
                if lo and hi:
                    d = math.sqrt(sum((b - a) ** 2 for a, b in zip(lo, hi)))
                    return d if d > 0.0 else None
    except Exception:  # noqa: BLE001 - no box: the next length
        logger.debug('zone box not readable', exc_info=True)
    return None


def arrowLength(part: dict, caseRoot=None) -> float:
    for value in (part.get('diameter'), part.get('zoneRadius') and 2.0 * part['zoneRadius']):
        try:
            if value and float(value) > 0.0:
                return float(value)
        except (TypeError, ValueError):
            continue
    return _boxDiagonal(part, caseRoot) or DEFAULT_LENGTH


def axisArrows(parts: List[dict], caseRoot=None) -> List[dict]:
    """``[{label, start, direction, length}]``: one per part with a readable centre and axis."""
    out = []
    for p in parts or []:
        origin, axis = _floats(p.get('origin') or ()), _floats(p.get('axis') or ())
        if origin is None or axis is None:
            continue
        norm = math.sqrt(sum(c * c for c in axis))
        if norm <= 0.0:
            continue
        axis = [c / norm for c in axis]
        length = arrowLength(p, caseRoot)
        start = [o - 0.5 * length * a for o, a in zip(origin, axis)]
        out.append({'label': p.get('label') or p.get('name'), 'start': start, 'direction': axis, 'length': length})
    return out


def axisPolyData(arrows: List[dict]):
    """The arrows as one vtkPolyData, or None with none."""
    if not arrows:
        return None
    import numpy as np
    from vtkmodules.vtkFiltersCore import vtkAppendPolyData
    from foamflow.base.render.injectors import _arrows
    append = vtkAppendPolyData()
    for a in arrows:
        append.AddInputData(_arrows(np.array([a['start']], dtype=float), np.array([a['direction']], dtype=float),
                                    a['length']))
    append.Update()
    return append.GetOutput()


def axisActor(caseRoot=None):
    """A vtkActor of the open case's rotating-part axes, or None (no .foammesh set-up, no parts)."""
    from foamflow.base.boundary import handoff_setup
    data = axisPolyData(axisArrows(handoff_setup.rotatingParts(caseRoot), caseRoot))
    if data is None:
        return None
    from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
    mapper = vtkPolyDataMapper()
    mapper.SetInputData(data)
    actor = vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(0.85, 0.35, 0.1)
    actor.PickableOff()
    return actor
