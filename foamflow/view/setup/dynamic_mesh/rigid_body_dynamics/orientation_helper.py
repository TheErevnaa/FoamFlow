#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Rigid-body orientation helper presets."""

from __future__ import annotations

import math

from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat


def identityOrientation() -> list[PFloat]:
    return _matrixToPfloat([
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ])


def axisAngleOrientation(axis: Vector, angleRadians: float) -> list[PFloat]:
    x, y, z = axis.toFloatList()
    mag = math.sqrt(x * x + y * y + z * z)
    if mag == 0:
        raise ValueError('axis must be non-zero')
    x, y, z = x / mag, y / mag, z / mag
    c = math.cos(angleRadians)
    s = math.sin(angleRadians)
    t = 1.0 - c
    return _matrixToPfloat([
        [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
        [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
        [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
    ])


def validateOrientation(matrix: list[PFloat], tolerance: float = 1e-6) -> list[str]:
    if len(matrix) != 9:
        return ['Orientation must contain 9 matrix values.']
    try:
        rows = [
            [float(matrix[0]), float(matrix[1]), float(matrix[2])],
            [float(matrix[3]), float(matrix[4]), float(matrix[5])],
            [float(matrix[6]), float(matrix[7]), float(matrix[8])],
        ]
    except (TypeError, ValueError):
        return ['Orientation contains a non-numeric value.']

    errors = []
    for index, row in enumerate(rows):
        norm = math.sqrt(sum(v * v for v in row))
        if abs(norm - 1.0) > tolerance:
            errors.append(f'Orientation row {index + 1} is not unit length.')

    for i in range(3):
        for j in range(i + 1, 3):
            dot = sum(rows[i][k] * rows[j][k] for k in range(3))
            if abs(dot) > tolerance:
                errors.append(f'Orientation rows {i + 1} and {j + 1} are not orthogonal.')

    det = (
        rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
        - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
        + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0])
    )
    if abs(det - 1.0) > tolerance:
        errors.append('Orientation determinant must be near +1.')
    return errors


def _matrixToPfloat(rows: list[list[float]]) -> list[PFloat]:
    return [PFloat(str(value)) for row in rows for value in row]
