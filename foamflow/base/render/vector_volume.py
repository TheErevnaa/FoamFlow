#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Arrows on a regular grid through the volume (GH R4V: V-P10).

``gridShape`` picks the grid in a box: cubic cells where the box allows,
at most ``budget`` points (the item's arrow budget, as on a surface).
``probeGrid`` puts one point at the centre of each grid cell, probes the
internal mesh there (vtkProbeFilter: the field interpolated in the cell
that holds the point) and keeps only the points that fall inside the mesh,
so every arrow shows the field where it stands.

No Qt here; numpy and VTK only, so the grid is probed in the VTK worker.
"""

from __future__ import annotations

import math

import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkIdList, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkPolyData

_VALID = 'vtkValidPointMask'


def boxOf(bounds):
    """(xmin, ymin, zmin, xmax, ymax, zmax) of VTK ``bounds`` (xmin, xmax, ...)."""
    b = [float(v) for v in bounds]
    return (b[0], b[2], b[4], b[1], b[3], b[5])


def validBox(box) -> bool:
    """Six finite numbers with min <= max on every axis and some extent."""
    try:
        values = [float(v) for v in box]
    except (TypeError, ValueError):
        return False
    if len(values) != 6 or not all(math.isfinite(v) for v in values):
        return False
    lo, hi = values[:3], values[3:]
    return all(a <= b for a, b in zip(lo, hi)) and any(b > a for a, b in zip(lo, hi))


def gridShape(box, budget: int):
    """(nx, ny, nz) grid cells in ``box`` with near-cubic cells and at most
    ``budget`` points; a flat axis gets one layer."""
    budget = max(1, int(budget))
    lengths = [max(0.0, float(box[i + 3]) - float(box[i])) for i in range(3)]
    live = [length for length in lengths if length > 0.0]
    if not live:
        return (1, 1, 1)
    measure = math.prod(live)
    h = (measure / budget) ** (1.0 / len(live))
    shape = [max(1, int(round(length / h))) if length > 0.0 else 1 for length in lengths]
    # rounding may overshoot: take a layer off the axis with the most until it fits
    while math.prod(shape) > budget:
        axis = max(range(3), key=lambda i: (shape[i], lengths[i]))
        if shape[axis] == 1:
            break
        shape[axis] -= 1
    return tuple(shape)


def gridPoints(box, shape) -> np.ndarray:
    """(nx*ny*nz, 3) cell centres of the ``shape`` grid in ``box``, x fastest."""
    axes = []
    for i in range(3):
        lo, hi, n = float(box[i]), float(box[i + 3]), int(shape[i])
        axes.append(lo + (np.arange(n) + 0.5) * (hi - lo) / n)
    z, y, x = np.meshgrid(axes[2], axes[1], axes[0], indexing='ij')
    return np.column_stack((x.ravel(), y.ravel(), z.ravel()))


def _probeSource(mesh, vectorArray):
    """A shallow copy of ``mesh`` with one association only: its point data
    when that carries ``vectorArray`` (interpolated in the cell), else its
    cell data (the value of the cell).  vtkProbeFilter writes both into the
    output point data, and the OpenFOAM reader names them alike."""
    source = mesh.NewInstance()
    source.ShallowCopy(mesh)
    if vectorArray and source.GetPointData().GetArray(vectorArray) is not None:
        source.GetCellData().Initialize()
    elif vectorArray and source.GetCellData().GetArray(vectorArray) is not None:
        source.GetPointData().Initialize()
    else:
        source.GetCellData().Initialize()
    return source


def probeGrid(mesh, box, budget: int, vectorArray: str = None):
    """vtkPolyData of the grid points in ``box`` that lie inside ``mesh``,
    each with the mesh fields probed at its position; None without a mesh."""
    from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
    from vtkmodules.vtkFiltersCore import vtkProbeFilter
    if mesh is None or mesh.GetNumberOfCells() == 0 or not validBox(box):
        return None
    xyz = gridPoints(box, gridShape(box, budget))
    grid = vtkPolyData()
    points = vtkPoints()
    points.SetDataTypeToDouble()
    points.SetData(numpy_to_vtk(np.ascontiguousarray(xyz), deep=True))
    grid.SetPoints(points)

    probe = vtkProbeFilter()
    probe.SetInputData(grid)
    probe.SetSourceData(_probeSource(mesh, vectorArray))
    probe.SetCellLocatorPrototype(vtkStaticCellLocator())
    probe.PassPointArraysOff()
    probe.PassCellArraysOff()
    probe.PassFieldArraysOff()
    probe.Update()
    probed = probe.GetOutput()

    mask = probed.GetPointData().GetArray(_VALID)
    inside = (np.flatnonzero(vtk_to_numpy(mask)) if mask is not None
              else np.arange(probed.GetNumberOfPoints()))
    probed.GetPointData().RemoveArray(_VALID)

    out = vtkPolyData()
    kept = vtkPoints()
    kept.SetDataTypeToDouble()
    kept.SetData(numpy_to_vtk(np.ascontiguousarray(xyz[inside]), deep=True))
    out.SetPoints(kept)
    ids = vtkIdList()
    ids.SetNumberOfIds(len(inside))
    for j, i in enumerate(inside.tolist()):
        ids.SetId(j, i)
    out.GetPointData().CopyAllocate(probed.GetPointData(), len(inside))
    out.GetPointData().CopyData(probed.GetPointData(), ids, 0)
    return out


class VolumeGridSampler:
    """``probeGrid`` cached on the mesh object, its modification time, the box
    and the budget: a redraw with nothing changed does not probe again.
    ``sample`` always returns polydata: empty without a mesh or a valid box
    (no arrows, never the surface's arrows instead)."""

    def __init__(self):
        self._key = None
        self._result = None
        self._mesh = None

    def sample(self, mesh, box, budget: int, vectorArray: str = None):
        box = tuple(float(v) for v in box) if validBox(box) else None
        key = (id(mesh), mesh.GetMTime() if mesh is not None else 0, box,
               int(budget), vectorArray)
        if key != self._key or self._result is None:
            found = probeGrid(mesh, box, budget, vectorArray) if box is not None else None
            self._result = found if found is not None else vtkPolyData()
            self._key = key
            self._mesh = mesh   # hold the mesh so id() stays unique
        return self._result
