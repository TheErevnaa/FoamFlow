#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results > Plots: the trajectory of a massless particle from a seed point
(PLOT-20), for "Along a curve" to sample along.

``tracePathline`` integrates the velocity field of one written time with
``vtkStreamTracer`` (Runge-Kutta 4-5): in a steady (or frozen) flow this is
the pathline a particle released at the seed follows. The points come back
in the order a particle passes them (upstream end first when tracing both
ways) and thinned to at most ``maxPoints``, so the curve's table stays
readable; the curve is then sampled as a polyline.
"""
from __future__ import annotations

import numpy as np

DIRECTIONS = (('forward', 'Downstream of the seed'), ('backward', 'Upstream of the seed'),
              ('both', 'Both ways (through the seed)'))


def _pointVectors(dataset, field: str):
    """``dataset`` with ``field`` as point data (cell data is averaged to the points)."""
    from vtkmodules.vtkFiltersCore import vtkCellDataToPointData
    pd_ = dataset.GetPointData()
    if pd_ is not None and pd_.GetArray(field) is not None:
        return dataset
    cd = dataset.GetCellData()
    if cd is None or cd.GetArray(field) is None:
        raise ValueError(f'Field "{field}" is not in the data at this time')
    c2p = vtkCellDataToPointData()
    c2p.SetInputData(dataset)
    c2p.PassCellDataOn()
    c2p.Update()
    return c2p.GetOutput()


def _length(dataset) -> float:
    b = dataset.GetBounds()
    return float(np.linalg.norm([b[1] - b[0], b[3] - b[2], b[5] - b[4]]))


def _thin(points: np.ndarray, maxPoints: int) -> np.ndarray:
    if len(points) <= maxPoints:
        return points
    index = np.unique(np.round(np.linspace(0, len(points) - 1, maxPoints)).astype(int))
    return points[index]


def tracePathline(dataset, seed, field: str = 'U', direction: str = 'forward',
                  maxLength: float | None = None, maxPoints: int = 200) -> np.ndarray:
    """``(n, 3)`` points of the trajectory through ``seed`` in ``dataset``'s
    ``field``. Raises ValueError when the seed is outside the mesh or the
    trajectory has fewer than two points (a stagnant seed)."""
    from vtkmodules.vtkFiltersFlowPaths import vtkStreamTracer
    from vtkmodules.util.numpy_support import vtk_to_numpy
    if direction not in ('forward', 'backward', 'both'):
        raise ValueError(f'direction must be forward, backward or both, got {direction!r}')
    seed = np.asarray(seed, dtype=float).reshape(3)
    data = _pointVectors(dataset, field)
    from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
    locator = vtkStaticCellLocator()
    locator.SetDataSet(data)
    locator.BuildLocator()
    if locator.FindCell(list(seed)) < 0:
        b = data.GetBounds()
        raise ValueError('The seed point {0} is outside the mesh (x {1:g}..{2:g}, y {3:g}..{4:g}, '
                         'z {5:g}..{6:g})'.format(tuple(float(v) for v in seed), *b))
    tracer = vtkStreamTracer()
    tracer.SetInputData(data)
    tracer.SetInputArrayToProcess(0, 0, 0, 0, field)
    tracer.SetStartPosition(*seed)
    tracer.SetIntegratorTypeToRungeKutta45()
    tracer.SetIntegrationDirection({'forward': 0, 'backward': 1, 'both': 2}[direction])
    length = maxLength if maxLength and maxLength > 0 else 4.0 * _length(data)
    tracer.SetMaximumPropagation(length)
    tracer.SetInitialIntegrationStep(0.2)
    tracer.SetMinimumIntegrationStep(0.01)
    tracer.SetMaximumIntegrationStep(0.5)
    tracer.SetIntegrationStepUnit(vtkStreamTracer.CELL_LENGTH_UNIT)
    tracer.SetMaximumNumberOfSteps(20000)
    tracer.SetTerminalSpeed(1e-12)
    tracer.Update()
    out = tracer.GetOutput()
    lines = out.GetLines()
    if out.GetNumberOfPoints() < 2 or lines is None or lines.GetNumberOfCells() == 0:
        raise ValueError('The trajectory from this seed has no length: the velocity there is '
                         'zero or it leaves the mesh at once')
    pts = vtk_to_numpy(out.GetPoints().GetData()).astype(float)
    polylines = []
    lines.InitTraversal()
    from vtkmodules.vtkCommonCore import vtkIdList
    ids = vtkIdList()
    while lines.GetNextCell(ids):
        polylines.append(np.array([ids.GetId(i) for i in range(ids.GetNumberOfIds())], dtype=int))
    if direction == 'both' and len(polylines) == 2:
        # the tracer writes the forward part, then the backward part, each from the seed
        back, fwd = (polylines[1], polylines[0])
        order = np.concatenate([back[::-1], fwd[1:]])
    else:
        order = np.concatenate(polylines)
    path = pts[order]
    keep = np.ones(len(path), dtype=bool)
    keep[1:] = np.linalg.norm(np.diff(path, axis=0), axis=1) > 0
    path = path[keep]
    if len(path) < 2:
        raise ValueError('The trajectory from this seed has no length')
    return _thin(path, max(2, int(maxPoints)))
