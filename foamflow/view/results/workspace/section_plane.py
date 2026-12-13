#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Section-plane maths: pure Python + numpy, no Qt, no VTK.

A :class:`SectionPlane` is a unit normal, a fixed reference point and a signed
offset ``d`` along the normal, so the plane's origin is ``ref + d * normal``.
Dragging, stepping and sweeping change ``d`` and leave ``ref`` alone, which is
what lets an offset range and a slider stay stable while the plane moves.

Bounds are VTK ordered, ``(xmin, xmax, ymin, ymax, zmin, zmax)``.

Ported in spirit from FoamMesh ``core/section/plane_state.py`` (fixed reference
plus offset; flip; ``rotated_normal``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

_EPS = 1e-12
_AXES = {'x': (1.0, 0.0, 0.0), 'y': (0.0, 1.0, 0.0), 'z': (0.0, 0.0, 1.0)}


def _vec(value, name):
    try:
        arr = np.asarray(value, dtype=float).reshape(3)
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be three numbers, got {value!r}')
    if not np.all(np.isfinite(arr)):
        raise ValueError(f'{name} must be finite, got {value!r}')
    return arr


def _unit(value, name='normal'):
    arr = _vec(value, name)
    length = float(np.linalg.norm(arr))
    if length < _EPS:
        raise ValueError(f'{name} must not be zero')
    return arr / length


def _tup(arr):
    return (float(arr[0]), float(arr[1]), float(arr[2]))


def _local_basis(normal):
    """``(u, v, n)``: u is the world axis least aligned with n, made in-plane."""
    n = _unit(normal)
    axis = min(range(3), key=lambda i: (abs(n[i]), i))
    e = np.zeros(3)
    e[axis] = 1.0
    u = e - float(e @ n) * n
    u = u / np.linalg.norm(u)
    v = np.cross(n, u)
    return u, v, n


def _rotate(vector, axis, degrees):
    """Right-handed rotation of ``vector`` about the unit ``axis`` (Rodrigues)."""
    a = math.radians(degrees)
    c, s = math.cos(a), math.sin(a)
    return (vector * c + np.cross(axis, vector) * s
            + axis * float(axis @ vector) * (1.0 - c))


@dataclass(frozen=True)
class SectionPlane:
    normal: tuple          # unit normal
    ref: tuple             # fixed reference point
    d: float = 0.0         # signed offset along normal from ref

    def origin(self):
        n = np.asarray(self.normal, dtype=float)
        r = np.asarray(self.ref, dtype=float)
        return _tup(r + self.d * n)

    @classmethod
    def from_origin_normal(cls, origin, normal):
        """Plane through ``origin``; ``ref`` is the origin, ``d`` is 0.

        Raises ValueError for a (near) zero normal.
        """
        o = _vec(origin, 'origin')
        return cls(_tup(_unit(normal)), _tup(o), 0.0)

    def offset_by(self, delta):
        """Moved ``delta`` along the normal (ref unchanged)."""
        return SectionPlane(self.normal, self.ref, float(self.d) + float(delta))

    def flipped(self):
        """The same geometric plane with the normal negated.

        The origin is unchanged: ``ref`` stays and ``d`` is negated, because the
        offset is measured along the (now reversed) normal.
        """
        return SectionPlane(tuple(-v for v in self.normal), self.ref,
                            -float(self.d))

    def aligned(self, axis):
        """Preset: normal along world ``'x'|'y'|'z'`` through the current origin."""
        key = str(axis).lower()
        if key not in _AXES:
            raise ValueError(f'axis must be x, y or z, got {axis!r}')
        return SectionPlane.from_origin_normal(self.origin(), _AXES[key])

    def rotated(self, tilt_deg, turn_deg):
        """Rotate the normal about the (unchanged) origin.

        Convention: with ``(u, v, n)`` the right-handed frame of the current
        normal (u is the world axis least aligned with n, projected into the
        plane; v = n x u), the normal is first tilted ``tilt_deg`` about the
        in-plane axis u, then turned ``turn_deg`` about the ORIGINAL normal n.
        Both are right-handed. ``rotated(0, 0)`` is the identity (the same plane
        and the same origin).
        """
        u, _v, n = _local_basis(self.normal)
        tilted = _rotate(n, u, float(tilt_deg))
        turned = _rotate(tilted, n, float(turn_deg))
        return SectionPlane.from_origin_normal(self.origin(), turned)

    def to_strings(self):
        """The PlaneScaffold string fields, ``f'{v:.12g}'`` each."""
        o = self.origin()
        n = self.normal
        out = {}
        for key, vals in (('origin', o), ('normal', n)):
            for axis, v in zip('XYZ', vals):
                out[f'{key}{axis}'] = f'{float(v):.12g}'
        return out


def _corners(bounds):
    b = [float(v) for v in bounds]
    if len(b) != 6:
        raise ValueError('bounds must be (xmin, xmax, ymin, ymax, zmin, zmax)')
    return np.array([[b[i], b[2 + j], b[4 + k]]
                     for i in (0, 1) for j in (0, 1) for k in (0, 1)])


def offset_range(plane, bounds):
    """``(dmin, dmax)``: offsets (relative to ``plane.ref``) that still cut bounds."""
    n = np.asarray(plane.normal, dtype=float)
    ref = np.asarray(plane.ref, dtype=float)
    proj = (_corners(bounds) - ref) @ n
    return float(proj.min()), float(proj.max())


def cell_step(bounds, n_cells):
    """Default step, about the median cell span: ``(volume / n_cells) ** (1/3)``.

    Always a positive finite number; a degenerate box or cell count falls back
    to 1/100 of the longest extent (or 1e-3 if the box has no extent at all).
    """
    b = [float(v) for v in bounds]
    ext = [max(b[1] - b[0], 0.0), max(b[3] - b[2], 0.0), max(b[5] - b[4], 0.0)]
    longest = max(ext)
    fallback = longest / 100.0 if longest > 0 else 1e-3
    try:
        n = float(n_cells)
        vol = ext[0] * ext[1] * ext[2]
        if n >= 1 and vol > 0:
            step = (vol / n) ** (1.0 / 3.0)
            if math.isfinite(step) and step > 0:
                return step
    except (TypeError, ValueError):
        pass
    return fallback


def sweep_offsets(plane, bounds, n):
    """``n`` evenly spaced offsets strictly inside ``offset_range``.

    The ends are inset by half a step, so the first and last plane still cut
    material. Offsets are relative to ``plane.ref``, ascending.
    """
    n = int(n)
    if n < 1:
        return []
    lo, hi = offset_range(plane, bounds)
    step = (hi - lo) / n
    return [lo + step * (i + 0.5) for i in range(n)]
