"""Post-snap quality optimisation of a rebuilt region (world-class plan WP2.4) and mesh quality measures.

snappyHexMesh smooths its own points while it snaps, but a region that reaches the recovery ladder with a few
faces over the non-orthogonality or skewness limit (B01 events 27 and 75: one or two faces of skewness 4.3-4.7
against the limit 4, "Face pyramids OK") is thrown away and rebuilt. ``smooth_region`` moves the *interior* points
of the rebuilt mesh to cure those faces before the region is accepted:

* a point on any boundary face (an interface to the retained mesh, a wall, a cap, an ``empty`` plane) never moves, so
  the interfaces stay exactly on the request and nothing is renumbered or reconnected;
* every iteration moves only points that touch a face over its target, towards the average of its edge
  neighbours (Laplacian), at a relaxation of 1/2, 1/4 or 1/8; a point keeps its move only when the worst
  badness of the faces around it does not rise and every face pyramid and cell volume around it stays positive; the
  whole iteration is kept only when the global objective drops;
* the result is never worse than the input: when nothing improves, the input points are returned unchanged.

The measures follow OpenFOAM's ``primitiveMeshTools`` (non-orthogonality, face skewness with its boundary rule, face
pyramid volumes, estimated cell centres), so a Python verdict and a checkMesh verdict agree to within 1 % on the same
mesh (measured: 0.03 degrees and 0.5 %, test_remesh_quality_wp2_wsl.py); the backend still runs checkMesh on the smoothed mesh before accepting it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy import sparse

from .contracts import PolyMeshTopology

_SMALL = 1e-300


class _Topology:
    """Index arrays of a mesh that stay valid while only point positions change."""

    def __init__(self, mesh: PolyMeshTopology):
        self.nPoints = mesh.nPoints
        self.nF = mesh.nFaces
        self.nI = mesh.nInternalFaces
        self.nC = mesh.nCells
        self.own = np.asarray(mesh.owner, dtype=np.int64)
        self.nei = np.asarray(mesh.neighbour, dtype=np.int64)
        sizes = np.fromiter((len(f) for f in mesh.faces), dtype=np.int64, count=self.nF)
        self.groups = []                                  # (face ids, (m, k) point ids) per face size
        for k in np.unique(sizes):
            sel = np.nonzero(sizes == k)[0]
            self.groups.append((sel, np.stack([np.asarray(mesh.faces[i], dtype=np.int64) for i in sel])))
        # point -> face incidence pairs sorted by point (for per-point reductions)
        pts = np.concatenate([np.asarray(f, dtype=np.int64) for f in mesh.faces])
        fid = np.repeat(np.arange(self.nF), sizes)
        order = np.argsort(pts, kind='stable')
        self.pair_pt, self.pair_face = pts[order], fid[order]
        self.pt_start = np.searchsorted(self.pair_pt, np.arange(mesh.nPoints + 1))
        # point adjacency through face edges (for the Laplacian average)
        a, b = [], []
        for sel, idx in self.groups:
            a.append(idx.ravel())
            b.append(np.roll(idx, -1, axis=1).ravel())
        a, b = np.concatenate(a), np.concatenate(b)
        adj = sparse.coo_matrix((np.ones(a.size), (a, b)), shape=(mesh.nPoints, mesh.nPoints)).tocsr()
        adj = ((adj + adj.T) > 0).astype(float)
        self.adj = adj
        self.deg = np.asarray(adj.sum(axis=1)).ravel()
        # points on a boundary face
        self.boundary_point = np.zeros(mesh.nPoints, dtype=bool)
        for f in mesh.faces[self.nI:]:
            self.boundary_point[np.asarray(f, dtype=np.int64)] = True


def geometry(topo: _Topology, points: np.ndarray):
    """``(Sf, Cf, C, V, pyrO, pyrN)``: face area vectors and centres, cell centres and volumes, and the owner and
    neighbour face-pyramid volumes (both must be positive on a valid mesh)."""
    nF, nC, own, nei, nI = topo.nF, topo.nC, topo.own, topo.nei, topo.nI
    sf = np.zeros((nF, 3))
    cf = np.zeros((nF, 3))
    for sel, idx in topo.groups:
        p = points[idx]                                   # (m, k, 3)
        c0 = p.mean(axis=1)
        p2 = np.roll(p, -1, axis=1)
        av = 0.5 * np.cross(p2 - p, c0[:, None, :] - p)
        w = np.linalg.norm(av, axis=2)
        tc = (p + p2 + c0[:, None, :]) / 3.0
        s = av.sum(axis=1)
        ws = w.sum(axis=1)
        ctr = np.where(ws[:, None] > 0, (w[:, :, None] * tc).sum(axis=1) / np.where(ws > 0, ws, 1)[:, None], c0)
        sf[sel] = s
        cf[sel] = ctr
    cnt = np.bincount(own, minlength=nC) + np.bincount(nei, minlength=nC)
    est = np.zeros((nC, 3))
    for d in range(3):
        est[:, d] = np.bincount(own, weights=cf[:, d], minlength=nC) + np.bincount(nei, weights=cf[:nI, d], minlength=nC)
    est /= np.maximum(cnt, 1)[:, None]
    pyro = np.einsum('ij,ij->i', sf, cf - est[own])
    pyrn = -np.einsum('ij,ij->i', sf[:nI], cf[:nI] - est[nei])
    # OpenFOAM: pyramid centre 3/4 Cf + 1/4 Cest, weighted by the pyramid volume
    vol = np.bincount(own, weights=pyro / 3.0, minlength=nC) + np.bincount(nei, weights=pyrn / 3.0, minlength=nC)
    num = np.zeros((nC, 3))
    for d in range(3):
        num[:, d] = (np.bincount(own, weights=pyro / 3.0 * (0.75 * cf[:, d] + 0.25 * est[own, d]), minlength=nC)
                     + np.bincount(nei, weights=pyrn / 3.0 * (0.75 * cf[:nI, d] + 0.25 * est[nei, d]), minlength=nC))
    cc = np.where(np.abs(vol)[:, None] > _SMALL, num / np.where(np.abs(vol) > _SMALL, vol, 1)[:, None], est)
    return sf, cf, cc, vol, pyro, pyrn


def face_measures(topo: _Topology, points: np.ndarray):
    """Per face: non-orthogonality (degrees, internal faces; 0 on boundary faces) and skewness (checkMesh's measure,
    internal and boundary rules), plus the cell volumes and a validity flag per face (both face pyramids and both
    cells positive)."""
    sf, cf, cc, vol, pyro, pyrn = geometry(topo, points)
    nI, own, nei = topo.nI, topo.own, topo.nei
    nonorth = np.zeros(topo.nF)
    skew = np.zeros(topo.nF)
    d = cc[nei] - cc[own[:nI]]
    sfi = sf[:nI]
    ld = np.linalg.norm(d, axis=1)
    ls = np.linalg.norm(sfi, axis=1)
    cosang = np.einsum('ij,ij->i', d, sfi) / np.maximum(ld * ls, _SMALL)
    nonorth[:nI] = np.degrees(np.arccos(np.clip(cosang, -1.0, 1.0)))
    # OpenFOAM (primitiveMeshTools::faceSkewness): the skewness vector sv is the offset of the face centre from the
    # line between the cell centres (internal) or from the wall-normal through the cell centre (boundary), normalised
    # by the extent of the face in the direction of sv, but by no less than 0.2 |d| (internal) or 0.4 |d| (boundary)
    nI_ = nI
    Cpf = cf - cc[own]
    dd = np.zeros((topo.nF, 3))
    dd[:nI_] = d
    if topo.nF > nI_:
        bs = sf[nI_:]
        n = bs / np.maximum(np.linalg.norm(bs, axis=1), _SMALL)[:, None]
        dd[nI_:] = n * np.einsum('ij,ij->i', n, Cpf[nI_:])[:, None]
    den = np.einsum('ij,ij->i', sf, dd)
    sv = Cpf - (np.einsum('ij,ij->i', sf, Cpf) / np.where(np.abs(den) > _SMALL, den, _SMALL))[:, None] * dd
    msv = np.linalg.norm(sv, axis=1)
    svHat = sv / (msv + 1e-150)[:, None]
    minfd = np.full(topo.nF, 0.2)
    minfd[nI_:] = 0.4
    fd = minfd * np.linalg.norm(dd, axis=1) + 1e-150
    for sel, idx in topo.groups:
        ext = np.abs(np.einsum('ijk,ik->ij', points[idx] - cf[sel][:, None, :], svHat[sel])).max(axis=1)
        fd[sel] = np.maximum(fd[sel], ext)
    skew = msv / fd
    valid = pyro > 0
    valid[:nI] &= pyrn > 0
    valid &= (vol[own] > 0)
    valid[:nI] &= (vol[nei] > 0)
    return nonorth, skew, vol, valid


def quality_metrics(mesh: PolyMeshTopology) -> dict:
    """checkMesh-equivalent summary of ``mesh``: ``max_non_orthogonality``, ``max_skewness``, ``min_volume``,
    ``bad_pyramids`` (faces whose pyramid is inverted: checkMesh's "incorrectly oriented" faces) and ``bad_cells``
    (cells of non-positive volume)."""
    topo = _Topology(mesh)
    return _metrics(topo, mesh.points)


def _metrics(topo: _Topology, points: np.ndarray) -> dict:
    no, sk, vol, valid = face_measures(topo, points)
    sf, cf, cc, v2, pyro, pyrn = geometry(topo, points)
    bad = int((pyro <= 0).sum() + (pyrn <= 0).sum())
    return {'max_non_orthogonality': float(no.max(initial=0.0)), 'max_skewness': float(sk.max(initial=0.0)),
            'min_volume': float(vol.min()) if vol.size else 0.0, 'bad_pyramids': bad, 'bad_cells': int((vol <= 0).sum())}


@dataclass
class SmoothTargets:
    """What the smoothing aims for. Defaults sit a margin under checkMesh's limits (70 degrees, skewness 4)."""
    non_orthogonality: float = 60.0
    skewness: float = 3.2

    @classmethod
    def under(cls, limit_non_orthogonality: float, limit_skewness: float) -> 'SmoothTargets':
        """Targets a margin under the acceptance limits (5 degrees, 20 % of the skewness limit)."""
        return cls(max(10.0, limit_non_orthogonality - 5.0), 0.8 * limit_skewness)


@dataclass
class SmoothReport:
    moved: int = 0                  # points that moved
    sweeps: int = 0
    before: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)
    free_points: int = 0
    cured: bool = False             # no face over its target afterwards
    note: str = ''

    def as_dict(self) -> dict:
        return {'moved': self.moved, 'sweeps': self.sweeps, 'free_points': self.free_points, 'cured': self.cured,
                'before': dict(self.before), 'after': dict(self.after), 'note': self.note}


def _badness(topo: _Topology, no, sk, targets: SmoothTargets):
    """Per-face badness: 1.0 = exactly on target, above 1 = over it."""
    b = sk / targets.skewness
    b[:topo.nI] = np.maximum(b[:topo.nI], no[:topo.nI] / targets.non_orthogonality)
    return b


def _objective(b, valid):
    return float(np.square(np.maximum(b - 1.0, 0.0)).sum()) + 1e6 * int((~valid).sum())


def _point_max(topo: _Topology, face_values: np.ndarray) -> np.ndarray:
    """Per point: the largest of ``face_values`` over the faces it belongs to."""
    vals = face_values[topo.pair_face]
    out = np.full(topo.nPoints, -np.inf)
    nz = topo.pt_start[1:] > topo.pt_start[:-1]
    out[nz] = np.maximum.reduceat(vals, topo.pt_start[:-1][nz])
    return out


def smooth_region(mesh: PolyMeshTopology, targets: Optional[SmoothTargets] = None, *, fixed_points=None,
                  sweeps: int = 40) -> tuple:
    """``(mesh2, SmoothReport)``: ``mesh`` with its interior points moved towards ``targets`` (see the module doc).

    ``fixed_points`` (point ids) are held in place in addition to every point on a boundary face. The input mesh is
    not modified; the returned mesh shares topology and zones, with new point coordinates. When nothing improves,
    ``mesh2`` is a copy with the input coordinates.
    """
    targets = targets or SmoothTargets()
    topo = _Topology(mesh)
    pts = np.array(mesh.points, dtype=float, copy=True)
    free = ~topo.boundary_point
    if fixed_points is not None and len(fixed_points):
        free[np.asarray(fixed_points, dtype=np.int64)] = False
    rep = SmoothReport(free_points=int(free.sum()))
    no, sk, vol, valid = face_measures(topo, pts)
    rep.before = _metrics(topo, pts)
    b = _badness(topo, no, sk, targets)
    obj = _objective(b, valid)
    if not valid.all():
        rep.note = 'the input mesh has inverted pyramids or cells'
    moved_any = np.zeros(mesh.nPoints, dtype=bool)
    omegas = (0.5, 0.25, 0.125)
    for sweep in range(sweeps):
        if not (b > 1.0).any():
            break
        # points around the faces over target: all points of the cells that own or neighbour such a face
        bad_faces = np.nonzero(b > 1.0)[0]
        cells = np.unique(np.concatenate([topo.own[bad_faces], topo.nei[bad_faces[bad_faces < topo.nI]]]))
        cell_mask = np.zeros(topo.nC, dtype=bool)
        cell_mask[cells] = True
        fmask = cell_mask[topo.own].copy()
        fmask[:topo.nI] |= cell_mask[topo.nei]
        cand = np.zeros(mesh.nPoints, dtype=bool)
        for sel, idx in topo.groups:
            on = fmask[sel]
            if on.any():
                cand[idx[on].ravel()] = True
        cand &= free
        if not cand.any():
            break
        avg = (topo.adj @ pts) / np.maximum(topo.deg, 1)[:, None]
        old_worst = _point_max(topo, b)
        old_inv = _point_max(topo, (~valid).astype(float))
        improved = False
        for om in omegas:
            trial = pts.copy()
            trial[cand] = pts[cand] + om * (avg[cand] - pts[cand])
            no2, sk2, vol2, valid2 = face_measures(topo, trial)
            b2 = _badness(topo, no2, sk2, targets)
            # a point keeps its move only when the faces around it are no worse and none is inverted
            new_worst = _point_max(topo, b2)
            worse_inv = _point_max(topo, (~valid2).astype(float)) > old_inv
            keep = cand & (new_worst <= old_worst + 1e-12) & ~worse_inv
            if not keep.any():
                continue
            trial2 = pts.copy()
            trial2[keep] = trial[keep]
            no3, sk3, vol3, valid3 = face_measures(topo, trial2)
            b3 = _badness(topo, no3, sk3, targets)
            obj3 = _objective(b3, valid3)
            if obj3 < obj - 1e-12:
                pts, b, obj = trial2, b3, obj3
                moved_any |= keep
                improved = True
                rep.sweeps = sweep + 1
                break
        if not improved:
            break
    rep.moved = int(moved_any.sum())
    rep.after = _metrics(topo, pts)
    rep.cured = bool(not (b > 1.0).any() and rep.after['bad_pyramids'] == 0 and rep.after['bad_cells'] == 0)
    if rep.moved == 0:
        pts = np.array(mesh.points, dtype=float, copy=True)
    return _with_points(mesh, pts), rep


def _with_points(mesh: PolyMeshTopology, pts: np.ndarray) -> PolyMeshTopology:
    return PolyMeshTopology(points=pts, faces=mesh.faces, owner=mesh.owner, neighbour=mesh.neighbour,
                            patches=mesh.patches, cellZones=mesh.cellZones, faceZones=mesh.faceZones,
                            pointZones=mesh.pointZones)


BOUNDARY_SKEW_MARGIN = 0.8      # the same 20 % margin under the acceptance limit as SmoothTargets.under
# FA-A76-5: snappyHexMesh's own maxNonOrtho / maxInternalSkewness keep the margin to the Acceptance fail lines that
# the defaults have: maxNonOrtho 65 (OpenFOAM 13 etc/caseDicts/mesh/generation/meshQualityDict.cfg:9) is 5 degrees
# under checkMesh's nonOrthThreshold 70 (checkMesh.C); maxInternalSkewness 4 (meshQualityDict.cfg:13) is the
# skewThreshold 4 itself (ratio 1, no margin at the default, which stays).
NON_ORTHO_MARGIN = 5.0
INTERNAL_SKEW_RATIO = 1.0


def apply_fail_line_margin(quality: dict, limit_non_orthogonality: float, limit_skewness: float) -> dict:
    """Make snappyHexMesh's ``maxNonOrtho`` and ``maxInternalSkewness`` follow the Acceptance fail lines, in place:
    ``maxNonOrtho = fail line - NON_ORTHO_MARGIN`` (65 at the default 70) and ``maxInternalSkewness = fail line x
    INTERNAL_SKEW_RATIO`` (4 at the default 4). A fail line of 75 then lets snappy snap to 70, and one of 60 keeps
    snappy at 55 instead of producing faces checkMesh rejects. An explicit ``meshQualityControls`` value (already in
    ``quality``) is kept. Returns ``quality``."""
    if 'maxNonOrtho' not in quality and limit_non_orthogonality > NON_ORTHO_MARGIN:
        quality['maxNonOrtho'] = float(limit_non_orthogonality - NON_ORTHO_MARGIN)
    if 'maxInternalSkewness' not in quality and limit_skewness > 0:
        quality['maxInternalSkewness'] = float(INTERNAL_SKEW_RATIO * limit_skewness)
    return quality


def apply_boundary_skew(quality: dict, limit_skewness: float) -> dict:
    """Make snappyHexMesh's ``maxBoundarySkewness`` follow the acceptance limit (3D), in place; returns ``quality``.

    snappyHexMesh's default of 20 lets snap leave boundary faces at any skewness below 20, but checkMesh (and so the
    acceptance gate) counts boundary faces against the same limit as internal ones (4). The window's interface
    faces are boundary faces of the rebuilt region, and the region mesh cannot smooth them (``smooth_region`` holds
    every boundary point): on t3-box.L event 1 two faces at the outer interface (4.83) and one at the inner one
    (4.15) failed windows of 17k and 20k cells; with the control at 0.8 x limit the same snappy inputs gave 3.20 and
    3.13 with identical cell counts. An explicit ``meshQualityControls`` value (already in ``quality``) is kept.
    """
    if 'maxBoundarySkewness' not in quality and limit_skewness > 0:
        quality['maxBoundarySkewness'] = float(min(20.0, BOUNDARY_SKEW_MARGIN * limit_skewness))
    return quality
