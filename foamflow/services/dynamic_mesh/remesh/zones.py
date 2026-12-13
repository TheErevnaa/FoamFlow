"""Automatic zone construction for moving-body local remeshing.

See planning/MOVING_BODY_REMESHING_PLAN.md, "Automatic zone construction".

build_zones() takes one conformal fluid mesh and the moving bodies and
returns the protected zone of each body, the deforming buffer around them,
the point zones for rigidBodyMotion, both oriented interfaces, the minimum
buffer thickness (a true lower bound, measured by point distance from the
protected points) and an eligibility report. Nothing here touches Qt, CoreDB
or the file system. numpy and scipy only.

Design notes
------------
* Rings grow by *point* connectivity (cells sharing a vertex). That is pure
  connectivity, so a selection cannot jump a thin wall, and on hex-like
  meshes it gives box-shaped zones without stair-step notches.
* Group labels: 0 retained, 1 buffer, 2 + b protected zone of body b.
* "Normal turn" is bounded on concave interface edges only. A convex edge
  (a cube corner) is inherent to a cell-aligned surface and harmless to the
  region rebuild; a concave notch is what makes a cavity hard to mesh and is
  what the auto-adjust loop fills.
* Static walls that carry prism layers (``keep_wall_layers``): the layer stacks are found like a body's (layer
  membership or the geometric walk), are never taken into the buffer, and the walls clearance of the protected
  zones and the buffer thickness are measured to the top of the stack. The buffer may border the stack; the faces
  between the two belong to the outer interface. Walls without layers behave as before.
* Adaptive narrowing (``adaptive_narrowing``): a zone set that fails only its clearance/gap rules is rebuilt with
  fewer extra protected rings, then fewer buffer cells, and the parameters actually used are recorded in
  ``manifest['zone_parameters_used']``. When even the narrowest set fails, ``manifest['contacts']`` lists the
  body-wall / body-body / body-open-boundary gaps in metres and local cell sizes for the named contact stop.
* min_buffer_thickness uses the Euclidean distance to the nearest protected
  point, which never exceeds the mesh-wave distance of OpenFOAM's pointDist,
  so it is a lower bound for the motion solver's distance as well.
"""
from __future__ import annotations

import copy
import dataclasses
from typing import Optional

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from .contracts import (
    BodySpec, EligibilityReport, Generator, PolyMeshTopology, Remeshability,
    RuleResult, WallContactParameters, ZoneParameters, ZoneSet, mesh_fingerprint,
)

_MAX_RINGS = 500
_MAX_ADJUST_ITERATIONS = 80
_TINY = 1e-300
_TURN_SMOOTH_ITER = 2
_LAYER_ASPECT_RELAX = 0.5


# --------------------------------------------------------------------------
# Geometry and connectivity
# --------------------------------------------------------------------------

def _flatten_faces(faces):
    lens = np.fromiter((len(f) for f in faces), dtype=np.int64, count=len(faces))
    flat = (np.concatenate([np.asarray(f, dtype=np.int64) for f in faces])
            if len(faces) else np.zeros(0, np.int64))
    off = np.zeros(len(faces) + 1, dtype=np.int64)
    np.cumsum(lens, out=off[1:])
    nxt = np.arange(flat.size, dtype=np.int64) + 1
    if len(faces):
        nxt[off[1:] - 1] = off[:-1]
    return lens, flat, off, nxt


class _Geo:
    """Cell/face geometry (OpenFOAM face-centre/area decomposition) and adjacency."""

    def __init__(self, mesh: PolyMeshTopology):
        self.mesh = mesh
        nF, nI, nC, nP = mesh.nFaces, mesh.nInternalFaces, mesh.nCells, mesh.nPoints
        self.nF, self.nI, self.nC, self.nP = nF, nI, nC, nP
        self.own = np.asarray(mesh.owner, dtype=np.int64)
        self.nei = np.asarray(mesh.neighbour, dtype=np.int64)
        pts = np.asarray(mesh.points, dtype=np.float64)

        lens, flat, off, nxt = _flatten_faces(mesh.faces)
        fid = np.repeat(np.arange(nF, dtype=np.int64), lens)
        P = pts[flat]
        Q = pts[flat[nxt]]
        fce = np.zeros((nF, 3))
        for c in range(3):
            fce[:, c] = np.bincount(fid, P[:, c], nF) / lens
        F = fce[fid]
        a = 0.5 * np.cross(Q - P, F - P)
        am = np.linalg.norm(a, axis=1)
        cen = (P + Q + F) / 3.0
        Sf = np.zeros((nF, 3))
        Cf = np.zeros((nF, 3))
        sumA = np.bincount(fid, am, nF)
        for c in range(3):
            Sf[:, c] = np.bincount(fid, a[:, c], nF)
            Cf[:, c] = np.bincount(fid, am * cen[:, c], nF)
        ok = sumA > _TINY
        Cf[ok] /= sumA[ok][:, None]
        Cf[~ok] = fce[~ok]
        self.Sf, self.Cf = Sf, Cf
        self.magSf = np.linalg.norm(Sf, axis=1)
        self.nHat = Sf / np.maximum(self.magSf, _TINY)[:, None]

        own, nei = self.own, self.nei
        cnt = np.bincount(own, minlength=nC) + np.bincount(nei, minlength=nC)
        cEst = np.zeros((nC, 3))
        for c in range(3):
            cEst[:, c] = (np.bincount(own, Cf[:, c], nC)
                          + np.bincount(nei, Cf[:nI, c], nC)) / np.maximum(cnt, 1)
        pyr_o = np.einsum('ij,ij->i', Sf, Cf - cEst[own])
        pyr_n = np.einsum('ij,ij->i', Sf[:nI], cEst[nei] - Cf[:nI])
        pc_o = 0.75 * Cf + 0.25 * cEst[own]
        pc_n = 0.75 * Cf[:nI] + 0.25 * cEst[nei]
        v3 = np.bincount(own, pyr_o, nC) + np.bincount(nei, pyr_n, nC)
        cc = np.zeros((nC, 3))
        for c in range(3):
            cc[:, c] = (np.bincount(own, pyr_o * pc_o[:, c], nC)
                        + np.bincount(nei, pyr_n * pc_n[:, c], nC))
        good = np.abs(v3) > _TINY
        cc[good] /= v3[good][:, None]
        cc[~good] = cEst[~good]
        self.cellCentres = cc
        self.cellVolumes = v3 / 3.0
        # one-cell-thick (2D) meshes: empty patches carry the thickness; sizes are in-plane
        self.is2d = False
        self.thick = None
        emp = [np.arange(p.startFace, p.startFace + p.nFaces) for p in mesh.patches
               if p.type == 'empty' and p.nFaces]
        if emp:
            ids = np.concatenate(emp)
            a_e = np.bincount(own[ids], self.magSf[ids], nC)
            t = np.where(a_e > _TINY, 2.0 * self.cellVolumes / np.maximum(a_e, _TINY), np.nan)
            if np.isfinite(t).any():
                t[~np.isfinite(t)] = np.nanmedian(t)
                self.is2d, self.thick = True, t
        if self.is2d:
            self.cellSize = np.sqrt(np.maximum(self.cellVolumes / self.thick, _TINY))
        else:
            self.cellSize = np.cbrt(np.maximum(self.cellVolumes, _TINY))
        self.nFacesOfCell = cnt
        self._empty_edge_keys = None

        # cell -> faces CSR (face id, sign: +1 if the cell is the owner)
        cf_cell = np.concatenate([own, nei])
        cf_face = np.concatenate([np.arange(nF, dtype=np.int64), np.arange(nI, dtype=np.int64)])
        cf_sign = np.concatenate([np.ones(nF), -np.ones(nI)])
        order = np.argsort(cf_cell, kind='stable')
        self.cf_face = cf_face[order]
        self.cf_sign = cf_sign[order]
        self.cf_ptr = np.zeros(nC + 1, dtype=np.int64)
        np.cumsum(cnt, out=self.cf_ptr[1:])

        # unique (cell, point) incidence
        internal_entry = fid < nI
        cells = np.concatenate([own[fid], nei[fid[internal_entry]]])
        ptsid = np.concatenate([flat, flat[internal_entry]])
        key = np.unique(cells * nP + ptsid)
        self.cp_cell = key // nP
        self.cp_pt = key % nP
        self._pointSize = None

    def face_length(self, faces, cells):
        """Tangential length scale of faces seen from `cells` (sqrt(area); in-plane edge length in 2D)."""
        if self.is2d:
            return self.magSf[faces] / np.maximum(self.thick[cells], _TINY)
        return np.sqrt(self.magSf[faces])

    @property
    def empty_edge_keys(self):
        """Sorted edge keys (min*nP+max) of the edges lying on empty-patch faces."""
        if self._empty_edge_keys is None:
            ids = [np.arange(p.startFace, p.startFace + p.nFaces) for p in self.mesh.patches
                   if p.type == 'empty' and p.nFaces]
            if ids:
                ids = np.concatenate(ids)
                _, flat, _, nxt = _flatten_faces([self.mesh.faces[f] for f in ids])
                u, v = flat, flat[nxt]
                self._empty_edge_keys = np.unique(np.minimum(u, v) * self.nP + np.maximum(u, v))
            else:
                self._empty_edge_keys = np.zeros(0, np.int64)
        return self._empty_edge_keys

    @property
    def pointSize(self):
        """Smallest adjacent cell size at every point."""
        if self._pointSize is None:
            ps = np.full(self.nP, np.inf)
            np.minimum.at(ps, self.cp_pt, self.cellSize[self.cp_cell])
            self._pointSize = ps
        return self._pointSize

    def ring(self, mask):
        """Cells sharing at least one point with a cell of `mask` (mask included)."""
        pm = np.zeros(self.nP, dtype=bool)
        pm[self.cp_pt[mask[self.cp_cell]]] = True
        out = np.zeros(self.nC, dtype=bool)
        out[self.cp_cell[pm[self.cp_pt]]] = True
        return out

    def points_of(self, cellmask):
        pm = np.zeros(self.nP, dtype=bool)
        pm[self.cp_pt[cellmask[self.cp_cell]]] = True
        return np.flatnonzero(pm)

    def components(self, mask):
        """Face-connected components of a cell mask: labels (-1 outside), count."""
        sel = mask[self.own[:self.nI]] & mask[self.nei]
        g = sparse.coo_matrix((np.ones(int(sel.sum())), (self.own[:self.nI][sel], self.nei[sel])),
                              shape=(self.nC, self.nC))
        _, lab = connected_components(g, directed=False)
        out = np.full(self.nC, -1, dtype=np.int64)
        if mask.any():
            _, inv = np.unique(lab[mask], return_inverse=True)
            out[mask] = inv
            return out, int(inv.max()) + 1
        return out, 0

    def zone_neighbour_count(self, mask):
        """Per cell: number of internal faces whose other cell is in `mask`."""
        nI = self.nI
        a = np.bincount(self.own[:nI][mask[self.nei]], minlength=self.nC)
        b = np.bincount(self.nei[mask[self.own[:nI]]], minlength=self.nC)
        return a + b


def _surface_samples(G: _Geo, face_ids):
    """Points representing a set of boundary faces for nearest-distance queries.

    Face centres alone overstate the distance to a large face (a cell beside the edge of a
    coarse wall face is far from the face centre but touches the wall), so vertices and
    edge midpoints are sampled as well.
    """
    face_ids = np.asarray(face_ids, dtype=np.int64)
    if face_ids.size == 0:
        return np.zeros((0, 3))
    _, flat, _, nxt = _flatten_faces([G.mesh.faces[f] for f in face_ids])
    pts = G.mesh.points
    u, v = flat, flat[nxt]
    key = np.unique(np.minimum(u, v) * G.nP + np.maximum(u, v))
    mid = 0.5 * (pts[key // G.nP] + pts[key % G.nP])
    return np.concatenate([G.Cf[face_ids], pts[np.unique(flat)], mid])


# --------------------------------------------------------------------------
# Protected zone
# --------------------------------------------------------------------------

def _body_faces(mesh, body: BodySpec):
    ids = []
    for name in body.patches:
        p = mesh.patch(name)
        ids.append(np.arange(p.startFace, p.startFace + p.nFaces, dtype=np.int64))
    return np.concatenate(ids) if ids else np.zeros(0, np.int64)


def _walk_stacks(G: _Geo, bfaces, params: ZoneParameters):
    """Detect layer stacks by walking each body face's cell column outward.

    A column continues while the next cell is high aspect ratio (tangential
    size / thickness >= layer_aspect_min) and its growth ratio stays within
    layer_growth_tol of the previous one. It stops at the first non-layer
    cell, so a stack is never cut part-way.
    """
    own, nI = G.own, G.nI
    cur = own[bfaces].copy()
    d = -G.nHat[bfaces]                      # outward from the body, into the fluid
    area = G.magSf[bfaces]
    h = G.cellVolumes[cur] / np.maximum(area, _TINY)
    aspect = G.face_length(bfaces, cur) / np.maximum(h, _TINY)
    active = aspect >= params.layer_aspect_min
    cur, d, h = cur[active], d[active], h[active]
    rprev = np.full(cur.size, np.nan)
    relaxed_used = np.zeros(cur.size, dtype=bool)
    found = [cur.copy()]
    for _ in range(1000):
        if cur.size == 0:
            break
        starts = G.cf_ptr[cur]
        cnt = G.cf_ptr[cur + 1] - starts
        col = np.repeat(np.arange(cur.size), cnt)
        pos = np.arange(col.size) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        idx = np.repeat(starts, cnt) + pos
        fcs = G.cf_face[idx]
        score = G.cf_sign[idx] * np.einsum('ij,ij->i', G.nHat[fcs], d[col])
        best = np.full(cur.size, -np.inf)
        np.maximum.at(best, col, score)
        is_best = score >= best[col] - 1e-12
        cols_b, first_idx = np.unique(col[is_best], return_index=True)
        pick = np.flatnonzero(is_best)[first_idx]
        bf = fcs[pick]
        ok = (best[cols_b] > 0.5) & (bf < nI)
        cols_b, bf = cols_b[ok], bf[ok]
        if cols_b.size == 0:
            break
        nc = np.where(own[bf] == cur[cols_b], G.nei[np.minimum(bf, nI - 1)], own[bf])
        a_in = G.magSf[bf]
        hn = G.cellVolumes[nc] / np.maximum(a_in, _TINY)
        asp = G.face_length(bf, nc) / np.maximum(hn, _TINY)
        r = hn / np.maximum(h[cols_b], _TINY)
        rp = rprev[cols_b]
        consistent = np.isnan(rp) | (np.abs(r - rp) <= params.layer_growth_tol * np.maximum(rp, _TINY))
        # A thin final layer (finalLayerThickness 0.3-0.5 of the cell size) has an aspect ratio
        # below the threshold. Once the column has shown its growth ratio, ONE cell down to
        # _LAYER_ASPECT_RELAX of the threshold is still accepted while the growth stays
        # consistent (a smoothly graded mesh must not read as an endless stack).
        strict = asp >= params.layer_aspect_min
        relaxed = (~strict & ~np.isnan(rp) & ~relaxed_used[cols_b]
                   & (asp >= _LAYER_ASPECT_RELAX * params.layer_aspect_min))
        keep = (strict | relaxed) & consistent
        if not keep.any():
            break
        cols_k = cols_b[keep]
        nck = nc[keep]
        found.append(nck)
        sgn = np.where(own[bf[keep]] == cur[cols_k], 1.0, -1.0)
        d = G.nHat[bf[keep]] * sgn[:, None]
        relaxed_used = relaxed_used[cols_k] | relaxed[keep]
        rprev = r[keep]
        h = hn[keep]
        cur = nck
    return np.unique(np.concatenate(found))


def _stacks_from_membership(G: _Geo, bfaces, layer_membership):
    """Every cell of every layer stack touching the body (layer index +1 per step)."""
    lm = np.asarray(layer_membership, dtype=np.int64)
    sel = np.zeros(G.nC, dtype=bool)
    start = G.own[bfaces]
    sel[start] = True
    front = np.zeros(G.nC, dtype=bool)
    front[start[lm[start] >= 0]] = True
    own, nei = G.own[:G.nI], G.nei
    for _ in range(100000):
        fwd = front[own] & (lm[nei] == lm[own] + 1)
        bwd = front[nei] & (lm[own] == lm[nei] + 1)
        new = np.zeros(G.nC, dtype=bool)
        new[nei[fwd]] = True
        new[own[bwd]] = True
        new &= ~sel
        if not new.any():
            break
        sel |= new
        front = new
    return np.flatnonzero(sel)


def wall_layer_cells(G: _Geo, wall_faces, params: ZoneParameters, layer_membership=None):
    """Boolean cell mask of the prism-layer stacks standing on ``wall_faces`` (static wall faces).

    Uses the layer membership when given (cells with a layer index >= 0 reached column by column from the wall),
    else the geometric walk of :func:`_walk_stacks`. A wall without layers gives an all-False mask.
    """
    out = np.zeros(G.nC, dtype=bool)
    wall_faces = np.asarray(wall_faces, dtype=np.int64)
    if wall_faces.size == 0:
        return out
    if layer_membership is not None:
        lm = np.asarray(layer_membership, dtype=np.int64)
        cells = _stacks_from_membership(G, wall_faces, lm)
        out[cells[lm[cells] >= 0]] = True
    else:
        out[_walk_stacks(G, wall_faces, params)] = True
    return out


_INTERNAL_PATCHES = frozenset({'nonConformal_inner', 'nonConformal_outer', 'region_inner', 'region_outer'})


def _is_internal_patch(patch) -> bool:
    """Interface patches of an earlier remesh event (non-conformal couples, region sides): not domain boundaries."""
    return (patch.name in _INTERNAL_PATCHES or patch.name.startswith('nonConformal')
            or str(patch.type).startswith('nonConformal') or str(patch.type).startswith('cyclic'))


_NOT_FIXED_TYPES = ('empty', 'wedge', 'symmetry', 'symmetryPlane')


def fixed_boundary_distance(mesh: PolyMeshTopology, protected_points, body_patches=()) -> float:
    """Metres from the protected points to the nearest point of a boundary patch that holds its points still.

    rigidBodyMotion moves every point closer than outerDistance to the protected points by a weight, but the
    pointDisplacement of a wall, inlet, outlet or far-field patch is fixed: an outerDistance beyond this distance
    strains the cells between the body and that patch until they invert (t3-box.plain.oscillate: sphere 0.63 m from the
    x = -3 far-field patch, outerDistance 1.03 m, 48 negative-volume cells). Body patches, empty/wedge/symmetry
    planes, cyclic couples and the interface patches of an earlier remesh event do not hold points. inf when there is
    no such patch or no protected point."""
    pp = np.unique(np.asarray(protected_points, dtype=np.int64))
    names = set(body_patches)
    pts = []
    for p in mesh.patches:
        if (p.name in names or p.nFaces == 0 or str(p.type) in _NOT_FIXED_TYPES or _is_internal_patch(p)):
            continue
        for i in range(p.startFace, p.startFace + p.nFaces):
            pts.append(np.asarray(mesh.faces[int(i)], dtype=np.int64))
    if not pts or pp.size == 0:
        return float('inf')
    bp = np.unique(np.concatenate(pts))
    return float(cKDTree(mesh.points[bp]).query(mesh.points[pp])[0].min())


def _stack_top_faces(G: _Geo, stack):
    """Internal faces between a stack cell and a cell outside the stack: the top (and the lateral ends) of the stacks."""
    nI = G.nI
    return np.flatnonzero(stack[G.own[:nI]] != stack[G.nei]).astype(np.int64)


def _protected_seed(G, mesh, body, params, layer_membership, stack_out=None, exclude=None):
    bfaces = _body_faces(mesh, body)
    if bfaces.size == 0:
        raise ValueError(f'body {body.name!r} has no faces')
    mask = np.zeros(G.nC, dtype=bool)
    mask[G.own[bfaces]] = True
    if layer_membership is not None:
        mask[_stacks_from_membership(G, bfaces, layer_membership)] = True
    else:
        mask[_walk_stacks(G, bfaces, params)] = True
    n_stack = int(mask.sum())
    if stack_out is not None:
        stack_out.append(mask.copy())
    for _ in range(max(params.extra_protected_rings, 0)):
        grown = G.ring(mask)
        # the rings never take a static wall's layer stack: it would move rigidly with the body
        mask = (grown & ~exclude) | mask if exclude is not None else grown
    return mask, bfaces, n_stack


# --------------------------------------------------------------------------
# Interface geometry checks
# --------------------------------------------------------------------------

def _interface_faces(G: _Geo, lab):
    lo = lab[G.own[:G.nI]]
    ln = lab[G.nei]
    inner = ((lo >= 2) & (ln == 1)) | ((lo == 1) & (ln >= 2))
    outer = ((lo == 1) & (ln == 0)) | ((lo == 0) & (ln == 1))
    leak = ((lo >= 2) & (ln == 0)) | ((lo == 0) & (ln >= 2))
    return np.flatnonzero(inner), np.flatnonzero(outer), np.flatnonzero(leak)


def outer_face_cell_size(mesh, outer_faces) -> float:
    """Largest mean edge length of an outer-interface face (metres)."""
    best = 0.0
    for f in np.asarray(outer_faces, dtype=np.int64):
        pts = mesh.points[np.asarray(mesh.faces[int(f)], dtype=np.int64)]
        if len(pts) < 2:
            continue
        best = max(best, float(np.linalg.norm(pts - np.roll(pts, -1, axis=0), axis=1).mean()))
    return best


def outer_distance_from(thickness: float, margin: float) -> float:
    """rigidBodyMotion outerDistance written for a buffer of ``thickness`` (FINDINGS A): one coarse cell
    inside the buffer, never below half the thickness. Points farther than this from the protected points
    do not move."""
    return max(float(thickness) - float(margin), 0.5 * float(thickness))


def _free_boundary_edge_keys(G: _Geo, mesh, body_patch_names):
    """Sorted edge keys (min*nP+max) of the edges on faces of non-wall, non-body, non-empty/wedge boundary
    patches, without the edges that also lie on a wall face."""
    def keys(ids):
        if not len(ids):
            return np.zeros(0, np.int64)
        _, flat, _, nxt = _flatten_faces([mesh.faces[f] for f in ids])
        u, v = flat, flat[nxt]
        return np.unique(np.minimum(u, v) * G.nP + np.maximum(u, v))
    free, wall = [], []
    for p in mesh.patches:
        if p.name in body_patch_names or p.nFaces == 0 or p.type in ('empty', 'wedge'):
            continue
        (wall if p.type == 'wall' else free).append(np.arange(p.startFace, p.startFace + p.nFaces))
    fk = keys(np.concatenate(free)) if free else np.zeros(0, np.int64)
    wk = keys(np.concatenate(wall)) if wall else np.zeros(0, np.int64)
    return fk[~np.isin(fk, wk)] if wk.size else fk


def _orientation(G: _Geo, faces, inner_cells):
    """+1 where the owner is on the inner side (normal already inner -> outer)."""
    return np.where(inner_cells[G.own[faces]], 1.0, -1.0)


def _surface_check(G: _Geo, faces, sign, max_turn_deg, open_edge_keys=None):
    """Closed-manifold, pinch and concave normal-turn checks for one interface.

    ``open_edge_keys`` (sorted edge keys): edges used by exactly one interface face that lie on these
    keys count as closed. The outer interface of a buffer that reaches an inlet, outlet or symmetry
    boundary ends on the boundary faces; the boundary closes it.
    """
    out = dict(manifold=True, pinch=True, turn=True,
               bad_manifold_faces=np.zeros(0, np.int64),
               bad_pinch_points=np.zeros(0, np.int64),
               bad_turn_faces=np.zeros(0, np.int64),
               repair_faces=np.zeros(0, np.int64))
    if faces.size == 0:
        return out
    nf = faces.size
    _, flat, _, nxt = _flatten_faces([G.mesh.faces[f] for f in faces])
    lens = np.fromiter((len(G.mesh.faces[f]) for f in faces), dtype=np.int64, count=nf)
    fidx = np.repeat(np.arange(nf, dtype=np.int64), lens)
    u, v = flat, flat[nxt]
    key = np.minimum(u, v) * G.nP + np.maximum(u, v)
    order = np.argsort(key, kind='stable')
    ks = key[order]
    ukeys, start, counts = np.unique(ks, return_index=True, return_counts=True)
    bad_e = counts != 2
    if G.is2d and bad_e.any():
        # a 2D interface is a curve extruded one cell: edges on the empty patches are open by design
        bad_e &= ~np.isin(ukeys, G.empty_edge_keys)
    if open_edge_keys is not None and open_edge_keys.size and bad_e.any():
        bad_e &= ~((counts == 1) & np.isin(ukeys, open_edge_keys))
    if bad_e.any():
        out['manifold'] = False
        out['pinch'] = False
        bad_entry = np.repeat(bad_e, counts)
        out['bad_manifold_faces'] = np.unique(faces[fidx[order][bad_entry]])
        # edges shared by more than two interface faces (cells meeting only along an edge, a
        # checkerboard) can be repaired by relabelling; open edges (count 1) cannot
        multi_entry = np.repeat(bad_e & (counts > 2), counts)
        out['repair_faces'] = np.unique(faces[fidx[order][multi_entry]])
        return out
    good = counts == 2
    start = start[good]
    p1 = order[start]
    p2 = order[start + 1]
    # pinch: corners of one point are joined across shared edges
    same = flat[p1] == flat[p2]
    c2_u = np.where(same, p2, nxt[p2])
    c2_v = np.where(same, nxt[p2], p2)
    rows = np.concatenate([p1, nxt[p1]])
    cols = np.concatenate([c2_u, c2_v])
    g = sparse.coo_matrix((np.ones(rows.size), (rows, cols)), shape=(flat.size, flat.size))
    _, comp = connected_components(g, directed=False)
    base = int(comp.max()) + 1
    pc = np.unique(flat * base + comp)
    multi = np.flatnonzero(np.bincount(pc // base, minlength=G.nP) > 1)
    if multi.size:
        out['pinch'] = False
        out['bad_pinch_points'] = multi
    # concave normal turn
    n = sign[:, None] * G.nHat[faces]
    fa, fb = fidx[p1], fidx[p2]
    # Coarse-grained normals: a cell-aligned interface around a curved body is a staircase whose
    # raw edges all turn by 90 degrees, so the turn is measured on area-weighted normals averaged
    # over _TURN_SMOOTH_ITER face rings. A staircase then reads as the curved surface it follows,
    # while a notch several cells wide still turns sharply.
    adj = sparse.coo_matrix((np.ones(fa.size), (fa, fb)), shape=(nf, nf)).tocsr()
    adj = adj + adj.T
    vs = n * G.magSf[faces][:, None]
    for _ in range(_TURN_SMOOTH_ITER):
        vs = vs + adj @ vs
    ns = vs / np.maximum(np.linalg.norm(vs, axis=1), _TINY)[:, None]
    cosang = np.clip(np.einsum('ij,ij->i', ns[fa], ns[fb]), -1.0, 1.0)
    turn = np.degrees(np.arccos(cosang))
    dc = G.Cf[faces[fb]] - G.Cf[faces[fa]]
    tol = 1e-6 * np.maximum(np.linalg.norm(dc, axis=1), _TINY)
    concave = (np.einsum('ij,ij->i', dc, n[fa]) > tol) | (np.einsum('ij,ij->i', -dc, n[fb]) > tol)
    bad = concave & (turn > max_turn_deg + 1e-9)
    if bad.any():
        out['turn'] = False
        out['bad_turn_faces'] = np.unique(faces[np.concatenate([fa[bad], fb[bad]])])
    return out


# --------------------------------------------------------------------------
# Zone construction
# --------------------------------------------------------------------------

class _State:
    def __init__(self, G, mesh, bodies, params, layer_membership, robust=None):
        self.G, self.mesh, self.bodies, self.params = G, mesh, bodies, params
        self.robust = robust or WallContactParameters()
        self.body_faces = []
        masks = []
        stacks = []
        self.n_stack = {}
        # prism-layer stacks of the static walls (found first: the protected rings must not grow into them)
        body_names = {n for body in bodies for n in body.patches}
        wf0 = [np.arange(p.startFace, p.startFace + p.nFaces) for p in mesh.patches
               if p.type == 'wall' and p.nFaces and p.name not in body_names]
        wl0 = (wall_layer_cells(G, np.concatenate(wf0), params, layer_membership)
               if self.robust.keep_wall_layers and wf0 else np.zeros(G.nC, dtype=bool))
        for body in bodies:
            m, bf, ns = _protected_seed(G, mesh, body, params, layer_membership, stacks, wl0 if wl0.any() else None)
            masks.append(m)
            self.body_faces.append(bf)
            self.n_stack[body.name] = ns
        self.lab = np.zeros(G.nC, dtype=np.int32)
        for b, m in enumerate(masks):
            self.lab[m & (self.lab == 0)] = 2 + b
        self.rings = 0
        self.body_layer_like = np.any(stacks, axis=0) if stacks else np.zeros(G.nC, dtype=bool)

        names = {n for body in bodies for n in body.patches}
        flag = np.zeros(G.nC, dtype=bool)
        wall_faces = []
        for p in mesh.patches:
            if p.name in names or p.nFaces == 0 or p.type in ('empty', 'wedge'):
                continue
            ids = np.arange(p.startFace, p.startFace + p.nFaces)
            flag[G.own[ids]] = True
            if p.type == 'wall':
                wall_faces.append(ids)
        self.touches_boundary = flag
        # points of non-wall, non-body, non-empty/wedge boundary faces (inlets, outlets, symmetry, ...)
        free_pts = [np.asarray(mesh.faces[int(i)]) for p in mesh.patches
                    if p.name not in names and p.nFaces and p.type not in ('empty', 'wedge', 'wall')
                    for i in range(p.startFace, p.startFace + p.nFaces)]
        self.free_boundary_points = (np.unique(np.concatenate(free_pts)) if free_pts
                                     else np.zeros(0, np.int64))
        # edges of non-wall, non-body, non-empty/wedge boundary faces: where a buffer may end
        self.free_edge_keys = _free_boundary_edge_keys(G, mesh, names)
        self.free_patch_faces = {p.name: np.arange(p.startFace, p.startFace + p.nFaces)
                                 for p in mesh.patches
                                 if p.name not in names and p.nFaces and p.type not in ('empty', 'wedge', 'wall')
                                 and not _is_internal_patch(p)}
        wf = np.concatenate(wall_faces) if wall_faces else np.zeros(0, np.int64)
        # prism-layer stacks of the static walls: kept out of the buffer, clearance measured to their top
        self.wall_layer = np.zeros(G.nC, dtype=bool)
        top = np.zeros(0, np.int64)
        bare = wf
        if wl0.any() and wf.size:
            wl = wl0 & (self.lab == 0)
            if wl.any():
                self.wall_layer = wl
                bare = wf[~wl[G.own[wf]]]
                top = _stack_top_faces(G, wl)
        self.wall_faces_bare = bare
        self.stack_top_faces = top
        self.wall_dist = (cKDTree(_surface_samples(G, bare)).query(G.cellCentres)[0] if bare.size
                          else np.full(G.nC, np.inf))
        self.stack_dist = (cKDTree(_surface_samples(G, top)).query(G.cellCentres)[0] if top.size
                           else np.full(G.nC, np.inf))
        self._size_tree = None
        self.body_tree = [cKDTree(_surface_samples(G, bf)) for bf in self.body_faces]
        self.required_thickness = params.displacement_safety * max(params.predicted_displacement, 0.0)

    def boundary_clearance(self):
        """(distance, cells): min distance from protected points to non-wall domain boundary points, and
        the protected cells owning the closest protected points (inf, None without such boundaries)."""
        bp = self.free_boundary_points
        pp = self.G.points_of(self.lab >= 2)
        if bp.size == 0 or pp.size == 0:
            return float('inf'), None
        d, _ = cKDTree(self.mesh.points[bp]).query(self.mesh.points[pp])
        dmin = float(d.min())
        close = np.zeros(self.G.nP, dtype=bool)
        close[pp[d <= dmin * (1 + 1e-9) + 1e-15]] = True
        cells = np.unique(self.G.cp_cell[close[self.G.cp_pt] & (self.lab[self.G.cp_cell] >= 2)])
        return dmin, cells.astype(np.int64)

    def _local_size(self, pts):
        """Cell size of the nearest non-layer cell to each point (layer cells are far thinner than the gap cells)."""
        if self._size_tree is None:
            keep = ~(self.body_layer_like | self.wall_layer)
            if not keep.any():
                keep[:] = True
            self._size_idx = np.flatnonzero(keep)
            self._size_tree = cKDTree(self.G.cellCentres[self._size_idx])
        return self.G.cellSize[self._size_idx[self._size_tree.query(pts)[1]]]

    def contacts(self):
        """Smallest gap of every body to each wall patch (or wall layer top), other body and open boundary patch.

        Entries: dict(kind 'wall' | 'body' | 'boundary', body, other, gap (m), local (m), cells (gap / local)).
        The gap is the distance between the surface samples of the two faces sets, an overestimate by less than a
        face size."""
        G, out = self.G, []
        bs = [_surface_samples(G, bf) for bf in self.body_faces]

        def add(kind, b, other, pts):
            if pts.shape[0] == 0 or bs[b].shape[0] == 0:
                return
            d, j = cKDTree(pts).query(bs[b])
            i = int(np.argmin(d))
            mid = 0.5 * (bs[b][i] + pts[j[i]])
            loc = float(self._local_size(mid[None, :])[0])
            out.append(dict(kind=kind, body=self.bodies[b].name, other=other, gap=float(d[i]), local=loc,
                            cells=float(d[i]) / max(loc, _TINY)))

        for p in self.mesh.patches:
            if p.type != 'wall' or not p.nFaces or any(p.name in bd.patches for bd in self.bodies):
                continue
            ids = self.wall_faces_bare[(self.wall_faces_bare >= p.startFace)
                                       & (self.wall_faces_bare < p.startFace + p.nFaces)]
            if ids.size:
                pts = _surface_samples(G, ids)
                for b in range(len(self.bodies)):
                    add('wall', b, p.name, pts)
        if self.stack_top_faces.size:
            pts = _surface_samples(G, self.stack_top_faces)
            for b in range(len(self.bodies)):
                add('wall', b, WALL_LAYER_TOP, pts)
        for a in range(len(self.bodies)):
            for b in range(len(self.bodies)):
                if a != b:
                    add('body', a, self.bodies[b].name, bs[b])
        for name, ids in self.free_patch_faces.items():
            pts = _surface_samples(G, ids)
            for b in range(len(self.bodies)):
                add('boundary', b, name, pts)
        return out

    def thickness(self, outer_faces):
        """Min over outer-interface points of the distance to the nearest protected point."""
        if outer_faces.size == 0:
            return 0.0
        pp = self.G.points_of(self.lab >= 2)
        if pp.size == 0:
            return 0.0
        _, flat, _, _ = _flatten_faces([self.mesh.faces[f] for f in outer_faces])
        pts = np.unique(flat)
        return float(cKDTree(self.mesh.points[pp]).query(self.mesh.points[pts])[0].min())

    def free_outer_faces(self, outer_faces):
        """Outer-interface faces whose retained side is not a static wall's layer stack.

        The stack is never displaced and the walls clearance already keeps the protected cells 2 local cell sizes from
        its top, so a buffer face resting on it needs no displacement-sized thickness: it could not be thicker than
        the gap to the wall, which is what made a body passing a wall at a small gap unzonable (REPORT_3dzones)."""
        outer_faces = np.asarray(outer_faces, dtype=np.int64)
        if outer_faces.size == 0 or not self.wall_layer.any():
            return outer_faces
        G = self.G
        o, n = G.own[outer_faces], G.nei[outer_faces]
        on_stack = np.where(self.lab[o] == 0, self.wall_layer[o], self.wall_layer[n])
        return outer_faces[~on_stack]

    def grow_ring(self):
        zone = self.lab >= 1
        new = self.G.ring(zone) & ~zone & ~self.wall_layer
        if not new.any():
            return False
        self.lab[new] = 1
        self.rings += 1
        return True

    def grow_buffer(self):
        while self.rings < _MAX_RINGS:
            if self.rings >= self.params.min_buffer_cells:
                if self.required_thickness <= 0.0:
                    break
                _, outer, _ = _interface_faces(self.G, self.lab)
                if self.thickness(self.free_outer_faces(outer)) >= self.required_thickness:
                    break
            if not self.grow_ring():
                break

    def smooth(self):
        """Fill concavities and remove one-cell spikes. True if anything changed."""
        G = self.G
        changed_any = False
        for _ in range(20):
            zone = self.lab >= 1
            cnt = G.zone_neighbour_count(zone)
            fill = (self.lab == 0) & (3 * cnt >= 2 * G.nFacesOfCell) & ~self.wall_layer
            spike = (self.lab == 1) & (cnt <= 1)
            if not fill.any() and not spike.any():
                break
            self.lab[fill] = 1
            self.lab[spike & ~fill] = 0
            changed_any = True
        return changed_any

    def evaluate(self):
        G, mesh, p = self.G, self.mesh, self.params
        lab = self.lab
        nb = len(self.bodies)
        rules = []
        aux = {}

        def rule(rid, ok, detail, cells=None):
            c = None
            if cells is not None and len(cells):
                c = np.unique(np.asarray(cells, dtype=np.int64))
            rules.append(RuleResult(rid, bool(ok), detail, c))

        bad_conn, bad_enc = [], []
        for b in range(nb):
            m = lab == 2 + b
            comp, n = G.components(m)
            if n > 1:
                bad_conn.append(np.flatnonzero(m & (comp != int(np.argmax(np.bincount(comp[m]))))))
            ow = np.unique(G.own[self.body_faces[b]])
            miss = ow[lab[ow] != 2 + b]
            if miss.size:
                bad_enc.append(miss)
        rule('zone.protected.connected', not bad_conn,
             'Each protected zone is one connected set of cells.' if not bad_conn
             else 'A protected zone splits into several disconnected parts.',
             np.concatenate(bad_conn) if bad_conn else None)
        rule('zone.protected.encloses_body', not bad_enc,
             'Every cell touching a body face is protected.' if not bad_enc
             else "Some cells touching a body face are not in that body's protected zone.",
             np.concatenate(bad_enc) if bad_enc else None)

        buf = lab == 1
        prot = lab >= 2
        aux['buffer_components'] = 0
        if not buf.any():
            rule('zone.buffer.connected', False,
                 'No buffer cells could be built around the protected zone.')
        else:
            comp, n = G.components(buf)
            o, ne = G.own[:G.nI], G.nei
            touch = np.zeros(n, dtype=bool)
            s1 = buf[o] & prot[ne]
            s2 = buf[ne] & prot[o]
            touch[comp[o[s1]]] = True
            touch[comp[ne[s2]]] = True
            orphans = np.flatnonzero(buf & ~touch[np.maximum(comp, 0)])
            aux['buffer_components'] = n
            rule('zone.buffer.connected', orphans.size == 0,
                 'Every buffer part is attached to a protected zone.' if orphans.size == 0
                 else 'Part of the buffer is not attached to any protected zone.', orphans)

        inner, outer, leak = _interface_faces(G, lab)
        rule('zone.buffer.separates', leak.size == 0,
             'The buffer fully separates protected zones from retained cells.' if leak.size == 0
             else 'A protected zone touches retained cells directly, with no buffer between.',
             np.concatenate([G.own[leak], G.nei[leak]]) if leak.size else None)

        thick = self.thickness(outer)
        aux['thickness'] = thick
        free = self.free_outer_faces(outer)
        thick_rule = self.thickness(free) if 0 < free.size != outer.size else thick
        t_ok = outer.size > 0 and (free.size == 0 or thick_rule >= self.required_thickness - 1e-12)
        if t_ok:
            td = f'Buffer thickness {thick_rule:.6g} m meets the required {self.required_thickness:.6g} m.'
        elif outer.size:
            td = f'Buffer thickness {thick_rule:.6g} m is below the required {self.required_thickness:.6g} m.'
        else:
            td = 'There are no retained cells outside the buffer.'
        rule('zone.buffer.thickness', t_ok, td)

        # Mesh motion moves every point closer than the written outerDistance to the protected points
        # (FINDINGS A). A non-wall domain boundary point that close would be pinned by its fixedValue
        # pointDisplacement while the body moves, compressing the cells between them.
        bd, bcells = self.boundary_clearance()
        od = outer_distance_from(thick, outer_face_cell_size(self.mesh, outer)) if outer.size else 0.0
        need = max(od, self.required_thickness)
        b_ok = bd >= need - 1e-9 * max(need, 1.0)
        rule('zone.clearance.boundary', b_ok,
             f'Protected zones are {bd:.6g} m from the nearest non-wall domain boundary point '
             f'(at least {need:.6g} m needed: outerDistance {od:.6g} m).' if b_ok
             else f'A protected zone is {bd:.6g} m from a non-wall domain boundary point; at least '
                  f'{need:.6g} m (outerDistance {od:.6g} m / required displacement) is needed so the '
                  'motion leaves the boundary still.', None if b_ok else bcells)

        zone = lab >= 1
        near = zone & (self.wall_dist < p.clearance_factor * G.cellSize)
        # the buffer may border a wall's layer stack; the protected zones keep the clearance from its top
        near_top = (lab >= 2) & (self.stack_dist < p.clearance_factor * G.cellSize)
        near_any = near | near_top
        if near_top.any() and not near.any():
            wd = f'Protected cells lie closer than {p.clearance_factor:g} local cell sizes to the top of a wall layer stack.'
        else:
            wd = f'Zone cells lie closer than {p.clearance_factor:g} local cell sizes to a wall.'
        rule('zone.clearance.walls', not near_any.any(),
             'Zones keep the required clearance from walls.' if not near_any.any() else wd,
             np.flatnonzero(near_any))

        bad_cl, bad_gap = [], []
        gap_detail = ''
        for a in range(nb):
            ma = lab == 2 + a
            pa = G.points_of(ma)
            cells_a = np.flatnonzero(ma)
            for b in range(nb):
                if a == b:
                    continue
                if a < b:
                    mb = lab == 2 + b
                    pb = G.points_of(mb)
                    if pa.size and pb.size:
                        d = cKDTree(mesh.points[pb]).query(mesh.points[pa])[0]
                        badp = pa[d < p.min_body_gap_factor * G.pointSize[pa]]
                        if badp.size:
                            pm = np.zeros(G.nP, dtype=bool)
                            pm[badp] = True
                            cm = np.zeros(G.nC, dtype=bool)
                            cm[G.cp_cell[pm[G.cp_pt]]] = True
                            bad_gap.append(np.flatnonzero(cm & (ma | mb)))
                            gap_detail = (f'Protected zones of {self.bodies[a].name!r} and '
                                          f'{self.bodies[b].name!r} are closer than '
                                          f'{p.min_body_gap_factor:g} cell sizes.')
                dd = self.body_tree[b].query(G.cellCentres[cells_a])[0]
                bad = dd < p.clearance_factor * G.cellSize[cells_a]
                if bad.any():
                    bad_cl.append(cells_a[bad])
        rule('zone.clearance.bodies', not bad_cl,
             'Protected zones keep the required clearance from other bodies.' if not bad_cl
             else f'A protected zone lies closer than {p.clearance_factor:g} local cell sizes to another body.',
             np.concatenate(bad_cl) if bad_cl else None)
        rule('zone.bodies.gap', not bad_gap,
             'Protected zones keep the minimum gap.' if not bad_gap else gap_detail,
             np.concatenate(bad_gap) if bad_gap else None)

        s_in = _orientation(G, inner, lab >= 2)
        s_out = _orientation(G, outer, lab == 1)
        ci = _surface_check(G, inner, s_in, p.max_interface_normal_turn_deg)
        co = _surface_check(G, outer, s_out, p.max_interface_normal_turn_deg, self.free_edge_keys)
        aux.update(inner_check=ci, outer_check=co, inner=(inner, s_in), outer=(outer, s_out))

        def fcells(fs):
            return np.concatenate([G.own[fs], G.nei[fs]]) if len(fs) else None

        both_man = ci['manifold'] and co['manifold']
        man_ok = both_man and inner.size > 0 and outer.size > 0
        if man_ok:
            md = 'Both zone interfaces are closed manifold surfaces.'
        elif inner.size == 0 or outer.size == 0:
            md = 'A zone interface is missing.'
        else:
            md = 'A zone interface has an edge not shared by exactly two interface faces.'
        rule('zone.interface.closed_manifold', man_ok, md,
             fcells(np.concatenate([ci['bad_manifold_faces'], co['bad_manifold_faces']]).astype(np.int64)))
        pinch_ok = both_man and ci['pinch'] and co['pinch']
        pp = np.concatenate([ci['bad_pinch_points'], co['bad_pinch_points']])
        pc = None
        if pp.size:
            pm = np.zeros(G.nP, dtype=bool)
            pm[pp] = True
            pc = G.cp_cell[pm[G.cp_pt]]
        if pinch_ok:
            pd = 'No interface vertex is pinched.'
        elif not both_man:
            pd = 'Pinch check not possible because an interface is not manifold.'
        else:
            pd = 'An interface surface touches itself at a vertex.'
        rule('zone.interface.no_pinch', pinch_ok, pd, pc)
        turn_ok = ci['turn'] and co['turn']
        rule('zone.interface.normal_turn', turn_ok,
             f'Concave interface edges turn by at most {p.max_interface_normal_turn_deg:g} degrees.' if turn_ok
             else f'An interface has a concave edge turning more than {p.max_interface_normal_turn_deg:g} degrees.',
             fcells(np.concatenate([ci['bad_turn_faces'], co['bad_turn_faces']]).astype(np.int64)))
        # the buffer (hence the window) may reach the domain boundary; the rigidly moving protected zone may not
        tb = (lab >= 2) & self.touches_boundary
        rule('zone.interface.domain_boundary', not tb.any(),
             'The protected zones stay clear of the domain boundary.' if not tb.any()
             else 'A protected zone reaches the domain boundary; it moves rigidly and cannot.',
             np.flatnonzero(tb))
        return rules, aux

    def repair(self, aux):
        """Fill concave notches of either interface. True if the labelling changed."""
        G, lab = self.G, self.lab
        changed = False
        co, ci = aux['outer_check'], aux['inner_check']
        # Edge shared by four interface faces: cells of one side meet only along that edge.
        # Pull the lower-side cells into the higher zone (never shrink a protected zone).
        fs = ci['repair_faces']
        if fs.size:
            o, n = G.own[fs], G.nei[fs]
            m1 = (lab[o] >= 2) & (lab[n] == 1)
            m2 = (lab[n] >= 2) & (lab[o] == 1)
            if m1.any() or m2.any():
                lab[n[m1]] = lab[o[m1]]
                lab[o[m2]] = lab[n[m2]]
                changed = True
        fs = co['repair_faces']
        if fs.size:
            cells = np.concatenate([G.own[fs], G.nei[fs]])
            cells = cells[(lab[cells] == 0) & ~self.wall_layer[cells]]
            if cells.size:
                lab[cells] = 1
                changed = True
        if changed:
            return True
        if not co['turn']:
            fs = co['bad_turn_faces']
            cells = np.concatenate([G.own[fs], G.nei[fs]])
            cells = cells[(lab[cells] == 0) & ~self.wall_layer[cells]]
            if cells.size:
                lab[cells] = 1
                changed = True
        if not ci['turn']:
            fs = ci['bad_turn_faces']
            o, n = G.own[fs], G.nei[fs]
            m1 = (lab[o] >= 2) & (lab[n] == 1)
            m2 = (lab[n] >= 2) & (lab[o] == 1)
            if m1.any() or m2.any():
                lab[n[m1]] = lab[o[m1]]
                lab[o[m2]] = lab[n[m2]]
                changed = True
        return changed


_CLEARANCE_RULES = frozenset({'zone.clearance.walls', 'zone.clearance.bodies', 'zone.bodies.gap',
                              'zone.clearance.boundary'})
# rules a buffer squeezed against a wall or boundary fails together with the clearance rule: they are the same
# problem, so a zone set failing only these (and at least one clearance rule) is retried with narrower parameters
_SQUEEZE_RULES = frozenset({'zone.interface.closed_manifold', 'zone.interface.no_pinch',
                            'zone.interface.normal_turn', 'zone.interface.domain_boundary'})
_KIND_OF_RULE = {'zone.clearance.walls': 'wall', 'zone.clearance.bodies': 'body', 'zone.bodies.gap': 'body',
                 'zone.clearance.boundary': 'boundary'}
WALL_LAYER_TOP = 'wall layer top'


def _failed(zs: ZoneSet) -> set:
    return {r.rule for r in zs.report.rules if not r.passed}


def build_zones(mesh: PolyMeshTopology, bodies, params: ZoneParameters,
                layer_membership=None, robust: Optional[WallContactParameters] = None) -> ZoneSet:
    """Construct protected zones, buffer, point zones and interfaces for `bodies`.

    layer_membership: optional per-cell layer index (-1 = not a layer cell)
    from FoamMesh metadata; without it layer stacks are detected geometrically.
    Never raises for an unsuitable mesh: the returned ZoneSet.report is
    INELIGIBLE and names the failing rules and cells.

    With ``robust.adaptive_narrowing`` a zone set that fails only clearance/gap rules is retried with fewer
    extra protected rings and then fewer buffer cells; ``manifest['zone_parameters_used']`` says what was used.
    When the narrowest attempt still fails a clearance/gap rule, ``manifest['contacts']`` lists the gaps.
    """
    bodies = list(bodies)
    if not bodies:
        raise ValueError('build_zones needs at least one body')
    robust = robust or WallContactParameters()
    G = _Geo(mesh)
    zs, st = _build_once(G, mesh, bodies, params, layer_membership, robust)
    used = lambda p, n: {'extra_protected_rings': int(p.extra_protected_rings),
                         'min_buffer_cells': int(p.min_buffer_cells), 'attempts': n, 'narrowed': n > 1,
                         'requested': {'extra_protected_rings': int(params.extra_protected_rings),
                                       'min_buffer_cells': int(params.min_buffer_cells)}}
    zs.manifest['zone_parameters_used'] = used(params, 1)

    def retry(z):                       # clearance is among the failures and nothing unrelated to it fails
        f = _failed(z)
        return bool(f & _CLEARANCE_RULES) and f <= (_CLEARANCE_RULES | _SQUEEZE_RULES)

    if not zs.report.ok and robust.adaptive_narrowing and retry(zs):
        best, best_st, tries = zs, st, 1
        rings = max(int(params.extra_protected_rings), 0)
        r_ok = rings
        rmin = min(max(int(robust.min_protected_rings), 0), rings)
        cmin = min(int(robust.min_buffer_cells_floor), int(params.min_buffer_cells))
        stages = [(r, int(params.min_buffer_cells)) for r in range(rings - 1, rmin - 1, -1)]
        done = False
        for stage in (0, 1):
            if stage == 1:                                    # then fewer buffer cells, at the narrowest rings that worked
                stages = [(r_ok, c) for c in range(int(params.min_buffer_cells) - 1, cmin - 1, -1)]
            for r, c in stages:
                tries += 1
                q = dataclasses.replace(params, extra_protected_rings=r, min_buffer_cells=c)
                cand, cst = _build_once(G, mesh, bodies, q, layer_membership, robust)
                cand.manifest['zone_parameters_used'] = used(q, tries)
                if cand.report.ok or retry(cand):
                    best, best_st = cand, cst
                    if stage == 0:
                        r_ok = r
                if cand.report.ok:
                    done = True
                    break
                if stage == 0 and not retry(cand):
                    break                                     # fewer rings only get worse (a protected zone that splits)
            if done:
                break
        zs, st = best, best_st
        zs.manifest['params'] = dataclasses.asdict(params)
    if not zs.report.ok and _failed(zs) & _CLEARANCE_RULES:
        zs.manifest['contacts'] = st.contacts()
    return zs


def contact_diagnosis(mesh: PolyMeshTopology, bodies, params: ZoneParameters, layer_membership=None,
                      robust: Optional[WallContactParameters] = None) -> list:
    """Gaps of every body to the static walls (or their layer tops), the other bodies and the open boundaries, in
    metres and local cell sizes (see :meth:`_State.contacts`). Builds no zones."""
    bodies = list(bodies)
    if not bodies:
        return []
    G = _Geo(mesh)
    return _State(G, mesh, bodies, params, layer_membership, robust).contacts()


def tightest_contact(entries, kinds=None):
    """The entry with the fewest local cells across the gap (restricted to ``kinds``), or None."""
    pool = [e for e in entries if kinds is None or e['kind'] in kinds]
    return min(pool, key=lambda e: e['cells']) if pool else None


def contact_stop_message(entry: dict, time_name: str = '', why: str = '') -> str:
    """Text of a named stop: ``contact: wall|body ...`` or ``boundary: ...`` with the gap in metres and cell sizes."""
    gap = (f"{entry['gap']:.4g} m ({entry['cells']:.2f} local cells of {entry['local']:.4g} m)")
    when = f' at t={time_name}' if time_name else ''
    if entry['kind'] == 'boundary':
        head = f"boundary: body '{entry['body']}' is {gap} from the open boundary patch '{entry['other']}'"
    elif entry['kind'] == 'body':
        head = f"contact: body - body '{entry['body']}' is {gap} from body '{entry['other']}'"
    elif entry['other'] == WALL_LAYER_TOP:
        head = f"contact: wall - body '{entry['body']}' is {gap} from the top of the wall layer stack"
    else:
        head = f"contact: wall - body '{entry['body']}' is {gap} from wall patch '{entry['other']}'"
    return head + when + (f'; {why}' if why else '')


def named_stop_from_zones(zs: ZoneSet, time_name: str = '') -> str:
    """'' or the named stop for a zone set that failed a clearance/gap rule at the narrowest parameters.

    Only when the gap is within what the zones themselves need (protected rings + buffer cells + the clearance,
    in local cells): a larger gap means the zones failed for another reason (for example a displacement that does
    not fit the domain), which is not a contact."""
    failed = _failed(zs) & _CLEARANCE_RULES
    entries = zs.manifest.get('contacts')
    if not failed or not entries:
        return ''
    e = tightest_contact(entries, {_KIND_OF_RULE[r] for r in failed})
    if e is None:
        return ''
    u = zs.manifest.get('zone_parameters_used', {})
    rings, buf = int(u.get('extra_protected_rings', 0)), int(u.get('min_buffer_cells', 0))
    reach = rings + buf + float(zs.manifest.get('params', {}).get('clearance_factor', 2.0)) + 1.0
    if e['cells'] > reach:
        return ''
    return contact_stop_message(e, time_name, f"no zones fit even with {rings} protected ring{'s' if rings != 1 else ''} "
                                              f"and {buf} buffer cells")


def named_stop_from_gap(entries, robust: WallContactParameters, time_name: str = '') -> str:
    """'' or the named stop for a body closer than ``robust.contact_gap_cells`` local cells to a wall, body or open boundary."""
    if robust.contact_gap_cells <= 0:
        return ''
    e = tightest_contact(entries)
    if e is None or e['cells'] >= robust.contact_gap_cells:
        return ''
    return contact_stop_message(e, time_name, f'below the contact gap of {robust.contact_gap_cells:g} local cells')


def _build_once(G: _Geo, mesh: PolyMeshTopology, bodies, params: ZoneParameters, layer_membership, robust):
    st = _State(G, mesh, bodies, params, layer_membership, robust)
    st.grow_buffer()
    rules, aux = st.evaluate()
    iterations = 0
    while not all(r.passed for r in rules) and iterations < _MAX_ADJUST_ITERATIONS:
        iterations += 1
        changed = st.smooth()
        if not changed:
            failing = {r.rule for r in rules if not r.passed}
            if 'zone.buffer.thickness' in failing and st.grow_ring():
                changed = True
            elif 'zone.buffer.connected' in failing and not (st.lab == 1).any() and st.grow_ring():
                changed = True
            else:
                changed = st.repair(aux)
        if not changed:
            break
        rules, aux = st.evaluate()

    lab = st.lab
    inner, s_in = aux['inner']
    outer, s_out = aux['outer']
    protected, ppoints = {}, {}
    for b, body in enumerate(bodies):
        m = lab == 2 + b
        protected[body.name] = np.flatnonzero(m).astype(np.int64)
        ppoints[body.name] = G.points_of(m).astype(np.int64)
    thick = float(aux['thickness'])
    ok = all(r.passed for r in rules)
    report = EligibilityReport(
        remeshability=Remeshability.ELIGIBLE if ok else Remeshability.INELIGIBLE,
        generator=Generator.UNKNOWN, rules=rules)
    manifest = {
        'params': dataclasses.asdict(params),
        'bodies': {b.name: list(b.patches) for b in bodies},
        'rules_passed': [r.rule for r in rules if r.passed],
        'rules_failed': [r.rule for r in rules if not r.passed],
        'mesh_fingerprint': mesh_fingerprint(mesh),
        'layer_source': 'metadata' if layer_membership is not None else 'detected',
        'stack_cells': dict(st.n_stack),
        'buffer_rings': st.rings,
        'adjust_iterations': iterations,
        'buffer_components': int(aux['buffer_components']),
        'min_buffer_thickness': thick,
        'wall_layer_cells': int(st.wall_layer.sum()),
    }
    return (ZoneSet(
        protected=protected,
        buffer=np.flatnonzero(lab == 1).astype(np.int64),
        protected_points=ppoints,
        interface_inner=(inner.astype(np.int64), s_in < 0),
        interface_outer=(outer.astype(np.int64), s_out < 0),
        min_buffer_thickness=thick, report=report, manifest=manifest), st)


def apply_zones(mesh: PolyMeshTopology, zones: ZoneSet) -> PolyMeshTopology:
    """Copy of `mesh` with the zones written into cellZones/faceZones/pointZones."""
    out = copy.copy(mesh)
    out.cellZones = {k: np.array(v, dtype=np.int64) for k, v in mesh.cellZones.items()}
    out.faceZones = {k: (np.array(v[0], dtype=np.int64), np.array(v[1], dtype=bool))
                     for k, v in mesh.faceZones.items()}
    out.pointZones = {k: np.array(v, dtype=np.int64) for k, v in mesh.pointZones.items()}
    for body, cells in zones.protected.items():
        out.cellZones[ZoneSet.PROTECTED_CELLZONE.format(body=body)] = np.array(cells, dtype=np.int64)
    out.cellZones[ZoneSet.BUFFER_CELLZONE] = np.array(zones.buffer, dtype=np.int64)
    for body, pts in zones.protected_points.items():
        out.pointZones[ZoneSet.PROTECTED_POINTZONE.format(body=body)] = np.array(pts, dtype=np.int64)
    for name, (ids, flips) in ((ZoneSet.INNER_FACEZONE, zones.interface_inner),
                               (ZoneSet.OUTER_FACEZONE, zones.interface_outer)):
        out.faceZones[name] = (np.array(ids, dtype=np.int64), np.array(flips, dtype=bool))
    return out
