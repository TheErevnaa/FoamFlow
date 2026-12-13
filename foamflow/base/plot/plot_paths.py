#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-30 backends for the new plot kinds (no Qt): curve, wall-around-patch,
particle histogram.

* ``curvePoints``       N points on a polyline / spline / 3-point arc.
* ``wallPath``          order the cut of a patch by a plane into a path that
                        starts at the front/rear/picked point and goes over the
                        top or the bottom first, with s, s/L, angle and x/chord.
* ``particleHistogram`` histogram frame of one particle quantity.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

CURVE_SHAPES = ('spline', 'poly', 'arc')
PARTICLE_QUANTITIES = (('d', 'Particle diameter d'), ('U', 'Particle speed |U|'),
                       ('T', 'Particle temperature T'), ('age', 'Particle age'))


def _cumulative(pts: np.ndarray) -> np.ndarray:
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    return np.concatenate([[0.0], np.cumsum(seg)])


def curvePoints(points, shape: str = 'spline', n: int = 200):
    """``(pts[n, 3], s[n])`` along a curve through ``points`` (>= 2).

    ``poly``: straight segments. ``spline``: Catmull-Rom through every point.
    ``arc``: the circle through exactly three points, from the first to the
    last passing the middle one. ``s`` is the arc length along the result."""
    p = np.asarray(points, dtype=float).reshape(-1, 3)
    n = max(2, int(n))
    if len(p) < 2:
        raise ValueError('A curve needs at least two points')
    if shape == 'arc':
        if len(p) != 3:
            raise ValueError('An arc needs exactly three points')
        pts = _arc(p, n)
    elif shape == 'spline' and len(p) > 2:
        pts = _spline(p, n)
    else:   # poly, or a two-point spline = a straight line
        knots = _cumulative(p)
        if knots[-1] <= 0:
            raise ValueError('The curve points coincide')
        t = np.unique(np.concatenate([np.linspace(0.0, knots[-1], n), knots]))   # corners kept
        pts = np.column_stack([np.interp(t, knots, p[:, c]) for c in range(3)])
    return pts, _cumulative(pts)


def _spline(p: np.ndarray, n: int) -> np.ndarray:
    ext = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    per = max(2, int(np.ceil(n / (len(p) - 1))))
    out = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        for t in np.linspace(0.0, 1.0, per, endpoint=False):
            out.append(0.5 * ((2 * p1) + (-p0 + p2) * t
                              + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t
                              + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
    out.append(p[-1])
    dense = np.asarray(out)
    knots = _cumulative(dense)
    t = np.linspace(0.0, knots[-1], n)
    return np.column_stack([np.interp(t, knots, dense[:, c]) for c in range(3)])


def _arc(p: np.ndarray, n: int) -> np.ndarray:
    a, b, c = p
    ab, ac = b - a, c - a
    cross = np.cross(ab, ac)
    d = 2 * float(np.dot(cross, cross))
    if d <= 1e-30:
        raise ValueError('The three arc points are collinear')
    centre = a + (np.dot(ac, ac) * np.cross(cross, ab)
                  + np.dot(ab, ab) * np.cross(ac, cross)) / d
    u = a - centre
    r = np.linalg.norm(u)
    unit = cross / np.linalg.norm(cross)
    v = np.cross(unit, u)
    angle = lambda q: np.arctan2(np.dot(q - centre, v) / r, np.dot(q - centre, u) / r)  # noqa: E731
    total = angle(c) % (2 * np.pi)
    if (angle(b) % (2 * np.pi)) > total:   # the middle point lies on the other way round
        total -= 2 * np.pi
    th = np.linspace(0.0, total, n)
    return centre + np.outer(np.cos(th), u) + np.outer(np.sin(th), v)


def planeAxes(normalAxis: int):
    """(front axis, up axis) of the in-plane coordinates for a plane normal to
    axis 0/1/2: the lower remaining axis runs front to rear, the other is up."""
    rest = [i for i in range(3) if i != int(normalAxis)]
    return rest[0], rest[1]


def wallPath(pts: np.ndarray, normalAxis: int = 2, start='front',
             direction: str = 'top'):
    """Order the points of a (closed) cut ``pts`` into a wall path.

    ``start``: 'front' (smallest front-axis coordinate), 'rear' (largest) or an
    xyz point (nearest vertex). ``direction``: 'top' goes first toward larger
    up-axis values, 'bottom' toward smaller. Returns ``(ordered[n,3], cols)``
    where cols is a dict with s, sL, theta (deg, from the start about the
    centroid, monotone), x and xc (x / chord)."""
    pts = np.asarray(pts, dtype=float).reshape(-1, 3)
    if len(pts) < 3:
        raise ValueError('The plane cuts fewer than three points of the patch')
    front, up = planeAxes(normalAxis)
    closed = np.linalg.norm(pts[0] - pts[-1]) < 1e-9 * max(1.0, np.ptp(pts))
    if closed:
        pts = pts[:-1]
    if start == 'front':
        i0 = int(np.argmin(pts[:, front]))
    elif start == 'rear':
        i0 = int(np.argmax(pts[:, front]))
    else:
        i0 = int(np.argmin(np.linalg.norm(pts - np.asarray(start, float), axis=1)))
    if closed:
        ordered = np.roll(pts, -i0, axis=0)
        nxt = ordered[1] - ordered[0]
        wantUp = direction != 'bottom'
        if (nxt[up] > 0) != wantUp:
            ordered = np.concatenate([ordered[:1], ordered[1:][::-1]])
    else:
        # W4 PLOT G8: an open cut (a lid, a wall with free ends) is walked end
        # to end from the end nearer the start; rolling it like a loop joined
        # its two ends with a jump and, on a flat cut, flipped all but the first point.
        ordered = pts if i0 <= len(pts) - 1 - i0 else pts[::-1]
    if closed:
        ordered = np.vstack([ordered, ordered[:1]])
    s = _cumulative(ordered)
    length = s[-1]
    centre = ordered[:-1].mean(axis=0) if closed else ordered.mean(axis=0)
    ang = np.arctan2(ordered[:, up] - centre[up], ordered[:, front] - centre[front])
    theta = np.degrees(np.unwrap(ang) - ang[0])
    if abs(theta[-1]) > 0 and theta[-1] < 0:
        theta = -theta
    chord = np.ptp(ordered[:, front]) or 1.0
    cols = {'s': s, 'sL': s / length if length > 0 else s, 'theta': theta,
            'x': ordered[:, front],
            'xc': (ordered[:, front] - ordered[:, front].min()) / chord}
    return ordered, cols


def particleValues(cloud, quantity: str):
    """1-D values of one particle quantity from a ``particle_io.ParticleCloud``
    (vectors by magnitude), or None when the cloud does not carry it."""
    if quantity in cloud.scalars:
        return np.asarray(cloud.scalars[quantity], dtype=float)
    if quantity in cloud.vectors:
        return np.linalg.norm(np.asarray(cloud.vectors[quantity], dtype=float), axis=1)
    return None


def particleHistogram(values, name: str, bins: int) -> pd.DataFrame:
    """Particle-count histogram frame (column ``particle count(<name>)``)."""
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if values.size == 0:
        raise ValueError('The cloud has no particles at this time')
    counts, edges = np.histogram(values, bins=int(bins))
    centres = 0.5 * (edges[:-1] + edges[1:])
    return pd.DataFrame({f'particle count({name})': counts},
                        index=pd.Index(centres, name=name))


#: particle histogram axis titles for the fields shown in another unit (A4 P3-1)
_PARTICLE_AXIS_NAMES = {'d': 'Diameter', 'dTarget': 'Target diameter'}


def particleHistogramChartFrame(frame: pd.DataFrame) -> pd.DataFrame:
    """AG A4 P3-1: the copy of a ``particleHistogram`` frame the chart plots.

    A particle diameter is shown in µm everywhere else (panel, legend, Quantities,
    DPM summary), so its bins are plotted in µm under ``Diameter [µm]``. The API
    frame (index ``d`` in metres) is not changed. Any other frame is returned as is."""
    from foamflow.base.units import field_units
    if frame is None or len(frame.columns) != 1:
        return frame
    name = frame.index.name
    if str(frame.columns[0]) != f'particle count({name})' or name not in _PARTICLE_AXIS_NAMES:
        return frame
    shown = field_units.particleDisplay(name)
    if not shown.converted:
        return frame
    out = frame.copy()
    out.index = pd.Index(frame.index.to_numpy(dtype=float) * shown.factor,
                         name=f'{_PARTICLE_AXIS_NAMES[name]} [{shown.unit}]')
    return out
