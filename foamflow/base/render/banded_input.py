# -*- coding: utf-8 -*-
"""Input preparation for vtkBandedPolyDataContourFilter (Contour "filled" levels).

vtkBandedPolyDataContourFilter reads the *active point scalars* of its input
(it ignores SetInputArrayToProcess) and is not robust against them:

  * a NaN scalar (probe / sphere / plane points that fall outside the mesh carry
    NaN) makes it dereference an invalid cell/edge table -> native access
    violation (observed on cavity: contour on a sphere, Levels = filled+lines);
  * a multi-component scalar (a vector field such as U) makes it loop forever
    or read out of bounds.

So the banded stage is fed a detached polydata whose active scalars are one
finite component (the magnitude for a vector) and from which every cell that
touches a non-finite point has been dropped.  Returns None when nothing is
left to band (the caller then skips the banded stage instead of crashing).
"""
from __future__ import annotations

import numpy as np

BAND_ARRAY = 'ff_band_scalar'
_VALID_CELL = 'ff_band_valid'


def pointScalars(data, arrayName):
    """The point array ``arrayName`` as a float64 (n,) magnitude, or None."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    if data is None or not hasattr(data, 'GetPointData'):
        return None
    arr = data.GetPointData().GetArray(arrayName)
    if arr is None or arr.GetNumberOfTuples() != data.GetNumberOfPoints():
        return None
    values = np.asarray(vtk_to_numpy(arr), dtype=np.float64)
    if values.ndim == 2:
        values = np.linalg.norm(values, axis=1) if values.shape[1] > 1 else values[:, 0]
    return values


def prepareBandedInput(data, arrayName):
    """Detached, finite, single-component polydata for the banded filter."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkThreshold
    from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter

    values = pointScalars(data, arrayName)
    if values is None or data.GetNumberOfCells() == 0:
        return None
    good = np.isfinite(values)
    if not good.any():
        return None

    work = data.NewInstance() if isinstance(data, vtkPolyData) else vtkPolyData()
    work.ShallowCopy(data)
    scalar = numpy_to_vtk(np.where(good, values, 0.0), deep=True)
    scalar.SetName(BAND_ARRAY)
    work.GetPointData().AddArray(scalar)
    work.GetPointData().SetActiveScalars(BAND_ARRAY)

    if good.all():
        return work

    # cells touching a non-finite point are dropped
    cells = work.GetPolys()
    offsets = vtk_to_numpy(cells.GetOffsetsArray()).astype(np.int64)
    conn = vtk_to_numpy(cells.GetConnectivityArray()).astype(np.int64)
    bad = (~good[conn]).astype(np.int64)
    nBad = np.add.reduceat(bad, offsets[:-1]) if len(offsets) > 1 and len(conn) else np.zeros(0)
    valid = np.zeros(work.GetNumberOfCells(), dtype=np.float64)
    valid[:len(nBad)] = (nBad == 0)
    if work.GetNumberOfPolys() != work.GetNumberOfCells() or not valid.any():
        return None
    flag = numpy_to_vtk(valid, deep=True)
    flag.SetName(_VALID_CELL)
    work.GetCellData().AddArray(flag)
    thresh = vtkThreshold()
    thresh.SetInputData(work)
    thresh.SetInputArrayToProcess(0, 0, 0, 1, _VALID_CELL)   # cell data
    thresh.SetUpperThreshold(0.5)
    thresh.SetThresholdFunction(vtkThreshold.THRESHOLD_UPPER)
    geo = vtkGeometryFilter()
    geo.SetInputConnection(thresh.GetOutputPort())
    geo.Update()
    out = vtkPolyData()
    out.ShallowCopy(geo.GetOutput())
    if out.GetNumberOfCells() == 0:
        return None
    out.GetPointData().SetActiveScalars(BAND_ARRAY)
    return out


def connectBanded(banded, tail, data, arrayName):
    """Feed ``banded`` (a vtkBandedPolyDataContourFilter) from the chain ``tail``
    (an algorithm, or None -> ``data``), through ``prepareBandedInput``.

    Runs the upstream chain (``tail.Update()``) and detaches the result, so
    call it where that Update is going to happen anyway (the filter worker).
    Returns ``banded``, or None when there is nothing finite to band.
    """
    if tail is not None:
        tail.Update()
        source = tail.GetOutputDataObject(0)
    else:
        source = data
    prepared = prepareBandedInput(source, arrayName)
    if prepared is None:
        return None
    banded.SetInputData(prepared)
    return banded
