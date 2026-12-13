"""Second-order conservative region transfer: limited gradient reconstruction over an exact supermesh.

Plan item: WORLD_CLASS_PLAN WP1.4. Used by `transfer.RegionInterpolator(order=2)`; the first-order quadrature
operator of transfer.py stays the default and the fallback. Pure numpy/scipy, no Qt, no OpenFOAM.

Method
------
1. Supermesh. Every cell of the old and the new mesh is split into tetrahedra (cell centre, face centre, two face
   points), each with the sign of its orientation, so the decomposition is exact for any polyhedron. A tetrahedron of a
   replaced new cell is intersected with the tetrahedra of the candidate old cells by successive clipping against the
   four half-spaces of the old tetrahedron (a clipped tetrahedron is again 1 to 3 tetrahedra). The result is, for every
   pair (new cell i, old cell j), the exact volume V_ij of the intersection and its exact first moment M_ij. No sample
   points, no search: the integral of any linear function over the intersection is exact.
2. Reconstruction. Per old cell a least-squares gradient (inverse-distance weighted, over the cells that share a point
   with it; a rank-deficient stencil, e.g. the empty direction of a 2D slab, is solved with a pseudo-inverse) is limited
   per component with Barth and Jespersen's limiter (T. Barth, D. Jespersen, "The design and application of upwind
   schemes on unstructured meshes", AIAA Paper 89-0366, 1989): the scalar alpha in [0, 1] is the largest one for which
   phi_c + alpha * grad . (x_v - x_c) at every vertex v of the cell stays inside [min, max] of the cell and its stencil
   neighbours. The reconstructed field therefore has no new extrema (monotone, bounded: alpha in [0, 1] stays there).
3. Integration. The new cell value is  sum_j [phi_j V_ij + alpha_j g_j . (M_ij - c_j V_ij)] / sum_j V_ij,  with c_j the
   exact centroid of the old cell j (so the mean of the reconstruction over cell j is phi_j exactly). With the same
   volume-conserving fix-up as the first-order operator on top (`transfer.conserve_region`), the window integral is
   conserved to round-off and the bounds are never broken.

Properties (measured in tests/test_remesh_transfer_order2.py)
-------------------------------------------------------------
* identity: a new window equal to the old one returns the old values (limited or not);
* a linear field is reproduced to round-off wherever the stencil of the old cell encloses the cell (all cells that are
  not on the domain boundary; the limiter has no boundary face values to compare with, so it may clip a boundary
  cell's gradient);
* a step field stays between its two plateau values and monotone in the cell sequence;
* order of accuracy about 2 on a smooth field (first-order operator: 1), numbers in the test and in the report.

Memory. The supermesh is built in chunks of at most `max_pairs` tetrahedron pairs (default 100 000, about 100 MB of
working arrays at peak); the result is a few sparse matrices of the size of the replaced window (nnz about 10 per new cell).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import sparse
from scipy.spatial import cKDTree

DEFAULT_MAX_PAIRS = 100_000


# ==========================================================================
# Tetrahedral decomposition
# ==========================================================================

@dataclass
class CellTets:
    T: np.ndarray        # (n, 4, 3) vertices
    sign: np.ndarray     # (n,) +1/-1, orientation relative to the cell
    vol: np.ndarray      # (n,) absolute volume
    cell: np.ndarray     # (n,) index into `cells`, non-decreasing
    start: np.ndarray    # (len(cells)+1,) tets of cell k are start[k]:start[k+1]
    centroid: np.ndarray  # (len(cells), 3) exact centroid
    volume: np.ndarray   # (len(cells),) exact signed sum


def cell_tets(mesh, g, cells) -> CellTets:
    """Signed tetrahedral decomposition (cell centre, face centre, face edge) of the given cells."""
    own = np.asarray(mesh.owner)
    pts = np.asarray(mesh.points)
    cells = np.asarray(cells, dtype=np.int64)
    counts = np.array([len(g.cell_faces[int(c)]) for c in cells], dtype=np.int64)
    pc = np.repeat(np.arange(cells.size, dtype=np.int64), counts)
    pf = np.concatenate([np.asarray(g.cell_faces[int(c)], dtype=np.int64) for c in cells])
    flen = np.array([len(f) for f in mesh.faces], dtype=np.int64)
    pk = flen[pf]
    Ts, ss, vs, cs = [], [], [], []
    for k in np.unique(pk):
        sel = np.nonzero(pk == k)[0]
        f, ci = pf[sel], cells[pc[sel]]
        P = pts[np.stack([np.asarray(mesh.faces[int(i)]) for i in f])]            # (n, k, 3)
        P1 = np.roll(P, -1, axis=1)
        cf, cc = g.Cf[f][:, None, :], g.C[ci][:, None, :]
        sg = np.where(own[f] == ci, 1.0, -1.0)
        nrm = np.cross(P - cf, P1 - cf)
        v = sg[:, None] * np.einsum('nkj,nj->nk', nrm, (cf - cc)[:, 0, :]) / 6.0
        Ts.append(np.stack([np.broadcast_to(cc, P.shape), P, P1, np.broadcast_to(cf, P.shape)],
                           axis=2).reshape(-1, 4, 3))
        vs.append(v.ravel())
        cs.append(np.repeat(pc[sel], k))
    T = np.concatenate(Ts)
    v = np.concatenate(vs)
    cell = np.concatenate(cs)
    order = np.argsort(cell, kind='stable')
    T, v, cell = T[order], v[order], cell[order]
    sign = np.where(v >= 0, 1.0, -1.0)
    vol = np.abs(v)
    keep = vol > 1e-14 * max(float(vol.max()), 1e-300)          # zero-volume tets contribute nothing
    T, sign, vol, cell = T[keep], sign[keep], vol[keep], cell[keep]
    start = np.searchsorted(cell, np.arange(cells.size + 1)).astype(np.int64)
    sv = sign * vol
    volume = np.bincount(cell, sv, cells.size)
    cen = np.stack([np.bincount(cell, sv * T[:, :, d].mean(axis=1), cells.size) for d in range(3)], axis=1)
    cen = cen / np.where(volume == 0, 1.0, volume)[:, None]
    return CellTets(T, sign, vol, cell, start, cen, volume)


def _planes(T: np.ndarray):
    """Outward unit normals (n,4,3) and offsets (n,4) of the four faces of tets T (n,4,3); face k is opposite vertex k."""
    n = T.shape[0]
    N = np.empty((n, 4, 3))
    D = np.empty((n, 4))
    for k in range(4):
        a, b, c = [T[:, i] for i in range(4) if i != k]
        nr = np.cross(b - a, c - a)
        nr = nr / np.maximum(np.linalg.norm(nr, axis=1), 1e-300)[:, None]
        flip = np.einsum('nj,nj->n', nr, T[:, k] - a) > 0.0            # normal must point away from vertex k
        nr[flip] = -nr[flip]
        N[:, k] = nr
        D[:, k] = np.einsum('nj,nj->n', nr, a)
    return N, D


def clip_tets(T: np.ndarray, d: np.ndarray):
    """Clip tetrahedra T (m,4,3) by the half-space whose signed distance of the vertices is d (m,4); inside is d <= 0.
    Returns (tets (q,4,3), src (q,)) with src the row of T each output tetrahedron comes from. The union of the
    outputs of a row is exactly the part of that tetrahedron inside the half-space."""
    inside = d <= 0.0
    nin = inside.sum(axis=1)
    outs, srcs = [], []
    sel = np.nonzero(nin == 4)[0]
    if sel.size:
        outs.append(T[sel]); srcs.append(sel)
    for n in (1, 2, 3):
        sel = np.nonzero(nin == n)[0]
        if sel.size == 0:
            continue
        order = np.argsort(~inside[sel], axis=1, kind='stable')          # inside vertices first
        Ts = np.take_along_axis(T[sel], order[:, :, None], axis=1)
        ds = np.take_along_axis(d[sel], order, axis=1)

        def cut(i, j):
            t = ds[:, i] / (ds[:, i] - ds[:, j])                          # ds[i] <= 0 < ds[j]
            return Ts[:, i] + t[:, None] * (Ts[:, j] - Ts[:, i])

        st = lambda *p: np.stack(p, axis=1)
        if n == 1:
            tets = [st(Ts[:, 0], cut(0, 1), cut(0, 2), cut(0, 3))]
        elif n == 2:
            a, b = Ts[:, 0], Ts[:, 1]
            ac, ad, bc, bd = cut(0, 2), cut(0, 3), cut(1, 2), cut(1, 3)
            tets = [st(a, ac, ad, b), st(ac, ad, b, bc), st(ad, b, bc, bd)]      # prism, staircase split
        else:
            a, b, c = Ts[:, 0], Ts[:, 1], Ts[:, 2]
            a2, b2, c2 = cut(0, 3), cut(1, 3), cut(2, 3)
            tets = [st(a, b, c, a2), st(b, c, a2, b2), st(c, a2, b2, c2)]
        for t in tets:
            outs.append(t); srcs.append(sel)
    if not outs:
        return np.zeros((0, 4, 3)), np.zeros(0, np.int64)
    return np.concatenate(outs), np.concatenate(srcs)


def _tet_volume(T: np.ndarray) -> np.ndarray:
    a = T[:, 1] - T[:, 0]
    b = T[:, 2] - T[:, 0]
    c = T[:, 3] - T[:, 0]
    return np.abs(np.einsum('nj,nj->n', np.cross(a, b), c)) / 6.0


# ==========================================================================
# Supermesh
# ==========================================================================

@dataclass
class Supermesh:
    """Exact intersections of the replaced new cells with the candidate old cells."""
    rows: np.ndarray        # (nnz,) local index of the new cell (into rep_new)
    cols: np.ndarray        # (nnz,) old cell id
    vol: np.ndarray         # (nnz,) intersection volume
    mom: np.ndarray         # (nnz, 3) intersection first moment (integral of x)
    old_centroid: dict      # old cell id -> exact centroid (array over `touched`, see Reconstructor)
    touched: np.ndarray     # old cells that appear in cols, sorted
    new_volume: np.ndarray  # (nrep,) exact volume of every replaced new cell
    covered: np.ndarray     # (nrep,) sum of intersection volumes
    n_pairs: int = 0        # tet pairs tested after the bounding-box filter (cost measure)
    chunks: int = 0


def build_supermesh(old, new, go, gn, rep_new, cand_old, max_pairs: int = DEFAULT_MAX_PAIRS) -> Supermesh:
    rep_new = np.asarray(rep_new, dtype=np.int64)
    cand_old = np.asarray(cand_old, dtype=np.int64)
    tn = cell_tets(new, gn, rep_new)
    to = cell_tets(old, go, cand_old)
    No, Do = _planes(to.T)
    # per-cell and per-tet bounding boxes
    def cell_boxes(ct, n):
        lo = np.stack([np.minimum.reduceat(ct.T[:, :, d].min(axis=1), ct.start[:-1]) for d in range(3)], axis=1)
        hi = np.stack([np.maximum.reduceat(ct.T[:, :, d].max(axis=1), ct.start[:-1]) for d in range(3)], axis=1)
        return lo, hi
    nlo, nhi = cell_boxes(tn, rep_new.size)
    olo, ohi = cell_boxes(to, cand_old.size)
    tnlo, tnhi = tn.T.min(axis=1), tn.T.max(axis=1)
    tolo, tohi = to.T.min(axis=1), to.T.max(axis=1)
    ext = np.maximum(nhi - nlo, 1e-300)
    eps = 1e-10 * float(np.max(np.concatenate([nhi, ohi])) - np.min(np.concatenate([nlo, olo])))
    # candidate cell pairs: Chebyshev ball around the new-cell box centre, then the exact box overlap test
    tree = cKDTree(0.5 * (olo + ohi))
    rad = 0.5 * (nhi - nlo).max(axis=1) + 0.5 * (ohi - olo).max() + eps
    hits = tree.query_ball_point(0.5 * (nlo + nhi), rad, p=np.inf)
    cnt = np.fromiter((len(h) for h in hits), dtype=np.int64, count=len(hits))
    ci = np.repeat(np.arange(rep_new.size, dtype=np.int64), cnt)
    cj = np.fromiter((j for h in hits for j in h), dtype=np.int64, count=int(cnt.sum()))
    ok = np.all((nlo[ci] < ohi[cj] - eps) & (olo[cj] < nhi[ci] - eps), axis=1)    # strict: touching faces share no volume
    ci, cj = ci[ok], cj[ok]
    na = tn.start[ci + 1] - tn.start[ci]
    nb = to.start[cj + 1] - to.start[cj]
    work = na * nb
    csum = np.concatenate([[0], np.cumsum(work)])
    nchunk = max(1, int(np.ceil(csum[-1] / max_pairs)))
    cuts = np.searchsorted(csum, np.linspace(0, csum[-1], nchunk + 1)[1:-1], side='left')
    bounds = np.unique(np.concatenate([[0], cuts, [ci.size]]))
    acc_v = np.zeros(ci.size)
    acc_m = np.zeros((ci.size, 3))
    n_tested = 0
    for lo_i, hi_i in zip(bounds[:-1], bounds[1:]):
        if hi_i <= lo_i:
            continue
        sl = slice(lo_i, hi_i)
        a_cnt, b_cnt = na[sl], nb[sl]
        w = a_cnt * b_cnt
        tot = int(w.sum())
        if tot == 0:
            continue
        pid = np.repeat(np.arange(hi_i - lo_i, dtype=np.int64), w)
        off = np.concatenate([[0], np.cumsum(w)[:-1]])
        loc = np.arange(tot, dtype=np.int64) - np.repeat(off, w)
        bc = b_cnt[pid]
        ia = tn.start[ci[sl]][pid] + loc // bc
        ib = to.start[cj[sl]][pid] + loc % bc
        del loc, bc, off
        keep = np.all((tnlo[ia] < tohi[ib]) & (tolo[ib] < tnhi[ia]), axis=1)
        ia, ib, pid = ia[keep], ib[keep], pid[keep]
        # separating-plane prefilter: a new tet that lies on the outer side of one face plane of the old tet has no
        # volume in common with it (the bounding boxes of centre-to-face tets are loose, most box hits miss)
        miss = np.zeros(ia.size, bool)
        Tn_ = tn.T[ia]
        for k in range(4):
            miss |= np.all(np.einsum('mvc,mc->mv', Tn_, No[ib, k]) - Do[ib, k][:, None] >= -eps, axis=1)
        del Tn_
        ia, ib, pid = ia[~miss], ib[~miss], pid[~miss]
        n_tested += ia.size
        cur = tn.T[ia]
        sgn = tn.sign[ia] * to.sign[ib]
        src = np.arange(ia.size, dtype=np.int64)       # row in (ia, ib, pid, sgn)
        for k in range(4):
            if cur.shape[0] == 0:
                break
            dk = np.einsum('mvc,mc->mv', cur, No[ib[src], k]) - Do[ib[src], k][:, None]
            cur, s2 = clip_tets(cur, dk)
            src = src[s2]
        if cur.shape[0] == 0:
            continue
        v = _tet_volume(cur) * sgn[src]
        cen = cur.mean(axis=1)
        pp = pid[src]
        n = hi_i - lo_i
        acc_v[sl] += np.bincount(pp, v, n)
        for d in range(3):
            acc_m[sl, d] += np.bincount(pp, v * cen[:, d], n)
    keep = np.abs(acc_v) > 1e-13 * np.maximum(tn.volume[ci], 1e-300)
    ci, cj, acc_v, acc_m = ci[keep], cj[keep], acc_v[keep], acc_m[keep]
    touched = np.unique(cand_old[cj])
    covered = np.bincount(ci, acc_v, rep_new.size)
    cen_old = dict(zip(cand_old.tolist(), to.centroid))
    return Supermesh(ci, cand_old[cj], acc_v, acc_m, cen_old, touched, tn.volume, covered,
                     n_pairs=n_tested, chunks=int(bounds.size - 1))


# ==========================================================================
# Gradient and Barth-Jespersen limiter
# ==========================================================================

class Reconstructor:
    """Limited linear reconstruction of a cell field on the `touched` old cells, integrated over the supermesh."""

    def __init__(self, old, go, sm: Supermesh, rep_new_count: int, limiter: str = 'barth_jespersen'):
        if limiter not in ('barth_jespersen', 'none'):
            raise ValueError("limiter must be 'barth_jespersen' or 'none'")
        self.limiter = limiter
        self.sm = sm
        touched = sm.touched
        nT = touched.size
        self.touched = touched
        tpos = {int(c): i for i, c in enumerate(touched)}
        self.nrep = rep_new_count
        nO = old.nCells
        # centroids: exact for the touched cells (taken from the supermesh), the geometry's estimate for neighbours
        cen = np.asarray(go.C, dtype=float).copy()
        for c, x in sm.old_centroid.items():
            cen[c] = x
        self.cen = cen
        # point -> cells incidence of the whole old mesh
        cp = go.cell_points
        lens = np.fromiter((len(p) for p in cp), dtype=np.int64, count=nO)
        pts_flat = np.concatenate(cp)
        cells_flat = np.repeat(np.arange(nO, dtype=np.int64), lens)
        o = np.argsort(pts_flat, kind='stable')
        pts_s, cells_s = pts_flat[o], cells_flat[o]
        pstart = np.searchsorted(pts_s, np.arange(old.nPoints + 1))
        nb_lists = []
        for c in touched:
            p = cp[int(c)]
            nb = np.concatenate([cells_s[pstart[q]:pstart[q + 1]] for q in p])
            nb = np.unique(nb)
            nb_lists.append(nb[nb != c])
        nb_cnt = np.array([x.size for x in nb_lists], dtype=np.int64)
        self.nb_ptr = np.concatenate([[0], np.cumsum(nb_cnt)])
        nb_idx = np.concatenate(nb_lists) if nT else np.zeros(0, np.int64)
        self.nb_idx = nb_idx
        seg = np.repeat(np.arange(nT, dtype=np.int64), nb_cnt)
        d = cen[nb_idx] - cen[touched][seg]
        w = 1.0 / np.maximum(np.einsum('nj,nj->n', d, d), 1e-300)
        M = np.zeros((nT, 3, 3))
        for a in range(3):
            for b in range(3):
                M[:, a, b] = np.bincount(seg, w * d[:, a] * d[:, b], nT)
        Mp = np.linalg.pinv(M, rcond=1e-8, hermitian=True)
        coef = w[:, None] * np.einsum('nab,nb->na', Mp[seg], d)              # (nnb, 3)
        self.G = []
        for a in range(3):
            diag = -np.bincount(seg, coef[:, a], nT)
            self.G.append(sparse.coo_matrix(
                (np.concatenate([coef[:, a], diag]),
                 (np.concatenate([seg, np.arange(nT)]), np.concatenate([nb_idx, touched]))),
                shape=(nT, nO)).tocsr())
        # vertex offsets for the limiter (one row per cell vertex)
        vl = np.fromiter((len(cp[int(c)]) for c in touched), dtype=np.int64, count=nT)
        self.v_ptr = np.concatenate([[0], np.cumsum(vl)])
        vid = np.concatenate([cp[int(c)] for c in touched])
        self.v_seg = np.repeat(np.arange(nT, dtype=np.int64), vl)
        self.v_off = np.asarray(old.points)[vid] - cen[touched][self.v_seg]
        # integration weights
        rows = sm.rows
        cols = np.fromiter((tpos[int(c)] for c in sm.cols), dtype=np.int64, count=sm.cols.size)
        cov = np.where(sm.covered > 0, sm.covered, 1.0)
        wv = sm.vol / cov[rows]
        self.A0 = sparse.coo_matrix((wv, (rows, cols)), shape=(rep_new_count, nT)).tocsr()
        dm = sm.mom - sm.vol[:, None] * cen[sm.cols]
        self.A1 = [sparse.coo_matrix((dm[:, a] / cov[rows], (rows, cols)), shape=(rep_new_count, nT)).tocsr()
                   for a in range(3)]

    def limiter_alpha(self, v2: np.ndarray, g: np.ndarray) -> np.ndarray:
        """Barth-Jespersen alpha (nT, nc) from values v2 (nO, nc) and unlimited gradients g (nT, nc, 3)."""
        nT, nc = self.touched.size, v2.shape[1]
        phi = v2[self.touched]
        if self.limiter == 'none' or nT == 0:
            return np.ones((nT, nc))
        nbv = v2[self.nb_idx]
        has = self.nb_ptr[1:] > self.nb_ptr[:-1]
        starts = np.minimum(self.nb_ptr[:-1], max(nbv.shape[0] - 1, 0))
        if nbv.shape[0]:
            mx = np.maximum.reduceat(nbv, starts, axis=0)
            mn = np.minimum.reduceat(nbv, starts, axis=0)
            mx[~has], mn[~has] = phi[~has], phi[~has]
        else:
            mx = mn = phi
        mx, mn = np.maximum(mx, phi), np.minimum(mn, phi)
        dlt = np.einsum('vcx,vx->vc', g[self.v_seg], self.v_off)                # change at every vertex
        up, lo = (mx - phi)[self.v_seg], (mn - phi)[self.v_seg]
        with np.errstate(divide='ignore', invalid='ignore'):
            a = np.where(dlt > 0, up / dlt, np.where(dlt < 0, lo / dlt, 1.0))
        a = np.clip(np.nan_to_num(a, nan=1.0, posinf=1.0), 0.0, 1.0)
        return np.minimum.reduceat(a, self.v_ptr[:-1], axis=0)

    def apply(self, v2: np.ndarray) -> np.ndarray:
        """v2: (nO, nc) old values. Returns (nrep, nc): the mean over every replaced new cell of the limited
        reconstruction (before the volume fix-up)."""
        phi = v2[self.touched]
        g = np.stack([Gm @ v2 for Gm in self.G], axis=2)                          # (nT, nc, 3)
        alpha = self.limiter_alpha(v2, g)
        gl = g * alpha[:, :, None]
        out = self.A0 @ phi
        for a in range(3):
            out = out + self.A1[a] @ gl[:, :, a]
        return out
