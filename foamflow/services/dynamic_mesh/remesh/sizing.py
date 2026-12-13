"""Sizing helpers for the rebuilt window (planning/remesh_p0/COMPLICATIONS.md S1, C6, C1, L5).

snappyHexMesh sizes the rebuilt cells only from the interface patches (size classes) and the background size, so
anything the old window held that is not at its boundary (a wake box, a shock band, a free-surface band) is lost.
The functions here turn the old window's cell sizes into refinement boxes (S1/C6), detect a narrow passage
between the body and a wall or another body (C1), and measure the jump from the thin cells behind the protected
interface to the rebuilt cells in front of it (L5). Pure numpy/scipy: no file system, no OpenFOAM.

Interior refinement (S1)
------------------------
Every old cell has a level ``round(log2(bg / size))`` (``size_levels``). A cell is a candidate when its level is
above the level the rebuild gives it anyway: the base level (the 2D slab's interior level) and, near an interface
face (within ``NEAR_INTERFACE_CELLS`` cells of the cell's own size) the level of that interface class. The candidates
of one level are binned on a grid of the coarse (background) size, the occupied bins are covered by axis-aligned
boxes (greedy rectangle cover) and, when more than ``cap`` boxes result, the pair whose union adds least volume
is merged until ``cap`` remain. The union of the boxes always contains every candidate cell centre; it may contain
more (a bin is refined whole).

The bins of level L are ``BIN_CELLS`` (4) cells of that level wide, at most the background size: a finer level is
tracked more closely, so a few fine cells do not refine a whole coarse cell (that overshoot, times the slab's
``2**L`` layers in 2D, made a 5 million cell rebuild of a 3500 cell window). ``fit_budget`` then keeps the cells the
boxes add within a budget: the highest level is coarsened one level at a time (dropped once it falls to the base
level) until the estimate fits.
"""
from __future__ import annotations

import itertools
import math
from typing import Optional

import numpy as np

MAX_INTERIOR_LEVEL = 6             # finest interior level (bg / 64): a runaway cell count guard
NEAR_INTERFACE_CELLS = 3.0         # a cell this many of its own sizes from an interface face of >= its level is skipped
MAX_BINS = 20000                   # coarsen the bin grid (x2) until at most this many bins are occupied
MERGE_FACTOR = 4                   # pairwise merging starts from at most MERGE_FACTOR x cap boxes
MAX_LAYER_EXTRA_LEVELS = 2         # L5: at most this many extra levels on the inner interface
BIN_CELLS = 4.0                    # bins of a level are this many cells of the level wide (at most the background size)


# --------------------------------------------------------------------------
# S1 / C6 interior refinement
# --------------------------------------------------------------------------

def size_levels(sizes, bg: float, max_level: int = MAX_INTERIOR_LEVEL) -> np.ndarray:
    """``round(log2(bg / size))`` per cell, clipped to ``0..max_level`` (0 for a cell as coarse as the background)."""
    s = np.asarray(sizes, dtype=float)
    with np.errstate(divide='ignore', invalid='ignore'):
        lv = np.rint(np.log2(bg / s))
    lv = np.where(np.isfinite(lv), lv, 0.0)
    return np.clip(lv, 0, max_level).astype(np.int64)


def interior_levels(centres, sizes, bg: float, face_centres=None, face_levels=None,
                    base_level: int = 0) -> np.ndarray:
    """Refinement level of each old cell that needs an interior region, 0 for the cells that do not.

    A cell needs one when its level is above ``base_level`` and the interface sizing does not already give it:
    not when the nearest interface face (``face_centres`` / ``face_levels``) has a level at least the cell's and lies
    within ``NEAR_INTERFACE_CELLS`` of the cell's own sizes.
    """
    lv = size_levels(sizes, bg)
    lv[lv <= int(base_level)] = 0
    cand = np.flatnonzero(lv > 0)
    if cand.size and face_centres is not None and len(face_centres):
        from scipy.spatial import cKDTree
        fl = np.asarray(face_levels, dtype=np.int64)
        d, j = cKDTree(np.asarray(face_centres, dtype=float)).query(np.asarray(centres, dtype=float)[cand])
        own = bg / 2.0 ** lv[cand]
        near = (lv[cand] <= fl[j]) & (d <= NEAR_INTERFACE_CELLS * own)
        lv[cand[near]] = 0
    return lv


def _greedy_cover(cells: np.ndarray):
    """Cover integer cells (n, d) by boxes ``(lo, hi)`` (inclusive int arrays) with no cell outside the set."""
    d = cells.shape[1]
    todo = set(map(tuple, cells.tolist()))
    used = set()
    out = []
    for c in sorted(todo):
        if c in used:
            continue
        lo, hi = list(c), list(c)
        for ax in reversed(range(d)):
            while True:
                ranges = [range(lo[k], hi[k] + 1) if k > ax else (c[k],) for k in range(d)]
                nxt = hi[ax] + 1
                layer = [t[:ax] + (nxt,) + t[ax + 1:] for t in itertools.product(*ranges)]
                if all(t in todo and t not in used for t in layer):
                    hi[ax] = nxt
                else:
                    break
        for t in itertools.product(*[range(lo[k], hi[k] + 1) for k in range(d)]):
            used.add(t)
        out.append((np.array(lo), np.array(hi)))
    return out


def _merge_to_cap(lo: np.ndarray, hi: np.ndarray, cap: int):
    """Merge the pair of boxes whose union bounding box adds least volume, until ``cap`` boxes remain."""
    lo, hi = lo.copy(), hi.copy()
    while len(lo) > max(1, cap):
        vol = np.prod(hi - lo, axis=1)
        ulo = np.minimum(lo[:, None, :], lo[None, :, :])
        uhi = np.maximum(hi[:, None, :], hi[None, :, :])
        cost = np.prod(uhi - ulo, axis=2) - vol[:, None] - vol[None, :]
        np.fill_diagonal(cost, np.inf)
        i, j = np.unravel_index(int(np.argmin(cost)), cost.shape)
        lo[i], hi[i] = ulo[i, j], uhi[i, j]
        keep = np.ones(len(lo), dtype=bool)
        keep[j] = False
        lo, hi = lo[keep], hi[keep]
    return lo, hi


def level_boxes(points: np.ndarray, grid: float, cap: int):
    """Boxes ``(lo (m, d), hi (m, d))``, at most ``cap``, containing every point of ``points`` (n, d)."""
    pts = np.asarray(points, dtype=float)
    g = float(grid)
    origin = pts.min(axis=0) - 1e-6 * g
    while True:
        bins = np.unique(np.floor((pts - origin) / g).astype(np.int64), axis=0)
        if len(bins) <= MAX_BINS:
            cover = _greedy_cover(bins)
            if len(cover) <= MERGE_FACTOR * max(1, cap):
                break
        g *= 2.0
    lo = np.array([origin + c[0] * g for c in cover])
    hi = np.array([origin + (c[1] + 1) * g for c in cover])
    return _merge_to_cap(lo, hi, cap)


def refinement_boxes(centres, levels, bg: float, cap: int = 32, normal_extent: Optional[tuple] = None,
                     bin_cells: float = BIN_CELLS) -> dict:
    """``{level: [(lo (3,), hi (3,)), ...]}``: at most ``cap`` axis-aligned boxes per level covering every cell
    centre whose entry in ``levels`` (``interior_levels``) is that level; levels 0 are left out.

    ``normal_extent = (z_lo, z_hi)`` is the 2D slab: boxes are built on x and y only and span that z range.
    """
    c = np.asarray(centres, dtype=float).reshape(-1, 3)
    lv = np.asarray(levels, dtype=np.int64)
    out = {}
    for L in sorted(int(u) for u in np.unique(lv) if u > 0):
        pts = c[lv == L]
        if normal_extent is not None:
            lo, hi = level_boxes(pts[:, :2], min(bg, bin_cells * bg / 2.0 ** L), cap)
            z0, z1 = float(normal_extent[0]), float(normal_extent[1])
            lo = np.hstack([lo, np.full((len(lo), 1), z0)])
            hi = np.hstack([hi, np.full((len(hi), 1), z1)])
        else:
            lo, hi = level_boxes(pts, min(bg, bin_cells * bg / 2.0 ** L), cap)
        out[L] = [(lo[i], hi[i]) for i in range(len(lo))]
    return out


def box_cells(lo, hi, level: int, bg: float, depth: Optional[float] = None) -> float:
    """Cells snappy makes inside a box at ``level``: volume / (bg / 2**level)^3. With ``depth`` (the 2D slab thickness)
    the box counts x and y only, over that depth."""
    lo, hi = np.asarray(lo, dtype=float), np.asarray(hi, dtype=float)
    h = bg / 2.0 ** int(level)
    ext = (hi - lo)
    vol = float(ext[0] * ext[1] * depth) if depth is not None else float(np.prod(ext))
    return vol / h ** 3


def window_cost(sizes, bg: float, base_level: int = 0, depth: Optional[float] = None) -> float:
    """Cells snappy needs to reproduce the old window at its own sizes: one per cell, in 2D (``depth`` = slab
    thickness) ``depth / h`` layers per cell, h = bg / 2**max(level, base_level)."""
    lv = np.maximum(size_levels(sizes, bg), int(base_level))
    if depth is None:
        return float(len(lv))
    return float(np.maximum(1.0, depth / (bg / 2.0 ** lv)).sum())


WINDOW_BASE_FACTOR = 1.5           # measured: t3-box.plain.exit event 10 rebuilt 20 536 cells (no boxes, interface band at the
                                   # coverage escalation's last level) for a 14 082-cell window = 1.46 x


def interior_allowance(max_total: int, retained_cells: int, window_cells: int) -> float:
    """Cells the interior boxes may add under the total-cell limit: ``max_total`` less the retained cells and the
    window rebuilt at its own count times ``WINDOW_BASE_FACTOR`` (the interface bands and the background lattice,
    measured without boxes). 0 when no limit is set; at least 1 otherwise (``fit_budget`` reads 0 as 'no budget',
    and a window with no room drops every box)."""
    if max_total <= 0:
        return 0.0
    return max(1.0, float(max_total) - float(retained_cells) - WINDOW_BASE_FACTOR * float(window_cells))


def fit_budget(boxes: dict, bg: float, budget: float, base_level: int = 0, depth: Optional[float] = None,
               cap: int = 32):
    """``(boxes', report)``: coarsen the highest levels until the estimated cells of the boxes fit ``budget``.

    The estimate is the sum of ``box_cells`` (overlaps between levels counted twice: a safe overestimate). While it is
    over ``budget`` the boxes of the highest level move one level down (merged to ``cap`` boxes there); a box that
    would fall to ``base_level`` or below is dropped, the level is already given. ``budget <= 0`` keeps everything.
    ``report`` lists what was done: ``estimated_cells`` (before / after), ``budget``, ``coarsened`` / ``dropped``
    as ``{level: boxes}``.
    """
    cur = {int(L): list(b) for L, b in boxes.items() if b}

    def cost(d):
        return sum(box_cells(lo, hi, L, bg, depth) for L, bs in d.items() for lo, hi in bs)

    before = cost(cur)
    report = {'estimated_cells_before': float(before), 'budget': float(budget), 'coarsened': {}, 'dropped': {}}
    while budget > 0 and cur and cost(cur) > budget:
        top = max(cur)
        moved = cur.pop(top)
        if top - 1 <= base_level:
            report['dropped'][top] = report['dropped'].get(top, 0) + len(moved)
            continue
        report['coarsened'][top] = report['coarsened'].get(top, 0) + len(moved)
        merged = cur.get(top - 1, []) + moved
        if len(merged) > cap:
            lo, hi = _merge_to_cap(np.array([m[0] for m in merged]), np.array([m[1] for m in merged]), cap)
            merged = [(lo[i], hi[i]) for i in range(len(lo))]
        cur[top - 1] = merged
    report['estimated_cells'] = float(cost(cur))
    report['boxes'] = {L: len(b) for L, b in sorted(cur.items())}
    return cur, report


# --------------------------------------------------------------------------
# C1 narrow gaps
# --------------------------------------------------------------------------

def _face_centres(boundary, ids):
    from . import extract as ext
    if not len(ids):
        return np.zeros((0, 3))
    _, cf = ext.face_geometry(boundary.points, [boundary.faces[i] for i in ids])
    return cf


def _components(boundary, ids) -> np.ndarray:
    """Connected component (faces sharing a point) of each face in ``ids``."""
    from scipy import sparse
    from scipy.sparse.csgraph import connected_components
    ids = list(ids)
    pts = {}
    rows, cols = [], []
    for k, i in enumerate(ids):
        for p in boundary.faces[i]:
            rows.append(k)
            cols.append(pts.setdefault(int(p), len(pts)))
    m = sparse.coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(ids), len(pts))).tocsr()
    g = (m @ m.T).tocoo()
    return connected_components(sparse.coo_matrix((np.ones(g.nnz), (g.row, g.col)), shape=g.shape), directed=False)[1]


def narrowest_gap(boundary, sizes, inner: str = 'inner', outer: str = 'outer') -> Optional[float]:
    """The narrowest passage next to the protected surface, in old cell sizes (None when there is none).

    Faces of the ``inner`` patch (the protected zone) are grouped into bodies by connectivity. For every inner face
    the nearest face centre of a wall patch of the window, or of the inner faces of another body, gives the
    passage width ``d`` (centre to centre: a little more than the true gap, by at most about a face size); the result is
    the minimum of ``d / max(size_i, size_j)`` over the pairs. Walls outside the window are not seen: the window's
    buffer keeps clear of them unless it was allowed to grow through them.
    """
    from scipy.spatial import cKDTree
    sizes = np.asarray(sizes, dtype=float)
    inner_ids = np.array([i for p in boundary.patches if p.name == inner
                          for i in range(p.startFace, p.startFace + p.nFaces)], dtype=np.int64)
    wall_ids = np.array([i for p in boundary.patches if p.type == 'wall' and p.name not in (inner, outer)
                         for i in range(p.startFace, p.startFace + p.nFaces)], dtype=np.int64)
    if inner_ids.size == 0:
        return None
    comp = _components(boundary, inner_ids)
    ci = _face_centres(boundary, inner_ids)
    cw = _face_centres(boundary, wall_ids)
    best = None
    for k in np.unique(comp):
        mine = comp == k
        other = [(ci[~mine], inner_ids[~mine]), (cw, wall_ids)]
        for pts, ids in other:
            if not len(pts):
                continue
            d, j = cKDTree(pts).query(ci[mine])
            sc = np.maximum(sizes[inner_ids[mine]], sizes[ids[j]])
            v = float((d / sc).min())
            best = v if best is None else min(best, v)
    return best


# --------------------------------------------------------------------------
# L5 layer size jump
# --------------------------------------------------------------------------

def layer_size_jump(face_size, thickness) -> Optional[float]:
    """Upper quartile of (rebuilt interface cell size / thickness of the protected cell behind the face), None when
    empty. The upper quartile, not the median: a body's corners are cells thin in both directions (ratio about 1)
    and would hide the jump of the flat sides."""
    s = np.asarray(face_size, dtype=float)
    t = np.asarray(thickness, dtype=float)
    ok = (t > 0) & (s > 0)
    if not ok.any():
        return None
    return float(np.percentile(s[ok] / t[ok], 75))


def extra_levels_for_jump(jump: Optional[float], max_jump: float, cap: int = MAX_LAYER_EXTRA_LEVELS) -> int:
    """Extra refinement levels (each halves the size) that bring ``jump`` to ``max_jump`` or below, at most ``cap``."""
    if jump is None or not max_jump > 0 or jump <= max_jump:
        return 0
    return int(min(cap, max(0, math.ceil(math.log2(jump / max_jump) - 1e-9))))
