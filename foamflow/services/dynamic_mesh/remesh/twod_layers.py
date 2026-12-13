"""Prism layers on the walls of a 2D rebuilt region (WP2.2): the 2D counterpart of snappy ``addLayers``.

The 2D rebuild meshes a 3D slab, takes its front cap as a polygon mesh and extrudes that one cell thick
(``twod.extrude_slab``). A body wall is layered by moving the SURFACE the backend meshes, not the mesh:

1. ``offset_request``: before the slab is meshed, the vertices of each layered wall patch move into the fluid along
   their in-plane normals by the spec's total layer thickness. The backend meshes the fluid outside that offset
   outline, with its ordinary cells next to it (nothing is squeezed: snapped wall cells are 0.3 to 1.3 of the
   nominal size, a layer stack taking most of one would be impossible).
2. ``add_layers`` (after the cap smoothing, before the extrusion): ``n`` rows of quads fill the gap between that
   outline and the true wall. Level ``n`` is the meshed offset outline (the vertices of the cap, unchanged); level
   ``k`` lies ``total - offsets[k]`` back along the vertex normal; level 0 is the wall, which is where the body is
   (``wall_error_max`` in the report is its distance to the outline the body had).

The cells next to the offset outline are the backend's own, so the first cell above the stack is of the size the
rebuilt window asked for and the stack is exact by construction (first layer ``spec.first`` thick, ``spec.expansion``).
Where the offset outline folds (a concave wall with a radius of curvature below the total thickness) a layer cell
is inverted and ``TwoDError`` is raised; only closed wall loops (a body outline) are layered.

Pure numpy; no OpenFOAM.
"""
from __future__ import annotations

import dataclasses

import numpy as np

from foamflow.services.dynamic_mesh.remesh.twod import TwoDError, _lower_edges, _undirected

REF_TOL = 1e-9                        # in-plane coordinates closer than this (metres) are the same vertex


def _signed_area(xy, f):
    p = xy[f]
    return 0.5 * float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))


def wall_loops(polys, edge_patch, name):
    """``({vertex: [wall edge keys]}, {edge key: (cell, a, c)})`` for the wall ``name``; ``(a, c)`` has the cell on
    its left (counter-clockwise polygons). Raises TwoDError for a wall vertex without exactly two wall edges."""
    keys = {k for k, v in edge_patch.items() if v == name}
    owner = {}
    for ci, f in enumerate(polys):
        k = len(f)
        for j in range(k):
            a, c = int(f[j]), int(f[(j + 1) % k])
            key = _undirected(a, c)
            if key in keys:
                owner[key] = (ci, a, c)
    if len(owner) != len(keys):
        raise TwoDError(f'wall {name!r}: {len(keys) - len(owner)} wall edge(s) belong to no cell')
    vert = {}
    for key in keys:
        for v in key:
            vert.setdefault(v, []).append(key)
    for v, es in vert.items():
        if len(es) != 2:
            raise TwoDError(f'wall {name!r} is not a closed loop (vertex with {len(es)} wall edge(s)); '
                            'layers are only added to closed body outlines')
    return vert, owner


def segment_distance(pts, segs):
    """Distance of each point of ``pts`` (m, 2) to the nearest of the segments ``segs`` (k, 2, 2)."""
    pts = np.asarray(pts, dtype=float)
    a, b = segs[:, 0, :], segs[:, 1, :]
    ab = b - a
    l2 = np.maximum((ab ** 2).sum(axis=1), 1e-300)
    out = np.empty(len(pts))
    for i in range(0, len(pts), 256):
        q = pts[i:i + 256, None, :]
        t = np.clip(((q - a[None]) * ab[None]).sum(axis=2) / l2[None], 0.0, 1.0)
        d = np.linalg.norm(q - (a[None] + t[..., None] * ab[None]), axis=2)
        out[i:i + 256] = d.min(axis=1)
    return out


def offset_request(request, plane, specs):
    """``(request', reference)``: ``request`` with the wall patches of ``specs`` ({name: LayerSpec}) moved into the
    fluid by their total layer thickness, and ``reference[name]`` the wall's own outline as segments ``(k, 2, 2)`` in
    the plane's local frame (what ``add_layers`` measures the layered wall against). Patches without faces are skipped.
    ``request`` is not modified."""
    b = request.boundary
    loc = plane.local(b.points)
    tol = 1e-6 * plane.thickness
    pts = np.array(b.points, dtype=float, copy=True)
    reference = {}
    for p in b.patches:
        spec = specs.get(p.name)
        if spec is None or p.nFaces == 0:
            continue
        acc, segs, used = {}, [], set()
        for fi in range(p.startFace, p.startFace + p.nFaces):
            f = np.asarray(b.faces[fi], dtype=np.int64)
            used.update(int(v) for v in f)
            P = b.points[f]
            nrm = np.zeros(3)                                      # Newell normal: out of the region (into the body)
            for i in range(len(f)):
                nrm += np.cross(P[i], P[(i + 1) % len(f)])
            nrm /= max(np.linalg.norm(nrm), 1e-300)
            fluid = -np.array([nrm @ plane.u, nrm @ plane.v])      # in-plane direction into the fluid
            for a, c in _lower_edges(f, loc[:, 2], tol):
                ln = float(np.linalg.norm(loc[c, :2] - loc[a, :2]))
                segs.append((loc[a, :2].copy(), loc[c, :2].copy()))
                for v in (a, c):
                    acc[v] = acc.get(v, np.zeros(2)) + fluid * ln
        if not acc:
            raise TwoDError(f'wall {p.name!r} has no edge on the front plane')
        # one direction per in-plane position, so the lower and upper points of a column move together
        key = lambda v: (round(float(loc[v, 0]) / REF_TOL), round(float(loc[v, 1]) / REF_TOL))  # noqa: E731
        by_key = {}
        for v, d in acc.items():
            by_key[key(v)] = by_key.get(key(v), np.zeros(2)) + d
        total = float(spec.total)
        for v in used:
            d = by_key.get(key(v))
            if d is None:
                raise TwoDError(f'wall {p.name!r}: a vertex is not on a front-plane edge')
            m = float(np.linalg.norm(d))
            if m < 1e-12:
                raise TwoDError(f'wall {p.name!r}: a vertex has no normal (spike)')
            pts[v] = pts[v] + (d[0] * plane.u + d[1] * plane.v) / m * total
        reference[p.name] = np.array(segs, dtype=float)
    nb = dataclasses.replace(b, points=pts)
    return dataclasses.replace(request, boundary=nb), reference


def add_layers(polys, xy, edge_patch, specs, reference=None):
    """Fill the gap between the meshed (offset) wall outline and the wall with the layers of ``specs``
    ({wall name: LayerSpec}) on the cap ``(polys, xy)``.

    Returns ``(polys, xy, edge_patch, report)``; the inputs are not modified. ``report[name]`` has ``wall_edges``,
    ``layers``, ``total`` (the spec's total thickness) and, with ``reference`` ({name: segments}, from
    ``offset_request``), ``wall_error_max`` / ``wall_error_median``: how far the layered wall lies from the outline the
    body had.
    """
    polys = [np.asarray(f, dtype=np.int64) for f in polys]
    xy = np.asarray(xy, dtype=float).copy()
    edge_patch = dict(edge_patch)
    report = {}
    for name, spec in specs.items():
        if not any(v == name for v in edge_patch.values()):
            report[name] = {'wall_edges': 0, 'layers': 0}
            continue
        polys, xy, edge_patch, rep = _layer_one(polys, xy, edge_patch, name, spec,
                                                (reference or {}).get(name))
        report[name] = rep
    return polys, xy, edge_patch, report


def _layer_one(polys, xy, edge_patch, name, spec, ref=None):
    vert, owner = wall_loops(polys, edge_patch, name)
    offs = spec.offsets()
    total, n = float(offs[-1]), int(spec.n)
    ids = sorted(vert)
    pos = {v: i for i, v in enumerate(ids)}
    nrm = np.zeros((len(ids), 2))                              # unit normals into the fluid (cell on the left of a -> c)
    for key, (ci, a, c) in owner.items():
        t = xy[c] - xy[a]
        ln = float(np.hypot(*t))
        if ln <= 0.0:
            raise TwoDError('zero-length wall edge')
        for v in (a, c):
            nrm[pos[v]] += np.array([-t[1], t[0]])
    mag = np.linalg.norm(nrm, axis=1)
    if np.any(mag < 1e-9 * np.maximum(1e-300, mag.max())):
        raise TwoDError('a wall vertex has no inward normal (spike)')
    nrm /= mag[:, None]
    base = xy.shape[0]
    level = {}                                                 # (position, k) -> vertex id
    rows = []
    for i, v in enumerate(ids):
        for k in range(n):
            level[(i, k)] = base + len(rows)
            rows.append(xy[v] - nrm[i] * (total - offs[k]))
        level[(i, n)] = v                                      # the meshed outline, unchanged
    xy2 = np.vstack([xy, np.array(rows)]) if rows else xy
    polys2 = list(polys)
    ep2 = {k: v for k, v in edge_patch.items() if v != name}
    nq = 0
    for key, (ci, a, c) in owner.items():
        ia, ic = pos[a], pos[c]
        for k in range(n):
            polys2.append(np.array([level[(ia, k)], level[(ic, k)], level[(ic, k + 1)], level[(ia, k + 1)]],
                                   dtype=np.int64))
            nq += 1
        ep2[_undirected(level[(ia, 0)], level[(ic, 0)])] = name
    for f in polys2[len(polys):]:
        if _signed_area(xy2, f) <= 0.0:
            raise TwoDError(f'a layer cell on wall {name!r} is inverted: the offset outline folds '
                            f'(radius of curvature below the total layer thickness {total:.4g} m)')
    rep = {'wall_edges': len(owner), 'layers': n, 'total': total, 'layer_cells': nq}
    if ref is not None and len(ref):
        wall = np.array([xy2[level[(i, 0)]] for i in range(len(ids))])
        d = segment_distance(wall, ref)
        rep['wall_error_max'] = float(d.max())
        rep['wall_error_median'] = float(np.median(d))
    return polys2, xy2, ep2, rep
