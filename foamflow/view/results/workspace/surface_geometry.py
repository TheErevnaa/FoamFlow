#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Geometry the surface editor computes from the loaded mesh (WP-B, Results overhaul).

The mockup's derived methods (plane "From a patch" / "Offset from a surface",
line "Point + direction" / "Along an axis", iso "Spaced values", point "Snap to"
and "On a patch face") all end in fields the scaffold dataclasses already store
(an origin and a normal, two end points, a value list, one point).  This module
turns the method inputs into those fields.  It reads the mesh through
``MeshDatasetProvider`` (the loader's published VTK datasets) and the canvas's
current graphic; nothing here writes anything.
"""
from __future__ import annotations

import logging
import math
from typing import Iterable, Optional, Sequence

logger = logging.getLogger(__name__)

Vec = tuple[float, float, float]


class GeometryError(ValueError):
    """A derived method cannot be evaluated; the text is shown to the user."""


# ---------------------------------------------------------------- vectors
def _sub(a, b) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b) -> Vec:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, s) -> Vec:
    return (a[0] * s, a[1] * s, a[2] * s)


def norm(a) -> float:
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def unit(a, what='The direction') -> Vec:
    length = norm(a)
    if not math.isfinite(length) or length < 1e-30:
        raise GeometryError(f'{what} must not be zero.')
    return _mul(a, 1.0 / length)


def distance(a, b) -> float:
    return norm(_sub(a, b))


# ------------------------------------------------------------ iso values
def spacedValues(lo: float, hi: float, count: int, spacing: str = 'linear') -> list[float]:
    """``count`` values from ``lo`` to ``hi`` inclusive, linear or logarithmic."""
    count = int(count)
    if count < 1:
        raise GeometryError('Surfaces must be at least 1.')
    if not (math.isfinite(lo) and math.isfinite(hi)):
        raise GeometryError('From and to must be finite numbers.')
    if count == 1:
        return [float(lo)]
    if spacing == 'log':
        if lo <= 0 or hi <= 0:
            raise GeometryError('Logarithmic spacing needs from and to greater than 0.')
        a, b = math.log10(lo), math.log10(hi)
        return [10 ** (a + (b - a) * i / (count - 1)) for i in range(count)]
    return [lo + (hi - lo) * i / (count - 1) for i in range(count)]


# ---------------------------------------------------------------- lines
def lineFromDirection(start, direction, length: float) -> tuple[Vec, Vec]:
    if not math.isfinite(length) or length <= 0:
        raise GeometryError('Length must be greater than 0.')
    return tuple(start), _add(start, _mul(unit(direction), length))


def lineAlongAxis(start, axis: str, bounds: Optional[Sequence[float]]) -> tuple[Vec, Vec]:
    """The line through ``start`` along X/Y/Z, clipped to the domain ``bounds``
    (xmin, xmax, ymin, ymax, zmin, zmax)."""
    if bounds is None:
        raise GeometryError('Load the mesh first: the line is clipped to the domain.')
    index = 'XYZ'.index(axis)
    p1, p2 = list(start), list(start)
    p1[index], p2[index] = float(bounds[2 * index]), float(bounds[2 * index + 1])
    return tuple(p1), tuple(p2)


# ---------------------------------------------------------------- mesh access
def meshSnapshot():
    try:
        from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
        return MeshDatasetProvider().snapshot()
    except Exception:
        logger.debug('surface geometry: no mesh snapshot', exc_info=True)
        return None


def meshBounds(snapshot=None) -> Optional[tuple[float, ...]]:
    """Axis-aligned bounds of the whole domain, or None with no mesh."""
    snapshot = snapshot if snapshot is not None else meshSnapshot()
    datasets = []
    if snapshot is not None:
        datasets = list(snapshot.regions.values()) or list(snapshot.boundaries.values())
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    for data in datasets:
        try:
            b = data.GetBounds()
        except Exception:
            continue
        if b[1] < b[0]:
            continue
        for i in range(3):
            lo[i], hi[i] = min(lo[i], b[2 * i]), max(hi[i], b[2 * i + 1])
    if not all(math.isfinite(v) for v in lo + hi):
        return None
    return (lo[0], hi[0], lo[1], hi[1], lo[2], hi[2])


def patchNames(snapshot=None) -> list[str]:
    snapshot = snapshot if snapshot is not None else meshSnapshot()
    if snapshot is None:
        return []
    return sorted({name for _region, name in snapshot.boundaries})


def patchDataset(name: str, snapshot=None):
    snapshot = snapshot if snapshot is not None else meshSnapshot()
    if snapshot is None:
        return None
    for (_region, patch), data in snapshot.boundaries.items():
        if patch == name:
            return data
    return None


def cellZoneNames(snapshot=None) -> list[str]:
    snapshot = snapshot if snapshot is not None else meshSnapshot()
    if snapshot is None:
        return []
    return sorted({name for _region, name in snapshot.cell_zones})


def cellSetNames(caseRoot=None) -> list[str]:
    """topoSet cellSets under constant/polyMesh/sets (any file there)."""
    from pathlib import Path
    if caseRoot is None:
        try:
            from foamflow.openfoam.file_system import FileSystem
            caseRoot = FileSystem.caseRoot()
        except Exception:
            return []
    if caseRoot is None:
        return []
    folder = Path(caseRoot) / 'constant' / 'polyMesh' / 'sets'
    try:
        return sorted(p.name for p in folder.iterdir() if p.is_file())
    except OSError:
        return []


def _surfaceOf(data):
    """A polydata with polygons for ``data`` (boundary patches may come as a
    multiblock or an unstructured grid).  R11.14 A2.4 P4: the filter is
    ``volume_ops._pick``'s; only patch surfaces come here."""
    from foamflow.volume_ops import _pick
    return _pick.surfaceOf(data)


def faceCentresNormalsAreas(data):
    """[(centre, outward unit normal, area)] for every polygon of a patch."""
    from vtkmodules.vtkCommonCore import vtkIdList
    surface = _surfaceOf(data)
    points = surface.GetPoints()
    out = []
    ids = vtkIdList()
    for c in range(surface.GetNumberOfCells()):
        surface.GetCellPoints(c, ids)
        n = ids.GetNumberOfIds()
        if n < 3:
            continue
        pts = [points.GetPoint(ids.GetId(i)) for i in range(n)]
        centre = _mul((sum(p[0] for p in pts), sum(p[1] for p in pts), sum(p[2] for p in pts)), 1.0 / n)
        # Newell's area vector: |A| = area, A/|A| = normal (right-hand winding)
        ax = ay = az = 0.0
        for i in range(n):
            p, q = pts[i], pts[(i + 1) % n]
            ax += (p[1] - q[1]) * (p[2] + q[2])
            ay += (p[2] - q[2]) * (p[0] + q[0])
            az += (p[0] - q[0]) * (p[1] + q[1])
        area_vec = (ax * 0.5, ay * 0.5, az * 0.5)
        area = norm(area_vec)
        if area <= 0:
            continue
        out.append((centre, _mul(area_vec, 1.0 / area), area))
    return out


# FF-0747: faceCentresNormalsAreas skips degenerate polygons (n < 3 or zero
# area), so its i-th face is not cell i; faceWhereField reads the cell values
# of the faces it kept.
def _keptCells(surface) -> list:
    """Cell ids of the faces faceCentresNormalsAreas keeps, in its order."""
    from vtkmodules.vtkCommonCore import vtkIdList
    points = surface.GetPoints()
    kept = []
    ids = vtkIdList()
    for c in range(surface.GetNumberOfCells()):
        surface.GetCellPoints(c, ids)
        n = ids.GetNumberOfIds()
        if n < 3:
            continue
        pts = [points.GetPoint(ids.GetId(i)) for i in range(n)]
        ax = ay = az = 0.0
        for i in range(n):
            p, q = pts[i], pts[(i + 1) % n]
            ax += (p[1] - q[1]) * (p[2] + q[2])
            ay += (p[2] - q[2]) * (p[0] + q[0])
            az += (p[0] - q[0]) * (p[1] + q[1])
        if norm((ax * 0.5, ay * 0.5, az * 0.5)) > 0:
            kept.append(c)
    return kept


def patchFrame(data) -> tuple[Vec, Vec, float, int]:
    """(area-weighted centre, mean outward unit normal, total area, face count)."""
    faces = faceCentresNormalsAreas(data)
    if not faces:
        raise GeometryError('The patch has no faces in the loaded mesh.')
    total = sum(a for _c, _n, a in faces)
    centre = _mul(tuple(sum(c[i] * a for c, _n, a in faces) for i in range(3)), 1.0 / total)
    normal = unit(tuple(sum(n[i] * a for _c, n, a in faces) for i in range(3)),
                  'The patch normal (a closed or cancelling patch)')
    return centre, normal, total, len(faces)


def planeFromPatch(data, intoFluid: float) -> tuple[Vec, Vec]:
    """Origin and normal of the plane parallel to a (flat-ish) patch, ``intoFluid``
    metres inside the domain.  OpenFOAM boundary faces point OUT of the domain,
    so the fluid lies along -normal; the plane's normal points into the fluid."""
    centre, outward, _area, _count = patchFrame(data)
    inward = _mul(outward, -1.0)
    return _add(centre, _mul(inward, float(intoFluid))), inward


def planeOffset(origin, normal, distanceAlong: float) -> tuple[Vec, Vec]:
    n = unit(normal, 'The base surface normal')
    return _add(origin, _mul(n, float(distanceAlong))), n


# ---------------------------------------------------------------- points
def internalMesh(snapshot=None):
    """The internal mesh of the first region (snapshot), or None."""
    snapshot = snapshot if snapshot is not None else meshSnapshot()
    if snapshot is None or not snapshot.regions:
        return None
    return next(iter(snapshot.regions.values()))


_held = None            # volume_refs.HeldVolumes of the snapped-to mesh (one at a time)
_answers: dict = {}     # (ref key, point) -> centre that came back in server mode


def nearestCellCentre(point, mesh) -> Vec:
    """The cell centre (of ``mesh``, a VTK data set or a ``VolumeRef``) nearest to
    ``point``.

    R11.14 A2.4 P4 (FF-1115w): the ``locate.nearest`` request where the mesh is
    held (FRZ-01: centres and their locator built once per mesh).  Local mode
    answers now.  Server mode sends the request and asks the user to apply again;
    the answer is then ready."""
    global _held
    from foamflow import volume_ops
    from foamflow.view.results.volume_refs import HeldVolumes, blockingOr, localMode
    if isinstance(mesh, volume_ops.VolumeRef):
        ref = mesh
    else:
        if mesh is None or mesh.GetNumberOfCells() == 0:
            raise GeometryError('Load the mesh first to snap to a cell centre.')
        if _held is None:
            _held = HeldVolumes()
        ref = _held.refFor(mesh, mesh, key='snap')
    if ref is None or not ref.GetNumberOfCells():
        raise GeometryError('Load the mesh first to snap to a cell centre.')
    point = [float(v) for v in point]
    key = (ref.key if hasattr(ref, 'key') else id(ref), tuple(point))
    if key in _answers:
        centre = _answers.pop(key)
        if centre is None:
            raise GeometryError('No cell found near that point.')
        return centre

    def found(result):
        centre = result.value.get('centre')
        centre = tuple(float(v) for v in centre) if centre is not None else None
        if not localMode(ref):
            _answers[key] = centre
        elif centre is None:
            raise GeometryError('No cell found near that point.')
        return centre
    centre = blockingOr('locate.nearest', {'point': point}, ref, found, name='nearest cell centre')
    if centre is None:
        raise GeometryError('Finding the nearest cell centre; apply again in a moment.')
    return centre


def nearestFaceCentre(point, datasets: Iterable) -> Vec:
    best, bestDist = None, math.inf
    for data in datasets:
        if data is None:
            continue
        for centre, _n, _a in faceCentresNormalsAreas(data):
            d = distance(centre, point)
            if d < bestDist:
                best, bestDist = centre, d
    if best is None:
        raise GeometryError('No boundary face is loaded to snap to.')
    return best


def _cellArray(data, fieldName: str, component=None):
    """Per-face values of ``fieldName`` on ``data`` (cell data, else point data
    averaged per cell), as a list aligned with faceCentresNormalsAreas."""
    surface = _surfaceOf(data)
    array = surface.GetCellData().GetArray(fieldName)
    if array is None:
        from foamflow.volume_ops import _pick
        surface = _pick.pointToCellData(surface)
        array = surface.GetCellData().GetArray(fieldName)
    if array is None:
        raise GeometryError(f'The field {fieldName} is not on that patch at this time.')
    values = []
    for i in range(array.GetNumberOfTuples()):
        t = array.GetTuple(i)
        if len(t) == 1:
            values.append(t[0])
        elif component in (0, 1, 2):
            values.append(t[component])
        else:
            values.append(norm(t[:3]))
    return surface, values


def faceWhereField(data, fieldName: str, which: str, component=None) -> Vec:
    """Centre of the patch face where ``fieldName`` is largest ('max') or smallest ('min')."""
    surface, values = _cellArray(data, fieldName, component)
    faces, cells = faceCentresNormalsAreas(surface), _keptCells(surface)   # FF-0747
    if not faces or len(values) < surface.GetNumberOfCells():
        raise GeometryError('The patch has no faces in the loaded mesh.')
    values, pick = [values[c] for c in cells], (max if which == 'max' else min)   # FF-0747: aligned
    index = pick(range(len(faces)), key=lambda i: values[i])
    return faces[index][0]


def fieldRange(data, fieldName: str, component=None) -> tuple[float, float]:
    """(min, max) of a field on a VTK data set (cell data first, then point data)."""
    if data is None:
        raise GeometryError('No results are loaded.')
    for attrs in (data.GetCellData(), data.GetPointData()):
        array = attrs.GetArray(fieldName)
        if array is None:
            continue
        if array.GetNumberOfComponents() == 1:
            lo, hi = array.GetRange(0)
        elif component in (0, 1, 2):
            lo, hi = array.GetRange(component)
        else:
            lo, hi = array.GetRange(-1)   # magnitude
        return float(lo), float(hi)
    raise GeometryError(f'The field {fieldName} is not loaded at this time.')


# ==== R11.14 win tail block: "Snap to cell centre" answers on the first Apply ======================
# Appended so no register-cited line above moves.  Server mode: the editor's Apply awaits the
# ``locate.nearest`` answer first (``prepareNearestCellCentre``), so ``nearestCellCentre`` finds it ready
# and never asks the user to apply again.  Local mode: nothing to prepare (it answers at once).
async def prepareNearestCellCentre(point, mesh) -> None:
    """Server mode: ask ``locate.nearest`` for ``point`` now and keep the answer for the
    next ``nearestCellCentre(point, mesh)``.  Local mode: no-op."""
    global _held
    from foamflow import volume_ops
    from foamflow.view.results.volume_refs import HeldVolumes, localMode
    if localMode():                 # no data server running
        return
    if isinstance(mesh, volume_ops.VolumeRef):
        ref = mesh
    else:
        if mesh is None or not hasattr(mesh, 'GetNumberOfCells') or mesh.GetNumberOfCells() == 0:
            return
        if _held is None:
            _held = HeldVolumes()
        ref = _held.refFor(mesh, mesh, key='snap')
    if ref is None or not ref.GetNumberOfCells() or localMode(ref):    # a window-held mesh answers at once
        return
    point = [float(v) for v in point]
    key = (ref.key if hasattr(ref, 'key') else id(ref), tuple(point))
    if key in _answers:
        return
    result = await volume_ops.request('locate.nearest', {'point': point}, ref)
    centre = result.value.get('centre')
    _answers[key] = tuple(float(v) for v in centre) if centre is not None else None
# ==== end of the R11.14 win tail block ==============================================================
