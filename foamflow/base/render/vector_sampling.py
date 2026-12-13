#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Arrow sampling for the vectors graphic (GH RV: V-P1, V-P2, V-P3).

``sampleByArea`` places arrows uniformly by area on the 2D cells of a
surface and gives each arrow the point data interpolated at its own
position (barycentric on the triangles, the same linear interpolation the
surface is drawn with).  It replaces the delegation of the "uniform spatial"
modes to vtkMaskPoints: VTK 9.6's UNIFORM_SPATIAL_SURFACE put the data of
input points 0..N-1 on N randomly placed points, so arrows did not show the
field where they stood (INS-V V-01).

``strideIds`` takes every Nth point over the whole surface and then thins
the result evenly to the budget; vtkMaskPoints stopped at the budget, so a
capped stride covered only the first ids, a strip of the surface (V-02).

No Qt here; numpy and VTK only, so the sampler runs in the VTK worker.
"""

from __future__ import annotations

import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkDataArray, vtkIdList, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkPolyData

#: sampling modes stored in DisplayItem.properties['vector.sampling']
UNIFORM = 'uniform'     # uniform by area, fixed seed (the default for new items)
RANDOM = 'random'       # by point id (the legacy default of stored items)
STRIDE = 'stride'       # every Nth point, then thinned evenly
VOLUME = 'volume'       # GH R4V V-P10: a grid in a box through the volume (vector_volume)
MODES = (UNIFORM, RANDOM, STRIDE, VOLUME)

#: the seed "uniform" uses while the user did not type one; fixed, so the
#: arrows stand at the same places on every time step and every save
DEFAULT_SEED = 1


def strideIds(n: int, stride: int, offset: int, budget: int) -> np.ndarray:
    """Every ``stride``-th id of ``n`` from ``offset``, thinned evenly to at
    most ``budget`` ids (sorted, distinct)."""
    ids = np.arange(max(0, int(offset)), int(n), max(1, int(stride)), dtype=np.int64)
    budget = max(0, int(budget))
    if len(ids) <= budget:
        return ids
    if budget == 0:
        return ids[:0]
    pick = (np.arange(budget, dtype=np.int64) * len(ids)) // budget
    return ids[pick]


def asSurface(data):
    """``data`` itself when it is polydata, else its outer surface (polydata
    with its own point ids and point data)."""
    if data is None or isinstance(data, vtkPolyData):
        return data
    from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
    geo = vtkGeometryFilter()
    geo.SetInputData(data)
    geo.Update()
    return geo.GetOutput()


def _triangles(data):
    """(points (N, 3) float64, triangles (T, 3) int64) of the 2D cells of the
    polydata ``data``; point ids are those of ``data``.  None when it has no
    2D cell."""
    from vtkmodules.vtkFiltersCore import vtkTriangleFilter
    if data.GetNumberOfPolys() + data.GetNumberOfStrips() == 0 or data.GetPoints() is None:
        return None
    surface = vtkPolyData()
    surface.SetPoints(data.GetPoints())
    surface.SetPolys(data.GetPolys())
    surface.SetStrips(data.GetStrips())
    tri = vtkTriangleFilter()
    tri.SetInputData(surface)
    tri.PassVertsOff()
    tri.PassLinesOff()
    tri.Update()
    out = tri.GetOutput()
    polys = out.GetPolys()
    if polys is None or polys.GetNumberOfCells() == 0:
        return None
    conn = vtk_to_numpy(polys.GetConnectivityArray()).astype(np.int64)
    offsets = vtk_to_numpy(polys.GetOffsetsArray()).astype(np.int64)
    if not (np.diff(offsets) == 3).all():
        return None
    pts = vtk_to_numpy(out.GetPoints().GetData()).astype(np.float64)
    return pts, conn.reshape(-1, 3)


class AreaSampler:
    """Uniform-by-area arrow positions on a surface, cached on the geometry:
    a time step that changes only the field values reuses the positions."""

    def __init__(self):
        self._geomKey = None
        self._geom = None
        self._sampleKey = None
        self._sample = None
        self._points = None

    def _geometry(self, data):
        points = data.GetPoints() if hasattr(data, 'GetPoints') else None
        key = (id(points), points.GetMTime() if points is not None else 0,
               data.GetNumberOfPoints(), data.GetNumberOfCells())
        if key != self._geomKey or self._geom is None:
            tris = _triangles(data)
            if tris is None:
                self._geom = False
            else:
                pts, tri = tris
                p0, p1, p2 = pts[tri[:, 0]], pts[tri[:, 1]], pts[tri[:, 2]]
                area = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
                self._geom = (pts, tri, np.cumsum(area))
            self._geomKey = key
            self._sampleKey = None
            self._points = points   # hold the points so id() stays unique
        return self._geom or None

    def sample(self, data, budget: int, seed: int):
        """(triangle ids, barycentric weights (k, 3), positions (k, 3)) or None
        when ``data`` has no 2D cell with area."""
        geom = self._geometry(data)
        if geom is None:
            return None
        pts, tri, cum = geom
        total = float(cum[-1]) if len(cum) else 0.0
        if not total > 0.0 or budget <= 0:
            return None
        key = (int(budget), int(seed))
        if key != self._sampleKey:
            rng = np.random.default_rng(int(seed))
            k = int(budget)
            # stratified over the cumulative area: one arrow in each 1/k of it
            u = (np.arange(k) + rng.random(k)) / k * total
            t = np.minimum(np.searchsorted(cum, u, side='right'), len(cum) - 1)
            r1, r2 = rng.random(k), rng.random(k)
            s = np.sqrt(r1)
            w = np.stack((1.0 - s, s * (1.0 - r2), s * r2), axis=1)
            corners = tri[t]
            pos = (w[:, 0:1] * pts[corners[:, 0]] + w[:, 1:2] * pts[corners[:, 1]]
                   + w[:, 2:3] * pts[corners[:, 2]])
            self._sample = (corners, w, pos)
            self._sampleKey = key
        return self._sample


def sampleByArea(data, budget: int, seed: int, sampler: AreaSampler = None):
    """vtkPolyData of ``budget`` points placed uniformly by area on the 2D
    cells of ``data``, each with the point data interpolated at its position;
    None when ``data`` has no 2D cell with area (the caller falls back)."""
    sampler = sampler or AreaSampler()
    data = asSurface(data)
    found = sampler.sample(data, budget, seed)
    if found is None:
        return None
    corners, w, pos = found
    out = vtkPolyData()
    pts = vtkPoints()
    src = data.GetPoints()
    pts.SetDataType(src.GetDataType() if src is not None else 11)
    pts.SetData(_asVtk(pos, src.GetData() if src is not None else None))
    out.SetPoints(pts)

    # every array first gets the value of the nearest corner (any type), then
    # the numeric ones are replaced by the interpolated value
    inPD, outPD = data.GetPointData(), out.GetPointData()
    nearest = corners[np.arange(len(corners)), np.argmax(w, axis=1)]
    idList = vtkIdList()
    idList.SetNumberOfIds(len(nearest))
    for j, i in enumerate(nearest.tolist()):
        idList.SetId(j, i)
    outPD.CopyAllocate(inPD, len(nearest))
    outPD.CopyData(inPD, idList, 0)
    for index in range(outPD.GetNumberOfArrays()):
        array = outPD.GetArray(index)
        name = array.GetName() if array is not None else None
        source = inPD.GetArray(name) if name else None
        if not isinstance(source, vtkDataArray) or not _interpolable(source):
            continue
        values = vtk_to_numpy(source).astype(np.float64).reshape(-1, source.GetNumberOfComponents())
        mixed = (w[:, 0:1] * values[corners[:, 0]] + w[:, 1:2] * values[corners[:, 1]]
                 + w[:, 2:3] * values[corners[:, 2]])
        replaced = _asVtk(mixed, source)
        replaced.SetName(name)
        outPD.AddArray(replaced)   # same name: replaced in place, attributes kept
    return out


def _interpolable(array) -> bool:
    # float and double only; ids, labels and flags keep the nearest corner
    return array.GetDataType() in (10, 11)


def _asVtk(values, like):
    values = np.ascontiguousarray(values)
    if like is not None and like.GetDataType() == 10:
        values = values.astype(np.float32)
    array = numpy_to_vtk(values, deep=True)
    return array


def seededIds(n: int, budget: int, seed: int) -> np.ndarray:
    """``budget`` distinct sorted point ids out of ``n``, drawn with ``seed``
    (the fallback when a dataset has no 2D cells: arrows on its own points)."""
    k = max(0, min(int(budget), int(n)))
    if k == 0:
        return np.empty(0, dtype=np.int64)
    rng = np.random.default_rng(int(seed))
    return np.sort(rng.choice(int(n), size=k, replace=False)).astype(np.int64)
