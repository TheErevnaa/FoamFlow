#!/usr/bin/env python
# -*- coding: utf-8 -*-


import numpy as np

from vtkmodules.util import numpy_support
from vtkmodules.vtkCommonCore import vtkDataArray, vtkMath
from vtkmodules.vtkCommonDataModel import vtkDataSet

from foamflow.base.constants import VectorComponent
from foamflow.base.field import Field
from foamflow.openfoam.solver_field import getSolverFieldName


def getVectorRange(dataSet: vtkDataSet, field: Field, vectorComponent: VectorComponent, useNodeValues: bool) -> tuple[float, float]:
    solverFieldName = getSolverFieldName(field)
    if useNodeValues:
        vectors: vtkDataArray = dataSet.GetPointData().GetVectors(solverFieldName)
    else:
        vectors: vtkDataArray = dataSet.GetCellData().GetVectors(solverFieldName)

    if not vectors:
        return vtkMath.Nan(), vtkMath.Nan()

    if vectorComponent == VectorComponent.MAGNITUDE:
        # R11.14 A2.4 P1: numpy instead of a vtkArrayCalculator on the window
        # thread.  Same numbers: |v| in double, NaN and inf results replaced by
        # 0.0 (the calculator's ReplaceInvalidValuesOn / SetReplacementValue(0)),
        # the range taken by VTK's own GetRange.
        return magnitudeRange(vectors)

    elif vectorComponent == VectorComponent.X:
        return vectors.GetRange(0)
    elif vectorComponent == VectorComponent.Y:
        return vectors.GetRange(1)
    elif vectorComponent == VectorComponent.Z:
        return vectors.GetRange(2)


def magnitudeRange(vectors: vtkDataArray) -> tuple[float, float]:
    """Range of ``|v|`` as ``vtkArrayCalculator('mag(v)')`` with invalid values 0.0 gave it."""
    if vectors.GetNumberOfTuples() == 0:     # the calculator wrote no array: no range
        return vtkMath.Nan(), vtkMath.Nan()
    values = numpy_support.vtk_to_numpy(vectors)
    if values.ndim == 1:
        values = values.reshape(-1, 1)
    values = values.astype(np.float64, copy=False)
    squares = values[:, 0] * values[:, 0]
    for k in range(1, values.shape[1]):
        squares = squares + values[:, k] * values[:, k]
    with np.errstate(invalid='ignore', over='ignore'):
        magnitude = np.sqrt(squares)
    magnitude[~np.isfinite(magnitude)] = 0.0
    result = numpy_support.numpy_to_vtk(np.ascontiguousarray(magnitude), deep=1)
    return result.GetRange()


def getScalarRange(dataSet: vtkDataSet, field: Field, useNodeValues: bool) -> tuple[float, float]:
    solverFieldName = getSolverFieldName(field)
    if useNodeValues:
        scalars: vtkDataArray = dataSet.GetPointData().GetScalars(solverFieldName)
    else:
        scalars: vtkDataArray = dataSet.GetCellData().GetScalars(solverFieldName)

    if scalars:
        return scalars.GetRange()
    else:
        return vtkMath.Nan(), vtkMath.Nan()

