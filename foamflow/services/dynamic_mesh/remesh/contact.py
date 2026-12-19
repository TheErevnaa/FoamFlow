"""Contact and bounce of a moving body on a wall (plan WP3.3): the soft-sphere model, its restraint text, a reference
integrator and the OpenFOAM library that evaluates it.

Three separate scales (never mixed):

* physical: ``contact_distance`` (surface roughness / asperity height, a material input). Solid contact starts at this
  gap; below it the body is in contact with the wall.
* lubrication: the analytic film force acts only below ``resolved_gap``, the gap the mesh still resolves, and is zero at
  ``resolved_gap`` (the force is the film force minus its value there), so resolved and unresolved lubrication are not
  counted twice.
* numerical: ``min_gap``, the smallest gap the remesher keeps (``contact_gap_cells`` local cells, the named ``contact``
  stop). The contact force starts at ``onset_gap(...)``: the physical distance, but never so small that the spring's
  maximum compression would carry the body closer to the wall than ``min_gap``.

Why a restraint library and not stock OpenFOAM 13 (see also ``resources/openfoam/wallContact``)
------------------------------------------------------------------------------------------------
OpenFOAM 13 ships six rigid-body restraints: ``linearSpring``, ``linearDamper``, ``linearAxialAngularSpring``,
``sphericalAngularDamper``, ``externalForce`` (Function1 of time only) and, for 6-DoF, a few more. None fits a bounce:
``linearSpring`` keeps its damper on at every distance (a drag in the whole approach) and is one-sided only in the wrong
direction; ``externalForce`` cannot see the body, so it can only replay a force precomputed in time. A FoamFlow-side
force update between chunks would apply each force one chunk late, and the contact lasts only tens of steps, so the
chunks would have to shrink to one step during contact (a solver restart per step), with a lagged, explicit stiff
spring. ``wallContact`` is a small restraint evaluated by the rigid-body solver at every outer iteration of every step:
the force follows the body inside the step (implicit with the Newmark integrator, no lag, no sub-cycling), is one-sided
(a force away from the wall only, no adhesion), damped only in contact, and carries the optional lubrication force. Cost:
a ``wmake libso`` of 120 lines the first time (``ensure_library``, a few seconds) and ``libs`` in controlDict.

Time-step implication: the body integrator must resolve the contact, ``contact_time >= MIN_STEPS_PER_CONTACT * dt``
(``check_resolution``; the default contact time is ``DEFAULT_STEPS_PER_CONTACT * dt``). The convergence check of the
plan is: the rebound is unchanged when the contact time is halved (still resolved) and when dt is halved.
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from typing import Optional

import numpy as np

from foamflow.core_utils.atomic_io import atomic_write_text

LIB_NAME = 'libfoamFlowWallContact.so'
RESTRAINT_NAME = 'wallContact'
MIN_STEPS_PER_CONTACT = 8.0
DEFAULT_STEPS_PER_CONTACT = 20.0
LUBRICATION_KINDS = ('none', 'sphere', 'cylinder')
SOURCE_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '..', '..', '..', 'resources', 'openfoam',
                                           'wallContact'))


# ------------------------------------------------------------------------------------------------------------------
# the soft sphere
# ------------------------------------------------------------------------------------------------------------------

def _clamped_unit(zeta: float):
    """Unit-mass, omega0 = 1, impact speed 1 contact with the one-sided force ``f = x + 2 zeta x'`` (zero as soon as it
    would pull). Closed form of the damped oscillator ``x = exp(-zeta t) sin(wd t)/wd``; returns ``(e, T)``: the
    rebound speed over the impact speed and the time the body spends inside the contact zone (force on, then the drift
    out at the rebound speed), both exact to bisection tolerance."""
    if zeta < 1e-12:
        return 1.0, math.pi
    wd = math.sqrt(1.0 - zeta ** 2)

    def vel(t):
        return math.exp(-zeta * t) * (math.cos(wd * t) - zeta / wd * math.sin(wd * t))

    def force(t):
        return math.exp(-zeta * t) * (math.sin(wd * t) / wd + 2.0 * zeta * (math.cos(wd * t) - zeta / wd * math.sin(wd * t)))
    t_peak = math.atan2(wd, zeta) / wd                       # velocity zero: deepest compression
    lo, hi = t_peak, math.pi / wd                            # force > 0 at the peak, <= 0 by the end of the half period
    if force(hi) > 0.0:
        t = hi
    else:
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if force(mid) > 0.0 else (lo, mid)
        t = 0.5 * (lo + hi)
    v_ex = -vel(t)
    x_ex = math.exp(-zeta * t) * math.sin(wd * t) / wd
    return v_ex, t + (x_ex / v_ex if v_ex > 1e-12 else 0.0)      # time inside the contact zone: force off, drift out


_ZETA_CACHE: dict = {}


def min_restitution() -> float:
    """Smallest dry restitution the one-sided spring-dashpot can give (critical damping)."""
    return _clamped_unit(1.0 - 1e-9)[0]


def damping_ratio(restitution: float) -> float:
    """Damping ratio zeta of the one-sided spring-dashpot whose rebound is ``restitution`` times the impact speed.
    The force is clamped at zero (no adhesion), which raises the rebound above the textbook linear-dashpot value
    ``exp(-pi zeta / sqrt(1 - zeta^2))``; zeta is solved for the clamped force, so ``restitution`` is the dry
    coefficient of the model that is actually applied."""
    if not (0.0 < restitution <= 1.0):
        raise ValueError('the dry restitution coefficient must be in (0, 1]')
    if restitution < min_restitution() - 1e-6:
        raise ValueError(f'a dry restitution below {min_restitution():.3f} needs more than critical damping; '
                         f'the soft-sphere contact cannot give it')
    if restitution in _ZETA_CACHE:
        return _ZETA_CACHE[restitution]
    lo, hi = 0.0, 1.0 - 1e-9                                 # e falls with zeta
    if _clamped_unit(hi)[0] > restitution:                   # below the smallest rebound the model reaches
        z = hi
    else:
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if _clamped_unit(mid)[0] > restitution else (lo, mid)
        z = 0.5 * (lo + hi)
    _ZETA_CACHE[restitution] = z
    return z


def spring_dashpot(mass: float, restitution: float, contact_time: float):
    """Stiffness ``k`` (N/m) and damping ``c`` (N s/m) of the one-sided spring-dashpot of effective mass ``mass`` whose
    contact lasts ``contact_time`` and whose rebound speed is ``restitution`` times the impact speed (impact normal to
    the wall, no fluid). ``zeta = damping_ratio(e)``, ``omega0 = T*(zeta) / Tc`` with ``T*`` the contact duration in
    units of 1/omega0, ``k = m omega0^2``, ``c = 2 m zeta omega0``. For small damping this is the textbook
    ``k = m (pi^2 + ln^2 e) / Tc^2``, ``c = -2 m ln e / Tc`` of the linear spring-dashpot. e in (0, 1]."""
    if mass <= 0.0 or contact_time <= 0.0:
        raise ValueError('mass and contact time must be positive')
    z = damping_ratio(restitution)
    w0 = _clamped_unit(z)[1] / contact_time
    return mass * w0 ** 2, 2.0 * mass * z * w0


def spring_dashpot_textbook(mass: float, restitution: float, contact_time: float):
    """The unclamped linear spring-dashpot formulas (for comparison): ``k = m (pi^2 + ln^2 e) / Tc^2``."""
    ln_e = math.log(restitution)
    return mass * (math.pi ** 2 + ln_e ** 2) / contact_time ** 2, -2.0 * mass * ln_e / contact_time


def contact_time(mass: float, restitution: float, stiffness: float) -> float:
    """Inverse of ``spring_dashpot``: the contact time of stiffness ``stiffness`` at the given restitution."""
    z = damping_ratio(restitution)
    return _clamped_unit(z)[1] / math.sqrt(stiffness / mass)


def max_compression(speed: float, mass: float, stiffness: float, damping: float) -> float:
    """Largest compression of the spring-dashpot for an impact at ``speed`` (m/s, normal to the wall)."""
    w0 = math.sqrt(stiffness / mass)
    zeta = damping / (2.0 * mass * w0)
    if zeta >= 1.0:
        raise ValueError('overdamped contact: contact time too long for the restitution')
    s = math.sqrt(1.0 - zeta ** 2)
    return abs(speed) / w0 * math.exp(-(zeta / s) * math.atan2(s, zeta))


def onset_gap(contact_distance: float, min_gap: float, speed: float, mass: float, stiffness: float,
              damping: float) -> float:
    """Gap at which the contact force starts: the physical contact distance, raised if needed so that the largest
    compression at ``speed`` stops the body at ``min_gap`` or above (numerical scale never below the physical one)."""
    return max(contact_distance, min_gap + max_compression(speed, mass, stiffness, damping))


def check_resolution(contact_time_s: float, dt: float) -> Optional[str]:
    """None when the integrator resolves the contact, else the warning text (preflight / log)."""
    if dt <= 0.0:
        return None
    n = contact_time_s / dt
    if n < MIN_STEPS_PER_CONTACT:
        return (f'the contact lasts {n:.1f} time steps; at least {MIN_STEPS_PER_CONTACT:g} are needed to resolve the '
                f'bounce (raise the contact time to {MIN_STEPS_PER_CONTACT * dt:.4g} s or halve the time step)')
    return None


def default_contact_time(dt: float) -> float:
    return DEFAULT_STEPS_PER_CONTACT * dt


# ------------------------------------------------------------------------------------------------------------------
# lubrication (the same formulas as wallContact.C)
# ------------------------------------------------------------------------------------------------------------------

def lubrication_force(kind: str, viscosity: float, radius: float, gap: float, normal_speed: float,
                      resolved_gap: float, gap_floor: float, width: float = 1.0) -> float:
    """Force along the wall normal (N; N for ``width`` m of a cylinder) of the unresolved film, zero at and above
    ``resolved_gap``. ``normal_speed`` is the speed of the nearest point along the normal (negative approaching).
    sphere: ``-6 pi mu R^2 vn (1/g - 1/g_res)`` (Reynolds lubrication, sphere near a plane wall; Brenner 1961);
    cylinder: ``-3 sqrt(2) pi mu R^1.5 W vn (g^-1.5 - g_res^-1.5)`` (Reynolds equation for the squeeze film
    ``h = g + x^2 / 2R``: p = 6 mu U R / h^2, integrated over x; checked by quadrature in the tests). ``g`` is clamped at ``gap_floor``."""
    if kind == 'none' or gap >= resolved_gap:
        return 0.0
    g = max(gap, gap_floor)
    if kind == 'sphere':
        return -6.0 * math.pi * viscosity * radius ** 2 * normal_speed * (1.0 / g - 1.0 / resolved_gap)
    if kind == 'cylinder':
        return (-(3.0 * math.sqrt(2.0) * math.pi) * viscosity * radius ** 1.5 * width * normal_speed
                * (g ** -1.5 - resolved_gap ** -1.5))
    raise ValueError(f'unknown lubrication kind {kind!r}')


def contact_force(gap: float, normal_speed: float, onset: float, stiffness: float, damping: float, kind: str = 'none',
                  viscosity: float = 0.0, radius: float = 0.0, resolved_gap: float = 0.0, gap_floor: float = None,
                  width: float = 1.0) -> float:
    """Force along the wall normal exactly as ``wallContact::restrain`` computes it."""
    f = 0.0
    x = onset - gap
    if x > 0.0:
        f += max(0.0, stiffness * x - damping * normal_speed)
    f += lubrication_force(kind, viscosity, radius, gap, normal_speed, resolved_gap,
                           onset if gap_floor is None else gap_floor, width)
    return f


# ------------------------------------------------------------------------------------------------------------------
# reference integrator (a body of mass m on the wall normal, force = contact_force, optional constant drag)
# ------------------------------------------------------------------------------------------------------------------

def simulate_bounce(mass: float, gap0: float, speed0: float, onset: float, stiffness: float, damping: float, *,
                    dt: float = None, t_end: float = None, accel: float = 0.0, **force_kw):
    """Explicit-in-time reference run of ``m x'' = contact_force + m*accel`` with a small step (leapfrog on the
    smooth spring). Returns a dict with arrays ``t, gap, v``, the first/last contact time and the restitution
    ``-v_out / v_in`` measured at the contact onset (the gap where the force starts), both crossings."""
    w0 = math.sqrt(stiffness / mass)
    dt = dt or (2.0 * math.pi / w0) / 4000.0
    t, g, v = 0.0, gap0, -abs(speed0)
    ts, gs, vs = [t], [g], [v]
    v_in = v_out = None
    t_in = t_out = None
    t_end = t_end or (gap0 / abs(speed0) * 4.0 + 20.0 * math.pi / w0)
    prev_g, prev_v = g, v
    while t < t_end:
        f = contact_force(g, v, onset, stiffness, damping, **force_kw)
        a = f / mass + accel
        v_half = v + 0.5 * dt * a
        g_new = g + dt * v_half
        f2 = contact_force(g_new, v_half, onset, stiffness, damping, **force_kw)       # damping: evaluated at v_half
        v = v_half + 0.5 * dt * (f2 / mass + accel)
        g, t = g_new, t + dt
        if v_in is None and g <= onset < prev_g:
            v_in, t_in = prev_v, t
        if v_in is not None and v_out is None and prev_g <= onset < g:
            v_out, t_out = v, t
        prev_g, prev_v = g, v
        ts.append(t)
        gs.append(g)
        vs.append(v)
        if v_out is not None and g > onset + 5.0 * abs(speed0) * dt:
            break
    e = (v_out / abs(v_in)) if (v_in and v_out is not None) else None
    return dict(t=np.array(ts), gap=np.array(gs), v=np.array(vs), t_in=t_in, t_out=t_out, v_in=v_in, v_out=v_out,
                restitution=e, contact_duration=(t_out - t_in) if (t_in and t_out) else None)


# ------------------------------------------------------------------------------------------------------------------
# the settings -> restraint
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class ContactModel:
    """Everything the restraint needs for one body against one plane wall (all SI, wall normal into the fluid)."""
    body: str
    ref_point: tuple              # the body point that touches the wall first, in BODY coordinates (offset from the body frame origin)
    wall_point: tuple
    wall_normal: tuple
    mass: float                   # effective mass of the spring-dashpot (body mass; no added mass)
    restitution: float
    contact_time: float
    onset_gap: float
    lubrication: str = 'none'
    viscosity: float = 0.0        # dynamic viscosity (Pa s), lubrication only
    radius: float = 0.0
    width: float = 1.0
    resolved_gap: float = 0.0
    gap_floor: float = 0.0
    stiffness: float = 0.0        # 0: from restitution and contact time
    name: str = 'wallContact'

    def kc(self):
        if self.stiffness > 0.0:
            return self.stiffness, 2.0 * self.mass * damping_ratio(self.restitution) * math.sqrt(self.stiffness / self.mass)
        return spring_dashpot(self.mass, self.restitution, self.contact_time)


def restraint_block(m: ContactModel, indent: str = '            ') -> str:
    k, c = m.kc()
    f = lambda v: ' '.join(f'{x:.12g}' for x in v)           # noqa: E731
    lines = [f'type            {RESTRAINT_NAME};', f'body            {m.body};',
             f'refAttachmentPt ({f(m.ref_point)});', f'wallPoint       ({f(m.wall_point)});',
             f'wallNormal      ({f(m.wall_normal)});', f'contactOnsetGap {m.onset_gap:.12g};',
             f'stiffness       {k:.12g};', f'damping         {c:.12g};']
    if m.lubrication != 'none':
        lines += [f'lubrication     {m.lubrication};', f'viscosity       {m.viscosity:.12g};',
                  f'radius          {m.radius:.12g};', f'width           {m.width:.12g};',
                  f'resolvedGap     {m.resolved_gap:.12g};', f'gapFloor        {m.gap_floor:.12g};']
    return (f'{indent}{m.name}_{m.body}\n{indent}{{\n' + ''.join(f'{indent}    {ln}\n' for ln in lines) + f'{indent}}}')


def add_to_dynamic_mesh_dict(case_dir: str, models) -> None:
    """Insert the restraint of every ``ContactModel`` into the case's ``restraints`` block (made if absent) and load the
    library from controlDict. Calling it again replaces earlier contact restraints (idempotent)."""
    p = os.path.join(case_dir, 'constant', 'dynamicMeshDict')
    txt = open(p, encoding='utf-8').read()
    txt = re.sub(r'\n[ \t]*' + RESTRAINT_NAME + r'_\w+\s*\{[^{}]*\}', '', txt)
    block = '\n' + '\n'.join(restraint_block(m) for m in models)
    m = re.search(r'\n([ \t]*)restraints\s*\{', txt)
    if m:
        txt = txt[:m.end()] + block + txt[m.end():]
    else:
        i = txt.rfind('}', 0, txt.rfind('}'))                      # before the closing of rigidBodyMotionCoeffs
        txt = txt[:i] + '        restraints\n        {' + block + '\n        }\n    ' + txt[i:]
    atomic_write_text(p, txt, newline='\n')  # FA-A57-10
    cd = os.path.join(case_dir, 'system', 'controlDict')
    c = open(cd, encoding='utf-8').read()
    if LIB_NAME not in c:
        c = re.sub(r'\n(functions\b)', f'\nlibs            ("{LIB_NAME}");\n\\1', c, count=1) if '\nfunctions' in c \
            else c + f'\nlibs ("{LIB_NAME}");\n'
        atomic_write_text(cd, c, newline='\n')  # FA-A57-10


def remove_from_dynamic_mesh_dict(case_dir: str) -> None:
    """The model is off: no contact restraint in the case (the named ``contact`` stop applies)."""
    p = os.path.join(case_dir, 'constant', 'dynamicMeshDict')
    if os.path.isfile(p):
        txt = open(p, encoding='utf-8').read()
        new = re.sub(r'\n[ \t]*' + RESTRAINT_NAME + r'_\w+\s*\{[^{}]*\}', '', txt)
        if new != txt:
            atomic_write_text(p, new, newline='\n')  # FA-A57-10


# ------------------------------------------------------------------------------------------------------------------
# the library
# ------------------------------------------------------------------------------------------------------------------

_BUILD = """#!/bin/bash
source "$1" || exit 91
set -e
W=$HOME/foamflow_wallContact
rm -rf "$W"; mkdir -p "$W"
cp -r "$2"/. "$W"/
find "$W" -type f -exec sed -i 's/\\r$//' {} +     # a Windows checkout has CRLF; wmake reads the CR in Make/files
cd "$W"
wmake libso > build.log 2>&1 || { tail -20 build.log; exit 1; }
test -f "$FOAM_USER_LIBBIN/%s"
echo built
""" % LIB_NAME


_CHECK = """source "$1"
f="$FOAM_USER_LIBBIN/%s"
test -f "$f" && test "$f" -nt "$2/wallContact.C" && test "$f" -nt "$2/wallContact.H" && echo present
""" % LIB_NAME


def ensure_library(executor=None, workdir: str = None, timeout: float = 600.0) -> tuple:
    """Build ``libfoamFlowWallContact.so`` into the OpenFOAM user lib directory of the WSL user, if it is missing or
    older than the source. Returns ``(ok, message)``."""
    import subprocess
    import tempfile
    from foamflow.services.dynamic_mesh.remesh.wsl_runner import (session_machine,
                                                                   to_wsl_path)
    distro = getattr(executor, 'distro', session_machine()[0])
    user = getattr(executor, 'user', session_machine()[1])
    bashrc = getattr(executor, 'bashrc', session_machine()[2])
    wd = workdir or os.path.join(tempfile.gettempdir(), 'foamflow_wsl')
    os.makedirs(wd, exist_ok=True)
    sh = os.path.join(wd, 'build_wallContact.sh')
    with open(sh, 'w', newline='\n') as fh:
        fh.write(_BUILD)
    env = dict(os.environ, MSYS_NO_PATHCONV='1')
    ck = os.path.join(wd, 'check_wallContact.sh')       # a script file: `bash -c` leaves FOAM_USER_LIBBIN unset
    with open(ck, 'w', newline=chr(10)) as fh:
        fh.write(_CHECK)
    try:
        r = subprocess.run(['wsl', '-d', distro, '-u', user, 'bash', to_wsl_path(ck), bashrc, to_wsl_path(SOURCE_DIR)],
                           capture_output=True, text=True, timeout=120, env=env, **no_window_kwargs())
        if 'present' in (r.stdout or ''):
            return True, 'library present'
        r = subprocess.run(['wsl', '-d', distro, '-u', user, 'bash', to_wsl_path(sh), bashrc, to_wsl_path(SOURCE_DIR)],
                           capture_output=True, text=True, timeout=timeout, env=env, **no_window_kwargs())
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f'could not build {LIB_NAME}: {e}'
    out = (r.stdout or '') + (r.stderr or '')
    return ('built' in out and r.returncode == 0), out.strip().splitlines()[-1] if out.strip() else ''


def read_contact_log(case_dir: str, name: str):
    """(t, gap, vn, F) rows of ``postProcessing/wallContact/<name>.dat``, one per time (the last call of a step wins)."""
    p = os.path.join(case_dir, 'postProcessing', 'wallContact', name + '.dat')
    rows = {}
    if os.path.isfile(p):
        for ln in open(p, encoding='utf-8'):
            v = ln.split()
            if len(v) == 4:
                rows[round(float(v[0]), 10)] = tuple(float(x) for x in v)
    return np.array([rows[k] for k in sorted(rows)]) if rows else np.zeros((0, 4))


# ------------------------------------------------------------------------------------------------------------------
# predicted squeeze of a pinned wall layer stack (wave 4, 2dwall)
# ------------------------------------------------------------------------------------------------------------------
# rigidBodyMeshMotion leaves the points of a fixed wall where they are, but the points inside the stack of prism
# layers on it move by the blending weight of their distance to the body once the stack is closer than outerDistance.
# The first layer cell, a few hundredths of a metre thick, is then squeezed by (weight x displacement) / thickness
# and inverts although the body is still many local cells from the wall (ladder t2-wall.L.approach-g0.5 / -g2 with the
# window corridor on: the layer top 0.4 m from the body, outerDistance 0.437 m, volume ratio 0.04 of the bottom layer
# cell after one step). The stack is retained and pinned, so no remesh event can cure it: the run has to end on the
# named ``contact`` stop before the chunk that would invert it.

def worst_layer_strain(ratio: np.ndarray, layer: np.ndarray) -> tuple:
    """``(strain, cell)``: ``1 - min(volume ratio)`` over the wall-layer cells and the cell index (``(0.0, -1)`` when
    there is none). ``ratio`` is displaced volume over reference volume per cell, ``layer`` a boolean cell mask."""
    ratio = np.asarray(ratio, dtype=float)
    layer = np.asarray(layer, dtype=bool)
    if ratio.shape != layer.shape or not layer.any():
        return 0.0, -1
    idx = np.flatnonzero(layer)
    j = idx[int(np.argmin(ratio[idx]))]
    return float(1.0 - ratio[j]), int(j)


def predicted_layer_squeeze(case_dir: str, layer: np.ndarray, n_steps: int = 1, max_strain: float = 0.75):
    """``(strain, cell, step)`` of the worst wall-layer cell over the next ``n_steps`` steps, from the joint state at
    the latest written time (``morph.predicted_strain``'s motion, fixed patches held); None when it cannot be
    predicted. ``step`` is the first step whose strain exceeds ``max_strain`` (0 when none does)."""
    from foamflow.services.dynamic_mesh.remesh import morph
    case_dir = str(case_dir)
    bands, state, dt = morph.read_bands(case_dir), morph.read_state(case_dir), morph.case_dt(case_dir)
    if not bands or state is None or dt <= 0.0 or n_steps < 1 or not np.asarray(layer).any():
        return None
    q, qd, qdd = (np.asarray(state[k], dtype=float) for k in ('q', 'qDot', 'qDdot'))
    if sum(e.n for b in bands for e in b.kinds) != q.size:
        return None
    model = morph._mesh_model(case_dir, bands)
    if model is None or model['vol0'].shape != np.asarray(layer).shape:
        return None
    ref, chk = model['ref'], model['chk']
    worst, cell, first = 0.0, -1, 0
    for k in range(1, n_steps + 1):
        t = k * dt
        disp = np.zeros_like(ref.points)
        i = 0
        for w, b in zip(model['weights'], bands):
            n = sum(e.n for e in b.kinds)
            qk = q[i:i + n] + qd[i:i + n] * t + 0.5 * qdd[i:i + n] * t * t
            disp += w[:, None] * morph.band_translation(b, qk)[None, :]
            i += n
        disp[model['fixed']] = 0.0
        chk.update(ref.points + disp)
        ok = model['vol0'] > 0.0
        ratio = np.where(ok, chk.vol / np.where(ok, model['vol0'], 1.0), 1.0)
        s, c = worst_layer_strain(ratio, layer)
        if s > worst:
            worst, cell = s, c
        if s > max_strain and not first:
            first = k
            break
    return worst, cell, first


# ------------------------------------------------------------------------------------------------------------------
# predicted gap between two moving bodies (wave 4, 2dwall)
# ------------------------------------------------------------------------------------------------------------------
# The gap check reads the gap at the start of an event. Two bodies closing at their joint speed (ladder
# t2-two.plain.approach-g2: 2 x 1 m/s, chunk 6 x 0.031 s = 0.375 m) cross the contact threshold inside one chunk and the
# cells between them invert before the next check. The gap over the next chunk follows from the joint state.

def pair_gaps(points_a: np.ndarray, shifts_a: list, points_b: np.ndarray, shifts_b: list) -> list:
    """Smallest distance between the point sets of two bodies after each step: ``[gap after step 1, ...]``.
    ``shifts_*[k]`` is the body's translation vector (3,) at step ``k + 1``, from the pose of ``points_*``."""
    from scipy.spatial import cKDTree
    a = np.asarray(points_a, dtype=float).reshape(-1, 3)
    b = np.asarray(points_b, dtype=float).reshape(-1, 3)
    if not a.size or not b.size:
        return []
    out = []
    for sa, sb in zip(shifts_a, shifts_b):
        out.append(float(cKDTree(b + np.asarray(sb, dtype=float)).query(a + np.asarray(sa, dtype=float))[0].min()))
    return out


def predicted_body_gaps(case_dir: str, n_steps: int):
    """``{(body_a, body_b): [gap after step 1..n_steps]}`` for every pair of bodies of the case, from the joint state at
    the latest written time and the mesh of constant/polyMesh (the pose of the last event); None when not predictable
    or fewer than two bodies. Translation joints only (``morph.band_translation``)."""
    from foamflow.services.dynamic_mesh.remesh import morph
    case_dir = str(case_dir)
    bands, state, dt = morph.read_bands(case_dir), morph.read_state(case_dir), morph.case_dt(case_dir)
    if len(bands) < 2 or state is None or dt <= 0.0 or n_steps < 1:
        return None
    q, qd, qdd = (np.asarray(state[k], dtype=float) for k in ('q', 'qDot', 'qDdot'))
    if sum(e.n for b in bands for e in b.kinds) != q.size:
        return None
    from foamflow.services.dynamic_mesh.remesh import steps
    ref = steps.read_polymesh(case_dir)
    pts, shifts, i = [], [], 0
    for b in bands:
        ids = [np.concatenate([np.asarray(f, dtype=np.int64) for f in ref.faces[p.startFace:p.startFace + p.nFaces]])
               for p in ref.patches if p.name in b.patches and p.nFaces]
        if not ids:
            return None
        pts.append(ref.points[np.unique(np.concatenate(ids))])
        n = sum(e.n for e in b.kinds)
        shifts.append([morph.band_translation(b, q[i:i + n] + qd[i:i + n] * (k * dt) + 0.5 * qdd[i:i + n] * (k * dt) ** 2)
                       for k in range(1, n_steps + 1)])
        i += n
    out = {}
    for x in range(len(bands)):
        for y in range(x + 1, len(bands)):
            out[(bands[x].name, bands[y].name)] = pair_gaps(pts[x], shifts[x], pts[y], shifts[y])
    return out

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
