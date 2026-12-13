#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Tangential arrows on a surface (GH R4V: V-P11).

``TangentialProjector`` removes the part of a vector that is normal to the
surface, point by point, with the surface's own normal at that point:

    U_t = U - (U . n) n

The in-plane projector (filters.makeInPlaneProjector) uses one fixed normal,
so it only works on a flat surface; this one follows walls and curved
surfaces.  Point normals come from vtkPolyDataNormals with splitting off, so
the points (and their ids and data) are those of the input.  A point that
touches no 2D cell has no normal; its vector is passed unchanged.

No Qt here; numpy and VTK only, so the projector runs in the VTK worker.
"""

from __future__ import annotations

import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
from vtkmodules.util.vtkAlgorithm import VTKPythonAlgorithmBase
from vtkmodules.vtkCommonDataModel import vtkDataSet, vtkPolyData

from foamflow.base.render import vector_sampling

#: suffix of the projected array: ``U`` -> ``U_tangential``
SUFFIX = '_tangential'


def tangentialName(vectorArray: str) -> str:
    return f'{vectorArray}{SUFFIX}'


def pointNormals(surface) -> np.ndarray:
    """(N, 3) unit point normals of the polydata ``surface``, one per input
    point; a row of zeros where a point touches no 2D cell."""
    from vtkmodules.vtkFiltersCore import vtkPolyDataNormals
    n = surface.GetNumberOfPoints()
    if n == 0 or surface.GetNumberOfPolys() + surface.GetNumberOfStrips() == 0:
        return np.zeros((n, 3))
    geometry = vtkPolyData()   # geometry only: the normals filter copies no field data
    geometry.SetPoints(surface.GetPoints())
    geometry.SetPolys(surface.GetPolys())
    geometry.SetStrips(surface.GetStrips())
    normals = vtkPolyDataNormals()
    normals.SetInputData(geometry)
    normals.SplittingOff()          # keep the input points (ids and count)
    normals.ConsistencyOn()
    normals.NonManifoldTraversalOn()
    normals.AutoOrientNormalsOff()
    normals.ComputePointNormalsOn()
    normals.ComputeCellNormalsOff()
    normals.Update()
    out = normals.GetOutput()
    array = out.GetPointData().GetNormals()
    if array is None or out.GetNumberOfPoints() != n:
        return np.zeros((n, 3))
    values = vtk_to_numpy(array).astype(np.float64).reshape(-1, 3)
    # points no 2D cell uses get no normal (vtkPolyDataNormals leaves them
    # at an arbitrary value): zero them, so their vectors pass unchanged
    used = np.zeros(n, dtype=bool)
    for cells in (surface.GetPolys(), surface.GetStrips()):
        if cells is not None and cells.GetNumberOfCells():
            used[vtk_to_numpy(cells.GetConnectivityArray()).astype(np.int64)] = True
    values[~used] = 0.0
    length = np.linalg.norm(values, axis=1)
    good = length > 0.0
    values[good] /= length[good, None]
    values[~good] = 0.0
    return values


def tangential(vectors: np.ndarray, normals: np.ndarray) -> np.ndarray:
    """U - (U . n) n, row by row (``normals`` unit length or zero)."""
    dot = np.einsum('ij,ij->i', vectors, normals)
    return vectors - dot[:, None] * normals


class TangentialProjector(VTKPythonAlgorithmBase):
    """Adds ``<vectorArray>_tangential`` to the point data of a surface.

    The output is the input surface (shallow copy) with one more array; a
    dataset that is not polydata is first reduced to its outer surface.
    The normals are cached on the geometry: a time step that changes only the
    field values reuses them."""

    def __init__(self, vectorArray: str = 'U'):
        VTKPythonAlgorithmBase.__init__(self, nInputPorts=1, inputType='vtkDataSet',
                                        nOutputPorts=1, outputType='vtkPolyData')
        self._vectorArray = vectorArray
        self._normalsKey = None
        self._normals = None
        self._points = None

    def SetVectorArray(self, name):
        if name != self._vectorArray:
            self._vectorArray = name
            self.Modified()

    def GetVectorArray(self):
        return self._vectorArray

    def GetResultArrayName(self):
        return tangentialName(self._vectorArray)

    def SetInputData(self, data):
        self.SetInputDataObject(0, data)

    def GetOutput(self):
        return self.GetOutputDataObject(0)

    def _normalsOf(self, surface):
        points = surface.GetPoints()
        key = (id(points), points.GetMTime() if points is not None else 0,
               surface.GetNumberOfPoints(), surface.GetNumberOfCells(),
               surface.GetPolys().GetMTime() if surface.GetPolys() is not None else 0)
        if key != self._normalsKey or self._normals is None:
            self._normals = pointNormals(surface)
            self._normalsKey = key
            self._points = points   # hold the points so id() stays unique
        return self._normals

    def RequestData(self, request, inInfo, outInfo):
        inp = vtkDataSet.GetData(inInfo[0])
        out = vtkPolyData.GetData(outInfo)
        if inp is None:
            return 1
        surface = vector_sampling.asSurface(inp)
        out.ShallowCopy(surface)
        source = surface.GetPointData().GetArray(self._vectorArray)
        if source is None or source.GetNumberOfComponents() != 3 \
                or surface.GetNumberOfPoints() == 0:
            return 1
        vectors = vtk_to_numpy(source).astype(np.float64).reshape(-1, 3)
        projected = tangential(vectors, self._normalsOf(surface))
        if source.GetDataType() == 10:
            projected = projected.astype(np.float32)
        array = numpy_to_vtk(np.ascontiguousarray(projected), deep=True)
        array.SetName(tangentialName(self._vectorArray))
        out.GetPointData().AddArray(array)
        return 1
