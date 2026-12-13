"""Morph-aware trigger timing and the morph band report (world-class plan WP2.10).

Between two events the mesh around a moving body is deformed by OpenFOAM 13's ``rigidBodyMotion`` solver
(``rigidBodyMeshMotion``): every point within ``innerDistance`` of the body (its patches and protected pointZone) moves
with it, every point beyond ``outerDistance`` stays, and in between the displacement is the body's times the weight
``0.5 - 0.5 cos(pi s)``, ``s`` running from 0 at ``outerDistance`` to 1 at ``innerDistance``
(``src/rigidBodyMotion/rigidBodyMeshMotion/rigidBodyMeshMotion/rigidBodyMeshMotion.C``, read in WSL).
Its only strength parameters are the two distances; the motion diffusivities of OpenFOAM 13 (``uniform``,
``inverseDistance`` with the ``quadratic`` and ``exponential`` manipulators, ``inverseFaceDistance``, ...) belong to the
Laplacian solvers (``displacementLaplacian``, ``velocityLaplacian``) and cannot be selected here.

The weight's steepest slope is ``pi / (2 W)`` with ``W = outerDistance - innerDistance``, so cells in the band along
the motion are compressed by the factor ``1 - (pi / 2) D / W`` after the body has moved ``D`` from the mesh the case was
built with (the last event's mesh: joint coordinates are re-based to zero there). A cell collapses when that reaches 1.
Measured on t2-box.L.oscillate (probe in the report): D = 0.266 m, W = 0.686 m gives a predicted smallest volume ratio
0.40 and the mesh has 0.401. So the strain ``(pi / 2) D / W`` is predicted from the joint state (``q``, ``qDot``,
``qDdot`` in ``<time>/uniform/rigidBodyMotionState``) and the band width, step by step, without running the solver.

Rotation joints add nothing to the prediction: a rotation shears the band and compresses it only to second order, and
counting the angle times the body's reach over-predicted it (t2-wing.L.rotate: 18 events against 9). The mesh-based
look-ahead of the trigger remains the guard for rotation. A chain the planner cannot read (state missing or of another
length than the joints) disables it: it then returns the full chunk, as without the setting.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from typing import Optional

import numpy as np

STRAIN_FACTOR = math.pi / 2.0          # steepest slope of the cosine weight times the band width


@dataclass
class MorphSettings:
    """What the driver and the metrics hook read; every field defaults to today's behaviour."""
    predictive: bool = False           # plan chunks from the predicted morph strain, fire before the fold
    max_strain: float = 0.75           # largest allowed predicted compression (volume ratio 1 - strain)
    look_ahead_quadratic: bool = False  # extrapolate the points quadratically (two earlier times) instead of linearly


@dataclass
class BodyBand:
    name: str
    inner: float
    outer: float
    kinds: list                        # joint elements (joint_rebase.Elem)
    centre: tuple
    patches: tuple = ()                # the body's patches (their points start the blending distance)

    @property
    def width(self) -> float:
        return self.outer - self.inner


def _floats(text: str) -> list:
    return [float(x) for x in re.findall(r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', str(text))]


def read_bands(case_dir: str) -> list:
    """The ``BodyBand`` of every rigid body of ``constant/dynamicMeshDict`` ([] when there is none or it is unreadable)."""
    from foamflow.services.dynamic_mesh.remesh import joint_rebase as jr
    from foamflow.services.dynamic_mesh.remesh.steps import read_dynamic_mesh_bodies
    try:
        bodies = read_dynamic_mesh_bodies(str(case_dir))
    except Exception:                                   # noqa: BLE001  PyFoam raises many types on a bad dictionary
        return []
    out = []
    for name, info in bodies.items():
        raw = info['raw']
        try:
            kinds = jr.parse_joint(raw.get('joint'))
            inner, outer = float(raw['innerDistance']), float(raw['outerDistance'])
        except (jr.JointRebaseError, KeyError, TypeError, ValueError):
            return []
        t = _floats(raw.get('transform', ''))
        centre = tuple(t[-3:]) if len(t) >= 3 else (0.0, 0.0, 0.0)
        out.append(BodyBand(name, inner, outer, kinds, centre, tuple(str(x) for x in (info.get('patches') or ()))))
    return out


def _latest_time(case_dir: str) -> Optional[str]:
    best, name = -1.0, None
    try:
        names = os.listdir(case_dir)
    except OSError:
        return None
    for n in names:
        if os.path.isdir(os.path.join(case_dir, n)):
            try:
                t = float(n)
            except ValueError:
                continue
            if t > best and os.path.isfile(os.path.join(case_dir, n, 'uniform', 'rigidBodyMotionState')):
                best, name = t, n
    return name


def read_state(case_dir: str, time_name: Optional[str] = None) -> Optional[dict]:
    """``{'t', 'q', 'qDot', 'qDdot'}`` of the latest (or the named) time, or None."""
    from foamflow.services.dynamic_mesh.remesh.steps import _state_vector
    time_name = time_name or _latest_time(str(case_dir))
    if time_name is None:
        return None
    try:
        with open(os.path.join(case_dir, time_name, 'uniform', 'rigidBodyMotionState'), encoding='utf-8') as fh:
            text = fh.read()
    except OSError:
        return None
    out = {'t': time_name}
    for key in ('q', 'qDot', 'qDdot'):
        _m, vals = _state_vector(text, key)
        out[key] = vals
    if out['q'] is None:
        return None
    n = len(out['q'])
    for key in ('qDot', 'qDdot'):
        if out[key] is None or len(out[key]) != n:
            out[key] = [0.0] * n
    return out


def band_translation(band: BodyBand, q) -> np.ndarray:
    """Translation vector of the body from the mesh the case was built with (translation joints only)."""
    lin = np.zeros(3)
    i = 0
    for e in band.kinds:
        if e.kind == 'P':
            lin += float(q[i]) * np.asarray(e.axis, dtype=float)
        i += e.n
    return lin


def band_displacement(band: BodyBand, q) -> float:
    """Translation of the body from the mesh the case was built with, for the joint coordinates ``q`` of this body.

    Only translation joints count. A rotation about the body shears the band (tangential displacement that falls off
    with the weight) and compresses it only to second order, so ``(pi / 2) D / W`` would over-predict it several
    times over (measured: t2-wing.L.rotate fired 18 events against 9 with the rotation counted as angle times
    reach); the mesh-based look-ahead of the trigger covers rotation.
    """
    return float(np.linalg.norm(band_translation(band, q)))


# --- the mesh-based prediction (3D morph fold, 2026-11-03) ---------------------------------------------------------
# The strain above is the band's own compression, ``(pi / 2) D / W``. It misses a fixed boundary inside the band:
# rigidBodyMeshMotion leaves the points of a fixed patch (the domain wall) where they are, so the cells between that
# wall and the blended interior points are squeezed by ``D w / h`` (``w`` the weight at the wall, ``h`` the cell
# thickness), far more than the band strain when the wall is closer to the body than ``outerDistance``. Measured on
# t3-box.plain.oscillate (sphere surface 0.63 m from the x = -3 wall, outerDistance 1.03 m): the sphere moved
# 0.164 m, the band strain was 0.26, and the 48 cells at the wall went to volume ratio -0.54 (checkMesh: 48
# negative-volume cells, non-orthogonality 180). The displacement of every other point is reproduced exactly by
# ``D w(d)`` (maximum error 4e-15 m on the 28,728-cell mesh), ``d`` the distance to the body's patch / protected
# points. So the planner builds the displaced points (weight field times the translation, fixed patches held at zero)
# and measures the cell volumes with ``IncrementalMeshCheck``.

_MODEL_CACHE: dict = {}
_FREE_SUFFIXES = ('_inner', '_outer')               # window interface patches move with the blend, they are not fixed
_FIXED_TYPES = ('patch', 'wall')


def _fixed_point_mask(ref, skip: set) -> np.ndarray:
    mask = np.zeros(ref.nPoints, dtype=bool)
    for p in ref.patches:
        if not p.nFaces or p.name in skip or p.type not in _FIXED_TYPES or p.name.endswith(_FREE_SUFFIXES):
            continue
        mask[np.concatenate([np.asarray(f, dtype=np.int64) for f in ref.faces[p.startFace:p.startFace + p.nFaces]])] = True
    return mask


def _mesh_model(case_dir: str, bands: list) -> Optional[dict]:
    """Cached per ``constant/polyMesh``: reference mesh, per-body weight fields, fixed-point mask, geometry cache."""
    try:
        from scipy.spatial import cKDTree
        from foamflow.services.dynamic_mesh.remesh import steps
        from foamflow.services.dynamic_mesh.remesh.moved_check import IncrementalMeshCheck
        stamp = tuple(os.stat(os.path.join(case_dir, 'constant', 'polyMesh', f)).st_mtime_ns
                      for f in ('points', 'faces', 'owner')) + tuple((b.name, b.inner, b.outer) for b in bands)
        hit = _MODEL_CACHE.get(case_dir)
        if hit is not None and hit['stamp'] == stamp:
            return hit
        ref = steps.read_polymesh(case_dir)
        weights, skip = [], set()
        for b in bands:
            pts = []
            for p in ref.patches:
                if p.name in b.patches and p.nFaces:
                    pts.append(np.concatenate([np.asarray(f, dtype=np.int64)
                                               for f in ref.faces[p.startFace:p.startFace + p.nFaces]]))
            for zn, z in (getattr(ref, 'pointZones', None) or {}).items():
                if zn == f'protected_{b.name}_points' and len(z):
                    pts.append(np.asarray(z, dtype=np.int64))
            if not pts or b.width <= 0.0:
                return None
            skip.update(b.patches)
            d = cKDTree(ref.points[np.unique(np.concatenate(pts))]).query(ref.points)[0]
            sc = np.clip((b.outer - d) / b.width, 0.0, 1.0)
            weights.append(0.5 - 0.5 * np.cos(np.pi * sc))
        chk = IncrementalMeshCheck(ref, ref.points)
        hit = {'stamp': stamp, 'ref': ref, 'weights': weights, 'fixed': _fixed_point_mask(ref, skip),
               'chk': chk, 'vol0': chk.vol.copy()}
        _MODEL_CACHE.clear()
        _MODEL_CACHE[case_dir] = hit
        return hit
    except Exception:                                    # noqa: BLE001  no mesh / scipy, an unreadable mesh: analytic only
        return None


def combined_weights(weights: list) -> list:
    """The weight each body's motion carries at every point when several bodies share the mover.

    One body: its own cosine weight. Several: OpenFOAM's multiRigidBody mover (src/pointMeshMovers/rigidBody/
    multiRigidBody, ``weights``) turns each weight ``w`` into ``e = w / (1 - w)`` and gives body ``i`` the share
    ``e_i / (1 + sum_j e_j)``; the exterior takes the rest and does not move. It is NOT the plain sum. Measured on
    t2-two.plain.approach-g2 (twofold, 2026-11-03): the displacement of the 23,216 points of the mesh the moved case
    wrote matched this to rms 0.0012 of the body displacement (max 0.029), the plain sum to rms 0.092 (max 0.46): where one body's
    weight is near 1 it carries the point whole whatever the other's weight, so between two bodies approaching
    each other the displacement jumps from +D to -D across the central cells, which the plain sum spreads out and so
    misses (it let a 25-cell fold through). The OpenFOAM-dev exponent is 0.62; the data gave 1.0 (rms 0.0012 against 0.050), so 1.0 is used.
    """
    if len(weights) < 2:
        return list(weights)
    e = [w / np.maximum(1.0 - w, 1e-12) for w in weights]
    lam = 1.0 / (1.0 + sum(e))
    return [lam * x for x in e]


def mesh_strain(case_dir: str, bands: list, translations: list) -> Optional[float]:
    """``1 - (smallest cell volume ratio)`` of the mesh with every body moved by ``translations[i]`` (vector, from the
    mesh the case was built with), the weight field applied and the fixed boundary patches held; None when not
    computable."""
    model = _mesh_model(str(case_dir), bands)
    if model is None:
        return None
    ref = model['ref']
    disp = np.zeros_like(ref.points)
    for w, t in zip(combined_weights(model['weights']), translations):
        disp += w[:, None] * np.asarray(t, dtype=float)[None, :]
    disp[model['fixed']] = 0.0
    chk = model['chk']
    chk.update(ref.points + disp)
    v0, v = model['vol0'], chk.vol
    ok = v0 > 0.0
    if not ok.any():
        return None
    return float(1.0 - np.min(v[ok] / v0[ok]))


def predicted_strain(case_dir: str, n_steps: int, dt: float, state: Optional[dict] = None,
                     bands: Optional[list] = None, use_mesh: bool = True, mesh_stop: float = 0.75) -> Optional[list]:
    """``[strain after step 1, ..., strain after step n_steps]`` of the worst body, or None when it cannot be predicted.

    The joint coordinates move as ``q + qDot t + qDdot t^2 / 2`` (the state at the latest written time); the strain is
    ``(pi / 2) D / W``, ``D`` the body's displacement from the mesh the case was built with, ``W`` the band width.
    With ``use_mesh`` (and a readable ``constant/polyMesh``) each step's value is the larger of that and the strain
    measured on the displaced mesh with the fixed boundary patches held (``mesh_strain``); steps after the first one
    over ``mesh_stop`` carry that value without being measured.
    """
    case_dir = str(case_dir)
    bands = bands if bands is not None else read_bands(case_dir)
    state = state if state is not None else read_state(case_dir)
    if not bands or state is None or dt <= 0.0 or n_steps < 1:
        return None
    q, qd, qdd = (np.asarray(state[k], dtype=float) for k in ('q', 'qDot', 'qDdot'))
    if sum(e.n for b in bands for e in b.kinds) != q.size:
        return None
    out = [0.0] * n_steps
    trans = [[np.zeros(3) for _ in bands] for _ in range(n_steps)]
    i = 0
    for j, b in enumerate(bands):
        n = sum(e.n for e in b.kinds)
        if b.width <= 0.0:
            return None
        for k in range(1, n_steps + 1):
            t = k * dt
            qk = q[i:i + n] + qd[i:i + n] * t + 0.5 * qdd[i:i + n] * t * t
            out[k - 1] = max(out[k - 1], STRAIN_FACTOR * band_displacement(b, qk) / b.width)
            trans[k - 1][j] = band_translation(b, qk)
        i += n
    if use_mesh:                                           # fixed boundary inside the band: see _mesh_model
        for k in range(n_steps):
            if not any(np.any(t) for t in trans[k]):
                continue
            ms = mesh_strain(case_dir, bands, trans[k])
            if ms is None:
                break
            out[k] = max(out[k], ms)
            if out[k] > mesh_stop:                         # the planner needs only the first step over the limit
                for kk in range(k + 1, n_steps):
                    out[kk] = max(out[kk], out[k])
                break
    return out


def case_dt(case_dir: str) -> float:
    try:
        with open(os.path.join(case_dir, 'system', 'controlDict'), encoding='utf-8') as fh:
            m = re.search(r'(?m)^\s*deltaT\s+([-+0-9.eE]+)\s*;', fh.read())
        return float(m.group(1)) if m else 0.0
    except (OSError, ValueError):
        return 0.0


def safe_steps(case_dir: str, chunk_steps: int, max_strain: float) -> tuple:
    """``(n, strain_next_step, strain_at_n)``: the most steps up to ``chunk_steps`` whose predicted strain stays at or
    under ``max_strain`` (0 when even the next step goes over). ``(chunk_steps, None, None)`` when not predictable."""
    dt = case_dt(str(case_dir))
    s = predicted_strain(case_dir, chunk_steps, dt, mesh_stop=max_strain)
    if s is None:
        return chunk_steps, None, None
    n = 0
    while n < chunk_steps and s[n] <= max_strain:
        n += 1
    return n, s[0], (s[n - 1] if n else s[0])


def make_chunk_planner(settings: MorphSettings):
    """``planner(case_dir, chunk_steps) -> steps`` for ``RemeshDriver.chunk_planner``: the chunk is shortened to the
    steps whose predicted morph strain stays within the limit, but never to fewer than one step (a next step that is
    already over the limit is the trigger's job: ``predicted_morph_strain``)."""
    def planner(case_dir: str, chunk_steps: int) -> int:
        if not settings.predictive:
            return chunk_steps
        n, _s1, _sn = safe_steps(case_dir, chunk_steps, settings.max_strain)
        return max(1, min(n, chunk_steps))
    return planner


def trigger_metrics(case_dir: str, settings: MorphSettings) -> dict:
    """``{'predicted_morph_strain': strain after the next step}`` when the planner is on and the state is readable."""
    if not settings.predictive:
        return {}
    s = predicted_strain(case_dir, 1, case_dt(str(case_dir)))
    return {} if s is None else {'predicted_morph_strain': float(s[0])}


def band_report(case_dir: str, dt: Optional[float] = None, chunk_steps: int = 0, max_strain: float = 0.75) -> dict:
    """Per event: the written band of every body, the strain the next chunk would add, and the warnings.

    ``bands``: ``[{'body', 'inner', 'outer', 'width'}]``; ``strain_next_chunk`` (None when the joint state cannot be
    read); ``warnings``: the B03 coupling warning (band thinner than the speed limit times the step,
    ``case_zones.morph_band_warning``) and a warning when the next chunk alone would exceed ``max_strain``.
    """
    from foamflow.services.dynamic_mesh.remesh import case_zones
    case_dir = str(case_dir)
    dt = dt if dt else case_dt(case_dir)
    bands = read_bands(case_dir)
    rep = {'bands': [{'body': b.name, 'inner': b.inner, 'outer': b.outer, 'width': b.width} for b in bands],
           'strain_next_chunk': None, 'warnings': []}
    for b in bands:
        w = case_zones.morph_band_warning(b.name, b.inner, b.outer, dt)
        if w:
            rep['warnings'].append(w)
    if chunk_steps > 0:
        s = predicted_strain(case_dir, chunk_steps, dt, bands=bands, mesh_stop=max_strain)
        if s is not None:
            worst = max(s)
            rep['strain_next_chunk'] = worst
            if worst > max_strain:
                rep['warnings'].append(
                    f'The morph band is thin for the motion: the next {chunk_steps} steps compress its cells by '
                    f'{worst:.2f} (limit {max_strain:g}). Thicken the buffer, lower innerDistance, or shorten the chunk.')
    return rep


# --- two bodies: cap each body's band at its half of the gap (twofold, 2026-11-03) ---------------------------------
# With the multiRigidBody weights (``combined_weights``) a point takes the motion of the body whose weight is near 1,
# so when two bodies approach and both bands reach past the mid-plane, the displacement jumps from +D to -D across the
# few cells between them and they fold (t2-two.plain.approach-g2, t3-two.plain.approach-g1: 25-48 inverted cells, the
# prediction alone only fires the event earlier). Capping both ``outerDistance`` at half the gap the bodies will have
# at the end of the next chunk (less one local cell) makes both weights reach 0 at the mid-plane, so the central cells
# stay still and each band squeezes only its own half-gap; ``predicted_strain`` then sets the chunk length.

def _local_cell(ref, band: BodyBand) -> float:
    """Median of the shortest edge of the body's patch faces: the local cell size at the body (a 2D slab face is
    cell size times the slab, so the face area would overstate it)."""
    sizes = []
    for p in ref.patches:
        if p.name in band.patches and p.nFaces:
            for i in range(p.startFace, p.startFace + p.nFaces):
                f = np.asarray(ref.faces[i], dtype=np.int64)
                e = np.linalg.norm(ref.points[f] - ref.points[np.roll(f, -1)], axis=1)
                sizes.append(float(e.min()))
    return float(np.median(sizes)) if sizes else 0.0


def pair_outer_caps(case_dir: str, n_steps: int) -> dict:
    """``{body: cap}`` with cap = max(1.5 inner, gap_end / 2 - local cell) for every body that has a neighbour body, where
    ``gap_end`` is the smallest body-body gap over the next ``n_steps`` steps (``contact.predicted_body_gaps``). {} when
    there are fewer than two bodies or the state cannot be read."""
    from foamflow.services.dynamic_mesh.remesh import contact, steps
    try:
        gaps = contact.predicted_body_gaps(str(case_dir), max(1, int(n_steps)))
    except Exception:                                        # noqa: BLE001  an unreadable candidate: no cap
        return {}
    if not gaps:
        return {}
    bands = {b.name: b for b in read_bands(str(case_dir))}
    try:
        ref = steps.read_polymesh(str(case_dir))
    except Exception:                                        # noqa: BLE001
        return {}
    caps: dict = {}
    for (na, nb), g in gaps.items():
        if not g or na not in bands or nb not in bands:
            continue
        gap_end = min(g)
        local = max(_local_cell(ref, bands[na]), _local_cell(ref, bands[nb]))
        for n in (na, nb):
            cap = max(1.5 * bands[n].inner, 0.5 * gap_end - local)
            caps[n] = min(caps.get(n, cap), cap)
    return caps


def recap_pair_outer(candidate_dir: str, n_steps: int) -> dict:
    """Lower ``outerDistance`` in the candidate's dynamicMeshDict to ``pair_outer_caps``; {body: (old, new)} of the changes."""
    dm = os.path.join(str(candidate_dir), 'constant', 'dynamicMeshDict')
    if not os.path.isfile(dm):
        return {}
    caps = pair_outer_caps(str(candidate_dir), n_steps)
    if not caps:
        return {}
    with open(dm, encoding='utf-8') as fh:
        text = fh.read()
    out = {}
    for name, cap in caps.items():
        m = re.search(r'(?s)(\b' + re.escape(name) + r'\b\s*\{.*?\bouterDistance\s+)([-+0-9.eE]+)(\s*;)', text)
        if m is None:
            continue
        cur = float(m.group(2))
        if cap < cur - 1e-9 * max(cur, 1.0):
            text = text[:m.start(2)] + f'{cap:.10g}' + text[m.end(2):]
            out[name] = (cur, cap)
    if out:
        with open(dm, 'w', encoding='utf-8', newline=chr(10)) as fh:
            fh.write(text)
    return out


# --- closest approach of two bodies: keep morphing instead of rebuilding (twofold, 2026-11-03) -----------------------
# When the gap between two bodies is under ``contact_gap_cells`` local cells no window can be fitted (the two interfaces
# cannot both be covered: t2-two.plain.approach-g2 event 14, coverage 0.896 at 0.2 local cells), so every candidate is
# wasted work. The event is skipped and the chunks continue with the pair-capped band for as long as the corrected strain
# of the next (shortened) chunk is within the limit; when not even one step fits, the run ends with the named
# ``contact: body - body`` stop.

def pair_event_gate(case_dir: str, chunk_steps: int, max_strain: float, contact_gap_cells: float,
                    time_name: str = '', refused: str = '') -> tuple:
    """``(verdict, message)``: ('', '') rebuild as usual; ('skip', why) no window fits, one more chunk can be morphed;
    ('stop', 'contact: body - body ...') no window fits and not even one step stays within ``max_strain``."""
    from foamflow.services.dynamic_mesh.remesh import contact, steps
    if contact_gap_cells <= 0.0:
        return '', ''
    case_dir = str(case_dir)
    if refused:                                  # the event itself refused: its interface layers are too close for a window
        n, s1, _sn = safe_steps(case_dir, max(1, int(chunk_steps)), max_strain)
        when = f' at t={time_name}' if time_name else ''
        head = f'contact: body - body{when}: {refused.split(":", 1)[-1].strip()}'
        if n >= 1:
            return 'skip', head + f'; morphing {n} more step(s) (predicted strain within {max_strain:g})'
        return 'stop', head + (f'; not even one more step stays within the strain limit {max_strain:g} '
                               f'(predicted {s1 if s1 is not None else float("nan"):.2f})')
    try:
        gaps = contact.predicted_body_gaps(case_dir, 1)
    except Exception:                                        # noqa: BLE001  not predictable: rebuild as usual
        return '', ''
    if not gaps:
        return '', ''
    bands = {b.name: b for b in read_bands(case_dir)}
    ref = steps.read_polymesh(case_dir)
    worst = None
    for (na, nb), g in gaps.items():
        if not g or na not in bands or nb not in bands:
            continue
        local = max(_local_cell(ref, bands[na]), _local_cell(ref, bands[nb]))
        if local > 0.0 and g[0] < contact_gap_cells * local and (worst is None or g[0] / local < worst[0]):
            worst = (g[0] / local, g[0], local, na, nb)
    if worst is None:
        return '', ''
    cells, gap, local, na, nb = worst
    n, s1, _sn = safe_steps(case_dir, max(1, int(chunk_steps)), max_strain)
    when = f' at t={time_name}' if time_name else ''
    head = (f"contact: body - body '{na}' is {gap:.4g} m ({cells:.2f} local cells of {local:.4g} m) from body "
            f"'{nb}'{when}")
    if n >= 1:
        return 'skip', head + f'; no window fits, morphing {n} more step(s) (predicted strain within {max_strain:g})'
    return 'stop', head + (f'; no window fits and the next step alone would compress the band by '
                           f'{s1 if s1 is not None else float("nan"):.2f} (limit {max_strain:g})')
