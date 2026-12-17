#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Picking and locating on a dataset (R11.14 A2.4 P4): the pure VTK and numpy helpers.

Used by ``locate_ops`` (the volume, where the volume is held) and by the window
modules that still pick on the surfaces they draw (``viewport_geometry``,
``cell_locator_cache``).  No Qt, no CoreDB: A2.3's data server imports it.

- ``pointsInPolygon``: the vectorised even-odd test of the area selection;
- ``projectWithMatrix``: world points to display pixels and depth, from the
  camera's composite projection matrix and the viewport rectangle (the window
  sends both as plain numbers, so the server projects without a renderer);
- ``cellCentres``, ``extractCells``, ``statistics``;
- ``buildCellLocator``, ``buildCentreLocator``, ``outsideBounds``.
"""
from __future__ import annotations

from typing import Optional, Sequence

import numpy as np
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkIdList


# --------------------------------------------------------------------------- polygon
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


def projectWithMatrix(points, matrix, viewport):
    """(x, y, depth) of world ``points``: display pixels and the [0, 1] depth.

    ``matrix``: the camera's composite projection matrix (16 numbers, row major,
    ``camera.GetCompositeProjectionTransformMatrix(aspect, -1, 1)``);
    ``viewport``: (x0, y0, width, height) in display pixels."""
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    m = np.asarray(matrix, dtype=float).reshape(4, 4)
    x0, y0, w, h = (float(v) for v in viewport)
    homo = np.hstack([points, np.ones((len(points), 1))]) @ m.T
    wcol = homo[:, 3]
    wcol = np.where(np.abs(wcol) < 1e-300, 1e-300, wcol)
    ndc = homo[:, :3] / wcol[:, None]
    xs = x0 + (ndc[:, 0] + 1.0) * 0.5 * w
    ys = y0 + (ndc[:, 1] + 1.0) * 0.5 * h
    depth = (ndc[:, 2] + 1.0) * 0.5
    return xs, ys, depth


# --------------------------------------------------------------------------- cells
def cellCentres(dataset) -> np.ndarray:
    """(n, 3) cell centres of ``dataset`` (no vertex cells)."""
    from vtkmodules.vtkFiltersCore import vtkCellCenters
    filt = vtkCellCenters()
    filt.SetInputData(dataset)
    filt.VertexCellsOff()
    filt.Update()
    points = filt.GetOutput().GetPoints()
    if points is None:
        return np.zeros((0, 3))
    return vtk_to_numpy(points.GetData()).astype(float).reshape(-1, 3)


def extractCells(dataset, cellIds):
    """A detached ``vtkUnstructuredGrid`` of the given cells (every field kept)."""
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


_HIDDEN = ('vtkOriginalCellIds', 'vtkOriginalPointIds', 'vtkGhostType', 'vtkValidPointMask')


def visibleArrays(data):
    for i in range(data.GetNumberOfArrays()):
        array = data.GetArray(i)       # None for non-numeric (string) arrays
        if array is not None and array.GetName() and array.GetName() not in _HIDDEN:
            yield array


def statistics(dataset) -> list:
    """[(name, where, n, min, mean, max)] of every field (vector magnitudes)."""
    out = []
    for where, data in (('cell', dataset.GetCellData()), ('point', dataset.GetPointData())):
        for array in visibleArrays(data):
            if array.GetNumberOfTuples() == 0:
                continue
            values = vtk_to_numpy(array).astype(float)
            if values.ndim > 1:
                values = np.sqrt((values ** 2).sum(axis=1))
            out.append((array.GetName(), where, int(values.size), float(values.min()),
                        float(values.mean()), float(values.max())))
    return out


# --------------------------------------------------------------------------- locators
def outsideBounds(point, bounds) -> bool:
    """True when ``point`` is clearly outside ``bounds`` (a small margin keeps
    points on the boundary for the exact locator test)."""
    if bounds[1] < bounds[0]:
        return True
    span = max(bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4], 0.0)
    margin = span * 1e-6
    for axis in range(3):
        value = float(point[axis])
        if value < bounds[2 * axis] - margin or value > bounds[2 * axis + 1] + margin:
            return True
    return False


def buildCellLocator(dataset):
    """A built ``vtkStaticCellLocator`` over ``dataset``."""
    from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
    locator = vtkStaticCellLocator()
    locator.SetDataSet(dataset)
    locator.BuildLocator()
    return locator


def buildCentreLocator(dataset):
    """(cell centres polydata, built ``vtkPointLocator`` over them) of ``dataset``."""
    from vtkmodules.vtkCommonDataModel import vtkPointLocator
    from vtkmodules.vtkFiltersCore import vtkCellCenters
    centres = vtkCellCenters()
    centres.SetInputData(dataset)
    centres.Update()
    out = centres.GetOutput()
    locator = vtkPointLocator()
    locator.SetDataSet(out)
    locator.BuildLocator()
    return out, locator


def findCell(locator, point) -> int:
    return int(locator.FindCell([float(v) for v in point]))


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
    """Index of the cell / point whose vtkOriginalCellIds / PointIds entry is ``meshId``."""
    data = dataset.GetCellData() if kind == 'cell' else dataset.GetPointData()
    array = data.GetArray('vtkOriginalCellIds' if kind == 'cell' else 'vtkOriginalPointIds')
    if array is None:
        return None
    values = vtk_to_numpy(array)
    hit = np.nonzero(values == int(meshId))[0]
    return int(hit[0]) if hit.size else None


def fieldRowsById(dataset, kind: str, ident: int) -> list:
    """[(name, where, components)] of one cell (``kind`` 'cell') or one node.

    A cell also gets its point fields averaged over its points."""
    rows = []
    if dataset is None:
        return rows
    ident = int(ident)
    if kind == 'cell':
        if not 0 <= ident < dataset.GetNumberOfCells():
            return rows
        for array in visibleArrays(dataset.GetCellData()):
            rows.append((array.GetName(), 'cell', tuple(array.GetTuple(ident))))
        cell = dataset.GetCell(ident)
        n = cell.GetNumberOfPoints()
        for array in visibleArrays(dataset.GetPointData()):
            if n == 0:
                continue
            nc = array.GetNumberOfComponents()
            comps = [0.0] * nc
            for i in range(n):
                t = array.GetTuple(cell.GetPointId(i))
                for k in range(nc):
                    comps[k] += t[k] / n
            rows.append((array.GetName(), 'point', tuple(comps)))
        return rows
    if not 0 <= ident < dataset.GetNumberOfPoints():
        return rows
    for array in visibleArrays(dataset.GetPointData()):
        rows.append((array.GetName(), 'point', tuple(array.GetTuple(ident))))
    return rows


def appendCells(pieces):
    """One detached grid of the ``pieces`` (None for none; the piece itself for one)."""
    if not pieces:
        return None
    if len(pieces) == 1:
        return pieces[0]
    from vtkmodules.vtkFiltersCore import vtkAppendFilter
    append = vtkAppendFilter()
    for piece in pieces:
        append.AddInputData(piece)
    append.Update()
    out = append.GetOutput()
    copy = type(out)()
    copy.DeepCopy(out)
    return copy


def surfaceOf(data):
    """A polydata with polygons for ``data`` (a patch may come as polydata, a
    multiblock or an unstructured grid).  Used on patch surfaces, not volumes."""
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    if isinstance(data, vtkPolyData):
        return data
    from vtkmodules.vtkFiltersGeometry import vtkCompositeDataGeometryFilter, vtkDataSetSurfaceFilter
    f = vtkCompositeDataGeometryFilter() if data.IsA('vtkCompositeDataSet') else vtkDataSetSurfaceFilter()
    f.SetInputData(data)
    f.Update()
    return f.GetOutput()


def pointToCellData(data):
    """``data`` with its point arrays averaged onto its cells."""
    from vtkmodules.vtkFiltersCore import vtkPointDataToCellData
    f = vtkPointDataToCellData()
    f.SetInputData(data)
    f.Update()
    return f.GetOutput()
