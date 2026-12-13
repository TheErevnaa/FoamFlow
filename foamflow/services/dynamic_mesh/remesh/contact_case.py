"""Case side of the contact model (WP3.3): from the settings and the case's mesh to the ``wallContact`` restraint.

``prepare_case(case_dir, settings)`` is the one hook (called by ``steps.make_driver``): with the model off it removes
nothing and writes nothing (the named ``contact`` stop applies); with it on it plans one contact per body against the
nearest planar wall patch (or the one named in ``contact_wall``), writes the restraint into ``constant/dynamicMeshDict``,
loads the library from ``system/controlDict`` and builds the library in WSL if needed.

The geometry is taken from the case's polyMesh at the reference configuration and from ``dynamicMeshDict`` (body
``transform``, ``mass``, ``patches``); the viscosity from ``constant/physicalProperties``. Nothing here is solved: the
numbers are the plan, listed in the returned report for the zone preview and the preflight.
"""
from __future__ import annotations

import logging
import math
import os
import re
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh import contact as ct
from foamflow.services.dynamic_mesh.remesh.extract import cell_volumes, face_geometry

logger = logging.getLogger(__name__)

PLANAR_TOLERANCE = 1e-6          # relative to the patch size: the wall must be a plane
NUMERICAL_MARGIN = 1.2           # the numerical minimum gap is this factor above the named contact stop
IMPACT_SPEED_MARGIN = 1.2        # impact speed assumed for the onset: the reference speed times this


class ContactCaseError(Exception):
    """The contact model cannot be set up for this case; ``str(error)`` is the message for the user."""


@dataclass
class ContactPlan:
    model: ct.ContactModel
    wall_patch: str
    cell_normal: float              # median cell height normal to the wall at the contact (m)
    min_gap: float                  # numerical minimum gap (m)
    contact_distance: float         # physical (m)
    stiffness: float
    damping: float
    max_compression: float
    impact_speed: float
    initial_gap: float
    warnings: list = field(default_factory=list)

    def summary(self) -> str:
        m = self.model
        return (f"contact {m.body} - wall '{self.wall_patch}': onset gap {m.onset_gap:.4g} m "
                f"(physical {self.contact_distance:.4g}, numerical minimum {self.min_gap:.4g}), "
                f"e {m.restitution:g}, contact time {m.contact_time:.4g} s, k {self.stiffness:.4g} N/m, "
                f"c {self.damping:.4g} N s/m, lubrication {m.lubrication}")


def _read(path: str) -> str:
    with open(path, encoding='utf-8', errors='replace') as fh:
        return fh.read()


def _entry(text: str, key: str) -> Optional[str]:
    m = re.search(r'(?m)^\s*' + re.escape(key) + r'\s+([^;{]+);', text)
    return m.group(1).strip() if m else None


def _block(text: str, name: str, start: int = 0) -> Optional[tuple]:
    m = re.compile(r'(?m)^\s*' + re.escape(name) + r'\s*\{').search(text, start)
    if not m:
        return None
    depth, i = 1, m.end()
    while i < len(text) and depth:
        depth += {'{': 1, '}': -1}.get(text[i], 0)
        i += 1
    return m.end(), i - 1


def read_bodies(case_dir: str) -> list:
    """[{name, mass, centre, patches}] of the rigid bodies of ``constant/dynamicMeshDict``."""
    txt = _read(os.path.join(case_dir, 'constant', 'dynamicMeshDict'))
    bl = _block(txt, 'bodies')
    if bl is None:
        return []
    inner = txt[bl[0]:bl[1]]
    out, pos = [], 0
    for m in re.finditer(r'(?m)^\s*(\w+)\s*\{', inner):
        if m.start() < pos:
            continue
        b = _block(inner, m.group(1), m.start())
        pos = b[1]
        body = inner[b[0]:b[1]]
        tr = re.search(r'transform\s*\(([^()]*)\)\s*\(([^()]*)\)', body)
        pt = re.search(r'patches\s*\(([^()]*)\)', body)
        mass = _entry(body, 'mass')
        if not (tr and pt and mass):
            continue
        out.append(dict(name=m.group(1), mass=float(mass), centre=np.array([float(x) for x in tr.group(2).split()]),
                        patches=pt.group(1).split()))
    return out


def _patch_points(mesh, name: str) -> np.ndarray:
    p = mesh.patch(name)
    ids = np.unique(np.concatenate(mesh.faces[p.startFace:p.startFace + p.nFaces]))
    return mesh.points[ids]


def wall_plane(mesh, patch: str):
    """(point on the plane, unit normal pointing out of the domain, area-weighted centre) of a planar patch; raises
    ``ContactCaseError`` when the patch is not a plane."""
    p = mesh.patch(patch)
    sf, cf = face_geometry(mesh.points, mesh.faces)
    s, c = sf[p.startFace:p.startFace + p.nFaces], cf[p.startFace:p.startFace + p.nFaces]
    area = np.linalg.norm(s, axis=1)
    n = s.sum(axis=0)
    n /= np.linalg.norm(n)
    centre = (c * area[:, None]).sum(axis=0) / area.sum()
    pts = _patch_points(mesh, patch)
    size = float(np.ptp(pts, axis=0).max())
    dev = float(np.abs((pts - centre) @ n).max())
    if dev > PLANAR_TOLERANCE * max(size, 1e-30) + 1e-12:
        raise ContactCaseError(f"wall patch '{patch}' is not planar (points up to {dev:.3g} m off the plane); "
                               f"the contact model needs a plane wall")
    return centre, n, centre


def _wall_patches(mesh, body_patches) -> list:
    skip = set(body_patches)
    return [p.name for p in mesh.patches if p.type == 'wall' and p.name not in skip]


def _nu(case_dir: str) -> float:
    p = os.path.join(case_dir, 'constant', 'physicalProperties')
    if os.path.isfile(p):
        m = re.search(r'(?m)^\s*nu\s+(?:\[[^\]]*\]\s+)?([-+0-9.eE]+)\s*;', _read(p))
        if m:
            return float(m.group(1))
    return 0.0


def _rho_inf(case_dir: str) -> float:
    txt = _read(os.path.join(case_dir, 'constant', 'dynamicMeshDict'))
    v = _entry(txt, 'rhoInf')
    try:
        return float(v)
    except (TypeError, ValueError):
        return 1.0


def _dt(case_dir: str) -> float:
    v = _entry(_read(os.path.join(case_dir, 'system', 'controlDict')), 'deltaT')
    return float(v) if v else 0.0


def plan_contacts(case_dir: str, settings, mesh=None) -> list:
    """One ``ContactPlan`` per body that has a wall patch to bounce on."""
    from foamflow.services.dynamic_mesh.remesh import polymesh_io
    mesh = mesh or polymesh_io.read_polymesh(case_dir)
    bodies = read_bodies(case_dir)
    if not bodies:
        raise ContactCaseError('the contact model needs rigid bodies in constant/dynamicMeshDict')
    dt = _dt(case_dir)
    mu = _nu(case_dir) * _rho_inf(case_dir)
    vol = None
    plans = []
    for b in bodies:
        walls = [settings.contact_wall] if settings.contact_wall else _wall_patches(mesh, b['patches'])
        if not walls:
            raise ContactCaseError(f"body '{b['name']}' has no wall patch to bounce on")
        if settings.contact_wall and settings.contact_wall not in [p.name for p in mesh.patches]:
            raise ContactCaseError(f"contact wall patch '{settings.contact_wall}' is not in the mesh")
        pts = np.concatenate([_patch_points(mesh, n) for n in b['patches']])
        best = None
        for w in walls:
            wp, n, cen = wall_plane(mesh, w)
            n = -n                                                 # into the fluid
            # the plane must be on the body's side: orient by the body centre
            if (b['centre'] - wp) @ n < 0:
                n = -n
            gap = float(((pts - wp) @ n).min())
            if best is None or gap < best[0]:
                best = (gap, w, wp, n)
        gap0, wname, wp, n = best
        ref = pts[int(np.argmin((pts - wp) @ n))]
        radius, width = _body_size(mesh, b['patches'], pts, n)
        # cell height normal to the wall near the contact
        wpatch = mesh.patch(wname)
        sf, cf = face_geometry(mesh.points, mesh.faces)
        fs = np.arange(wpatch.startFace, wpatch.startFace + wpatch.nFaces)
        near = fs[np.linalg.norm(cf[fs] - (ref - ((ref - wp) @ n) * n), axis=1) < 2.0 * max(radius, 1e-30)]
        if near.size == 0:
            near = fs
        if vol is None:
            vol = cell_volumes(mesh)
        hn = float(np.median(vol[mesh.owner[near]] / np.linalg.norm(sf[near], axis=1)))
        plans.append(_plan(b, wname, wp, n, ref - b['centre'], gap0, hn, radius, width, mu, dt, settings))
    return plans


def _body_size(mesh, body_patches, pts, n):
    """(radius, width) for the lubrication formulas: half the mean in-plane extent, and the extent along the
    2D empty direction (1 for a 3D body)."""
    ext = np.ptp(pts, axis=0)
    empty = [p for p in mesh.patches if p.type == 'empty']
    axis = None
    if empty:
        sf, _ = face_geometry(mesh.points, mesh.faces)
        a = sf[empty[0].startFace:empty[0].startFace + empty[0].nFaces].sum(axis=0)
        axis = np.abs(a) / np.linalg.norm(a)
    if axis is not None:
        width = float(np.ptp(pts @ axis))
        free = [d for d in range(3) if abs(axis[d]) < 0.5 and abs(n[d]) < 0.5]
        radius = 0.5 * float(np.mean([ext[d] for d in free])) if free else 0.5 * float(ext.max())
        return radius, width
    return 0.5 * float(np.median(ext)), 1.0


def _plan(b, wall, wp, n, ref_body, gap0, hn, radius, width, mu, dt, s) -> ContactPlan:
    warn = []
    tc = s.contact_time or ct.default_contact_time(dt)
    mass = b['mass']
    e = s.contact_restitution
    if s.contact_stiffness > 0.0:
        k = s.contact_stiffness
        tc = ct.contact_time(mass, e, k)
        c = 2.0 * mass * ct.damping_ratio(e) * math.sqrt(k / mass)
    else:
        k, c = ct.spring_dashpot(mass, e, tc)
    # FA-A77-11: the same substitution as prepare_driver's StepsConfig (u_ref or 1.0): a
    # reference speed of 0 (the GUI default) gave the onset no compression margin.
    speed = max(float(getattr(s, 'u_ref', 0.0) or 1.0), 1e-12) * IMPACT_SPEED_MARGIN
    if not float(getattr(s, 'u_ref', 0.0) or 0.0):
        warn.append('contact: Reference velocity is 0, so the contact force uses an impact speed of '
                    '1 m/s; set the reference velocity to the body speed at impact')
    min_gap = NUMERICAL_MARGIN * max(1.0, float(s.contact_gap_cells)) * hn
    xmax = ct.max_compression(speed, mass, k, c)
    onset = ct.onset_gap(s.contact_distance, min_gap, speed, mass, k, c)
    w = ct.check_resolution(tc, dt)
    if w:
        warn.append('contact: ' + w)
    if onset > 0.5 * max(gap0, 1e-30) and gap0 > 0:
        warn.append(f'contact: the contact force starts {onset:.4g} m from the wall, over half the initial gap '
                    f'({gap0:.4g} m); lower the contact time or the reference speed')
    if s.contact_distance > 0.0 and s.contact_distance < min_gap:
        warn.append(f'contact: the physical contact distance {s.contact_distance:.4g} m is below the numerical '
                    f'minimum gap {min_gap:.4g} m the mesh keeps; contact starts at {onset:.4g} m')
    lub = {}
    lubrication = getattr(s.contact_lubrication, 'value', s.contact_lubrication)
    if lubrication != 'none':
        if mu <= 0.0:
            raise ContactCaseError('lubrication needs the viscosity: set nu in constant/physicalProperties')
        lub = dict(lubrication=lubrication, viscosity=mu, radius=radius, width=width,
                   resolved_gap=max(s.contact_resolved_cells * hn, onset * 1.0001), gap_floor=onset)
    model = ct.ContactModel(b['name'], tuple(ref_body), tuple(wp), tuple(n), mass, e, tc, onset,
                            stiffness=s.contact_stiffness, **lub)
    return ContactPlan(model, wall, hn, min_gap, s.contact_distance, k, c, xmax, speed, gap0, warn)


def prepare_case(case_dir: str, settings, executor=None, build_library: bool = True) -> dict:
    """Write (model on) or leave alone (model off) the contact restraint of the case. Returns
    ``{'enabled': bool, 'plans': [...], 'warnings': [...]}``; raises ``ContactCaseError`` when the model is on and the
    case cannot carry it (no planar wall, library not built)."""
    if not getattr(settings, 'contact_model', False):
        return dict(enabled=False, plans=[], warnings=[])
    plans = plan_contacts(case_dir, settings)
    if build_library:
        ok, msg = ct.ensure_library(executor)
        if not ok:
            raise ContactCaseError(f'the {ct.LIB_NAME} restraint library could not be built: {msg}')
    ct.add_to_dynamic_mesh_dict(case_dir, [p.model for p in plans])
    warns = [w for p in plans for w in p.warnings]
    for p in plans:
        logger.info(p.summary())
    return dict(enabled=True, plans=plans, warnings=warns)


# ------------------------------------------------------------------------------------------------------------------
# the wall corridor of a growing window (wave 4, 2dwall)
# ------------------------------------------------------------------------------------------------------------------

WALL_CORRIDOR_FACTOR = 4.0       # the corridor starts when a wall layer top is within this many outerDistances


def wall_corridor_points(body: np.ndarray, layer_top: np.ndarray, outer_distance: float,
                         factor: float = WALL_CORRIDOR_FACTOR) -> np.ndarray:
    """Points on the straight way from the body to the nearest wall layer top, ``(n, 3)`` (empty when there is none).

    A window that grows with a body approaching a layered wall stops growing as soon as its first ring lies on the
    layer top (the stack is retained and cannot be rebuilt). If it only follows the body down, its edge there is the
    slanted cut it had when it arrived, and the body ends up inside ``outerDistance`` of that edge long before it
    reaches the wall (ladder t2-wall.L.approach-g0.5 / -g2, event 8-9: 0.29-0.42 m against 0.437 m). Taking every
    cell within the growth distance of the body AND of this path makes the window reach the layer top once, with a
    lateral margin all the way down, so the body can travel to contact inside it. The path starts at each body point
    and runs to the nearest layer-top point, spaced ``outer_distance / 4``; only when the nearest layer top is within
    ``factor * outer_distance`` of the body."""
    body = np.asarray(body, dtype=float).reshape(-1, 3)
    top = np.asarray(layer_top, dtype=float).reshape(-1, 3)
    if not body.size or not top.size or outer_distance <= 0.0:
        return np.zeros((0, 3))
    from scipy.spatial import cKDTree
    d, j = cKDTree(top).query(body)
    if float(d.min()) > factor * outer_distance:
        return np.zeros((0, 3))
    step = 0.25 * outer_distance
    pts = []
    for p, q, dist in zip(body, top[j], d):
        n = int(dist // step)
        if n < 1:
            continue
        s = (np.arange(1, n + 1) * step / dist)[:, None]
        pts.append(p + (q - p) * s)
    if not pts:
        return np.zeros((0, 3))
    allp = np.concatenate(pts)
    key = np.round(allp / (0.5 * step)).astype(np.int64)
    _, keep = np.unique(key, axis=0, return_index=True)
    return allp[np.sort(keep)]


# ------------------------------------------------------------------------------------------------------------------
# the top of a wall layer stack under a window interface (wave 5, wallchunk)
# ------------------------------------------------------------------------------------------------------------------

def stack_top_faces(mesh, layer: np.ndarray) -> np.ndarray:
    """Face ids of the top (and lateral ends) of the wall layer stacks ``layer`` (bool per cell): the internal faces
    between a stack cell and another cell, and the boundary faces of stack cells on a window interface patch
    (``nonConformal_*`` / ``region_*``, named ``*_inner`` / ``*_outer``). Once a grown window reaches the wall, the
    stack under the body ends at that interface; without its faces the contact check read 19 cells at 0.27 m (ladder
    t2-wall.L.approach-g2, corridor on) because only the stack ends beyond x = +-1.59 were left."""
    layer = np.asarray(layer, dtype=bool)
    nI = mesh.nInternalFaces
    top = np.flatnonzero(layer[mesh.owner[:nI]] != layer[mesh.neighbour]).astype(np.int64)
    extra = [np.arange(p.startFace, p.startFace + p.nFaces, dtype=np.int64) for p in mesh.patches
             if p.nFaces and p.name.endswith(('_inner', '_outer'))]
    extra = [e[layer[mesh.owner[e]]] for e in extra]
    return np.concatenate([top] + extra) if extra else top


def layer_top_entry(mesh, layer: np.ndarray, body_points: np.ndarray, entry: Optional[dict] = None) -> Optional[dict]:
    """The wall - layer-top contact entry measured to ``stack_top_faces`` (vertices and face centres as samples), with
    the local size of ``entry`` (the zones' own) when given; None when there is no stack top or no body point."""
    from scipy.spatial import cKDTree
    f = stack_top_faces(mesh, layer)
    body_points = np.asarray(body_points, dtype=np.int64)
    if not f.size or not body_points.size:
        return None
    pts = [np.asarray(mesh.faces[i], dtype=np.int64) for i in f]
    samples = np.vstack([mesh.points[np.unique(np.concatenate(pts))],
                         np.array([mesh.points[p].mean(axis=0) for p in pts])])
    gap = float(cKDTree(samples).query(mesh.points[body_points])[0].min())
    if entry is None:
        return dict(gap=gap)
    new = dict(entry)
    new['gap'] = min(gap, entry['gap'])
    new['cells'] = new['gap'] / max(entry['local'], 1e-30)
    return new


def window_fit_cells(min_protected_rings: float, clearance_factor: float) -> float:
    """Local cells of gap a rebuilt window needs between a body and a pinned wall layer stack: the protected rings plus
    the clearance the zones keep from a wall (zones.py ``clearance_factor``); the buffer is cut by the stack, not
    needed in full. Measured on ladder t2-wall.L.approach-g2 (corridor on): windows were rebuilt and accepted at 2.76
    local cells and fewer than 2 (events 9-11) and failed at the next event (interface coverage 0.84 < 0.995)."""
    return float(min_protected_rings) + float(clearance_factor)


def window_fit_decision(cells: float, fit_cells: float, strain_next: Optional[float], max_strain: float) -> str:
    """``'rebuild'`` | ``'carry'`` | ``'stop'`` for an event with the body ``cells`` local cells above a wall layer stack.

    Inside the fit gap (``cells < fit_cells``) no window can be rebuilt. ``carry``: skip the event and keep morphing,
    because the predicted morph strain of the next step is within ``max_strain`` (near the turn of an out-and-back
    stroke the body is slow and the morph carries it). ``stop``: even one step is over the limit, which is a named
    contact. ``rebuild``: outside the fit gap, or the gap or strain cannot be read (the ordinary event runs)."""
    if not (cells == cells) or fit_cells <= 0.0 or cells >= fit_cells:
        return 'rebuild'
    if strain_next is None:
        return 'rebuild'
    return 'carry' if strain_next <= max_strain else 'stop'
