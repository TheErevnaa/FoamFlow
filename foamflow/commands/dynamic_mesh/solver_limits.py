# -*- coding: utf-8 -*-
"""Rules of the rigid-body solver settings and of a body's inertia (DMPHYS, owner-approved
2026-11-19; reworked the same day to the owner rule "FoamFlow is only a GUI over OpenFOAM 13").
One place for the rules of the Rigid Body Motion dialog (six-DoF moving boundary,
``boundary_rules.apply_rigid_body``), the rigid-body Solver group of the Dynamic Mesh page
(``rbd_rules.apply_solver``), the Body dialog (``rbd_rules.apply_body``) and the preflight
(``services/dynamic_mesh/dynamic_mesh_preflight.py``), so the four say the same thing.

The rule: a value is REFUSED only when OpenFOAM 13 stops on it (fatal error, division by zero,
an inverse that does not exist) or silently replaces it; the refusal gives the v13 reason and
what to enter. A value v13 runs but whose physics breaks is ACCEPTED with a WARNING naming the
consequence. FoamFlow adds no cap of its own.

OpenFOAM 13 sources (tag 20260212, src/rigidBodyMotion):

* Newmark: ``v = v0 + dt*(gamma*a + (1 - gamma)*a0)``, ``x = x0 + dt*v0 + dt^2*(beta*a +
  (0.5 - beta)*a0)`` (sixDoFRigidBodyMotion/sixDoFSolvers/Newmark/Newmark.C:83-110,
  rigidBodyDynamics/rigidBodySolvers/Newmark/Newmark.C:86-95). Defaults gamma 0.5, beta 0.25
  (Newmark.C:50-57). v13 silently raises a beta below 0.25*(gamma + 0.5)^2 to that value
  (sixDoF Newmark.C:51-57, rigidBodySolvers/Newmark/Newmark.C:53-61,
  ``beta_(max(0.25*sqr(gamma_ + 0.5), dict.lookupOrDefault<scalar>("beta", 0.25)))``): the only
  refusal here. gamma < 1/2 gives negative numerical damping (the motion gains energy).
* CrankNicolson: ``v = v0 + dt*(aoc*a + (1 - aoc)*a0)``, ``x = x0 + dt*(voc*v + (1 - voc)*v0)``
  (sixDoFSolvers/CrankNicolson/CrankNicolson.C:75-89, rigidBodySolvers/CrankNicolson/
  CrankNicolson.C:81-84); defaults aoc = voc = 0.5 (CrankNicolson.C:50-51, rbd :53-54). Below
  1/2 the old time level weighs more than the new one (leans explicit): only conditionally
  stable.
* accelerationRelaxation / accelerationDamping (defaults 1.0: rigidBodyMotion.C:65-66 and
  :89-90, sixDoFRigidBodyMotion.C:131-132): ``a = aRelax*a + (1 - aRelax)*aPrevIter``
  (sixDoFRigidBodyMotion.C:296-297) and every Newmark / CrankNicolson / symplectic update is
  multiplied by aDamp (Newmark.C:85-108); the rigid-body path does both at once,
  ``qDdot = aDamp*(aRelax*qDdot + (1 - aRelax)*qDdotPrev)`` (rigidBodyMotion.C:137).
  accelerationDamping is meant for steady-state runs (sixDoFRigidBodyMotion.H:110,
  rigidBodyMotion.H:88).
* Six-DoF momentOfInertia: v13 divides by each principal moment
  (sixDoFRigidBodyMotionI.H:82-98, ``rotationTensorX(0.5*deltaT*pi.x()/momentOfInertia_.xx())``)
  and inverts the tensor (sixDoFRigidBodyMotionI.H:262): a zero moment is refused.
* Body inertia (rigid body dynamics): v13 inverts each joint's articulated inertia,
  ``Dinv_[i] = (S_[i].T() & U_[i]).inv()`` with ``U_[i] = IA_[i] & S_[i]``
  (rigidBodyModel/forwardDynamics.C:161-162): a singular inertia tensor is refused. A real body's
  tensor is positive definite and its principal moments satisfy the triangle inequality
  I1 <= I2 + I3; v13 runs a tensor that breaks either, so those are warnings.
* cuboid: ``I = m/12 (Ly^2 + Lz^2, ...)`` (bodies/cuboid/cuboidI.H:28-45, L squared at :35-37).

Warnings: :func:`collecting` opens a list the rules append to (:func:`warn`); the operations
return it as ``warnings`` and the windows show it. Outside :func:`collecting` a warning is
dropped (the preflight reports the stored values again before a run).
"""
from __future__ import annotations

import contextlib
import contextvars

_EPS = 1e-12                    # a typed value equal to a computed bound (rounding of 0.25*(g+0.5)^2)
TRIANGLE_RTOL = 1e-6            # relative tolerance of the triangle inequality (a lamina is exact equality)
SINGULAR_RTOL = 1e-12           # a principal moment this small next to the largest is 0

_SINK = contextvars.ContextVar('dynamic_mesh_warnings', default=None)


@contextlib.contextmanager
def collecting():
    """``with collecting() as warnings:`` -- the warnings of the rules called inside, as
    ``[{'field': key, 'text': sentence}]`` (one entry per distinct sentence)."""
    out = []
    token = _SINK.set(out)
    try:
        yield out
    finally:
        _SINK.reset(token)


def warn(field: str, text: str) -> None:
    sink = _SINK.get()
    if sink is not None and not any(w['text'] == text and w['field'] == field for w in sink):
        sink.append({'field': field, 'text': text})


def _g(x) -> str:
    return f'{float(x):.6g}'


def beta_floor(gamma: float) -> float:
    """The smallest beta OpenFOAM 13 runs with for ``gamma`` (Newmark.C:51-57)."""
    return 0.25 * (float(gamma) + 0.5) ** 2


# ---------------------------------------------------------------------------
# Solver settings

_NEWMARK = ('velocity_integration_coefficient', 'position_integration_coefficient')
_CN = ('off_centering_acceleration_coefficient', 'off_centering_velocity_coefficient')
_FACTORS = ('acceleration_relaxation_factor', 'acceleration_damping_factor')
_DEFAULT_LABELS = {
    'velocity_integration_coefficient': 'Velocity Integration Coefficient',
    'position_integration_coefficient': 'Position Integration Coefficient',
    'off_centering_acceleration_coefficient': 'Off-Centering Acceleration Coefficient',
    'off_centering_velocity_coefficient': 'Off-Centering Velocity Coefficient',
    'acceleration_relaxation_factor': 'Acceleration Relaxation Factor',
    'acceleration_damping_factor': 'Acceleration Damping Factor',
}


def _kind(solver_type):
    return getattr(solver_type, 'value', solver_type)


def beta_refusal(gamma, beta, label='Position Integration Coefficient') -> str:
    """The sentence refusing a Newmark beta OpenFOAM 13 would replace ('' when it runs as typed)."""
    gamma, beta = float(gamma), float(beta)
    floor = beta_floor(gamma)
    if beta < floor - _EPS * max(1.0, floor):
        return (f'{label} (Newmark beta) {_g(beta)} is below 0.25(gamma+0.5)^2 = {_g(floor)} for gamma = '
                f'{_g(gamma)}: OpenFOAM 13 does not run it, it silently replaces it by {_g(floor)} '
                '(Newmark.C:51-57). Enter at least ' f'{_g(floor)}.')
    return ''


def solver_refusals(solver_type, gamma, beta, aoc, voc, relaxation, damping, labels=None) -> list:
    """``[(field, sentence)]``: the values of one rigid-body solver setting OpenFOAM 13 would not
    run as typed. Only a Newmark beta below its floor (v13 replaces it)."""
    labels = {**_DEFAULT_LABELS, **(labels or {})}
    if _kind(solver_type) == 'newmark':
        text = beta_refusal(gamma, beta, labels[_NEWMARK[1]])
        if text:
            return [(_NEWMARK[1], text)]
    return []


def solver_warnings(solver_type, gamma, beta, aoc, voc, relaxation, damping, labels=None,
                    transient=None) -> list:
    """``[(field, sentence)]``: values OpenFOAM 13 runs but whose physics breaks, with the
    consequence. ``transient`` (True / False / None = unknown) adds the damping-below-1 warning."""
    labels = {**_DEFAULT_LABELS, **(labels or {})}
    kind = _kind(solver_type)
    out = []
    if kind == 'newmark':
        g = float(gamma)
        lab = labels[_NEWMARK[0]]
        if g < 0.5:
            out.append((_NEWMARK[0], f'{lab} (Newmark gamma) {_g(g)} is below 0.5: OpenFOAM 13 runs it, but the scheme '
                                     'then has negative numerical damping and adds energy to the body every time step '
                                     '(v = v0 + dt*(gamma*a + (1 - gamma)*a0), Newmark.C:83-110). 0.5, the OpenFOAM 13 '
                                     'default (Newmark.C:50), adds none.'))
        elif g > 1:
            out.append((_NEWMARK[0], f'{lab} (Newmark gamma) {_g(g)} is above 1: OpenFOAM 13 runs it, but the old '
                                     'acceleration gets a negative weight (1 - gamma, Newmark.C:83-110): the velocity '
                                     'update extrapolates and damps the motion artificially.'))
    elif kind == 'crankNicolson':
        for key, value in zip(_CN, (aoc, voc)):
            value = float(value)
            short = 'aoc' if key == _CN[0] else 'voc'
            if value < 0.5:
                out.append((key, f'{labels[key]} (CrankNicolson {short}) {_g(value)} is below 0.5: OpenFOAM 13 runs '
                                 'it, but the old time level then weighs more than the new one (CrankNicolson.C:75-89): '
                                 'the scheme leans explicit and can become unstable. 0.5, the OpenFOAM 13 default '
                                 '(CrankNicolson.C:50-51), is centred.'))
            elif value > 1:
                out.append((key, f'{labels[key]} (CrankNicolson {short}) {_g(value)} is above 1: OpenFOAM 13 runs it, '
                                 'but the old time level gets a negative weight (CrankNicolson.C:75-89): the update '
                                 'extrapolates and damps the motion artificially.'))
    r = float(relaxation)
    lab = labels[_FACTORS[0]]
    if r <= 0:
        out.append((_FACTORS[0], f'{lab} {_g(r)}: OpenFOAM 13 runs it, but a = aRelax*a + (1 - aRelax)*aPrevIter '
                                 '(sixDoFRigidBodyMotion.C:296-297, rigidBodyMotion.C:137) then '
                                 + ('keeps the previous acceleration: the body\'s acceleration never updates.'
                                    if r == 0 else 'moves the acceleration away from the new value: it never converges.')
                                 + ' 1, the OpenFOAM 13 default (rigidBodyMotion.C:65), applies it in full.'))
    elif r > 1:
        out.append((_FACTORS[0], f'{lab} {_g(r)} is above 1: OpenFOAM 13 runs it, but the acceleration is '
                                 'over-corrected every iteration (sixDoFRigidBodyMotion.C:296-297, '
                                 'rigidBodyMotion.C:137) and the coupling can diverge.'))
    d = float(damping)
    lab = labels[_FACTORS[1]]
    if d <= 0:
        out.append((_FACTORS[1], f'{lab} {_g(d)}: OpenFOAM 13 multiplies the body\'s acceleration by it '
                                 '(Newmark.C:85-108, rigidBodyMotion.C:137), so '
                                 + ('0 freezes the body.' if d == 0 else 'a negative value reverses its acceleration.')
                                 + ' 1, the OpenFOAM 13 default (rigidBodyMotion.C:66), leaves it undamped.'))
    elif d > 1:
        out.append((_FACTORS[1], f'{lab} {_g(d)} is above 1: OpenFOAM 13 multiplies the body\'s acceleration by it '
                                 '(Newmark.C:85-108, rigidBodyMotion.C:137), so it adds energy to the motion every '
                                 'time step.'))
    elif transient and (text := damping_on_transient(d)):
        out.append((_FACTORS[1], text))
    return out


def _transient():
    try:
        from foamflow.coredb.general_db import GeneralDB
        return bool(GeneralDB.isTimeTransient())
    except Exception:
        return None


def check_solver(solver_type, gamma, beta, aoc, voc, relaxation, damping, labels=None) -> list:
    """Raise the refusal (reason ``replaced_by_openfoam``: the beta floor) as a
    DynamicMeshInputError; otherwise :func:`warn` each warning and return them."""
    from .rules import DynamicMeshInputError
    refusals = solver_refusals(solver_type, gamma, beta, aoc, voc, relaxation, damping, labels)
    if refusals:
        field, sentence = refusals[0]
        raise DynamicMeshInputError(sentence, field=field, reason='replaced_by_openfoam')
    out = solver_warnings(solver_type, gamma, beta, aoc, voc, relaxation, damping, labels, transient=_transient())
    for field, sentence in out:
        warn(field, sentence)
    return out


def damping_on_transient(damping) -> str:
    """The warning when 0 < accelerationDamping < 1 on a transient run ('' = none)."""
    if 0 < float(damping) < 1.0:
        return (f'Acceleration Damping Factor {_g(damping)} is below 1 on a transient run: OpenFOAM 13 meant it for '
                'steady-state runs (sixDoFRigidBodyMotion.H:110); it takes energy out of the body motion every '
                'time step, so the transient motion is damped artificially.')
    return ''


# ---------------------------------------------------------------------------
# Inertia

def principal_moments(tensor6) -> list:
    """The eigenvalues (ascending) of the symmetric tensor xx xy xz yy yz zz."""
    import numpy as np
    xx, xy, xz, yy, yz, zz = (float(v) for v in tensor6)
    return [float(v) for v in np.linalg.eigvalsh(np.array([[xx, xy, xz], [xy, yy, yz], [xz, yz, zz]]))]


def _singular(moments) -> bool:
    big = max(abs(m) for m in moments)
    return big == 0 or min(abs(m) for m in moments) <= SINGULAR_RTOL * big


def _triangle(moments) -> str:
    i1, i2, i3 = sorted(abs(m) for m in moments)
    if i3 > (i1 + i2) * (1 + TRIANGLE_RTOL):
        return f'{_g(i3)} > {_g(i1)} + {_g(i2)}'
    return ''


def inertia_refusals(tensor6) -> list:
    """Why OpenFOAM 13 cannot run a body with this symmetric inertia tensor ([] when it can):
    a singular tensor (a zero principal moment) has no inverse (forwardDynamics.C:161-162)."""
    moments = principal_moments(tensor6)
    if _singular(moments):
        shown = ', '.join(_g(m) for m in moments)
        return [f'The inertia tensor is singular (principal moments {shown}): OpenFOAM 13 inverts the body\'s '
                'inertia (forwardDynamics.C:161-162, Dinv = (S^T & IA & S).inv()), which a zero principal moment '
                'makes impossible. Enter a tensor with a moment other than 0 about every principal axis.']
    return []


def inertia_issues(tensor6) -> list:
    """Kept name (phase 1): the refusals of :func:`inertia_refusals`."""
    return inertia_refusals(tensor6)


def inertia_warnings(tensor6) -> list:
    """Sentences for a tensor OpenFOAM 13 runs but no real body has: a negative principal
    moment, or principal moments that break the triangle inequality."""
    moments = principal_moments(tensor6)
    if _singular(moments):
        return []
    shown = ', '.join(_g(m) for m in moments)
    if moments[0] < 0:
        return [f'The inertia tensor is not positive definite (principal moments {shown}): OpenFOAM 13 runs it '
                '(forwardDynamics.C:161-162 inverts it as given), but no body has a negative moment of inertia: the '
                'body turns against the moment applied about that axis.']
    if gap := _triangle(moments):
        return [f'The inertia tensor cannot belong to a real body: its principal moments are {shown}, and the largest '
                f'is more than the sum of the other two ({gap}). OpenFOAM 13 runs it as given '
                '(forwardDynamics.C:161-162), so the body turns as no mass distribution would.']
    return []


def six_dof_moment_refusal(moments3, label='Moment of Inertia') -> str:
    """A six-DoF moving boundary's momentOfInertia (the three principal moments): 0 is a division
    by zero in OpenFOAM 13 ('' when every moment is non-zero)."""
    values = [float(v) for v in moments3]
    if any(v == 0 for v in values):
        return (f'{label} ({", ".join(_g(v) for v in values)}): OpenFOAM 13 divides by each principal moment '
                '(sixDoFRigidBodyMotionI.H:82-98, rotationTensorX(0.5*deltaT*pi.x()/momentOfInertia_.xx())), so a '
                'moment of 0 is a division by zero. Enter a moment other than 0 about each axis.')
    return ''


def six_dof_moment_warnings(moments3, label='Moment of Inertia') -> list:
    values = [float(v) for v in moments3]
    if any(v == 0 for v in values):
        return []
    shown = ', '.join(_g(v) for v in values)
    if any(v < 0 for v in values):
        return [f'{label} ({shown}) has a negative moment: OpenFOAM 13 runs it (sixDoFRigidBodyMotionI.H:82-98 '
                'divides by it), but no body has one: the body turns against the moment applied about that axis.']
    if gap := _triangle(values):
        return [f'{label} ({shown}) cannot belong to a real body: the largest principal moment is more than the sum '
                f'of the other two ({gap}). OpenFOAM 13 runs it as given (sixDoFRigidBodyMotionI.H:82-98), so the '
                'body turns as no mass distribution would.']
    return []


def cuboid_refusal(L) -> str:
    """Two or three zero sides give a zero principal moment (cuboidI.H:35-37): refused ('' else).
    One zero side is a plate, which runs."""
    sides = [float(v) for v in L]
    if sum(1 for v in sides if v == 0) >= 2:
        return (f'Side lengths L ({", ".join(_g(v) for v in sides)}): with two zero sides the cuboid has a zero '
                'principal moment (I = m/12 (Ly^2 + Lz^2, ...), cuboidI.H:35-44), and OpenFOAM 13 cannot invert '
                'that inertia (forwardDynamics.C:161-162). Enter at most one zero side (one zero side is a plate).')
    return ''


def cuboid_warnings(L) -> list:
    sides = [float(v) for v in L]
    if any(v < 0 for v in sides):
        return [f'Side lengths L ({", ".join(_g(v) for v in sides)}) has a negative side: OpenFOAM 13 squares each '
                'side (cuboidI.H:35-37), so it runs as ' f'({", ".join(_g(abs(v)) for v in sides)}).']
    return []


def cuboid_inertia(mass, L) -> list:
    """OpenFOAM 13 cuboid (bodies/cuboid/cuboidI.H:28-45): m/12 (Ly^2+Lz^2), ..., as six numbers."""
    m = float(mass) / 12.0
    lx, ly, lz = (float(v) for v in L)
    return [m * (ly ** 2 + lz ** 2), 0.0, 0.0, m * (lx ** 2 + lz ** 2), 0.0, m * (lx ** 2 + ly ** 2)]


def sphere_inertia(mass, radius) -> list:
    """OpenFOAM 13 sphere (bodies/sphere/sphereI.H:28-35): 2/5 m r^2 I, as six numbers."""
    v = 0.4 * float(mass) * float(radius) ** 2
    return [v, 0.0, 0.0, v, 0.0, v]


# the ``warnings`` of an operation result: the accepted values whose physics breaks
WARNINGS_SCHEMA = {'type': 'array', 'description': 'accepted values OpenFOAM 13 runs but whose physics breaks, '
                   'each with the field and the consequence (DMPHYS A1-A3)',
                   'items': {'type': 'object', 'required': ['field', 'text'], 'additionalProperties': False,
                             'properties': {'field': {'type': 'string'}, 'text': {'type': 'string'}}}}


# ---------------------------------------------------------------------------
# Stored settings (A1, old projects): a project keeps every stored value; only a stored Newmark
# beta OpenFOAM 13 would replace is flagged when the project opens (stored_refusals) and refused
# at Save (ops_model.check_part, the page's Save) with the value v13 would use.

def _setting_refusals(owner) -> list:
    solver = getattr(owner, 'solver', None)
    if solver is None:
        return []
    try:
        return solver_refusals(solver.solverType, solver.velocityIntegrationCoefficient,
                               solver.positionIntegrationCoefficient, solver.offCenteringAccelerationCoefficient,
                               solver.offCenteringVelocityCoefficient, getattr(owner, 'accelerationRelaxationFactor', 1),
                               getattr(owner, 'accelerationDampingFactor', 1))
    except (TypeError, ValueError):
        return []


def motion_refusals(motion, where: str = '') -> list:
    """``[(where, field, sentence)]`` for the rigid-body solver settings of one region motion (or
    the root) that run: the rigid body dynamics solver, or each Rigid Body Motion boundary."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
    flavor = resolveMotionSolverFlavor(motion)
    out = []
    prefix = f'{where}: ' if where else ''
    if flavor == MotionType.RIGID_BODY_DYNAMICS and getattr(motion, 'rigidBodyDynamics', None) is not None:
        out += [(f'{prefix}Rigid Body Dynamics > Solver', f, t) for f, t in _setting_refusals(motion.rigidBodyDynamics)]
    elif flavor == MotionType.MOVING_BOUNDARY:
        for entry in getattr(motion, 'movingBoundaries', []):
            if entry.pointMotionType == PointMotionType.RIGID_BODY_MOTION:
                out += [(f'{prefix}Moving Boundary {entry.boundary} > Rigid Body Motion', f, t)
                        for f, t in _setting_refusals(entry.rigidBodyMotion)]
    return out


def stored_refusals(dynamic_mesh) -> list:
    """:func:`motion_refusals` of every region motion of a DynamicMesh (or of the root when it has
    none, as the preflight reads it)."""
    region_motions = getattr(dynamic_mesh, 'regionMotions', None)
    if region_motions:
        out = []
        for rm in region_motions:
            out += motion_refusals(rm, getattr(rm, 'region', '') or '')
        return out
    return motion_refusals(dynamic_mesh)


# ---------------------------------------------------------------------------
# DMPHYS phase 3 (owner answers 2026-11-19): the remaining dynamic-mesh bounds and defaults, by
# the same rule. OpenFOAM 13 sources:
#
# * six-DoF moving boundary (rigidBodyMotion/sixDoFRigidBodyMotion/sixDoFRigidBodyMotion):
#   ``mass_(dict.lookup<scalar>("mass"))`` and ``momentOfInertia_(dict.lookup("momentOfInertia"))``
#   (sixDoFRigidBodyMotion.C:129-130): both required, no default; ``a() = fGlobal/mass_`` (:289).
# * rigid body dynamics body (rigidBodyDynamics/rigidBodyInertia/rigidBodyInertiaI.H): the spatial
#   inertia is ``(Io, m*c*; -m*c*, m*I)`` (:121-130); with m = 0 its lower rows vanish and the
#   tensor forwardDynamics.C:161-162 inverts is singular. v13 has a ``masslessBody`` type for a
#   body without mass (bodies/masslessBody). sphere: ``2/5 m r^2 I`` (sphereI.H:28-35).
# * restraints (rigidBodyDynamics/restraints, sixDoFRigidBodyMotion/restraints): stiffness,
#   damping, restLength and coeff are read with lookup and no bound (linearSpring.C:124-128,
#   linearAxialAngularSpring.C:176-177, linearDamper.C:102, sphericalAngularDamper.C:102; six-DoF
#   linearSpring.C:115-117, sphericalAngularSpring.C:136-137, axialAngularSpring.C:186).
# * oscillatingLinearMotion: ``amplitude*sin(omega*t)`` (oscillatingLinearMotion.C:74, omega read at
#   :93, the writer gives 2*pi*frequency); Function1 square: ``frequency`` required (Square.C:40),
#   value ``amplitude*(fraction < markFraction ? 1 : -1) + level`` with phi = frequency*(x - start)
#   (SquareI.H:34-41).
# * SDA (solidBodyMotionFunctions/SDA/SDA.C:70-84): log(Tp), Tp/(Tp + r t), r = dTp/dTi, and
#   exp(-(Tpi - Tpn)^2/(2 Q)).

def blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip()) or str(value).strip() in ('', 'None')


def _num(value):
    """``float(value)``, or None for a text that is no number (a batch parameter, a typo: the
    caller's own number check names it)."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def six_dof_mass_refusal(mass, label='Mass') -> tuple:
    """``(reason, sentence)`` for a six-DoF moving boundary's mass OpenFOAM 13 cannot run, or ('', '')."""
    if blank(mass):
        return ('required', f'{label} is required: OpenFOAM 13 reads it with no default (sixDoFRigidBodyMotion.C:129, '
                            'dict.lookup<scalar>("mass")) and divides the force on the body by it (:289, a = '
                            'fGlobal/mass). Enter the mass of the body.')
    if _num(mass) == 0:
        return ('zero', f'{label} 0: OpenFOAM 13 divides the force on the body by its mass '
                        '(sixDoFRigidBodyMotion.C:289, a = fGlobal/mass), so 0 is a division by zero. Enter the mass '
                        'of the body.')
    return ('', '')


def six_dof_mass_warnings(mass, label='Mass') -> list:
    if blank(mass) or _num(mass) is None or _num(mass) >= 0:
        return []
    return [f'{label} {_g(mass)} is negative: OpenFOAM 13 runs it (a = fGlobal/mass, sixDoFRigidBodyMotion.C:289), but '
            'the body then accelerates against every force on it: it moves towards what pushes it.']


def six_dof_moment_required(moments3, label='Moment of Inertia') -> str:
    if any(blank(m) for m in moments3):
        return (f'{label} is required: OpenFOAM 13 reads it with no default (sixDoFRigidBodyMotion.C:130, '
                'dict.lookup("momentOfInertia")) and divides by each principal moment (sixDoFRigidBodyMotionI.H:82-98). '
                'Enter the three principal moments of the body.')
    return ''


def body_mass_refusal(mass, label='Mass') -> str:
    """A rigid body dynamics body (rigidBody, cuboid, sphere) with mass 0 ('' when it runs)."""
    if _num(mass) == 0:
        return (f'{label} 0: the body\'s spatial inertia (Io, m*c*; -m*c*, m*I) (rigidBodyInertiaI.H:121-130) has no '
                'mass block, so it is singular, and OpenFOAM 13 inverts it (forwardDynamics.C:161-162). Enter the '
                'mass of the body, or choose the body type masslessBody for a body without mass.')
    return ''


def body_mass_warnings(mass, label='Mass') -> list:
    if _num(mass) is None or _num(mass) >= 0:
        return []
    return [f'{label} {_g(mass)} is negative: OpenFOAM 13 runs it (rigidBodyInertiaI.H:121-130 builds the inertia '
            'from it as given), but the body then accelerates against every force on it.']


def sphere_radius_refusal(radius, label='Radius') -> str:
    if _num(radius) == 0:
        return (f'{label} 0: a sphere\'s inertia is 2/5 m r^2 (sphereI.H:28-35), so a zero radius gives a zero '
                'moment about every axis and a singular inertia, which OpenFOAM 13 inverts (forwardDynamics.C:161-162). '
                'Enter the radius of the sphere.')
    return ''


def sphere_radius_warnings(radius, label='Radius') -> list:
    if _num(radius) is None or _num(radius) >= 0:
        return []
    return [f'{label} {_g(radius)} is negative: OpenFOAM 13 squares it (2/5 m r^2, sphereI.H:28-35), so it runs as '
            f'{_g(abs(float(radius)))}.']


def cylinder_refusal(radius, length, label='Radius') -> str:
    """The wizard's cylinder (a rigidBody with the cylinder's inertia): a zero radius gives a zero
    moment about the cylinder's axis (1/2 m r^2), a singular inertia. A zero length is a disc."""
    if _num(radius) == 0:
        return (f'{label} 0: the cylinder\'s moment about its axis is 1/2 m r^2, so a zero radius gives a zero '
                'principal moment and a singular inertia, which OpenFOAM 13 inverts (forwardDynamics.C:161-162). '
                'Enter the radius of the cylinder (a zero length is a disc, which runs).')
    return ''


def dimension_warnings(values, label) -> list:
    """Negative wizard dimensions: every inertia formula squares them."""
    shown = [_num(v) for v in values]
    if None not in shown and any(v < 0 for v in shown):
        return [f'{label} ({", ".join(_g(v) for v in shown)}) has a negative value: the inertia squares each dimension '
                f'(cuboidI.H:35-37, sphereI.H:28-35), so it runs as ({", ".join(_g(abs(v)) for v in shown)}).']
    return []


RESTRAINT_SOURCES = {
    'simpleDamper': 'linearDamper.C:81,102',
    'translationalSpring': 'linearSpring.C:94-96,126-128; six-DoF linearSpring.C:92,115-117',
    'rotationalSpring': 'linearAxialAngularSpring.C:124-127,176-177',
    'axialAngularSpring': 'axialAngularSpring.C:111-114,186',
    'sphericalAngularSpring': 'sphericalAngularSpring.C:99-102,136-137',
    'sphericalAngularDamper': 'sphericalAngularDamper.C:81,102',
}


def restraint_warnings(restraint_type, rest_length=None, stiffness=None, damping=None, labels=None) -> list:
    """``[(field, sentence)]`` for restraint values OpenFOAM 13 runs (it reads them with no bound)
    but whose physics breaks."""
    labels = {'rest_length': 'Rest Length', 'spring_constant': 'Spring Constant',
              'damping_constant': 'Damping Constant', **(labels or {})}
    src = RESTRAINT_SOURCES.get(getattr(restraint_type, 'value', restraint_type), 'restraints')
    out = []
    if (_num(rest_length) or 0) < 0:
        out.append(('rest_length', f'{labels["rest_length"]} {_g(rest_length)} is negative: OpenFOAM 13 runs it '
                                   f'(force = -stiffness*(|r| - restLength), {src}), but the spring then pushes the '
                                   'attachment point away from the anchor at every length: it is never at rest.'))
    if (_num(stiffness) or 0) < 0:
        out.append(('spring_constant', f'{labels["spring_constant"]} {_g(stiffness)} is negative: OpenFOAM 13 runs '
                                       f'it ({src}), but the spring then pushes the body further from its rest position '
                                       'the further it moves: the motion is unstable.'))
    if (_num(damping) or 0) < 0:
        out.append(('damping_constant', f'{labels["damping_constant"]} {_g(damping)} is negative: OpenFOAM 13 runs it '
                                        f'({src}), but the damper then adds energy to the motion every time step '
                                        'instead of taking it out.'))
    return out


def frequency_refusal(ftype, frequency, label='Frequency') -> str:
    if blank(frequency):
        src = ('oscillatingLinearMotion.C:93 reads omega with no default' if ftype == 'linearOscillation'
               else 'Square.C:40 reads frequency with no default')
        return f'{label} is required: OpenFOAM 13 {src}. Enter the frequency of the motion.'
    return ''


def frequency_warnings(ftype, frequency, label='Frequency') -> list:
    f = _num(frequency)
    if f is None:
        return []
    if ftype == 'linearOscillation':
        if f == 0:
            return [f'{label} 0: OpenFOAM 13 runs it, but the displacement amplitude*sin(omega*t) '
                    '(oscillatingLinearMotion.C:74, omega = 2*pi*frequency) is then 0 at every time: the boundary '
                    'does not move.']
        if f < 0:
            return [f'{label} {_g(f)} is negative: OpenFOAM 13 runs it, but sin(omega*t) with a negative omega '
                    '(oscillatingLinearMotion.C:74) is the same oscillation with the amplitude reversed.']
    elif ftype == 'squareWave':
        if f == 0:
            return [f'{label} 0: OpenFOAM 13 runs it, but the phase frequency*(t - start) (SquareI.H:34-41) then '
                    'stays 0: the velocity is amplitude + level at every time, not a square wave.']
        if f < 0:
            return [f'{label} {_g(f)} is negative: OpenFOAM 13 runs it, but the phase frequency*(t - start) '
                    '(SquareI.H:34-41) then runs backwards: the wave starts in its low half.']
    return []


SDA_REASONS = {
    'tp': ('Tp must be greater than 0: OpenFOAM 13 takes log(Tp) and divides by Tp + (dTp/dTi)*t in the roll phase '
           '(SDA.C:75-76), so 0 is a division by zero and a negative Tp has no logarithm. Enter the roll period.'),
    'd_ti': ('dTi must not be 0: OpenFOAM 13 divides by it (Tpi = Tp + dTp*t/dTi and r = dTp/dTi, SDA.C:70,74). '
             'Enter the time over which the roll period changes by dTp.'),
    'd_tp': ('dTp must not be 0: OpenFOAM 13 divides the roll phase by r = dTp/dTi (SDA.C:76). Enter the change of '
             'the roll period over dTi.'),
    'q': ('Q must be greater than 0: OpenFOAM 13 divides by 2*Q in the roll amplitude '
          'exp(-(Tpi - Tpn)^2/(2*Q)) (SDA.C:84), so 0 is a division by zero, and a negative Q makes the amplitude '
          'grow without bound. Enter the damping factor Q.'),
}


def _six_dof_stored_refusals(rbm) -> list:
    """``[(field, sentence)]`` for a stored six-DoF rigid body OpenFOAM 13 cannot run: a missing or
    zero mass, a missing or zero principal moment (phase 3: flagged when the project opens and
    refused at Save, as the beta floor)."""
    out = []
    reason, text = six_dof_mass_refusal(getattr(rbm, 'mass', None))
    if reason:
        out.append(('mass', text))
        STORED_REASONS[text] = reason
    moments = list(getattr(rbm, 'momentOfInertia', []) or [])
    if text := six_dof_moment_required(moments):
        out.append(('moment_of_inertia', text))
        STORED_REASONS[text] = 'required'
    elif moments and None not in [_num(m) for m in moments] and (text := six_dof_moment_refusal(moments)):
        out.append(('moment_of_inertia', text))
        STORED_REASONS[text] = 'zero'
    return out


# the reason code of each stored-value refusal sentence that is not a replaced beta (the Save
# raises it with this reason; a sentence not here is 'replaced_by_openfoam')
STORED_REASONS: dict = {}


_motion_refusals_solver_only = motion_refusals


def motion_refusals(motion, where: str = '') -> list:     # noqa: F811
    """... plus (phase 3) each Rigid Body Motion boundary's mass and momentOfInertia OpenFOAM 13
    cannot run (missing: v13 requires them; 0: a division by zero)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
    out = list(_motion_refusals_solver_only(motion, where))
    if resolveMotionSolverFlavor(motion) == MotionType.MOVING_BOUNDARY:
        prefix = f'{where}: ' if where else ''
        for entry in getattr(motion, 'movingBoundaries', []):
            if entry.pointMotionType == PointMotionType.RIGID_BODY_MOTION:
                out += [(f'{prefix}Moving Boundary {entry.boundary} > Rigid Body Motion', f, t)
                        for f, t in _six_dof_stored_refusals(entry.rigidBodyMotion)]
    return out


# ---------------------------------------------------------------------------
# Q-DMPHYS-10 (owner yes 2026-11-19): the six-DoF axis-constraint angle limits are removed
# (OpenFOAM 13 reads only ``axis``, sixDoFRigidBodyMotion/constraints/axis/axis.C:95). An old
# project that still stores them is not refused: the elements are ignored, and a one-line notice
# names the Rigid Body Motion boundaries whose stored limits were entered (limitAngle true, or a
# clockwise / counterclockwise other than 0) when the project opens. Stored defaults (false, 0, 0)
# carry nothing and are dropped silently. The next Save writes the rigid bodies without them.

def _entered_axis_limit(rbm_element) -> bool:
    from foamflow.coredb.libdb import nsmap
    flag = rbm_element.find('limitAngle', namespaces=nsmap)
    if flag is not None and (flag.text or '').strip() == 'true':
        return True
    for tag in ('clockwise', 'counterclockwise'):
        e = rbm_element.find(tag, namespaces=nsmap)
        text = (e.text or '').strip() if e is not None else ''
        if text and _num(text) != 0:
            return True
    return False


def ignored_axis_limits(dynamic_mesh_element) -> list:
    """``where`` of each stored Rigid Body Motion boundary of the dynamicMesh element (as the
    project file holds it) with an entered axis angle limit."""
    from foamflow.coredb.libdb import nsmap
    out = []
    if dynamic_mesh_element is None:
        return out
    for rbm in dynamic_mesh_element.iter('{*}rigidBodyMotion'):
        entry = rbm.getparent()
        kind = entry.find('pointMotionType', namespaces=nsmap)
        if kind is None or (kind.text or '').strip() != 'rigidBodyMotion' or not _entered_axis_limit(rbm):
            continue
        boundary = entry.find('boundary', namespaces=nsmap)
        where = f'Moving Boundary {(boundary.text or "").strip() if boundary is not None else "?"}'
        region = next((a.find('region', namespaces=nsmap) for a in entry.iterancestors('{*}regionMotion')), None)
        if region is not None and (region.text or '').strip():
            where = f'{region.text.strip()}: {where}'
        out.append(where)
    return out


def ignored_axis_limits_notice(dynamic_mesh_element) -> str:
    """The one-line notice ('' when nothing entered is stored)."""
    places = ignored_axis_limits(dynamic_mesh_element)
    if not places:
        return ''
    return ('Ignored: ' + ', '.join(places) + ' store six-DoF axis angle limits (limitAngle, clockwise, '
            'counterclockwise), which OpenFOAM 13 never reads (axis.C:95 reads only axis); they are not '
            'written to the case and are dropped at the next Save.')


# ---------------------------------------------------------------------------
# DMPHYS phase 4, Q-DMPHYS-12 (2026-11-19, the owner's rule for the six-DoF mass): a rigid body
# dynamics body's mass and a rigidBody's inertia have no FoamFlow default. OpenFOAM 13 reads them
# with no default: rigidBodyInertiaI.H:67 (mass) and :69 (inertia) for a rigidBody, cuboidI.H:72
# and sphereI.H:62 (mass) for a cuboid and a sphere (their inertia is derived); a masslessBody
# reads neither. A new body is blank; a blank value is refused with that reason.

_BODY_MASS_SOURCE = {'cuboid': 'cuboidI.H:72', 'sphere': 'sphereI.H:62'}


def body_mass_required(mass, body_type='rigidBody', label='Mass') -> str:
    """The refusal of a blank body mass ('' when entered)."""
    if not blank(mass):
        return ''
    src = _BODY_MASS_SOURCE.get(str(body_type), 'rigidBodyInertiaI.H:67')
    return (f'{label} is required: OpenFOAM 13 reads the body\'s mass with no default ({src}, '
            'dict.lookup<scalar>("mass")). Enter the mass of the body, or choose the body type masslessBody '
            'for a body without mass.')


def body_inertia_required(tensor6, label='Moment of Inertia') -> str:
    """The refusal of a rigidBody inertia tensor with a blank component ('' when entered)."""
    if tensor6 is not None and not any(blank(v) for v in tensor6):
        return ''
    return (f'{label} is required: OpenFOAM 13 reads a rigidBody\'s inertia with no default '
            '(rigidBodyInertiaI.H:69, dict.lookup("inertia")). Enter the six components of the inertia '
            'tensor about the centre of mass (xx xy xz yy yz zz).')


# T8-M3 F-1 (2026-11-24), at the tail (FF-H712): rigid body dynamics and six-DoF motion in a named
# region of a multi-region case (rbd_rules.multi_region_rigid_refusal: v13 builds the body forces
# with no region entry, rigidBodyMeshMotion.C:339-350, sixDoFRigidBodyMotionSolver.C:216-228,
# and so looks up region0, regionFunctionObject.C:55). The page Save (ops_model.check_part) and the
# project-open notice (stored_refusals) read it here.
_motion_refusals_single_region = motion_refusals


def motion_refusals(motion, where: str = '') -> list:     # noqa: F811
    from .rbd_rules import multi_region_rigid_refusal
    out = list(_motion_refusals_single_region(motion, where))
    if text := multi_region_rigid_refusal(motion):
        out.insert(0, (where or 'Motion Type', 'mode', text))
        STORED_REASONS[text] = 'multi_region'
    return out


motion_refusals.__wrapped__ = _motion_refusals_single_region


# T8-M4 items 1 and 2 (2026-11-24), at the tail (FF-H712): rigid body dynamics or six-DoF motion with
# the multiphaseEuler module (rbd_rules.multiphase_rigid_refusal: the body forces read U and p,
# forcesBase.C:658-672, 180-189) and a refiner paired with a mover or motion solver without topoChange
# (topology_rules.mover_refiner_refusal: fvMesh.C:1417-1420). The page Save (ops_model.check_part) and
# the project-open notice (stored_refusals) read them here.
_motion_refusals_before_m4 = motion_refusals


def motion_refusals(motion, where: str = '') -> list:     # noqa: F811
    from .rbd_rules import combination_refusals
    out = list(_motion_refusals_before_m4(motion, where))
    for text, reason, field in combination_refusals(motion):
        out.insert(0, (where or ('Topology Tools' if field in ('topo_type', 'distributor_type') else 'Motion Type'), field, text))
        STORED_REASONS[text] = reason
    return out


motion_refusals.__wrapped__ = _motion_refusals_before_m4
