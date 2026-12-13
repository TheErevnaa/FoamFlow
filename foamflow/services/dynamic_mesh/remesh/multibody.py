"""Several moving bodies in one remesh (WP3.2, complication C3).

Three things are tracked from event to event:

* **body identity**: the protected cellZone and pointZone of each body, as the rigid-body solver reads them. After an event
  every body must still own a non-empty cellZone and pointZone, the cellZones of two bodies must not share a cell or touch
  across a face, and each body's patch faces must lie in its own zone. A body's zone centroid may not jump by more than the
  body can have travelled (``max_jump``).
* **skin points**: the points of the ``region_inner`` interface move with the body. With one body they are its skin; with
  several they are shared out per *connected piece of the interface* (``assign_skin``), not point by point. A point-by-point
  nearest-neighbour rule hands a point to the wrong body when the two interfaces come within a cell of each other.
* **window parts**: the connected pieces of the window and the bodies each holds. Two bodies in one part merged; one part
  that held two bodies and now has them in separate parts split (``part_transition``).

Nothing here touches Qt or CoreDB. The thin-geometry checks (WP2.11) are in ``thin_geometry.py``.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy import sparse
from scipy.sparse.csgraph import connected_components

STATE_FILE = 'multibody_state.json'

#: With no ``max_jump`` from the caller, a zone centroid may move at most this many zone extents between two events. The
#: event spacing keeps a body well inside its buffer (a fraction of the zone), so a larger jump means the zone is not the
#: body's (a swap with a body further away than this is caught here; a nearer swap by the patch-face check).
DEFAULT_JUMP = 2.0


# ---------------------------------------------------------------------------------------------------------------------
# geometry helpers
# ---------------------------------------------------------------------------------------------------------------------

def _cell_points(mesh, cells) -> np.ndarray:
    """Distinct point ids of ``cells`` (through the faces they own or neighbour)."""
    cells = np.asarray(cells, dtype=np.int64)
    if cells.size == 0:
        return np.zeros(0, dtype=np.int64)
    inset = np.zeros(mesh.nCells, dtype=bool)
    inset[cells] = True
    own = np.asarray(mesh.owner)
    nei = np.asarray(mesh.neighbour)
    sel = inset[own].copy()
    sel[:nei.size] |= inset[nei]
    ids = np.flatnonzero(sel)
    if ids.size == 0:
        return np.zeros(0, dtype=np.int64)
    return np.unique(np.concatenate([np.asarray(mesh.faces[i], dtype=np.int64) for i in ids]))


def zone_centroid(mesh, cells) -> Optional[np.ndarray]:
    """Mean of the points of ``cells`` (the protected zone of a body); None for an empty zone."""
    pts = _cell_points(mesh, cells)
    if pts.size == 0:
        return None
    return np.asarray(mesh.points)[pts].mean(axis=0)


def zone_extent(mesh, cells) -> float:
    """Largest side of the bounding box of the zone's points."""
    pts = _cell_points(mesh, cells)
    if pts.size == 0:
        return 0.0
    p = np.asarray(mesh.points)[pts]
    return float((p.max(axis=0) - p.min(axis=0)).max())


def _patch_faces(mesh, name: str) -> np.ndarray:
    try:
        p = mesh.patch(name)
    except Exception:
        return np.zeros(0, dtype=np.int64)
    if p is None or not p.nFaces:
        return np.zeros(0, dtype=np.int64)
    return np.arange(p.startFace, p.startFace + p.nFaces, dtype=np.int64)


def zones_touch(mesh, a_cells, b_cells) -> bool:
    """True when the two cell sets share a cell or a face (zones of different bodies must not)."""
    a = np.asarray(a_cells, dtype=np.int64)
    b = np.asarray(b_cells, dtype=np.int64)
    if a.size == 0 or b.size == 0:
        return False
    if np.intersect1d(a, b).size:
        return True
    lab = np.zeros(mesh.nCells, dtype=np.int8)
    lab[a] = 1
    lab[b] = 2
    nI = np.asarray(mesh.neighbour).size
    lo, ln = lab[np.asarray(mesh.owner)[:nI]], lab[np.asarray(mesh.neighbour)]
    return bool((((lo == 1) & (ln == 2)) | ((lo == 2) & (ln == 1))).any())


# ---------------------------------------------------------------------------------------------------------------------
# skin points per body
# ---------------------------------------------------------------------------------------------------------------------

def surface_pieces(faces, n_points: int) -> list:
    """Connected pieces of a set of faces (faces sharing a point are one piece): a list of point-id arrays."""
    faces = [np.asarray(f, dtype=np.int64) for f in faces]
    if not faces:
        return []
    ids = np.unique(np.concatenate(faces))
    local = np.full(max(n_points, int(ids.max()) + 1), -1, dtype=np.int64)
    local[ids] = np.arange(ids.size)
    rows, cols = [], []
    for f in faces:
        loc = local[f]
        rows.append(loc)
        cols.append(np.roll(loc, -1))
    r, c = np.concatenate(rows), np.concatenate(cols)
    g = sparse.coo_matrix((np.ones(r.size), (r, c)), shape=(ids.size, ids.size))
    n, lab = connected_components(g, directed=False)
    return [ids[lab == k] for k in range(n)]


def assign_skin(points: np.ndarray, skin_faces, owners: dict) -> tuple:
    """Share the interface points out to the bodies, one connected piece at a time.

    ``owners`` is {body: protected point ids}; ``skin_faces`` the faces of the ``region_inner`` interface. Each piece goes to
    the body that most of its points are nearest to, and every point of the piece goes with it. Returns
    ({body: skin point ids}, ambiguous) where ``ambiguous`` lists the pieces whose points are nearest to more than one body
    (the bodies' interfaces touch: the zone rules should have stopped that earlier)."""
    from scipy.spatial import cKDTree
    names = [n for n in owners if len(owners[n])]
    out = {n: np.zeros(0, dtype=np.int64) for n in owners}
    ambiguous = []
    if not names:
        return out, ambiguous
    pieces = surface_pieces(skin_faces, len(points))
    if not pieces:
        return out, ambiguous
    allp = np.concatenate([np.asarray(owners[n], dtype=np.int64) for n in names])
    lab = np.concatenate([np.full(len(owners[n]), i) for i, n in enumerate(names)])
    tree = cKDTree(np.asarray(points)[allp])
    got = {n: [] for n in names}
    for pts in pieces:
        _, nn = tree.query(np.asarray(points)[pts])
        votes = np.bincount(lab[nn], minlength=len(names))
        best = int(votes.argmax())
        if (votes > 0).sum() > 1:
            ambiguous.append({'points': int(pts.size), 'votes': {names[i]: int(v) for i, v in enumerate(votes) if v}})
        got[names[best]].append(pts)
    for n, parts in got.items():
        if parts:
            out[n] = np.unique(np.concatenate(parts))
    return out, ambiguous


# ---------------------------------------------------------------------------------------------------------------------
# window parts: merge and split
# ---------------------------------------------------------------------------------------------------------------------

INNER_SIDE_PATCHES = ('region_inner',)      # assemble.REGION_SIDE_INNER: the window's side of the body interface


def window_parts(mesh, window_cells, protected: dict, points: Optional[dict] = None) -> list:
    """Connected pieces of the window, each as the sorted tuple of bodies it surrounds.

    A body belongs to a piece when the piece owns faces of the body's interface (``region_inner``, whose points are in the
    body's ``points`` pointZone, {body: point ids}), or, for a body released into the window, when its protected cells
    (``protected`` = {body: cell ids}) are in the piece. A piece holding no body (a seam-absorbing piece) is ``()``."""
    cells = np.asarray(window_cells, dtype=np.int64)
    if cells.size == 0:
        return []
    inwin = np.zeros(mesh.nCells, dtype=bool)
    inwin[cells] = True
    own = np.asarray(mesh.owner)
    nei = np.asarray(mesh.neighbour)
    nI = nei.size
    sel = inwin[own[:nI]] & inwin[nei]
    g = sparse.coo_matrix((np.ones(int(sel.sum())), (own[:nI][sel], nei[sel])), shape=(mesh.nCells, mesh.nCells))
    _, lab = connected_components(g, directed=False)
    lab = np.where(inwin, lab, -1)
    parts = sorted({int(v) for v in lab[cells]})
    held = {p: set() for p in parts}
    for body, pc in protected.items():                     # released: the body's cells are window cells
        pc = np.asarray(pc, dtype=np.int64)
        for v in np.unique(lab[pc][lab[pc] >= 0]) if pc.size else ():
            held[int(v)].add(body)
    for body, pc in protected.items():                     # a protected zone that touches the window across a face
        pc = np.asarray(pc, dtype=np.int64)
        if pc.size:
            isb = np.zeros(mesh.nCells, dtype=bool)
            isb[pc] = True
            for v in np.concatenate([lab[nei[isb[own[:nI]] & inwin[nei]]], lab[own[:nI][isb[nei] & inwin[own[:nI]]]]]):
                held[int(v)].add(body)
    if points:
        for pn in INNER_SIDE_PATCHES:
            f = _patch_faces(mesh, pn)
            for fid in f:
                v = int(lab[own[fid]])
                if v < 0:
                    continue
                fp = np.asarray(mesh.faces[fid], dtype=np.int64)
                for body, pz in points.items():
                    if np.isin(fp, pz).any():
                        held[v].add(body)
    return sorted(tuple(sorted(held[p])) for p in parts)


def part_transition(before: list, after: list) -> str:
    """'merge', 'split', 'merge+split' or '' for two ``window_parts`` results.

    Merge: some part after holds two bodies that were in different parts before. Split: bodies that shared a part before
    are in different parts after."""
    if not before or not after:
        return ''
    where_b = {b: i for i, part in enumerate(before) for b in part}
    where_a = {b: i for i, part in enumerate(after) for b in part}
    shared = [b for b in where_b if b in where_a]
    merged = split = False
    for i, x in enumerate(shared):
        for y in shared[i + 1:]:
            was, now = where_b[x] == where_b[y], where_a[x] == where_a[y]
            merged |= (not was) and now
            split |= was and (not now)
    return '+'.join(k for k, v in (('merge', merged), ('split', split)) if v)


# ---------------------------------------------------------------------------------------------------------------------
# identity
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class IdentityReport:
    problems: list = field(default_factory=list)
    centroids: dict = field(default_factory=dict)       # body -> [x, y, z]
    cells: dict = field(default_factory=dict)           # body -> protected cell count
    points: dict = field(default_factory=dict)          # body -> pointZone size
    ambiguous: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def facts(self) -> dict:
        return {'bodies': len(self.cells), 'identity_ok': self.ok,
                'body_zone_cells': dict(self.cells), 'body_zone_points': dict(self.points)}


def identity_report(mesh, bodies, previous: Optional[dict] = None, max_jump: Optional[float] = None) -> IdentityReport:
    """Check the body zones stored on ``mesh`` (``protected_<body>`` cellZone and ``protected_<body>_points`` pointZone).

    ``previous`` is {body: centroid} of the event before; ``max_jump`` the largest distance a centroid may have moved
    since (m). With ``previous`` and no ``max_jump`` the limit is ``DEFAULT_JUMP`` zone extents."""
    rep = IdentityReport()
    cz = {b.name: np.asarray(mesh.cellZones.get(f'protected_{b.name}', []), dtype=np.int64) for b in bodies}
    pz = {b.name: np.asarray(mesh.pointZones.get(f'protected_{b.name}_points', []), dtype=np.int64) for b in bodies}
    for b in bodies:
        n = b.name
        rep.cells[n], rep.points[n] = int(cz[n].size), int(pz[n].size)
        if not cz[n].size:
            rep.problems.append(f'body {n}: its protected cellZone is empty')
            continue
        if not pz[n].size:
            rep.problems.append(f'body {n}: its protected pointZone is empty')
        c = zone_centroid(mesh, cz[n])
        rep.centroids[n] = [float(v) for v in c]
        # every face of the body's patches belongs to a cell of its own zone
        inz = np.zeros(mesh.nCells, dtype=bool)
        inz[cz[n]] = True
        own = np.asarray(mesh.owner)
        bad = 0
        pts_of_patch = []
        for pn in b.patches:
            f = _patch_faces(mesh, pn)
            if f.size:
                bad += int((~inz[own[f]]).sum())
                pts_of_patch.append(np.concatenate([np.asarray(mesh.faces[i], dtype=np.int64) for i in f]))
        if bad:
            rep.problems.append(f'body {n}: {bad} faces of its patches are not in its protected zone')
        if pts_of_patch and pz[n].size:
            missing = np.setdiff1d(np.unique(np.concatenate(pts_of_patch)), pz[n]).size
            if missing:
                rep.problems.append(f'body {n}: {missing} points of its patches are not in its pointZone')
    names = [b.name for b in bodies]
    for i, x in enumerate(names):
        for y in names[i + 1:]:
            if zones_touch(mesh, cz[x], cz[y]):
                rep.problems.append(f'bodies {x} and {y}: protected zones share a cell or a face')
            if np.intersect1d(pz[x], pz[y]).size:
                rep.problems.append(f'bodies {x} and {y}: pointZones share points')
    if previous:
        for n, c in rep.centroids.items():
            if n not in previous:
                continue
            jump = float(np.linalg.norm(np.asarray(c) - np.asarray(previous[n])))
            lim = max_jump if max_jump is not None else DEFAULT_JUMP * max(zone_extent(mesh, cz[n]), 0.0)
            if lim > 0.0 and jump > lim:
                rep.problems.append(f'body {n}: its zone moved {jump:.4g} m since the last event, more than {lim:.4g} m '
                                    f'(zones swapped or the wrong cells carried)')
    return rep


# ---------------------------------------------------------------------------------------------------------------------
# persisted state and the event audit
# ---------------------------------------------------------------------------------------------------------------------

def load_state(remesh_dir: str) -> dict:
    try:
        with open(os.path.join(remesh_dir, STATE_FILE), 'r', encoding='utf-8') as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(remesh_dir: str, state: dict) -> None:
    try:
        os.makedirs(remesh_dir, exist_ok=True)
        from foamflow.core_utils.atomic_io import atomic_write_text  # FA-A61-2: no half file
        atomic_write_text(os.path.join(remesh_dir, STATE_FILE), json.dumps(state))
    except OSError:
        pass


def audit_event(remesh_dir: str, mesh, bodies, window_cells=None, max_jump: Optional[float] = None,
                commit: bool = True) -> tuple:
    """Identity check and window-part bookkeeping for the candidate ``mesh`` (zones already on it).

    Returns (facts for the event record, problems). With one body the facts are empty and nothing is checked: there is
    nothing to confuse. ``commit`` stores the centroids and parts as the reference of the next event; the caller commits
    only for an accepted candidate (a rejected one must not move the reference)."""
    if len(bodies) < 2:
        return {}, []
    state = load_state(remesh_dir)
    rep = identity_report(mesh, bodies, state.get('centroids'), max_jump)
    facts = rep.facts()
    prot = {b.name: np.asarray(mesh.cellZones.get(f'protected_{b.name}', []), dtype=np.int64) for b in bodies}
    pts = {b.name: np.asarray(mesh.pointZones.get(f'protected_{b.name}_points', []), dtype=np.int64) for b in bodies}
    parts = window_parts(mesh, window_cells, prot, pts) if window_cells is not None else []
    before = [tuple(p) for p in state.get('parts', [])]
    facts['window_parts'] = [list(p) for p in parts]
    facts['part_transition'] = part_transition(before, parts)
    if commit and rep.ok:
        save_state(remesh_dir, {'centroids': rep.centroids, 'parts': [list(p) for p in parts]})
    return facts, list(rep.problems)


# ---------------------------------------------------------------------------------------------------------------------
# body-body gap refinement as a local box (twofold, 2026-11-03)
# ---------------------------------------------------------------------------------------------------------------------
# ``gapLevelIncrement`` is written on EVERY surface of the snappy request, so a narrow body-body gap lifted the whole of
# both bodies one level (t3-two.plain.approach-g2 event 4: window 16,363 cells -> 102,818). For a gap between two bodies the
# refinement belongs only in the cells around the gap: the window cells within (gap + EXTRA_CELLS local cells) of the
# midpoints of the face pairs that are closer than ``gap_cells`` local cells get a target size one level finer.

NO_WINDOW = 'nowindow:'   # prefix of the event refusal when two bodies' interface layers are closer than the lattice resolves
EXTRA_CELLS = 1.0       # margin beyond the gap, in local cells, on each side
FOCUS_CELLS = 2.0       # only the face pairs closer than this many local cells set the box: halving the size gives them 4


def body_gap_refinement(boundary, sizes, centres, csizes, gap_cells: float, inner: str = 'inner',
                        outer: str = 'outer') -> Optional[dict]:
    """``{'body_gap': cells, 'wall_gap': cells or None, 'csizes': new target sizes, 'flagged': n}`` or None when the
    boundary has fewer than two bodies. ``csizes`` is ``csizes`` with the cells around the narrow body-body gap halved."""
    from foamflow.services.dynamic_mesh.remesh import sizing
    from scipy.spatial import cKDTree
    sizes = np.asarray(sizes, dtype=float)
    inner_ids = np.array([i for p in boundary.patches if p.name == inner for i in range(p.startFace, p.startFace + p.nFaces)],
                         dtype=np.int64)
    if inner_ids.size == 0:
        return None
    comp = sizing._components(boundary, inner_ids)
    if len(np.unique(comp)) < 2:
        return None
    ci = sizing._face_centres(boundary, inner_ids)
    wall_ids = np.array([i for p in boundary.patches if p.type == 'wall' and p.name not in (inner, outer)
                         for i in range(p.startFace, p.startFace + p.nFaces)], dtype=np.int64)
    wall_gap = None
    if wall_ids.size:
        cw = sizing._face_centres(boundary, wall_ids)
        d, j = cKDTree(cw).query(ci)
        wall_gap = float((d / np.maximum(sizes[inner_ids], sizes[wall_ids[j]])).min())
    body_gap, mids, reach = None, [], []
    for k in np.unique(comp):
        mine = comp == k
        d, j = cKDTree(ci[~mine]).query(ci[mine])
        sc = np.maximum(sizes[inner_ids[mine]], sizes[inner_ids[~mine][j]])
        r = d / sc
        v = float(r.min())
        body_gap = v if body_gap is None else min(body_gap, v)
        sel = r < min(gap_cells, FOCUS_CELLS)
        if sel.any():
            mids.append(0.5 * (ci[mine][sel] + ci[~mine][j[sel]]))
            reach.append(d[sel] + EXTRA_CELLS * sc[sel])
    new = np.array(csizes, dtype=float, copy=True)
    flagged = 0
    if mids:
        mid = np.concatenate(mids)
        rch = np.concatenate(reach)
        dd, jj = cKDTree(mid).query(np.asarray(centres, dtype=float))
        near = dd <= rch[jj] / 2.0
        new[near] = new[near] / 2.0
        flagged = int(near.sum())
    return {'body_gap': body_gap, 'wall_gap': wall_gap, 'csizes': new, 'flagged': flagged}
