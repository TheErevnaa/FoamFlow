"""Thin and sharp body geometry (WP2.11): what a mesh can and cannot resolve of a body's skin.

Three checks, none of which changes a mesh:

* ``thickness_report``: the thickness of the body across its surface (along the inward normal of each boundary face to
  the face on the opposite side), in cells of the cell that owns the face. A section thinner than ``min_cells`` cells has
  no cell between its two walls; ``tail_length`` is the length of the sharp tail (wedge) that is thinner than one cell.
* ``feature_edges``: the sharp edges of the skin (turn between two neighbouring boundary faces above ``feature_angle``,
  30 degrees by default, the same test as ``backends.has_sharp_edges``) and the sharpest one with its included angle: the
  trailing edge of a foil.
* ``capture_report``: whether a rebuilt mesh keeps the sharp edges of the one it replaced (position of every sharp edge,
  in cells). A body skin that a rebuild moves by more than half a cell at its tail has lost the tail.

``min_cells = 2`` is a numerical rule, not a physical constant: two walls need at least one cell between them to be two
walls; a section thinner than that is a warning (the user may still run it), not a refusal. Nothing here touches Qt or
CoreDB.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh import extract as ext

MIN_CELLS_ACROSS = 2.0
FEATURE_ANGLE = 30.0        # degrees of turn between two skin faces; backends.has_sharp_edges uses the same
CAPTURE_TOL_CELLS = 0.5     # a sharp edge may move this many cells in a rebuild


# ---------------------------------------------------------------------------------------------------------------------
# skin
# ---------------------------------------------------------------------------------------------------------------------

def _skin_faces(mesh, patches) -> np.ndarray:
    out = []
    for pn in patches:
        try:
            p = mesh.patch(pn)
        except Exception:
            p = None
        if p is not None and p.nFaces:
            out.append(np.arange(p.startFace, p.startFace + p.nFaces, dtype=np.int64))
    return np.concatenate(out) if out else np.zeros(0, dtype=np.int64)


def _skin_geometry(mesh, faces: np.ndarray):
    """(unit normals pointing into the body, centres, owner-cell sizes) of the skin faces."""
    sf, cf = ext.face_geometry(mesh.points, [mesh.faces[i] for i in faces])
    nrm = np.linalg.norm(sf, axis=1)
    unit = sf / np.where(nrm > 0, nrm, 1.0)[:, None]          # a boundary face's area vector points out of the fluid
    size = ext.cell_sizes(mesh)[np.asarray(mesh.owner)[faces]]
    return unit, cf, size


# ---------------------------------------------------------------------------------------------------------------------
# thickness
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class ThicknessReport:
    faces: int = 0
    min_cells: float = float('inf')                 # smallest thickness / owner cell size over the skin
    min_thickness: float = float('inf')
    where: Optional[list] = None                    # centre of the face of the smallest ratio
    thin_faces: int = 0                             # faces thinner than ``threshold`` cells
    tail_length: float = 0.0                        # extent of the thin faces along their longest bounding-box side
    threshold: float = MIN_CELLS_ACROSS
    warnings: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.warnings

    def facts(self) -> dict:
        return {'thin_faces': self.thin_faces, 'thin_min_cells': None if not np.isfinite(self.min_cells) else float(f'{self.min_cells:.4g}'),
                'thin_tail_length': float(f'{self.tail_length:.4g}')}


def thickness_samples(mesh, patches) -> tuple:
    """(face ids, thickness per face (nan = no face found on the other side), owner cell size per face)."""
    faces = _skin_faces(mesh, patches)
    if faces.size == 0:
        return faces, np.zeros(0), np.zeros(0)
    from scipy.spatial import cKDTree
    unit, cf, size = _skin_geometry(mesh, faces)
    reach = float((cf.max(axis=0) - cf.min(axis=0)).max())
    tree = cKDTree(cf)
    thick = np.full(faces.size, np.nan)
    for i in range(faces.size):
        cand = np.asarray(tree.query_ball_point(cf[i], reach), dtype=np.int64)
        cand = cand[cand != i]
        if cand.size == 0:
            continue
        d = cf[cand] - cf[i]
        along = d @ unit[i]
        perp = np.linalg.norm(d - along[:, None] * unit[i], axis=1)
        ok = (along > 0.0) & (unit[cand] @ unit[i] < -0.2) & (perp <= np.maximum(size[cand], size[i]))
        if ok.any():
            thick[i] = float(along[ok].min())
    return faces, thick, size


def thickness_report(mesh, patches, min_cells: float = MIN_CELLS_ACROSS, name: str = '') -> ThicknessReport:
    """Where the body is thinner than ``min_cells`` cells (see the module doc)."""
    rep = ThicknessReport(threshold=min_cells)
    faces, thick, size = thickness_samples(mesh, patches)
    rep.faces = int(faces.size)
    good = np.isfinite(thick) & (size > 0)
    if not good.any():
        return rep
    ratio = np.full(faces.size, np.inf)
    ratio[good] = thick[good] / size[good]
    k = int(np.argmin(ratio))
    rep.min_cells, rep.min_thickness = float(ratio[k]), float(thick[k])
    sf, cf = ext.face_geometry(mesh.points, [mesh.faces[i] for i in faces])
    rep.where = [float(v) for v in cf[k]]
    thin = ratio < min_cells
    rep.thin_faces = int(thin.sum())
    if thin.any():
        p = cf[ratio < 1.0] if (ratio < 1.0).any() else cf[thin]
        rep.tail_length = float((p.max(axis=0) - p.min(axis=0)).max()) if (ratio < 1.0).any() else 0.0
        who = f'Body {name} ' if name else 'The body '
        rep.warnings.append(
            f'{who}is thinner than {min_cells:g} cells across in {rep.thin_faces} of {rep.faces} skin faces '
            f'(thinnest {rep.min_cells:.2g} cells, {rep.min_thickness:.3g} m, near '
            f'({rep.where[0]:.3g}, {rep.where[1]:.3g}, {rep.where[2]:.3g})); the mesh holds no cell between its two walls '
            f'there'
            + (f', over {rep.tail_length:.3g} m of tail thinner than one cell' if rep.tail_length > 0 else '')
            + '. Refine the mesh around the body or accept that the tail is not resolved.')
    return rep


# ---------------------------------------------------------------------------------------------------------------------
# sharp edges
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class FeatureEdges:
    mid: np.ndarray                 # (n, 3) edge midpoints
    turn: np.ndarray                # (n,) degrees between the two face normals
    size: np.ndarray                # (n,) owner cell size

    @property
    def count(self) -> int:
        return int(self.turn.size)

    def sharpest(self) -> Optional[tuple]:
        """(midpoint, turn, included angle in degrees) of the sharpest edge, or None."""
        if not self.turn.size:
            return None
        k = int(np.argmax(self.turn))
        return self.mid[k], float(self.turn[k]), float(180.0 - self.turn[k])


def feature_edges(mesh, patches, angle: float = FEATURE_ANGLE) -> FeatureEdges:
    """Sharp edges of the skin: edges shared by two skin faces whose normals turn by more than ``angle`` degrees."""
    faces = _skin_faces(mesh, patches)
    empty = FeatureEdges(np.zeros((0, 3)), np.zeros(0), np.zeros(0))
    if faces.size == 0:
        return empty
    unit, cf, size = _skin_geometry(mesh, faces)
    pts = np.asarray(mesh.points)
    second, ea, eb = {}, [], []
    edge_of = {}
    for loc, f in enumerate(faces):
        v = np.asarray(mesh.faces[f], dtype=np.int64)
        for a, b in zip(v, np.roll(v, -1)):
            key = (int(min(a, b)), int(max(a, b)))
            if key in edge_of:
                ea.append(edge_of[key])
                eb.append(loc)
                second[len(ea) - 1] = key
            else:
                edge_of[key] = loc
    if not ea:
        return empty
    ea, eb = np.asarray(ea), np.asarray(eb)
    cosang = np.clip((unit[ea] * unit[eb]).sum(axis=1), -1.0, 1.0)
    turn = np.degrees(np.arccos(cosang))
    keep = turn > angle
    keys = [second[i] for i in np.flatnonzero(keep)]
    mid = np.array([(pts[a] + pts[b]) / 2.0 for a, b in keys]) if keys else np.zeros((0, 3))
    return FeatureEdges(mid, turn[keep], np.minimum(size[ea[keep]], size[eb[keep]]))


# ---------------------------------------------------------------------------------------------------------------------
# capture across a rebuild
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class CaptureReport:
    before: int = 0
    after: int = 0
    worst_cells: float = 0.0            # largest distance from a sharp edge of the old skin to a sharp edge of the new one
    lost: int = 0                       # edges of the old skin with no sharp edge of the new skin within tol
    tol: float = CAPTURE_TOL_CELLS
    problems: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def facts(self) -> dict:
        return {'feature_edges_before': self.before, 'feature_edges_after': self.after,
                'feature_edges_lost': self.lost, 'feature_edge_shift_cells': float(f'{self.worst_cells:.3g}')}


def capture_report(before_mesh, after_mesh, patches, angle: float = FEATURE_ANGLE,
                   tol_cells: float = CAPTURE_TOL_CELLS) -> CaptureReport:
    """Does ``after_mesh`` keep the sharp edges of ``before_mesh``'s skin (same patches, same moment)?"""
    from scipy.spatial import cKDTree
    b, a = feature_edges(before_mesh, patches, angle), feature_edges(after_mesh, patches, angle)
    rep = CaptureReport(before=b.count, after=a.count, tol=tol_cells)
    if not b.count:
        return rep
    if not a.count:
        rep.lost = b.count
        rep.worst_cells = float('inf')
    else:
        dist, _ = cKDTree(a.mid).query(b.mid)
        cells = dist / np.where(b.size > 0, b.size, 1.0)
        rep.worst_cells = float(cells.max())
        rep.lost = int((cells > tol_cells).sum())
    if rep.lost:
        rep.problems.append(f'the rebuilt mesh lost {rep.lost} of {b.count} sharp edges of the body skin (the worst '
                            f'moved {rep.worst_cells:.2g} cells, more than {tol_cells:g}): the tail is not captured')
    return rep


def preview_warnings(mesh, bodies, min_cells: float = MIN_CELLS_ACROSS) -> list:
    """Thickness warnings of every body of ``bodies`` (BodySpec) on ``mesh``; never raises."""
    out = []
    for b in bodies:
        try:
            out.extend(thickness_report(mesh, b.patches, min_cells, b.name).warnings)
        except Exception:
            continue
    return out
