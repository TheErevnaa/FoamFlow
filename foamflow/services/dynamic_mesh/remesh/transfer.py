"""Field transfer between the old and the new mesh of a local remesh.

See planning/MOVING_BODY_REMESHING_PLAN.md ("Field transfer"). Pure numpy and
the standard library: no Qt, no CoreDB, no OpenFOAM needed.

Public API
----------
build_cell_map(old, new, replaced_old_cells) -> CellMap
RegionInterpolator(old, new, cell_map)          reusable sample/locate step
interpolate_region(old, new, cell_map, values, bounds=None) -> new values
transfer_case(old_case_dir, new_case_dir, time_name, cell_map, *, old_mesh, new_mesh, ...)
conservation(old, new, fields, rho_ref, U_ref, ...) -> list[ConservationDelta]
read_field_file / FieldFile                       ASCII OpenFOAM field reader/writer

Interpolation method (documented choice: quadrature, not exact intersection)
---------------------------------------------------------------------------
Every replaced new cell is decomposed into tetrahedra (cell centre + face
centre + face edge), each tet is subdivided `level` times (8 children per
level) and carries a 4-point quadrature rule. Each sample point is located in
the candidate old cells (replaced old cells and their face neighbours, tested
against the cell's face planes). The new cell value is the volume-weighted
mean of the located old cell values (a first-order, bounded, monotone
operator: the result lies inside the range of the old values, so alpha stays
in [0, 1]). It is followed by an exact conservation fix-up: the region
integral of every component is forced to equal the old replaced cells'
integral. The correction is distributed in proportion to the headroom to the
bound (bounded side) or uniformly (unbounded side) so bounds are never broken;
if the correction cannot fit inside the bounds a ValueError is raised.

Second order (order=2, setting transferOrder second; planning WP1.4): transfer_order2.py replaces the quadrature samples by
the exact intersections of the replaced new cells with the old cells (supermesh, tetrahedron clipping) and integrates a
limited linear reconstruction (least-squares gradient, Barth-Jespersen limiter, so no new extrema) over each
intersection. The conservation fix-up and the volume policy below apply unchanged, and the first-order operator stays the
default and the fallback. A compressible case reconstructs the conserved products (rho, rho U, rho E) exactly as before.

Volume mismatch: the replaced volumes must agree within 1e-6 + (1 - coverage_min), where coverage_min is the
interface coverage the caller already gated (snappy does not reproduce non-axis-aligned stair corners exactly).
With a mismatch the region integral cannot be conserved and uniform fields preserved at once. volume_mode='mean'
(default) conserves the volume-weighted mean (uniform fields stay uniform; the integral changes by exactly the
volume change); 'integral' conserves the integral (to round-off) and shifts a uniform field by the mismatch.

Because old values are cell-centre (piecewise constant) data, a linear field
is reproduced in the region only to O(h_old * |grad|) (<= one old cell size
times the gradient); retained cells are exact copies.

Flux handling (surface fields, `phi`, `phi_0`, ...)
---------------------------------------------------
Retained faces (matched by point set) copy the old flux, sign-corrected for
orientation. All other faces get flux = (U_f . Sf), with U_f the linear
interpolation of the transferred velocity (U, U_0 for phi_0, ...), times the
face density for mass-flux fields. These faces are reported in
`TransferReport.flux_rebuilt_faces`. This flux is NOT divergence free.
The driver does not need a separate projection tool: in v13 foamRun
(incompressibleFluid / fluid modules) the first pimple corrector builds
phiHbyA from the transferred U and projects it through the pressure equation,
which restores continuity before any flux is used for transport; the old-time
phi_0 only enters ddtCorr, whose effect is bounded. The driver must therefore
(1) restart with a non-zero number of correctors (nCorrectors >= 2 for the
first step is advised) and (2) check the first-step continuity error. The
helper `flux_divergence` gives the cell-wise residual of the transferred flux
for acceptance checks. Chosen over a standalone Poisson projection because
it needs no extra solver and no OpenFOAM utility (v13 has no stand-alone flux
projection application in foamPostProcess).

Compressible transfer (compressible_transfer = 'auto' | 'on' | 'off')
-----------------------------------------------------------------------
Transferring U and T on their own conserves them component-wise, which conserves neither momentum nor energy
where the density jumps (a shock). When a `rho` field is transferred (or `gas_constant` R is given and p has
pressure dimensions [1 -1 -2], then rho = p / (R T) is evaluated on the old cells; v13 does not write rho for
a thermophysical case), rho is transferred first and the specific quantities are transferred as mass-weighted
products: rho*U, and rho*T (T stands in for the specific internal energy e at constant cv), rho*e, rho*h. Each
product goes through the same quadrature operator and the same exact conservation fix-up, then is divided by
the new rho. The quotient of two bounded averages is a rho-weighted mean of the old values, so it stays in the
old local range (the fix-up shifts are round-off when the volumes agree). With `cv` given and U present, T and
e are transferred through the TOTAL energy rho*(cv T + |U|^2/2) and recovered as T = (E/rho - |U|^2/2)/cv, so
that mass, momentum and total energy are all conserved to round-off (volume_mode='integral'); if that would give
T <= 0 in a cell the level falls back to rho*T (internal energy only) with a warning. Old-time fields use the
old-time rho of the same level (`U_0` with `rho_0`); without it they are transferred as before.
'auto' = on where rho is available, otherwise exactly the component-wise transfer (incompressible results
are unchanged); 'on' behaves the same but warns when rho cannot be obtained; 'off' is the component-wise
transfer. In 'on'/'auto' a pressure `p`/`p_rgh` (dimensions [1 -1 -2]) is bounded (0, inf); a kinematic p stays
unbounded, and 'off' keeps the old (unbounded) behaviour. `TransferReport` records the mode, the mass-weighted
fields and the mass/momentum/energy deltas.

Thermodynamic consistency (planning/remesh_p0/CONSERVATION_CONTRACT.md, section 4): when the equation of state is
known (the case's `constant/physicalProperties` or `thermophysicalProperties` read by `read_thermo`, perfectGas only, or
`gas_constant` from the settings) p of every rebuilt cell is NOT transferred. It is rebuilt as p = rho R T from the
transferred conserved variables, so p - rho R T is round-off per rebuilt cell (`TransferReport.eos_mismatch_max`).
Other equations of state refuse with `UnsupportedThermoError` naming the model. `eos_reconstruct=False` keeps the old
independent transfer of p (negative control only: it leaves a mismatch of several percent across a shock).

Volume policy (`volume_mode` / `volume_policy`): 'mean' = 'preserve_constants', 'integral' = 'conserve_integral'.
Every event reports the three numbers of the contract: (a) `conservation_event[q]['remap_defect']`, (b)
`volume_mismatch`, (c) `integrals[q]` (old/new window and domain integrals, for the solver-balance drift).

First-order fallback: an old-time field (`*_0`) that cannot be transferred with the same map (not a
transferable class, a uniform/vector surface field, a `phi_0` whose `U_0` is missing so it would be
built from the new-time `U`) is listed in `TransferReport.first_order_fallback` with a warning. The
solver then has no valid old time level for that field, so the first step after the restart is
first order (Euler). Binary and gzip-compressed fields are read (``binary_to_ascii``, ``read_field_file``) and written back as ascii.

CrankNicolson rate state: v13 writes `CrankNicolson:ddt0(T)` (the previous time derivative). It is a rate,
so the plain interpolation used for history values does not commute with the spatial operator and
injects a dt-proportional error at every event. Measured (planning/remesh_p0/PHASE4_TRANSFER.md): interpolating it
gives an observed order of 1.0; dropping it (the solver then takes one Euler step) keeps 2.0. It is therefore
removed by default and listed in `first_order_fallback`; `keep_rate_state=True` restores the interpolation.

Derived fields removed (OpenFOAM recomputes them): wall distance (`y`,
`wallDist`, `nearWallDist`), `meshPhi*`, `Uf*` fields and the old-time cell volumes `Vc0`/`Vc00` (the
`ddt0(...)` rate state is dropped too, see above). OpenFOAM 13 reads `Vc0` and `meshPhi` only if present; without
them the first step after the event takes the old volumes as the new mesh's own, which is what a mesh that has not
moved since the event has. Interpolating a cell volume onto cells of another size would be wrong.

Patches: nonConformal patches in v13 are `nonConformalCyclic`,
`nonConformalError`, `nonConformalProcessorCyclic` (constraint types, the
field patch type equals the patch type) and `nonConformalMappedWall` (a wall
derived patch). New patches absent from the old field get `zeroGradient`
(volume fields), `calculated` (surface fields), constraint types as above;
these are listed in `TransferReport.defaulted_patches` so the caller can
apply the case's real boundary conditions.

FoamFlow has no reusable generic OpenFOAM field reader (only the particle
reader in base/render/particle_io.py), so a compact ASCII reader/writer is
included here. Binary and compressed fields are refused.
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.spatial import cKDTree

from foamflow.services.dynamic_mesh.remesh.contracts import (
    CellMap, ConservationDelta, PolyMeshTopology)


class FieldFormatError(ValueError):
    """A field file FoamFlow cannot read (binary, compressed, malformed)."""


class UnmatchedCellsError(ValueError):
    def __init__(self, ids):
        self.ids = np.asarray(ids, dtype=np.int64)
        super().__init__(f'{self.ids.size} retained old cells have no unique match in the new mesh: '
                         f'{self.ids[:20].tolist()}')


# ==========================================================================
# Geometry
# ==========================================================================

@dataclass
class _Geom:
    Cf: np.ndarray
    Sf: np.ndarray
    C: np.ndarray
    V: np.ndarray
    cell_faces: list
    cell_points: list
    scale: float


def _face_geometry(mesh: PolyMeshTopology):
    pts = np.asarray(mesh.points, dtype=float)
    nF = mesh.nFaces
    Cf = np.zeros((nF, 3))
    Sf = np.zeros((nF, 3))
    lens = np.array([len(f) for f in mesh.faces])
    for k in np.unique(lens):
        idx = np.nonzero(lens == k)[0]
        P = pts[np.stack([np.asarray(mesh.faces[i]) for i in idx])]      # (n,k,3)
        ce = P.mean(axis=1)
        p1 = np.roll(P, -1, axis=1)
        n = np.cross(p1 - P, ce[:, None, :] - P)
        sumN = n.sum(axis=1)
        a = np.einsum('nkj,nj->nk', n, sumN)
        ctri = (P + p1 + ce[:, None, :]) / 3.0
        sumA = a.sum(axis=1)
        cf = (a[..., None] * ctri).sum(axis=1) / np.where(sumA == 0, 1.0, sumA)[:, None]
        cf = np.where((sumA == 0)[:, None], ce, cf)
        Cf[idx] = cf
        Sf[idx] = 0.5 * sumN
    return Cf, Sf


_GEOM_CACHE: list = []       # [(mesh, fingerprint, _Geom)], most recent last; at most _GEOM_CACHE_SIZE


_GEOM_CACHE_SIZE = 4


def _mesh_fingerprint(mesh: PolyMeshTopology) -> tuple:
    pts = np.asarray(mesh.points)
    return (pts.shape, float(pts.sum()), float(np.abs(pts).sum()), len(mesh.faces), int(mesh.nInternalFaces))


def _geometry(mesh: PolyMeshTopology) -> _Geom:
    """Face and cell geometry of ``mesh``, computed once per mesh object (an event asked for the same two meshes
    eight times: 68 s of the 1666 s of the t3-box translate rung). The cached value is dropped when the points change."""
    fp = _mesh_fingerprint(mesh)
    for k, (m, f, g) in enumerate(_GEOM_CACHE):
        if m is mesh and f == fp:
            _GEOM_CACHE.append(_GEOM_CACHE.pop(k))
            return g
    g = _geometry_uncached(mesh)
    _GEOM_CACHE.append((mesh, fp, g))
    del _GEOM_CACHE[:-_GEOM_CACHE_SIZE]
    return g


def _geometry_uncached(mesh: PolyMeshTopology) -> _Geom:
    Cf, Sf = _face_geometry(mesh)
    nC = mesh.nCells
    own = np.asarray(mesh.owner)
    nei = np.asarray(mesh.neighbour)
    nI = nei.size
    cnt = np.bincount(own, minlength=nC) + np.bincount(nei, minlength=nC)
    cEst = np.zeros((nC, 3))
    for d in range(3):
        cEst[:, d] = (np.bincount(own, Cf[:, d], nC) + np.bincount(nei, Cf[:nI, d], nC)) / np.maximum(cnt, 1)
    pyr_o = np.einsum('ij,ij->i', Sf, Cf - cEst[own])
    pyr_n = np.einsum('ij,ij->i', Sf[:nI], cEst[nei] - Cf[:nI])
    pc_o = 0.75 * Cf + 0.25 * cEst[own]
    pc_n = 0.75 * Cf[:nI] + 0.25 * cEst[nei]
    sv = np.bincount(own, pyr_o, nC) + np.bincount(nei, pyr_n, nC)
    C = np.zeros((nC, 3))
    for d in range(3):
        C[:, d] = (np.bincount(own, pyr_o * pc_o[:, d], nC) + np.bincount(nei, pyr_n * pc_n[:, d], nC)) \
                  / np.where(sv == 0, 1.0, sv)
    V = sv / 3.0
    # cell -> faces, cell -> points
    fid = np.concatenate([np.arange(own.size), np.arange(nI)])
    cid = np.concatenate([own, nei])
    order = np.argsort(cid, kind='stable')
    fid, cid = fid[order], cid[order]
    bounds = np.searchsorted(cid, np.arange(nC + 1))
    cell_faces = [fid[bounds[c]:bounds[c + 1]] for c in range(nC)]
    cell_points = []
    for c in range(nC):
        cell_points.append(np.unique(np.concatenate([np.asarray(mesh.faces[f]) for f in cell_faces[c]])))
    pts = np.asarray(mesh.points)
    scale = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))) or 1.0
    return _Geom(Cf, Sf, C, V, cell_faces, cell_points, scale)


def _quant_key(arr: np.ndarray, tol: float) -> bytes:
    q = np.round(arr / tol).astype(np.int64)
    order = np.lexsort(q.T[::-1])
    return q[order].tobytes()


def _face_keys(mesh: PolyMeshTopology, tol: float):
    pts = np.asarray(mesh.points)
    return [_quant_key(pts[np.asarray(f)], tol) for f in mesh.faces]


# ==========================================================================
# Cell map
# ==========================================================================

def build_cell_map(old: PolyMeshTopology, new: PolyMeshTopology, replaced_old_cells,
                   rel_tol: float = 1e-9) -> CellMap:
    """Match retained old cells to new cells by geometry, never by index.

    A pair matches when its point-coordinate sets are equal within `tol`
    (tol = rel_tol * mesh diagonal) AND centres agree within tol AND volumes
    agree within 1e-6 relative. Raises UnmatchedCellsError (ids = old cells)
    if a retained old cell has no unique match.
    """
    go, gn = _geometry(old), _geometry(new)
    tol = rel_tol * max(go.scale, gn.scale)
    replaced_old = np.unique(np.asarray(replaced_old_cells, dtype=np.int64))
    nO, nN = old.nCells, new.nCells
    retained_old = np.setdiff1d(np.arange(nO), replaced_old)
    po, pn = np.asarray(old.points), np.asarray(new.points)

    def sig(g, pts, c):
        return _quant_key(pts[g.cell_points[c]], tol)

    new_sig = {}
    for c in range(nN):
        new_sig.setdefault(sig(gn, pn, c), []).append(c)

    match = {}
    used = {}
    for c in retained_old:
        cand = new_sig.get(sig(go, po, c), [])
        if len(cand) == 1:
            n = cand[0]
            if (np.linalg.norm(gn.C[n] - go.C[c]) <= 1e3 * tol
                    and abs(gn.V[n] - go.V[c]) <= 1e-6 * abs(go.V[c])):
                match[int(c)] = n
    # tolerance fallback (quantisation edge) for what is left, by brute force
    left = [int(c) for c in retained_old if int(c) not in match]
    taken = set(match.values())
    if left:
        free = np.array([n for n in range(nN) if n not in taken], dtype=np.int64)
        for c in left:
            if free.size == 0:
                break
            d = np.linalg.norm(gn.C[free] - go.C[c], axis=1)
            ok = np.nonzero((d <= 1e3 * tol) & (np.abs(gn.V[free] - go.V[c]) <= 1e-6 * abs(go.V[c])))[0]
            good = []
            for j in ok:
                n = int(free[j])
                a, b = po[go.cell_points[c]], pn[gn.cell_points[n]]
                if a.shape == b.shape:
                    sa, sb = a[np.lexsort(a.T[::-1])], b[np.lexsort(b.T[::-1])]
                    if np.abs(sa - sb).max() <= 1e3 * tol:
                        good.append(n)
            if len(good) == 1:
                match[c] = good[0]
                taken.add(good[0])
    unmatched = [int(c) for c in retained_old if int(c) not in match]
    if unmatched:
        raise UnmatchedCellsError(unmatched)
    r_old = np.array(sorted(match), dtype=np.int64)
    r_new = np.array([match[int(c)] for c in r_old], dtype=np.int64)
    if np.unique(r_new).size != r_new.size:   # unreachable: matches are taken once
        raise UnmatchedCellsError(r_old)
    replaced_new = np.setdiff1d(np.arange(nN), r_new)
    return CellMap(retained_old=r_old, retained_new=r_new, replaced_new=replaced_new,
                   replaced_old=replaced_old)


# ==========================================================================
# Region interpolation
# ==========================================================================

_QA, _QB = 0.1381966011250105, 0.5854101966249685
_QUAD = np.array([[_QB, _QA, _QA, _QA], [_QA, _QB, _QA, _QA], [_QA, _QA, _QB, _QA], [_QA, _QA, _QA, _QB]])


def _split_tets(T: np.ndarray, vol: np.ndarray):
    v0, v1, v2, v3 = (T[:, i] for i in range(4))
    m01, m02, m03 = (v0 + v1) / 2, (v0 + v2) / 2, (v0 + v3) / 2
    m12, m13, m23 = (v1 + v2) / 2, (v1 + v3) / 2, (v2 + v3) / 2
    kids = [(v0, m01, m02, m03), (v1, m01, m12, m13), (v2, m02, m12, m23), (v3, m03, m13, m23),
            (m02, m13, m01, m03), (m02, m13, m03, m23), (m02, m13, m23, m12), (m02, m13, m12, m01)]
    out = np.concatenate([np.stack(k, axis=1) for k in kids], axis=0)
    return out, np.tile(vol / 8.0, 8)


def _cell_samples(mesh, g: _Geom, cells: np.ndarray, level: int):
    """Quadrature points and signed weights for the given cells."""
    own, nI = np.asarray(mesh.owner), mesh.nInternalFaces
    pts = np.asarray(mesh.points)
    cells = np.asarray(cells, dtype=np.int64)
    # (cell, face) pairs in cell-major order, then grouped by face size so each group is one array op
    pc = np.concatenate([np.full(len(g.cell_faces[int(c)]), i, dtype=np.int64) for i, c in enumerate(cells)])
    pf = np.concatenate([np.asarray(g.cell_faces[int(c)], dtype=np.int64) for c in cells])
    flen = np.array([len(f) for f in mesh.faces], dtype=np.int64)
    pk = flen[pf]
    off = np.concatenate([[0], np.cumsum(pk)])
    T = np.empty((int(off[-1]), 4, 3))
    vol = np.empty(int(off[-1]))
    oi = np.repeat(pc, pk)
    for k in np.unique(pk):
        sel = np.nonzero(pk == k)[0]
        f, ci = pf[sel], cells[pc[sel]]
        P = pts[np.stack([np.asarray(mesh.faces[int(i)]) for i in f])]            # (n,k,3)
        P1 = np.roll(P, -1, axis=1)
        cf, cc = g.Cf[f][:, None, :], g.C[ci][:, None, :]
        sgn = np.where(own[f] == ci, 1.0, -1.0)
        nrm = np.cross(P - cf, P1 - cf)
        v = sgn[:, None] * np.einsum('nkj,nj->nk', nrm, (cf - cc)[:, 0, :]) / 6.0
        pos = (off[sel][:, None] + np.arange(k)[None, :]).ravel()
        T[pos] = np.stack([np.broadcast_to(cc, P.shape), P, P1, np.broadcast_to(cf, P.shape)], axis=2).reshape(-1, 4, 3)
        vol[pos] = v.ravel()
    for _ in range(level):
        T, vol = _split_tets(T, vol)
        oi = np.tile(oi, 8)
    X = np.einsum('qa,tax->tqx', _QUAD, T).reshape(-1, 3)
    W = np.repeat(vol / 4.0, 4)
    S = np.repeat(oi, 4)
    return X, W, S


VOLUME_POLICIES = {'mean': 'mean', 'preserve_constants': 'mean', 'preserveConstants': 'mean',
                   'integral': 'integral', 'conserve_integral': 'integral', 'conserveIntegral': 'integral'}


def normalise_volume_policy(mode: str) -> str:
    """'mean' (= preserveConstants) or 'integral' (= conserveIntegral); anything else is refused."""
    try:
        return VOLUME_POLICIES[str(mode)]
    except KeyError:
        raise ValueError("volume policy must be 'preserveConstants' ('mean') or 'conserveIntegral' ('integral')")


TRANSFER_ORDERS = {1: 1, 2: 2, 'first': 1, 'second': 2, 'firstOrder': 1, 'secondOrder': 2, 'first_order': 1,
                   'second_order': 2}


def normalise_transfer_order(order) -> int:
    """1 ('first') = the monotone volume-weighted mean; 2 ('second') = limited gradient reconstruction on the exact
    supermesh (transfer_order2.py). Anything else is refused."""
    try:
        return TRANSFER_ORDERS[order]
    except (KeyError, TypeError):
        raise ValueError("transfer order must be 'first' (1) or 'second' (2)")


KEEP_SAMPLES = 6_000_000      # per-sample arrays kept when the window has no more samples than this
CHUNK_SAMPLES = 4_000_000     # samples generated and located at a time (about 0.4 GiB of working arrays)
SAMPLE_BUDGET = 24_000_000    # above this many samples the sampling level drops until the window fits


def _chunk_bounds(per_cell: np.ndarray, limit: int) -> np.ndarray:
    """Cell index bounds [0, ..., n] so that each chunk holds at most ``limit`` samples (one cell at least)."""
    n = per_cell.size
    cum = np.concatenate([[0], np.cumsum(per_cell)])
    out, lo = [0], 0
    while lo < n:
        hi = int(np.searchsorted(cum, cum[lo] + limit, side='right')) - 1
        hi = min(max(hi, lo + 1), n)
        out.append(hi)
        lo = hi
    return np.asarray(out, dtype=np.int64)


class _CellLocator:
    """Finds the candidate old cell that contains each sample point.

    The rule is the original one: the first candidate (lowest index) whose bounding box and face planes
    (``d . n <= eps`` for every face) hold the point; a point in no cell takes the nearest of the 8 nearest centres.
    A search tree over the samples answers each candidate's box, so the cost is linear in the samples. Called per
    chunk of samples, with the candidates cut down to those whose box meets the chunk's bounding box.
    """

    def __init__(self, old, go: '_Geom', cand: np.ndarray):
        self.go, self.cand = go, cand
        self.eps = 1e-9 * go.scale
        po = np.asarray(old.points)
        self._own = np.asarray(old.owner)
        lens = np.array([go.cell_points[int(c)].size for c in cand])
        allp = po[np.concatenate([go.cell_points[int(c)] for c in cand])]
        starts = np.concatenate([[0], np.cumsum(lens)[:-1]])
        self.lo = np.minimum.reduceat(allp, starts, axis=0) - self.eps
        self.hi = np.maximum.reduceat(allp, starts, axis=0) + self.eps
        # Per-axis scaling by the typical cell extent keeps the Chebyshev search ball close to the
        # cell box also in anisotropic meshes (a plain ball would sweep a whole slab of samples).
        ext = np.median(self.hi - self.lo, axis=0)
        self.sc = np.where(ext > 0, ext, 1.0)
        self.ctree = None

    def locate(self, X: np.ndarray):
        """``(assign (n,), n_fallback)``: the old cell id of every sample."""
        go, cand, eps, own, sc = self.go, self.cand, self.eps, self._own, self.sc
        assign = np.full(len(X), -1, dtype=np.int64)
        xmin, xmax = X.min(axis=0), X.max(axis=0)
        near = np.nonzero(np.all((self.hi >= xmin) & (self.lo <= xmax), axis=1))[0]
        tree = cKDTree(X / sc)
        for i in near:
            c = cand[i]
            lo, hi = self.lo[i], self.hi[i]
            # a Chebyshev ball around the box centre covers the box; the exact box test follows
            rad = float(np.max(0.5 * (hi - lo) / sc)) * (1 + 1e-9) + 1e-12
            hits = np.asarray(tree.query_ball_point(0.5 * (lo + hi) / sc, rad, p=np.inf), dtype=np.int64)
            if hits.size == 0:
                continue
            hits = hits[assign[hits] < 0]
            if hits.size == 0:
                continue
            m = np.sort(hits[np.all((X[hits] >= lo) & (X[hits] <= hi), axis=1)])
            if m.size == 0:
                continue
            fs = go.cell_faces[int(c)]
            nrm = go.Sf[fs] * np.where(own[fs] == c, 1.0, -1.0)[:, None]
            nrm = nrm / np.maximum(np.linalg.norm(nrm, axis=1), 1e-300)[:, None]
            d = (X[m][:, None, :] - go.Cf[fs][None, :, :]) * nrm[None, :, :]
            inside = np.all(d.sum(axis=2) <= eps, axis=1)
            assign[m[inside]] = c
        miss = np.nonzero(assign < 0)[0]
        if miss.size:   # nearest candidate centre (boundary slivers, non-convex cells)
            if self.ctree is None:
                self.ctree = cKDTree(go.C[cand])
            kk = min(8, cand.size)
            for a in range(0, miss.size, 20000):
                mi = miss[a:a + 20000]
                _, nn = self.ctree.query(X[mi], k=kk)
                nn = np.sort(np.asarray(nn).reshape(mi.size, kk), axis=1)   # ties -> lowest index
                dd = np.linalg.norm(X[mi][:, None, :] - go.C[cand][nn], axis=2)
                assign[mi] = cand[nn[np.arange(mi.size), np.argmin(dd, axis=1)]]
        return assign, int(miss.size)


class RegionInterpolator:
    """Locates quadrature samples of the replaced new cells in the old mesh.

    Built once per transfer; `apply(values)` is then cheap for every field.
    """

    def __init__(self, old, new, cell_map: CellMap, level: int = 1, coverage_min: float = 1.0,
                 volume_mode: str = 'mean', volume_rtol: float = 1e-6, order: int = 1,
                 limiter: str = 'barth_jespersen', max_pairs: Optional[int] = None):
        volume_mode = normalise_volume_policy(volume_mode)
        order = normalise_transfer_order(order)
        self.order, self.limiter, self.recon = order, limiter, None
        self.old, self.new, self.cell_map = old, new, cell_map
        self.coverage_min, self.volume_mode = coverage_min, volume_mode
        self.volume_mismatch = 0.0
        go, gn = _geometry(old), _geometry(new)
        self.go, self.gn = go, gn
        rep_new = np.asarray(cell_map.replaced_new, dtype=np.int64)
        rep_old = np.asarray(cell_map.replaced_old, dtype=np.int64)
        self.nrep = rep_new.size
        if self.nrep == 0 or rep_old.size == 0:
            self._assign, self._X, self._W, self._S = np.zeros(0, np.int64), np.zeros((0, 3)), np.zeros(0),                 np.zeros(0, np.int64)
            self._M = None
            self.n_fallback = 0
            return
        # candidates: replaced old cells + immediate face neighbours
        own, nei = np.asarray(old.owner), np.asarray(old.neighbour)
        inrep = np.zeros(old.nCells, bool)
        inrep[rep_old] = True
        nb = np.concatenate([nei[inrep[own[:nei.size]]], own[:nei.size][inrep[nei]]])
        cand = np.unique(np.concatenate([rep_old, nb]))
        self.cand = cand
        self.range_cells = cand
        if order == 2:
            self._second_order(old, new, go, gn, rep_new, rep_old, cand, max_pairs, coverage_min, volume_rtol)
            return
        self.rep_new, self.rep_old = rep_new, rep_old
        self.vol_new = gn.V[rep_new]
        self.vol_old = go.V[rep_old]
        rv_new, rv_old = self.vol_new.sum(), self.vol_old.sum()
        # A rebuilt region may differ in volume by the interface coverage deficit (stair corners that
        # the mesher does not reproduce); coverage_min is the already-gated minimum coverage.
        # volume_rtol is the base tolerance (1e-6 test mesher, larger for snapped regions).
        # Checked before the samples are located: a refused window costs no location pass.
        tol = float(volume_rtol) + max(0.0, 1.0 - float(coverage_min))
        self.volume_mismatch = float((rv_new - rv_old) / rv_old)
        if abs(rv_new - rv_old) > tol * abs(rv_old):
            raise ValueError(f'replaced region volume differs: old {rv_old:.12g} new {rv_new:.12g} '
                             f'(relative {self.volume_mismatch:.3g}, allowed {tol:.3g}); '
                             'the new window must fill the volume of the removed cells')
        self._locator = _CellLocator(old, go, cand)
        self._level0 = level
        self._assign = self._X = self._W = self._S = None
        self._build_first_order()

    # The per-sample arrays (X, W, S, assign) exist for VoF reconstruction and the equivalence tests. A window whose
    # samples exceed KEEP_SAMPLES is located in cell chunks and reduced to the sparse weight matrix ``_M`` straight
    # away (t3-box translate event 2: 265 M samples, 15 GiB); the arrays are rebuilt on first use only.
    def _arrays(self):
        if self._X is None:
            self._build_first_order(keep=True)
        return self._X, self._W, self._S, self._assign

    @property
    def X(self):
        return self._arrays()[0]

    @property
    def W(self):
        return self._arrays()[1]

    @property
    def S(self):
        return self._arrays()[2]

    @property
    def assign(self):
        return self._arrays()[3]

    def _build_first_order(self, keep=None):
        """Sample the replaced new cells in cell chunks, locate every sample in the candidate old cells and fold the
        result into ``_M`` (replaced new cell x old cell, summed sample weights). ``keep`` None keeps the per-sample
        arrays when they fit in KEEP_SAMPLES; True keeps them whatever the size."""
        from scipy import sparse
        new, gn, go = self.new, self.gn, self.go
        rep_new, level = np.asarray(self.cell_map.replaced_new, dtype=np.int64), self._level0
        flen = np.fromiter((len(f) for f in new.faces), dtype=np.int64, count=new.nFaces)
        base = np.array([int(flen[np.asarray(gn.cell_faces[int(c)], dtype=np.int64)].sum()) for c in rep_new],
                        dtype=np.int64) * 4
        # a window too big for the budget is sampled one level coarser (8x fewer samples) until it fits
        while level > 0 and int(base.sum()) * 8 ** level > SAMPLE_BUDGET:
            level -= 1
        self.level_used = self._level = level
        per_cell = base * 8 ** level
        total = int(per_cell.sum())
        if keep is None:
            keep = total <= KEEP_SAMPLES
        bounds = _chunk_bounds(per_cell, CHUNK_SAMPLES)
        Xs, Ws, Ss, As = [], [], [], []
        mats, nfb = [], 0
        for lo, hi in zip(bounds[:-1], bounds[1:]):
            X, W, S = _cell_samples(new, gn, rep_new[lo:hi], level)
            assign, nmiss = self._locator.locate(X)
            nfb += nmiss
            S = S + lo
            mats.append(sparse.csr_matrix((W, (S, assign)), shape=(rep_new.size, self.old.nCells)))
            if keep:
                Xs.append(X); Ws.append(W); Ss.append(S); As.append(assign)
        M = mats[0]
        for m in mats[1:]:
            M = M + m
        self._M = M.tocsr()
        self._n_samples = total
        self.n_fallback = nfb
        if keep:
            self._X, self._W, self._S, self._assign = (np.concatenate(Xs), np.concatenate(Ws), np.concatenate(Ss),
                                                       np.concatenate(As))

    def _second_order(self, old, new, go, gn, rep_new, rep_old, cand, max_pairs, coverage_min, volume_rtol):
        """Supermesh and limited reconstruction (transfer_order2.py); sets the same volume attributes as order 1."""
        from foamflow.services.dynamic_mesh.remesh import transfer_order2 as o2
        sm = o2.build_supermesh(old, new, go, gn, rep_new, cand, max_pairs or o2.DEFAULT_MAX_PAIRS)
        self.supermesh = sm
        self.recon = o2.Reconstructor(old, go, sm, rep_new.size, self.limiter)
        self.range_cells = np.unique(np.concatenate([cand, self.recon.nb_idx, self.recon.touched]))
        self.n_fallback = 0
        self.rep_new, self.rep_old = rep_new, rep_old
        self.vol_new, self.vol_old = gn.V[rep_new], go.V[rep_old]
        rv_new, rv_old = self.vol_new.sum(), self.vol_old.sum()
        tol = float(volume_rtol) + max(0.0, 1.0 - float(coverage_min))
        self.volume_mismatch = float((rv_new - rv_old) / rv_old)
        if abs(rv_new - rv_old) > tol * abs(rv_old):
            raise ValueError(f'replaced region volume differs: old {rv_old:.12g} new {rv_new:.12g} '
                             f'(relative {self.volume_mismatch:.3g}, allowed {tol:.3g}); '
                             'the new window must fill the volume of the removed cells')
        # a new cell that the candidate old cells barely cover takes the value of the nearest old cell centre
        poor = np.nonzero(sm.covered < 0.5 * self.vol_new)[0]
        self.n_fallback = int(poor.size)
        self.poor = poor
        if poor.size:
            ctree = cKDTree(go.C[cand])
            self.poor_src = cand[ctree.query(gn.C[rep_new[poor]])[1]]

    def apply(self, values, bounds=None, conservative=True):
        """values: (nOld,) or (nOld, c). Returns (nNew,)/(nNew, c) with retained copied."""
        vals = np.asarray(values, dtype=float)
        scalar = vals.ndim == 1
        v2 = vals[:, None] if scalar else vals
        cm = self.cell_map
        out = np.zeros((self.new.nCells, v2.shape[1]))
        out[cm.retained_new] = v2[cm.retained_old]
        if self.nrep:
            if self.recon is not None:
                region = self.recon.apply(v2)
                if self.n_fallback:
                    region[self.poor] = v2[self.poor_src]
            else:
                acc = self._M @ v2
                wsum = np.asarray(self._M.sum(axis=1)).ravel()
                region = acc / wsum[:, None]
            if conservative:
                target = (self.vol_old[:, None] * v2[self.rep_old]).sum(axis=0)
                if self.volume_mode == 'mean':      # keep the mean: uniform fields stay uniform
                    target = target * (self.vol_new.sum() / self.vol_old.sum())
                for j in range(region.shape[1]):
                    lo, hi = _bounds_for(bounds, j, v2.shape[1])
                    region[:, j] = conserve_region(region[:, j], self.vol_new, target[j], lo, hi)
            out[self.rep_new] = region
        return out[:, 0] if scalar else out


def _bounds_for(bounds, j, nc):
    if bounds is None:
        return -np.inf, np.inf
    lo, hi = bounds
    lo = np.broadcast_to(np.asarray(lo, float), (nc,))[j]
    hi = np.broadcast_to(np.asarray(hi, float), (nc,))[j]
    return float(lo), float(hi)


def conserve_region(x, V, target, lo=-np.inf, hi=np.inf):
    """Shift x so that sum(V*x) == target without leaving [lo, hi].

    Increase: distribute in proportion to V * (hi - x) when hi is finite, else
    uniformly. Decrease: proportion to V * (x - lo) when lo is finite, else
    uniformly. Raises ValueError if the target cannot be met inside the bounds.
    """
    x = np.array(x, dtype=float)
    for _ in range(3):          # a second pass only removes round-off
        delta = target - float(np.dot(V, x))
        if delta == 0.0:
            break
        up = delta > 0
        if up:
            head = (hi - x) if np.isfinite(hi) else np.ones_like(x)
            bounded = np.isfinite(hi)
        else:
            head = (x - lo) if np.isfinite(lo) else np.ones_like(x)
            bounded = np.isfinite(lo)
        head = np.maximum(head, 0.0)
        cap = float(np.dot(V, head))
        if cap <= 0.0:
            raise ValueError('conservation fix-up impossible: region is at its bound')
        t = abs(delta) / cap
        if bounded and t > 1.0 + 1e-12:
            raise ValueError(f'conservation fix-up would break the bounds [{lo}, {hi}] '
                             f'(needs {t:.3g} of the available headroom)')
        x = x + (t if up else -t) * head
        if bounded:
            x = np.clip(x, lo, hi)
    return x


_SHARED: list = []        # [(key, interpolator)] - at most one: the last event's, dropped by clear_shared_interpolator()


def shared_interpolator(old, new, cell_map: CellMap, level: int = 1, coverage_min: float = 1.0,
                        volume_mode: str = 'mean', volume_rtol: float = 1e-6, order: int = 1,
                        limiter: str = 'barth_jespersen') -> 'RegionInterpolator':
    """The interpolator of this (old, new, cell map, settings), built once: the field transfer and the field rules of
    one event both need it, and building it (locating every quadrature sample) was half of the transfer cost."""
    key = (id(old), id(new), id(cell_map), level, float(coverage_min), normalise_volume_policy(volume_mode),
           float(volume_rtol), normalise_transfer_order(order), limiter)
    if (_SHARED and _SHARED[0][0] == key and _SHARED[0][1].old is old and _SHARED[0][1].new is new
            and _SHARED[0][1].cell_map is cell_map):
        return _SHARED[0][1]
    clear_shared_interpolator()
    interp = RegionInterpolator(old, new, cell_map, level, coverage_min, volume_mode, volume_rtol, order=order,
                                limiter=limiter)
    _SHARED.append((key, interp))
    return interp


def clear_shared_interpolator() -> None:
    _SHARED.clear()


def interpolate_region(old, new, cell_map: CellMap, field_values, bounds=None,
                       level: int = 1, conservative: bool = True, coverage_min: float = 1.0,
                       volume_mode: str = 'mean', order=1, limiter: str = 'barth_jespersen'):
    """Retained cells copied exactly; replaced_new cells get volume-weighted
    values from the old replaced cells (and their face neighbours), then an
    exact conservation fix-up over the region. bounds=(lo, hi) (scalars or
    per-component) keeps the result inside, e.g. (0, 1) for alpha."""
    return RegionInterpolator(old, new, cell_map, level, coverage_min, volume_mode, order=order,
                              limiter=limiter).apply(field_values, bounds, conservative)


# ==========================================================================
# ASCII field files
# ==========================================================================

_NCOMP = {'scalar': 1, 'vector': 3, 'sphericalTensor': 1, 'symmTensor': 6, 'tensor': 9}
_FIELD_RE = re.compile(r'^(vol|surface|point)(Scalar|Vector|SphericalTensor|SymmTensor|Tensor)Field$')

# derived or mesh-motion fields that OpenFOAM recomputes (Vc0/Vc00: old-time cell volumes of a moving mesh)
_DERIVED = re.compile(r'^(y|yWall|wallDist|nearWallDist|meshPhi(_0)*|Uf(_0)*|Vc00?)$')

# Time-derivative state of a scheme (CrankNicolson writes `CrankNicolson:ddt0(T)`; ':' reads as U+F03A on a
# Windows view of a WSL drive). It is a RATE, not a history value: interpolating it does not commute with
# the spatial operator, so each event would inject an O(dt) error. Dropped by default (one Euler step).
_RATE_STATE = re.compile(r'^(.*[:\uf03a])?ddt0\(.*\)$')

DEFAULT_BOUNDS = {'k': (0.0, np.inf), 'epsilon': (0.0, np.inf), 'omega': (0.0, np.inf),
                  'T': (0.0, np.inf), 'rho': (0.0, np.inf), 'nut': (0.0, np.inf),
                  'nuTilda': (0.0, np.inf), 'alphat': (0.0, np.inf)}


def default_bounds(name: str):
    base = re.sub(r'(_0)+$', '', name)
    if base.startswith('alpha.') or base == 'alpha' or re.match(r'alpha\.', base):
        return (0.0, 1.0)
    if base.startswith('rho.'):          # per-phase density of a VoF case (contract: positive)
        return (0.0, np.inf)
    return DEFAULT_BOUNDS.get(base)


def _strip_comments(t: str) -> str:
    t = re.sub(r'/\*.*?\*/', ' ', t, flags=re.S)
    return re.sub(r'//[^\n]*', '', t)


def _split_statements(t: str):
    """Top-level (key, raw) pairs; dict-valued keys keep their braces."""
    out, i, n = [], 0, len(t)
    while i < n:
        while i < n and t[i].isspace():
            i += 1
        if i >= n:
            break
        if t[i] == '#':
            j = t.find('\n', i)
            j = n if j < 0 else j
            out.append((t[i:j].strip(), ''))
            i = j
            continue
        start, depth, j = i, 0, i
        while j < n:
            ch = t[j]
            if ch in '({[':
                depth += 1
            elif ch in ')]':
                depth -= 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    j += 1
                    break
            elif ch == ';' and depth == 0:
                break
            j += 1
        stmt = t[start:j].strip()
        if j < n and t[j] == ';':
            j += 1
        i = j
        m = re.match(r'("[^"]*"|[^\s{;(]+)\s*(.*)$', stmt, flags=re.S)
        if m:
            out.append((m.group(1), m.group(2).strip()))
    return out


@dataclass
class FieldFile:
    name: str
    header: str                          # raw FoamFile block text
    cls: str
    entries: list                        # top-level (key, raw) in file order
    dimensions: str = ''
    uniform: Optional[np.ndarray] = None   # (ncomp,) when internalField is uniform
    values: Optional[np.ndarray] = None    # (n, ncomp) when nonuniform
    patches: dict = field(default_factory=dict)   # name -> list[(key, raw)]

    @property
    def kind(self):
        m = _FIELD_RE.match(self.cls)
        return m.group(1), m.group(2)[0].lower() + m.group(2)[1:]

    @property
    def ncomp(self):
        return _NCOMP[self.kind[1]]


def _parse_numbers(body: str, ncomp: int, count: Optional[int]):
    arr = np.array(body.replace('(', ' ').replace(')', ' ').split(), dtype=float)
    if count is not None and arr.size != count * ncomp:
        raise FieldFormatError(f'list has {arr.size} numbers, expected {count * ncomp}')
    return arr.reshape(-1, ncomp)


def parse_value(raw: str, ncomp: int):
    """'uniform X' -> ('uniform', array(ncomp)); 'nonuniform ...' -> ('nonuniform', (n,ncomp))."""
    m = re.match(r'(uniform|nonuniform)\s*(.*)$', raw.strip(), flags=re.S)
    if not m:
        raise FieldFormatError(f'unsupported value syntax: {raw[:40]!r}')
    kind, rest = m.groups()
    if kind == 'uniform':
        return 'uniform', _parse_numbers(rest, ncomp, 1)[0]
    rest = re.sub(r'^List<[^>]+>\s*', '', rest.strip())
    mm = re.match(r'(\d+)\s*(.*)$', rest, flags=re.S)
    if not mm:
        raise FieldFormatError('nonuniform list without a count')
    cnt, body = int(mm.group(1)), mm.group(2).strip()
    if cnt == 0:
        return 'nonuniform', np.zeros((0, ncomp))
    if body.startswith('{'):
        val = _parse_numbers(body.strip('{} \n'), ncomp, 1)[0]
        return 'nonuniform', np.tile(val, (cnt, 1))
    return 'nonuniform', _parse_numbers(body, ncomp, cnt)


def format_value(values: np.ndarray, type_name: str, uniform=False) -> str:
    values = np.asarray(values, dtype=float)
    # a 1-D array is a list of scalars, except for a uniform value where it is one row
    nc = values.shape[1] if values.ndim == 2 else (values.size if uniform else 1)

    def row(r):
        # repr is the shortest string that round-trips a double exactly (0.7, not 0.69999999999999996)
        s = ' '.join(repr(float(x)) for x in np.atleast_1d(r))
        return s if nc == 1 else f'({s})'
    if uniform:
        return 'uniform ' + row(values.reshape(-1, nc)[0])
    v = values.reshape(-1, nc)
    return f'nonuniform List<{type_name}> {len(v)}\n(\n' + '\n'.join(row(r) for r in v) + '\n)'


_BIN_NCOMP = {'scalar': 1, 'vector': 3, 'symmTensor': 6, 'tensor': 9, 'sphericalTensor': 1}
_BIN_LIST_RE = re.compile(r'nonuniform\s+List<(\w+)>\s*(\d+)\s*\(')


def binary_to_ascii(text: str, path: str = '') -> str:
    """A binary OpenFOAM field (``format binary``) as ascii text. ``text`` is the file decoded as latin-1, so a
    character is a byte. Every ``nonuniform List<T> N (`` is followed by N * ncomp scalars in the width the header's
    ``arch`` names (``scalar=64`` double, ``scalar=32`` float, byte order ``LSB``/``MSB``) and a closing ``)``; they
    become the ascii list, and the header says ``format ascii`` afterwards. Source: OpenFOAM 13 ``Field::writeEntry``
    / ``UList::writeEntry`` (contiguous binary block after the count and the opening parenthesis)."""
    import struct
    am = re.search(r'arch\s+"([^"]*)"', text)
    arch = am.group(1) if am else 'LSB;label=32;scalar=64'
    width = 4 if 'scalar=32' in arch else 8
    fmt_char = 'f' if width == 4 else 'd'
    order = '>' if arch.startswith('MSB') else '<'
    out, pos = [], 0
    while True:
        m = _BIN_LIST_RE.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        tname, cnt = m.group(1), int(m.group(2))
        nc = _BIN_NCOMP.get(tname)
        if nc is None:
            raise FieldFormatError(f'{path}: binary list of unsupported type {tname}')
        start = m.end()
        nbytes = cnt * nc * width
        block = text[start:start + nbytes].encode('latin-1')
        if len(block) != nbytes or text[start + nbytes:start + nbytes + 1] != ')':
            raise FieldFormatError(f'{path}: binary list of {cnt} {tname} is truncated or not closed')
        vals = struct.unpack(f'{order}{cnt * nc}{fmt_char}', block) if cnt else ()
        rows = []
        for k in range(cnt):
            r = vals[k * nc:(k + 1) * nc]
            s = ' '.join(repr(float(x)) for x in r)
            rows.append(s if nc == 1 else f'({s})')
        out.append(text[pos:m.start()] + f'nonuniform List<{tname}> {cnt}\n(\n' + '\n'.join(rows) + '\n)')
        pos = start + nbytes + 1
    return re.sub(r'format\s+binary', 'format ascii', ''.join(out), count=1)


def read_field_file(path) -> FieldFile:
    path = str(path)
    with open(path, 'rb') as fh:
        raw = fh.read()
    if path.endswith('.gz') or raw[:2] == b'\x1f\x8b':
        import gzip
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError) as exc:
            raise FieldFormatError(f'{path}: not a readable gzip file ({exc})') from exc
    decoded = raw.decode('latin-1')
    if re.search(r'format\s+binary\s*;', decoded[:2000]):
        decoded = binary_to_ascii(decoded, path)
    text = _strip_comments(decoded)
    stm = _split_statements(text)
    d = dict((k, v) for k, v in stm)
    hdr = d.get('FoamFile')
    if hdr is None:
        raise FieldFormatError(f'{path}: no FoamFile header')
    cm = re.search(r'class\s+(\w+)\s*;', hdr)
    cls = cm.group(1) if cm else ''
    ff = FieldFile(name=os.path.basename(path), header=hdr, cls=cls, entries=stm)
    if not _FIELD_RE.match(cls):
        return ff
    nc = ff.ncomp
    ff.dimensions = d.get('dimensions', '')
    if 'internalField' not in d:
        raise FieldFormatError(f'{path}: no internalField')
    kind, val = parse_value(d['internalField'], nc)
    if kind == 'uniform':
        ff.uniform = val
    else:
        ff.values = val
    bf = d.get('boundaryField', '')
    body = bf.strip()[1:-1] if bf.strip().startswith('{') else ''
    for pname, praw in _split_statements(body):
        pname = pname.strip('"')
        pb = praw.strip()
        ff.patches[pname] = _split_statements(pb[1:-1]) if pb.startswith('{') else []
    return ff


def render_field_file(ff: FieldFile, internal: tuple) -> str:
    """internal = ('uniform', arr) | ('nonuniform', (n,c) array)."""
    tname = ff.kind[1]
    out = ['FoamFile\n' + ff.header.strip() + '\n']
    out.append(f'dimensions      {ff.dimensions};\n')
    out.append('internalField   ' + format_value(internal[1], tname, uniform=internal[0] == 'uniform') + ';\n')
    out.append('boundaryField\n{')
    for pname, ents in ff.patches.items():
        out.append(f'    {pname}\n    {{')
        for k, v in ents:
            out.append(f'        {k} {v};' if v else f'        {k};')
        out.append('    }')
    out.append('}\n')
    for k, v in ff.entries:
        if k not in ('FoamFile', 'dimensions', 'internalField', 'boundaryField'):
            out.append(f'{k} {v};' if v else k)
    return '\n'.join(out) + '\n'


# ==========================================================================
# transfer_case
# ==========================================================================

@dataclass
class TransferReport:
    transferred: list = field(default_factory=list)
    removed: list = field(default_factory=list)          # derived fields left for OpenFOAM
    skipped: list = field(default_factory=list)          # (name, reason)
    defaulted_patches: list = field(default_factory=list)  # (field, patch, type written)
    flux_rebuilt_faces: dict = field(default_factory=dict)   # surface field -> new face ids
    needs_flux_projection: bool = False
    warnings: list = field(default_factory=list)
    conservation: list = field(default_factory=list)
    # old-time fields (*_0) that could not be transferred with the same map; the solver then has
    # no valid old time for them and its first step after the restart is first order (Euler).
    first_order_fallback: list = field(default_factory=list)
    # compressible (mass-weighted) transfer: 'off' (component-wise, today's behaviour), 'on', or 'fallback'
    # (requested or expected but rho could not be obtained: component-wise, see `warnings`)
    compressible_mode: str = 'off'
    rho_source: str = ''                                 # 'field' | 'p/(R T)' | ''
    mass_weighted: list = field(default_factory=list)    # names transferred as rho*X / rho
    energy_basis: dict = field(default_factory=dict)     # level suffix -> 'total' | 'internal'
    conservation_deltas: dict = field(default_factory=dict)   # 'mass'|'momentum:x'|...|'energy' -> relative delta
    # --- conservation contract (planning/remesh_p0/CONSERVATION_CONTRACT.md); new fields, the above are unchanged
    volume_policy: str = 'preserveConstants'     # 'preserveConstants' | 'conserveIntegral' (the declared policy)
    volume_old: float = 0.0                      # (b) volume of the removed window
    volume_new: float = 0.0                      # (b) volume of the rebuilt window
    volume_mismatch: float = 0.0                 # (b) (new - old) / old
    # (a) per quantity: old_window, new_window, reference (domain integral of |q|), remap_defect = (new - old)/reference
    conservation_event: dict = field(default_factory=dict)
    # (c) per quantity: old_window, new_window, old_domain, new_domain (a later run sums these along the run)
    integrals: dict = field(default_factory=dict)
    conserved_quantities: list = field(default_factory=list)   # keys of the two dicts that the contract calls conserved
    thermo_source: str = ''                      # 'physicalProperties' | 'thermophysicalProperties' | 'settings' | ''
    eos_model: str = ''                          # 'perfectGas' | 'rhoConst' | '' (not known: p transferred as before)
    eos_reconstructed: list = field(default_factory=list)      # pressure fields rebuilt as rho R T
    eos_mismatch_max: dict = field(default_factory=dict)       # level -> max |p - rho R T| / p over the rebuilt cells
    nonconservative_fallbacks: list = field(default_factory=list)   # contract: a gate rejects the event when non-empty
    transfer_order: int = 1                      # 1 = volume-weighted mean, 2 = limited gradient on the supermesh


_CONSTRAINT = ('nonConformalCyclic', 'nonConformalError', 'nonConformalProcessorCyclic')


def _default_patch_entries(patch_type: str, cls_kind: str, ncomp: int, values=None, tname='scalar'):
    surf = cls_kind == 'surface'
    if patch_type in _CONSTRAINT:
        ents = [('type', patch_type)]
    elif surf:
        ents = [('type', 'calculated')]
    else:
        ents = [('type', 'zeroGradient')]
    if values is not None and (surf or patch_type == 'nonConformalError'):
        ents.append(('value', format_value(values, tname)))
    return ents


def _patch_face_range(mesh, name):
    p = mesh.patch(name)
    return p.startFace, p.startFace + p.nFaces


def transfer_case(old_case_dir, new_case_dir, time_name, cell_map: CellMap, *,
                  old_mesh: PolyMeshTopology, new_mesh: PolyMeshTopology,
                  patch_map: Optional[dict] = None, bounds: Optional[dict] = None,
                  velocity_field: str = 'U', level: int = 1,
                  rel_tol: float = 1e-9, keep_rate_state: bool = False,
                  coverage_min: float = 1.0, volume_mode: str = 'mean',
                  volume_rtol: float = 1e-6, compressible_transfer: str = 'auto',
                  gas_constant: Optional[float] = None, cv: Optional[float] = None,
                  eos_reconstruct: bool = True, order=1, limiter: str = 'barth_jespersen') -> TransferReport:
    """Transfer every field of `old_case_dir/<time_name>` onto `new_mesh`.

    The new fields are written to `new_case_dir/<time_name>`. patch_map maps
    new patch name -> old patch name (renames); bounds maps field name ->
    (lo, hi) overriding default_bounds(). Raises FieldFormatError for binary
    fields. Returns a TransferReport (see module docstring for flux handling).
    keep_rate_state=True interpolates CrankNicolson `ddt0(...)` fields instead of dropping them
    (measured to degrade the temporal order to 1; see planning/remesh_p0/PHASE4_TRANSFER.md).
    compressible_transfer ('auto'|'on'|'off'), gas_constant (specific R, to get rho = p/(R T) when rho is not
    written) and cv (specific heat, enables the total-energy basis) are described in the module docstring.
    The thermo package of the case (perfectGas) is read from `old_case_dir/constant`; it supplies R and cv unless the
    settings give them, and p of the rebuilt cells is rebuilt as rho R T (`eos_reconstruct=False` keeps the old
    independent transfer of p: a negative control, not a mode to run). Unsupported equations of state raise
    UnsupportedThermoError. volume_mode also accepts 'preserve_constants' / 'conserve_integral'.
    """
    if compressible_transfer not in ('auto', 'on', 'off'):
        raise ValueError("compressible_transfer must be 'auto', 'on' or 'off'")
    rep = TransferReport()
    src = os.path.join(str(old_case_dir), str(time_name))
    dst = os.path.join(str(new_case_dir), str(time_name))
    os.makedirs(dst, exist_ok=True)
    patch_map = patch_map or {}
    bounds = bounds or {}
    interp = shared_interpolator(old_mesh, new_mesh, cell_map, level, coverage_min, volume_mode,
                                 volume_rtol, order=order, limiter=limiter)
    rep.transfer_order = interp.order
    go, gn = interp.go, interp.gn
    thermo = resolve_thermo(old_case_dir, gas_constant, cv) if compressible_transfer != 'off' else None
    if thermo is not None:
        rep.thermo_source, rep.eos_model = thermo.source, thermo.eos
        gas_constant = thermo.R or gas_constant
        cv = thermo.cv or cv
    cons = {}
    tol = rel_tol * max(go.scale, gn.scale)

    # file inventory
    fields = {}
    for fn in sorted(os.listdir(src)):
        p = os.path.join(src, fn)
        if os.path.isdir(p):
            if fn == 'uniform':
                shutil.copytree(p, os.path.join(dst, fn), dirs_exist_ok=True)
                rep.transferred.append('uniform/')
            else:
                rep.skipped.append((fn + '/', 'directory not transferred'))
            continue
        if fn.startswith('.'):
            continue
        if fn.endswith('.gz'):
            fn = fn[:-3]                       # a compressed field is written back uncompressed, under its own name
        if _DERIVED.match(fn):
            rep.removed.append(fn)
            continue
        if _RATE_STATE.match(fn) and not keep_rate_state:
            rep.removed.append(fn)
            _note_fallback(rep, fn, 'scheme rate state (ddt0) is not interpolated', force=True)
            continue
        fields[fn] = read_field_file(p)       # binary and .gz are read as ascii

    # face matching (surface fields and patch lists)
    okeys = _face_keys(old_mesh, tol)
    nkeys = _face_keys(new_mesh, tol)
    omap = {}
    for i, k in enumerate(okeys):
        omap.setdefault(k, i)
    face_old = np.array([omap.get(k, -1) for k in nkeys], dtype=np.int64)    # new face -> old face
    sign = np.ones(len(nkeys))
    m = face_old >= 0
    sign[m] = np.sign(np.einsum('ij,ij->i', go.Sf[face_old[m]], gn.Sf[m]))
    sign[sign == 0] = 1.0
    own_n = np.asarray(new_mesh.owner)
    nI_new = new_mesh.nInternalFaces

    def new_patches():
        for p in new_mesh.patches:
            yield p, patch_map.get(p.name, p.name)

    vol_new = {}      # name -> new internal values (nNew, c), for fluxes

    # ---- compressible (mass-weighted) transfer, computed before the per-field loop
    pre = _compressible_pre(interp, fields, old_mesh, new_mesh, go, gn, bounds, velocity_field,
                            compressible_transfer, gas_constant, cv, rep, thermo, eos_reconstruct, cons)

    # ---- volume fields -------------------------------------------------
    for name, ff in fields.items():
        if not _FIELD_RE.match(ff.cls):
            rep.skipped.append((name, f'class {ff.cls!r} not a transferable field'))
            _note_fallback(rep, name, 'not a transferable field class')
            continue
        if ff.kind[0] != 'vol':
            continue
        nc, tname = ff.ncomp, ff.kind[1]
        if ff.uniform is not None:
            internal = ('uniform', ff.uniform)
            vals_new = np.tile(ff.uniform, (new_mesh.nCells, 1))
        else:
            if ff.values.shape[0] != old_mesh.nCells:
                raise FieldFormatError(f'{name}: {ff.values.shape[0]} values for {old_mesh.nCells} old cells')
            b = bounds.get(name, default_bounds(name))
            if b is None and compressible_transfer != 'off' and _is_pressure(ff, name):
                b = (0.0, np.inf)         # S4: a dynamic pressure of a compressible case is positive
            if name in pre:
                vals_new = pre[name]
            elif rep.compressible_mode == 'on' and interp.nrep:
                vals_new = _apply_local(interp, ff.values, b)      # monotone also for the plain fields
            else:
                vals_new = interp.apply(ff.values, b)
            if vals_new.ndim == 1:
                vals_new = vals_new[:, None]
            internal = ('nonuniform', vals_new)
        vol_new[name] = vals_new
        ff.patches = _remap_patches(ff, name, new_mesh, old_mesh, patch_map, face_old, nkeys,
                                    fill=lambda fids: vals_new[own_n[fids]], rep=rep, ncomp=nc, tname=tname)
        _write(dst, name, ff, internal)
        rep.transferred.append(name)

    _eos_report(rep, interp, vol_new, cons, gas_constant)
    _event_report(rep, interp, fields, vol_new, cons, velocity_field, cv, old_mesh.nCells)

    # ---- surface fields ------------------------------------------------
    for name, ff in fields.items():
        if not _FIELD_RE.match(ff.cls) or ff.kind[0] != 'surface':
            continue
        nc, tname = ff.ncomp, ff.kind[1]
        if nc != 1 or ff.values is None:
            rep.skipped.append((name, 'only non-uniform surfaceScalarField is transferred'))
            _note_fallback(rep, name, 'not a non-uniform surfaceScalarField')
            continue
        allf = np.zeros(new_mesh.nFaces)
        rebuilt = np.nonzero(face_old < 0)[0]
        base = re.sub(r'(_0)+$', '', name)
        suffix = name[len(base):]
        if base.startswith('phi'):
            vname = velocity_field + base[3:] + suffix
            if vname not in vol_new:
                if suffix:      # old-time flux without its old-time velocity: not the same time level
                    _note_fallback(rep, name, f'{vname} not transferred; flux built from {velocity_field}')
                vname = velocity_field if velocity_field in vol_new else None
            if vname is None:
                _note_fallback(rep, name, 'no velocity field')
                rep.warnings.append(f'{name}: no velocity field; region fluxes set to 0')
                flux = np.zeros(rebuilt.size)
            else:
                flux = _face_flux(new_mesh, gn, vol_new[vname], rebuilt, own_n, nI_new,
                                  rho=_density_for(ff, base, suffix, vol_new, rep, name))
        else:
            rep.warnings.append(f'{name}: not a flux; region face values set to 0')
            _note_fallback(rep, name, 'not a flux; region face values set to 0')
            flux = np.zeros(rebuilt.size)
        allf[rebuilt] = flux
        # internal + boundary faces copied from old values by face match
        old_all = _old_surface_all(ff, old_mesh, patch_map, rep, name)
        mm = face_old >= 0
        allf[mm] = old_all[face_old[mm]] * sign[mm]
        rep.flux_rebuilt_faces[name] = rebuilt
        if rebuilt.size:
            rep.needs_flux_projection = True
        newp = {}
        for p, oname in new_patches():
            ents = ff.patches.get(oname)
            fids = np.arange(p.startFace, p.startFace + p.nFaces)
            if ents is None:
                ents = _default_patch_entries(p.type, 'surface', 1, allf[fids][:, None], 'scalar')
                rep.defaulted_patches.append((name, p.name, dict(ents)['type']))
            else:
                ents = [(k, (format_value(allf[fids][:, None], 'scalar')
                             if k == 'value' and v.strip().startswith('nonuniform') else v))
                        for k, v in ents]
            newp[p.name] = ents
        ff.patches = newp
        _write(dst, name, ff, ('nonuniform', allf[:nI_new, None]))
        rep.transferred.append(name)

    # ---- point fields --------------------------------------------------
    pq = lambda mesh: [_quant_key(mesh.points[i:i + 1], tol) for i in range(mesh.nPoints)]
    for name, ff in fields.items():
        if not _FIELD_RE.match(ff.cls) or ff.kind[0] != 'point':
            continue
        if ff.uniform is not None:
            internal = ('uniform', ff.uniform)
        else:
            ok = {k: i for i, k in enumerate(pq(old_mesh))}
            idx = np.array([ok.get(k, -1) for k in pq(new_mesh)])
            vals = np.zeros((new_mesh.nPoints, ff.ncomp))
            hit = idx >= 0
            vals[hit] = ff.values[idx[hit]]
            if (~hit).any():     # nearest old point for the rest
                from scipy.spatial import cKDTree
                vals[~hit] = ff.values[cKDTree(old_mesh.points).query(new_mesh.points[~hit])[1]]
            internal = ('nonuniform', vals)
        newp = {}
        for p, oname in new_patches():
            ents = ff.patches.get(oname)
            if ents is None:
                ents = _default_patch_entries(p.type, 'point', ff.ncomp)
                rep.defaulted_patches.append((name, p.name, dict(ents)['type']))
            newp[p.name] = ents
        ff.patches = newp
        _write(dst, name, ff, internal)
        rep.transferred.append(name)
    return rep


def _eos_report(rep, interp, vol_new, cons, R):
    """EOS mismatch per level over the rebuilt cells, measured on the values that are written."""
    if not R:
        return
    for sfx, rho_n in cons.get('eos_levels', {}).items():
        pn, tn = vol_new.get('p' + sfx), vol_new.get('T' + sfx)
        if pn is None or tn is None or not interp.nrep:
            continue
        rep.eos_mismatch_max[sfx or '0'] = eos_mismatch(pn[:, 0], rho_n, tn[:, 0], float(R), interp.rep_new)


def _event_report(rep, interp, fields, vol_new, cons, vel, cv, nO):
    """The three conservation numbers of the contract for this event.

    (a) remap algebra: per quantity, (new-window integral - old-window integral) / (domain integral of |q| before);
    (b) geometry: volume of the removed and rebuilt windows; (c) the integrals themselves, kept per event so a later
    run can add them up against the solver's balance. Under the conserveIntegral policy (a) is round-off for every
    quantity; under preserveConstants it equals the mean of q times the volume change (declared, not hidden)."""
    rep.volume_policy = 'preserveConstants' if interp.volume_mode == 'mean' else 'conserveIntegral'
    if not interp.nrep:
        return
    rep.volume_old, rep.volume_new = float(interp.vol_old.sum()), float(interp.vol_new.sum())
    rep.volume_mismatch = float(interp.volume_mismatch)
    go, gn, cm = interp.go, interp.gn, interp.cell_map
    q = {}
    for name, new in vol_new.items():
        ff = fields[name]
        old = _old_values(ff, nO)
        for j in range(old.shape[1]):
            key = name if old.shape[1] == 1 else f'{name}:{"xyz"[j] if old.shape[1] == 3 else j}'
            q[key] = (old[:, j], new[:, j])
    conserved = []
    if 'rho' in cons:
        ro, rn = cons['rho']
        q['mass'] = (ro, rn)
        conserved.append('mass')
        if 'U' in cons:
            Uo, Un = cons['U']
            for j, ax in enumerate('xyz'):
                q[f'momentum:{ax}'] = (ro * Uo[:, j], rn * Un[:, j])
                conserved.append(f'momentum:{ax}')
            if 'T' in cons and cv:
                To, Tn = cons['T']
                q['energy'] = (ro * (cv * To + 0.5 * np.einsum('ij,ij->i', Uo, Uo)),
                               rn * (cv * Tn + 0.5 * np.einsum('ij,ij->i', Un, Un)))
                conserved.append('energy')
    else:
        conserved += [k for k in q if k.startswith(vel + ':')]          # incompressible: volume-weighted momentum
    conserved += [k for k in q if re.match(r'alpha(\.|$)', k)]           # phase volume
    for key, (qo, qn) in q.items():
        ow, nw = float(go.V[cm.replaced_old] @ qo[cm.replaced_old]), float(gn.V[cm.replaced_new] @ qn[cm.replaced_new])
        ref = float(go.V @ np.abs(qo))
        rep.conservation_event[key] = {'old_window': ow, 'new_window': nw, 'reference': ref,
                                       'remap_defect': (nw - ow) / ref if ref > 0.0 else 0.0}
        rep.integrals[key] = {'old_window': ow, 'new_window': nw, 'old_domain': float(go.V @ qo),
                              'new_domain': float(gn.V @ qn)}
    rep.conserved_quantities = conserved


def _dims(ff) -> list:
    try:
        return [float(x) for x in ff.dimensions.strip('[] ').split()]
    except ValueError:
        return []


def _is_pressure(ff, name: str) -> bool:
    """p / p_rgh (any time level) with the dimensions of a dynamic pressure [1 -1 -2]."""
    if re.sub(r'(_0)+$', '', name) not in ('p', 'p_rgh'):
        return False
    d = _dims(ff)
    return len(d) >= 3 and d[0] == 1.0 and d[1] == -1.0 and d[2] == -2.0


def _old_values(ff, n):
    """(n, ncomp) old values of a volume field; a uniform field is broadcast."""
    if ff.uniform is not None:
        return np.tile(ff.uniform, (n, 1))
    return ff.values


def _prod_bounds(b):
    """Bounds of rho*X from the bounds of X (rho > 0): only a non-negative lower bound survives."""
    if b is not None and np.all(np.asarray(b[0], float) >= 0.0):
        return (0.0, np.inf)
    return None


def _apply_local(interp, vals, b=None):
    """interp.apply with the conservation fix-up bounded to the old local range (the replaced old cells and
    their neighbours), so no new extrema appear across a shock (S3). When that range cannot absorb the
    fix-up (a flat region, round-off) the plain bounds `b` are used."""
    v = np.asarray(vals, float)
    v2 = v[:, None] if v.ndim == 1 else v
    rc = getattr(interp, 'range_cells', interp.cand)
    lo, hi = v2[rc].min(axis=0), v2[rc].max(axis=0)
    if b is not None:
        lo, hi = np.maximum(lo, b[0]), np.minimum(hi, b[1])
    try:
        return interp.apply(vals, (lo, hi))
    except ValueError:
        return interp.apply(vals, b)


# ==========================================================================
# Thermo package (equation of state) for the p / T reconstruction
# ==========================================================================

# J / (K kmol). N_A * k_B with the defined SI values (the same number as foamflow.base.material.UNIVERSAL_GAS_CONSTANT);
# transfer.py stays free of foamflow imports. A case that sets `gas_constant` in the settings overrides it.
UNIVERSAL_GAS_CONSTANT = 8314.46261815324


class UnsupportedThermoError(ValueError):
    """The case's thermo package cannot be reconstructed from (named reason in the message)."""


@dataclass
class ThermoModel:
    eos: str                        # 'perfectGas' | 'rhoConst'
    R: Optional[float]              # specific gas constant, J/(kg K); None for rhoConst
    cv: Optional[float]             # specific heat at constant volume (constant); None when not known
    source: str


def _foam_dict(text: str) -> dict:
    """Nested OpenFOAM dictionary -> {key: str | dict}. Comments stripped; only what the thermo files use."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    text = re.sub(r'//[^\n]*', '', text)
    toks = re.findall(r'"[^"]*"|[{};]|[^\s{};]+', text)

    def block(i):
        out = {}
        while i < len(toks):
            t = toks[i]
            if t == '}':
                return out, i + 1
            if t == ';':
                i += 1
                continue
            key = t
            if i + 1 < len(toks) and toks[i + 1] == '{':
                sub, i = block(i + 2)
                out[key] = sub
                continue
            vals = []
            i += 1
            while i < len(toks) and toks[i] != ';':
                if toks[i] in '{}':
                    break
                vals.append(toks[i])
                i += 1
            out[key] = ' '.join(vals)
        return out, i
    d, _ = block(0)
    if 'FoamFile' in d:
        del d['FoamFile']
    return d


def read_thermo(case_dir) -> Optional[tuple]:
    """(dict, file name) of the case's single-phase thermo package, or None when the case has none."""
    for nm in ('physicalProperties', 'thermophysicalProperties'):
        path = os.path.join(str(case_dir), 'constant', nm)
        if os.path.isfile(path):
            with open(path, encoding='utf-8', errors='replace') as fh:
                d = _foam_dict(fh.read())
            if isinstance(d.get('thermoType'), dict):
                return d, nm
    return None


def resolve_thermo(case_dir=None, gas_constant: Optional[float] = None,
                   cv: Optional[float] = None) -> Optional[ThermoModel]:
    """The thermo package the p / T reconstruction uses.

    Settings `gas_constant` / `cv` override the file. perfectGas is reconstructed; rhoConst is carried (rho does
    not depend on p, so there is no equation of state to violate); every other model, a multi-component mixture and a
    non-constant specific heat refuse with the model named. None = no package known (p is transferred as before).
    """
    got = read_thermo(case_dir) if case_dir is not None else None
    R = float(gas_constant) if gas_constant else None
    cvv = float(cv) if cv else None
    if got is None:
        return ThermoModel('perfectGas', R, cvv, 'settings') if R else None
    d, nm = got
    tt = d['thermoType']
    eos, mixture, thermo = tt.get('equationOfState', ''), tt.get('mixture', 'pureMixture'), tt.get('thermo', '')
    if mixture != 'pureMixture':
        raise UnsupportedThermoError(f'{nm}: mixture {mixture!r} is not supported by the conservative transfer '
                                     '(pureMixture only); species mass fractions need their own conserved variables')
    if eos == 'rhoConst':
        return ThermoModel('rhoConst', None, cvv, nm)
    if eos != 'perfectGas':
        raise UnsupportedThermoError(f'{nm}: equationOfState {eos!r} is not supported; only perfectGas can be '
                                     'reconstructed from the transferred rho and T (set compressibleTransfer off '
                                     'to accept an inconsistent pressure)')
    mix = d.get('mixture', {}) if isinstance(d.get('mixture'), dict) else {}
    if R is None:
        try:
            R = UNIVERSAL_GAS_CONSTANT / float(mix['specie']['molWeight'])
        except (KeyError, TypeError, ValueError):
            raise UnsupportedThermoError(f'{nm}: no mixture/specie/molWeight to get R from; set the gas constant')
    if cvv is None:
        th = mix.get('thermodynamics', {}) if isinstance(mix.get('thermodynamics'), dict) else {}
        try:
            if thermo == 'hConst':
                cvv = float(th['Cp']) - R
            elif thermo == 'eConst':
                cvv = float(th['Cv'])
        except (KeyError, ValueError):
            cvv = None
        if cvv is None and thermo not in ('hConst', 'eConst'):
            raise UnsupportedThermoError(f'{nm}: thermo {thermo!r} has a temperature-dependent specific heat; the '
                                         'total-energy inversion needs a constant cv (hConst or eConst) or the cv setting')
    return ThermoModel('perfectGas', R, cvv, nm)


def eos_mismatch(p, rho, T, R: float, cells=None) -> float:
    """max |p - rho R T| / |p| over `cells` (all when None). The EOS consistency gate number."""
    p, rho, T = (np.asarray(a, float).reshape(-1) for a in (p, rho, T))
    if cells is not None:
        p, rho, T = p[cells], rho[cells], T[cells]
    if p.size == 0:
        return 0.0
    return float(np.max(np.abs(p - rho * R * T) / np.maximum(np.abs(p), 1e-300)))


def _compressible_pre(interp, fields, old_mesh, new_mesh, go, gn, bounds, vel, mode, R, cv, rep,
                      thermo=None, reconstruct=True, cons=None):
    """Mass-weighted transfer of U, T, e, h per time level. Returns {name: new values (nNew, c)} for the
    fields it handled (rho itself when it is a file of the case) and fills the report.

    With a perfectGas `thermo` the pressure of every rebuilt cell is rho_new R T_new (never transferred on its own);
    `cons` receives the level-0 arrays (rho, U, T as (old, new)) for the event's conservation numbers."""
    pre = {}
    rebuild_p = bool(thermo is not None and thermo.eos == 'perfectGas' and thermo.R and reconstruct)
    if mode == 'off' or interp.nrep == 0:
        return pre
    nO = old_mesh.nCells

    def vol(name):
        ff = fields.get(name)
        if ff is None or not _FIELD_RE.match(ff.cls) or ff.kind[0] != 'vol':
            return None
        if ff.uniform is None and ff.values.shape[0] != nO:
            return None
        return ff

    def bnd(name, product=False):
        b = bounds.get(name, default_bounds(name))
        return _prod_bounds(b) if product else b

    def tx(vals, b=None):
        return _apply_local(interp, vals, b)

    wanted = False
    for s in ('', '_0', '_0_0'):
        Uf, Tf = vol(vel + s), vol('T' + s)
        if Uf is None and Tf is None and vol('e' + s) is None and vol('h' + s) is None:
            continue
        rho_ff, pf = vol('rho' + s), vol('p' + s)
        if rho_ff is not None:
            rho_o, src = _old_values(rho_ff, nO)[:, 0], 'field'
        elif R and pf is not None and Tf is not None and _is_pressure(pf, 'p' + s):
            rho_o = _old_values(pf, nO)[:, 0] / (float(R) * _old_values(Tf, nO)[:, 0])
            src = 'p/(R T)'
        else:
            if (s == '' and pf is not None and Tf is not None and _is_pressure(pf, 'p')) or \
                    (mode == 'on' and s == ''):
                wanted = True
            continue
        if not np.all(rho_o > 0.0):
            rep.warnings.append(f'rho{s}: non-positive old density; mass-weighted transfer skipped for this level')
            continue
        if rep.rho_source != 'field':
            rep.rho_source = src
        rho_n = tx(rho_o, bnd('rho' + s) or (0.0, np.inf))
        if rho_ff is not None and 'rho' + s not in pre:
            pre['rho' + s] = rho_n[:, None]
        used = []
        Un = None
        if Uf is not None and Uf.ncomp == 3:
            Uo = _old_values(Uf, nO)
            Un = tx(rho_o[:, None] * Uo) / rho_n[:, None]
            pre[vel + s] = Un
            used.append(vel + s)
        ke_o = 0.5 * np.einsum('ij,ij->i', Uo, Uo) if Un is not None else None
        ke_n = 0.5 * np.einsum('ij,ij->i', Un, Un) if Un is not None else None
        # e: total-energy basis needs U; T needs cv as well (T stands in for e at constant cv)
        for nm, factor in (('e' + s, 1.0), ('T' + s, float(cv) if cv else None), ('h' + s, None)):
            ff = vol(nm)
            if ff is None or ff.ncomp != 1:
                continue
            xo = _old_values(ff, nO)[:, 0]
            b = bnd(nm, product=True)
            basis = 'internal'
            res = None
            if Un is not None and nm[0] in 'eT' and (nm[0] == 'e' or factor):
                f = 1.0 if nm[0] == 'e' else factor
                En = tx(rho_o * (f * xo + ke_o), (0.0, np.inf) if nm[0] == 'T' else None)
                cand = (En / rho_n - ke_n) / f
                if nm[0] == 'e' or bool(np.all(cand > 0.0)):
                    res, basis = cand, 'total'
                else:
                    if rebuild_p:
                        raise ValueError(f'{nm}: total-energy transfer would give T <= 0 in a rebuilt cell; the '
                                         'internal-energy fallback does not conserve energy and is refused')
                    rep.warnings.append(f'{nm}: total-energy transfer would give T <= 0; internal-energy '
                                        'product used (energy not conserved)')
                    rep.nonconservative_fallbacks.append(f'{nm}: internal-energy basis (T <= 0 on the total-energy basis)')
            if res is None:
                res = tx(rho_o * xo, b) / rho_n
            if basis == 'internal' and nm[0] in 'eT' and not (Un is not None and (nm[0] == 'e' or factor)):
                rep.nonconservative_fallbacks.append(f'{nm}: internal-energy basis (cv or U not known: total energy '
                                                     'is not conserved)')
            pre[nm] = res[:, None]
            used.append(nm)
            rep.energy_basis[s or '0'] = basis
        pname, Tn_l = 'p' + s, pre.get('T' + s)
        if cons is not None and pf is not None and _is_pressure(pf, pname) and Tn_l is not None:
            cons.setdefault('eos_levels', {})[s] = rho_n
        if rebuild_p and Tn_l is not None and pf is not None and _is_pressure(pf, pname):
            rn_c, Tn_c = rho_n[interp.rep_new], Tn_l[interp.rep_new, 0]
            if not (np.all(rn_c > 0.0) and np.all(Tn_c > 0.0)):
                raise ValueError(f'{pname}: rebuilt density or temperature is not positive; pressure cannot be rebuilt')
            p_new = interp.apply(_old_values(pf, nO)[:, 0], conservative=False)     # retained cells: exact copies
            p_new[interp.rep_new] = rn_c * float(thermo.R) * Tn_c
            pre[pname] = p_new[:, None]
            rep.eos_reconstructed.append(pname)
        if used:
            rep.mass_weighted.extend(used)
            if cons is not None and s == '':
                cons['rho'] = (rho_o, rho_n)
                if Un is not None:
                    cons['U'] = (Uo, Un)
                if Tn_l is not None and vol('T') is not None:
                    cons['T'] = (_old_values(vol('T'), nO)[:, 0], Tn_l[:, 0])
            if s == '':
                _compressible_report(rep, interp, go, gn, rho_o, rho_n, Uo if Un is not None else None, Un,
                                     vol('T'), pre.get('T'), nO, cv)
    rep.compressible_mode = 'on' if rep.mass_weighted else 'off'
    if not rep.mass_weighted and wanted:
        rep.compressible_mode = 'fallback'
        rep.nonconservative_fallbacks.append('compressible: component-wise transfer (no rho and no gas constant)')
        rep.warnings.append('compressible transfer: no rho field and no gas_constant to evaluate p/(R T); '
                            'U and T are transferred component-wise (momentum and energy not conserved at a jump)')
    return pre


def _compressible_report(rep, interp, go, gn, rho_o, rho_n, Uo, Un, Tff, Tn, nO, cv):
    """Region mass / momentum / energy deltas (relative to the region's own scale)."""
    cm = interp.cell_map
    Vo, Vn = go.V[cm.replaced_old], gn.V[cm.replaced_new]
    ro, rn = rho_o[cm.replaced_old], rho_n[cm.replaced_new]
    Vw = float(Vo.sum())
    rho_ref = float(ro @ Vo) / Vw
    d = rep.conservation_deltas
    d['mass'] = abs(float(rn @ Vn) - float(ro @ Vo)) / (rho_ref * Vw)
    uref = 1e-300
    if Uo is not None:
        uref = max(float(np.abs(Uo[cm.replaced_old]).max()), 1e-300)
        for j, ax in enumerate('xyz'):
            a, b = float((ro * Uo[cm.replaced_old, j]) @ Vo), float((rn * Un[cm.replaced_new, j]) @ Vn)
            d[f'momentum:{ax}'] = abs(b - a) / (rho_ref * uref * Vw)
    if Tff is not None and Tn is not None and cv:
        To = _old_values(Tff, nO)[cm.replaced_old, 0]
        eo, en = ro * cv * To, rn * cv * Tn[cm.replaced_new, 0]
        ref = rho_ref * cv * max(float(np.abs(To).max()), 1e-300) * Vw
        if Uo is not None:
            eo = eo + 0.5 * ro * np.einsum('ij,ij->i', Uo[cm.replaced_old], Uo[cm.replaced_old])
            en = en + 0.5 * rn * np.einsum('ij,ij->i', Un[cm.replaced_new], Un[cm.replaced_new])
            ref += 0.5 * rho_ref * uref ** 2 * Vw
        d['energy'] = abs(float(en @ Vn) - float(eo @ Vo)) / ref


def _note_fallback(rep: TransferReport, name: str, why: str, force: bool = False):
    """Record an old-time field (name ends in _0, or a scheme rate state) not transferred faithfully."""
    if (force or re.search(r'_0$', name)) and name not in rep.first_order_fallback:
        rep.first_order_fallback.append(name)
        rep.warnings.append(f'{name}: {why}; first-order (Euler) first step after the restart')


def _write(dst, name, ff: FieldFile, internal):
    with open(os.path.join(dst, name), 'w', newline='\n') as fh:
        fh.write(render_field_file(ff, internal))


def _density_for(ff, base, suffix, vol_new, rep, name):
    dims = ff.dimensions.strip('[] ').split()
    if dims and float(dims[0]) == 1.0:          # mass flux
        rname = 'rho' + base[3:] + suffix
        if rname not in vol_new:
            rname = 'rho' if 'rho' in vol_new else None
        if rname is None:
            rep.warnings.append(f'{name}: mass flux but no rho field; volumetric flux used')
            return None
        return vol_new[rname][:, 0]
    return None


def _face_flux(mesh, g, U, faces, own, nI, rho=None):
    out = np.zeros(faces.size)
    nei = np.asarray(mesh.neighbour)
    for t, f in enumerate(faces):
        P = own[f]
        if f < nI:
            N = nei[f]
            a = g.Sf[f] @ (g.C[N] - g.Cf[f])
            b = g.Sf[f] @ (g.Cf[f] - g.C[P])
            w = a / (a + b) if (a + b) != 0 else 0.5
            u = w * U[P] + (1 - w) * U[N]
            rf = w * rho[P] + (1 - w) * rho[N] if rho is not None else 1.0
        else:
            patch = next(p for p in mesh.patches if p.startFace <= f < p.startFace + p.nFaces)
            u = np.zeros(3) if patch.type == 'wall' else U[P]
            rf = rho[P] if rho is not None else 1.0
        out[t] = rf * float(u @ g.Sf[f])
    return out


def _old_surface_all(ff, old_mesh, patch_map, rep, name):
    old = np.zeros(old_mesh.nFaces)
    old[:old_mesh.nInternalFaces] = ff.values[:, 0]
    for p in old_mesh.patches:
        ents = dict(ff.patches.get(p.name, []))
        v = ents.get('value')
        if v is not None and v.strip().startswith(('nonuniform', 'uniform')):
            k, a = parse_value(v, 1)
            old[p.startFace:p.startFace + p.nFaces] = a[:, 0] if k == 'nonuniform' else a[0]
    return old


def _remap_patches(ff, name, new_mesh, old_mesh, patch_map, face_old, nkeys, fill, rep, ncomp, tname):
    newp = {}
    for p in new_mesh.patches:
        oname = patch_map.get(p.name, p.name)
        ents = ff.patches.get(oname)
        fids = np.arange(p.startFace, p.startFace + p.nFaces)
        if ents is None:
            ents = _default_patch_entries(p.type, 'vol', ncomp, fill(fids), tname)
            rep.defaulted_patches.append((name, p.name, dict(ents)['type']))
            newp[p.name] = ents
            continue
        try:
            op = old_mesh.patch(oname)
        except KeyError:
            op = None
        out = []
        for k, v in ents:
            if v.strip().startswith('nonuniform') and op is not None:
                kind, arr = parse_value(v, ncomp)
                if arr.shape[0] == op.nFaces:
                    fo = face_old[fids]
                    ok = (fo >= op.startFace) & (fo < op.startFace + op.nFaces)
                    new = fill(fids).copy() if k == 'value' else np.zeros((fids.size, ncomp))
                    new[ok] = arr[fo[ok] - op.startFace]
                    v = format_value(new, tname)
            out.append((k, v))
        newp[p.name] = out
    return newp


def flux_divergence(mesh: PolyMeshTopology, phi_all) -> np.ndarray:
    """Cell-wise sum of outward flux (continuity residual); phi_all over all faces."""
    nC = mesh.nCells
    own, nei = np.asarray(mesh.owner), np.asarray(mesh.neighbour)
    div = np.bincount(own, phi_all, nC)
    div -= np.bincount(nei, phi_all[:nei.size], nC)
    return div


# ==========================================================================
# Conservation
# ==========================================================================

def conservation(old: PolyMeshTopology, new: PolyMeshTopology, fields: dict, rho_ref: float,
                 U_ref: float, cell_map: Optional[CellMap] = None, cp: float = 1.0,
                 scalars=()) -> list:
    """Integrals before/after transfer.

    fields: name -> (old_values, new_values) per cell. Recognised: 'rho',
    'U' (momentum), 'T' (energy rho*cp*T, plus rho|U|^2/2 when U is present),
    and every name in `scalars` ('scalar:<name>' = integral of the field).
    With cell_map the integrals run over the replaced region only (replaced_old
    before, replaced_new after; retained cells are bit-identical); otherwise
    over the whole meshes. Momentum is reported per component
    ('momentum:x|y|z') normalised by rho_ref * U_ref * V_window.
    """
    if not U_ref:
        raise ValueError('U_ref must be nonzero (momentum normalisation)')
    go, gn = _geometry(old), _geometry(new)
    if cell_map is None:
        so, sn = slice(None), slice(None)
    else:
        so, sn = cell_map.replaced_old, cell_map.replaced_new
    Vo, Vn = go.V[so], gn.V[sn]
    Vw = float(Vo.sum())
    pair = lambda n: (np.asarray(fields[n][0])[so], np.asarray(fields[n][1])[sn])
    out = []
    rho_o, rho_n = pair('rho') if 'rho' in fields else (rho_ref, rho_ref)
    rho_o = np.broadcast_to(rho_o, Vo.shape); rho_n = np.broadcast_to(rho_n, Vn.shape)
    out.append(ConservationDelta('mass', float(rho_o @ Vo), float(rho_n @ Vn), rho_ref * Vw))
    if 'U' in fields:
        Uo, Un = pair('U')
        for j, ax in enumerate('xyz'):
            out.append(ConservationDelta(f'momentum:{ax}', float((rho_o * Uo[:, j]) @ Vo),
                                         float((rho_n * Un[:, j]) @ Vn), rho_ref * U_ref * Vw))
    if 'T' in fields:
        To, Tn = pair('T')
        eo, en = rho_o * cp * To, rho_n * cp * Tn
        Tmax = max(float(np.abs(To).max()), 1e-300)
        ref = rho_ref * cp * Tmax * Vw
        if 'U' in fields:
            eo = eo + 0.5 * rho_o * np.einsum('ij,ij->i', Uo, Uo)
            en = en + 0.5 * rho_n * np.einsum('ij,ij->i', Un, Un)
            ref += 0.5 * rho_ref * U_ref ** 2 * Vw
        out.append(ConservationDelta('energy', float(eo @ Vo), float(en @ Vn), ref))
    for s in scalars:
        so_, sn_ = pair(s)
        ref = max(float(np.abs(so_).max()), 1e-300) * Vw
        out.append(ConservationDelta(f'scalar:{s}', float(so_ @ Vo), float(sn_ @ Vn), ref))
    return out
