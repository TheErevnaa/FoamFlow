"""Incremental mesh check of the cells a mesh motion moved (WP5.5).

``checkMesh`` (and the checkMesh function object) recomputes the geometry of every face and cell at every call. During
a chunk only the cells around the moving bodies and in the morph band move; every other cell keeps its volume, centre
and non-orthogonality exactly. ``IncrementalMeshCheck`` keeps the geometry of the last mesh it saw and, for a new
point set, recomputes only

* the faces that use a moved point,
* the cells that own or neighbour such a face (their centres and volumes change), and
* the faces of those cells (their non-orthogonality and skewness depend on the two cell centres),

then takes the worst values over the cached arrays of the whole mesh. The result equals a full check (the tests compare
the two on random motions and against the numbers ``checkMesh`` prints for a real mesh), at a cost that follows the
size of the moved region.

Definitions follow OpenFOAM's primitiveMeshCheck. Measured against checkMesh on a real moved 2D mesh (1544 cells,
2026-11-02): non-orthogonality is the angle between the cell-centre vector and the face area vector on internal faces
(32.43583488541808 here against checkMesh's 32.4358348854183) and the minimum volume comes from the pyramid
decomposition about the estimated cell centre (identical to 15 digits). ``skewness_proxy`` is NOT checkMesh's skewness:
it is the distance of the face centre from the line between the two cell centres over the cell-centre distance
(boundary faces: over twice the wall-normal distance), my reading of the OpenFOAM formula, and it gave 0.3055 where
checkMesh printed 0.5556 on the same points (the OpenFOAM 13 source is not in the WSL image, so the difference is not
resolved). Use it to rank cells, never to compare with the skewness limit.

What it does not check: aspect ratio, face pyramids per face, concavity, twisted faces, closedness, and the face-area
and flux tests of ``-allGeometry``. It is a trigger and a screen, not the acceptance test: an accepted event is still
judged by the real checkMesh (``backends``), and a chunk the screen passes can still be sent to checkMesh.
"""
from __future__ import annotations

from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh.extract import face_geometry

_TINY = 1e-300
ROOT_VSMALL = 1e-150


class IncrementalMeshCheck:
    """Geometry cache of one mesh topology; ``update(points)`` returns the quality numbers of the new point set."""

    def __init__(self, topology, points=None):
        self.top = topology
        self.nC, self.nF, self.nI = topology.nCells, topology.nFaces, topology.nInternalFaces
        self.own = np.asarray(topology.owner, dtype=np.int64)
        self.nei = np.asarray(topology.neighbour, dtype=np.int64)
        self.faces = [np.asarray(f, dtype=np.int64) for f in topology.faces]
        lens = np.fromiter((f.size for f in self.faces), dtype=np.int64, count=self.nF)
        flat = np.concatenate(self.faces) if self.nF else np.zeros(0, dtype=np.int64)
        order = np.argsort(flat, kind='stable')                # point -> faces, CSR
        self._pf_face = np.repeat(np.arange(self.nF, dtype=np.int64), lens)[order]
        self._pf_off = np.zeros(topology.nPoints + 1, dtype=np.int64)
        np.cumsum(np.bincount(flat, minlength=topology.nPoints), out=self._pf_off[1:])
        # cell -> faces, CSR (a face belongs to its owner and, if internal, its neighbour)
        cell = np.concatenate([self.own, self.nei]) if self.nI else self.own
        fid = np.concatenate([np.arange(self.nF), np.arange(self.nI)]) if self.nI else np.arange(self.nF)
        o2 = np.argsort(cell, kind='stable')
        self._cf_face = fid[o2]
        self._cf_off = np.zeros(self.nC + 1, dtype=np.int64)
        np.cumsum(np.bincount(cell, minlength=self.nC), out=self._cf_off[1:])
        empty = [np.arange(p.startFace, p.startFace + p.nFaces) for p in topology.patches
                 if p.type == 'empty' and p.nFaces]
        self._empty = np.concatenate(empty) if empty else np.zeros(0, dtype=np.int64)
        self.points: Optional[np.ndarray] = None
        self.last_cells = 0
        self.last_faces = 0
        self._full(np.asarray(topology.points if points is None else points, dtype=np.float64))

    # -- geometry ----------------------------------------------------------------------------------
    def _full(self, points: np.ndarray) -> None:
        self.points = points.copy()
        self.Sf, self.Cf = face_geometry(points, self.faces)
        self.cEst = np.zeros((self.nC, 3))
        self.cc = np.zeros((self.nC, 3))
        self.vol = np.zeros(self.nC)
        self._cells(np.arange(self.nC))
        self.nonortho = np.zeros(self.nF)
        self.skew = np.zeros(self.nF)
        self._faces_quality(np.arange(self.nF))
        self.last_cells, self.last_faces = self.nC, self.nF

    def _cells(self, cells: np.ndarray) -> None:
        """Centre estimate, centre and volume of ``cells`` from the cached face geometry (all their faces current)."""
        nC = self.nC
        in_c = np.zeros(nC, dtype=bool)
        in_c[cells] = True
        f_own = np.nonzero(in_c[self.own])[0]
        f_nei = np.nonzero(in_c[self.nei])[0] if self.nI else np.zeros(0, dtype=np.int64)
        Sf, Cf = self.Sf, self.Cf
        cnt = np.bincount(self.own[f_own], minlength=nC) + np.bincount(self.nei[f_nei], minlength=nC)
        est = np.zeros((nC, 3))
        for d in range(3):
            est[:, d] = np.bincount(self.own[f_own], Cf[f_own, d], nC) + np.bincount(self.nei[f_nei], Cf[f_nei, d], nC)
        est[cells] /= np.maximum(cnt[cells], 1)[:, None]
        self.cEst[cells] = est[cells]
        e = self.cEst
        po = np.einsum('ij,ij->i', Sf[f_own], Cf[f_own] - e[self.own[f_own]])
        pn = np.einsum('ij,ij->i', Sf[f_nei], e[self.nei[f_nei]] - Cf[f_nei])
        v3 = np.bincount(self.own[f_own], po, nC) + np.bincount(self.nei[f_nei], pn, nC)
        pco = 0.75 * Cf[f_own] + 0.25 * e[self.own[f_own]]
        pcn = 0.75 * Cf[f_nei] + 0.25 * e[self.nei[f_nei]]
        cen = np.zeros((nC, 3))
        for d in range(3):
            cen[:, d] = np.bincount(self.own[f_own], po * pco[:, d], nC) + np.bincount(self.nei[f_nei], pn * pcn[:, d], nC)
        good = np.zeros(nC, dtype=bool)
        good[cells] = np.abs(v3[cells]) > _TINY
        cen[good] /= v3[good][:, None]
        fallback = np.zeros(nC, dtype=bool)
        fallback[cells] = ~good[cells]
        cen[fallback] = e[fallback]
        self.cc[cells] = cen[cells]
        self.vol[cells] = v3[cells] / 3.0

    def _faces_quality(self, faces: np.ndarray) -> None:
        own, Sf, Cf, cc = self.own[faces], self.Sf[faces], self.Cf[faces], self.cc
        internal = faces < self.nI
        fi, fb = faces[internal], faces[~internal]
        if fi.size:
            o, n = self.own[fi], self.nei[fi]
            d = cc[n] - cc[o]
            s = self.Sf[fi]
            md = np.linalg.norm(d, axis=1)
            ms = np.linalg.norm(s, axis=1)
            cosang = np.einsum('ij,ij->i', d, s) / np.maximum(md * ms, _TINY)
            self.nonortho[fi] = np.degrees(np.arccos(np.minimum(1.0, cosang)))
            sfd_o = np.abs(np.einsum('ij,ij->i', s, self.Cf[fi] - cc[o]))
            sfd_n = np.abs(np.einsum('ij,ij->i', s, cc[n] - self.Cf[fi]))
            inter = cc[o] + (sfd_o / np.maximum(sfd_o + sfd_n, _TINY))[:, None] * d
            self.skew[fi] = np.linalg.norm(self.Cf[fi] - inter, axis=1) / (md + ROOT_VSMALL)
        if fb.size:
            o = self.own[fb]
            s = self.Sf[fb]
            nrm = s / np.maximum(np.linalg.norm(s, axis=1), _TINY)[:, None]
            down = self.Cf[fb] - cc[o]
            dwall = nrm * np.einsum('ij,ij->i', nrm, down)[:, None]
            self.skew[fb] = (np.linalg.norm(self.Cf[fb] - (cc[o] + dwall), axis=1)
                             / (2.0 * np.linalg.norm(dwall, axis=1) + ROOT_VSMALL))
            self.nonortho[fb] = 0.0
        del own, Sf, Cf

    # -- the incremental update --------------------------------------------------------------------
    def moved_points(self, points: np.ndarray, tol: float = 0.0) -> np.ndarray:
        return np.nonzero(np.linalg.norm(points - self.points, axis=1) > tol)[0]

    def update(self, points, tol: float = 0.0) -> dict:
        """Quality of ``points`` (same topology); recomputes only what the moved points reach."""
        points = np.asarray(points, dtype=np.float64)
        moved = self.moved_points(points, tol)
        if moved.size:
            faces = np.unique(np.concatenate([self._pf_face[self._pf_off[p]:self._pf_off[p + 1]] for p in moved])) \
                if moved.size < self.top.nPoints else np.arange(self.nF)
            self.points = points.copy()
            sf, cf = face_geometry(points, [self.faces[i] for i in faces])
            self.Sf[faces], self.Cf[faces] = sf, cf
            cells = np.unique(np.concatenate([self.own[faces], self.nei[faces[faces < self.nI]]]))
            self._cells(cells)
            qfaces = np.unique(np.concatenate([self._cf_face[self._cf_off[c]:self._cf_off[c + 1]] for c in cells])) \
                if cells.size < self.nC else np.arange(self.nF)
            self._faces_quality(qfaces)
            self.last_cells, self.last_faces = int(cells.size), int(qfaces.size)
        else:
            self.last_cells = self.last_faces = 0
        return self.metrics()

    def metrics(self) -> dict:
        keep = np.ones(self.nF, dtype=bool)
        if self._empty.size:
            keep[self._empty] = False                # empty patches carry no skewness in checkMesh's 2D reading
        return {
            'max_non_orthogonality': float(self.nonortho[:self.nI].max()) if self.nI else 0.0,
            'skewness_proxy': float(self.skew[keep].max()) if keep.any() else 0.0,
            'min_volume': float(self.vol.min()) if self.nC else 0.0,
            'negative_volume_cells': int((self.vol <= 0.0).sum()),
        }


def full_metrics(topology, points) -> dict:
    """The same numbers from a fresh cache: the reference the incremental update is tested against."""
    return IncrementalMeshCheck(topology, points).metrics()
