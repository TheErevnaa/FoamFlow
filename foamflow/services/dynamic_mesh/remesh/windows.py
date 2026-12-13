"""Bounded windows (WORLD_CLASS_PLAN WP2.3): release of the fine trail, the total-cell budget and the per-event
window report. Pure numpy; no file system except the small run ledger, no OpenFOAM.

Why windows grow
----------------
On a mesh that already has non-conformal interfaces, the window of an event is the earlier region (plus the cells a
grown window takes, ``steps.RealRemeshSteps._grow_restitch``). Its fine interior is kept (S1, ``sizing``): every old
window cell finer than the background becomes a refinement box of the rebuild. A body that travels leaves a trail of
fine cells behind it; the next event keeps that trail as it keeps everything else, and the rebuilt box cover is
larger than the cells it covers (bins are refined whole). The cell count therefore only goes up (measured: B03
mesh-only 30,120 -> 122,785 cells; PHASE7_VALIDATION).

What this module does
---------------------
* ``release_sizes``: window cells farther than the release radius from the body are returned to the background
  sizing, one refinement level per event. The radius is ``window_release_distance`` x outerDistance, but never
  below ``grow_target x (1 + hysteresis) x outerDistance``: a growing window takes the cells within
  ``grow_target x outerDistance`` of the body, so a cell that has just been taken in cannot be released by the same
  event (hysteresis band; without it a cell would be refined by the growth and coarsened by the release on
  alternate events). The coarse cells stay in the window; only their sizing is released.
* ``budget_message``: the named ``budget:`` stop for the total-cell limit.
* ``window_report``: cells before / after, window cells, total growth against the cell count at the first event.
"""
from __future__ import annotations

import json
import os
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh import sizing

BUDGET_STOP = 'budget'
LEDGER_NAME = 'windows.json'
DEFAULT_HYSTERESIS = 0.25


def effective_release_radius(outer_distance: Optional[float], distance_factor: float,
                             hysteresis: float = DEFAULT_HYSTERESIS, grow_target: float = 2.0) -> Optional[float]:
    """Release radius in metres, or None when releasing is off.

    ``distance_factor`` is in outerDistances; ``<= 0`` (the default) is off. The result is never inside the band
    the growing window fills: ``grow_target x (1 + hysteresis)`` outerDistances."""
    if not outer_distance or outer_distance <= 0 or not distance_factor or distance_factor <= 0:
        return None
    factor = max(float(distance_factor), float(grow_target) * (1.0 + max(0.0, float(hysteresis))))
    return float(factor * outer_distance)


def distance_to_body(centres, body_points) -> np.ndarray:
    """Distance of each cell centre to the nearest body point (inf without body points)."""
    c = np.asarray(centres, dtype=float).reshape(-1, 3)
    b = np.asarray(body_points, dtype=float).reshape(-1, 3)
    if len(b) == 0:
        return np.full(len(c), np.inf)
    from scipy.spatial import cKDTree
    return cKDTree(b).query(c)[0]


def release_sizes(centres, sizes, body_points, radius: Optional[float], bg: float, levels: int = 1):
    """``(sizes', report)``: the sizes of the old window cells with the far fine ones coarsened.

    A cell farther than ``radius`` from every body point whose level (``sizing.size_levels``) is above 0 moves down
    ``levels`` levels (never below the background). Cells within the radius, and cells already at the background,
    are untouched, so the result is never finer than the input anywhere. ``radius`` None: nothing is released.
    ``report``: ``fine_cells`` (level > 0 before), ``released_cells`` (coarsened), ``dropped_to_background`` (reached
    level 0), ``radius``.
    """
    s = np.asarray(sizes, dtype=float).copy()
    lv = sizing.size_levels(s, bg)
    rep = {'fine_cells': int((lv > 0).sum()), 'released_cells': 0, 'dropped_to_background': 0,
           'radius': float(radius) if radius else 0.0}
    if radius is None or radius <= 0 or not rep['fine_cells']:
        return s, rep
    far = (distance_to_body(centres, body_points) > radius) & (lv > 0)
    new_lv = np.maximum(lv - max(1, int(levels)), 0)
    s[far] = bg / 2.0 ** new_lv[far]
    rep['released_cells'] = int(far.sum())
    rep['dropped_to_background'] = int((far & (new_lv == 0)).sum())
    return s, rep


SLAB_BASE_KEY = 'slabBaseFromInterface'
STRATEGY_KEY = 'strategyInterfaces'


def slab_base_levels(levels: dict, cap_patches, extra=None, interface_names=('outer',)) -> dict:
    """``levels'``: the 2D slab's cap patches lowered to the level of the outer interface's own size.

    The cap patches' level (``round(log2(bg / median cap face size))``) is the refinement level of the whole slab box
    (``backends.lateral_surface``) and the level below which no interior box is kept. A window that has grown over a
    body's swept path has a median cap face as fine as the cells beside the body, so the whole bounding box was
    rebuilt at that size: ladder t2-box.L.oscillate, window of 1886 old cells graded 0.06 to 0.5 m rebuilt as 1898
    cells of 0.125 m everywhere out to the interface (replay of that request: 1120 cells with the box at the outer
    interface's level, the near-body 0.03 and 0.06 m cells unchanged). With the slab at the retained mesh's size at
    the interface the graded sizes come from the interior boxes (``sizing.interior_levels``).

    ``extra`` is the per-interface extra levels already added to ``levels`` (``interface_levels`` and a recovery
    strategy): they refine the interface surface and must not lower-bound the slab, so they are subtracted. Levels of
    other patches, and a request without an outer interface patch or without caps, come back unchanged."""
    caps = set(cap_patches or ())
    outer = []
    for n, lv in levels.items():
        i = n.rfind('__c')
        base = n[:i] if i > 0 and n[i + 3:].isdigit() else n
        if base in interface_names:
            outer.append(int(lv) - int((extra or {}).get(base, 0)))
    if not caps or not outer:
        return dict(levels)
    low = max(0, min(outer))
    return {n: (min(int(lv), low) if n in caps else lv) for n, lv in levels.items()}


def slab_base_wanted(turned: bool) -> bool:
    """Whether the rebuild lowers its slab to the outer interface's level (``slab_base_levels``).

    Not for a body that has turned (``body_rotation`` found a rotation since the run started). The lowered slab is a
    cell saving for a body that travels and leaves a trail; a body turning about a pivot sweeps a compact disc and has
    no trail to save on. Measured on t2-wing.L.rotate (foil turning in place, window release 3): with the slab lowered
    the outer interface failed its coverage check at every event from the fourth (0.979 against 0.995) and event 6,
    the foil at 86 degrees, reached 65.1 / 71 / 104 / 122 degrees of non-orthogonality on every candidate (the run
    stopped on "quality: no remedy left"); with the slab at the cap level the same rung accepted 9 of 9 events
    without one coverage retry."""
    return not turned


def failed_interfaces(coverage) -> str:
    """Comma list of the interface patches ('inner', 'outer') whose coverage check failed, '' when none did.

    ``coverage`` is ``RealRemeshSteps.last_coverage`` (``{'interface': 'nonConformal_outer|region_outer', 'ok': bool}``).
    Backend strategy 1 (a finer interface) is then applied to these alone: the recovery of a coverage failure used to
    refine both whole interfaces, which rebuilt a 1184-cell window as 1920 cells (refining the one failing interface:
    1447) and made every later event of an oscillating body larger (t2-box.L.oscillate 1.79x)."""
    bad = set()
    for c in coverage or ():
        if c.get('ok', True):
            continue
        name = str(c.get('interface', ''))
        for side in ('inner', 'outer'):
            if side in name:
                bad.add(side)
    return ','.join(s for s in ('inner', 'outer') if s in bad)


def budget_message(total_cells: int, limit: int, time_name: str = '', when: str = 'would hold') -> str:
    """Text of the named ``budget:`` stop, '' when ``limit`` is off (<= 0) or not exceeded."""
    if not limit or limit <= 0 or total_cells <= limit:
        return ''
    at = f' at t={time_name}' if time_name else ''
    return (f'{BUDGET_STOP}: the mesh {when} {int(total_cells)} cells, above the total-cell limit {int(limit)}{at}; '
            'raise the limit, release more of the trail (window release distance) or coarsen the sizing, then resume')


def window_report(cells_before: int, cells_after: int, window_cells: int, rebuilt_cells: int,
                  initial_cells: Optional[int] = None, released: Optional[dict] = None) -> dict:
    """Flat window-size facts for the event record."""
    out = {'cells_before': int(cells_before), 'cells_after': int(cells_after), 'window_cells': int(window_cells),
           'rebuilt_cells': int(rebuilt_cells), 'cells_delta': int(cells_after) - int(cells_before)}
    if initial_cells:
        out['initial_cells'] = int(initial_cells)
        out['total_growth'] = float(cells_after) / float(initial_cells)
    if released and released.get('radius'):
        out['release_radius'] = float(released['radius'])
        out['release_fine_cells'] = int(released['fine_cells'])
        out['release_released_cells'] = int(released['released_cells'])
        out['release_to_background'] = int(released['dropped_to_background'])
    return out


def initial_cells(remesh_dir: str, current: int) -> int:
    """Cell count of the mesh at the first event of the run, kept in ``<remesh_dir>/windows.json`` (written once,
    so a resumed run measures its growth against the same start)."""
    path = os.path.join(remesh_dir, LEDGER_NAME)
    try:
        with open(path, encoding='utf-8') as fh:
            n = int(json.load(fh)['initial_cells'])
        if n > 0:
            return n
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        os.makedirs(remesh_dir, exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump({'initial_cells': int(current)}, fh)
        os.replace(tmp, path)
    except OSError:
        pass
    return int(current)


FIELD_NAME = 'original_sizes.npz'


def original_size_field(remesh_dir: str, centres, sizes):
    """``(centres, sizes)`` of the case's own mesh as the run started, kept in ``<remesh_dir>/original_sizes.npz``
    (written once from the arguments when absent): the sizing the case asked for. A rebuild that took the previous
    rebuild's cell sizes as its target compounded (every rebuild came out about 1.4x finer than the region it replaced);
    the target of the interior is this field sampled at the cell, never the last rebuild's cells."""
    path = os.path.join(remesh_dir, FIELD_NAME)
    try:
        with np.load(path) as z:
            c, s = np.asarray(z['centres'], dtype=float), np.asarray(z['sizes'], dtype=float)
        if len(c) and len(c) == len(s):
            return c, s, False
    except (OSError, ValueError, KeyError):
        pass
    c, s = np.asarray(centres, dtype=float), np.asarray(sizes, dtype=float)
    try:
        os.makedirs(remesh_dir, exist_ok=True)
        tmp = path + '.tmp.npz'
        np.savez(tmp, centres=c, sizes=s)
        os.replace(tmp, path)
    except OSError:
        pass
    return c, s, True


def sample_sizes(field_centres, field_sizes, points):
    """Size of the nearest cell of the field at every point."""
    from scipy.spatial import cKDTree
    return np.asarray(field_sizes)[cKDTree(field_centres).query(np.asarray(points, dtype=float))[1]]


BODY_NAME = 'original_body.json'


def body_displacement(remesh_dir: str, centroid) -> np.ndarray:
    """Displacement of the body's point cloud centroid since the run started (3,). The first call of a run keeps
    ``centroid`` in ``<remesh_dir>/original_body.json`` (written once, like ``original_size_field``)."""
    c = np.asarray(centroid, dtype=float).reshape(3)
    path = os.path.join(remesh_dir, BODY_NAME)
    try:
        with open(path, encoding='utf-8') as fh:
            c0 = np.asarray(json.load(fh)['centroid'], dtype=float).reshape(3)
        return c - c0
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        os.makedirs(remesh_dir, exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump({'centroid': [float(v) for v in c]}, fh)
        os.replace(tmp, path)
    except OSError:
        pass
    return np.zeros(3)


def record_body(remesh_dir: str, points) -> None:
    """Keep the body's start point cloud in ``original_body.json`` next to the start centroid (once; an earlier ledger
    that has a centroid but no points stays as it was: ``body_rotation`` then reports no rotation)."""
    pts = np.asarray(points, dtype=float).reshape(-1, 3)
    path = os.path.join(remesh_dir, BODY_NAME)
    try:
        with open(path, encoding='utf-8') as fh:
            row = json.load(fh)
    except (OSError, ValueError):
        return
    if not isinstance(row, dict) or 'points' in row or not len(pts):
        return
    if len(pts) > 2000:
        pts = pts[np.linspace(0, len(pts) - 1, 2000).astype(int)]
    row['points'] = [[float(v) for v in p] for p in pts]
    try:
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(row, fh)
        os.replace(tmp, path)
    except OSError:
        pass


# ``body_points`` here are the body SURFACE points (the patch's), the same set at every event; the protected zone's
# point set changes with the rings and would bias the fit (14 degrees off at 86 degrees on t2-wing.L.rotate).
ROTATION_FIT_TOL = 0.01        # mean surface mismatch over the body's extent below which "no rotation" stands


def _chamfer(a: np.ndarray, b: np.ndarray, ta=None, tb=None) -> float:
    from scipy.spatial import cKDTree
    ta = ta or cKDTree(a)
    tb = tb or cKDTree(b)
    return 0.5 * float(tb.query(a)[0].mean() + ta.query(b)[0].mean())


def body_rotation(remesh_dir: str, body_points) -> Optional[tuple]:
    """``(R, start_centroid)``: the in-plane (about z) rotation matrix (3, 3) taking the body's start pose to its present
    pose, and the start centroid of the point cloud, or None when the
    body has not turned (or cannot be told: no recorded start points, a body that is not 2D (more than the two cap planes in z), a shape that is
    round in the plane).

    A rigid shift of the case's size field by the centroid displacement is right for a body that translates. A body
    that turns about a pivot away from its centroid (the ladder foil: pivot at the quarter chord) has a centroid that
    orbits the pivot, and the shifted field is then a fine zone around the *start* attitude moved by the centroid
    travel, not around the present one: part of the surface gets the coarse background size (t2-wing.L.rotate with
    window release 3: coverage failures, then a face at 122 degrees at event 6). The angle is the one that best maps the
    start cloud onto the present cloud about the centroids (mean nearest-point distance of both ways, scan 1 degree,
    then 0.05); it is accepted only when it beats the unrotated fit by a margin."""
    try:
        with open(os.path.join(remesh_dir, BODY_NAME), encoding='utf-8') as fh:
            row = json.load(fh)
        p0 = np.asarray(row['points'], dtype=float).reshape(-1, 3)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    c0 = p0.mean(axis=0) if len(p0) else np.zeros(3)
    p1 = np.asarray(body_points, dtype=float).reshape(-1, 3)
    if len(p0) < 8 or len(p1) < 8:
        return None
    a, b = p0 - c0, p1 - p1.mean(axis=0)
    ext = float(np.ptp(a[:, :2], axis=0).max())
    if ext <= 0 or max(np.unique(np.round(p0[:, 2], 6)).size, np.unique(np.round(p1[:, 2], 6)).size) > 2:
        return None                                  # not a one-cell-thick 2D case (two cap planes)
    from scipy.spatial import cKDTree
    a2, b2 = a[:, :2], b[:, :2]
    tb = cKDTree(b2)

    def fit(th):
        c, s = np.cos(th), np.sin(th)
        ar = a2 @ np.array([[c, s], [-s, c]])          # rows rotated by +th
        return 0.5 * float(tb.query(ar)[0].mean() + cKDTree(ar).query(b2)[0].mean())

    f0 = fit(0.0)
    spacing = float(np.median(tb.query(b2, k=2)[0][:, 1]))      # two samplings of one outline differ by up to half of it
    noise = max(ROTATION_FIT_TOL * ext, 0.5 * spacing)
    if f0 <= noise:
        return None
    grid = np.deg2rad(np.arange(0.0, 360.0, 1.0))
    vals = np.array([fit(t) for t in grid])
    t = float(grid[int(vals.argmin())])
    fine = t + np.deg2rad(np.arange(-1.0, 1.0001, 0.05))
    fv = np.array([fit(x) for x in fine])
    t, best = float(fine[int(fv.argmin())]), float(fv.min())
    if best > 0.5 * f0 or best > 2.0 * noise:
        return None
    c, s = np.cos(t), np.sin(t)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]]), c0


def follow_sizes(field_centres, field_sizes, centres, body_points, displacement, radius, bg: float,
                 rotation=None, pivot=None) -> np.ndarray:
    """Target sizes of a window whose fine zone follows the body (WP2.3 re-centring).

    Within ``radius`` of the body the case's own size field is read at the cell centre moved back by the body's
    displacement (the refinement the case put around the body at the start travels with it); farther away the
    cells go back to the background sizing (``bg``, or the case's own size where that is coarser). A cell the
    body has left therefore never keeps the fine sizing the start position gave it, however far the body travels.
    A rotating body that stays in place has a zero displacement and the field is read as it was.
    ``rotation`` (3, 3, from ``body_rotation``) and ``pivot`` (the present body centroid): a body that has turned
    maps the cell back by the inverse rotation about the pivot as well as the shift, so the fine zone is read around
    the attitude the body has now."""
    c = np.asarray(centres, dtype=float).reshape(-1, 3)
    near = distance_to_body(c, body_points) <= radius
    pts = c.copy()
    d = np.asarray(displacement, dtype=float).reshape(1, 3)
    if rotation is not None and pivot is not None:
        piv = np.asarray(pivot, dtype=float).reshape(1, 3)
        pts[near] = (c[near] - piv) @ np.asarray(rotation, dtype=float) + (piv - d)    # R^T (p - piv) + start centroid
    else:
        pts[near] -= d
    s = sample_sizes(field_centres, field_sizes, pts)
    s[~near] = np.maximum(s[~near], float(bg))
    return s
