#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Pure viewport maths for the Results 3D view (P4 vpa).

No Qt here: distance / angle measurement, zoom to a display box, projection
of points to display coordinates, point-in-polygon, area selection of cells
and the field values of a picked point, cell or node.  Display coordinates
are VTK's (origin lower left, physical pixels).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonCore import reference, vtkFloatArray, vtkIdList


# ---------------------------------------------------------------------------
# measurement
# ---------------------------------------------------------------------------
def distance(p, q) -> float:
    return math.sqrt(sum((float(a) - float(b)) ** 2 for a, b in zip(p, q)))


def angleDegrees(a, vertex, b) -> float:
    """The angle a-vertex-b in degrees (0 when a leg has no length)."""
    u = [float(x) - float(v) for x, v in zip(a, vertex)]
    w = [float(x) - float(v) for x, v in zip(b, vertex)]
    nu = math.sqrt(sum(c * c for c in u))
    nw = math.sqrt(sum(c * c for c in w))
    if nu == 0.0 or nw == 0.0:
        return 0.0
    cosine = sum(x * y for x, y in zip(u, w)) / (nu * nw)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def measurementText(kind: str, points) -> str:
    if kind == 'angle' and len(points) == 3:
        return '%.4g°' % angleDegrees(points[0], points[1], points[2])
    if kind == 'distance' and len(points) == 2:
        p, q = points
        return '%.5g m  (dx %.4g m  dy %.4g m  dz %.4g m)' % (
            distance(p, q), q[0] - p[0], q[1] - p[1], q[2] - p[2])
    return ''


# ---------------------------------------------------------------------------
# display <-> world
# ---------------------------------------------------------------------------
def viewportRect(renderer):
    """(x0, y0, width, height) of the renderer in display pixels."""
    window = renderer.GetRenderWindow()
    w, h = window.GetSize() if window is not None else (1, 1)
    vx0, vy0, vx1, vy1 = renderer.GetViewport()
    return vx0 * w, vy0 * h, max(1.0, (vx1 - vx0) * w), max(1.0, (vy1 - vy0) * h)


def displayToWorld(renderer, x, y, z) -> tuple:
    renderer.SetDisplayPoint(float(x), float(y), float(z))
    renderer.DisplayToWorld()
    wx, wy, wz, ww = renderer.GetWorldPoint()
    if ww:
        wx, wy, wz = wx / ww, wy / ww, wz / ww
    return wx, wy, wz


def worldToDisplay(renderer, point) -> tuple:
    renderer.SetWorldPoint(float(point[0]), float(point[1]), float(point[2]), 1.0)
    renderer.WorldToDisplay()
    return tuple(renderer.GetDisplayPoint())


def projectPoints(renderer, points: np.ndarray):
    """(x, y, depth) arrays of world points: display pixels and the [0, 1]
    z-buffer depth, the same mapping renderer.WorldToDisplay uses."""
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    x0, y0, w, h = viewportRect(renderer)
    camera = renderer.GetActiveCamera()
    matrix = camera.GetCompositeProjectionTransformMatrix(w / h, -1.0, 1.0)
    m = np.array([[matrix.GetElement(i, j) for j in range(4)] for i in range(4)])
    homo = np.hstack([points, np.ones((len(points), 1))]) @ m.T
    wcol = homo[:, 3]
    wcol = np.where(np.abs(wcol) < 1e-300, 1e-300, wcol)
    ndc = homo[:, :3] / wcol[:, None]
    xs = x0 + (ndc[:, 0] + 1.0) * 0.5 * w
    ys = y0 + (ndc[:, 1] + 1.0) * 0.5 * h
    depth = (ndc[:, 2] + 1.0) * 0.5
    return xs, ys, depth


def zoomToBox(renderer, x0, y0, x1, y1, minPixels: int = 4) -> bool:
    """Centre the camera on the display box and zoom so the box fills the
    view (dolly for a perspective camera, parallel scale for parallel).
    False, camera untouched, for a box thinner than ``minPixels``."""
    bw, bh = abs(x1 - x0), abs(y1 - y0)
    if bw < minPixels or bh < minPixels:
        return False
    vx, vy, w, h = viewportRect(renderer)
    camera = renderer.GetActiveCamera()
    focal = camera.GetFocalPoint()
    zFocal = worldToDisplay(renderer, focal)[2]
    cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
    target = displayToWorld(renderer, cx, cy, zFocal)
    delta = [t - f for t, f in zip(target, focal)]
    position = camera.GetPosition()
    camera.SetFocalPoint(*target)
    camera.SetPosition(*(p + d for p, d in zip(position, delta)))
    factor = min(w / bw, h / bh)
    if camera.GetParallelProjection():
        camera.SetParallelScale(camera.GetParallelScale() / factor)
    else:
        camera.Dolly(factor)
    renderer.ResetCameraClippingRange()
    return True


# ---------------------------------------------------------------------------
# area selection
# ---------------------------------------------------------------------------
def rectanglePolygon(x0, y0, x1, y1) -> list:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def pointsInPolygon(xs, ys, polygon: Sequence) -> np.ndarray:
    """Vectorised even-odd ray test; ``polygon`` is [(x, y), ...] (closed implicitly)."""
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    inside = np.zeros(xs.shape, dtype=bool)
    n = len(polygon)
    if n < 3:
        return inside
    for i in range(n):
        xa, ya = polygon[i]
        xb, yb = polygon[(i + 1) % n]
        crosses = (ya > ys) != (yb > ys)
        with np.errstate(divide='ignore', invalid='ignore'):
            xCross = (xb - xa) * (ys - ya) / (yb - ya) + xa
        inside ^= crosses & (xs < xCross)
    return inside


#: FA-A57-7: the last cell centres computed, by (dataset address, modified time);
#: a pick reuses them, and the select tool computes them off the GUI thread first
_CENTRES: dict = {}
_CENTRES_KEPT = 2


def _centresKey(dataset):
    try:
        return dataset.GetAddressAsString('vtkObject'), dataset.GetMTime()
    except Exception:   # noqa: BLE001 - not a VTK object: not cached
        return None


def cellCentres(dataset) -> np.ndarray:
    key = _centresKey(dataset)
    cached = _CENTRES.get(key) if key is not None else None
    if cached is not None:
        return cached
    centres = _computeCellCentres(dataset)
    if key is not None:
        while len(_CENTRES) >= _CENTRES_KEPT:
            _CENTRES.pop(next(iter(_CENTRES)))
        _CENTRES[key] = centres
    return centres


def _computeCellCentres(dataset) -> np.ndarray:
    from vtkmodules.vtkFiltersCore import vtkCellCenters
    filt = vtkCellCenters()
    filt.SetInputData(dataset)
    filt.VertexCellsOff()
    filt.Update()
    points = filt.GetOutput().GetPoints()
    if points is None:
        return np.zeros((0, 3))
    return vtk_to_numpy(points.GetData()).astype(float).reshape(-1, 3)


def zBuffer(renderer):
    """(array[h, w], x0, y0) of the renderer's last rendered z-buffer, or None."""
    window = renderer.GetRenderWindow()
    if window is None:
        return None
    x0, y0, w, h = (int(round(v)) for v in viewportRect(renderer))
    data = vtkFloatArray()
    if not window.GetZbufferData(x0, y0, x0 + w - 1, y0 + h - 1, data):
        return None
    values = vtk_to_numpy(data).astype(float)
    if values.size != w * h:
        return None
    return values.reshape(h, w), x0, y0


def selectCellIds(renderer, dataset, polygon, visibleOnly=False, zbuf=None,
                  tolerance: float = 2.0e-3) -> np.ndarray:
    """Ids of the cells of ``dataset`` whose centre projects inside the
    display ``polygon``.  ``visibleOnly`` keeps the cells whose centre is not
    behind the rendered z-buffer (the surface seen in the view)."""
    if dataset is None or dataset.GetNumberOfCells() == 0:
        return np.zeros(0, dtype=np.int64)
    centres = cellCentres(dataset)
    xs, ys, depth = projectPoints(renderer, centres)
    hit = pointsInPolygon(xs, ys, polygon) & (depth >= 0.0) & (depth <= 1.0)
    if visibleOnly:
        buf = zbuf if zbuf is not None else zBuffer(renderer)
        if buf is not None:
            values, bx, by = buf
            h, w = values.shape
            ix = np.clip(np.floor(xs - bx).astype(int), 0, w - 1)
            iy = np.clip(np.floor(ys - by).astype(int), 0, h - 1)
            # the smallest depth in a 3x3 neighbourhood: a centre on an edge pixel
            seen = np.full(xs.shape, np.inf)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    seen = np.minimum(seen, values[np.clip(iy + dy, 0, h - 1),
                                                   np.clip(ix + dx, 0, w - 1)])
            hit &= depth <= seen + tolerance
    return np.nonzero(hit)[0].astype(np.int64)


def extractCells(dataset, cellIds):
    """vtkUnstructuredGrid of the given cells (field data kept)."""
    from vtkmodules.vtkFiltersCore import vtkExtractCells
    ids = vtkIdList()
    for cid in cellIds:
        ids.InsertNextId(int(cid))
    filt = vtkExtractCells()
    filt.SetInputData(dataset)
    filt.SetCellList(ids)
    filt.Update()
    out = filt.GetOutput()
    copy = type(out)()
    copy.DeepCopy(out)
    return copy


# ---------------------------------------------------------------------------
# field values
# ---------------------------------------------------------------------------
@dataclass
class FieldRow:
    name: str
    where: str            # 'point' (interpolated / node) | 'cell'
    components: tuple

    @property
    def magnitude(self) -> float:
        if len(self.components) == 1:
            return float(self.components[0])
        return math.sqrt(sum(float(c) ** 2 for c in self.components))

    def valueText(self, factor: float = 1.0) -> str:
        """The value as text; ``factor`` turns the stored value into the shown
        one (the reference density for kinematic pressure shown in Pa, A4-06)."""
        if len(self.components) == 1:
            return '%.6g' % (float(self.components[0]) * factor)
        return '(' + ', '.join('%.6g' % (float(c) * factor) for c in self.components) + ')'


def _arrays(data):
    for i in range(data.GetNumberOfArrays()):
        array = data.GetArray(i)       # None for non-numeric (string) arrays
        if array is not None and array.GetName():
            yield array


_HIDDEN = ('vtkOriginalCellIds', 'vtkOriginalPointIds', 'vtkGhostType', 'vtkValidPointMask')


def _visible(name) -> bool:
    return name not in _HIDDEN


def interpolationWeights(dataset, cellId, position):
    """(pointIds, weights) of the cell's points at ``position`` (world)."""
    cell = dataset.GetCell(int(cellId))
    n = cell.GetNumberOfPoints()
    if n == 0:
        return [], []
    closest = [0.0, 0.0, 0.0]
    subId = reference(0)
    pcoords = [0.0, 0.0, 0.0]
    dist2 = reference(0.0)
    weights = [0.0] * max(n, cell.GetNumberOfPoints())
    cell.EvaluatePosition(list(position), closest, subId, pcoords, dist2, weights)
    ids = [cell.GetPointId(i) for i in range(n)]
    total = sum(weights[:n])
    if not total or any(math.isnan(w) for w in weights[:n]):
        weights = [1.0 / n] * n
        total = 1.0
    return ids, [w / total for w in weights[:n]]


def fieldsAtPosition(dataset, cellId, position) -> list:
    """All fields at a picked point inside ``cellId``: point data interpolated
    with the cell's weights, cell data of the cell."""
    rows = []
    if dataset is None or cellId is None or cellId < 0 or cellId >= dataset.GetNumberOfCells():
        return rows
    ids, weights = interpolationWeights(dataset, cellId, position)
    for array in _arrays(dataset.GetPointData()):
        if not _visible(array.GetName()) or not ids:
            continue
        nc = array.GetNumberOfComponents()
        comps = [0.0] * nc
        for pid, w in zip(ids, weights):
            t = array.GetTuple(pid)
            for k in range(nc):
                comps[k] += w * t[k]
        rows.append(FieldRow(array.GetName(), 'point', tuple(comps)))
    for array in _arrays(dataset.GetCellData()):
        if _visible(array.GetName()):
            rows.append(FieldRow(array.GetName(), 'cell', tuple(array.GetTuple(int(cellId)))))
    return rows


def fieldsById(dataset, kind: str, ident: int) -> list:
    """All fields of one cell (``kind`` 'cell') or one node ('point')."""
    rows = []
    if dataset is None:
        return rows
    ident = int(ident)
    if kind == 'cell':
        if not 0 <= ident < dataset.GetNumberOfCells():
            return rows
        for array in _arrays(dataset.GetCellData()):
            if _visible(array.GetName()):
                rows.append(FieldRow(array.GetName(), 'cell', tuple(array.GetTuple(ident))))
        # node values averaged over the cell's points
        cell = dataset.GetCell(ident)
        n = cell.GetNumberOfPoints()
        for array in _arrays(dataset.GetPointData()):
            if not _visible(array.GetName()) or n == 0:
                continue
            nc = array.GetNumberOfComponents()
            comps = [0.0] * nc
            for i in range(n):
                t = array.GetTuple(cell.GetPointId(i))
                for k in range(nc):
                    comps[k] += t[k] / n
            rows.append(FieldRow(array.GetName(), 'point', tuple(comps)))
        return rows
    if not 0 <= ident < dataset.GetNumberOfPoints():
        return rows
    for array in _arrays(dataset.GetPointData()):
        if _visible(array.GetName()):
            rows.append(FieldRow(array.GetName(), 'point', tuple(array.GetTuple(ident))))
    return rows


def idLocation(dataset, kind: str, ident: int) -> Optional[tuple]:
    """World position of a node, or the centre of a cell's bounds."""
    ident = int(ident)
    if kind == 'cell':
        if not 0 <= ident < dataset.GetNumberOfCells():
            return None
        b = dataset.GetCell(ident).GetBounds()
        return ((b[0] + b[1]) / 2, (b[2] + b[3]) / 2, (b[4] + b[5]) / 2)
    if not 0 <= ident < dataset.GetNumberOfPoints():
        return None
    return tuple(dataset.GetPoint(ident))


def originalIdLookup(dataset, kind: str, meshId: int) -> Optional[int]:
    """Index of the cell / point whose vtkOriginalCellIds / PointIds entry is
    ``meshId`` (a surface extracted from the mesh keeps the mesh ids)."""
    data = dataset.GetCellData() if kind == 'cell' else dataset.GetPointData()
    array = data.GetArray('vtkOriginalCellIds' if kind == 'cell' else 'vtkOriginalPointIds')
    if array is None:
        return None
    values = vtk_to_numpy(array)
    hit = np.nonzero(values == int(meshId))[0]
    return int(hit[0]) if hit.size else None


def statistics(dataset) -> list:
    """[(name, where, n, min, mean, max)] of every field (vector magnitudes)."""
    out = []
    for where, data in (('cell', dataset.GetCellData()), ('point', dataset.GetPointData())):
        for array in _arrays(data):
            if not _visible(array.GetName()) or array.GetNumberOfTuples() == 0:
                continue
            values = vtk_to_numpy(array).astype(float)
            if values.ndim > 1:
                values = np.sqrt((values ** 2).sum(axis=1))
            out.append((array.GetName(), where, int(values.size), float(values.min()),
                        float(values.mean()), float(values.max())))
    return out
