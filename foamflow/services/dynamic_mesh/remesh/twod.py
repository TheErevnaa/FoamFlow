"""2D (one-cell-thick, ``empty`` front/back) support for the region backends.

A 2D OpenFOAM case is a 3D mesh one cell thick whose front and back faces
sit in two parallel planes and form ``empty`` patches. The region boundary
that ``extract.region_boundary`` produces for such a mesh is a flat prism:
two planar caps (the ``empty`` patches) and a lateral band of quads (``inner``,
``outer``, original walls), one quad per in-plane boundary edge.

snappyHexMesh cannot make one-cell-thick cells (its refinement is isotropic),
so the 2D rebuild is done on a slab and extruded back:

1. ``detect_plane``: the two planes, their normal, an in-plane frame
   ``(u, v, n)``; ``None`` when the boundary has no ``empty`` faces.
2. ``make_slab_request``: the same lateral surface but ``SLAB_LAYERS`` background
   cells thick (the "slab"), closed by two caps ``slabLo`` (on the lower plane)
   and ``slabHi``. This is an ordinary 3D region request.
3. After snappyHexMesh: ``extrude_slab`` takes the polygon mesh of the cells
   that touch ``slabLo`` (the lower cap faces) and extrudes it one layer
   to exactly the thickness of the original (planes copied from the original,
   never recomputed), naming the side faces after the lateral patches the cap
   edges lie on and the front/back faces after the original ``empty`` patches.

Why not ``extrudeMesh``? It would do the same, but a pure-Python extrusion gives
the exact planes and the patch names directly, with no round trip of a surface
patch through ``extrudeMesh`` (which would also lose the lateral patch of each
edge for a mesh that is a subset of patches). Orientation convention: the cap
polygons are counter-clockwise seen from ``+n`` and the region is on the left
of every boundary edge.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.spatial import cKDTree

from .contracts import Patch, PolyMeshTopology, RegionRebuildRequest
from .extract import face_geometry

SLAB_LAYERS = 3.0                 # slab thickness in background cells
SLAB_LOW = 'slabLo'
SLAB_HIGH = 'slabHi'
INTERFACE_NAMES = ('inner', 'outer')
SEAM_LOOP = 0.5                   # a closed loop of open seam edges no wider than this fraction of h is one point
SEAM_WALL_GAP = 0.15              # an open cap edge on the domain boundary no longer than this fraction of h is closed (close_cap_seams)
SEAM_MERGE = 0.05                 # seam points closer than this fraction of a cell are one point (close_cap_seams)
JOG_RATIO = 0.4                   # a step of an interface polyline shorter than this fraction of h_min is a jog: merged
SLIVER_RATIO = 0.3                # a triangle is a sliver when its short edge is under this fraction of its other sides
COST_FLOOR = 35.0                 # smoothing counts only the non-orthogonality above this (degrees)
SKEW_ANGLE_SCALE = 20.0           # one unit of skewness weighs as many degrees of non-orthogonality in the smoothing cost
SKEW_COST_FLOOR = 1.5             # ... and only the skewness above this (checkMesh's face skewness)
# a cell whose centroid is closer than this fraction of sqrt(area) to one of its edge lines passes checkMesh on the rebuilt
# mesh but fails "face pyramids" after the morph moves its points a little (t2-wall.L.approach-g0.5 event 1: a reflex
# quad at 0.0019 failed in 3 of 6 steps of the next chunk). Measured on that rebuilt window (6131 cells): the three
# smallest ratios are 0.0019, 0.0143, 0.0147 and the next is 0.124 (a regular quad is 0.5), so any value between the
# two gaps separates the defects from the mesh; 0.1 stays below the 0.124 of the healthy cells.
THIN_KERNEL = 0.1


class TwoDError(ValueError):
    """The boundary or the slab mesh does not have the 2D structure this module needs."""


@dataclass
class Plane2D:
    n: np.ndarray                  # unit normal (positive along the dominant axis)
    u: np.ndarray                  # in-plane axes, (u, v, n) right-handed
    v: np.ndarray
    d_lo: float                    # plane offsets n . x of the front (lower) and back (upper) plane
    d_hi: float
    empty_patches: list = field(default_factory=list)   # indices into boundary.patches
    axis_aligned: bool = True
    inverted_faces: int = 0        # empty faces whose geometric normal points inward: inverted cells of the live mesh

    @property
    def thickness(self) -> float:
        return self.d_hi - self.d_lo

    def local(self, pts):
        """Global points -> (xl, yl, zl) with zl = n . x - d_lo."""
        p = np.asarray(pts, dtype=float).reshape(-1, 3)
        return np.stack([p @ self.u, p @ self.v, p @ self.n - self.d_lo], axis=1)

    def to_global(self, xl, yl, d):
        """In-plane local coordinates and plane offset ``d`` -> global points (exact for axis-aligned planes)."""
        xl = np.asarray(xl, dtype=float)
        yl = np.asarray(yl, dtype=float)
        return (xl[:, None] * self.u[None, :] + yl[:, None] * self.v[None, :]
                + float(d) * self.n[None, :])


def _frame(n: np.ndarray):
    i = int(np.argmax(np.abs(n)))
    if abs(n[i]) >= 1.0 - 1e-12 and np.count_nonzero(np.abs(n) > 1e-12) == 1:
        e = np.zeros((3, 3))
        np.fill_diagonal(e, 1.0)
        return e[(i + 1) % 3].copy(), e[(i + 2) % 3].copy(), e[i].copy(), True
    j = int(np.argmin(np.abs(n)))
    e = np.zeros(3)
    e[j] = 1.0
    u = e - (e @ n) * n
    u /= np.linalg.norm(u)
    return u, np.cross(n, u), n, False


MAX_INVERTED_SHARE = 0.1   # share of the empty faces whose normal may point inward before the faces count as misoriented


def detect_plane(boundary: PolyMeshTopology) -> Optional[Plane2D]:
    """The 2D structure of a region boundary, or None when it has no ``empty`` faces.

    Raises ``TwoDError`` when ``empty`` faces exist but are not two parallel planes,
    or when other faces do not lie between them (the mesh is not one cell thick).

    A cell of the live mesh that the morph has inverted (negative volume: the fine cells ahead of a travelling body
    are squeezed by the blend) has a cap face whose geometric normal points inward although its vertex order, from
    the cell, is outward. Such cells are in the window to be replaced; only the lateral faces of the region boundary
    reach the backend, so up to ``MAX_INVERTED_SHARE`` of the empty faces may be inverted (counted in
    ``Plane2D.inverted_faces``). More than that is a boundary whose faces are really misoriented (an inverted
    window, a flipped patch): the error stands (t=0.3 of the 2D translate: 12 of 1017 cap faces inverted, whole
    run stopped on "empty faces are not oriented outward").
    """
    emp = [i for i, p in enumerate(boundary.patches) if p.type == 'empty' and p.nFaces]
    if not emp:
        return None
    fid = np.concatenate([np.arange(boundary.patches[i].startFace,
                                    boundary.patches[i].startFace + boundary.patches[i].nFaces) for i in emp])
    sf, cf = face_geometry(boundary.points, [boundary.faces[i] for i in fid])
    ar = np.linalg.norm(sf, axis=1)
    if not np.all(ar > 0):
        raise TwoDError('degenerate empty face')
    nf = sf / ar[:, None]
    n = nf[int(np.argmax(ar))].copy()
    if np.any(np.abs(nf @ n) < 1.0 - 1e-6):
        raise TwoDError('empty faces are not parallel to one plane')
    axis = int(np.argmax(np.abs(n)))
    if abs(n[axis]) > 1.0 - 1e-9:
        n = np.zeros(3)
        n[axis] = 1.0
    elif n[axis] < 0:
        n = -n
    u, v, nn, aligned = _frame(n)
    d = cf @ n
    lo, hi = float(d.min()), float(d.max())
    t = hi - lo
    if t <= 0:
        raise TwoDError('empty faces lie in a single plane (no thickness)')
    tol = 1e-6 * t
    on_lo, on_hi = np.abs(d - lo) <= tol, np.abs(d - hi) <= tol
    if not np.all(on_lo | on_hi):
        raise TwoDError('empty faces lie in more than two planes')
    sgn = nf @ n
    wrong = int((sgn[on_lo] > 0).sum() + (sgn[on_hi] < 0).sum())
    if wrong > MAX_INVERTED_SHARE * fid.size:
        raise TwoDError('empty faces are not oriented outward')
    used = np.unique(np.concatenate(boundary.faces)) if boundary.faces else np.zeros(0, dtype=np.int64)
    dp = boundary.points[used] @ n
    if not np.all((np.abs(dp - lo) <= tol) | (np.abs(dp - hi) <= tol)):
        raise TwoDError('boundary points lie off the two empty planes: the region is not one cell thick')
    return Plane2D(n=n, u=u, v=v, d_lo=lo, d_hi=hi, empty_patches=emp, axis_aligned=aligned, inverted_faces=wrong)


def _lower_edges(face, zl, tol):
    """Directed edges between consecutive vertices of ``face`` that lie on the lower plane."""
    f = np.asarray(face, dtype=np.int64)
    low = np.abs(zl[f]) <= tol
    k = f.size
    return [(int(f[i]), int(f[(i + 1) % k])) for i in range(k) if low[i] and low[(i + 1) % k]]


def close_cap_seams(polys, xy, lateral_edges, h, renames=None):
    """Make the lower cap a conforming polygon mesh across a non-conformal seam.

    A grown restitch window holds both sides of an earlier non-conformal interface: its cap faces meet
    along that curve with different points on each side (T-junctions), so the cap is not closed. Every
    directed cap edge whose reverse is neither a cap edge nor a lateral edge is a seam edge. Seam points
    closer than ``1e-3 h`` are merged, then every seam point lying on a seam edge of the other side is
    inserted into it, so both sides carry the same chain of points. The open edges that remain as a closed loop
    no wider than ``SEAM_LOOP h`` (a corner of the seam, see ``_collapse_seam_loops``) are collapsed to one point. ``polys``: point-id lists (in place
    of the faces), ``xy``: in-plane coordinates by point id, ``lateral_edges``: directed lower edges of
    the lateral faces, ``h``: a typical edge length. Returns ``(polys, n_seam_edges)``; raises TwoDError
    when the seam still does not close.
    ``renames`` (a dict, filled in place): the point merges that were made, ``{point id: id it became}``; the caller
    renames the ends of its lateral edges the same way (a corner of the old seam is a point of the cap and of two
    lateral faces)."""
    lat_ids = [(int(a), int(b)) for a, b in lateral_edges]

    def open_edges(ps):
        cap = {(int(f[i]), int(f[(i + 1) % len(f)])) for f in ps for i in range(len(f))}
        lat = {_undirected(a, b) for a, b in lat_ids if a != b}
        return [(a, b) for a, b in cap if (b, a) not in cap and _undirected(a, b) not in lat]

    seam = open_edges(polys)
    if not seam:
        return polys, 0
    pts = sorted({i for e in seam for i in e})
    tree = cKDTree(xy[pts])
    rep = {i: i for i in pts}
    # the two sides of a seam written by an earlier event differ by what its smoothing and jog merges moved (up to a
    # few hundredths of a cell): points that close merge, unless they are two corners of one cell
    cells_of = {}
    for ci, f in enumerate(polys):
        for q in f:
            if int(q) in rep:
                cells_of.setdefault(int(q), set()).add(ci)
    for a, b in sorted(tree.query_pairs(SEAM_MERGE * h)):
        if (xy[pts[a]] - xy[pts[b]]) @ (xy[pts[a]] - xy[pts[b]]) > (1e-3 * h) ** 2 and                 cells_of.get(pts[a], set()) & cells_of.get(pts[b], set()):
            continue
        ra, rb = rep[pts[a]], rep[pts[b]]
        keep = min(ra, rb)
        for k, v in rep.items():
            if v in (ra, rb):
                rep[k] = keep
    polys = [[rep.get(int(i), int(i)) for i in f] for f in polys]
    polys = [[f[i] for i in range(len(f)) if f[i] != f[i - 1]] for f in polys]
    # a merged point carries its lateral edges along: an edge whose end was renamed is the same lateral edge (a cap
    # edge on the domain boundary at the corner of an old window, ladder t2-box translate: the merge renamed one end of
    # the lateral edge and the edge then read as an open seam edge)
    lat_ids = [(rep.get(a, a), rep.get(b, b)) for a, b in lat_ids]
    if renames is not None:
        renames.update({k: v for k, v in rep.items() if k != v})
    seam = open_edges(polys)
    cand = np.array(sorted({i for e in seam for i in e}), dtype=np.int64)
    split = {}
    for a, b in seam:
        pa, pb = xy[a], xy[b]
        d = pb - pa
        L2 = float(d @ d)
        if L2 <= 0:
            continue
        t = (xy[cand] - pa) @ d / L2
        off = np.abs((xy[cand, 0] - pa[0]) * d[1] - (xy[cand, 1] - pa[1]) * d[0]) / np.sqrt(L2)
        on = (t > 1e-6) & (t < 1 - 1e-6) & (off <= 0.05 * np.sqrt(L2)) & (cand != a) & (cand != b)
        if on.any():
            split[(a, b)] = [int(c) for c in cand[on][np.argsort(t[on])]]
    out = []
    for f in polys:
        g = []
        for i in range(len(f)):
            a, b = f[i], f[(i + 1) % len(f)]
            g.append(a)
            g.extend(split.get((a, b), ()))
        out.append(g)
    left = open_edges(out)
    if left:
        out, _ = _collapse_seam_loops(out, xy, left, h, {i for e in lat_ids for i in e})
        left = open_edges(out)
    if left:
        out, lat_ids = _close_wall_gaps(out, xy, left, h, lat_ids, renames)
        left = open_edges(out)
    if left:
        where = '; '.join('(%.4g, %.4g)-(%.4g, %.4g)' % (*xy[a], *xy[b]) for a, b in left[:3])
        raise TwoDError(f'the cap does not close across an earlier non-conformal seam ({len(left)} open edges: {where})')
    return out, len(seam)


def _close_wall_gaps(polys, xy, left, h, lat_ids, renames=None):
    """Close the tiny open cap edges where an old seam meets the domain boundary.

    The face of an earlier non-conformal interface that reaches the outer wall can be a sliver lying along the wall
    (ladder t2-wall.L.approach-g2, event 5: a ``region_outer`` face 0.078 h long, between a lateral edge of the
    fine side and one of the coarse side). The window absorbs the interface faces, so the sliver is a cap edge with no
    lateral face and no partner. When both ends of such an open edge are ends of lateral edges and the edge is
    no longer than ``SEAM_WALL_GAP h``, the two ends are one point: the higher id is renamed onto the lower (recorded
    in ``renames``, which the caller applies to its lateral edges). Returns ``(polys, lat_ids)``."""
    lat_pts = {i for e in lat_ids for i in e}
    rep = {}
    for a, b in left:
        if a in lat_pts and b in lat_pts and float(np.linalg.norm(xy[a] - xy[b])) <= SEAM_WALL_GAP * h:
            ra, rb = rep.get(a, a), rep.get(b, b)
            if ra != rb:
                keep = min(ra, rb)
                for k, v in list(rep.items()):
                    if v in (ra, rb):
                        rep[k] = keep
                rep[a] = rep[b] = keep
                rep[ra] = rep[rb] = keep
    if not rep:
        return polys, lat_ids
    out = []
    for f in polys:
        g = [rep.get(int(i), int(i)) for i in f]
        g = [g[k] for k in range(len(g)) if g[k] != g[k - 1]]
        if len(g) >= 3:
            out.append(g)
    if renames is not None:
        for k, v in rep.items():
            if k != v:
                renames[k] = v
        for k in list(renames):
            renames[k] = rep.get(renames[k], renames[k])
    return out, [(rep.get(a, a), rep.get(b, b)) for a, b in lat_ids]


def _collapse_seam_loops(polys, xy, left, h, lateral_points=frozenset()):
    """Close the tiny loops of open edges that remain at a corner of the seam after the merge and the insertion.

    Where an old seam turns (the corner of a stair), the two sides can end on points a little more than
    ``SEAM_MERGE h`` apart that no edge of the other side takes: the open edges form a closed loop of three or
    four points inside an area far smaller than a cell (B01 event_0030: 3 edges, a triangle of 0.008 h^2 whose
    corners are 0.07 to 0.24 h apart; its sides lie in the coarse cell and in the chamfer of the fine one). The
    points of such a loop are one point: the loop is collapsed onto its lowest id (the coarse side's corner),
    unless two of its points are corners of lateral faces. A loop that is not closed, is not a simple cycle or is
    wider than ``SEAM_LOOP h`` is a real offset and stays open. Returns ``(polys, still_open_edges)``; the caller
    re-derives the open edges."""
    nxt = {a: b for a, b in left}
    if len(nxt) != len(left) or len(set(nxt.values())) != len(left):
        return polys, left
    rep, seen = {}, set()
    for a0 in nxt:
        if a0 in seen:
            continue
        loop, a = [], a0
        while a in nxt and a not in seen:
            seen.add(a)
            loop.append(a)
            a = nxt[a]
        if a != a0 or len(loop) < 3:
            return polys, left
        q = xy[np.asarray(loop)]
        if float(np.max(np.linalg.norm(q[:, None] - q[None], axis=2))) > SEAM_LOOP * h:
            return polys, left
        fixed = [i for i in loop if i in lateral_points]
        if len(fixed) > 1:
            return polys, left
        keep = fixed[0] if fixed else min(loop)
        for i in loop:
            rep[i] = keep
    out = []
    for f in polys:
        g = [rep.get(int(i), int(i)) for i in f]
        g = [g[k] for k in range(len(g)) if g[k] != g[k - 1]]
        if len(g) >= 3:
            out.append(g)
    return out, []


@dataclass
class SlabContext:
    plane: Plane2D
    slab_thickness: float
    lateral_names: list            # request patches that became lateral slab patches
    cap_size: float
    min_edge_ratio: float = 0.15   # cap edges shorter than this fraction of the cell size are collapsed (0 = off)
    collapsed: int = 0
    snap_interfaces: bool = True      # move interface cap points onto the request's polyline (exact stair corners)
    snapped: int = 0
    snap_boundary: bool = True        # ... and the other lateral patches (farfield, walls without layers): on (3dzones: t2-two reaches event 9 with 8 accepted, was 7 with 6; the drifting corner (5, -3) face is gone)
    smooth_nonorth: float = 50.0      # interior cap points are moved to cure faces above this non-orthogonality (0 = off)
    smoothed: int = 0
    merge_nonorth: float = 60.0       # interior edges above this are removed by merging their two cells where that helps
    merged: int = 0                   # pairs of cells re-cut (see reshape_nonorthogonal_cells)
    skew_limit: float = 3.9           # a face above this skewness after smoothing is re-cut (checkMesh limit 4; 0 = off)
    skew_repaired: int = 0
    skew_left: int = 0
    thin_kernel: float = THIN_KERNEL  # cells whose centroid is closer than this x sqrt(area) to an edge line are re-cut (0 = off)
    thin_repaired: int = 0            # such cells re-cut (see repair_thin_kernel_cells)
    thin_left: int = 0                # ... and such cells that no option could cure
    nonorth_before: float = 0.0       # the cap's worst non-orthogonality before and after smoothing (degrees)
    nonorth_after: float = 0.0
    smooth_skew: float = 3.0          # ... and interior points are moved to cure faces above this skewness (0 = off; checkMesh limit 4)
    skew_before: float = 0.0          # the cap's worst face skewness before and after smoothing (checkMesh's measure)
    skew_after: float = 0.0
    layer_specs: Optional[dict] = None   # {wall name: LayerSpec}: prism layers added to the cap (twod_layers.py)
    layer_report: Optional[dict] = None
    layer_reference: Optional[dict] = None   # {wall name: outline segments} the layered walls are measured against


def make_slab_request(request: RegionRebuildRequest, plane: Plane2D, thickness: Optional[float] = None):
    """The 3D slab request equivalent to the 2D ``request`` (see the module docstring).

    Returns ``(slab_request, SlabContext)``. The slab is in the local frame
    ``(u, v, n)`` with the front plane at ``z = 0``; the lateral patches keep their
    names, types and entries; ``slabLo`` / ``slabHi`` are the caps. ``thickness`` is the slab thickness
    (default ``SLAB_LAYERS`` median cell sizes). Raises TwoDError.
    """
    b = request.boundary
    sizes = np.asarray(request.target_cell_size, dtype=float)
    loc = plane.local(b.points)
    tol = 1e-6 * plane.thickness
    emp = set(plane.empty_patches)
    lateral_names, edges, edge_patch, edge_size = [], [], [], []
    for pi, p in enumerate(b.patches):
        if pi in emp or p.nFaces == 0:
            continue
        lateral_names.append(p.name)
        k = len(lateral_names) - 1
        for fi in range(p.startFace, p.startFace + p.nFaces):
            es = _lower_edges(b.faces[fi], loc[:, 2], tol)
            if not es:
                raise TwoDError(f'face {fi} of patch {p.name!r} has no edge on the front plane')
            for e in es:
                edges.append(e)
                edge_patch.append(k)
                edge_size.append(sizes[fi])
    # lower caps (outward = -n) and the points they use
    cap_faces = []
    for pi in plane.empty_patches:
        p = b.patches[pi]
        for fi in range(p.startFace, p.startFace + p.nFaces):
            if abs(float((b.points[b.faces[fi]].mean(axis=0)) @ plane.n) - plane.d_lo) <= tol:
                cap_faces.append(fi)
    h_med = float(np.median(np.asarray(edge_size)))
    # the caps request the interior size (the slab's box region level): the area-weighted median of the region's own
    # cell sizes, the targets of its empty faces. A median over the lateral edges counts edges: once a grown window
    # left the fine inner interface with more edges than the coarse outer one, the whole slab took the inner size
    # (D19: B01 event 52 rebuilt 9061 cells as 109405)
    h_cap = h_med
    if cap_faces:
        cs = sizes[cap_faces]
        ca = np.array([abs(_area(loc[b.faces[fi], :2])) for fi in cap_faces])
        o = np.argsort(cs)
        cum = np.cumsum(ca[o])
        if cum[-1] > 0:
            h_cap = float(cs[o][min(int(np.searchsorted(cum, 0.5 * cum[-1])), cs.size - 1)])
    renames: dict = {}
    cap_polys, _ = close_cap_seams([[int(i) for i in b.faces[fi]] for fi in cap_faces], loc[:, :2], edges, h_med, renames)
    if renames:           # the seam merge renamed corner points: the lateral edges that end on them follow
        kept = [(i, (renames.get(e[0], e[0]), renames.get(e[1], e[1]))) for i, e in enumerate(edges)]
        keep = [i for i, e in kept if e[0] != e[1]]
        edges = [e for i, e in kept if e[0] != e[1]]
        edge_patch = [edge_patch[i] for i in keep]
        edge_size = [edge_size[i] for i in keep]
    low_ids = sorted({int(i) for f in cap_polys for i in f} | {int(i) for e in edges for i in e})
    m = len(low_ids)
    idx = {pid: k for k, pid in enumerate(low_ids)}
    ts = float(thickness) if thickness else SLAB_LAYERS * h_med
    pts = np.vstack([loc[low_ids] * np.array([1.0, 1.0, 0.0]),
                     loc[low_ids] * np.array([1.0, 1.0, 0.0]) + np.array([0.0, 0.0, ts])])
    faces, fsize, patches = [], [], []
    for k, name in enumerate(lateral_names):
        start = len(faces)
        src = next(p for p in b.patches if p.name == name)
        for e, ep, es in zip(edges, edge_patch, edge_size):
            if ep != k:
                continue
            a, c = idx[e[0]], idx[e[1]]
            faces.append(np.array([a, c, c + m, a + m], dtype=np.int64))
            fsize.append(es)
        patches.append(Patch(name=name, type=src.type, startFace=start, nFaces=len(faces) - start,
                             entries=dict(src.entries)))
    start = len(faces)
    for f in cap_polys:
        faces.append(np.array([idx[i] for i in f], dtype=np.int64))
        fsize.append(h_cap)
    patches.append(Patch(SLAB_LOW, 'patch', start, len(faces) - start))
    start = len(faces)
    for f in cap_polys:
        faces.append(np.array([idx[i] + m for i in f][::-1], dtype=np.int64))
        fsize.append(h_cap)
    patches.append(Patch(SLAB_HIGH, 'patch', start, len(faces) - start))
    slab = PolyMeshTopology(points=pts, faces=faces, owner=np.zeros(0, dtype=np.int64),
                            neighbour=np.zeros(0, dtype=np.int64), patches=patches)
    req = RegionRebuildRequest(generator=request.generator, boundary=slab,
                               target_cell_size=np.asarray(fsize, dtype=float),
                               settings=dict(request.settings or {}), workdir=request.workdir,
                               interface_reference=request.interface_reference,
                               interior_centres=(None if request.interior_centres is None
                                                 else plane.local(request.interior_centres)),
                               interior_sizes=request.interior_sizes,
                               interface_extra_levels=request.interface_extra_levels)
    return req, SlabContext(plane=plane, slab_thickness=ts, lateral_names=lateral_names, cap_size=h_med)


# --------------------------------------------------------------------------
# extrusion
# --------------------------------------------------------------------------

def cap_polygons(slab: PolyMeshTopology, tol: float):
    """Polygon mesh of the cap ``slabLo``: ``(points2 (N,2), polys [ids ccw])``."""
    try:
        cap = slab.patch(SLAB_LOW)
    except KeyError:
        raise TwoDError('the slab mesh has no front cap patch')
    if cap.nFaces == 0:
        raise TwoDError('the slab mesh has no faces on the front cap')
    polys = []
    for fi in range(cap.startFace, cap.startFace + cap.nFaces):
        f = np.asarray(slab.faces[fi], dtype=np.int64)
        if np.any(np.abs(slab.points[f, 2]) > tol):
            raise TwoDError('a front-cap face is far from the front plane')
        polys.append(f[::-1].copy())                    # outward of the slab is -z: reverse for CCW from +z
    return polys


def _undirected(a, b):
    return (a, b) if a < b else (b, a)


def _area(p):
    return 0.5 * float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1]))


def collapse_short_edges(polys, xy, edge_patch, h_min, pinned=()):
    """Collapse polygon edges shorter than ``h_min`` (union-find on points, shortest first).

    ``edge_patch`` maps the undirected boundary edges to their patch names. A point on two
    different patches (a corner) or on a ``pinned`` patch (the interfaces, which must reproduce the
    retained side exactly) never moves; a boundary point beats an interior point; two
    points of the same rank merge at their midpoint. A collapse is skipped when it would
    leave a polygon with fewer than three distinct points or a point twice, except for a triangle whose collapsing
    edge is one of its own and whose other two edges are interior: that triangle is a sliver on the boundary and
    is removed (its two neighbours become adjacent across the merged point), which is how a triangular sliver
    cell is ever cleared. Returns ``(polys, xy, edge_patch, number of collapses)`` in the same point numbering
    (collapsed points stay in ``xy`` unused; removed triangles are left out of ``polys``).
    """
    xy = xy.copy()
    n = xy.shape[0]
    rank = np.zeros(n, dtype=np.int64)                 # 0 interior, 1 boundary, 2 corner
    names = {}
    for (a, c), name in edge_patch.items():
        for q in (a, c):
            names.setdefault(q, set()).add(name)
    for q, ns in names.items():
        rank[q] = 2 if (len(ns) > 1 or ns & set(pinned)) else 1
    # an interface point whose boundary edges all lie on ONE pinned patch is not a patch junction: two of them
    # a sliver apart still merge, onto the one where the boundary turns more (a stair corner keeps its place)
    nbrs = {}
    for (a, c) in edge_patch:
        nbrs.setdefault(a, []).append(c)
        nbrs.setdefault(c, []).append(a)
    parent = np.arange(n)

    def turn(q, other):
        """Turning angle of the boundary at ``q`` (radians) between its two boundary neighbours, ``other`` being one."""
        rest = [r for r in nbrs.get(q, []) if r != other]
        if len(nbrs.get(q, [])) != 2 or len(rest) != 1:
            return np.inf
        d1, d2 = xy[q] - xy[rest[0]], xy[other] - xy[q]
        l1, l2 = np.hypot(*d1), np.hypot(*d2)
        if l1 == 0 or l2 == 0:
            return np.inf
        return float(np.arccos(np.clip(d1 @ d2 / (l1 * l2), -1.0, 1.0)))

    def same_patch_pair(a, c):
        return (len(names.get(a, ())) == 1 and names.get(a) == names.get(c) and names[a] <= set(pinned))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    inc = {}
    for ci, f in enumerate(polys):
        for q in f:
            inc.setdefault(int(q), []).append(ci)
    edges = {}
    for f in polys:
        for j in range(f.size):
            a, c = int(f[j]), int(f[(j + 1) % f.size])
            edges[_undirected(a, c)] = float(np.hypot(*(xy[a] - xy[c])))
    done = 0
    dead = set()                                       # triangle slivers removed by a collapse

    def removable_triangle(ci, ra, rc):
        """True when polygon ``ci`` is a triangle on the edge ``ra``-``rc`` whose other two edges are interior."""
        f = [find(int(q)) for q in polys[ci]]
        f = [r for k, r in enumerate(f) if r != f[k - 1]]           # earlier collapses may have shortened it
        if len(f) != 3 or len(set(f)) != 3 or ra not in f or rc not in f:
            return False
        apex = [q for q in f if q not in (ra, rc)][0]
        # a sliver, not a small cell: the edge is a fraction of both other sides (a strip of fine cells next to an
        # interface has triangles whose shortest side is not that short, and removing those cascades)
        ln = float(np.hypot(*(xy[ra] - xy[rc])))
        if ln > SLIVER_RATIO * min(float(np.hypot(*(xy[apex] - xy[ra]))), float(np.hypot(*(xy[apex] - xy[rc])))):
            return False
        for q in (ra, rc):
            e = _undirected(int(q), int(apex))
            if any(find(x) == e[0] and find(y) == e[1] or find(x) == e[1] and find(y) == e[0]
                   for (x, y) in edge_patch):
                return False                           # a boundary edge of the triangle: the cell stays
        return True

    for (a, c), ln in sorted(edges.items(), key=lambda kv: kv[1]):
        if ln >= h_min:
            break
        ra, rc = find(a), find(c)
        if ra == rc:
            continue
        if rank[ra] == 2 and rank[rc] == 2:
            # both fixed: only two points of one interface patch a sliver apart, where one is a straight-through point
            if not (ra == a and rc == c and same_patch_pair(a, c)):
                continue
            ta, tc = turn(a, c), turn(c, a)
            if min(ta, tc) > math.radians(15.0):
                if ln >= JOG_RATIO * h_min:
                    continue
                # a jog (two corners a sliver apart): the polyline moves by half the jog at most, the cell keeps its shape
                keep, drop, pos = ra, rc, 0.5 * (xy[ra] + xy[rc])
            elif abs(ta - tc) < math.radians(1.0):
                keep, drop, pos = ra, rc, 0.5 * (xy[ra] + xy[rc])
            else:
                keep, drop, pos = (ra, rc, xy[ra]) if ta > tc else (rc, ra, xy[rc])
        elif rank[ra] == rank[rc]:
            keep, drop, pos = ra, rc, 0.5 * (xy[ra] + xy[rc])
        elif rank[ra] > rank[rc]:
            keep, drop, pos = ra, rc, xy[ra]
        else:
            keep, drop, pos = rc, ra, xy[rc]
        ok = True
        removed = []
        for ci in set(inc.get(ra, [])) | set(inc.get(rc, [])):
            if ci in dead:
                continue
            ring = [keep if find(int(q)) in (ra, rc) else find(int(q)) for q in polys[ci]]
            ring = [r for k, r in enumerate(ring) if r != ring[k - 1]]
            if len(ring) < 3 and removable_triangle(ci, ra, rc):
                removed.append(ci)
                continue
            if len(ring) < 3 or len(set(ring)) != len(ring):
                ok = False
                break
            old_ring = [find(int(q)) for q in polys[ci]]
            pts_new = np.array([pos if r == keep else xy[r] for r in ring])
            pts_old = xy[old_ring]
            if _area(pts_new) < 0.2 * _area(pts_old):          # folded or nearly flat cell: keep the sliver
                ok = False
                break
            if len(ring) >= 4 and _star_shaped(pts_old) and not _star_shaped(pts_new):
                ok = False                             # a reflex corner (wrongly oriented face pyramid): keep the sliver
                break
        if not ok:
            continue
        parent[drop] = keep
        xy[keep] = pos
        dead.update(removed)
        inc[keep] = [ci for ci in set(inc.get(ra, [])) | set(inc.get(rc, [])) if ci not in dead]
        rank[keep] = max(rank[ra], rank[rc])
        done += 1
    out = []
    for ci, f in enumerate(polys):
        if ci in dead:
            continue
        ring = [find(int(q)) for q in f]
        out.append(np.array([r for k, r in enumerate(ring) if r != ring[k - 1]], dtype=np.int64))
    ep = {}
    for (a, c), name in edge_patch.items():
        ra, rc = find(a), find(c)
        if ra != rc:
            ep[_undirected(ra, rc)] = name
    return out, xy, ep, done


def request_polylines(request: RegionRebuildRequest, plane: Plane2D, names=INTERFACE_NAMES):
    """Directed lower-plane boundary edges of the request's patches ``names``: ``{patch: [(xy_a, xy_c), ...]}``
    in local in-plane coordinates (the region is on the left of ``a -> c``). A patch of the request's
    ``interface_reference`` (the retained side, when the boundary's interface is an earlier rebuild's) wins."""
    tol = 1e-6 * plane.thickness
    out = {}
    for src in (request.boundary, request.interface_reference):
        if src is None:
            continue
        loc = plane.local(src.points)
        for pi, p in enumerate(src.patches):
            if p.name not in names or p.nFaces == 0 or (src is request.boundary and pi in plane.empty_patches):
                continue
            segs = []
            for fi in range(p.startFace, p.startFace + p.nFaces):
                for a, c in _lower_edges(src.faces[fi], loc[:, 2], tol):
                    segs.append((loc[a, :2].copy(), loc[c, :2].copy()))
            if segs:
                out[p.name] = segs
    return out


def snap_interfaces_to_request(xy, polys, edge_patch, polylines, cap_size, corner_deg=10.0, reach=0.5):
    """Move the cap points of the interface patches onto the interface polyline the request describes.

    snappyHexMesh leaves a stepped interface rounded off by a fraction of a cell at its corners. The retained
    side's polyline is known exactly, so (in the plane only): every corner of it (turn above ``corner_deg``)
    takes the nearest free boundary point of that patch within ``reach`` of the adjacent segment length, and every other
    boundary point of the patch moves onto the stretch of polyline between its neighbouring assigned corners (the
    nearest segment when there are none). Points that would move further than ``cap_size`` stay. Returns
    ``(xy, number of points moved)``; the input is not modified.
    """
    xy = xy.copy()
    moved = 0
    # directed boundary edges of the cap: an edge used by one polygon, in that polygon's (counter-clockwise) direction
    seen = {}
    for f in polys:
        for j in range(f.size):
            a, c = int(f[j]), int(f[(j + 1) % f.size])
            seen.setdefault(_undirected(a, c), []).append((a, c))
    for name, segs in polylines.items():
        if not segs:
            continue
        S = np.array([[s[0], s[1]] for s in segs])                       # (n, 2, 2)
        # request vertices in order: follow a -> c chains
        key = lambda p: (round(float(p[0]), 9), round(float(p[1]), 9))
        nxt = {key(s[0]): s[1] for s in segs}
        prv = {key(s[1]): s[0] for s in segs}
        corners = []
        for s in segs:
            v = s[0]
            k = key(v)
            if k not in prv:
                continue
            d_in, d_out = v - prv[k], nxt[k] - v
            li, lo = np.hypot(*d_in), np.hypot(*d_out)
            if li == 0 or lo == 0:
                continue
            turn = np.degrees(np.arccos(np.clip(d_in @ d_out / (li * lo), -1, 1)))
            if turn > corner_deg:
                corners.append((k, v.copy(), reach * min(li, lo)))
        # cap chain of this patch: directed edges of the patch
        cap_next = {}
        for ek, name_e in edge_patch.items():
            if name_e != name:
                continue
            for (a, c) in seen.get(ek, []):
                if len(seen[ek]) == 1:
                    cap_next[a] = c
        pts = sorted(set(cap_next) | set(cap_next.values()))
        junction = {q for ek, nm in edge_patch.items() if nm != name for q in ek}
        pts = [q for q in pts if q not in junction]
        if not pts or not corners:
            continue
        P = xy[pts]
        pairs = sorted((float(np.hypot(*(P[i] - cv))), ci, i) for ci, (_, cv, tol) in enumerate(corners)
                       for i in range(len(pts)) if np.hypot(*(P[i] - cv)) <= tol)
        got, used_pt = {}, set()
        for dist, ci, i in pairs:
            if ci in got or i in used_pt:
                continue
            got[ci] = i
            used_pt.add(i)
        assigned = {pts[i]: corners[ci][0] for ci, i in got.items()}      # cap point -> corner key
        new = {}
        for ci, i in got.items():
            new[pts[i]] = corners[ci][1]
        # other points: walk the chain, between the previous and next assigned corner
        prev_pt = {c: a for a, c in cap_next.items()}
        for q in pts:
            if q in assigned:
                continue
            lo_key = hi_key = None
            a = q
            for _ in range(len(pts)):
                a = prev_pt.get(a)
                if a is None:
                    break
                if a in assigned:
                    lo_key = assigned[a]
                    break
            a = q
            for _ in range(len(pts)):
                a = cap_next.get(a)
                if a is None:
                    break
                if a in assigned:
                    hi_key = assigned[a]
                    break
            path = None
            if lo_key is not None and hi_key is not None:
                path, k = [], lo_key
                for _ in range(len(segs) + 1):
                    if k not in nxt:
                        path = None
                        break
                    path.append((np.array(k), nxt[k]))
                    k = key(nxt[k])
                    if k == hi_key:
                        break
                else:
                    path = None
            use = np.array(path) if path else S
            A, B = use[:, 0], use[:, 1]
            AB = B - A
            t = np.clip(((xy[q] - A) * AB).sum(1) / np.maximum((AB ** 2).sum(1), 1e-300), 0, 1)
            C = A + t[:, None] * AB
            j = int(np.argmin(np.hypot(*(C - xy[q]).T)))
            new[q] = C[j]
        for q, pos in new.items():
            if np.hypot(*(pos - xy[q])) <= cap_size:
                if np.hypot(*(pos - xy[q])) > 0:
                    moved += 1
                xy[q] = pos
    return xy, moved


def _star_shaped(P, margin=1e-3):
    """True when the polygon ``P`` (n, 2, counter-clockwise) is star-shaped about its centroid (``_bad_polygons`` for one)."""
    x, y = P[:, 0], P[:, 1]
    x1, y1 = np.roll(x, -1), np.roll(y, -1)
    cr = x * y1 - x1 * y
    A = 0.5 * cr.sum()
    if A <= 0:
        return False
    g = np.array([((x + x1) * cr).sum(), ((y + y1) * cr).sum()]) / (6 * A)
    ex, ey = x1 - x, y1 - y
    L = np.hypot(ex, ey)
    d = (ex * (g[1] - y) - ey * (g[0] - x)) / np.where(L > 0, L, 1)
    return not np.any(d <= margin * np.sqrt(A))


def _bad_polygons(xy, polys, margin=1e-3):
    """Indices of polygons that are not star-shaped about their centroid (a prism cell with a wrongly oriented face pyramid)."""
    bad = []
    for ci, f in enumerate(polys):
        P = xy[f]
        x, y = P[:, 0], P[:, 1]
        x1, y1 = np.roll(x, -1), np.roll(y, -1)
        cr = x * y1 - x1 * y
        A = 0.5 * cr.sum()
        if A <= 0:
            bad.append(ci)
            continue
        g = np.array([((x + x1) * cr).sum(), ((y + y1) * cr).sum()]) / (6 * A)
        ex, ey = x1 - x, y1 - y
        L = np.hypot(ex, ey)
        d = (ex * (g[1] - y) - ey * (g[0] - x)) / np.where(L > 0, L, 1)       # distance of g to the left of each edge
        if np.any(d <= margin * np.sqrt(A)):
            bad.append(ci)
    return bad


def snap_interfaces_safely(xy, polys, edge_patch, polylines, cap_size):
    """``snap_interfaces_to_request`` with the moves shortened (halved, per polygon) wherever they spoil a cell."""
    new, moved = snap_interfaces_to_request(xy, polys, edge_patch, polylines, cap_size)
    if moved == 0:
        return new, 0
    target = new.copy()
    delta = target - xy
    base = set(_bad_polygons(xy, polys))
    for _ in range(8):
        bad = [c for c in _bad_polygons(new, polys) if c not in base]
        if not bad:
            break
        ids = np.unique(np.concatenate([polys[c] for c in bad]))
        ids = ids[np.hypot(*delta[ids].T) > 0]
        if ids.size == 0:
            break
        delta[ids] *= 0.5
        new = xy + delta
    else:
        if [c for c in _bad_polygons(new, polys) if c not in base]:
            return xy.copy(), 0
    return new, int((np.hypot(*(new - xy).T) > 0).sum())


def _cell_centroids(xy, polys):
    """Area centroids ``(n, 2)`` and areas ``(n,)`` of the polygons (what checkMesh's cell centres are in a prism mesh)."""
    cen = np.zeros((len(polys), 2))
    area = np.zeros(len(polys))
    for i, f in enumerate(polys):
        x, y = xy[f, 0], xy[f, 1]
        x1, y1 = np.roll(x, -1), np.roll(y, -1)
        cr = x * y1 - x1 * y
        a = 0.5 * cr.sum()
        area[i] = a
        cen[i] = (np.array([((x + x1) * cr).sum(), ((y + y1) * cr).sum()]) / (6 * a)) if a != 0 else (x.mean(), y.mean())
    return cen, area


def _edge_angle(xy, cen, a, c, c0, c1):
    """Non-orthogonality (degrees) of the interior edge ``a -> c`` between cells ``c0`` and ``c1`` (checkMesh's measure)."""
    e = xy[c] - xy[a]
    d = cen[c1] - cen[c0]
    ln, ld = math.hypot(e[0], e[1]), math.hypot(d[0], d[1])
    if ln == 0 or ld == 0:
        return 90.0
    # the face normal is perpendicular to the edge: cos = |d . n| / |d| |n| = |d x e| / (|d| |e|)
    return math.degrees(math.acos(min(1.0, abs(d[0] * e[1] - d[1] * e[0]) / (ln * ld))))


def _skew_of(sv, half_edge, d_len, frac):
    """OpenFOAM's normalised skewness ``|sv| / max(frac |d|, extent of the face along sv)`` (``primitiveMeshTools::
    faceSkewness``); in a prism cap the face extent along ``sv`` (which lies along the edge) is half the edge."""
    msv = math.hypot(sv[0], sv[1])
    return msv / max(frac * d_len, half_edge, 1e-300)


def _edge_skew(xy, cen, a, c, c0, c1):
    """checkMesh's skewness of the interior edge ``a -> c`` between cells ``c0`` and ``c1``.

    ``sv = (fc - cc0) - ((S.(fc - cc0)) / (S.d)) d`` is the offset of the face centre from the line between the cell
    centres (``d``); it is divided by the half edge length, but by no less than ``0.2 |d|``.
    """
    fc = 0.5 * (xy[a] + xy[c])
    e = xy[c] - xy[a]
    s = np.array([e[1], -e[0]])
    d = cen[c1] - cen[c0]
    den = float(s @ d)
    ld = math.hypot(d[0], d[1])
    if ld == 0.0:
        return 0.0
    if den == 0.0:
        return 1e6
    cpf = fc - cen[c0]
    sv = cpf - (float(s @ cpf) / den) * d
    return _skew_of(sv, 0.5 * math.hypot(e[0], e[1]), ld, 0.2)


def _boundary_edge_skew(xy, cen, a, c, c0):
    """checkMesh's skewness of the boundary edge ``a -> c`` of cell ``c0``: ``sv`` is the offset of the face centre
    from the normal through the cell centre, ``d`` the normal distance; the floor is ``0.4 |d|``."""
    fc = 0.5 * (xy[a] + xy[c])
    e = xy[c] - xy[a]
    ln = math.hypot(e[0], e[1])
    if ln == 0.0:
        return 0.0
    n = np.array([e[1], -e[0]]) / ln
    cpf = fc - cen[c0]
    d = n * float(n @ cpf)
    ld = math.hypot(d[0], d[1])
    if ld == 0.0:
        return 1e6
    sv = cpf - d
    return _skew_of(sv, 0.5 * ln, ld, 0.4)


def cap_skewness(xy, polys):
    """``(max skewness, per-cell max (n,))`` over every edge of the cap (interior and boundary), checkMesh's measure."""
    cen, _ = _cell_centroids(xy, polys)
    ed = {}
    for ci, f in enumerate(polys):
        for j in range(f.size):
            a, c = int(f[j]), int(f[(j + 1) % f.size])
            ed.setdefault(_undirected(a, c), []).append((ci, a, c))
    worst = np.zeros(len(polys))
    for lst in ed.values():
        if len(lst) == 2:
            (c0, a0, b0), (c1, _, _) = lst
            sk = _edge_skew(xy, cen, a0, b0, c0, c1)
            worst[c0] = max(worst[c0], sk)
            worst[c1] = max(worst[c1], sk)
        elif len(lst) == 1:
            c0, a0, b0 = lst[0]
            worst[c0] = max(worst[c0], _boundary_edge_skew(xy, cen, a0, b0, c0))
    return float(worst.max(initial=0.0)), worst


def cap_nonorthogonality(xy, polys):
    """``(max angle, per-cell max angle (n,))`` of the cap's interior edges."""
    cen, _ = _cell_centroids(xy, polys)
    ed = {}
    for ci, f in enumerate(polys):
        for j in range(f.size):
            a, c = int(f[j]), int(f[(j + 1) % f.size])
            ed.setdefault(_undirected(a, c), []).append((ci, a, c))
    worst = np.zeros(len(polys))
    for lst in ed.values():
        if len(lst) == 2:
            (c0, a0, b0), (c1, _, _) = lst
            ang = _edge_angle(xy, cen, a0, b0, c0, c1)
            worst[c0] = max(worst[c0], ang)
            worst[c1] = max(worst[c1], ang)
    return float(worst.max(initial=0.0)), worst


def smooth_cap(xy, polys, edge_patch, target_deg=50.0, sweeps=30, skew_target=0.0):
    """Move interior cap points to cure cells whose faces are non-orthogonal beyond ``target_deg`` or skewed beyond
    ``skew_target`` (0 = skewness is not looked at).

    snappyHexMesh smooths its own points, but the interface snap and the sliver collapse move cap points afterwards,
    and next to a stepped interface the cells that result can be badly skewed (B01 event 2: 75 degrees next to the
    steps of the retained side; B01 events 27 and 75: one or two faces of skewness 4.3-4.7 against the limit 4 on the
    first attempt). Points on any boundary edge never move. Every sweep takes the interior points of
    the cells over a limit and tries, for each, the average of its neighbours (full, half, quarter step) and eight
    directions at two step lengths (a fraction of the smallest cell around it); the best candidate is kept when every
    cell around the point stays star-shaped with at least 60 % of its starting area, neither the worst angle nor the
    worst skewness around the point rises, and the sum of squared excess over ``COST_FLOOR`` degrees (and
    ``SKEW_COST_FLOOR``, scaled to the same range) drops. Returns ``(xy, number of points moved)``; the input is
    not modified.
    """
    xy = xy.copy()
    fixed = set()
    for a, c in edge_patch:
        fixed.add(int(a))
        fixed.add(int(c))
    nbr, inc = {}, {}
    ed = {}
    for ci, f in enumerate(polys):
        for j in range(f.size):
            a, c = int(f[j]), int(f[(j + 1) % f.size])
            nbr.setdefault(a, set()).add(c)
            nbr.setdefault(c, set()).add(a)
            ed.setdefault(_undirected(a, c), []).append((ci, a, c))
        for q in f:
            inc.setdefault(int(q), []).append(ci)
    cell_edges = [[] for _ in polys]
    cell_bedges = [[] for _ in polys]
    for k, lst in ed.items():
        if len(lst) == 2:
            for ci, _, _ in lst:
                cell_edges[ci].append(k)
        elif len(lst) == 1:
            cell_bedges[lst[0][0]].append(k)
    use_skew = skew_target > 0

    cen, area = _cell_centroids(xy, polys)
    area0 = area.copy()                                            # no cell may shrink below 60 % of its area at the start

    def refresh(cells):
        for ci in cells:
            r = _cell_centroids(xy, [polys[ci]])
            cen[ci], area[ci] = r[0][0], r[1][0]

    def local(cells):
        """``(worst angle, cost, worst skewness)`` over the edges of ``cells``."""
        w, cost, ws = 0.0, 0.0, 0.0
        for k in {k for ci in cells for k in cell_edges[ci]}:
            (c0, a0, b0), (c1, _, _) = ed[k]
            g = _edge_angle(xy, cen, a0, b0, c0, c1)
            w = max(w, g)
            if g > COST_FLOOR:
                cost += (g - COST_FLOOR) ** 2
            if use_skew:
                sk = _edge_skew(xy, cen, a0, b0, c0, c1)
                ws = max(ws, sk)
                if sk > SKEW_COST_FLOOR:
                    cost += (SKEW_ANGLE_SCALE * (sk - SKEW_COST_FLOOR)) ** 2
        if use_skew:
            for k in {k for ci in cells for k in cell_bedges[ci]}:
                (c0, a0, b0), = ed[k]
                sk = _boundary_edge_skew(xy, cen, a0, b0, c0)
                ws = max(ws, sk)
                if sk > SKEW_COST_FLOOR:
                    cost += (SKEW_ANGLE_SCALE * (sk - SKEW_COST_FLOOR)) ** 2
        return w, cost, ws

    moved = set()
    for _ in range(sweeps):
        _, worst = cap_nonorthogonality(xy, polys)
        score = worst / target_deg
        if use_skew:
            score = np.maximum(score, cap_skewness(xy, polys)[1] / skew_target)
        bad = [int(c) for c in np.argsort(-score) if score[c] > 1.0]
        if not bad:
            break
        cands, seen = [], set()
        for ci in bad:
            for q in polys[ci]:
                q = int(q)
                if q not in fixed and q not in seen:
                    seen.add(q)
                    cands.append(q)
        changed = 0
        for q in cands:
            around = inc[q]
            w0, cost0, s0 = local(around)
            if w0 <= target_deg and (not use_skew or s0 <= skew_target):
                continue
            old = xy[q].copy()
            floor = 0.6 * area0[around]
            goal = np.mean([xy[o] for o in nbr[q]], axis=0)
            h = math.sqrt(float(np.min(np.abs(area[around]))))
            trials = [old + s * (goal - old) for s in (1.0, 0.5, 0.25)]
            trials += [old + s * h * np.array([math.cos(t), math.sin(t)])
                       for s in (0.3, 0.15) for t in np.arange(8) * (math.pi / 4)]
            polys_q = [polys[ci] for ci in around]
            best, best_cost = None, cost0 - 1e-9
            for pos in trials:
                xy[q] = pos
                if _bad_polygons(xy, polys_q):
                    continue
                refresh(around)
                if np.all(area[around] >= floor):
                    w1, cost1, s1 = local(around)
                    if w1 <= w0 + 1e-9 and s1 <= s0 + 1e-9 and cost1 < best_cost:
                        best, best_cost = pos.copy(), cost1
            xy[q] = best if best is not None else old
            refresh(around)
            if best is not None:
                changed += 1
                moved.add(q)
        if not changed:
            break
    return xy, len(moved)


def _merge_ring(p0, p1, a, c):
    """Ring of the union of two polygons that share the directed edge ``a -> c`` (in ``p0``; ``c -> a`` in ``p1``)."""
    r0, r1 = [int(q) for q in p0], [int(q) for q in p1]
    i = r0.index(c)
    r0 = r0[i:] + r0[:i]                       # c ... a
    j = r1.index(a)
    r1 = r1[j:] + r1[:j]                       # a ... c
    return np.array(r0 + r1[1:-1], dtype=np.int64)


def _options(p0, p1, c0, c1, a, c):
    """Ways to refill the two cells ``c0`` (``p0``) and ``c1`` (``p1``) that share the edge ``a``-``c``, as lists of
    ``(cell id, ring)`` where id ``None`` is a new cell: the union as one cell; the union cut by another chord into
    two cells; or one of the two cells cut by a chord into two while the other stays (a reflex corner gets a fan)."""
    ring = _merge_ring(p0, p1, a, c)
    out = [[(c0, ring)]]
    n = ring.size
    if len(set(ring.tolist())) == n:
        for i in range(n):
            for j in range(i + 2, n):
                if i == 0 and j == n - 1:
                    continue
                if {int(ring[i]), int(ring[j])} == {a, c}:
                    continue
                out.append([(c0, ring[i:j + 1].copy()), (c1, np.concatenate([ring[j:], ring[:i + 1]]))])
    for cs, ps, co, po in ((c0, p0, c1, p1), (c1, p1, c0, p0)):
        m = ps.size
        for i in range(m):
            for j in range(i + 2, m):
                if i == 0 and j == m - 1:
                    continue
                out.append([(cs, ps[i:j + 1].copy()), (None, np.concatenate([ps[j:], ps[:i + 1]])), (co, po)])
    return out


def reshape_nonorthogonal_cells(xy, polys, limit_deg=60.0, max_vertices=8, max_changes=200, gain_deg=5.0):
    """Re-cut the cells around every interior edge whose non-orthogonality exceeds ``limit_deg``, where that helps.

    A cell all of whose points lie on the stepped interface (a triangle that fills a step) cannot be cured by moving
    points: its centre line runs nearly along the edge it shares with its neighbour, whose far side bulges round a
    reflex corner of the interface (B01 event 2: 84.6 degrees). The pair is refilled (see ``_options``) and the option
    with the lowest worst angle over the new cells' faces is kept when that angle is ``gain_deg`` below the edge's own,
    every new cell is star-shaped with at most ``max_vertices`` points and none has less than a tenth of the pair's
    area. Returns ``(polys, number of changes)``; the input is not modified.
    """
    polys = [np.asarray(p, dtype=np.int64) for p in polys]
    changes = 0
    refused = set()
    while changes < max_changes:
        live = [i for i, p in enumerate(polys) if p.size]
        cen = np.zeros((len(polys) + 1, 2))
        area = np.zeros(len(polys) + 1)
        cc, aa = _cell_centroids(xy, [polys[i] for i in live])
        cen[live], area[live] = cc, aa
        ed = {}
        for ci in live:
            f = polys[ci]
            for j in range(f.size):
                a, c = int(f[j]), int(f[(j + 1) % f.size])
                ed.setdefault(_undirected(a, c), []).append((ci, a, c))
        todo = []
        for k, l in ed.items():
            if len(l) == 2 and k not in refused:
                g = _edge_angle(xy, cen, l[0][1], l[0][2], l[0][0], l[1][0])
                if g > limit_deg:
                    todo.append((g, k))
        if not todo:
            break
        did = False
        for g, k in sorted(todo, reverse=True):
            (c0, a0, b0), (c1, _, _) = ed[k]
            best, best_score = None, g - gain_deg
            tot = area[c0] + area[c1]
            for opt in _options(polys[c0], polys[c1], c0, c1, a0, b0):
                rings = [r for _, r in opt]
                if any(r.size > max_vertices or r.size < 3 or len(set(r.tolist())) != r.size for r in rings)                         or _bad_polygons(xy, rings):
                    continue
                if any(abs(_area(xy[r])) < 0.1 * tot for r in rings):
                    continue
                new_id = len(polys)
                ids = [new_id if cid is None else cid for cid, _ in opt]
                ocen, _ = _cell_centroids(xy, rings)
                cen_all = cen.copy()
                for ci, cn in zip(ids, ocen):
                    cen_all[ci] = cn
                mine = {}
                for ci, r in zip(ids, rings):
                    for q in range(r.size):
                        u, v = int(r[q]), int(r[(q + 1) % r.size])
                        mine.setdefault(_undirected(u, v), []).append((ci, u, v))
                replaced = set(ids)
                score = 0.0
                for ek, ml in mine.items():
                    others = [t_ for t_ in ed.get(ek, []) if t_[0] not in replaced]
                    pair = ml + others
                    if len(pair) == 2:
                        (x0, p_, q_), (x1, _, _) = pair
                        score = max(score, _edge_angle(xy, cen_all, p_, q_, x0, x1))
                if score < best_score:
                    best, best_score = (opt, ids), score
            if best is None:
                refused.add(k)
                continue
            opt, ids = best
            if len(opt) == 1:
                polys[c1] = np.zeros(0, dtype=np.int64)
            for (cid, r), ci in zip(opt, ids):
                if ci == len(polys):
                    polys.append(r)
                else:
                    polys[ci] = r
            changes += 1
            did = True
            break
        if not did:
            break
    return [p for p in polys if p.size], changes


def kernel_margins(xy, polys):
    """``(n,)``: for each polygon the smallest distance of its centroid to the line of an edge, over sqrt(area)
    (negative: the centroid is outside the edge's half plane, the face pyramid is inverted; 0 for a reversed polygon)."""
    out = np.zeros(len(polys))
    for ci, f in enumerate(polys):
        P = xy[f]
        x, y = P[:, 0], P[:, 1]
        x1, y1 = np.roll(x, -1), np.roll(y, -1)
        cr = x * y1 - x1 * y
        A = 0.5 * cr.sum()
        if A <= 0:
            continue
        g = np.array([((x + x1) * cr).sum(), ((y + y1) * cr).sum()]) / (6 * A)
        ex, ey = x1 - x, y1 - y
        L = np.hypot(ex, ey)
        out[ci] = float(np.min((ex * (g[1] - y) - ey * (g[0] - x)) / np.where(L > 0, L, 1))) / math.sqrt(A)
    return out


def repair_thin_kernel_cells(xy, polys, margin=THIN_KERNEL, max_vertices=8, max_changes=100):
    """Re-cut the cells whose centroid is within ``margin`` x sqrt(area) of an edge line (``kernel_margins``).

    Such a cell (a quad with a reflex corner on a stepped interface, a centroid a hair inside) is valid when built and
    inverts its face pyramid as soon as the morph moves its points (``THIN_KERNEL``). Each one is refilled with a
    neighbour across an interior edge exactly as ``reshape_nonorthogonal_cells`` does (``_options``): the option kept has
    every new cell with at most ``max_vertices`` points, a margin of at least ``margin`` and no less than a tenth of the
    pair's area, and the lowest worst non-orthogonality over the new cells' edges. Boundary points never move.
    Returns ``(polys, repaired, left)``; the input is not modified."""
    polys = [np.asarray(p, dtype=np.int64) for p in polys]
    repaired = 0
    refused = set()
    while repaired < max_changes:
        live = [i for i, p in enumerate(polys) if p.size]
        marg = kernel_margins(xy, [polys[i] for i in live])
        thin = [(m_, i) for m_, i in zip(marg, live) if m_ < margin and i not in refused]
        if not thin:
            break
        cen = np.zeros((len(polys), 2))
        area = np.zeros(len(polys))
        cc, aa = _cell_centroids(xy, [polys[i] for i in live])
        cen[live], area[live] = cc, aa
        ed = {}
        for ci in live:
            f = polys[ci]
            for j in range(f.size):
                a, c = int(f[j]), int(f[(j + 1) % f.size])
                ed.setdefault(_undirected(a, c), []).append((ci, a, c))
        _, c0 = min(thin)
        best, best_score = None, float('inf')
        f0 = polys[c0]
        for j in range(f0.size):
            a, c = int(f0[j]), int(f0[(j + 1) % f0.size])
            l = ed[_undirected(a, c)]
            if len(l) != 2:
                continue
            c1 = l[0][0] if l[1][0] == c0 else l[1][0]
            tot = area[c0] + area[c1]
            for opt in _options(polys[c0], polys[c1], c0, c1, a, c):
                rings = [r for _, r in opt]
                if any(r.size > max_vertices or r.size < 3 or len(set(r.tolist())) != r.size for r in rings):
                    continue
                if np.any(kernel_margins(xy, rings) < margin) or any(abs(_area(xy[r])) < 0.1 * tot for r in rings):
                    continue
                ids = [len(polys) if cid is None else cid for cid, _ in opt]
                ocen, _ = _cell_centroids(xy, rings)
                cen_all = np.vstack([cen, np.zeros((1, 2))])
                for ci, cn in zip(ids, ocen):
                    cen_all[ci] = cn
                replaced = set(ids)
                score = 0.0
                mine = {}
                for ci, r in zip(ids, rings):
                    for q in range(r.size):
                        u, v = int(r[q]), int(r[(q + 1) % r.size])
                        mine.setdefault(_undirected(u, v), []).append((ci, u, v))
                for ek, ml in mine.items():
                    pair = ml + [t_ for t_ in ed.get(ek, []) if t_[0] not in replaced]
                    if len(pair) == 2:
                        (x0, p_, q_), (x1, _, _) = pair
                        score = max(score, _edge_angle(xy, cen_all, p_, q_, x0, x1))
                if score < best_score:
                    best, best_score = (opt, ids, c1), score
        if best is None:
            refused.add(c0)
            continue
        opt, ids, c1 = best
        if len(opt) == 1:
            polys[c1] = np.zeros(0, dtype=np.int64)
        for (cid, r), ci in zip(opt, ids):
            if ci == len(polys):
                polys.append(r)
            else:
                polys[ci] = r
        repaired += 1
    out = [p for p in polys if p.size]
    left = int((kernel_margins(xy, out) < margin).sum()) if out else 0
    return out, repaired, left


def repair_skewed_cells(xy, polys, limit, margin=THIN_KERNEL, max_vertices=8, max_changes=50, floor=0.0):
    """Re-cut the cells around every face skewed beyond ``limit`` (checkMesh's measure, ``cap_skewness``) that smoothing
    could not cure (the cell sits on the window's outer interface, whose points never move).

    Each such cell is refilled with a neighbour across an interior edge as ``repair_thin_kernel_cells`` does. The option kept
    brings the worst skewness of the new cells and of the cells next to them under that of the cell it replaces, below
    ``limit`` if any option does, with every new cell within ``max_vertices`` points, a kernel margin of ``margin`` and
    no less than a tenth of the pair's area; the lowest worst skewness wins. A cell no option improves is left.
    Returns ``(polys, repaired, left)`` where ``left`` is the number of cells still above ``limit``; the input is not modified.
    (Ladder t2-wall.L.approach-g0.5 event 10: one boundary face of skewness 4.54 on ``outer``, limit 4, stopped the run.)"""
    polys = [np.asarray(p, dtype=np.int64) for p in polys]
    repaired = 0
    refused = set()
    while repaired < max_changes:
        live = [i for i, p in enumerate(polys) if p.size]
        sub = [polys[i] for i in live]
        _, per = cap_skewness(xy, sub)
        worst = np.zeros(len(polys))
        worst[live] = per
        bad = [(worst[i], i) for i in live if worst[i] > limit and i not in refused]
        if not bad:
            break
        w0, c0 = max(bad)
        cen = np.zeros((len(polys), 2))
        area = np.zeros(len(polys))
        cc, aa = _cell_centroids(xy, sub)
        cen[live], area[live] = cc, aa
        ed = {}
        for ci in live:
            f = polys[ci]
            for j in range(f.size):
                a, c = int(f[j]), int(f[(j + 1) % f.size])
                ed.setdefault(_undirected(a, c), []).append((ci, a, c))
        best, best_score = None, w0 - 1e-6
        f0 = polys[c0]
        for j in range(f0.size):
            a, c = int(f0[j]), int(f0[(j + 1) % f0.size])
            l = ed[_undirected(a, c)]
            if len(l) != 2:
                continue
            c1 = l[0][0] if l[1][0] == c0 else l[1][0]
            tot = area[c0] + area[c1]
            for opt in _options(polys[c0], polys[c1], c0, c1, a, c):
                rings = [r for _, r in opt]
                if any(r.size > max_vertices or r.size < 3 or len(set(r.tolist())) != r.size for r in rings):
                    continue
                if np.any(kernel_margins(xy, rings) < margin) or any(abs(_area(xy[r])) < 0.1 * tot for r in rings):
                    continue
                ids = [len(polys) if cid is None else cid for cid, _ in opt]
                trial = list(polys) + ([None] if len(polys) in ids else [])
                for ci, r in zip(ids, rings):
                    trial[ci] = r
                if len(opt) == 1:
                    trial[c1] = np.zeros(0, dtype=np.int64)
                tl = [i for i, p in enumerate(trial) if p is not None and p.size]
                _, tper = cap_skewness(xy, [trial[i] for i in tl])
                tw = dict(zip(tl, tper))
                near = set(ids)
                for ci, r in zip(ids, rings):
                    for q in range(r.size):
                        for (x_, _, _) in ed.get(_undirected(int(r[q]), int(r[(q + 1) % r.size])), []):
                            near.add(x_)
                near = [x_ for x_ in near if x_ in tw]
                score = max(tw[x_] for x_ in near) if near else float('inf')
                if score < best_score:
                    best, best_score = (opt, ids, c1), score
        if best is None:
            refused.add(c0)
            continue
        opt, ids, c1 = best
        if len(opt) == 1:
            polys[c1] = np.zeros(0, dtype=np.int64)
        for (cid, r), ci in zip(opt, ids):
            if ci == len(polys):
                polys.append(r)
            else:
                polys[ci] = r
        repaired += 1
    out = [p for p in polys if p.size]
    left = int((cap_skewness(xy, out)[1] > limit).sum()) if out else 0
    return out, repaired, left


def extrude_slab(slab: PolyMeshTopology, request: RegionRebuildRequest, ctx: SlabContext) -> PolyMeshTopology:
    """One-cell-thick mesh (global coordinates, exact planes) from the front cap of ``slab``.

    Patches follow ``request.boundary`` (names, types, entries, order); the faces of an
    ``empty`` patch are the cap faces of the cells nearest to the original ``empty`` faces.
    Raises ``TwoDError`` for a cap edge on no patch, a non-manifold cap or a missing patch.
    """
    plane = ctx.plane
    b = request.boundary
    # snappy leaves a few cap points off the plane by up to a fraction of a cell (and the surface is read
    # in single precision): only the in-plane coordinates are used, the planes are copied from the original
    polys = cap_polygons(slab, 0.5 * ctx.cap_size)
    xy = slab.points[:, :2]
    cap_edges = set()
    for f in polys:
        for j in range(f.size):
            cap_edges.add(_undirected(int(f[j]), int(f[(j + 1) % f.size])))

    # lateral boundary: undirected cap edge -> request patch name (edges shared with a lateral boundary face)
    edge_patch = {}
    for p in slab.patches:
        if p.name not in ctx.lateral_names:
            continue
        for fi in range(p.startFace, p.startFace + p.nFaces):
            f = slab.faces[fi]
            for j in range(len(f)):
                key = _undirected(int(f[j]), int(f[(j + 1) % len(f)]))
                if key in cap_edges:
                    edge_patch[key] = p.name

    # compact the cap points
    used = np.unique(np.concatenate(polys))
    pm = np.full(slab.nPoints, -1, dtype=np.int64)
    pm[used] = np.arange(used.size)
    polys = [pm[f] for f in polys]
    xy = xy[used].copy()
    edge_patch_new = {}
    for (a, c), name in edge_patch.items():
        if pm[a] >= 0 and pm[c] >= 0:
            edge_patch_new[_undirected(int(pm[a]), int(pm[c]))] = name
    # the interfaces reproduce the retained side's polyline exactly (snappy rounds stair corners by a fraction of a cell)
    ctx.snapped = 0
    if ctx.snap_interfaces:
        names = INTERFACE_NAMES
        if ctx.snap_boundary:
            # the domain's own boundary patches reproduce the request's polyline too: snappy rounds a convex corner by
            # a fraction of a cell, and the next event takes that rounded boundary as its request (ladder t2-two
            # approach-g2: the corner (5, -3) moved 0.004 per event and event 4 had a 0.011 m boundary face of
            # skewness 6.1 there). A layered wall is measured by twod_layers, not snapped.
            names = INTERFACE_NAMES + tuple(n for n in ctx.lateral_names
                                            if n not in INTERFACE_NAMES and n not in (ctx.layer_specs or {}))
        xy, ctx.snapped = snap_interfaces_safely(xy, polys, edge_patch_new, request_polylines(request, plane, names),
                                                     ctx.cap_size)
    # sliver edges (snapping can leave a boundary edge a few percent of a cell long) are collapsed
    ctx.collapsed = 0
    if ctx.min_edge_ratio > 0:
        polys, xy, edge_patch_new, ctx.collapsed = collapse_short_edges(
            polys, xy, edge_patch_new, ctx.min_edge_ratio * ctx.cap_size, pinned=INTERFACE_NAMES)
        used = np.unique(np.concatenate(polys))
        pm = np.full(xy.shape[0], -1, dtype=np.int64)
        pm[used] = np.arange(used.size)
        polys = [pm[f] for f in polys]
        xy = xy[used]
        edge_patch_new = {_undirected(int(pm[a]), int(pm[c])): n for (a, c), n in edge_patch_new.items()}
    ctx.smoothed = 0
    if ctx.smooth_nonorth > 0:
        ctx.nonorth_before = cap_nonorthogonality(xy, polys)[0]
        ctx.skew_before = cap_skewness(xy, polys)[0]
        xy, ctx.smoothed = smooth_cap(xy, polys, edge_patch_new, target_deg=ctx.smooth_nonorth,
                                      skew_target=ctx.smooth_skew)
        for _ in range(3):
            polys, n = reshape_nonorthogonal_cells(xy, polys, limit_deg=max(ctx.smooth_nonorth, ctx.merge_nonorth))
            ctx.merged += n
            if not n:
                break
            xy, more = smooth_cap(xy, polys, edge_patch_new, target_deg=ctx.smooth_nonorth,
                                  skew_target=ctx.smooth_skew)
            ctx.smoothed += more
        ctx.nonorth_after = cap_nonorthogonality(xy, polys)[0]
        ctx.skew_after = cap_skewness(xy, polys)[0]
    if ctx.thin_kernel > 0:
        polys, ctx.thin_repaired, ctx.thin_left = repair_thin_kernel_cells(xy, polys, ctx.thin_kernel)
        if ctx.thin_repaired and ctx.smooth_nonorth > 0:
            xy, more = smooth_cap(xy, polys, edge_patch_new, target_deg=ctx.smooth_nonorth, skew_target=ctx.smooth_skew)
            ctx.smoothed += more
            ctx.nonorth_after = cap_nonorthogonality(xy, polys)[0]
            ctx.skew_after = cap_skewness(xy, polys)[0]
    if ctx.skew_limit > 0:                                  # a face smoothing could not cure: re-cut around it
        polys, ctx.skew_repaired, ctx.skew_left = repair_skewed_cells(xy, polys, ctx.skew_limit)
        if ctx.skew_repaired:
            if ctx.smooth_nonorth > 0:
                xy, more = smooth_cap(xy, polys, edge_patch_new, target_deg=ctx.smooth_nonorth, skew_target=ctx.smooth_skew)
                ctx.smoothed += more
                ctx.nonorth_after = cap_nonorthogonality(xy, polys)[0]
            ctx.skew_after = cap_skewness(xy, polys)[0]
    ctx.layer_report = {}
    if ctx.layer_specs:                                     # WP2.2: layers on the rebuilt body outline (twod_layers.py)
        from foamflow.services.dynamic_mesh.remesh import twod_layers
        polys, xy, edge_patch_new, ctx.layer_report = twod_layers.add_layers(
            polys, xy, edge_patch_new, ctx.layer_specs, ctx.layer_reference)
    P = xy.shape[0]
    # CCW check and cell/edge table
    area = np.array([0.5 * np.sum(xy[f, 0] * np.roll(xy[f, 1], -1) - np.roll(xy[f, 0], -1) * xy[f, 1])
                     for f in polys])
    if np.any(area <= 0):
        raise TwoDError(f'{int((area <= 0).sum())} front-cap faces have zero or negative in-plane area')
    ed = {}
    for ci, f in enumerate(polys):
        k = f.size
        for j in range(k):
            a, c = int(f[j]), int(f[(j + 1) % k])
            ed.setdefault(_undirected(a, c), []).append((ci, a, c))
    internal, bound = [], {}
    for key, lst in ed.items():
        if len(lst) == 2:
            (c0, a0, b0), (c1, a1, b1) = sorted(lst)
            internal.append((c0, c1, a0, b0))
        elif len(lst) == 1:
            ci, a, c = lst[0]
            name = edge_patch_new.get(key)
            if name is None:
                raise TwoDError('a front-cap boundary edge lies on no region patch')
            bound.setdefault(name, []).append((ci, a, c))
        else:
            raise TwoDError('non-manifold front cap (an edge is shared by more than two faces)')
    # points: lower copies then upper copies, exact planes
    lo = plane.to_global(xy[:, 0], xy[:, 1], plane.d_lo)
    hi = plane.to_global(xy[:, 0], xy[:, 1], plane.d_hi)
    points = np.vstack([lo, hi])

    def side(a, c):                                          # outward from the cell on the left of a->c
        return np.array([a, c, c + P, a + P], dtype=np.int64)

    internal.sort(key=lambda t: (t[0], t[1], t[2]))
    faces = [side(a, c) for (_, _, a, c) in internal]
    owner = [t[0] for t in internal]
    neighbour = np.array([t[1] for t in internal], dtype=np.int64)

    # front/back patch of each cell: nearest original empty face on the same plane
    cen = np.array([xy[f].mean(axis=0) for f in polys])
    loc = plane.local(b.points)
    tolp = 1e-6 * plane.thickness
    near = {}
    for plane_name, zsel in (('lo', 0.0), ('hi', plane.thickness)):
        cs, ps = [], []
        for pi in plane.empty_patches:
            p = b.patches[pi]
            for fi in range(p.startFace, p.startFace + p.nFaces):
                z = loc[b.faces[fi], 2]
                if np.all(np.abs(z - zsel) <= tolp):
                    cs.append(loc[b.faces[fi], :2].mean(axis=0))
                    ps.append(pi)
        if not cs:
            raise TwoDError(f'no original empty face on the {plane_name} plane')
        _, k = cKDTree(np.array(cs)).query(cen)
        near[plane_name] = np.asarray(ps)[k]

    patches = []
    for pi, p in enumerate(b.patches):
        if p.nFaces == 0:
            continue
        start = len(faces)
        if pi in plane.empty_patches:
            for ci in np.nonzero(near['lo'] == pi)[0]:
                faces.append(polys[ci][::-1].copy())
                owner.append(int(ci))
            for ci in np.nonzero(near['hi'] == pi)[0]:
                faces.append(polys[ci] + P)
                owner.append(int(ci))
        else:
            for ci, a, c in sorted(bound.get(p.name, []), key=lambda t: (t[0], t[1])):
                faces.append(side(a, c))
                owner.append(int(ci))
        n = len(faces) - start
        if n == 0:
            raise TwoDError(f'patch {p.name!r} has no faces in the rebuilt region')
        patches.append(Patch(name=p.name, type=p.type, startFace=start, nFaces=n, entries=dict(p.entries)))
    missing = set(bound) - {p.name for p in patches}
    if missing:
        raise TwoDError('cap edges on patches that are not in the request: ' + ', '.join(sorted(missing)))
    return PolyMeshTopology(points=points, faces=faces, owner=np.asarray(owner, dtype=np.int64),
                            neighbour=neighbour, patches=patches)


def planarity_report(mesh: PolyMeshTopology, plane: Plane2D) -> dict:
    """Plane and thickness facts of a 2D mesh, for tests and the log."""
    d = mesh.points @ plane.n
    lo = d[np.abs(d - plane.d_lo) <= 1e-6 * plane.thickness]
    hi = d[np.abs(d - plane.d_hi) <= 1e-6 * plane.thickness]
    return {'points': int(mesh.nPoints), 'off_plane': int(mesh.nPoints - lo.size - hi.size),
            'front_max_err': float(np.abs(lo - plane.d_lo).max(initial=0.0)),
            'back_max_err': float(np.abs(hi - plane.d_hi).max(initial=0.0))}
