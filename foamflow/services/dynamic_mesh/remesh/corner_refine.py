"""Refine only the stair corners of an interface (WP2.3 growth), not a cell-wide band along all of it.

The interface of a rebuilt window is a staircase of the old cells' faces. snappy rounds its corners when the cells
there are as coarse as the stairs, which costs coverage and skewness; the cure used so far (``feature_extra_levels``
and, in the 2D slab, a distance band) refines every cell along the whole interface one level. That is where a window
doubles its cell count. The flat parts of a stair do not need it; the corners do.

``interface_corners`` finds the corner points: vertices of an edge shared by two faces of the interface patches whose
normals differ by more than ``angle_deg``, each tagged convex or concave as seen from the region. ``corner_boxes``
turns them into the axis-aligned boxes snappy refines (``refinementRegions ... mode inside``, the same mechanism as
the interior boxes), grouped by level. In the 2D slab a corner is a vertical line: its two end points make one box
spanning the slab.
"""
from __future__ import annotations

import numpy as np

KINDS = ('convex', 'concave')


def _face_normals(points, faces):
    """Unit normals (Newell) and centroids of polygon faces."""
    n = np.zeros((len(faces), 3))
    c = np.zeros((len(faces), 3))
    for k, f in enumerate(faces):
        p = points[np.asarray(f)]
        q = np.roll(p, -1, axis=0)
        v = np.cross(p, q).sum(axis=0)
        ln = np.linalg.norm(v)
        n[k] = v / ln if ln > 0 else 0.0
        c[k] = p.mean(axis=0)
    return n, c


def interface_corners(points, faces, angle_deg: float = 30.0, kinds=KINDS):
    """``{point id: kind}`` for the corner vertices of the surface ``faces`` (point-id arrays, outward oriented).

    An edge is a corner edge when exactly two faces share it and their normals differ by more than ``angle_deg``;
    it is convex when the second face lies below the first's plane (seen from outside), else concave. A vertex on
    both kinds counts as the first one found in ``kinds`` order. Only the requested ``kinds`` are returned."""
    points = np.asarray(points, dtype=float)
    nrm, cen = _face_normals(points, faces)
    edges = {}
    for k, f in enumerate(faces):
        f = [int(i) for i in f]
        for a, b in zip(f, f[1:] + f[:1]):
            edges.setdefault((min(a, b), max(a, b)), []).append(k)
    cos_lim = np.cos(np.radians(angle_deg))
    found = {}
    for (a, b), fs in edges.items():
        if len(fs) != 2:
            continue
        i, j = fs
        if float(nrm[i] @ nrm[j]) > cos_lim:
            continue
        kind = 'convex' if float(nrm[i] @ (cen[j] - cen[i])) < 0.0 else 'concave'
        if kind not in kinds:
            continue
        for v in (a, b):
            found.setdefault(v, set()).add(kind)
    return {v: next(k for k in kinds if k in ks) for v, ks in found.items()}


def corner_boxes(points, corners, half: float, slab=None):
    """Boxes ``[(min, max), ...]`` of half-width ``half`` around the corner points.

    ``slab = (z0, z1)`` (2D): corners with the same x, y join into one box spanning ``z0 .. z1``."""
    points = np.asarray(points, dtype=float)
    seen = set()
    out = []
    for v in sorted(corners):
        p = points[v]
        if slab is not None:
            key = (round(float(p[0]) / half * 8), round(float(p[1]) / half * 8))
            if key in seen:
                continue
            seen.add(key)
            lo = np.array([p[0] - half, p[1] - half, slab[0]])
            hi = np.array([p[0] + half, p[1] + half, slab[1]])
        else:
            lo, hi = p - half, p + half
        out.append((lo, hi))
    return out
