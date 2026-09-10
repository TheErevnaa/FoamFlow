#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Rigid-body inertia helper presets.

Body models use OpenFOAM's six-value symmetric inertia tensor order:
Ixx, Ixy, Ixz, Iyy, Iyz, Izz.
"""

from __future__ import annotations

from foamflow_core.pfloat import PFloat


def _pf(value: float) -> PFloat:
    return PFloat(str(value))


def boxInertia(mass: float, width: float, height: float, depth: float) -> list[PFloat]:
    _requirePositive(mass, 'mass')
    _requirePositive(width, 'width')
    _requirePositive(height, 'height')
    _requirePositive(depth, 'depth')
    ixx = mass * (height ** 2 + depth ** 2) / 12.0
    iyy = mass * (width ** 2 + depth ** 2) / 12.0
    izz = mass * (width ** 2 + height ** 2) / 12.0
    return [_pf(ixx), _pf(0), _pf(0), _pf(iyy), _pf(0), _pf(izz)]


def sphereInertia(mass: float, radius: float) -> list[PFloat]:
    _requirePositive(mass, 'mass')
    _requirePositive(radius, 'radius')
    value = 2.0 * mass * radius ** 2 / 5.0
    return [_pf(value), _pf(0), _pf(0), _pf(value), _pf(0), _pf(value)]


def cylinderInertia(mass: float, radius: float, length: float, axis: str = 'z') -> list[PFloat]:
    _requirePositive(mass, 'mass')
    _requirePositive(radius, 'radius')
    _requirePositive(length, 'length')
    axial = 0.5 * mass * radius ** 2
    transverse = mass * (3.0 * radius ** 2 + length ** 2) / 12.0
    axis = axis.lower()
    if axis == 'x':
        return [_pf(axial), _pf(0), _pf(0), _pf(transverse), _pf(0), _pf(transverse)]
    if axis == 'y':
        return [_pf(transverse), _pf(0), _pf(0), _pf(axial), _pf(0), _pf(transverse)]
    if axis == 'z':
        return [_pf(transverse), _pf(0), _pf(0), _pf(transverse), _pf(0), _pf(axial)]
    raise ValueError('axis must be x, y, or z')


def diagonalInertia(ixx: float, iyy: float, izz: float) -> list[PFloat]:
    _requirePositive(ixx, 'Ixx')
    _requirePositive(iyy, 'Iyy')
    _requirePositive(izz, 'Izz')
    return [_pf(ixx), _pf(0), _pf(0), _pf(iyy), _pf(0), _pf(izz)]


def movingBoundaryDiagonalInertia(ixx: float, iyy: float, izz: float) -> list[PFloat]:
    _requirePositive(ixx, 'Ixx')
    _requirePositive(iyy, 'Iyy')
    _requirePositive(izz, 'Izz')
    return [_pf(ixx), _pf(iyy), _pf(izz)]


def validateBodyInertia(tensor: list[PFloat]) -> list[str]:
    errors = []
    if len(tensor) != 6:
        return ['Rigid-body inertia must contain 6 symmetric tensor values.']
    labels = ('Ixx', 'Ixy', 'Ixz', 'Iyy', 'Iyz', 'Izz')
    values = []
    for label, value in zip(labels, tensor):
        try:
            values.append(float(value))
        except (TypeError, ValueError):
            errors.append(f'{label} is not numeric.')
    if errors:
        return errors
    for label, value in zip(('Ixx', 'Iyy', 'Izz'), (values[0], values[3], values[5])):
        if value <= 0:
            errors.append(f'{label} must be positive.')
    return errors


def _requirePositive(value: float, name: str) -> None:
    if value <= 0:
        raise ValueError(f'{name} must be positive')
