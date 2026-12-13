"""Region extraction for moving-body local remeshing (pure numpy).

Splits a polyMesh into the part that stays (retained) and the window of cells
that is rebuilt, and produces the closed surface the backend must mesh.

What OpenFOAM's ``subsetMesh`` does not do, and this module does
------------------------------------------------------------------
``subsetMesh`` puts every newly exposed face into one anonymous patch and
loses the type and entries of the original patches. Here the retained mesh
keeps every original patch (name, type, entries, in the original order, even
when it ends up with zero faces) and the faces between replaced and retained
cells become two new plain patches:

* ``nonConformal_inner``: cut faces whose retained cell is on the protected
  zone (body) side;
* ``nonConformal_outer``: cut faces whose retained cell is on the outer side.

Conventions
-----------
* ``retained_cell_map[new] = old`` and ``retained_point_map[new] = old``
  (new -> old). Cells keep their relative order, so the map is increasing.
* Faces of the retained mesh are in OpenFOAM order: internal faces sorted by
  owner then neighbour (upper-triangular), then boundary faces grouped by
  patch (original patches in the original order, then the two new patches),
  inside a patch ordered by owner.
* Which side of the cut is "inner" is decided from ``protected_cells`` when
  given, else from the mesh's ``protected_*`` cell zones, else by connectivity:
  retained cells form connected components; the largest is the outer side and
  every other component is a protected zone (the buffer encloses it).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .contracts import Patch, PolyMeshTopology, ZoneSet

INNER_PATCH = 'nonConformal_inner'
OUTER_PATCH = 'nonConformal_outer'
REGION_INNER = 'inner'
REGION_OUTER = 'outer'


# --------------------------------------------------------------------------
# Geometry helpers (shared with assemble.py)
# --------------------------------------------------------------------------

_GROUPS: list = []        # [(faces list, length, groups)], most recent last; the face list is held so its id stays valid


def _face_groups(faces) -> list:
    """``[(face ids, (m, k) point ids)]`` per face size. Building the point-id arrays walks every face in Python, and
    an event asks for the geometry of the same mesh a dozen times, so the last few face lists keep their groups."""
    n = len(faces)
    for f, ln, g in _GROUPS:
        if f is faces and ln == n:
            return g
    sizes = np.fromiter((len(f) for f in faces), dtype=np.int64, count=n)
    groups = []
    for k in np.unique(sizes):
        sel = np.nonzero(sizes == k)[0]
        groups.append((sel, np.stack([np.asarray(faces[i], dtype=np.int64) for i in sel])))
    if n > 2000:                       # small lists are cheap to redo and are often temporary slices
        _GROUPS.append((faces, n, groups))
        del _GROUPS[:-3]
    return groups


def face_geometry(points, faces):
    """Area vectors (n,3) and area-weighted centres (n,3) of polygon faces."""
    n = len(faces)
    sf = np.zeros((n, 3))
    cf = np.zeros((n, 3))
    if n == 0:
        return sf, cf
    for sel, idx in _face_groups(faces):
        p = points[idx]                                   # (m,k,3)
        c0 = p.mean(axis=1)
        p2 = np.roll(p, -1, axis=1)
        av = 0.5 * np.cross(p2 - p, c0[:, None, :] - p)   # (m,k,3)
        w = np.linalg.norm(av, axis=2)                    # (m,k)
        tc = (p + p2 + c0[:, None, :]) / 3.0
        s = av.sum(axis=1)
        ws = w.sum(axis=1)
        ctr = np.where(ws[:, None] > 0, (w[:, :, None] * tc).sum(axis=1) / np.where(ws > 0, ws, 1)[:, None], c0)
        sf[sel] = s
        cf[sel] = ctr
    return sf, cf


def cell_volumes(mesh: PolyMeshTopology) -> np.ndarray:
    """Cell volumes by the pyramid decomposition about estimated cell centres."""
    nC = mesh.nCells
    sf, cf = face_geometry(mesh.points, mesh.faces)
    nInt = mesh.nInternalFaces
    own = mesh.owner
    nei = mesh.neighbour
    cnt = np.bincount(own, minlength=nC) + np.bincount(nei, minlength=nC)
    cc = np.zeros((nC, 3))
    for d in range(3):
        cc[:, d] = np.bincount(own, weights=cf[:, d], minlength=nC) + \
            np.bincount(nei, weights=cf[:nInt, d], minlength=nC)
    cc /= np.maximum(cnt, 1)[:, None]
    po = np.einsum('ij,ij->i', sf, cf - cc[own]) / 3.0
    vol = np.bincount(own, weights=po, minlength=nC)
    if nInt:
        pn = np.einsum('ij,ij->i', sf[:nInt], cf[:nInt] - cc[nei]) / 3.0
        vol -= np.bincount(nei, weights=pn, minlength=nC)
    return vol


def compact_points(mesh: PolyMeshTopology) -> PolyMeshTopology:
    """Copy of ``mesh`` without points no face uses (point ids renumbered in order)."""
    used = np.unique(np.concatenate(mesh.faces)) if mesh.faces else np.zeros(0, dtype=np.int64)
    pm = np.full(mesh.nPoints, -1, dtype=np.int64)
    pm[used] = np.arange(used.size)
    pz = {}
    for k, v in mesh.pointZones.items():
        v = pm[np.asarray(v, dtype=np.int64)]
        pz[k] = v[v >= 0]
    return PolyMeshTopology(points=mesh.points[used].copy(), faces=[pm[f] for f in mesh.faces],
                            owner=mesh.owner, neighbour=mesh.neighbour, patches=mesh.patches,
                            cellZones=mesh.cellZones, faceZones=mesh.faceZones, pointZones=pz)


def _reversed(face):
    return np.ascontiguousarray(np.asarray(face, dtype=np.int64)[::-1])


# --------------------------------------------------------------------------
# Window selection
# --------------------------------------------------------------------------

def select_window(mesh: PolyMeshTopology, zones: ZoneSet, extra_cells=None) -> np.ndarray:
    """Cell ids to replace: the buffer plus optional extra cells (sorted, unique).

    Protected cells are never replaceable: extra cells that fall in a
    protected zone raise ValueError, as do ids outside the mesh.
    """
    cells = np.asarray(zones.buffer, dtype=np.int64).ravel()
    if extra_cells is not None:
        extra = np.asarray(extra_cells, dtype=np.int64).ravel()
        if extra.size:
            if extra.min() < 0 or extra.max() >= mesh.nCells:
                raise ValueError('extra_cells contains ids outside the mesh')
            prot = [np.asarray(v, dtype=np.int64) for v in zones.protected.values()]
            if prot:
                clash = np.intersect1d(extra, np.concatenate(prot))
                if clash.size:
                    raise ValueError(f'{clash.size} extra cell(s) lie in a protected zone')
            cells = np.concatenate([cells, extra])
    return np.unique(cells)


# --------------------------------------------------------------------------
# Inner / outer classification
# --------------------------------------------------------------------------

def _replace_mask(mesh, replace_cells):
    rep = np.zeros(mesh.nCells, dtype=bool)
    rc = np.asarray(replace_cells, dtype=np.int64).ravel()
    if rc.size:
        if rc.min() < 0 or rc.max() >= mesh.nCells:
            raise ValueError('replace_cells contains ids outside the mesh')
        rep[rc] = True
    return rep


def _protected_mask(mesh, rep, protected_cells):
    nC = mesh.nCells
    if protected_cells is not None:
        pm = np.zeros(nC, dtype=bool)
        pm[np.asarray(protected_cells, dtype=np.int64).ravel()] = True
        return pm & ~rep
    zoned = [np.asarray(v, dtype=np.int64) for k, v in mesh.cellZones.items() if k.startswith('protected_')]
    if zoned:
        pm = np.zeros(nC, dtype=bool)
        pm[np.concatenate(zoned)] = True
        return pm & ~rep
    # connectivity inference
    nInt = mesh.nInternalFaces
    a, b = mesh.owner[:nInt], mesh.neighbour
    ok = ~rep[a] & ~rep[b]
    g = coo_matrix((np.ones(int(ok.sum())), (a[ok], b[ok])), shape=(nC, nC))
    _, lab = connected_components(g, directed=False)
    ret = ~rep
    if not ret.any():
        return np.zeros(nC, dtype=bool)
    sizes = np.bincount(lab[ret], minlength=lab.max() + 1)
    outer_label = int(np.argmax(sizes))
    return ret & (lab != outer_label)


# --------------------------------------------------------------------------
# split_mesh
# --------------------------------------------------------------------------

@dataclass
class CutSurface:
    """The faces between replaced and retained cells, seen from the retained mesh."""
    old_faces: np.ndarray      # face ids in the original mesh
    new_faces: np.ndarray      # face ids in the retained mesh (boundary faces)
    inner: np.ndarray          # bool: True = protected side (nonConformal_inner)


def split_mesh(mesh: PolyMeshTopology, replace_cells, protected_cells=None):
    """Split ``mesh`` into the retained part and the cut.

    Returns ``(retained, retained_cell_map, retained_point_map, cut_surface)``.
    """
    nC = mesh.nCells
    nInt = mesh.nInternalFaces
    rep = _replace_mask(mesh, replace_cells)
    prot = _protected_mask(mesh, rep, protected_cells)
    own, nei = mesh.owner, mesh.neighbour

    cell_old = np.nonzero(~rep)[0].astype(np.int64)
    cell_new = np.full(nC, -1, dtype=np.int64)
    cell_new[cell_old] = np.arange(cell_old.size)

    # internal faces kept
    oi, ni = own[:nInt], nei
    keep = ~rep[oi] & ~rep[ni]
    ids = np.nonzero(keep)[0]
    o_n = cell_new[oi[ids]]
    n_n = cell_new[ni[ids]]
    swap = o_n > n_n
    o2 = np.where(swap, n_n, o_n)
    n2 = np.where(swap, o_n, n_n)
    order = np.lexsort((n2, o2))
    int_old = ids[order]
    int_flip = swap[order]
    int_own, int_nei = o2[order], n2[order]

    # cut faces
    cutm = rep[oi] != rep[ni]
    cut_ids = np.nonzero(cutm)[0]
    ret_cell = np.where(rep[oi[cut_ids]], ni[cut_ids], oi[cut_ids])
    cut_flip = ret_cell != oi[cut_ids]            # retained cell is the neighbour -> reverse
    cut_inner = prot[ret_cell]

    new_old, new_flip, new_own, patches = [], [], [], []
    cursor = int_old.size

    for p in mesh.patches:
        fid = np.arange(p.startFace, p.startFace + p.nFaces, dtype=np.int64)
        fid = fid[~rep[own[fid]]]
        new_old.append(fid)
        new_flip.append(np.zeros(fid.size, dtype=bool))
        new_own.append(cell_new[own[fid]])
        patches.append(Patch(name=p.name, type=p.type, startFace=cursor, nFaces=int(fid.size),
                             entries=dict(p.entries)))
        cursor += fid.size

    cut_new_faces = np.empty(cut_ids.size, dtype=np.int64)
    for name, sel in ((INNER_PATCH, cut_inner), (OUTER_PATCH, ~cut_inner)):
        idx = np.nonzero(sel)[0]
        idx = idx[np.lexsort((cut_ids[idx], cell_new[ret_cell[idx]]))]
        new_old.append(cut_ids[idx])
        new_flip.append(cut_flip[idx])
        new_own.append(cell_new[ret_cell[idx]])
        cut_new_faces[idx] = cursor + np.arange(idx.size)
        patches.append(Patch(name=name, type='patch', startFace=cursor, nFaces=int(idx.size)))
        cursor += idx.size

    face_old = np.concatenate([int_old] + new_old).astype(np.int64)
    face_flip = np.concatenate([int_flip] + new_flip)
    owner_new = np.concatenate([int_own] + new_own).astype(np.int64)

    faces_old = [mesh.faces[i] for i in face_old]
    faces_raw = [_reversed(f) if fl else np.asarray(f, dtype=np.int64) for f, fl in zip(faces_old, face_flip)]

    if faces_raw:
        used = np.unique(np.concatenate(faces_raw))
    else:
        used = np.zeros(0, dtype=np.int64)
    pmap_old_new = np.full(mesh.nPoints, -1, dtype=np.int64)
    pmap_old_new[used] = np.arange(used.size)
    faces_new = [pmap_old_new[f] for f in faces_raw]

    # zones
    face_old_new = np.full(mesh.nFaces, -1, dtype=np.int64)
    face_old_new[face_old] = np.arange(face_old.size)
    cellZones = {}
    for k, v in mesh.cellZones.items():
        v = np.asarray(v, dtype=np.int64)
        v = cell_new[v]
        cellZones[k] = np.sort(v[v >= 0])
    faceZones = {}
    for k, (fz, fl) in mesh.faceZones.items():
        fz = np.asarray(fz, dtype=np.int64)
        fl = np.asarray(fl, dtype=bool)
        nf = face_old_new[fz]
        m = nf >= 0
        faceZones[k] = (nf[m], fl[m] ^ face_flip[nf[m]])
    pointZones = {}
    for k, v in mesh.pointZones.items():
        v = pmap_old_new[np.asarray(v, dtype=np.int64)]
        pointZones[k] = np.sort(v[v >= 0])

    retained = PolyMeshTopology(
        points=mesh.points[used].copy(), faces=faces_new, owner=owner_new,
        neighbour=int_nei.astype(np.int64), patches=patches,
        cellZones=cellZones, faceZones=faceZones, pointZones=pointZones)
    cut = CutSurface(old_faces=cut_ids.astype(np.int64), new_faces=cut_new_faces, inner=cut_inner)
    return retained, cell_old, used.astype(np.int64), cut


# --------------------------------------------------------------------------
# region_boundary
# --------------------------------------------------------------------------

def window_swallows_outer(mesh: PolyMeshTopology, inwin: np.ndarray) -> bool:
    """True when a window that is not the earlier region holds retained cells of the old outer interface although
    no internal face separates it from the retained mesh: the window reached every retained cell but the protected
    zones (a body near the outlet with a grown window, ladder t3-box.*.exit), so the old interface's two sides are
    both inside it and the new window has no outer interface at all (only the inner one and the domain boundary)."""
    p = next((q for q in mesh.patches if q.name == OUTER_PATCH and q.nFaces), None)
    if p is None:
        return False
    return bool(inwin[mesh.owner[p.startFace:p.startFace + p.nFaces]].any())


def outerless_background(boundary: PolyMeshTopology, sizes: np.ndarray) -> Optional[float]:
    """Background cell size for a window with no outer interface (``window_swallows_outer``), else None.

    ``backends.default_background`` reads its background off the ``inner`` / ``outer`` faces only; with the outer
    interface gone that is the fine body-side interface alone and the whole window box was built at its size
    (t3-box.plain.exit event 6: 73 330 cells for a window of 10 414). The coarse end of the domain boundary faces
    (area-weighted 95th percentile of their target sizes, as ``default_background`` reads a graded interface) stands
    in for the outer interface."""
    if any(p.name == REGION_OUTER and p.nFaces for p in boundary.patches):
        return None
    ids = [np.arange(p.startFace, p.startFace + p.nFaces) for p in boundary.patches
           if p.nFaces and p.name not in (REGION_INNER, REGION_OUTER)]
    if not ids:
        return None
    sel = np.concatenate(ids)
    sf, _ = face_geometry(boundary.points, [boundary.faces[i] for i in sel])
    area = np.linalg.norm(sf, axis=1)
    h = np.asarray(sizes, dtype=float)[sel]
    if not (area > 0).all() or not (h > 0).all():
        return None
    order = np.argsort(h)
    cum = np.cumsum(area[order])
    k = int(np.searchsorted(cum, 0.95 * cum[-1]))
    return float(h[order][min(k, h.size - 1)])


def region_boundary_faces(mesh: PolyMeshTopology, replace_cells, protected_cells=None, drop_patches=()):
    """Faces bounding the replaced cells, grouped as region_boundary orders them.

    Returns a list of ``(patch_name, patch_type, entries, face_ids, flip)``:
    ``inner`` and ``outer`` (cut faces by what lies beyond), then the original
    patches that have faces owned by replaced cells. ``flip`` marks faces that
    must be reversed to point out of the region. Faces of the patches named in
    ``drop_patches`` are left out (a grown restitch window swallows both sides
    of the old non-conformal interface; see ``steps._split_restitch``).
    """
    nInt = mesh.nInternalFaces
    rep = _replace_mask(mesh, replace_cells)
    prot = _protected_mask(mesh, rep, protected_cells)
    own, nei = mesh.owner, mesh.neighbour
    oi = own[:nInt]
    cut_ids = np.nonzero(rep[oi] != rep[nei])[0]
    ret_cell = np.where(rep[oi[cut_ids]], nei[cut_ids], oi[cut_ids])
    flip = ~rep[oi[cut_ids]]                      # replaced cell is the neighbour -> reverse
    inner = prot[ret_cell]
    out = []
    for name, sel in ((REGION_INNER, inner), (REGION_OUTER, ~inner)):
        idx = np.nonzero(sel)[0]
        if idx.size:
            out.append((name, 'patch', {}, cut_ids[idx], flip[idx]))
    for p in mesh.patches:
        if p.name in drop_patches:
            continue
        fid = np.arange(p.startFace, p.startFace + p.nFaces, dtype=np.int64)
        fid = fid[rep[own[fid]]]
        if fid.size:
            out.append((p.name, p.type, dict(p.entries), fid, np.zeros(fid.size, dtype=bool)))
    return out


def _close_boundary_seams(boundary: PolyMeshTopology, tol_rel: float, off_rel: float) -> PolyMeshTopology:
    """Close the T-junction seams of a region boundary surface (3D analogue of ``twod.close_cap_seams``).

    A grown restitch window holds both sides of an earlier non-conformal interface. Where that interface met an
    open domain boundary (inlet, outlet) the boundary faces of the old region and the retained boundary faces
    meet along the interface's curve with different points on each side, so the surface is not closed. Every
    directed edge whose reverse is not a face edge is a seam edge. Seam points closer than ``tol_rel`` of a
    typical seam edge are merged, then every seam point lying within ``off_rel`` of a seam edge's length from the
    edge (and inside it) is inserted into that edge, so both sides carry the same chain of points. Faces keep
    their count and order (``target_cell_size`` still aligns); unused points are dropped. A boundary that is
    already closed, or that has ``empty``/``wedge`` faces (2D: ``twod`` closes its caps), is returned as is.
    Edges that still do not close are left to ``open_edge_count`` in the backend."""
    from scipy.spatial import cKDTree
    if any(p.nFaces and p.type in ('empty', 'wedge') for p in boundary.patches):
        return boundary

    def seam_edges(fs):
        de = {(int(f[i]), int(f[(i + 1) % len(f)])) for f in fs for i in range(len(f))}
        return [(a, b) for a, b in de if (b, a) not in de]

    faces = [np.asarray(f, dtype=np.int64) for f in boundary.faces]
    seam = seam_edges(faces)
    if not seam:
        return boundary
    P = boundary.points
    h = float(np.median([np.linalg.norm(P[b] - P[a]) for a, b in seam]))
    pts = sorted({i for e in seam for i in e})
    tree = cKDTree(P[pts])
    rep = {i: i for i in pts}
    for a, b in sorted(tree.query_pairs(tol_rel * h)):
        ra, rb = rep[pts[a]], rep[pts[b]]
        keep = min(ra, rb)
        for k, v in rep.items():
            if v in (ra, rb):
                rep[k] = keep
    if any(k != v for k, v in rep.items()):
        faces = [np.array([rep.get(int(i), int(i)) for i in f], dtype=np.int64) for f in faces]
        faces = [np.array([x for i, x in enumerate(f) if x != f[i - 1]], dtype=np.int64) for f in faces]
        seam = seam_edges(faces)
    cand = np.array(sorted({i for e in seam for i in e}), dtype=np.int64)
    split = {}
    if cand.size:
        ctree = cKDTree(P[cand])
        for a, b in seam:
            d = P[b] - P[a]
            L2 = float(d @ d)
            if L2 <= 0:
                continue
            L = np.sqrt(L2)
            near = np.asarray(ctree.query_ball_point(0.5 * (P[a] + P[b]), 0.5 * L + off_rel * L), dtype=np.int64)
            if near.size == 0:
                continue
            c = cand[near]
            c = c[(c != a) & (c != b)]
            if c.size == 0:
                continue
            t = (P[c] - P[a]) @ d / L2
            off = np.linalg.norm(P[c] - (P[a] + t[:, None] * d), axis=1)
            on = (t > 1e-6) & (t < 1 - 1e-6) & (off <= off_rel * L)
            if on.any():
                split[(a, b)] = [int(x) for x in c[on][np.argsort(t[on])]]
    out = []
    for f in faces:
        g = []
        for i in range(len(f)):
            a, b = int(f[i]), int(f[(i + 1) % len(f)])
            g.append(a)
            g.extend(split.get((a, b), ()))
        out.append(np.asarray(g, dtype=np.int64))
    nb = PolyMeshTopology(points=P, faces=out, owner=boundary.owner, neighbour=boundary.neighbour,
                          patches=boundary.patches)
    return compact_points(nb)


# Seam points closer than ``tol_rel`` x a typical seam edge are merged first. A window grown over an earlier snappy window
# meets the retained mesh in points that sit off the old interface, so a seam can be a small triangular hole, not a
# T-junction (t3-box.L translate event 3: three edges of 0.0138, 0.119 and 0.120 on the x = -3 wall, no reverse
# edges, and the backend refused "not a closed oriented surface"). Collapsing the short edge (12 % of a typical one)
# closes it; widening the insertion tolerance instead cross-inserts the three points and makes it worse. The merge
# tolerance therefore widens in steps while seams remain. A hole whose edges are all longer than the widest step stays
# open and is still refused (tests/test_remesh_skew3d.py).
SEAM_TOL_STEPS = (0.05, 0.15)


def _seam_count(boundary: PolyMeshTopology) -> int:
    de = {(int(f[i]), int(f[(i + 1) % len(f)])) for f in boundary.faces for i in range(len(f))}
    return sum(1 for a, b in de if (b, a) not in de)


def close_boundary_seams(boundary: PolyMeshTopology, tol_rel: float = 1e-3, off_rel: float = 0.05) -> PolyMeshTopology:
    """``_close_boundary_seams`` with the merge tolerance widened (``SEAM_TOL_STEPS``) until no seam edge is left;
    the narrowest tolerance that closes the surface wins, else the result with the fewest seam edges. See
    ``_close_boundary_seams`` for what a seam is and how it is closed."""
    best = _close_boundary_seams(boundary, tol_rel, off_rel)
    best_n = _seam_count(best)
    for wider in SEAM_TOL_STEPS:
        if best_n == 0:
            break
        if wider <= tol_rel:
            continue
        cand = _close_boundary_seams(boundary, wider, off_rel)
        n = _seam_count(cand)
        if n < best_n:
            best, best_n = cand, n
    return best


def region_boundary(mesh: PolyMeshTopology, replace_cells, protected_cells=None, drop_patches=(),
                    close_seams=False) -> PolyMeshTopology:
    """Closed outward-oriented surface bounding the replaced cells.

    Surface-only topology (``owner``/``neighbour`` empty). Patches: ``inner``
    (protected side), ``outer`` (retained outer side), then the original
    patches that touch the region, under their original names, types and
    entries. Empty patches are kept (they carry the planes of a 2D case; see twod.py). Face order is the concatenation of
    ``region_boundary_faces`` groups, so ``target_cell_size`` aligns with it.
    ``close_seams`` closes the T-junction seams a grown restitch window leaves on open domain boundaries
    (``close_boundary_seams``); the faces keep their order.
    """
    groups = region_boundary_faces(mesh, replace_cells, protected_cells, drop_patches)
    faces_raw, patches = [], []
    for name, typ, entries, fid, fl in groups:
        patches.append(Patch(name=name, type=typ, startFace=len(faces_raw), nFaces=int(fid.size), entries=entries))
        for i, f in zip(fid, fl):
            faces_raw.append(_reversed(mesh.faces[i]) if f else np.asarray(mesh.faces[i], dtype=np.int64))
    if faces_raw:
        used = np.unique(np.concatenate(faces_raw))
    else:
        used = np.zeros(0, dtype=np.int64)
    pm = np.full(mesh.nPoints, -1, dtype=np.int64)
    pm[used] = np.arange(used.size)
    out = PolyMeshTopology(points=mesh.points[used].copy(), faces=[pm[f] for f in faces_raw],
                           owner=np.zeros(0, dtype=np.int64), neighbour=np.zeros(0, dtype=np.int64),
                           patches=patches)
    if not close_seams:
        return out
    return fill_seam_holes(close_boundary_seams(out))


def fill_seam_holes(boundary: PolyMeshTopology) -> PolyMeshTopology:
    """Close the holes that seam closure leaves: each closed loop of seam edges becomes one polygon face.

    A window that meets two domain patches (the farfield's side and top planes, say) holds the old region's boundary
    faces beside the retained ones along the domain's corner edge; the old region's snapped corner is a small chamfer
    that the retained corner does not touch, so the gap is a closed loop of edges whose reverses nobody has, not a
    T-junction (ladder t3-wall.L.approach-g0.25 event 3: 4 loops, 28 edges, all on farfield faces along y = +-1.5,
    z = 1.5). Every simple loop (each vertex leaves the loop once) is closed by the face of its reversed edges, put at
    the end of the patch of the face the loop borders (the most common one). The new faces are not in the window, so
    their target size is a neighbour's: ``fill_src`` (on the returned surface) maps every face to the face whose
    size it takes (itself for old faces). A surface with no hole, or loops that are not simple, is returned as is."""
    if any(p.nFaces and p.type in ('empty', 'wedge') for p in boundary.patches):
        return boundary                                 # 2D: twod closes its caps
    faces = [np.asarray(f, dtype=np.int64) for f in boundary.faces]
    face_of = {}
    for i, f in enumerate(faces):
        for k in range(len(f)):
            face_of[(int(f[k]), int(f[(k + 1) % len(f)]))] = i
    seam = [e for e in face_of if (e[1], e[0]) not in face_of]
    if not seam:
        return boundary
    out_of = {}
    for a, b in seam:
        out_of.setdefault(a, []).append(b)
    if any(len(v) != 1 for v in out_of.values()):
        return boundary
    seen, loops = set(), []
    for a, b in seam:
        if a in seen:
            continue
        loop, cur = [a], b
        seen.add(a)
        while cur != a:
            if cur not in out_of or cur in seen:
                loop = None
                break
            loop.append(cur)
            seen.add(cur)
            cur = out_of[cur][0]
        if loop is not None and len(loop) >= 3:
            loops.append(loop)
    if not loops:
        return boundary
    patch_of = np.empty(len(faces), dtype=np.int64)
    for k, p in enumerate(boundary.patches):
        patch_of[p.startFace:p.startFace + p.nFaces] = k
    add = {}                                          # patch index -> [(face, source face)]
    for loop in loops:
        edges = [(loop[i], loop[(i + 1) % len(loop)]) for i in range(len(loop))]
        srcs = [face_of[e] for e in edges]
        k = int(np.bincount(patch_of[srcs]).argmax())
        src = next(s_ for s_ in srcs if patch_of[s_] == k)
        add.setdefault(k, []).append((np.asarray(loop[::-1], dtype=np.int64), src))
    new_faces, src_map, patches = [], [], []
    for k, p in enumerate(boundary.patches):
        start = len(new_faces)
        for i in range(p.startFace, p.startFace + p.nFaces):
            new_faces.append(faces[i])
            src_map.append(i)
        for f, src in add.get(k, ()):
            new_faces.append(f)
            src_map.append(src)
        patches.append(Patch(name=p.name, type=p.type, startFace=start, nFaces=len(new_faces) - start,
                             entries=dict(p.entries)))
    nb = PolyMeshTopology(points=boundary.points, faces=new_faces, owner=boundary.owner,
                          neighbour=boundary.neighbour, patches=patches)
    nb.fill_src = np.asarray(src_map, dtype=np.int64)
    return nb


def region_boundary_face_ids(mesh: PolyMeshTopology, replace_cells, protected_cells=None,
                             drop_patches=()) -> np.ndarray:
    """Original-mesh face ids in the order of ``region_boundary``'s faces."""
    groups = region_boundary_faces(mesh, replace_cells, protected_cells, drop_patches)
    if not groups:
        return np.zeros(0, dtype=np.int64)
    return np.concatenate([g[3] for g in groups])


def planar_thickness(mesh: PolyMeshTopology, volumes=None) -> Optional[float]:
    """Thickness of a one-cell-thick (2D) mesh, or None when the mesh has no ``empty`` faces.

    Total volume over the cross-section area (half the area of all ``empty`` faces).
    """
    emp = [p for p in mesh.patches if p.type == 'empty' and p.nFaces]
    if not emp:
        return None
    faces = [mesh.faces[i] for p in emp for i in range(p.startFace, p.startFace + p.nFaces)]
    sf, _ = face_geometry(mesh.points, faces)
    area = float(np.linalg.norm(sf, axis=1).sum()) / 2.0
    vol = cell_volumes(mesh) if volumes is None else volumes
    total = float(np.abs(vol).sum())
    return total / area if area > 0 and total > 0 else None


def cell_sizes(mesh: PolyMeshTopology, volumes=None) -> np.ndarray:
    """Size of every cell: cbrt(V), or on a 2D (one cell thick, ``empty`` patches) mesh the in-plane length
    sqrt(V / thickness); cbrt(V) would mix in the thickness."""
    vol = cell_volumes(mesh) if volumes is None else volumes
    thick = planar_thickness(mesh, vol)
    return np.cbrt(np.abs(vol)) if thick is None else np.sqrt(np.abs(vol) / thick)


def target_cell_size(mesh: PolyMeshTopology, boundary_faces, replace_cells=None, volumes=None) -> np.ndarray:
    """Size (cbrt of volume) of the retained cell next to each face.

    ``boundary_faces`` are face ids of ``mesh`` (use ``region_boundary_face_ids``
    to align with ``region_boundary``). For a face between a replaced and a
    retained cell the retained cell is used; for a boundary face the owner. If
    ``replace_cells`` is not given, the smaller of owner and neighbour sizes is
    used for internal faces. On a 2D (one-cell-thick, ``empty`` patches) mesh the in-plane
    length sqrt(V / thickness) is returned instead of cbrt(V).
    """
    fid = np.asarray(boundary_faces, dtype=np.int64)
    vol = cell_volumes(mesh) if volumes is None else volumes
    size = cell_sizes(mesh, vol)
    nInt = mesh.nInternalFaces
    out = size[mesh.owner[fid]].copy()
    internal = fid < nInt
    if internal.any():
        o = mesh.owner[fid[internal]]
        n = mesh.neighbour[fid[internal]]
        if replace_cells is None:
            out[internal] = np.minimum(size[o], size[n])
        else:
            rep = _replace_mask(mesh, replace_cells)
            out[internal] = np.where(rep[o], size[n], size[o])
    return out
