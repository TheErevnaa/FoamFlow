"""Assembly of a retained mesh and a rebuilt region, and interface coverage.

merge
-----
``merge(retained, region)`` puts the two meshes into one polyMesh. The meshes
share no points. Retained cells keep ids ``0..nRetained-1`` (so fields of the
retained part transfer by identity); region cells follow. Four interface
patches remain, two per interface, ready for ``createNonConformalCouples``:

=====================  ===========================================
protected-zone side    ``nonConformal_inner`` | ``region_inner``
outer side             ``nonConformal_outer`` | ``region_outer``
=====================  ===========================================

Region patches whose name equals a retained patch (e.g. a domain wall) are
appended to that retained patch; retained type and entries win. Other region
patches are appended as they are.

v13 createNonConformalCouples (findings of the Phase 0 check)
-------------------------------------------------------------
* The original patches named in ``patches (a b);`` are plain ``patch`` type
  (the impeller tutorial uses ``patch``; the tool does not accept ``wall``-
  derived constraint types here). They are kept and a ``nonConformalCyclic``
  patch named ``<couple>_on_<patch>`` is added next to each, with
  ``originalPatch`` pointing at it. Hence the interface patches are written as
  type ``patch`` with no extra entries.
* Boundary conditions for the new patches are only added to the fields if
  ``fields true;`` is set in the dictionary (or ``-fields``); otherwise the
  field files must already carry them.

coverage
--------
See ``coverage``: area-weighted coverage by exact convex clipping of
triangles, plus signed normal offset for gap and overlap.
"""
from __future__ import annotations

import os
from typing import Iterable, Optional

import numpy as np
from scipy.spatial import cKDTree

from .contracts import CoverageResult, Patch, PolyMeshTopology
from .extract import INNER_PATCH, OUTER_PATCH, REGION_INNER, REGION_OUTER

REGION_SIDE_INNER = 'region_inner'
REGION_SIDE_OUTER = 'region_outer'
INTERFACE_PAIRS = ((INNER_PATCH, REGION_SIDE_INNER), (OUTER_PATCH, REGION_SIDE_OUTER))


# --------------------------------------------------------------------------
# merge
# --------------------------------------------------------------------------

def merge(retained: PolyMeshTopology, region: PolyMeshTopology) -> PolyMeshTopology:
    nPR, nCR = retained.nPoints, retained.nCells
    nIR, nIG = retained.nInternalFaces, region.nInternalFaces

    names_r = {p.name for p in retained.patches}
    rmap = {REGION_INNER: REGION_SIDE_INNER, REGION_OUTER: REGION_SIDE_OUTER}
    rpatch = {p.name: p for p in region.patches}
    for iface_ret, iface_reg in ((INNER_PATCH, REGION_INNER), (OUTER_PATCH, REGION_OUTER)):
        if iface_ret not in names_r:
            raise ValueError(f'retained mesh has no patch {iface_ret!r}')
        have = rpatch[iface_reg].nFaces if iface_reg in rpatch else 0
        want = retained.patch(iface_ret).nFaces
        if (have == 0) != (want == 0):
            raise ValueError(f'interface {iface_reg!r}: region has {have} faces, retained {want}')
    for name in (REGION_SIDE_INNER, REGION_SIDE_OUTER):
        if name in names_r or name in rpatch:
            raise ValueError(f'patch name {name!r} is reserved for the region-side interface')

    faces: list = []
    owner: list = []
    neighbour: list = []
    mapR = np.empty(retained.nFaces, dtype=np.int64)
    mapG = np.empty(region.nFaces, dtype=np.int64)

    for i in range(nIR):
        mapR[i] = len(faces)
        faces.append(np.asarray(retained.faces[i], dtype=np.int64))
        owner.append(retained.owner[i])
        neighbour.append(retained.neighbour[i])
    for i in range(nIG):
        mapG[i] = len(faces)
        faces.append(np.asarray(region.faces[i], dtype=np.int64) + nPR)
        owner.append(region.owner[i] + nCR)
        neighbour.append(region.neighbour[i] + nCR)

    def add_patch_faces(mesh, patch, mp, dpt, dc):
        for f in range(patch.startFace, patch.startFace + patch.nFaces):
            mp[f] = len(faces)
            faces.append(np.asarray(mesh.faces[f], dtype=np.int64) + dpt)
            owner.append(mesh.owner[f] + dc)

    patches = []
    used_region = set()
    for p in retained.patches:
        start = len(faces)
        add_patch_faces(retained, p, mapR, 0, 0)
        if p.name in rpatch and p.name not in (REGION_INNER, REGION_OUTER):
            add_patch_faces(region, rpatch[p.name], mapG, nPR, nCR)
            used_region.add(p.name)
        patches.append(Patch(p.name, p.type, start, len(faces) - start, dict(p.entries)))
    for p in region.patches:
        if p.name in used_region or p.name in (REGION_INNER, REGION_OUTER):
            continue
        start = len(faces)
        add_patch_faces(region, p, mapG, nPR, nCR)
        patches.append(Patch(p.name, p.type, start, len(faces) - start, dict(p.entries)))
    for src, dst in rmap.items():
        start = len(faces)
        if src in rpatch:
            add_patch_faces(region, rpatch[src], mapG, nPR, nCR)
        patches.append(Patch(dst, 'patch', start, len(faces) - start))

    cellZones = {k: np.asarray(v, dtype=np.int64).copy() for k, v in retained.cellZones.items()}
    for k, v in region.cellZones.items():
        v = np.asarray(v, dtype=np.int64) + nCR
        cellZones[k] = np.concatenate([cellZones[k], v]) if k in cellZones else v
    pointZones = {k: np.asarray(v, dtype=np.int64).copy() for k, v in retained.pointZones.items()}
    for k, v in region.pointZones.items():
        v = np.asarray(v, dtype=np.int64) + nPR
        pointZones[k] = np.concatenate([pointZones[k], v]) if k in pointZones else v
    faceZones = {k: (mapR[np.asarray(f, dtype=np.int64)], np.asarray(fl, dtype=bool))
                 for k, (f, fl) in retained.faceZones.items()}
    for k, (f, fl) in region.faceZones.items():
        f2, fl2 = mapG[np.asarray(f, dtype=np.int64)], np.asarray(fl, dtype=bool)
        if k in faceZones:
            f2, fl2 = np.concatenate([faceZones[k][0], f2]), np.concatenate([faceZones[k][1], fl2])
        faceZones[k] = (f2, fl2)

    return PolyMeshTopology(
        points=np.vstack([retained.points, region.points]), faces=faces,
        owner=np.asarray(owner, dtype=np.int64), neighbour=np.asarray(neighbour, dtype=np.int64),
        patches=patches, cellZones=cellZones, faceZones=faceZones, pointZones=pointZones)


def patch_surface(mesh: PolyMeshTopology, names) -> PolyMeshTopology:
    """Surface-only topology made of the faces of the named patches."""
    if isinstance(names, str):
        names = [names]
    faces = []
    for n in names:
        p = mesh.patch(n)
        faces.extend(np.asarray(mesh.faces[i], dtype=np.int64) for i in range(p.startFace, p.startFace + p.nFaces))
    used = np.unique(np.concatenate(faces)) if faces else np.zeros(0, dtype=np.int64)
    pm = np.full(mesh.nPoints, -1, dtype=np.int64)
    pm[used] = np.arange(used.size)
    return PolyMeshTopology(points=mesh.points[used].copy(), faces=[pm[f] for f in faces],
                            owner=np.zeros(0, dtype=np.int64), neighbour=np.zeros(0, dtype=np.int64),
                            patches=[Patch('surface', 'patch', 0, len(faces))])


# --------------------------------------------------------------------------
# createNonConformalCouplesDict (OpenFOAM v13)
# --------------------------------------------------------------------------

_NCC_HEADER = """/*--------------------------------*- C++ -*----------------------------------*\\
  =========                 |
  \\\\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox
   \\\\    /   O peration     | Website:  https://openfoam.org
    \\\\  /    A nd           | Version:  13
     \\\\/     M anipulation  |
\\*---------------------------------------------------------------------------*/
FoamFile
{
    format      ascii;
    class       dictionary;
    location    "system";
    object      createNonConformalCouplesDict;
}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //
"""


def _normalise_pairs(pairs):
    out = []
    for i, p in enumerate(pairs):
        p = tuple(p)
        if len(p) == 2:
            out.append((f'nonConformalCouple{i}', p[0], p[1]))
        elif len(p) == 3:
            out.append(p)
        else:
            raise ValueError('a pair is (patchA, patchB) or (coupleName, patchA, patchB)')
    return out


def ncc_patch_names(couple: str, patch_a: str, patch_b: str) -> tuple:
    """Names of the nonConformalCyclic patches createNonConformalCouples adds."""
    return (f'{couple}_on_{patch_a}', f'{couple}_on_{patch_b}')


def write_ncc_dict(case_dir, pairs: Iterable = INTERFACE_PAIRS, fields: bool = True) -> str:
    """Write ``<case_dir>/system/createNonConformalCouplesDict``; return its path.

    ``pairs``: iterable of ``(patchA, patchB)`` or ``(coupleName, patchA, patchB)``.
    Without a name the couples are called ``nonConformalCouple<i>``.
    """
    body = ['nonConformalCouples', '{']
    for name, a, b in _normalise_pairs(pairs):
        body += [f'    {name}', '    {', f'        patches         ({a} {b});', '        transform       none;', '    }', '']
    body[-1] = '}'
    text = _NCC_HEADER + '\n' + (f'fields           {"true" if fields else "false"};\n\n' if fields else '') \
        + '\n'.join(body) + '\n\n// ************************************************************************* //\n'
    d = os.path.join(str(case_dir), 'system')
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, 'createNonConformalCouplesDict')
    with open(path, 'w', newline='\n') as fh:
        fh.write(text)
    return path


# --------------------------------------------------------------------------
# coverage
# --------------------------------------------------------------------------

def _triangulate(surface: PolyMeshTopology):
    """Triangles (T,3,3) and their face index (T,); polygons fan about their mean point."""
    tris, fidx = [], []
    pts = surface.points
    faces = surface.faces
    sizes = np.fromiter((len(f) for f in faces), dtype=np.int64, count=len(faces))
    for k in np.unique(sizes):
        sel = np.nonzero(sizes == k)[0]
        idx = np.stack([np.asarray(faces[i], dtype=np.int64) for i in sel])
        p = pts[idx]
        if k == 3:
            tris.append(p)
            fidx.append(sel)
            continue
        c0 = p.mean(axis=1)
        p2 = np.roll(p, -1, axis=1)
        m = sel.size
        t = np.empty((m, k, 3, 3))
        t[:, :, 0] = p
        t[:, :, 1] = p2
        t[:, :, 2] = c0[:, None, :]
        tris.append(t.reshape(m * k, 3, 3))
        fidx.append(np.repeat(sel, k))
    if not tris:
        return np.zeros((0, 3, 3)), np.zeros(0, dtype=np.int64)
    return np.concatenate(tris), np.concatenate(fidx)


def _clip_halfplane(poly, cnt, a, b):
    """Keep the part of each convex polygon left of the directed line a->b (Sutherland-Hodgman)."""
    P, K, _ = poly.shape
    ar = np.arange(K)
    valid = ar[None, :] < cnt[:, None]
    nxt = ar[None, :] + 1
    nxt = np.where(nxt >= cnt[:, None], 0, nxt)
    nx = poly[np.arange(P)[:, None], nxt]
    ab = b - a
    d_cur = ab[:, None, 0] * (poly[..., 1] - a[:, None, 1]) - ab[:, None, 1] * (poly[..., 0] - a[:, None, 0])
    d_nx = ab[:, None, 0] * (nx[..., 1] - a[:, None, 1]) - ab[:, None, 1] * (nx[..., 0] - a[:, None, 0])
    in_c, in_n = d_cur >= 0, d_nx >= 0
    cross = valid & (in_c != in_n)
    emit_n = valid & in_n
    den = np.where(cross, d_cur - d_nx, 1.0)
    t = np.where(cross, d_cur / den, 0.0)
    inter = poly + (nx - poly) * t[..., None]
    nout = cross.astype(np.int64) + emit_n.astype(np.int64)
    start = np.cumsum(nout, axis=1) - nout
    new = np.zeros_like(poly)
    r, i = np.nonzero(cross)
    new[r, start[r, i]] = inter[r, i]
    r, i = np.nonzero(emit_n)
    new[r, start[r, i] + cross[r, i]] = nx[r, i]
    return new, nout.sum(axis=1)


def _poly_area(poly, cnt):
    P, K, _ = poly.shape
    ar = np.arange(K)
    valid = ar[None, :] < cnt[:, None]
    nxt = np.where(ar[None, :] + 1 >= cnt[:, None], 0, ar[None, :] + 1)
    nx = poly[np.arange(P)[:, None], nxt]
    cr = poly[..., 0] * nx[..., 1] - nx[..., 0] * poly[..., 1]
    return 0.5 * np.where(valid, cr, 0.0).sum(axis=1)


def _tri_normals(T):
    c = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    ar2 = np.linalg.norm(c, axis=1)
    n = c / np.where(ar2 > 0, ar2, 1.0)[:, None]
    return n, 0.5 * ar2


def _local_size(T, area):
    """Size of each triangle across its narrow direction: the square root of its area, but no more than its
    smallest height. The faces of an extruded 2D interface are a cell wide and the slab deep (B02: 0.0156 x 1 m);
    the square root of their area is four cells, and a search that far reaches the parallel stair leg two cells
    away, which a 1-degree tilt then projects onto the face as a second cover."""
    longest = np.linalg.norm(T - np.roll(T, -1, axis=1), axis=2).max(axis=1)
    return np.minimum(np.sqrt(area), 2.0 * area / np.where(longest > 0, longest, 1.0))


def _cover_one_way(TA, TB, hA, search_factor, cos_min, chunk=200000):
    """Cover side A by side B.

    Returns per-A-triangle ``covered`` area (sum over B pieces), area, max positive
    and max negative normal offset of the covering B pieces relative to A.
    Offset w > 0: B lies on the side A's outward normal points to (a gap of
    width w between the cells); w < 0: B lies inside A's cells (overlap).
    """
    nA, aA = _tri_normals(TA)
    nB, aB = _tri_normals(TB)
    S = np.zeros(len(TA))
    gap = np.zeros(len(TA))
    ovl = np.zeros(len(TA))
    if len(TA) == 0 or len(TB) == 0:
        return S, aA, gap, ovl
    cA, cB = TA.mean(axis=1), TB.mean(axis=1)
    rA = np.linalg.norm(TA - cA[:, None, :], axis=2).max(axis=1)
    rB = np.linalg.norm(TB - cB[:, None, :], axis=2).max(axis=1)
    sA = search_factor * hA
    tree = cKDTree(cB)
    lists = tree.query_ball_point(cA, rA + rB.max() + sA, return_sorted=False)
    counts = np.fromiter((len(x) for x in lists), dtype=np.int64, count=len(lists))
    if counts.sum() == 0:
        return S, aA, gap, ovl
    ia = np.repeat(np.arange(len(TA)), counts)
    ib = np.concatenate([np.asarray(x, dtype=np.int64) for x in lists if len(x)])

    for s in range(0, ia.size, chunk):
        a_i, b_i = ia[s:s + chunk], ib[s:s + chunk]
        facing = np.einsum('ij,ij->i', nA[a_i], nB[b_i]) <= -cos_min
        a_i, b_i = a_i[facing], b_i[facing]
        if a_i.size == 0:
            continue
        A0 = TA[a_i, 0]
        e1 = TA[a_i, 1] - A0
        e1 /= np.linalg.norm(e1, axis=1)[:, None]
        n = nA[a_i]
        e2 = np.cross(n, e1)

        def local(X):
            d = X - A0[:, None, :]
            return (np.einsum('ikj,ij->ik', d, e1), np.einsum('ikj,ij->ik', d, e2), np.einsum('ikj,ij->ik', d, n))

        ua, va, _ = local(TA[a_i])
        ub, vb, wb = local(TB[b_i])
        area_b = 0.5 * ((ub[:, 1] - ub[:, 0]) * (vb[:, 2] - vb[:, 0]) - (ub[:, 2] - ub[:, 0]) * (vb[:, 1] - vb[:, 0]))
        flipb = area_b < 0
        perm = np.where(flipb[:, None], np.array([0, 2, 1]), np.array([0, 1, 2]))
        rows = np.arange(a_i.size)[:, None]
        ub, vb, wb = ub[rows, perm], vb[rows, perm], wb[rows, perm]
        area_b = np.abs(area_b)

        K = 8
        poly = np.zeros((a_i.size, K, 2))
        poly[:, :3, 0], poly[:, :3, 1] = ua, va
        cnt = np.full(a_i.size, 3, dtype=np.int64)
        for k in range(3):
            k2 = (k + 1) % 3
            ea = np.stack([ub[:, k], vb[:, k]], axis=1)
            eb = np.stack([ub[:, k2], vb[:, k2]], axis=1)
            poly, cnt = _clip_halfplane(poly, cnt, ea, eb)
        area = _poly_area(poly, cnt)
        good = area > 1e-13 * aA[a_i]
        if not good.any():
            continue
        # offset w of B's plane above each polygon vertex (barycentric in B's projection)
        q0 = np.stack([ub[:, 0], vb[:, 0]], axis=1)
        d1 = np.stack([ub[:, 1] - ub[:, 0], vb[:, 1] - vb[:, 0]], axis=1)
        d2 = np.stack([ub[:, 2] - ub[:, 0], vb[:, 2] - vb[:, 0]], axis=1)
        det = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
        det = np.where(np.abs(det) > 0, det, 1.0)
        p = poly - q0[:, None, :]
        l1 = (p[..., 0] * d2[:, None, 1] - p[..., 1] * d2[:, None, 0]) / det[:, None]
        l2 = (d1[:, None, 0] * p[..., 1] - d1[:, None, 1] * p[..., 0]) / det[:, None]
        w = wb[:, 0:1] + l1 * (wb[:, 1:2] - wb[:, 0:1]) + l2 * (wb[:, 2:3] - wb[:, 0:1])
        valid = np.arange(K)[None, :] < cnt[:, None]
        wmax = np.where(valid, w, -np.inf).max(axis=1)
        wmin = np.where(valid, w, np.inf).min(axis=1)
        near = good & (np.maximum(np.abs(wmax), np.abs(wmin)) <= sA[a_i])
        if not near.any():
            continue
        ai = a_i[near]
        np.add.at(S, ai, area[near])
        np.maximum.at(gap, ai, np.maximum(wmax[near], 0.0))
        np.maximum.at(ovl, ai, np.maximum(-wmin[near], 0.0))
    return S, aA, gap, ovl


def coverage(side_a: PolyMeshTopology, side_b: PolyMeshTopology, interface: str = '',
             eps: float = 1e-6, delta: float = 0.01, cell_size_a: Optional[np.ndarray] = None,
             cell_size_b: Optional[np.ndarray] = None, search_factor: float = 0.5,
             max_turn_deg: float = 60.0) -> CoverageResult:
    """Coverage of each interface side by the other.

    Method: both sides are triangulated (polygons fan about their mean point).
    For every triangle of A the triangles of B that face it (normals opposed
    within ``max_turn_deg``) and lie within ``search_factor`` times the local
    size are projected along A's normal onto A's plane and clipped against A's
    triangle (exact convex clipping, double precision). The clipped areas sum
    to the area of A covered by B. Nothing is sampled, so coverage is exact
    (to rounding) for matching or planar-refined surfaces, and a gap of any
    width reduces coverage by its area.

    Side A and B must both be oriented outward from their own cells, i.e. facing
    each other (retained patch vs region patch). The signed offset of B's
    surface above A along A's normal gives the gap (B further along A's
    outward normal: a layer without cells between the sides) and the overlap
    (B inside A's cells). The offsets are taken over every covering piece and
    from both directions.

    ``ok`` requires coverage_a, coverage_b >= 1 - eps, no multiply-covered area
    above eps (B pieces on top of each other), and max gap / overlap below
    ``delta`` times the local size. The local size of a triangle is the face's
    entry in ``cell_size_a``/``cell_size_b`` (e.g. ``target_cell_size``) or, if
    not given, the triangle's size across (see ``_local_size``).
    """
    TA, fa = _triangulate(side_a)
    TB, fb = _triangulate(side_b)
    _, aA = _tri_normals(TA)
    _, aB = _tri_normals(TB)
    hA = _local_size(TA, aA) if cell_size_a is None else np.asarray(cell_size_a, dtype=float)[fa]
    hB = _local_size(TB, aB) if cell_size_b is None else np.asarray(cell_size_b, dtype=float)[fb]
    cos_min = float(np.cos(np.radians(max_turn_deg)))

    SA, aA, gA, oA = _cover_one_way(TA, TB, hA, search_factor, cos_min)
    SB, aB, gB, oB = _cover_one_way(TB, TA, hB, search_factor, cos_min)

    def summarise(S, a):
        tot = a.sum()
        if tot <= 0:
            return 0.0, 0.0
        return float(np.minimum(S, a).sum() / tot), float(np.maximum(S - a, 0.0).sum() / tot)

    cov_a, multi_a = summarise(SA, aA)
    cov_b, multi_b = summarise(SB, aB)
    gap = float(max(gA.max(initial=0.0), gB.max(initial=0.0)))
    ovl = float(max(oA.max(initial=0.0), oB.max(initial=0.0)))
    rel_gap = float(max((gA / np.where(hA > 0, hA, 1)).max(initial=0.0), (gB / np.where(hB > 0, hB, 1)).max(initial=0.0)))
    rel_ovl = float(max((oA / np.where(hA > 0, hA, 1)).max(initial=0.0), (oB / np.where(hB > 0, hB, 1)).max(initial=0.0)))

    problems = []
    if min(cov_a, cov_b) < 1.0 - eps:
        problems.append(f'coverage A {cov_a:.9f} / B {cov_b:.9f} below {1 - eps:.9f}')
    if max(multi_a, multi_b) > eps:
        problems.append(f'multiply covered area A {multi_a:.3g} / B {multi_b:.3g}')
    if rel_gap >= delta:
        problems.append(f'gap {gap:.3g} m = {rel_gap:.3g} x local size (limit {delta})')
    if rel_ovl >= delta:
        problems.append(f'overlap {ovl:.3g} m = {rel_ovl:.3g} x local size (limit {delta})')
    ok = not problems and len(TA) > 0 and len(TB) > 0
    if len(TA) == 0 or len(TB) == 0:
        problems.append('a side has no faces')
    detail = '; '.join(problems) if problems else (
        f'coverage A {cov_a:.9f} / B {cov_b:.9f}, gap {gap:.3g} m, overlap {ovl:.3g} m')
    return CoverageResult(interface=interface, coverage_a=cov_a, coverage_b=cov_b,
                          max_gap=gap, max_overlap=ovl, ok=bool(ok), detail=detail)


def merged_interface_coverage(merged: PolyMeshTopology, pairs=INTERFACE_PAIRS, **kw):
    """Coverage of every interface pair of a merged mesh (list of CoverageResult)."""
    out = []
    for a, b in pairs:
        out.append(coverage(patch_surface(merged, a), patch_surface(merged, b), interface=f'{a}|{b}', **kw))
    return out


# --------------------------------------------------------------------------
# seam management (world-class plan WP2.5)
# --------------------------------------------------------------------------

COUPLING_TYPES = ('nonConformalCyclic', 'nonConformalError', 'nonConformalProcessorCyclic')


def seam_summary(mesh: PolyMeshTopology) -> dict:
    """The non-conformal seams a mesh carries.

    A seam is one interface couple: the retained-side patch (``nonConformal_inner`` / ``nonConformal_outer``) and the
    region-side patch (``region_inner`` / ``region_outer``) both holding faces. ``seams`` counts them (a first event
    leaves 2, the inner and the outer); ``faces`` is the face count of each side; ``stale`` lists the interface-named
    patches that hold faces without being half of a complete couple, and coupling patches (``nonConformalCyclic``...)
    that hold faces in a mesh that should be unstitched (a window that was grown over a seam must not leave either).
    """
    have = {p.name: p for p in mesh.patches}
    seams, faces, stale = 0, {}, []
    for ret, reg in INTERFACE_PAIRS:
        nr = have[ret].nFaces if ret in have else 0
        ng = have[reg].nFaces if reg in have else 0
        faces[ret], faces[reg] = nr, ng
        if nr and ng:
            seams += 1
        elif nr or ng:
            stale.append(ret if nr else reg)
    for p in mesh.patches:
        if p.type in COUPLING_TYPES and p.nFaces:
            stale.append(p.name)
    return {'seams': seams, 'faces': faces, 'stale': stale}


def seams_absorbed(old: PolyMeshTopology, window_cells) -> list:
    """Retained-side interface patches of ``old`` whose faces are all owned by cells of the window: those seams are
    absorbed (their two sides are inside the window and are rebuilt), not carried over."""
    win = np.zeros(old.nCells, dtype=bool)
    win[np.asarray(window_cells, dtype=np.int64)] = True
    out = []
    for ret, _ in INTERFACE_PAIRS:
        p = next((q for q in old.patches if q.name == ret), None)
        if p is not None and p.nFaces and win[old.owner[p.startFace:p.startFace + p.nFaces]].all():
            out.append(ret)
    return out


def seam_event_record(old: PolyMeshTopology, new: PolyMeshTopology, window_cells) -> dict:
    """Seam facts of one event for the event record: seams before and after, the ones the window absorbed and the
    stale ones left in the new mesh (which must be none)."""
    b, a = seam_summary(old), seam_summary(new)
    return {'seams_before': b['seams'], 'seams_after': a['seams'],
            'seams_absorbed': len(seams_absorbed(old, window_cells)),
            'seams_stale': len(a['stale'])}
