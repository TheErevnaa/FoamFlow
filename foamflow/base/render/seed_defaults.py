# -*- coding: utf-8 -*-
"""Default pathline seeds from the model bounds (GH R4S, S-P5).

A new pathlines graphic used to start its point, line and plane seeds at
(0, 0, 0) - (1, 0, 0) with a radius of 0.1 m, whatever the model.  These
defaults sit inside the model instead: a little way in from the low end of
its longest side (the usual flow direction), across the other sides.

The values are the ``seed.*`` property strings ``props_xml`` reads, so the
stored format does not change.  No Qt imports.
"""
from __future__ import annotations

import math

from foamflow.base.graphic import props_xml as P

#: the seed types whose geometry the user places (``sources.SeedType`` values)
PLACED_TYPES = ('point', 'line', 'circle', 'planeGrid', 'sphereCloud')
#: the ``seed.*`` keys that hold the placed geometry
GEOMETRY_KEYS = ('seed.p1', 'seed.p2', 'seed.normal', 'seed.radius')
#: the values used before, and still for a model without bounds
LEGACY = {'seed.p1': (0.0, 0.0, 0.0), 'seed.p2': (1.0, 0.0, 0.0),
          'seed.normal': (0.0, 0.0, 1.0), 'seed.radius': 0.1}

INSET = 0.1         # seeds start this fraction of a side in from its low end
THIN = 0.05         # a side under this fraction of the next one: a 2D model


def validBounds(bounds):
    """``bounds`` as six floats, or None when they describe no box."""
    try:
        b = tuple(float(v) for v in bounds)
    except (TypeError, ValueError):
        return None
    if len(b) != 6 or not all(math.isfinite(v) for v in b):
        return None
    if b[1] < b[0] or b[3] < b[2] or b[5] < b[4]:
        return None
    if max(b[1] - b[0], b[3] - b[2], b[5] - b[4]) <= 0.0:
        return None
    return b


def boundsOf(dataSet):
    """The bounds of a VTK data set, or None."""
    if dataSet is None:
        return None
    try:
        return validBounds(dataSet.GetBounds())
    except (AttributeError, RuntimeError, TypeError):
        return None


def defaultGeometry(seedType: str, bounds) -> dict:
    """``{'seed.p1': (x, y, z), 'seed.p2': ..., 'seed.normal': ..., 'seed.radius': r}``
    for ``seedType`` inside ``bounds`` (the legacy values without bounds)."""
    b = validBounds(bounds)
    if b is None:
        return dict(LEGACY)
    lo, hi = (b[0], b[2], b[4]), (b[1], b[3], b[5])
    size = [hi[i] - lo[i] for i in range(3)]
    mid = [0.5 * (lo[i] + hi[i]) for i in range(3)]
    a, s, t = sorted(range(3), key=lambda i: (-size[i], i))   # longest side first
    thin = size[t] < THIN * size[s]

    def axis(i):
        return tuple(1.0 if j == i else 0.0 for j in range(3))

    start = list(mid)
    start[a] = lo[a] + INSET * size[a]
    p1 = tuple(start)
    end1, end2 = list(start), list(start)
    end1[s] = lo[s] + INSET * size[s]
    end2[s] = hi[s] - INSET * size[s]
    out = dict(LEGACY)
    out['seed.p1'] = p1
    out['seed.normal'] = axis(a)
    if seedType == 'line':
        out['seed.p1'], out['seed.p2'] = tuple(end1), tuple(end2)
    elif seedType in ('planeGrid', 'circle'):
        if thin:
            # a 2D model: the seeds lie in its plane, at mid thickness
            out['seed.p1'], out['seed.normal'] = tuple(mid), axis(t)
            span = min(size[a], size[s])
        else:
            span = min(size[s], size[t])
        out['seed.radius'] = (0.4 if seedType == 'planeGrid' else 0.25) * span
    elif seedType == 'sphereCloud':
        # a sphere in a 2D model is as thin as the model (the user can enlarge it)
        sides = [size[a] * INSET, 0.25 * size[s], (0.4 if thin else 0.25) * size[t]]
        out['seed.radius'] = max(min(sides), 1e-12)
    out['seed.radius'] = max(float(out['seed.radius']), 1e-12)
    return out


def asProps(geometry: dict) -> dict:
    """``defaultGeometry`` as ``seed.*`` property strings (``props_xml`` format)."""
    out = {}
    for key in ('seed.p1', 'seed.p2', 'seed.normal'):
        P.setFloats(out, key, geometry[key])
    out['seed.radius'] = str(float(geometry['seed.radius']))
    return out
