# -*- coding: utf-8 -*-
"""Moving boundaries as functions of a model object and a plain dict (stream S5,
work package S5-1 part 3).

* :func:`allowed_types`, :func:`offered_types`, :func:`offered_function_types`
  -- what the Point Motion dialog's type dialog enables and its Add menu offers;
* :func:`accept_point_motion` -- the OK of the Point Motion dialog
  (moving_boundary/point_motion_dialog.py) on the values the dialog holds;
* :func:`update_point_motion` -- the same from a plain dict (the command);
* :func:`apply_rigid_body` -- the OK of the Rigid Body Motion dialog
  (moving_boundary/rigid_body_motion_dialog.py);
* :func:`apply_displacement`, :func:`ramp_value` -- the displacement
  coefficients page (moving_boundary/displacement_coeffs_page.py);
* :func:`boundary_values` and the ``*_values`` helpers -- what the dialogs show,
  as plain dicts.

Refusals are :class:`rules.DynamicMeshInputError` with the dialog's sentence.
"""
from __future__ import annotations

import copy
import json

from .rules import DynamicMeshInputError, pfloat, tr

_PMD = 'PointMotionDialog'
_RBM = 'RigidBodyMotionDialog'
_DCP = 'DisplacementCoeffsPage'

# the type dialog's radios, in its order (fixed, slip, prescribed, rigid, then the
# coefficient types and FREE built in code)
TYPE_RADIOS = ('fixed', 'slip', 'prescribedMotion', 'rigidBodyMotion', 'oscillatingDisplacement',
               'angularOscillatingDisplacement', 'waveDisplacement', 'surfaceSlipDisplacement', 'zeroGradient')
# the Add menu, in its order
FUNCTION_MENU = ('rotation', 'rotatingOscillation', 'linearTranslation', 'linearOscillation', 'manualPosition',
                 'squareWave', 'sda', 'sixDoFMotion', 'axisRotation')
SOLID_BODY_FUNCTIONS = ('sda', 'sixDoFMotion', 'axisRotation')

POINT_MOTION_KEYS = ('point_motion_type', 'use_fixed_normal', 'normal', 'functions', 'rigid_body', 'displacement')

RIGID_BODY_TENSORS = {'orientation': 9, 'moment_of_inertia': 3, 'constraint_orientation': 9}
RIGID_BODY_VECTORS = ('center_of_mass', 'center_of_rotation', 'direction', 'normal', 'axis')
RIGID_BODY_TEXTS = ('mass', 'velocity_integration_coefficient',   # Q-DMPHYS-10: no clockwise/counterclockwise
                    'position_integration_coefficient', 'off_centering_acceleration_coefficient',
                    'off_centering_velocity_coefficient', 'acceleration_relaxation_factor',
                    'acceleration_damping_factor')
RIGID_BODY_CHOICES = {'translational_constraint': ('free', 'fixed', 'line', 'plane'),
                      'rotational_constraint': ('free', 'fixed', 'axis'),
                      'solver_type': ('newmark', 'crankNicolson', 'symplectic')}
RIGID_BODY_KEYS = (RIGID_BODY_TEXTS + RIGID_BODY_VECTORS + tuple(RIGID_BODY_TENSORS) + tuple(RIGID_BODY_CHOICES)
                   + ('use_boundary_orientation', 'restraints'))
# the four solver coefficients: key, label (RigidBodyMotionDialog); no FoamFlow range (DMPHYS A1)
_UNIT_RANGE = (('velocity_integration_coefficient', 'Velocity Integration Coefficient'),
               ('position_integration_coefficient', 'Position Integration Coefficient'),
               ('off_centering_acceleration_coefficient', 'Off-Centering Acceleration Coefficient'),
               ('off_centering_velocity_coefficient', 'Off-Centering Velocity Coefficient'))

DISPLACEMENT_VECTORS = ('amplitude', 'axis', 'origin', 'wave_number', 'project_direction')
DISPLACEMENT_TEXTS = ('omega', 'angular_amplitude', 'angle0', 'geometry', 'frozen_points_zone')
RAMPS = ('start_ramp', 'end_ramp', 'time_ramp')
DISPLACEMENT_KEYS = DISPLACEMENT_VECTORS + DISPLACEMENT_TEXTS + RAMPS + ('project_mode', 'wedge_plane')
_RAMP_ATTRS = {'start_ramp': 'startRamp', 'end_ramp': 'endRamp', 'time_ramp': 'timeRamp'}
RAMP_TYPES = ('constant', 'table')


def _mb():
    from foamflow.base.dynamic_mesh import moving_boundary
    return moving_boundary


def _texts(v) -> list:
    return [str(v.x), str(v.y), str(v.z)]


def _vector(value, label, field):
    from .motion_rules import vector
    return vector(value, label, field)


def _text(value) -> str:
    return value if isinstance(value, str) else str(value)


# ---------------------------------------------------------------------------
# What the dialogs offer

def _configured_solver(bcid):
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.openfoam.v13 import point_motion_fields
    return point_motion_fields.configured_motion_solver(BoundaryDB.getBoundaryRegion(bcid))


def square_wave_offered(bcid) -> bool:
    """FA-RP3-4: a square-wave velocity is written as uniformFixedValue square on
    pointMotionU (OpenFOAM 13: Function1/Square/Square.C:38-43); its displacement
    (a triangle wave) has no v13 Function1, so it is offered on velocity solvers only."""
    try:
        configured = _configured_solver(bcid)
    except Exception:
        return False
    return bool(configured) and configured[0].startswith('velocity')


def solid_body_functions_offered(bcid) -> bool:
    """MOTION-D8: SDA / Six-DoF Motion / Axis Rotation reach a patch only as
    solidBodyMotionDisplacement on the vector pointDisplacement (OpenFOAM 13:
    solidBodyMotionDisplacementPointPatchVectorField.C:47); the velocity and
    component solvers read another point field (point_motion_field_spec)."""
    from foamflow.openfoam.v13 import point_motion_fields
    try:
        configured = _configured_solver(bcid)
    except Exception:
        return True
    return not configured or point_motion_fields.point_motion_field_spec(*configured) is None


def velocity_component_solver(bcid) -> bool:
    """GAP-V03-61/64: True on velocityComponentLaplacian (componentVelocityMotionSolver,
    a pointScalarField pointMotionU<c>)."""
    try:
        configured = _configured_solver(bcid)
    except Exception:
        return False
    return bool(configured) and configured[0] == 'velocityComponentLaplacian'


def offered_function_types(bcid, square=None, solid=None) -> list:
    """The Add menu of the Point Motion dialog (MotionFunctionType values, in order)."""
    square = square_wave_offered(bcid) if square is None else square
    solid = solid_body_functions_offered(bcid) if solid is None else solid
    return [t for t in FUNCTION_MENU
            if not (t == 'squareWave' and not square) and not (t in SOLID_BODY_FUNCTIONS and not solid)]


def mesh_motion_wall(bcid) -> bool:
    """The wall is a moving wall whose motion is the mesh motion (read from the store)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.boundary_db import BoundaryDB, MovingWallMotion, WallMotion
    db = coredb.CoreDB()
    xpath = BoundaryDB.getXPath(bcid)
    return (WallMotion(db.getValue(xpath + '/wall/velocity/wallMotion/type')) == WallMotion.MOVING_WALL
            and MovingWallMotion(db.getValue(xpath + '/wall/velocity/wallMotion/movingWall/motion'))
            == MovingWallMotion.MESH_MOTION)


def allowed_types(bcid, component_solver=None) -> set:
    """PointMotionDialog._changeType: the PointMotionTypes the type dialog leaves enabled."""
    mb = _mb()
    pmt = mb.PointMotionType
    allowed = set(pmt)
    if not mesh_motion_wall(bcid):
        allowed.discard(pmt.PRESCRIBED_MOTION)
        allowed.discard(pmt.RIGID_BODY_MOTION)
        allowed.difference_update(mb.PRESCRIBED_DISPLACEMENT_TYPES)
    if velocity_component_solver(bcid) if component_solver is None else component_solver:
        # GAP-V03-61/64: the oscillating motions are vector point patch fields
        # (oscillatingVelocity, angularOscillatingVelocity); a one-component
        # pointMotionU<c> cannot carry them.
        allowed.discard(pmt.OSCILLATING_DISPLACEMENT)
        allowed.discard(pmt.ANGULAR_OSCILLATING_DISPLACEMENT)
    return allowed


def offered_types(bcid) -> list:
    """The type radios a user can pick (values, in the dialog's order)."""
    allowed = {t.value for t in allowed_types(bcid)}
    return [t for t in TYPE_RADIOS if t in allowed]


def constrained(bcid) -> bool:
    """The page shows constraint boundaries (cyclic, symmetry, empty, wedge, ...) disabled."""
    from foamflow.coredb.boundary_db import BoundaryDB
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import CONSTRAINT_BOUNDARY_TYPE_MAP
    return BoundaryDB.getBoundaryType(bcid) in CONSTRAINT_BOUNDARY_TYPE_MAP


def boundary_name(bcid) -> str:
    from foamflow.coredb.boundary_db import BoundaryDB
    return BoundaryDB.getBoundaryName(bcid)


# ---------------------------------------------------------------------------
# Plain dicts of what the dialogs show

def ramp_values(f) -> dict:
    """An _OptionalRamp loaded with ``f`` (None loads the v13 default, constant 1)."""
    if f is None:
        return {'type': 'constant', 'constant': '1', 'table': []}
    return {'type': f.type.value, 'constant': f.constant.text if f.constant is not None else '1',
            'table': [[r.t, r.v] for r in (f.table or [])]}


def displacement_values(coeffs) -> dict:
    """DisplacementCoeffsPage.load: the page's fields (a ramp is None when unticked)."""
    return {
        'amplitude': _texts(coeffs.amplitude), 'omega': str(coeffs.omega),
        'angular_amplitude': str(coeffs.angularAmplitude), 'axis': _texts(coeffs.axis),
        'origin': _texts(coeffs.origin), 'angle0': str(coeffs.angle0), 'wave_number': _texts(coeffs.waveNumber),
        **{k: (None if getattr(coeffs, a) is None else ramp_values(getattr(coeffs, a)))
           for k, a in _RAMP_ATTRS.items()},
        'project_mode': coeffs.projectMode.value, 'project_direction': _texts(coeffs.projectDirection),
        'geometry': coeffs.geometry if coeffs.geometry.strip() not in ('', '{}') else '',
        'wedge_plane': coeffs.wedgePlane, 'frozen_points_zone': coeffs.frozenPointsZone,
    }


def rigid_body_values(rbm) -> dict:
    """RigidBodyMotionDialog._load: the dialog's fields; restraints as their uuids, in order."""
    s = rbm.solver
    return {
        'mass': '' if rbm.mass is None else str(rbm.mass), 'center_of_mass': _texts(rbm.centerOfMass),
        'center_of_rotation': _texts(rbm.centerOfRotation), 'orientation': [str(x) for x in rbm.orientation],
        'moment_of_inertia': ['' if x is None else str(x) for x in rbm.momentOfInertia[:3]],
        'translational_constraint': rbm.translationalConstraintType.value, 'direction': _texts(rbm.direction),
        'normal': _texts(rbm.normal), 'rotational_constraint': rbm.rotationalConstraintType.value,
        'axis': _texts(rbm.axis),   # Q-DMPHYS-10: clockwise/counterclockwise removed (v13 axis.C:95)
        'use_boundary_orientation': bool(rbm.useBoundaryOrientation),
        'constraint_orientation': [str(x) for x in rbm.constraintOrientation],
        'solver_type': s.solverType.value,
        'velocity_integration_coefficient': str(s.velocityIntegrationCoefficient),
        'position_integration_coefficient': str(s.positionIntegrationCoefficient),
        'off_centering_acceleration_coefficient': str(s.offCenteringAccelerationCoefficient),
        'off_centering_velocity_coefficient': str(s.offCenteringVelocityCoefficient),
        'acceleration_relaxation_factor': str(rbm.accelerationRelaxationFactor),
        'acceleration_damping_factor': str(rbm.accelerationDampingFactor),
        'restraints': [str(r.uuid) for r in rbm.restraints],
    }


def boundary_values(entry) -> dict:
    from .motion_rules import motion_function_values
    bcid = entry.boundary
    is_constrained = constrained(bcid)
    return {
        'boundary': boundary_name(bcid), 'constrained': is_constrained,
        'point_motion_type': entry.pointMotionType.value, 'use_fixed_normal': bool(entry.useFixedNormal),
        'normal': _texts(entry.normal),
        'functions': [motion_function_values(mf) for mf in entry.motionFunctions],
        'rigid_body': rigid_body_values(entry.rigidBodyMotion),
        'displacement': displacement_values(entry.displacement),
        'offered_types': [] if is_constrained else offered_types(bcid),
        'offered_functions': [] if is_constrained else offered_function_types(bcid),
    }


# ---------------------------------------------------------------------------
# Plain-dict checks

def _check_keys(values, keys, what):
    if not isinstance(values, dict):
        raise DynamicMeshInputError(f'{what}: a dict', field=what, reason='not_a_dict')
    unknown = sorted(set(values) - set(keys))
    if unknown:
        raise DynamicMeshInputError(f'unknown key(s) of {what}: {unknown}; known: {list(keys)}', field=unknown[0],
                                    reason='unknown_key')


def _is_texts(value, n) -> bool:
    return (isinstance(value, (list, tuple)) and len(value) == n
            and all(isinstance(c, (str, int, float)) and not isinstance(c, bool) for c in value))


def _is_text(value) -> bool:
    return isinstance(value, (str, int, float)) and not isinstance(value, bool)


def _check_choice(key, value, choices):
    if value not in choices:
        raise DynamicMeshInputError(f'{key}: {value!r} is not one of {list(choices)}', field=key,
                                    reason='not_a_choice')


def check_rigid_body_dict(values: dict):
    _check_keys(values, RIGID_BODY_KEYS, 'rigid_body')
    for key, value in values.items():
        if key in RIGID_BODY_TEXTS and not _is_text(value):
            raise DynamicMeshInputError(f'{key}: a text', field=key, reason='not_a_text')
        if key in RIGID_BODY_VECTORS and not _is_texts(value, 3):
            raise DynamicMeshInputError(f'{key}: a vector of three texts', field=key, reason='not_a_vector')
        if key in RIGID_BODY_TENSORS and not _is_texts(value, RIGID_BODY_TENSORS[key]):
            raise DynamicMeshInputError(f'{key}: {RIGID_BODY_TENSORS[key]} texts', field=key, reason='not_a_tensor')
        if key in RIGID_BODY_CHOICES:
            _check_choice(key, value, RIGID_BODY_CHOICES[key])
        if key == 'use_boundary_orientation' and not isinstance(value, bool):
            raise DynamicMeshInputError(f'{key}: true or false', field=key, reason='not_a_flag')
        if key == 'restraints' and not (isinstance(value, list) and all(isinstance(u, str) for u in value)):
            raise DynamicMeshInputError('restraints: a list of restraint uuids', field=key, reason='not_a_list')


def check_displacement_dict(values: dict):
    _check_keys(values, DISPLACEMENT_KEYS, 'displacement')
    for key, value in values.items():
        if key in DISPLACEMENT_VECTORS and not _is_texts(value, 3):
            raise DynamicMeshInputError(f'{key}: a vector of three texts', field=key, reason='not_a_vector')
        if key in DISPLACEMENT_TEXTS and not _is_text(value):
            raise DynamicMeshInputError(f'{key}: a text', field=key, reason='not_a_text')
        if key == 'project_mode':
            from foamflow.base.dynamic_mesh.point_displacement import ProjectMode
            _check_choice(key, value, [m.value for m in ProjectMode])
        if key == 'wedge_plane' and (isinstance(value, bool) or value not in (-1, 0, 1, 2)):
            # the spin box offers -1 (none), 0, 1 and 2
            raise DynamicMeshInputError('wedge_plane: -1 (none), 0, 1 or 2', field=key, reason='not_a_choice')
        if key in RAMPS and value is not None:
            _check_keys(value, ('type', 'constant', 'table'), key)
            if 'type' in value:
                _check_choice(f'{key}.type', value['type'], RAMP_TYPES)
            if 'constant' in value and not _is_text(value['constant']):
                raise DynamicMeshInputError(f'{key}.constant: a text', field=key, reason='not_a_text')
            if 'table' in value and not (isinstance(value['table'], list)
                                         and all(_is_texts(r, 2) for r in value['table'])):
                raise DynamicMeshInputError(f'{key}.table: rows of two numbers', field=key, reason='not_rows')


# ---------------------------------------------------------------------------
# Displacement coefficients page

def ramp_value(current, value):
    """_OptionalRamp.value: None when unticked; else the Function1 is checked
    (``validate('Ramp')``) and ``current`` (or a new constant 1) takes the values."""
    from foamflow.base.base import BatchableNumber, Function1Scalar, Function1ScalarRow
    from foamflow.base.constants import Function1Type
    if value is None:
        return None
    v = {**ramp_values(current), **value}
    rtype = Function1Type(v['type'])
    batch_default = None
    if rtype == Function1Type.CONSTANT:
        batch_default = _batchable_float(_text(v['constant']), 'Ramp')
    elif not v['table']:
        # FA-A06-3/4/5: Table.C:56-62 stops on an empty table ("invalid (empty)")
        raise DynamicMeshInputError(tr('Function1ScalarWidget', '{0}: the table needs at least one row (use Show/Edit).')
                                    .format('Ramp'), field='ramp', reason='no_rows')
    data = current if current is not None else Function1Scalar(constant=BatchableNumber('1'))
    data.type = rtype
    if rtype == Function1Type.CONSTANT:
        data.constant = BatchableNumber(_text(v['constant']), batch_default)
    else:
        data.table = [Function1ScalarRow(*(_text(c) for c in row)) for row in v['table']]
    return data


def _batchable_float(text: str, name: str):
    """BatchableFloatEdit.validate: a '$' text names a batch parameter whose default must be
    a number; returns that default (None for a plain number)."""
    from foamflow_core.validation import validateFloat
    stripped = text.strip()
    try:
        if stripped.startswith('$'):
            from foamflow.coredb.batch_parameter_db import BatchParametersDB
            if len(stripped) < 2:
                raise DynamicMeshInputError(f"{name} - {tr('BatchableFloatEdit', 'Invalid Batch Parameter')}")
            try:
                value = BatchParametersDB.defaultValue(stripped[1:])
                validateFloat(value, name)
            except LookupError:
                raise DynamicMeshInputError(f"{name} - {tr('BatchableFloatEdit', 'Invalid Batch Parameter')}")
            except ValueError as e:
                raise DynamicMeshInputError(
                    f"{tr('BatchableFloatEdit', 'Invalid default value has been assigned to the batch parameter.')}"
                    f"\n({str(e)})")
            return value
        validateFloat(stripped, name)
        return None
    except (DynamicMeshInputError, ValueError) as e:
        from .shape_rules import number_reason
        raise DynamicMeshInputError(str(e), field='ramp', reason=number_reason(stripped)) from None


def apply_displacement(coeffs, ptype, values: dict):
    """DisplacementCoeffsPage.apply for the point motion type ``ptype`` (a PointMotionType):
    ``values`` (keys not given keep what ``coeffs`` holds) onto ``coeffs``; keys the type
    does not show are not read."""
    from foamflow.base.dynamic_mesh.point_displacement import ProjectMode
    pmt = _mb().PointMotionType
    check_displacement_dict(values)
    v = {**displacement_values(coeffs), **values}
    if ptype == pmt.SURFACE_SLIP_DISPLACEMENT:
        text = _text(v['geometry']).strip()
        try:
            parsed = json.loads(text or '{}')
        except ValueError as e:
            raise DynamicMeshInputError(tr(_DCP, 'The geometry must be a JSON dictionary: {0}').format(e),
                                        field='geometry', reason='not_json') from None
        if not isinstance(parsed, dict) or not parsed:
            raise DynamicMeshInputError(
                tr(_DCP, 'Surface slip needs a geometry dictionary naming the projection surface.'),
                field='geometry', reason='no_geometry')
        coeffs.geometry = json.dumps(parsed)
        coeffs.projectMode = ProjectMode(v['project_mode'])
        coeffs.projectDirection = _vector(v['project_direction'], tr(_DCP, 'Project direction'), 'project_direction')
        coeffs.wedgePlane = v['wedge_plane']
        coeffs.frozenPointsZone = _text(v['frozen_points_zone']).strip()
        return coeffs
    coeffs.omega = pfloat(_text(v['omega']), tr(_DCP, 'Angular frequency'), 'omega')
    if ptype == pmt.ANGULAR_OSCILLATING_DISPLACEMENT:
        coeffs.angularAmplitude = pfloat(_text(v['angular_amplitude']), tr(_DCP, 'Amplitude'), 'angular_amplitude')
        coeffs.axis = _vector(v['axis'], tr(_DCP, 'Axis'), 'axis')
        coeffs.origin = _vector(v['origin'], tr(_DCP, 'Origin'), 'origin')
        coeffs.angle0 = pfloat(_text(v['angle0']), tr(_DCP, 'Initial angle'), 'angle0')
        return coeffs
    coeffs.amplitude = _vector(v['amplitude'], tr(_DCP, 'Amplitude'), 'amplitude')
    if ptype == pmt.WAVE_DISPLACEMENT:
        coeffs.waveNumber = _vector(v['wave_number'], tr(_DCP, 'Wave number'), 'wave_number')
        for key, attr in _RAMP_ATTRS.items():
            setattr(coeffs, attr, ramp_value(getattr(coeffs, attr), v[key]))
    return coeffs


# ---------------------------------------------------------------------------
# Rigid Body Motion dialog

def apply_rigid_body(rbm, values: dict, restraints=None):
    """RigidBodyMotionDialog._accept: ``values`` (keys not given keep what ``rbm`` holds)
    checked in the dialog's order, then written. ``restraints`` is the dialog's restraint
    list; without it ``values['restraints']`` (uuids of ``rbm``'s restraints, in the new
    order) keeps, reorders and removes them. The orders are renumbered."""
    from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodyDynamicsSolverType, RigidBodySolver
    mb = _mb()
    check_rigid_body_dict(values)
    v = {**rigid_body_values(rbm), **values}
    if restraints is None:
        known = {str(r.uuid): r for r in rbm.restraints}
        order = list(v['restraints'])
        unknown = [u for u in order if u not in known]
        if unknown or len(order) != len(set(order)):
            raise DynamicMeshInputError(f'restraints: uuids of this rigid body, each once; unknown: {unknown}; '
                                        f'known: {sorted(known)}', field='restraints', reason='unknown_restraint')
        restraints = [known[u] for u in order]

    # DMPHYS phase 3 (owner 2026-11-19): OpenFOAM 13 requires the mass and divides by it
    # (sixDoFRigidBodyMotion.C:129,289): blank -> required, 0 -> refused, negative -> warned
    from .solver_limits import six_dof_mass_refusal, six_dof_mass_warnings, six_dof_moment_required
    if (reason := six_dof_mass_refusal(v['mass'], tr(_RBM, 'Mass')))[0]:
        raise DynamicMeshInputError(reason[1], field='mass', reason=reason[0])
    mass = pfloat(_text(v['mass']), tr(_RBM, 'Mass'), 'mass')
    centerOfMass = _vector(v['center_of_mass'], 'Center of Mass', 'center_of_mass')
    centerOfRotation = _vector(v['center_of_rotation'], 'Center of Rotation', 'center_of_rotation')
    orientation = [pfloat(_text(x), tr(_RBM, 'Orientation'), 'orientation') for x in v['orientation']]
    if required := six_dof_moment_required(v['moment_of_inertia'], tr(_RBM, 'Moment of Inertia')):
        raise DynamicMeshInputError(required, field='moment_of_inertia', reason='required')
    momentOfInertia = [pfloat(_text(x), tr(_RBM, 'Moment of Inertia'), 'moment_of_inertia')
                       for x in v['moment_of_inertia']]
    translationalConstraintType = mb.TranslationalConstraintType(v['translational_constraint'])
    direction = _vector(v['direction'], 'Direction', 'direction')
    normal = _vector(v['normal'], 'Normal', 'normal')
    rotationalConstraintType = mb.RotationalConstraintType(v['rotational_constraint'])
    axis = _vector(v['axis'], 'Axis', 'axis')
    # Q-DMPHYS-10 (owner yes 2026-11-19): the axis constraint's
    # limitAngle, clockwise and counterclockwise are removed: OpenFOAM 13 reads only axis
    # (sixDoFRigidBodyMotion/constraints/axis/axis.C:95). The rigid_body parameter has no
    # clockwise/counterclockwise key (refused as unknown_key), and nothing is stored.
    #
    #
    useBoundaryOrientation = bool(v['use_boundary_orientation'])
    constraintOrientation = [pfloat(_text(x), tr(_RBM, 'Constraint Orientation'), 'constraint_orientation')
                             for x in v['constraint_orientation']]
    solverType = RigidBodyDynamicsSolverType(v['solver_type'])
    # DMPHYS A1 (owner rule 2026-11-19): no FoamFlow range; solver_limits.check_solver refuses only
    # what OpenFOAM 13 replaces (the Newmark beta floor) and warns about the rest
    unit = {key: pfloat(_text(v[key]), tr(_RBM, label), key) for key, label in _UNIT_RANGE}
    solver = RigidBodySolver(
        solverType=solverType,
        velocityIntegrationCoefficient=unit['velocity_integration_coefficient'],
        positionIntegrationCoefficient=unit['position_integration_coefficient'],
        offCenteringAccelerationCoefficient=unit['off_centering_acceleration_coefficient'],
        offCenteringVelocityCoefficient=unit['off_centering_velocity_coefficient'],
    )
    accelerationRelaxationFactor = pfloat(_text(v['acceleration_relaxation_factor']), tr(_RBM, 'Acceleration Relaxation Factor'),
                        'acceleration_relaxation_factor')
    accelerationDampingFactor = pfloat(_text(v['acceleration_damping_factor']), tr(_RBM, 'Acceleration Damping Factor'),
                     'acceleration_damping_factor')
    # DMPHYS A1/A2: the beta floor is refused, the rest warned (solver_limits.py has the OpenFOAM
    # 13 sources); a zero principal moment is a division by zero (sixDoFRigidBodyMotionI.H:82-98).
    from .solver_limits import check_solver, six_dof_moment_refusal, six_dof_moment_warnings, warn
    if refusal := six_dof_moment_refusal(momentOfInertia, tr(_RBM, 'Moment of Inertia')):
        raise DynamicMeshInputError(refusal, field='moment_of_inertia', reason='zero')
    for sentence in six_dof_moment_warnings(momentOfInertia, tr(_RBM, 'Moment of Inertia')):
        warn('moment_of_inertia', sentence)
    for sentence in six_dof_mass_warnings(mass, tr(_RBM, 'Mass')):
        warn('mass', sentence)
    check_solver(solverType, unit['velocity_integration_coefficient'], unit['position_integration_coefficient'],
                 unit['off_centering_acceleration_coefficient'], unit['off_centering_velocity_coefficient'],
                 accelerationRelaxationFactor, accelerationDampingFactor,
                 labels={**{key: tr(_RBM, label) for key, label in _UNIT_RANGE},
                         'acceleration_relaxation_factor': tr(_RBM, 'Acceleration Relaxation Factor'),
                         'acceleration_damping_factor': tr(_RBM, 'Acceleration Damping Factor')})

    rbm.mass = mass
    rbm.centerOfMass = centerOfMass
    rbm.centerOfRotation = centerOfRotation
    rbm.orientation = orientation
    rbm.momentOfInertia = momentOfInertia
    rbm.translationalConstraintType = translationalConstraintType
    rbm.direction = direction
    rbm.normal = normal
    rbm.rotationalConstraintType = rotationalConstraintType
    rbm.axis = axis
    # Q-DMPHYS-10 (owner yes 2026-11-19): no limitAngle,
    # clockwise or counterclockwise
    # is stored
    rbm.useBoundaryOrientation = useBoundaryOrientation
    rbm.constraintOrientation = constraintOrientation
    for i, r in enumerate(restraints):
        r.order = i + 1
    rbm.restraints = restraints
    rbm.solver = solver
    rbm.accelerationRelaxationFactor = accelerationRelaxationFactor
    rbm.accelerationDampingFactor = accelerationDampingFactor
    return rbm


# ---------------------------------------------------------------------------
# Point Motion dialog

def accept_point_motion(entry, ptype, use_fixed_normal: bool, normal, functions, rigid_body, displacement,
                        displacement_input: dict):
    """PointMotionDialog._accept on what the dialog holds: the type, the normal group and
    its three texts, the motion functions and rigid body motion (the dialog's copies,
    already accepted by their own dialogs), the displacement copy and the page's fields."""
    mb = _mb()
    if ptype == mb.PointMotionType.PRESCRIBED_MOTION and not functions:
        raise DynamicMeshInputError(tr(_PMD, 'At least one motion function must be defined.'), field='functions',
                                    reason='no_function')
    for i, mf in enumerate(functions):
        mf.order = i + 1
    normal = _vector(normal, tr(_PMD, 'Normal'), 'normal')
    if ptype in mb.DISPLACEMENT_COEFF_TYPES:
        apply_displacement(displacement, ptype, displacement_input)
        entry.displacement = displacement
    entry.pointMotionType = ptype
    entry.useFixedNormal = bool(use_fixed_normal)
    entry.normal = normal
    entry.motionFunctions = functions
    entry.rigidBodyMotion = rigid_body
    return entry


def check_point_motion_dict(values: dict):
    _check_keys(values, POINT_MOTION_KEYS, 'values')
    if 'point_motion_type' in values:
        _check_choice('point_motion_type', values['point_motion_type'], [t.value for t in _mb().PointMotionType])
    if 'use_fixed_normal' in values and not isinstance(values['use_fixed_normal'], bool):
        raise DynamicMeshInputError('use_fixed_normal: true or false', field='use_fixed_normal', reason='not_a_flag')
    if 'normal' in values and not _is_texts(values['normal'], 3):
        raise DynamicMeshInputError('normal: a vector of three texts', field='normal', reason='not_a_vector')
    if 'functions' in values and not (isinstance(values['functions'], list)
                                      and all(isinstance(f, dict) for f in values['functions'])):
        raise DynamicMeshInputError('functions: a list of motion function dicts', field='functions',
                                    reason='not_a_list')
    if 'rigid_body' in values:
        check_rigid_body_dict(values['rigid_body'])
    if 'displacement' in values:
        check_displacement_dict(values['displacement'])


def _point_motion_state(entry, values: dict, keep_import: bool):
    """The dialog's state after the plain dict's input: type, normal, functions, rigid body, displacement."""
    from .motion_rules import build_functions
    mb = _mb()
    bcid = entry.boundary
    ptype = entry.pointMotionType
    if 'point_motion_type' in values:
        ptype = mb.PointMotionType(values['point_motion_type'])
        if ptype != entry.pointMotionType and ptype.value not in offered_types(bcid):
            raise DynamicMeshInputError(f'point_motion_type: the type dialog does not offer {ptype.value!r} for '
                                        f'this boundary; offered: {offered_types(bcid)}',
                                        field='point_motion_type', reason='not_offered')
    if 'functions' in values:
        known = {str(mf.uuid) for mf in entry.motionFunctions}
        offered = offered_function_types(bcid)
        for i, f in enumerate(values['functions']):
            if f.get('uuid') not in known and f.get('type') not in offered:
                raise DynamicMeshInputError(f'functions[{i}]: the Add menu does not offer {f.get("type")!r} for '
                                            f'this boundary; offered: {offered}', field='type',
                                            reason='not_offered' if f.get('type') in FUNCTION_MENU else 'not_a_choice')
        functions = build_functions(values['functions'], entry.motionFunctions, keep_import=keep_import)
    else:
        functions = [copy.deepcopy(mf) for mf in entry.motionFunctions]
    rigid_body = copy.deepcopy(entry.rigidBodyMotion)
    if 'rigid_body' in values:
        apply_rigid_body(rigid_body, values['rigid_body'])
    return (ptype, values.get('use_fixed_normal', entry.useFixedNormal), values.get('normal', _texts(entry.normal)),
            functions, rigid_body, copy.deepcopy(entry.displacement), dict(values.get('displacement', {})))


def update_point_motion(entry, values: dict):
    """The Point Motion dialog's OK from a plain dict (keys not given keep what ``entry``
    holds). Refused as a whole with the first sentence: a function's, the rigid body's,
    then the dialog's own. A six-DoF table import is kept only when everything passes."""
    check_point_motion_dict(values)
    accept_point_motion(copy.deepcopy(entry), *_point_motion_state(entry, values, keep_import=False))
    return accept_point_motion(entry, *_point_motion_state(entry, values, keep_import=True))


# ---------------------------------------------------------------------------
# defect stage (tail, cited lines keep their place)
# FF-0276 (VF3-G1): the Rigid Body Motion dialog's restraints by value. An item of
# ``rigid_body.restraints`` is the uuid of a stored restraint (kept as it is) or a
# restraint as a plain dict: ``{type, ...its dialog's keys}`` adds one (Add Restraint),
# ``{uuid, type, ...}`` of a stored restraint of that type edits it (the list's Edit).
# The list order is the new order. allow_slack is not offered here: the dialog hides
# it for the six-DoF solver and sends false (FA-RP3-1).

_check_rigid_body_uuids_only = check_rigid_body_dict


def check_rigid_body_dict(values: dict):     # noqa: F811
    if not isinstance(values, dict) or 'restraints' not in values:
        return _check_rigid_body_uuids_only(values)
    _check_rigid_body_uuids_only({k: v for k, v in values.items() if k != 'restraints'})
    items = values['restraints']
    if not (isinstance(items, list) and all(isinstance(u, (str, dict)) for u in items)):
        raise DynamicMeshInputError('restraints: a list of restraint uuids or restraint objects',
                                    field='restraints', reason='not_a_list')


check_rigid_body_dict.__wrapped__ = _check_rigid_body_uuids_only


def restraints_by_value(rbm, items: list) -> list:
    """The new restraint list of ``rbm`` from uuids and plain dicts (see above)."""
    from foamflow.base.dynamic_mesh.restraint import sixDoFRestraintTypes
    from . import rbd_rules as rr
    known = {str(r.uuid): r for r in rbm.restraints}
    seen, out = set(), []
    for i, item in enumerate(items, 1):
        d = dict(item) if isinstance(item, dict) else None
        uid = item if d is None else d.pop('uuid', None)
        if uid is not None:
            uid = str(uid)
            if uid not in known or uid in seen:
                raise DynamicMeshInputError(f'restraints: uuids of this rigid body, each once; unknown or repeated: '
                                            f'{uid}; known: {sorted(known)}', field='restraints',
                                            reason='unknown_restraint')
            seen.add(uid)
        if d is None:
            out.append(known[uid])
            continue
        if d.get('allow_slack'):
            # the six-DoF linearSpring reads anchor, refAttachmentPt, stiffness, damping and restLength
            # only (OpenFOAM 13 src/rigidBodyMotion/sixDoFRigidBodyMotion/sixDoFRigidBodyMotion/restraints/
            # linearSpring/linearSpring.C:113-117); allowSlack is read by the rigid-body-dynamics
            # linearSpring (rigidBodyDynamics/restraints/linearSpring/linearSpring.C:129)
            raise DynamicMeshInputError('restraints: allow_slack is accepted only for a translational spring of a '
                                        'rigid-body-dynamics body: the six-DoF linearSpring of a moving boundary '
                                        'reads no allowSlack (OpenFOAM 13), so leave it out or false here',
                                        field='allow_slack', reason='not_applicable')
        if uid is not None:
            stored = known[uid]
            if d.get('type', stored.restraintType.value) != stored.restraintType.value:
                raise DynamicMeshInputError(f'restraints: {uid} is a {stored.restraintType.value} restraint and a '
                                            "restraint's type does not change (its dialog edits only its values); "
                                            'a restraint of another type is a new item without a uuid',
                                            field='type', reason='type_changed')
            d.pop('type', None)
            r = copy.deepcopy(stored)
            r.order = i
            out.append(rr.apply_restraint(r, d))
        else:
            out.append(rr.build_restraint(d, i, sixDoFRestraintTypes()))
    return out


_apply_rigid_body_uuids_only = apply_rigid_body


def apply_rigid_body(rbm, values: dict, restraints=None):     # noqa: F811
    if restraints is None and isinstance(values, dict) and isinstance(values.get('restraints'), list) \
            and any(isinstance(u, dict) for u in values['restraints']):
        check_rigid_body_dict(values)
        restraints = restraints_by_value(rbm, values['restraints'])
    return _apply_rigid_body_uuids_only(rbm, values, restraints=restraints)


apply_rigid_body.__wrapped__ = _apply_rigid_body_uuids_only
_boundary_values_without_restraints = boundary_values


def boundary_values(entry) -> dict:     # noqa: F811
    """... plus ``restraints``: the rigid body's restraints by value (``{uuid, type, ...}``, in
    order), the dicts ``rigid_body.restraints`` takes back."""
    from . import rbd_rules as rr
    out = _boundary_values_without_restraints(entry)
    out['restraints'] = [{'uuid': str(r.uuid), **rr.restraint_values(r)} for r in entry.rigidBodyMotion.restraints]
    return out


boundary_values.__wrapped__ = _boundary_values_without_restraints


# ---------------------------------------------------------------------------
# DMPHYS phase 3 (owner answers 2026-11-19): window and API equal for the six-DoF mass and
# moments that OpenFOAM 13 requires (sixDoFRigidBodyMotion.C:129-130, no default).
# * The Point Motion dialog's OK holds the rigid body its own dialog accepted; it checks the body
#   only when that dialog is opened. A ``rigid_body`` dict equal to the stored body is therefore
#   not re-checked (an unchanged old body is refused where it matters: below, and at the Save).
# * The window commits a rigidBodyMotion boundary at the page Save, which refuses a missing or
#   zero mass or moment (solver_limits.motion_refusals). dynamic_mesh.moving_boundary.update is
#   its own commit, so it refuses the same, with the same sentence and reason.
_point_motion_state_rechecking = _point_motion_state


def _point_motion_state(entry, values: dict, keep_import: bool):     # noqa: F811
    if isinstance(values, dict) and isinstance(values.get('rigid_body'), dict) \
            and values['rigid_body'] == rigid_body_values(entry.rigidBodyMotion):
        values = {k: v for k, v in values.items() if k != 'rigid_body'}
    return _point_motion_state_rechecking(entry, values, keep_import)


_point_motion_state.__wrapped__ = _point_motion_state_rechecking
_update_point_motion_without_stored_body = update_point_motion


def update_point_motion(entry, values: dict):     # noqa: F811
    from . import solver_limits as sl
    check_point_motion_dict(values)
    ptype, _normal_group, _normal, _functions, rigid_body, *_rest = \
        _point_motion_state(entry, values, keep_import=False)
    if ptype == _mb().PointMotionType.RIGID_BODY_MOTION:
        refusals = sl._six_dof_stored_refusals(rigid_body)
        if refusals:
            field, text = refusals[0]
            raise DynamicMeshInputError(text, field=field, reason=sl.STORED_REASONS.get(text, 'required'))
    return _update_point_motion_without_stored_body(entry, values)


update_point_motion.__wrapped__ = _update_point_motion_without_stored_body
