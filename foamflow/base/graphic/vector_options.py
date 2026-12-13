#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Vectors graphic options shared by the renderer, the editors and the
project file (GH RV: V-P2, V-P4, V-P5; GH R4V: V-P10, V-P11).

Sampling default (V-P2).  New display items sample arrows uniformly by area
with a fixed seed, so arrows stay put across time steps and saves.  Items
stored before this change had no ``vector.sampling`` key and were drawn
with the random-by-point-id sampler; ``pinStoredSampling`` writes that
legacy mode into such an item when it is read from the project, and
``setSavedDefault`` writes the new default into a new item when it is saved,
so a stored graphic always keeps the mode it was drawn with.

Arrow budget (V-P5).  The arrows a surface draws are capped by the item's
``maxNumberOfSamplePoints``; the graphic's ``vectorNumMax`` ("Max vectors")
is the same budget and ``applyArrowBudget`` writes it to every vectors item.
"""

from __future__ import annotations

import logging
import math

from foamflow.base.graphic import props_xml as P
from foamflow.base.render import vector_sampling, vector_volume

SAMPLING_KEY = 'vector.sampling'
DEFAULT_SAMPLING = vector_sampling.UNIFORM
LEGACY_SAMPLING = vector_sampling.RANDOM
DEFAULT_NORMAL = (0.0, 0.0, 1.0)

logger = logging.getLogger(__name__)


def samplingMode(props: dict) -> str:
    """The sampling an item draws with: its stored mode, else the default."""
    mode = P.getStr(props or {}, SAMPLING_KEY, '')
    return mode if mode in vector_sampling.MODES else DEFAULT_SAMPLING


def samplingSeed(props: dict) -> int:
    """The seed of the uniform and random samplers; 0 = none typed."""
    return max(0, P.getInt(props or {}, 'vector.randomSeed', 0))


TANGENTIAL_KEY = 'vector.tangential'
BOX_KEY = 'vector.box'


def isTangential(props: dict) -> bool:
    """GH R4V V-P11: arrows show only the part of the vector along the
    surface, with the surface's own normal at each point (default off)."""
    return P.getBool(props or {}, TANGENTIAL_KEY, False)


def isVolumeGrid(props: dict) -> bool:
    """GH R4V V-P10: arrows on a regular grid in a box through the volume."""
    return P.getStr(props or {}, SAMPLING_KEY, '') == vector_sampling.VOLUME


def parseBox(text):
    """(xmin, ymin, zmin, xmax, ymax, zmax) from typed text (commas or spaces),
    or None when it is empty or not a valid box."""
    parts = str(text or '').replace(',', ' ').split()
    if not parts:
        return None
    try:
        box = tuple(float(v) for v in parts)
    except ValueError:
        return None
    return box if vector_volume.validBox(box) else None


def typedBox(props: dict):
    """The box typed for the volume grid, or None when none (or no valid one)
    is stored: the model bounds are used then."""
    return parseBox(P.getStr(props or {}, BOX_KEY, ''))


def volumeBox(props: dict, mesh):
    """The volume-grid box: the typed box, else the bounds of ``mesh``."""
    box = typedBox(props)
    if box is not None or mesh is None:
        return box
    return vector_volume.boxOf(mesh.GetBounds())


def isVectorItem(item) -> bool:
    """True when the item draws (or was set up to draw) arrows."""
    props = getattr(item, 'properties', None) or {}
    return (bool(getattr(item, 'vectorsOn', False))
            or getattr(item, 'itemType', '') == 'vectors'
            or any(str(k).startswith('vector.') for k in props))


def pinStoredSampling(item) -> None:
    """An item read from a project saved before the uniform default keeps
    the sampling it was drawn with (random by point id)."""
    if isVectorItem(item) and SAMPLING_KEY not in item.properties:
        item.properties[SAMPLING_KEY] = LEGACY_SAMPLING


def setSavedDefault(item) -> None:
    """Called when ``item`` is saved: a vectors item that never chose a
    sampling gets the default it is drawn with, so that is what is written."""
    if isVectorItem(item) and SAMPLING_KEY not in item.properties:
        item.properties[SAMPLING_KEY] = DEFAULT_SAMPLING


def applyArrowBudget(graphic, n: int) -> None:
    """One arrow budget per graphic: "Max vectors" on the graphic and the
    sampling budget of every item that draws arrows."""
    n = max(1, int(n))
    graphic.vectorNumMax = n
    for item in _items(graphic):
        if isVectorItem(item) or (getattr(graphic, 'includeVectors', False)
                                  and not getattr(item, 'streamlinesOn', False)):
            item.maxNumberOfSamplePoints = n


def _items(graphic):
    items = getattr(graphic, 'displayItems', None)
    if isinstance(items, dict):
        return list(items.values())
    getter = getattr(graphic, 'getScaffolds', None)
    if getter is None:
        return []
    return [graphic.getDisplayItem(u) for u in getter()]


def normalised(normal, fallback=DEFAULT_NORMAL):
    """``normal`` scaled to unit length; ``fallback`` when it has no length."""
    try:
        x, y, z = (float(c) for c in normal)
    except (TypeError, ValueError):
        return None if fallback is None else tuple(fallback)
    length = math.sqrt(x * x + y * y + z * z)
    if not length > 0.0 or not math.isfinite(length):
        return None if fallback is None else tuple(fallback)
    return (x / length, y / length, z / length)


def surfacePlaneNormal(scaffoldUuid):
    """The unit normal of a plane surface, or None for any other surface."""
    try:
        from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        scaffold = ScaffoldsDB().getScaffold(scaffoldUuid)
    except Exception:   # noqa: BLE001 - no such surface: no plane normal
        logger.debug('vector_options: no surface %s for the plane normal',
                     scaffoldUuid, exc_info=True)
        return None
    if not isinstance(scaffold, PlaneScaffold):
        return None
    normal = normalised((scaffold.normalX, scaffold.normalY, scaffold.normalZ), None) \
        if _isNumeric(scaffold) else None
    return normal


def _isNumeric(scaffold) -> bool:
    try:
        float(scaffold.normalX), float(scaffold.normalY), float(scaffold.normalZ)
    except (TypeError, ValueError):
        return False
    return True


def planeNormal(item):
    """The in-plane projection normal of ``item``, unit length: the typed
    normal when one is stored, else the plane's own normal when the surface
    is a plane, else +z."""
    props = getattr(item, 'properties', None) or {}
    if props.get('vector.planeNormal') not in (None, ''):
        return normalised(P.getFloats(props, 'vector.planeNormal', DEFAULT_NORMAL))
    return surfacePlaneNormal(getattr(item, 'scaffoldUuid', None)) or DEFAULT_NORMAL
