# -*- coding: utf-8 -*-
"""FF-1119g: a plane surface that cuts no cell of the mesh is said so.

A plane (or a bounded plane) placed outside the mesh gives a cut with no
points.  The graphic then draws nothing on it and its legend falls back to
0 .. 1, with no word to the user (R11.15 test_51 aerofoilNACA0012Steady: the
plane y = 0 against a one-cell slab y -1.1 .. -0.1).  These helpers name such
cuts, with the mesh bounds, for the Results view (a notice) and the local API
(``results.graphics.render`` / ``inspect_effect`` warnings).

No Qt; the VTK objects are only read.
"""
from __future__ import annotations

import itertools
import math
from typing import Optional

CODE = 'plane_misses_mesh'
TEXT = 'the plane does not cut the mesh'


def blockBounds(block) -> Optional[tuple]:
    """(xmin, xmax, ymin, ymax, zmin, zmax) over every leaf of ``block`` that has
    points (the boundary patches enclose the cells, so a boundary-only block
    gives the mesh bounds too), or None."""
    if block is None:
        return None
    leaves = []
    if hasattr(block, 'NewIterator'):
        it = block.NewIterator()
        it.UnRegister(None)
        it.InitTraversal()
        while not it.IsDoneWithTraversal():
            leaves.append(it.GetCurrentDataObject())
            it.GoToNextItem()
    else:
        leaves.append(block)
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for leaf in leaves:
        if leaf is None or not hasattr(leaf, 'GetNumberOfPoints') or not leaf.GetNumberOfPoints():
            continue
        b = leaf.GetBounds()
        for i in range(3):
            lo[i], hi[i] = min(lo[i], b[2 * i]), max(hi[i], b[2 * i + 1])
    if not all(math.isfinite(v) for v in lo + hi):
        return None
    return (lo[0], hi[0], lo[1], hi[1], lo[2], hi[2])


def _validBounds(bounds) -> Optional[tuple]:
    try:
        b = tuple(float(v) for v in bounds)
    except (TypeError, ValueError):
        return None
    if len(b) != 6 or not all(math.isfinite(v) for v in b) or any(b[2 * i + 1] < b[2 * i] for i in range(3)):
        return None
    return b


def boundsText(bounds) -> str:
    """'x -0.5 .. 1.5, y -1.1 .. -0.1, z -2 .. 2' (metres)."""
    return ', '.join(f'{a} {bounds[2 * i]:.6g} .. {bounds[2 * i + 1]:.6g}' for i, a in enumerate('xyz'))


def planeMisses(origin, normal, bounds) -> bool:
    """Every corner of ``bounds`` lies strictly on one side of the plane."""
    d = [sum(n * (c - o) for n, c, o in zip(normal, corner, origin))
         for corner in itertools.product(bounds[0:2], bounds[2:4], bounds[4:6])]
    return all(x > 0 for x in d) or all(x < 0 for x in d)


def _isPlane(scaffold) -> bool:
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    return isinstance(scaffold, PlaneScaffold)


def _isEmpty(dataSet) -> bool:
    try:
        return dataSet is not None and int(dataSet.GetNumberOfPoints()) == 0
    except (AttributeError, RuntimeError, TypeError):
        return False


def _vec(scaffold, prefix) -> tuple:
    return tuple(float(getattr(scaffold, prefix + a)) for a in 'XYZ')


def _box(scaffold) -> tuple:
    return tuple(float(getattr(scaffold, f'bounds{m}{a}')) for a in 'XYZ' for m in ('Min', 'Max'))


def _boxesDisjoint(a, b) -> bool:
    return any(a[2 * i + 1] < b[2 * i] or b[2 * i + 1] < a[2 * i] for i in range(3))


def predictedMiss(scaffold, bounds) -> bool:
    """True when the plane (and, for a bounded plane, its box) cannot meet the
    mesh bounding box; False when it may cut it or the inputs do not read."""
    if bounds is None:
        return False
    try:
        if planeMisses(_vec(scaffold, 'origin'), _vec(scaffold, 'normal'), bounds):
            return True
        return bool(scaffold.bounded) and _boxesDisjoint(_box(scaffold), bounds)
    except (TypeError, ValueError, AttributeError):
        return False


def reason(scaffold, bounds) -> str:
    """'the plane does not cut the mesh (mesh bounds x .., y .., z ..)'."""
    text = TEXT
    try:
        if scaffold.bounded and bounds is not None and not planeMisses(
                _vec(scaffold, 'origin'), _vec(scaffold, 'normal'), bounds):
            text = 'the plane does not cut the mesh inside its bounds'
    except (TypeError, ValueError, AttributeError):
        pass
    return f'{text} (mesh bounds {boundsText(bounds)})' if bounds is not None else text


def message(scaffold, bounds) -> str:
    """"Surface 'plane_y0': the plane does not cut the mesh (mesh bounds x .., y .., z ..)"."""
    return f"Surface '{scaffold.name}': {reason(scaffold, bounds)}"


def emptyPlaneCuts(graphic, scaffolds=None, fallbackBounds=None) -> list:
    """One record per plane display item of ``graphic`` that cuts no cell:
    ``{'code', 'scaffold_id', 'name', 'message', 'reason', 'plane', 'mesh_bounds'}``.
    An item already cut is reported when its cut has no point; an item not cut
    yet (no data set: the graphic's data is still being read) when the plane
    misses the mesh bounding box.  ``fallbackBounds`` (the bounds of what the
    view shows) stand in when the graphic holds no mesh yet."""
    items = getattr(graphic, 'displayItems', None) or {}
    if not items:
        return []
    if scaffolds is None:
        from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
        scaffolds = ScaffoldsDB()
    out, bounds, read = [], None, False
    for uid, item in list(items.items()):
        dataSet = getattr(item, 'dataSet', None)
        if dataSet is not None and not _isEmpty(dataSet):
            continue
        scaffold = scaffolds.findScaffold(uid)
        if scaffold is None or not _isPlane(scaffold):
            continue
        if not read:
            bounds, read = blockBounds(getattr(graphic, 'polyMesh', None)), True
            if bounds is None and fallbackBounds is not None:
                bounds = _validBounds(fallbackBounds)
        if dataSet is None and not predictedMiss(scaffold, bounds):
            continue
        out.append({'code': CODE, 'scaffold_id': str(uid), 'name': scaffold.name,
                    'message': message(scaffold, bounds), 'reason': reason(scaffold, bounds),
                    'plane': {'origin': [str(getattr(scaffold, 'origin' + a)) for a in 'XYZ'],
                              'normal': [str(getattr(scaffold, 'normal' + a)) for a in 'XYZ'],
                              'bounded': bool(scaffold.bounded)},
                    'mesh_bounds': tuple(bounds) if bounds is not None else None})
    return out


def noticeKey(graphic, record) -> tuple:
    """One notice per graphic, plane and plane position."""
    plane = record.get('plane') or {}
    return ('plane-misses-mesh', str(getattr(graphic, 'uuid', '')), record['scaffold_id'],
            tuple(plane.get('origin', ())), tuple(plane.get('normal', ())), record['message'])
