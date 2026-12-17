# -*- coding: utf-8 -*-
"""Rules of the rigid-body dialogs (work package S5-2): the Guided Rigid Body
wizard, the Body dialog with its joint and restraint lists, the joint dialogs,
the restraint dialogs, the rigid-body extra options (ramp, point zones, mesh
motion) (the solver presets were removed: DMPHYS A1).

A rule takes plain values (texts as typed, flags, lists) and the model object
the dialog edits; it raises ``DynamicMeshInputError`` with the dialog's
sentence and leaves the object untouched when a value is refused. The dialogs
call these rules on OK; the ``dynamic_mesh.rigid_body.*`` commands call the
same rules on the shared model.
"""
from __future__ import annotations

import math
# (enum.Enum served the removed solver presets: DMPHYS A1)

from .rules import DynamicMeshInputError, pfloat, tr

CTX_BODY = 'BodyDialog'
CTX_WIZARD = 'BodyWizard'

NONE_UUID = '00000000-0000-0000-0000-000000000000'


# ---------------------------------------------------------------------------
# Geometry helpers (inertia and orientation presets)

def _pf(value: float):
    from foamflow_core.pfloat import PFloat
    return PFloat(str(value))


def _requirePositive(value: float, name: str) -> None:
    if value <= 0:
        raise ValueError(f'{name} must be positive')


def boxInertia(mass: float, width: float, height: float, depth: float) -> list:
    _requirePositive(mass, 'mass')
    _requirePositive(width, 'width')
    _requirePositive(height, 'height')
    _requirePositive(depth, 'depth')
    ixx = mass * (height ** 2 + depth ** 2) / 12.0
    iyy = mass * (width ** 2 + depth ** 2) / 12.0
    izz = mass * (width ** 2 + height ** 2) / 12.0
    return [_pf(ixx), _pf(0), _pf(0), _pf(iyy), _pf(0), _pf(izz)]


def sphereInertia(mass: float, radius: float) -> list:
    _requirePositive(mass, 'mass')
    _requirePositive(radius, 'radius')
    value = 2.0 * mass * radius ** 2 / 5.0
    return [_pf(value), _pf(0), _pf(0), _pf(value), _pf(0), _pf(value)]


def cylinderInertia(mass: float, radius: float, length: float, axis: str = 'z') -> list:
    _requirePositive(mass, 'mass')
    _requirePositive(radius, 'radius')
    _requirePositive(length, 'length')
    axial = 0.5 * mass * radius ** 2
    transverse = mass * (3.0 * radius ** 2 + length ** 2) / 12.0
    axis = axis.lower()
    if axis == 'x':
        return [_pf(axial), _pf(0), _pf(0), _pf(transverse), _pf(0), _pf(transverse)]
    if axis == 'y':
        return [_pf(transverse), _pf(0), _pf(0), _pf(axial), _pf(0), _pf(transverse)]
    if axis == 'z':
        return [_pf(transverse), _pf(0), _pf(0), _pf(transverse), _pf(0), _pf(axial)]
    raise ValueError('axis must be x, y, or z')


def diagonalInertia(ixx: float, iyy: float, izz: float) -> list:
    _requirePositive(ixx, 'Ixx')
    _requirePositive(iyy, 'Iyy')
    _requirePositive(izz, 'Izz')
    return [_pf(ixx), _pf(0), _pf(0), _pf(iyy), _pf(0), _pf(izz)]


def movingBoundaryDiagonalInertia(ixx: float, iyy: float, izz: float) -> list:
    _requirePositive(ixx, 'Ixx')
    _requirePositive(iyy, 'Iyy')
    _requirePositive(izz, 'Izz')
    return [_pf(ixx), _pf(iyy), _pf(izz)]


def validateBodyInertia(tensor: list) -> list:
    errors = []
    if len(tensor) != 6:
        return ['Rigid-body inertia must contain 6 symmetric tensor values.']
    labels = ('Ixx', 'Ixy', 'Ixz', 'Iyy', 'Iyz', 'Izz')
    values = []
    for label, value in zip(labels, tensor):
        try:
            values.append(float(value))
        except (TypeError, ValueError):
            errors.append(f'{label} is not numeric.')
    if errors:
        return errors
    for label, value in zip(('Ixx', 'Iyy', 'Izz'), (values[0], values[3], values[5])):
        if value <= 0:
            errors.append(f'{label} must be positive.')
    return errors


def _matrixToPfloat(rows: list) -> list:
    from foamflow_core.pfloat import PFloat
    return [PFloat(str(value)) for row in rows for value in row]


def identityOrientation() -> list:
    return _matrixToPfloat([
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ])


def axisAngleOrientation(axis, angleRadians: float) -> list:
    x, y, z = axis.toFloatList()
    mag = math.sqrt(x * x + y * y + z * z)
    if mag == 0:
        raise ValueError('axis must be non-zero')
    x, y, z = x / mag, y / mag, z / mag
    c = math.cos(angleRadians)
    s = math.sin(angleRadians)
    t = 1.0 - c
    return _matrixToPfloat([
        [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
        [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
        [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
    ])


def validateOrientation(matrix: list, tolerance: float = 1e-6) -> list:
    if len(matrix) != 9:
        return ['Orientation must contain 9 matrix values.']
    try:
        rows = [
            [float(matrix[0]), float(matrix[1]), float(matrix[2])],
            [float(matrix[3]), float(matrix[4]), float(matrix[5])],
            [float(matrix[6]), float(matrix[7]), float(matrix[8])],
        ]
    except (TypeError, ValueError):
        return ['Orientation contains a non-numeric value.']

    errors = []
    for index, row in enumerate(rows):
        norm = math.sqrt(sum(v * v for v in row))
        if abs(norm - 1.0) > tolerance:
            errors.append(f'Orientation row {index + 1} is not unit length.')

    for i in range(3):
        for j in range(i + 1, 3):
            dot = sum(rows[i][k] * rows[j][k] for k in range(3))
            if abs(dot) > tolerance:
                errors.append(f'Orientation rows {i + 1} and {j + 1} are not orthogonal.')

    det = (
        rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
        - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
        + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0])
    )
    if abs(det - 1.0) > tolerance:
        errors.append('Orientation determinant must be near +1.')
    return errors


# ---------------------------------------------------------------------------
# Solver presets: REMOVED (DMPHYS A1, owner yes 2026-11-19). The Preset combo of the rigid-body
# Solver group ("Stable Newmark", "Damped Crank-Nicolson", "Symplectic": RigidBodySolverPreset,
# PRESET_LABELS, apply_solver_preset) and its operation dynamic_mesh.rigid_body.solver_preset.apply
# are gone: a preset is not an OpenFOAM 13 concept (rigidBodyMotion.C / rigidBodySolver.C read the
# solver and its coefficients only), and its 0.7 relaxation was a FoamFlow default (v13: 1.0,
# rigidBodyMotion.C:65). The solver is chosen and its coefficients typed in the Solver group, whose
# defaults are the v13 lookupOrDefault values (Newmark.C:50-57, CrankNicolson.C:53-54).
# The lines below are blank comment lines so no register-cited line of this file moves (FF-H712).
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#
#


def solver_values(rbd) -> dict:
    s = rbd.solver
    return {'solver': s.solverType.value,
            'velocity_integration_coefficient': str(s.velocityIntegrationCoefficient),
            'position_integration_coefficient': str(s.positionIntegrationCoefficient),
            'off_centering_acceleration_coefficient': str(s.offCenteringAccelerationCoefficient),
            'off_centering_velocity_coefficient': str(s.offCenteringVelocityCoefficient),
            'acceleration_relaxation_factor': str(rbd.accelerationRelaxationFactor),
            'acceleration_damping_factor': str(rbd.accelerationDampingFactor)}


# ---------------------------------------------------------------------------
# Plain values

def _text(value) -> str:
    return '' if value is None else str(value)


def vector(value, label: str, field: str):
    """VectorWidget.vector(label): each of three texts through PFloat(text, name=label)."""
    from foamflow.base.xml_helper import Vector
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise DynamicMeshInputError(f'{label}: three components are needed', field=field, reason='not_a_vector')
    x, y, z = (_text(c) for c in value)
    return Vector(pfloat(x, label, field), pfloat(y, label, field), pfloat(z, label, field))


def vector_texts(v) -> list:
    return [str(v.x), str(v.y), str(v.z)]


def _batchable(text: str, name: str, field: str, **bounds):
    """BatchableFloatEdit.validate then .batchableNumber(): the text as typed, and the
    default of a batch parameter."""
    from foamflow.base.base import BatchableNumber
    from foamflow_core.validation import validateFloat
    raw = _text(text)
    t = raw.strip()
    low, high = bounds.get('low'), bounds.get('high')
    li, hi = bounds.get('lowInclusive', True), bounds.get('highInclusive', True)
    try:
        if t.startswith('$'):
            from foamflow.coredb.batch_parameter_db import BatchParametersDB
            if len(t) < 2:
                raise ValueError(f"{name} - Invalid Batch Parameter")
            try:
                value = BatchParametersDB.defaultValue(t[1:])
                validateFloat(value, name, low, high, li, hi)
            except LookupError:
                raise ValueError(f"{name} - Invalid Batch Parameter")
            except ValueError as e:
                raise ValueError(f"Invalid default value has been assigned to the batch parameter.\n({str(e)})")
            return BatchableNumber(raw, value)
        validateFloat(t, name, low, high, li, hi)
    except ValueError as e:
        from .shape_rules import number_reason
        raise DynamicMeshInputError(str(e), field=field, reason=number_reason(t)) from None
    from .shape_rules import number_check
    number_check(t, field, name)
    return BatchableNumber(raw, None)


FUNCTION1_TYPES = ('constant', 'table')


def function1_values(data, vector_valued: bool = False) -> dict:
    """A Function1 (constant / table) as the plain dict of its widget."""
    if vector_valued:
        return {'type': data.type.value, 'constant': vector_texts(data.constant),
                'table': [[r.t, r.x, r.y, r.z] for r in data.table or []]}
    return {'type': data.type.value, 'constant': data.constant.text,
            'table': [[r.t, r.v] for r in data.table or []]}


def _function1_type(values: dict, field: str):
    from foamflow.base.constants import Function1Type
    t = values.get('type', 'constant')
    if t not in FUNCTION1_TYPES:
        raise DynamicMeshInputError(f'{field}: type must be one of {", ".join(FUNCTION1_TYPES)}',
                                    field=f'{field}.type', reason='not_a_choice')
    return Function1Type(t)


def _rows(values: dict, width: int, field: str) -> list:
    rows = values.get('table') or []
    out = []
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != width:
            raise DynamicMeshInputError(f'{field}: each table row needs {width} numbers',
                                        field=f'{field}.table', reason='bad_row')
        try:
            [float(c) for c in row]
        except (TypeError, ValueError):
            raise DynamicMeshInputError(f'{field}: table values must be numbers',
                                        field=f'{field}.table', reason='not_a_number') from None
        out.append([str(c) for c in row])
    return out


def function1_scalar(values: dict, name: str, field: str, data, **bounds):
    """Function1ScalarWidget.validate(name) then .updateData(data): the type, and only the
    constant or only the table (the other part keeps what ``data`` had). ``data`` is
    changed only when nothing is refused; it is returned."""
    from foamflow.base.base import Function1ScalarRow
    from foamflow.base.constants import Function1Type
    values = values or {}
    ftype = _function1_type(values, field)
    if ftype == Function1Type.CONSTANT:
        number = _batchable(values.get('constant', ''), name, f'{field}.constant', **bounds)
        data.type = ftype
        data.constant = number
        return data
    rows = _rows(values, 2, field) if 'table' in values else [[r.t, r.v] for r in data.table or []]
    if not rows:
        raise DynamicMeshInputError(f'{name}: the table needs at least one row (use Show/Edit).',
                                    field=f'{field}.table', reason='empty_table')
    data.type = ftype
    data.table = [Function1ScalarRow(*r) for r in rows]
    return data


def function1_vector(values: dict, name: str, field: str, data):
    """Function1VectorWidget.validate(name) then .updateData(data)."""
    from foamflow.base.base import Function1VectorRow
    from foamflow.base.constants import Function1Type
    values = values or {}
    ftype = _function1_type(values, field)
    if ftype == Function1Type.CONSTANT:
        v = vector(values.get('constant'), name, f'{field}.constant')
        data.type = ftype
        data.constant = v
        return data
    rows = _rows(values, 4, field) if 'table' in values else [[r.t, r.x, r.y, r.z] for r in data.table or []]
    if not rows:
        raise DynamicMeshInputError(f'{name}: the table needs at least one row (use Show/Edit).',
                                    field=f'{field}.table', reason='empty_table')
    data.type = ftype
    data.table = [Function1VectorRow(*r) for r in rows]
    return data


def check_keys(values: dict, keys, what: str) -> None:
    if not isinstance(values, dict):
        raise DynamicMeshInputError(f'{what}: an object is needed', field='values', reason='not_an_object')
    unknown = sorted(set(values) - set(keys))
    if unknown:
        raise DynamicMeshInputError(f'{what}: unknown keys {", ".join(unknown)}; known: {", ".join(keys)}',
                                    field=unknown[0], reason='unknown_key')


# ---------------------------------------------------------------------------
# Joints

JOINT_TYPES = ('prismatic', 'revolute', 'spherical', 'rotating', 'floating', 'rigid', 'function', 'functionDot')
JOINT_KEYS = {
    'prismatic': ('direction',), 'revolute': ('axis',), 'rotating': ('axis', 'motion'),
    'function': ('function', 'delta'), 'functionDot': ('function', 'delta'),
    'spherical': (), 'floating': (), 'rigid': (),
}
# the joints the Body dialog's Add Joint menu adds without a dialog
JOINTS_WITHOUT_DIALOG = ('spherical', 'floating', 'rigid')


def joint_type(value: str):
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import JointType
    if value not in JOINT_TYPES:
        raise DynamicMeshInputError(f'joint type must be one of {", ".join(JOINT_TYPES)}',
                                    field='type', reason='not_a_choice')
    return JointType(value)


def joint_values(joint) -> dict:
    t = joint.jointType.value
    out = {'type': t}
    if t == 'prismatic':
        out['direction'] = vector_texts(joint.direction)
    elif t == 'revolute':
        out['axis'] = vector_texts(joint.axis)
    elif t == 'rotating':
        out['axis'] = [float(joint.axis.x), float(joint.axis.y), float(joint.axis.z)]
        out['motion'] = _plain(joint.motion)
    elif t in ('function', 'functionDot'):
        out['function'] = function1_values(joint.function) if joint.function is not None else None
        out['delta'] = joint.delta
    return out


def _plain(value):
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _floats(value):
    """The rate spec as the rotating joint dialog builds it: numbers as floats (spin boxes)."""
    if isinstance(value, dict):
        return {k: _floats(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_floats(v) for v in value]
    if isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return value


def rotating_axis(axis) -> list:
    if not isinstance(axis, (list, tuple)) or len(axis) != 3:
        raise DynamicMeshInputError('Axis: three components are needed', field='axis', reason='not_a_vector')
    try:
        return [float(a) for a in axis]
    except (TypeError, ValueError):
        raise DynamicMeshInputError('Axis: the components must be numbers', field='axis',
                                    reason='not_a_number') from None


def apply_joint(joint, values: dict):
    """OK of the joint's dialog (prismatic / revolute / rotating / function / functionDot)."""
    from foamflow.base.base import BatchableNumber, Function1Scalar
    from foamflow.base.xml_helper import Vector
    from foamflow_core.pfloat import PFloat
    t = joint.jointType.value
    check_keys({k: v for k, v in values.items() if k != 'type'}, JOINT_KEYS[t], f'{t} joint')
    if t == 'prismatic':
        joint.direction = vector(values['direction'] if 'direction' in values else vector_texts(joint.direction),
                                 'Direction', 'direction')
    elif t == 'revolute':
        joint.axis = vector(values['axis'] if 'axis' in values else vector_texts(joint.axis), 'Axis', 'axis')
    elif t == 'rotating':
        from foamflow.services.dynamic_mesh.remesh import motion_input as mi
        axis = rotating_axis(values.get('axis', [0.0, 0.0, 1.0]))
        spec = _floats(values.get('motion'))
        if not isinstance(spec, dict):
            raise DynamicMeshInputError('motion: an object with the rate kind is needed', field='motion',
                                        reason='not_an_object')
        try:
            mi.vector_spec(spec, axis)       # the same check the writer and the preflight make
        except ValueError as e:
            raise DynamicMeshInputError(str(e), field='motion', reason='refused') from None
        joint.axis = Vector(*(PFloat(repr(float(a))) for a in axis))
        joint.motion = spec
    elif t in ('function', 'functionDot'):
        label = tr('FunctionJointDialog', 'function')
        current = joint.function if joint.function is not None else Function1Scalar(constant=BatchableNumber('0'))
        staged = Function1Scalar(type=current.type, constant=current.constant, table=list(current.table or []))
        function1_scalar(values.get('function') or {}, label, 'function', staged)
        delta = _text(values.get('delta', '')).strip()
        if delta:
            try:
                ok = float(delta) > 0
            except ValueError:
                ok = False
            if not ok:
                raise DynamicMeshInputError(tr('FunctionJointDialog', 'delta must be a positive number.'),
                                            field='delta', reason='not_positive')
        current.type, current.constant, current.table = staged.type, staged.constant, staged.table
        joint.function = current
        joint.delta = delta
    return joint


def build_joint(values: dict):
    """A joint of the Add Joint menu from its plain values (the dialog's OK when it has one)."""
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import Joint
    if not isinstance(values, dict):
        raise DynamicMeshInputError('a joint is an object with its type', field='joints', reason='not_an_object')
    joint = Joint(jointType=joint_type(values.get('type')))
    if joint.jointType.value not in JOINTS_WITHOUT_DIALOG:
        apply_joint(joint, values)
    else:
        check_keys({k: v for k, v in values.items() if k != 'type'}, (), f'{joint.jointType.value} joint')
    return joint


# ---------------------------------------------------------------------------
# Restraints

RESTRAINT_KEYS = {
    'simpleDamper': ('damping_constant',),
    'translationalSpring': ('attachment_point', 'anchor_point', 'rest_length', 'spring_constant',
                            'damping_constant', 'allow_slack'),
    'rotationalSpring': ('axis', 'spring_constant', 'damping_constant', 'use_boundary_orientation', 'orientation'),
    'axialAngularSpring': ('axis', 'spring_constant', 'damping_constant', 'use_boundary_orientation',
                           'orientation'),
    'sphericalAngularSpring': ('axis', 'spring_constant', 'damping_constant', 'use_boundary_orientation',
                               'orientation'),
    'sphericalAngularDamper': ('damping_constant',),
    'externalForce': ('location', 'force'),
    'propellerDiskForce': (),
}
CTX_RESTRAINT = {'simpleDamper': 'SimpleDamperDialog', 'translationalSpring': 'TranslationalSpringDialog',
                 'rotationalSpring': 'RotationalSpringDialog', 'axialAngularSpring': 'RotationalSpringDialog',
                 'sphericalAngularSpring': 'RotationalSpringDialog',
                 'sphericalAngularDamper': 'SphericalAngularDamperDialog', 'externalForce': 'ExternalForceDialog',
                 'propellerDiskForce': 'PropellerDiskForceDialog'}


def restraint_type(value: str, offered=None):
    from foamflow.base.dynamic_mesh.restraint import RestraintType, rigidBodyRestraintTypes
    offered = [t.value for t in (offered if offered is not None else rigidBodyRestraintTypes())]
    if value not in offered:
        known = value in {t.value for t in RestraintType}
        raise DynamicMeshInputError(f'restraint type must be one of {", ".join(offered)}',
                                    field='type', reason='not_offered' if known else 'not_a_choice')
    return RestraintType(value)


def restraint_values(restraint) -> dict:
    t = restraint.restraintType.value
    out = {'type': t}
    keys = RESTRAINT_KEYS[t]
    if 'damping_constant' in keys:
        out['damping_constant'] = str(restraint.dampingConstant)
    if 'spring_constant' in keys:
        out['spring_constant'] = str(restraint.springConstant)
    if 'rest_length' in keys:
        out['rest_length'] = str(restraint.restLength)
    if 'attachment_point' in keys:
        out['attachment_point'] = vector_texts(restraint.attachmentPoint)
        out['anchor_point'] = vector_texts(restraint.anchorPoint)
        out['allow_slack'] = bool(restraint.allowSlack)
    if 'axis' in keys:
        out['axis'] = vector_texts(restraint.axis)
        out['use_boundary_orientation'] = bool(restraint.useBoundaryOrientation)
        out['orientation'] = [str(v) for v in restraint.orientation]
    if t == 'externalForce':
        from foamflow.base.base import Function1Vector
        out['location'] = vector_texts(restraint.location)
        out['force'] = function1_values(restraint.forceFunction if restraint.forceFunction is not None
                                        else Function1Vector(constant=restraint.force), vector_valued=True)
    return out


def _orientation(values, label: str, field: str) -> list:
    if not isinstance(values, (list, tuple)) or len(values) != 9:
        raise DynamicMeshInputError(f'{label}: nine values are needed', field=field, reason='not_a_tensor')
    return [pfloat(_text(v), label, field) for v in values]


def apply_restraint(restraint, values: dict):
    """OK of the restraint's dialog. A key left out keeps what the restraint has (the
    rotational spring of a dialog without the orientation group sends no orientation)."""
    from foamflow.base.base import Function1Vector
    from foamflow.base.constants import Function1Type
    t = restraint.restraintType.value
    ctx = CTX_RESTRAINT[t]
    check_keys({k: v for k, v in values.items() if k != 'type'}, RESTRAINT_KEYS[t], f'{t} restraint')

    def num(key, label, **bounds):
        return pfloat(_text(values.get(key, '')), tr(ctx, label), key, **bounds)

    if t == 'simpleDamper':
        if 'damping_constant' in values:
            restraint.dampingConstant = num('damping_constant', 'Damping Constant')
    elif t == 'translationalSpring':
        attachment = vector(values['attachment_point'] if 'attachment_point' in values
                            else vector_texts(restraint.attachmentPoint), 'Attachment Point', 'attachment_point')
        anchor = vector(values['anchor_point'] if 'anchor_point' in values else vector_texts(restraint.anchorPoint),
                        'Anchor Point', 'anchor_point')
        rest = num('rest_length', 'Rest Length') if 'rest_length' in values else restraint.restLength
        spring = num('spring_constant', 'Spring Constant') if 'spring_constant' in values else restraint.springConstant
        damping = (num('damping_constant', 'Damping Constant') if 'damping_constant' in values
                   else restraint.dampingConstant)
        restraint.attachmentPoint, restraint.anchorPoint = attachment, anchor
        restraint.restLength, restraint.springConstant, restraint.dampingConstant = rest, spring, damping
        restraint.allowSlack = bool(values.get('allow_slack', restraint.allowSlack))
    elif t in ('rotationalSpring', 'axialAngularSpring', 'sphericalAngularSpring'):
        axis = vector(values['axis'] if 'axis' in values else vector_texts(restraint.axis), 'Axis', 'axis')
        spring = (num('spring_constant', 'Spring Constant') if 'spring_constant' in values
                  else restraint.springConstant)
        damping = (num('damping_constant', 'Damping Constant') if 'damping_constant' in values
                   else restraint.dampingConstant)
        shows = 'orientation' in values or 'use_boundary_orientation' in values
        if shows:
            use = bool(values.get('use_boundary_orientation', restraint.useBoundaryOrientation))
            orientation = _orientation(values['orientation'] if 'orientation' in values
                                       else [str(v) for v in restraint.orientation],
                                       tr(ctx, 'Orientation'), 'orientation')
        restraint.axis, restraint.springConstant, restraint.dampingConstant = axis, spring, damping
        if shows:
            restraint.useBoundaryOrientation = use
            restraint.orientation = orientation
    elif t == 'sphericalAngularDamper':
        if 'damping_constant' in values:
            restraint.dampingConstant = num('damping_constant', 'Damping Coefficient')
    elif t == 'externalForce':
        location = vector(values['location'] if 'location' in values else vector_texts(restraint.location),
                          'Location', 'location')
        force = values.get('force')
        if force is None:
            force = function1_values(restraint.forceFunction if restraint.forceFunction is not None
                                     else Function1Vector(constant=restraint.force), vector_valued=True)
        function = Function1Vector()
        function1_vector(force, 'Force', 'force', function)
        restraint.location = location
        if function.type == Function1Type.CONSTANT:
            restraint.force = function.constant
            restraint.forceFunction = None
        else:
            restraint.forceFunction = function
    return restraint


def build_restraint(values: dict, order: int, offered=None):
    """A restraint of the Add Restraint menu with the values of its dialog's OK."""
    from uuid import uuid4
    from foamflow.base.dynamic_mesh.restraint import Restraint
    if not isinstance(values, dict):
        raise DynamicMeshInputError('a restraint is an object with its type', field='restraints',
                                    reason='not_an_object')
    restraint = Restraint(uuid=uuid4(), order=order, restraintType=restraint_type(values.get('type'), offered))
    return apply_restraint(restraint, values)


# ---------------------------------------------------------------------------
# Bodies

BODY_TYPES = ('rigidBody', 'cuboid', 'sphere', 'masslessBody')
BODY_KEYS = ('name', 'parent', 'mass', 'center_of_mass', 'local_origin', 'orientation', 'moment_of_inertia',
             'boundaries', 'deformation_offset', 'deformation_distance', 'body_type', 'cuboid_size',
             'sphere_radius', 'merge_with', 'joints', 'restraints')


def body_values(body) -> dict:
    return {
        'name': body.name, 'parent': str(body.parent), 'mass': str(body.mass),
        'center_of_mass': vector_texts(body.centerOfMass), 'local_origin': vector_texts(body.localOrigin),
        'orientation': [str(v) for v in body.orientation],
        'moment_of_inertia': [str(v) for v in body.momentOfInertia],
        'boundaries': [str(b) for b in body.boundaries],
        'deformation_offset': str(body.deformationOffset), 'deformation_distance': str(body.deformationDistance),
        'body_type': body.bodyType.value, 'cuboid_size': vector_texts(body.cuboidSize),
        'sphere_radius': str(body.sphereRadius), 'merge_with': str(body.mergeWith),
        'joints': [joint_values(j) for j in body.joints],
        'restraints': [restraint_values(r) for r in sorted(body.restraints, key=lambda r: r.order)],
    }


def _uuid(text, field):
    from uuid import UUID
    try:
        return UUID(str(text) if text else NONE_UUID)
    except ValueError:
        raise DynamicMeshInputError(f'{field}: not a body', field=field, reason='unknown_body') from None


def apply_body(body, values: dict, existing_names, joints=None, restraints=None):
    """OK of the Body dialog. ``values`` holds the dialog's fields (texts as typed;
    parent / merge_with a body uuid, '' = none); ``joints`` / ``restraints`` the
    lists the dialog built (None keeps the body's)."""
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import BodyType
    check_keys(values, BODY_KEYS, 'body')
    name = values.get('name', body.name)
    if name in existing_names:
        raise DynamicMeshInputError(tr(CTX_BODY, 'The name "{0}" is already in use.').format(name),
                                    field='name', reason='duplicate_name', name=name)
    boundaries = list(values['boundaries']) if 'boundaries' in values else list(body.boundaries)
    if not boundaries:
        raise DynamicMeshInputError(tr(CTX_BODY, 'At least one boundary must be selected.'),
                                    field='boundaries', reason='required')
    bt = values.get('body_type', body.bodyType.value)
    if bt not in BODY_TYPES:
        raise DynamicMeshInputError(f'body_type must be one of {", ".join(BODY_TYPES)}', field='body_type',
                                    reason='not_a_choice')
    bodyType = BodyType(bt)

    def text(key, current):
        return _text(values[key]) if key in values else str(current)

    def vec(key, current):
        return values[key] if key in values else vector_texts(current)

    mass = (body.mass if bodyType == BodyType.MASSLESS_BODY
            else pfloat(text('mass', body.mass), tr(CTX_BODY, 'Mass'), 'mass'))   # phase 3: v13 rule in the wrapper
    centerOfMass = vector(vec('center_of_mass', body.centerOfMass), 'Center of Mass', 'center_of_mass')
    localOrigin = vector(vec('local_origin', body.localOrigin), 'Local Origin', 'local_origin')
    orientation = _orientation(values['orientation'] if 'orientation' in values
                               else [str(v) for v in body.orientation], tr(CTX_BODY, 'Orientation'), 'orientation')
    moi = values['moment_of_inertia'] if 'moment_of_inertia' in values else [str(v) for v in body.momentOfInertia]
    if not isinstance(moi, (list, tuple)) or len(moi) != 6:
        raise DynamicMeshInputError('Moment of Inertia: six values are needed (xx xy xz yy yz zz)',
                                    field='moment_of_inertia', reason='not_a_tensor')
    momentOfInertia = [pfloat(_text(v), tr(CTX_BODY, 'Moment of Inertia'), 'moment_of_inertia') for v in moi]
    cuboidSize = (vector(vec('cuboid_size', body.cuboidSize), 'Side lengths L', 'cuboid_size')
                  if bodyType == BodyType.CUBOID else body.cuboidSize)
    sphereRadius = (pfloat(text('sphere_radius', body.sphereRadius), tr(CTX_BODY, 'Radius'), 'sphere_radius',
                           )   # phase 3: no FoamFlow bound; the v13 rule is in the wrapper
                    if bodyType == BodyType.SPHERE else body.sphereRadius)
    deformationOffset = pfloat(text('deformation_offset', body.deformationOffset),
                               tr(CTX_BODY, 'Deformation Offset'), 'deformation_offset', low=0)
    deformationDistance = pfloat(text('deformation_distance', body.deformationDistance),
                                 tr(CTX_BODY, 'Deformation Distance'), 'deformation_distance', low=0)
    parent = _uuid(values['parent'], 'parent') if 'parent' in values else body.parent
    mergeWith = _uuid(values['merge_with'], 'merge_with') if 'merge_with' in values else body.mergeWith

    body.name = name
    body.parent = parent
    body.mass = mass
    body.centerOfMass = centerOfMass
    body.localOrigin = localOrigin
    body.orientation = orientation
    body.momentOfInertia = momentOfInertia
    body.boundaries = boundaries
    if joints is not None:
        body.joints = joints
    if restraints is not None:
        body.restraints = restraints
    body.deformationOffset = deformationOffset
    body.deformationDistance = deformationDistance
    body.bodyType = bodyType
    body.cuboidSize = cuboidSize
    body.sphereRadius = sphereRadius
    body.mergeWith = mergeWith
    return body


def renumber_restraints(restraints) -> list:
    """The restraint list's Move Up / Move Down: the orders follow the list (FA-A33-3)."""
    for i, r in enumerate(restraints, 1):
        r.order = i
    return restraints


# ---------------------------------------------------------------------------
# Guided Rigid Body wizard

WIZARD_KEYS = ('name', 'boundaries', 'mass', 'center_of_mass', 'shape', 'dim_a', 'dim_b', 'dim_c',
               'cylinder_axis', 'joint_preset')
SHAPES = ('box', 'cylinder', 'sphere')
CYLINDER_AXES = ('x', 'y', 'z')
JOINT_PRESETS = ('free', 'spherical', 'prismatic-x', 'prismatic-y', 'prismatic-z', 'revolute-x', 'revolute-y',
                 'revolute-z')
WIZARD_DEFAULTS = {'mass': '', 'center_of_mass': ['', '', ''], 'shape': 'box', 'dim_a': '', 'dim_b': '',
                   'dim_c': '', 'cylinder_axis': 'x', 'joint_preset': 'free', 'boundaries': []}   # Q-DMPHYS-19


def preset_joints(preset: str) -> list:
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import Joint, JointType
    from foamflow.base.xml_helper import Vector
    if preset == 'free':
        return []
    if preset == 'spherical':
        return [Joint(jointType=JointType.SPHERICAL)]
    kind, axis = preset.split('-', 1)
    v = {'x': Vector.xUnit(), 'y': Vector.yUnit(), 'z': Vector.zUnit()}[axis]
    if kind == 'prismatic':
        return [Joint(jointType=JointType.PRISMATIC, direction=v)]
    return [Joint(jointType=JointType.REVOLUTE, axis=v)]


def apply_wizard(body, values: dict, existing_names):
    """OK of the Guided Rigid Body wizard."""
    from foamflow.base.xml_helper import Vector
    check_keys(values, WIZARD_KEYS, 'body')
    v = {**WIZARD_DEFAULTS, 'name': body.name, **values}
    name = _text(v['name']).strip()
    if not name:
        raise DynamicMeshInputError(tr(CTX_WIZARD, 'Body name is required.'), field='name', reason='required')
    if name in existing_names:
        raise DynamicMeshInputError(tr(CTX_WIZARD, 'The name "{0}" is already in use.').format(name),
                                    field='name', reason='duplicate_name', name=name)
    if not v['boundaries']:
        raise DynamicMeshInputError(tr(CTX_WIZARD, 'Select at least one boundary.'), field='boundaries',
                                    reason='required')
    for key, choices in (('shape', SHAPES), ('cylinder_axis', CYLINDER_AXES), ('joint_preset', JOINT_PRESETS)):
        if v[key] not in choices:
            raise DynamicMeshInputError(f'{key} must be one of {", ".join(choices)}', field=key,
                                        reason='not_a_choice')
    mass = pfloat(_text(v['mass']), tr(CTX_WIZARD, 'Mass'), 'mass', low=0, lowInclusive=False)
    centre = vector(v['center_of_mass'], tr(CTX_WIZARD, 'Centre of Mass'), 'center_of_mass')
    a = float(pfloat(_text(v['dim_a']), tr(CTX_WIZARD, 'Dimension A'), 'dim_a', low=0, lowInclusive=False))
    b = float(pfloat(_text(v['dim_b']), tr(CTX_WIZARD, 'Dimension B'), 'dim_b', low=0, lowInclusive=False))
    c = float(pfloat(_text(v['dim_c']), tr(CTX_WIZARD, 'Dimension C'), 'dim_c', low=0, lowInclusive=False))
    shape = v['shape']
    m = float(mass)
    if shape == 'box':
        inertia = boxInertia(m, a, b, c)
    elif shape == 'cylinder':
        inertia = cylinderInertia(m, a, b, v['cylinder_axis'])
    else:
        inertia = sphereInertia(m, a)
    body.name = name
    body.mass = mass
    # v13 rigidBody: centreOfMass is measured in the body frame whose origin is the transform
    # translation; the wizard asks for the GLOBAL centre, so the frame sits on it and the local
    # offset is zero (LWB-004).
    body.centerOfMass = Vector.zero()
    body.localOrigin = centre
    body.orientation = identityOrientation()
    body.momentOfInertia = inertia
    body.boundaries = list(v['boundaries'])
    body.joints = preset_joints(v['joint_preset'])
    return body


def next_body_name(rbd) -> str:
    """The name the page's Add proposes: Body-<n>, n the first free number from count + 1."""
    names = {b.name for b in rbd.bodies}
    n = len(rbd.bodies) + 1
    while f'Body-{n}' in names:
        n += 1
    return f'Body-{n}'


def new_body(rbd):
    from uuid import UUID, uuid4
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import Body
    return Body(uuid=uuid4(), name=next_body_name(rbd), parent=UUID(int=0))


# ---------------------------------------------------------------------------
# Extra options (ramp, point zones, mesh motion)

MESH_MOTIONS = ('', 'displacementLaplacian', 'displacementSBRStress')
MESH_DIFFUSIVITIES = ('inverseDistance', 'inverseFaceDistance', 'inversePointDistance', 'inverseVolume', 'uniform')
EXTRA_KEYS = ('ramp_enabled', 'ramp', 'point_zones', 'mesh_motion', 'mesh_diffusivity')


def extra_options_values(rbd) -> dict:
    from foamflow.base.base import BatchableNumber, Function1Scalar
    ramp = rbd.ramp if rbd.ramp is not None else Function1Scalar(constant=BatchableNumber('1'))
    diff = getattr(rbd, 'meshSolverDiffusivity', 'inverseDistance')
    return {'ramp_enabled': rbd.ramp is not None, 'ramp': function1_values(ramp),
            'point_zones': ' '.join(rbd.pointZones),
            'mesh_motion': getattr(rbd, 'meshSolver', '') if getattr(rbd, 'meshSolver', '') in MESH_MOTIONS else '',
            'mesh_diffusivity': diff if diff in MESH_DIFFUSIVITIES else 'inverseDistance'}


def apply_extra_options(rbd, values: dict):
    """RigidBodyExtraOptions.apply: the ramp (when ticked), point zones, mesh motion and
    the diffusivity of its solver."""
    from foamflow.base.base import BatchableNumber, Function1Scalar
    check_keys(values, EXTRA_KEYS, 'extra options')
    cur = extra_options_values(rbd)
    v = {**cur, **values}
    if v['mesh_motion'] not in MESH_MOTIONS and v['mesh_motion'] != cur['mesh_motion']:
        raise DynamicMeshInputError(f'mesh_motion must be one of {", ".join(m or "(interpolated)" for m in MESH_MOTIONS)}',
                                    field='mesh_motion', reason='not_a_choice')
    if v['mesh_diffusivity'] not in MESH_DIFFUSIVITIES and v['mesh_diffusivity'] != cur['mesh_diffusivity']:
        raise DynamicMeshInputError(f'mesh_diffusivity must be one of {", ".join(MESH_DIFFUSIVITIES)}',
                                    field='mesh_diffusivity', reason='not_a_choice')
    if v['ramp_enabled']:
        current = rbd.ramp if rbd.ramp is not None else Function1Scalar(constant=BatchableNumber('1'))
        staged = Function1Scalar(type=current.type, constant=current.constant, table=list(current.table or []))
        function1_scalar(v['ramp'], 'Ramp', 'ramp', staged)
        current.type, current.constant, current.table = staged.type, staged.constant, staged.table
        rbd.ramp = current
    else:
        rbd.ramp = None
    rbd.pointZones = _text(v['point_zones']).split()
    rbd.meshSolver = v['mesh_motion'] or ''
    rbd.meshSolverDiffusivity = v['mesh_diffusivity'] or 'inverseDistance'
    return rbd


# ---------------------------------------------------------------------------
# The Bodies list's Remove and the page's rigid-body solver group (its Save)

def remove_body_issue(rbd, body) -> str:
    """Why Bodies > Remove keeps ``body`` ('' = it may go): a parent, or a merge target
    (FA-A33-1: rigidBodyModel.C:186-190 bodyIndex(mergeWith) is fatal on a missing body)."""
    for b in rbd.bodies:
        if b.parent == body.uuid:
            return 'Cannot remove body that is used as a parent.'
        if str(getattr(b, 'mergeWith', '')) == str(body.uuid):
            return f'Cannot remove body that another body merges with ("{b.name}").'
    return ''


SOLVER_KEYS = ('solver', 'velocity_integration_coefficient', 'position_integration_coefficient',
               'off_centering_acceleration_coefficient', 'off_centering_velocity_coefficient',
               'acceleration_relaxation_factor', 'acceleration_damping_factor')
SOLVER_LABELS = {
    'velocity_integration_coefficient': 'Velocity Integration Coefficient',
    'position_integration_coefficient': 'Position Integration Coefficient',
    'off_centering_acceleration_coefficient': 'Acceleration Off-centering Coefficient',
    'off_centering_velocity_coefficient': 'Velocity Off-centering Coefficient',
    'acceleration_relaxation_factor': 'Acceleration Relaxation Factor',
    'acceleration_damping_factor': 'Acceleration Damping Factor',
}
_PFLOAT_TEXT = r'^(([-+]?\d*\.?\d+([eE][-+]?\d+)?)|(\$[A-Z_][A-Z0-9_]*))$'   # the fields' validator


def apply_solver(rbd, values: dict):
    """The rigid-body solver group as the Dynamic Mesh page's Save applies it: the solver,
    the coefficients of that solver (the others stay as stored), relaxation and damping.
    Every value is read before anything is written."""
    import re
    from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodyDynamicsSolverType
    from foamflow_core.pfloat import PFloat
    check_keys(values, SOLVER_KEYS, 'solver')
    v = {**solver_values(rbd), **values}
    try:
        solver_type = RigidBodyDynamicsSolverType(v['solver'])
    except ValueError:
        raise DynamicMeshInputError('solver must be one of ' + ', '.join(t.value for t in RigidBodyDynamicsSolverType),
                                    field='solver', reason='not_a_choice') from None
    keys = {RigidBodyDynamicsSolverType.NEWMARK: ['velocity_integration_coefficient',
                                                  'position_integration_coefficient'],
            RigidBodyDynamicsSolverType.CRANK_NICOLSON: ['off_centering_acceleration_coefficient',
                                                         'off_centering_velocity_coefficient']}.get(solver_type, [])
    keys += ['acceleration_relaxation_factor', 'acceleration_damping_factor']
    read = {}
    for key in keys:
        text = _text(v[key]).strip()
        try:    # S5-1 part 4: PFloat first, so the page's Save says the sentence it always said
            read[key] = PFloat(text, name=SOLVER_LABELS[key])
        except ValueError as e:
            from .shape_rules import number_reason
            raise DynamicMeshInputError(str(e), field=key, reason=number_reason(text)) from None
        if not re.match(_PFLOAT_TEXT, text):    # what the fields' validator keeps out of the box
            raise DynamicMeshInputError(f'{SOLVER_LABELS[key]} - a number or a $PARAMETER', field=key,
                                        reason='not_a_number')
    # DMPHYS item 2: the limits of the coefficients of the chosen solver and of the two factors
    # (the reasons and OpenFOAM 13 sources are in solver_limits.py); the other solver's stored
    # coefficients are not read, as above.
    from .solver_limits import check_solver
    s = rbd.solver
    check_solver(solver_type,
                 read.get('velocity_integration_coefficient', s.velocityIntegrationCoefficient),
                 read.get('position_integration_coefficient', s.positionIntegrationCoefficient),
                 read.get('off_centering_acceleration_coefficient', s.offCenteringAccelerationCoefficient),
                 read.get('off_centering_velocity_coefficient', s.offCenteringVelocityCoefficient),
                 read['acceleration_relaxation_factor'], read['acceleration_damping_factor'], labels=SOLVER_LABELS)
    solver = rbd.solver
    solver.solverType = solver_type
    if solver_type == RigidBodyDynamicsSolverType.NEWMARK:
        solver.velocityIntegrationCoefficient = read['velocity_integration_coefficient']
        solver.positionIntegrationCoefficient = read['position_integration_coefficient']
    elif solver_type == RigidBodyDynamicsSolverType.CRANK_NICOLSON:
        solver.offCenteringAccelerationCoefficient = read['off_centering_acceleration_coefficient']
        solver.offCenteringVelocityCoefficient = read['off_centering_velocity_coefficient']
    rbd.accelerationRelaxationFactor = read['acceleration_relaxation_factor']
    rbd.accelerationDampingFactor = read['acceleration_damping_factor']
    return rbd


# ---------------------------------------------------------------------------
# DMPHYS (owner-approved 2026-11-19), at the module tail so no register-cited line moves (FF-H712).
#
# Item 3 / A2 (owner rule 2026-11-19): a body's inertia tensor is refused only when OpenFOAM 13
# cannot run it: six numbers, and not singular (forwardDynamics.C:161-162 inverts it;
# solver_limits.inertia_refusals). A negative diagonal, an indefinite tensor or principal
# moments outside the triangle inequality run in v13: bodyInertiaWarnings names the consequence.
# Used by the Body dialog's rule (apply_body) and the preflight (RBD_BODY_INERTIA, through
# view/.../inertia_helper.py, which imports this name).

_validateBodyInertia_diagonal = validateBodyInertia


def validateBodyInertia(tensor: list) -> list:     # noqa: F811
    errors = [e for e in _validateBodyInertia_diagonal(tensor) if not e.endswith(' must be positive.')]
    if errors:
        return errors
    from .solver_limits import inertia_refusals
    return inertia_refusals([float(v) for v in tensor])


def bodyInertiaWarnings(tensor: list) -> list:
    """The warnings of a tensor :func:`validateBodyInertia` accepts ([] for one it refuses)."""
    if validateBodyInertia(tensor):
        return []
    from .solver_limits import inertia_warnings
    return inertia_warnings([float(v) for v in tensor])


validateBodyInertia.__wrapped__ = _validateBodyInertia_diagonal

BODY_NAME_REQUIRED = 'A body needs a name; it is the key in the bodies dictionary.'


def _require_name(name, ctx) -> None:
    """Item 5: rigidBodyModel reads the bodies dictionary by name (each body is a keyword), so a
    blank name cannot be written."""
    if not _text(name).strip():
        raise DynamicMeshInputError(tr(ctx, BODY_NAME_REQUIRED), field='name', reason='required')


def shape_inertia(shape: dict, mass) -> list:
    """Item 4: the inertia of the wizard shape a rigidBody keeps (a cylinder: v13 has no cylinder
    body type), for ``mass``."""
    from foamflow_core.pfloat import PFloat
    a, b = (float(PFloat(str(t))) for t in shape['dims'][:2])
    return cylinder_inertia(float(mass), a, b, shape.get('axis', 'x'))


def cylinder_inertia(mass: float, radius: float, length: float, axis: str = 'x') -> list:
    """cylinderInertia without its FoamFlow bounds (DMPHYS phase 3): axial 1/2 m r^2, transverse
    m (3 r^2 + L^2)/12, as six numbers; the Save refuses only a zero axial moment (r = 0)."""
    axial = 0.5 * mass * radius ** 2
    transverse = mass * (3.0 * radius ** 2 + length ** 2) / 12.0
    diag = {'x': (axial, transverse, transverse), 'y': (transverse, axial, transverse),
            'z': (transverse, transverse, axial)}[axis.lower()]
    return [_pf(diag[0]), _pf(0), _pf(0), _pf(diag[1]), _pf(0), _pf(diag[2])]


def _same_numbers(texts, values) -> bool:
    try:
        return len(texts) == len(values) and all(float(_text(t).strip()) == float(v) for t, v in zip(texts, values))
    except (TypeError, ValueError):
        return False


_apply_body_unchecked = apply_body


def apply_body(body, values: dict, existing_names, joints=None, restraints=None):     # noqa: F811
    """... plus (DMPHYS items 3, 4, 5): a blank name is refused; a cuboid / sphere shows the
    inertia OpenFOAM 13 derives from its mass and L / radius (cuboidI.H, sphereI.H); a rigidBody
    that keeps a wizard shape (cylinder) has its inertia recomputed when its mass changes and the
    inertia does not, and drops the shape when the inertia is set explicitly; the inertia that
    results must be one OpenFOAM 13 can run (validateBodyInertia: not singular); a cuboid with two
    zero sides is refused, a negative side or a tensor no real body has is accepted with a
    warning (A2, A3). Nothing changes when a value is refused."""
    import copy
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import BodyType
    from .solver_limits import cuboid_inertia, cuboid_refusal, cuboid_warnings, sphere_inertia, warn
    check_keys(values, BODY_KEYS, 'body')
    _require_name(values.get('name', body.name), CTX_BODY)
    staged = copy.deepcopy(body)
    _apply_body_unchecked(staged, values, existing_names)
    shape = getattr(body, 'wizardShape', None)
    moi = None
    notes = []
    # DMPHYS phase 3 (owner 2026-11-19): mass 0 gives a singular spatial inertia OpenFOAM 13
    # inverts (rigidBodyInertiaI.H:121-130, forwardDynamics.C:161-162), refused; a negative mass
    # runs, warned; a sphere's radius 0 is a singular inertia (sphereI.H:28-35), a negative one is
    # squared, warned
    from .solver_limits import body_mass_refusal, body_mass_warnings, sphere_radius_refusal, sphere_radius_warnings
    mass_notes = []
    if staged.bodyType != BodyType.MASSLESS_BODY:
        if refusal := body_mass_refusal(staged.mass, tr(CTX_BODY, 'Mass')):
            raise DynamicMeshInputError(refusal, field='mass', reason='zero')
        mass_notes = [('mass', w) for w in body_mass_warnings(staged.mass, tr(CTX_BODY, 'Mass'))]
    if staged.bodyType == BodyType.SPHERE:
        if refusal := sphere_radius_refusal(staged.sphereRadius, tr(CTX_BODY, 'Radius')):
            raise DynamicMeshInputError(refusal, field='sphere_radius', reason='zero')
        mass_notes += [('sphere_radius', w) for w in sphere_radius_warnings(staged.sphereRadius,
                                                                            tr(CTX_BODY, 'Radius'))]
    if staged.bodyType == BodyType.CUBOID:
        L = staged.cuboidSize.toFloatList()
        if refusal := cuboid_refusal(L):
            raise DynamicMeshInputError(refusal, field='cuboid_size', reason='not_realisable')
        notes = [('cuboid_size', w) for w in cuboid_warnings(L)]
        moi, shape, field = cuboid_inertia(staged.mass, L), None, 'cuboid_size'
    elif staged.bodyType == BodyType.SPHERE:
        moi, shape, field = sphere_inertia(staged.mass, staged.sphereRadius), None, 'sphere_radius'
    elif staged.bodyType == BodyType.MASSLESS_BODY:
        shape, field = None, None
    else:
        field = 'moment_of_inertia'
        explicit = 'moment_of_inertia' in values and not _same_numbers(values['moment_of_inertia'],
                                                                      body.momentOfInertia)
        if body.bodyType != BodyType.RIGID_BODY or explicit:
            shape = None
        elif shape is not None and float(staged.mass) != float(body.mass):
            moi = [float(v) for v in shape_inertia(shape, staged.mass)]
    if moi is not None:
        staged.momentOfInertia = [_pf(0 if v == 0 else v) for v in moi]     # 0, not 0.0, as the presets
    if field is not None:
        errors = validateBodyInertia(staged.momentOfInertia)
        if errors:
            raise DynamicMeshInputError(errors[0], field=field, reason='not_realisable')
        if not notes:
            notes = [(field, w) for w in bodyInertiaWarnings(staged.momentOfInertia)]
    _apply_body_unchecked(body, values, existing_names, joints=joints, restraints=restraints)
    for key, sentence in mass_notes + notes:
        warn(key, sentence)
    body.momentOfInertia = staged.momentOfInertia
    body.wizardShape = shape
    return body


apply_body.__wrapped__ = _apply_body_unchecked
_apply_wizard_typeless = apply_wizard


def apply_wizard(body, values: dict, existing_names):     # noqa: F811
    """... plus (DMPHYS items 4, 5): the shape becomes the OpenFOAM 13 body type that derives the
    inertia from the mass: box -> cuboid with L = (A, B, C) (cuboidI.H:28-45, the same formula as
    boxInertia), sphere -> sphere with radius A (sphereI.H:28-35). v13 has no cylinder body: a
    cylinder stays a rigidBody with the cylinder's inertia and keeps the shape (shape, the three
    dimensions as typed, axis) so a later mass edit recomputes it (apply_body). The inertia is
    filled for every shape (the Body dialog shows it). A blank name is refused with its reason."""
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import BodyType
    from foamflow.base.xml_helper import Vector
    from foamflow_core.pfloat import PFloat
    import copy
    from . import solver_limits as sl
    check_keys(values, WIZARD_KEYS, 'body')
    v = {**WIZARD_DEFAULTS, 'name': body.name, **values}
    _require_name(v['name'], CTX_WIZARD)
    # DMPHYS phase 3 (owner 2026-11-19): no FoamFlow bound on the mass and the dimensions; refused
    # only where the OpenFOAM 13 run breaks (a singular inertia), with that reason; accepted with a
    # warning where it runs but the physics breaks. The original's own > 0 checks see stand-ins.
    stand_in = {**values, 'mass': '1', 'dim_a': '1', 'dim_b': '1', 'dim_c': '1'}
    _apply_wizard_typeless(copy.deepcopy(body), stand_in, existing_names)
    mass = pfloat(_text(v['mass']), tr(CTX_WIZARD, 'Mass'), 'mass')
    keys = ('dim_a', 'dim_b', 'dim_c')
    labels = dict(zip(keys, (tr(CTX_WIZARD, 'Dimension A'), tr(CTX_WIZARD, 'Dimension B'),
                             tr(CTX_WIZARD, 'Dimension C'))))
    numbers = [float(pfloat(_text(v[k]), labels[k], k)) for k in keys]
    shape = v['shape']
    if refusal := sl.body_mass_refusal(mass, tr(CTX_WIZARD, 'Mass')):
        raise DynamicMeshInputError(refusal, field='mass', reason='zero')
    notes = [('mass', w) for w in sl.body_mass_warnings(mass, tr(CTX_WIZARD, 'Mass'))]
    if shape == 'box':
        if refusal := sl.cuboid_refusal(numbers):
            field = next(k for k, n in zip(keys, numbers) if n == 0)
            raise DynamicMeshInputError(refusal, field=field, reason='not_realisable')
        notes += [('dim_a', w) for w in sl.cuboid_warnings(numbers)]
    elif shape == 'sphere':
        if refusal := sl.sphere_radius_refusal(numbers[0], labels['dim_a']):
            raise DynamicMeshInputError(refusal, field='dim_a', reason='zero')
        notes += [('dim_a', w) for w in sl.sphere_radius_warnings(numbers[0], labels['dim_a'])]
    else:
        if refusal := sl.cylinder_refusal(numbers[0], numbers[1], labels['dim_a']):
            raise DynamicMeshInputError(refusal, field='dim_a', reason='zero')
        notes += [('dim_a', w) for w in sl.dimension_warnings(numbers[:2], tr(CTX_WIZARD, 'Dimensions A, B'))]
    _apply_wizard_typeless(body, stand_in, existing_names)
    body.mass = mass
    m = float(mass)
    dims = [_text(v[k]).strip() for k in keys]
    if shape == 'box':
        body.bodyType = BodyType.CUBOID
        body.cuboidSize = Vector(*(PFloat(t) for t in dims))
        a, b, c = numbers      # boxInertia's own formula, without its bounds (the same numbers it gave)
        body.momentOfInertia = [_pf(m * (b ** 2 + c ** 2) / 12.0), _pf(0), _pf(0), _pf(m * (a ** 2 + c ** 2) / 12.0),
                                _pf(0), _pf(m * (a ** 2 + b ** 2) / 12.0)]
        body.wizardShape = None
    elif shape == 'sphere':
        body.bodyType = BodyType.SPHERE
        body.sphereRadius = PFloat(dims[0])
        value = 2.0 * m * numbers[0] ** 2 / 5.0     # sphereInertia's own formula, without its bounds
        body.momentOfInertia = [_pf(value), _pf(0), _pf(0), _pf(value), _pf(0), _pf(value)]
        body.wizardShape = None
    else:
        body.bodyType = BodyType.RIGID_BODY
        body.momentOfInertia = cylinder_inertia(m, numbers[0], numbers[1], v['cylinder_axis'])
        body.wizardShape = {'shape': 'cylinder', 'dims': dims, 'axis': v['cylinder_axis']}
    for key, sentence in notes:
        sl.warn(key, sentence)
    return body


apply_wizard.__wrapped__ = _apply_wizard_typeless


# DMPHYS phase 3 (owner 2026-11-19): OpenFOAM 13 reads a restraint's restLength, stiffness, damping
# and coeff with no bound (solver_limits.RESTRAINT_SOURCES), so FoamFlow keeps none (the low=0
# bounds above are gone); a negative one runs, accepted with a warning naming the consequence.
_apply_restraint_unwarned = apply_restraint

_WARNED_RESTRAINTS = ('simpleDamper', 'translationalSpring', 'rotationalSpring', 'axialAngularSpring',
                      'sphericalAngularSpring', 'sphericalAngularDamper')


def apply_restraint(restraint, values: dict):     # noqa: F811
    from .solver_limits import restraint_warnings, warn
    restraint = _apply_restraint_unwarned(restraint, values)
    t = restraint.restraintType.value
    if t in _WARNED_RESTRAINTS:
        ctx = CTX_RESTRAINT[t]
        damper = 'Damping Coefficient' if t == 'sphericalAngularDamper' else 'Damping Constant'
        for field, sentence in restraint_warnings(
                t, rest_length=restraint.restLength if t == 'translationalSpring' else None,
                stiffness=restraint.springConstant if t not in ('simpleDamper', 'sphericalAngularDamper') else None,
                damping=restraint.dampingConstant,
                labels={'rest_length': tr(ctx, 'Rest Length'), 'spring_constant': tr(ctx, 'Spring Constant'),
                        'damping_constant': tr(ctx, damper)}):
            warn(field, sentence)
    return restraint


apply_restraint.__wrapped__ = _apply_restraint_unwarned


# ---------------------------------------------------------------------------
# DMPHYS phase 4, Q-DMPHYS-12 (2026-11-19), at the tail so no cited line moves (FF-H712): a new
# body (the page's Add and dynamic_mesh.rigid_body.body.add, both new_body) has no mass and no
# inertia until the user enters them; the wizard's mass opens blank and is required; the Body
# dialog refuses a blank mass (every type but masslessBody) and a blank rigidBody inertia, each
# with the OpenFOAM 13 lookup that requires it (solver_limits.body_mass_required /
# body_inertia_required). The dataclass default (rigid_body_dynamics.py:101, cited) is kept for
# programmatic constructors; no product path creates a body through it.
_new_body_with_defaults = new_body


def new_body(rbd):     # noqa: F811
    body = _new_body_with_defaults(rbd)
    body.mass = None
    body.momentOfInertia = [None] * 6
    return body


new_body.__wrapped__ = _new_body_with_defaults
_validateBodyInertia_entered = validateBodyInertia


def validateBodyInertia(tensor: list) -> list:     # noqa: F811
    from .solver_limits import blank, body_inertia_required
    if tensor is not None and len(tensor) == 6 and any(blank(v) for v in tensor):
        return [body_inertia_required(tensor)]
    return _validateBodyInertia_entered(tensor)


_body_values_none = body_values


def body_values(body) -> dict:     # noqa: F811
    """... a blank mass or inertia component as '' (not 'None')."""
    out = _body_values_none(body)
    if body.mass is None:
        out['mass'] = ''
    out['moment_of_inertia'] = ['' if v is None else str(v) for v in body.momentOfInertia]
    return out


body_values.__wrapped__ = _body_values_none
_WIZARD_BODY_TYPES = {'box': 'cuboid', 'sphere': 'sphere'}
_apply_wizard_blank_mass = apply_wizard


def apply_wizard(body, values: dict, existing_names):     # noqa: F811
    """... a blank mass is refused with the OpenFOAM 13 lookup that requires it (the wizard makes
    a cuboid from a box, a sphere from a sphere, a rigidBody from a cylinder)."""
    from .solver_limits import blank, body_mass_required
    try:
        return _apply_wizard_blank_mass(body, values, existing_names)
    except DynamicMeshInputError as e:
        v = {**WIZARD_DEFAULTS, **(values if isinstance(values, dict) else {})}
        if e.field == 'mass' and blank(v.get('mass')):
            raise DynamicMeshInputError(
                body_mass_required(v.get('mass'), _WIZARD_BODY_TYPES.get(v.get('shape'), 'rigidBody'),
                                   tr(CTX_WIZARD, 'Mass')), field='mass', reason='required') from None
        raise


apply_wizard.__wrapped__ = _apply_wizard_blank_mass
_apply_body_blank = apply_body


def apply_body(body, values: dict, existing_names, joints=None, restraints=None):     # noqa: F811
    """... a blank mass (every type but masslessBody) and a blank rigidBody inertia are refused
    with the OpenFOAM 13 lookup that requires them. A cuboid, sphere or masslessBody does not read
    the stored tensor (cuboidI.H:28-45 and sphereI.H:28-35 derive it): a blank one is not asked for."""
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import BodyType
    from .solver_limits import blank, body_inertia_required, body_mass_required
    if not isinstance(values, dict):
        return _apply_body_blank(body, values, existing_names, joints=joints, restraints=restraints)
    bt = values.get('body_type', body.bodyType.value)
    mass = values['mass'] if 'mass' in values else body.mass
    moi = values['moment_of_inertia'] if 'moment_of_inertia' in values else list(body.momentOfInertia)
    blank_moi = isinstance(moi, (list, tuple)) and len(moi) == 6 and any(blank(v) for v in moi)
    massless = bt == BodyType.MASSLESS_BODY.value
    if blank_moi and bt in BODY_TYPES and bt != BodyType.RIGID_BODY.value:
        values = {**values, 'moment_of_inertia': ['0'] * 6}     # derived or not read: checked as zeros
    try:     # the dialog's order of sentences stays: only the blank's own sentence changes
        out = _apply_body_blank(body, values, existing_names, joints=joints, restraints=restraints)
    except DynamicMeshInputError as e:
        if e.field == 'mass' and blank(mass) and not massless:
            raise DynamicMeshInputError(body_mass_required(mass, bt, tr(CTX_BODY, 'Mass')), field='mass',
                                        reason='required') from None
        if e.field == 'moment_of_inertia' and blank_moi and bt == BodyType.RIGID_BODY.value:
            raise DynamicMeshInputError(body_inertia_required(moi, tr(CTX_BODY, 'Moment of Inertia')),
                                        field='moment_of_inertia', reason='required') from None
        raise
    if blank_moi and massless:
        body.momentOfInertia = [None] * 6
    return out


apply_body.__wrapped__ = _apply_body_blank
validateBodyInertia.__wrapped__ = _validateBodyInertia_entered


# DMPHYS phase 5, FF-0390 (2026-11-20): the wizard disables the dimensions the shape does not use
# (body_wizard.py:102-103: B for a sphere, C for a cylinder or a sphere) but sends all three; a
# dimension the shape does not use is not checked (a box uses A, B, C; a cylinder A, B; a sphere A).
# A text there that is no number is replaced by 0 (never read: cylinder_inertia reads dims[:2]).
WIZARD_SHAPE_DIMS = {'box': ('dim_a', 'dim_b', 'dim_c'), 'cylinder': ('dim_a', 'dim_b'), 'sphere': ('dim_a',)}
_apply_wizard_all_dims = apply_wizard


def _is_number(text) -> bool:
    try:
        float(str(text).strip())
    except (TypeError, ValueError):
        return False
    return True


def apply_wizard(body, values: dict, existing_names):     # noqa: F811
    if isinstance(values, dict):
        used = WIZARD_SHAPE_DIMS.get(values.get('shape', WIZARD_DEFAULTS['shape']))
        if used:
            values = {**values, **{k: '0' for k in ('dim_a', 'dim_b', 'dim_c')
                                   if k in values and k not in used and not _is_number(values[k])}}
    return _apply_wizard_all_dims(body, values, existing_names)


apply_wizard.__wrapped__ = _apply_wizard_all_dims


# DMPHYS phase 5, FF-0425 (2026-11-20): the Remove Body sentences are translated as templates in the
# page's context (DynamicMeshPage, where resources/locale holds the parent sentence), the body name
# placed after the lookup, so the merge sentence can be translated. English text is unchanged.
REMOVE_BODY_PARENT = 'Cannot remove body that is used as a parent.'
REMOVE_BODY_MERGED = 'Cannot remove body that another body merges with ("{0}").'
_remove_body_issue_untranslated = remove_body_issue


def remove_body_issue(rbd, body) -> str:     # noqa: F811
    for b in rbd.bodies:
        if b.parent == body.uuid:
            return tr('DynamicMeshPage', 'Cannot remove body that is used as a parent.')
        if str(getattr(b, 'mergeWith', '')) == str(body.uuid):
            return tr('DynamicMeshPage', 'Cannot remove body that another body merges with ("{0}").').format(b.name)
    return ''


remove_body_issue.__wrapped__ = _remove_body_issue_untranslated


# DMPHYS phase 6, Q-DMPHYS-17 (2026-11-20; the owner's approved v13 value rule): the Guided Rigid
# Body wizard's centre of mass opens blank (OpenFOAM 13 reads centreOfMass with no default,
# rigidBodyInertiaI.H:68). A blank component is refused as 'required', in the wizard and in
# dynamic_mesh.rigid_body.body.add alike, after the name, boundaries and mass (the wizard's order).
CENTRE_OF_MASS_REQUIRED = ('The Centre of Mass is required: OpenFOAM 13 reads centreOfMass with no default '
                           '(rigidBodyInertiaI.H:68). Enter the global position of the centre of mass of the '
                           'body (x, y, z).')
_apply_wizard_centre_entered = apply_wizard


def apply_wizard(body, values: dict, existing_names):     # noqa: F811
    import copy
    from .solver_limits import blank
    v = {**WIZARD_DEFAULTS, **(values if isinstance(values, dict) else {})}
    com = v.get('center_of_mass')
    if isinstance(com, (list, tuple)) and len(com) == 3 and any(blank(c) for c in com):
        # what the wizard checks before the centre (name, boundaries, mass) on a copy, with the centre
        # and the dimensions as stand-ins; then the centre's own refusal
        _apply_wizard_centre_entered(copy.deepcopy(body), {**values, 'center_of_mass': ['0', '0', '0'],
                                                           'dim_a': '1', 'dim_b': '1', 'dim_c': '1'},
                                     existing_names)
        raise DynamicMeshInputError(tr(CTX_WIZARD, CENTRE_OF_MASS_REQUIRED), field='center_of_mass',
                                    reason='required')
    return _apply_wizard_centre_entered(body, values, existing_names)


apply_wizard.__wrapped__ = _apply_wizard_centre_entered


# DMPHYS phase 7, Q-DMPHYS-19 (2026-11-20; the owner's approved v13 value rule): the wizard's
# dimensions open blank. Only the dimensions the chosen shape uses (WIZARD_SHAPE_DIMS) are refused as
# 'required' when blank, in the wizard and dynamic_mesh.rigid_body.body.add alike, after the name,
# boundaries, mass and centre (the wizard's order). OpenFOAM 13 reads them with no default: the box is
# a cuboid whose L is read at cuboidI.H:70, the sphere's radius at sphereI.H:60; v13 has no cylinder
# body, the cylinder is written as a rigidBody whose inertia (read with no default,
# rigidBodyInertiaI.H:69) FoamFlow computes from its radius and length.
DIMENSIONS_REQUIRED = {
    'box': ('The box dimensions are required: OpenFOAM 13 reads the cuboid lengths L with no default '
            '(cuboidI.H:70). Enter Dimension A, B and C, the box lengths.'),
    'sphere': ('The sphere radius is required: OpenFOAM 13 reads radius with no default (sphereI.H:60). '
               'Enter Dimension A, the radius.'),
    'cylinder': ('The cylinder radius and length are required: OpenFOAM 13 has no cylinder body, so the '
                 'cylinder is written as a rigidBody whose inertia (read with no default, '
                 'rigidBodyInertiaI.H:69) is computed from them. Enter Dimension A, the radius, and '
                 'Dimension B, the length.'),
}
_apply_wizard_dimensions_entered = apply_wizard


def apply_wizard(body, values: dict, existing_names):     # noqa: F811
    import copy
    from .solver_limits import blank
    if isinstance(values, dict):    # a dimension not sent is blank, as the wizard opens it (FF-0390 then
        values = {**{k: '' for k in ('dim_a', 'dim_b', 'dim_c') if k not in values}, **values}   # skips unused)
    v = {**WIZARD_DEFAULTS, **(values if isinstance(values, dict) else {})}
    shape = v.get('shape')
    missing = [k for k in WIZARD_SHAPE_DIMS.get(shape, ()) if blank(v.get(k))] if isinstance(shape, str) else []
    if missing:
        # what the wizard checks before the dimensions (name, boundaries, mass, centre) on a copy,
        # with the blank dimensions as stand-ins; then the dimensions' own refusal
        _apply_wizard_dimensions_entered(copy.deepcopy(body), {**values, **{k: '1' for k in missing}},
                                         existing_names)
        raise DynamicMeshInputError(tr(CTX_WIZARD, DIMENSIONS_REQUIRED[shape]), field=missing[0],
                                    reason='required')
    return _apply_wizard_dimensions_entered(body, values, existing_names)


apply_wizard.__wrapped__ = _apply_wizard_dimensions_entered


# T8-S7 A5-1 (2026-11-23), at the tail so no cited line moves (FF-H712). OpenFOAM 13 reads each
# body's innerDistance and outerDistance with no default (rigidBodyMeshMotion.C:120-121,
# dict.lookup<scalar>) and scales the mesh motion by (outerDistance - d)/(outerDistance -
# innerDistance) (:263), called from the constructor (:239): equal values are a division by zero (a
# floating point exception when the mesh motion is built) and an outer distance below the inner one
# inverts the deformation range. Both are required (blank refused) and the Outer Distance must be
# greater than the Offset from surface, in the Body dialog, the Guided Rigid Body wizard (which asks
# for both) and dynamic_mesh.rigid_body.body.add / .update alike. The dataclass default 0 / 0
# (rigid_body_dynamics.py:116-117, cited) is never accepted by a product path; the preflight
# (dynamic_mesh_preflight, RBD_BODY_DEFORMATION_RANGE) refuses it at generation as the backstop.
DEFORMATION_KEYS = ('deformation_offset', 'deformation_distance')
DEFORMATION_REQUIRED = ('The mesh deformation range is required: OpenFOAM 13 reads innerDistance and '
                        'outerDistance of each body with no default (rigidBodyMeshMotion.C:120-121). Enter the '
                        'Offset from surface (innerDistance: the mesh closer to the body moves rigidly with it) '
                        'and the Outer Distance (outerDistance: the mesh farther away does not move).')
DEFORMATION_ORDER = ('Outer Distance {1} must be greater than the Offset from surface {0}: OpenFOAM 13 scales the '
                     'mesh motion by (outerDistance - d)/(outerDistance - innerDistance) '
                     '(rigidBodyMeshMotion.C:263), so equal values divide by zero (a floating point exception '
                     'when the mesh motion is built) and a smaller Outer Distance inverts the deformation range. '
                     'Enter an Outer Distance greater than the Offset from surface.')
WIZARD_KEYS = WIZARD_KEYS + DEFORMATION_KEYS     # check_keys reads the name at call time


def deformation_range_refusal(inner, outer):
    """``(field, reason, sentence)`` for a body's Offset from surface / Outer Distance OpenFOAM 13
    cannot run, or None. Blank (None or '') is 'required'; outer <= inner is 'not_greater'."""
    from .solver_limits import blank
    if blank(inner) or blank(outer):
        field = 'deformation_offset' if blank(inner) else 'deformation_distance'
        return field, 'required', DEFORMATION_REQUIRED
    try:
        i, o = float(str(inner)), float(str(outer))
    except (TypeError, ValueError):
        return None      # not a number: the field's own pfloat refusal says it
    if o <= i:
        return 'deformation_distance', 'not_greater', DEFORMATION_ORDER.format(_text(inner), _text(outer))
    return None


def _raise_deformation(inner, outer, ctx):
    if found := deformation_range_refusal(inner, outer):
        field, reason, sentence = found
        if reason == 'required':
            raise DynamicMeshInputError(tr(ctx, DEFORMATION_REQUIRED), field=field, reason=reason)
        raise DynamicMeshInputError(tr(ctx, DEFORMATION_ORDER).format(_text(inner), _text(outer)),
                                    field=field, reason=reason)


_apply_body_any_range = apply_body


def apply_body(body, values: dict, existing_names, joints=None, restraints=None):     # noqa: F811
    """... plus (A5-1) the deformation range: both required, Outer Distance > Offset from surface.
    Checked after every other field of the dialog, on a copy: nothing changes when refused."""
    import copy
    if not isinstance(values, dict):
        return _apply_body_any_range(body, values, existing_names, joints=joints, restraints=restraints)
    from .solver_limits import blank
    inner = values['deformation_offset'] if 'deformation_offset' in values else body.deformationOffset
    outer = values['deformation_distance'] if 'deformation_distance' in values else body.deformationDistance
    if blank(inner) or blank(outer):
        # the other fields first (the dialog's order), with stand-ins for the blank range
        _apply_body_any_range(copy.deepcopy(body), {**values, 'deformation_offset': '0',
                                                     'deformation_distance': '1'}, existing_names)
        _raise_deformation(inner, outer, CTX_BODY)
    staged = copy.deepcopy(body)
    _apply_body_any_range(staged, values, existing_names, joints=joints, restraints=restraints)
    _raise_deformation(staged.deformationOffset, staged.deformationDistance, CTX_BODY)
    return _apply_body_any_range(body, values, existing_names, joints=joints, restraints=restraints)


apply_body.__wrapped__ = _apply_body_any_range
_apply_wizard_no_range = apply_wizard


def apply_wizard(body, values: dict, existing_names):     # noqa: F811
    """... plus (A5-1) the wizard's Offset from surface and Outer Distance: both required (they open
    blank), Outer Distance > Offset from surface, checked after the wizard's other fields."""
    import copy
    if not isinstance(values, dict):
        return _apply_wizard_no_range(body, values, existing_names)
    check_keys(values, WIZARD_KEYS, 'body')
    rest = {k: v for k, v in values.items() if k not in DEFORMATION_KEYS}
    staged = copy.deepcopy(body)
    from .solver_limits import collecting, warn
    with collecting() as notes:      # said once, after the range is accepted
        _apply_wizard_no_range(staged, rest, existing_names)
    inner, outer = values.get('deformation_offset', ''), values.get('deformation_distance', '')
    _raise_deformation(inner, outer, CTX_WIZARD)
    offset = pfloat(_text(inner), tr(CTX_BODY, 'Deformation Offset'), 'deformation_offset', low=0)
    distance = pfloat(_text(outer), tr(CTX_BODY, 'Deformation Distance'), 'deformation_distance', low=0)
    body.__dict__.update(staged.__dict__)
    body.deformationOffset, body.deformationDistance = offset, distance
    for note in notes:
        warn(note['field'], note['text'])
    return body


apply_wizard.__wrapped__ = _apply_wizard_no_range


def stored_deformation_refusals(dynamic_mesh) -> list:
    """``[(body name, sentence)]`` for every rigid body dynamics body (each region motion, or the
    root when it has none) whose stored deformation range OpenFOAM 13 cannot run: the preflight and
    the case generation backstop (case_generator, its tail)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    motions = list(getattr(dynamic_mesh, 'regionMotions', None) or []) or [dynamic_mesh]
    out = []
    for motion in motions:
        if resolveMotionSolverFlavor(motion) != MotionType.RIGID_BODY_DYNAMICS:
            continue
        for body in getattr(getattr(motion, 'rigidBodyDynamics', None), 'bodies', None) or []:
            found = deformation_range_refusal(getattr(body, 'deformationOffset', None),
                                              getattr(body, 'deformationDistance', None))
            if found:
                out.append((getattr(body, 'name', ''), found[2]))
    return out


# T8-S7 RX1-005 (2026-11-23), at the tail (FF-H712). OpenFOAM 13 reads each body's joint with no
# default (rigidBodyModel.C:201, bodyDict.subDict("joint")); a body that merges with another
# (mergeWith, rigidBodyModel.C:186-192) has none. The wizard's Free joint preset gave no joint at
# all, so the body was written without `joint` and foamRun stopped ("keyword joint is undefined").
# Free is the six degrees of freedom of v13's floating joint (joints/floating/floatingJoint.C:61-66:
# Pxyz + Rzyx), so the preset now gives that joint; and a body left with no joint and no Merge With
# is refused by the wizard, the Body dialog and dynamic_mesh.rigid_body.body.add / .update, the
# preflight and the generation, saying why and what makes it accepted.
JOINT_REQUIRED = ('The body needs a joint: OpenFOAM 13 reads each body\'s joint with no default '
                  '(rigidBodyModel.C:201). Add a joint in the Body dialog (for a body free in all six directions, '
                  'the floating joint), choose a joint preset in the wizard, or set Merge With.')
_preset_joints_free_empty = preset_joints


def preset_joints(preset: str) -> list:     # noqa: F811
    if preset == 'free':
        from foamflow.base.dynamic_mesh.rigid_body_dynamics import Joint, JointType
        return [Joint(jointType=JointType.FLOATING)]
    return _preset_joints_free_empty(preset)


preset_joints.__wrapped__ = _preset_joints_free_empty


def joint_refusal(body) -> str:
    """JOINT_REQUIRED for a body with no joint that merges with no other body, else ''."""
    from uuid import UUID
    if getattr(body, 'joints', None):
        return ''
    if getattr(body, 'mergeWith', UUID(int=0)) not in (None, UUID(int=0)):
        return ''
    return JOINT_REQUIRED


_apply_body_any_joint = apply_body


def apply_body(body, values: dict, existing_names, joints=None, restraints=None):     # noqa: F811
    """... plus (RX1-005) the joint: a body keeps at least one joint unless it merges with another."""
    import copy
    if not isinstance(values, dict):
        return _apply_body_any_joint(body, values, existing_names, joints=joints, restraints=restraints)
    staged = copy.deepcopy(body)
    _apply_body_any_joint(staged, values, existing_names, joints=joints, restraints=restraints)
    if text := joint_refusal(staged):
        raise DynamicMeshInputError(tr(CTX_BODY, text), field='joints', reason='required')
    return _apply_body_any_joint(body, values, existing_names, joints=joints, restraints=restraints)


apply_body.__wrapped__ = _apply_body_any_joint
_apply_wizard_any_joint = apply_wizard


def apply_wizard(body, values: dict, existing_names):     # noqa: F811
    out = _apply_wizard_any_joint(body, values, existing_names)
    if text := joint_refusal(body):     # unreachable with the presets offered; kept as the rule
        raise DynamicMeshInputError(tr(CTX_WIZARD, text), field='joint_preset', reason='required')
    return out


apply_wizard.__wrapped__ = _apply_wizard_any_joint


def stored_body_refusals(dynamic_mesh) -> list:
    """``[(body name, sentence)]``: the deformation range (A5-1) and the joint (RX1-005) of every
    rigid body dynamics body as stored; the preflight and the generation backstop."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    out = list(stored_deformation_refusals(dynamic_mesh))
    motions = list(getattr(dynamic_mesh, 'regionMotions', None) or []) or [dynamic_mesh]
    for motion in motions:
        if resolveMotionSolverFlavor(motion) != MotionType.RIGID_BODY_DYNAMICS:
            continue
        for body in getattr(getattr(motion, 'rigidBodyDynamics', None), 'bodies', None) or []:
            if text := joint_refusal(body):
                out.append((getattr(body, 'name', ''), text))
    return out


# T8-M3 F-1 (2026-11-24), at the tail (FF-H712). OpenFOAM 13 computes the force on a rigid body
# with a forces function object it builds with no `region` entry: rigid body dynamics in
# rigidBodyMeshMotion.C:339-350 (and the meshSolver form, rigidBodyMeshMotionSolver.C:241-253),
# the six-DoF moving boundary in sixDoFRigidBodyMotionSolver.C:216-228. A function object without
# `region` looks up the default region, region0 (regionFunctionObject.C:55,
# dict.lookupOrDefault("region", polyMesh::defaultRegion)); a multi-region (foamMultiRun) case has
# only its named regions, so the first mesh move stops with "request for objectRegistry region0
# ... failed" (combo sweep rx1_dynmesh-0003, layout FS). Rigid body dynamics and the six-DoF rigid
# body motion (the sixDoFRigidBodyMotion motion solver, or a Rigid Body Motion boundary, which only
# that solver moves) are therefore refused in a multi-region case, at every save (motion type,
# motion solver, moving boundary type and preset, the page Save), in the preflight and at generation.
# A single-region case is accepted, and so is a region literally named region0.
MULTI_REGION_RIGID_BODY = (
    'Rigid body motion cannot run in a multi-region case: OpenFOAM 13 builds the body force with a forces '
    'function object that has no region entry (rigidBodyMeshMotion.C:339-350, sixDoFRigidBodyMotionSolver.C:'
    '216-228), so it looks up region0 (regionFunctionObject.C:55), which a multi-region case does not have. '
    'Choose a prescribed motion (moving boundary or moving cell zone) for this region, or set up the body in '
    'a single-region case.')


def rigid_body_kind(motion) -> str:
    """'rigid_body_dynamics', 'six_dof' (the sixDoFRigidBodyMotion solver or a Rigid Body Motion
    boundary) or '' for ``motion`` (the root or a region motion)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
    flavor = resolveMotionSolverFlavor(motion)
    if flavor == MotionType.RIGID_BODY_DYNAMICS:
        return 'rigid_body_dynamics'
    if flavor == MotionType.MOVING_BOUNDARY:
        options = getattr(motion, 'advancedOptions', None)
        if getattr(options, 'movingBoundaryMotionSolver', '') == 'sixDoFRigidBodyMotion':
            return 'six_dof'
        if any(getattr(e, 'pointMotionType', None) == PointMotionType.RIGID_BODY_MOTION
               for e in getattr(motion, 'movingBoundaries', None) or []):
            return 'six_dof'
    return ''


def _written_in_named_region(motion, regions=None) -> bool:
    """True when ``motion`` is written for a named region of a multi-region case: a region motion
    that is enabled and not called region0, or the root of a multi-region case that has no region
    motions (motionForRegion then gives the root to every region)."""
    from .rules import region_names
    if hasattr(motion, 'regionMotions'):        # the root DynamicMesh
        if motion.regionMotions:
            return False                         # the region motions are written, not the root
        regions = region_names() if regions is None else regions
        return len(regions) > 1 and 'region0' not in regions
    region = getattr(motion, 'region', '') or ''
    if not getattr(motion, 'enabled', True) or region == 'region0':
        return False
    regions = region_names() if regions is None else regions
    return bool(region) or len(regions) > 1


def multi_region_rigid_refusal(motion, regions=None) -> str:
    """MULTI_REGION_RIGID_BODY when ``motion`` is rigid body dynamics or six-DoF motion written for a
    named region of a multi-region case, else ''."""
    if rigid_body_kind(motion) and _written_in_named_region(motion, regions):
        return MULTI_REGION_RIGID_BODY
    return ''


def stored_multi_region_refusals(dynamic_mesh, regions=None) -> list:
    """``[(where, sentence)]`` for the stored root and every region motion: the preflight and the
    generation backstop."""
    out = []
    for motion in [dynamic_mesh] + list(getattr(dynamic_mesh, 'regionMotions', None) or []):
        if text := multi_region_rigid_refusal(motion, regions):
            out.append((getattr(motion, 'region', '') or '', text))
    return out


# T8-M4 item 1 (2026-11-24), at the tail (FF-H712). The forces function object that OpenFOAM 13 builds
# for a rigid body is given only type, patches, rhoInf, rho and CofR (rigidBodyMeshMotion.C:339-350,
# rigidBodyMeshMotionSolver.C:241-253, sixDoFRigidBodyMotionSolver.C:216-228), so it reads the velocity
# and pressure under the default names U and p (forcesBase.C:658-672, no phase entry) and stops with
# "Could not find U, p" when either is missing (forcesBase.C:180-189). The multiphaseEuler module has
# no mixture velocity, only U.<phase> per moving phase (MovingPhaseModel.C:125-129), so rigid body
# dynamics and six-DoF motion cannot run in it (combo sweep area5-0001, area5-0021). The VoF modules
# have U (VoFSolver.C:96-100) and p (incompressibleVoF.C:63, compressibleVoF.C:74,
# incompressibleMultiphaseVoF.C:73, compressibleMultiphaseVoF.C:70, incompressibleDriftFlux.C:99), and
# so does every single-phase module, so only multiphaseEuler is refused. Same save paths as
# multi_region_rigid_refusal.
MULTIPHASE_EULER_RIGID_BODY = (
    'Rigid body motion cannot run with the multiphaseEuler solver: OpenFOAM 13 builds the body force with a '
    'forces function object given only patches, rho and CofR (rigidBodyMeshMotion.C:339-350, '
    'sixDoFRigidBodyMotionSolver.C:216-228), so it reads the fields U and p (forcesBase.C:658-672), and '
    'multiphaseEuler has no mixture U, only U.<phase> (MovingPhaseModel.C:125-129): the run stops with '
    '"Could not find U, p" (forcesBase.C:180-189). Choose a prescribed motion (moving boundary or moving '
    'cell zone), or a single-phase or VoF model, which have U and p.')
RIGID_BODY_UNSUPPORTED_MODULES = ('multiphaseEuler',)


def _solver_module_now() -> str:
    try:
        from foamflow.coredb import coredb
        if not coredb.loaded():
            return ''
        from foamflow.openfoam.solver import findSolver
        return getattr(findSolver(), 'solver_module', '') or ''
    except Exception:                                    # noqa: BLE001 - no module known: not judged
        return ''


def multiphase_rigid_refusal(motion, module=None) -> str:
    """MULTIPHASE_EULER_RIGID_BODY when ``motion`` is rigid body dynamics or six-DoF motion (enabled)
    and the case runs a module without U and p (multiphaseEuler), else ''."""
    if not rigid_body_kind(motion) or not getattr(motion, 'enabled', True):
        return ''
    if hasattr(motion, 'regionMotions') and motion.regionMotions:
        return ''                                        # the region motions are written, not the root
    module = _solver_module_now() if module is None else module
    return MULTIPHASE_EULER_RIGID_BODY if module in RIGID_BODY_UNSUPPORTED_MODULES else ''


def combination_refusals(motion, module=None) -> list:
    """``[(sentence, reason, field)]`` of the T8-M4 motion combinations OpenFOAM 13 cannot run, for one
    motion (the root or a region motion): rigid body with multiphaseEuler (item 1), a mover or motion
    solver without topoChange plus a refiner (item 2). The multi-region rule (FF-0731) has its own path."""
    from .topology_rules import mover_refiner_refusal
    out = []
    if text := multiphase_rigid_refusal(motion, module):
        out.append((text, 'not_applicable', 'mode'))
    if text := mover_refiner_refusal(motion):
        out.append((text, 'not_applicable', 'topo_type'))
    return out


def stored_combination_refusals(dynamic_mesh, module=None) -> list:
    """``[(where, sentence)]`` of :func:`combination_refusals` for the stored root and every region
    motion: the preflight and the generation backstop."""
    out = []
    for motion in [dynamic_mesh] + list(getattr(dynamic_mesh, 'regionMotions', None) or []):
        for text, _reason, _field in combination_refusals(motion, module):
            out.append((getattr(motion, 'region', '') or '', text))
    return out


# FF-0583 (owner decision 2026-11-24: warn, do not refuse), at the tail (FF-H712). A steady run with mesh
# motion runs in OpenFOAM 13: the mesh moves at every pseudo-time step, but the steadyState ddt scheme
# returns a zero mesh flux (steadyStateDdtScheme.C:322-347, both meshPhi), so fvc::makeRelative subtracts
# nothing (fvcMeshPhi.C:88-98) and the geometric conservation law is not met. Accepted with this warning;
# the operations that make the pair return it (every motion edit through ops.edit, the page Save
# dynamic_mesh.model.set, general.settings.set) and the preflight lists it (STEADY_MESH_MOTION).
STEADY_MESH_MOTION_WARNING = (
    'Steady run with mesh motion: OpenFOAM 13 moves the mesh at every pseudo-time step, but a steady run '
    'ignores the mesh-motion flux (the steadyState ddt scheme returns a zero meshPhi, '
    'steadyStateDdtScheme.C:322-347; localEuler too, localEulerDdtScheme.C:692-717), so the flux is not made relative to the moving mesh and the geometric '
    'conservation law is not met. For real motion switch Time to Transient (General page).')


def moves_mesh(motion) -> bool:
    """``motion`` (the root or a region motion) moves the mesh: enabled with a mover (motion solver,
    multiValveEngine, inkJet or interpolator). The root of a model with region motions is not judged
    (the region motions are written, not the root)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MoverType, resolveMoverType
    if motion is None or not getattr(motion, 'enabled', True):
        return False
    if getattr(motion, 'regionMotions', None):
        return False
    try:
        return resolveMoverType(motion) != MoverType.NONE
    except Exception:                                    # noqa: BLE001 - an unreadable motion: not judged
        return False


def _steady_now():
    """True when the open case is steady; None when it cannot be read (no project)."""
    try:
        from foamflow.coredb import coredb
        if not coredb.loaded():
            return None
        from foamflow.coredb.general_db import GeneralDB
        return not GeneralDB.isTimeTransient()
    except Exception:                                    # noqa: BLE001 - no case read: not judged
        return None


def steady_motion_warning(motion, steady=None) -> str:
    """STEADY_MESH_MOTION_WARNING when ``motion`` moves the mesh and the run is steady, else ''."""
    steady = _steady_now() if steady is None else steady
    return STEADY_MESH_MOTION_WARNING if steady and moves_mesh(motion) else ''


def stored_steady_motion_warnings(dynamic_mesh, steady=None) -> list:
    """``[(where, sentence)]`` of :func:`steady_motion_warning` for the stored root and every region motion."""
    steady = _steady_now() if steady is None else steady
    if not steady or dynamic_mesh is None:
        return []
    out = []
    for motion in [dynamic_mesh] + list(getattr(dynamic_mesh, 'regionMotions', None) or []):
        if text := steady_motion_warning(motion, steady):
            out.append((getattr(motion, 'region', '') or '', text))
    return out


# FF-0583 option A (owner decision 2026-11-24, at the tail, FF-H712; no line above moves): the same warning,
# still not a refusal, when the ddt scheme is localEuler (local time stepping) and the mesh moves, with Time
# Transient too. v13: localEulerDdtScheme.C:692-717 returns a zero meshPhi like steadyStateDdtScheme.C:322-347;
# EulerDdtScheme.C:713-719 returns mesh().phi() (and backward computes a real mesh flux), so real motion needs
# Transient with Euler or backward. The scheme is read as conditions_rules.py:433 reads it
# (discretizationSchemeTime == 'localEuler'), plus a ddt row of the Advanced Schemes overrides whose scheme is
# localEuler. Every caller (ops.edit, the page Save, general.settings.set, the preflight) reads _steady_now, so
# the widened test reaches them all; numerics.page.save(_shown) returns it through conditions_rules.save_plan.
STEADY_MESH_MOTION_WARNING = (                                  # noqa: F811
    'Steady or local-time-stepping (localEuler) run with mesh motion: OpenFOAM 13 moves the mesh at every '
    'pseudo-time step, but the run ignores the mesh-motion flux (the steadyState ddt scheme returns a zero '
    'meshPhi, steadyStateDdtScheme.C:322-347; localEuler too, localEulerDdtScheme.C:692-717), so the flux is not '
    'made relative to the moving mesh and the geometric conservation law is not met. For real motion set Time '
    'to Transient (General page) with the Euler or backward time scheme, not localEuler (Numerical Conditions; '
    'Euler returns the mesh flux, EulerDdtScheme.C:713-719).')

LOCAL_EULER = 'localEuler'


def is_local_euler(time_scheme, ddt_overrides=()) -> bool:
    """True when the time scheme is localEuler, or a ddt override row's scheme word is localEuler."""
    if time_scheme == LOCAL_EULER:
        return True
    return any(str(s or '').split()[:1] == [LOCAL_EULER] for s in ddt_overrides)


def _local_euler_now():
    """True when the open case's stored ddt scheme is localEuler (the time box or a ddt override row);
    None when it cannot be read (no project)."""
    try:
        from foamflow.coredb import coredb
        if not coredb.loaded():
            return None
        from foamflow.coredb.numerical_db import NumericalDB
        db = coredb.CoreDB()
        time = db.getValue(NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/discretizationSchemes/time')
        rows = [o['scheme'] for o in NumericalDB.iterSchemeOverrides(db) if o.get('family') == 'ddt']
        return is_local_euler(time, rows)
    except Exception:                                    # noqa: BLE001 - no case read: not judged
        return None


_steady_now_before_local_euler = _steady_now


def _steady_now():                                       # noqa: F811
    """True when the open case ignores the mesh flux: steady, or ddt localEuler; None when unreadable."""
    steady = _steady_now_before_local_euler()
    if steady:
        return True
    lts = _local_euler_now()
    if lts:
        return True
    return None if steady is None and lts is None else False


_steady_now.__wrapped__ = _steady_now_before_local_euler


# FF-H1360 (owner decision 2026-11-27 on Q2-D question 1) gave a flow-driven body in a steady or localEuler run
# its own divergence warning; the later owner decision of 2026-11-27 (FF-H1381, below) refuses that pair instead
# (STEADY_FORCE_DRIVEN_BODY), so the warning could no longer be shown and was taken out in the merge. Its v13
# reasons are carried by the refusal: rigidBodyMeshMotion.C:325,361, sixDoFRigidBodyMotionSolver.C:210,241,
# steadyStateDdtScheme.C:322-333, localEulerDdtScheme.C:692-717. is_flow_driven stays (the same set as
# rigid_body_kind); prescribed motions keep STEADY_MESH_MOTION_WARNING (FF-0583).
SIX_DOF_SOLVER = 'sixDoFRigidBodyMotion'


def is_flow_driven(motion) -> bool:
    """True when ``motion`` moves a body by the flow forces: the rigid body dynamics flavor (rigidBodyMotion /
    rigidBodyMotionSolver), or a moving-boundary motion with the six-DoF solver or a rigid-body boundary."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
    try:
        flavor = resolveMotionSolverFlavor(motion)
    except Exception:                                    # noqa: BLE001 - an unreadable motion: not judged
        return False
    if flavor == MotionType.RIGID_BODY_DYNAMICS:
        return True
    if flavor != MotionType.MOVING_BOUNDARY:
        return False
    adv = getattr(motion, 'advancedOptions', None)
    if getattr(adv, 'movingBoundaryMotionSolver', '') == SIX_DOF_SOLVER:
        return True
    return any(getattr(mb, 'pointMotionType', None) == PointMotionType.RIGID_BODY_MOTION
               for mb in getattr(motion, 'movingBoundaries', None) or ())


# R2T-C (FF-H1381, owner decision 2026-11-27, replaces FF-0583's warn-only rule for these motions), at the
# tail (FF-H712; no line above moves). Flow-driven body motion (rigid body dynamics, the sixDoFRigidBodyMotion
# solver, a Rigid Body Motion moving boundary: rigid_body_kind) in a steady or localEuler run is REFUSED.
# OpenFOAM 13 integrates the body over the pseudo-time step (rigidBodyMeshMotion.C:325,361;
# sixDoFRigidBodyMotionSolver.C:210,241) while the steadyState and localEuler ddt schemes return a zero mesh
# flux (steadyStateDdtScheme.C:322-333, localEulerDdtScheme.C:692-717), so the fluid never resists the motion;
# every v13 rigid-body / six-DoF tutorial is transient (incompressibleFluid/wingMotion/wingMotion2D_transient,
# incompressibleVoF/floatingObject, floatingObjectWaves, DTCHullMoving, DTCHullWave, planingHullW3: ddt Euler or
# CrankNicolson) and wingMotion2D_steady has no dynamicMeshDict. These are the only v13 movers that read flow
# forces (src/rigidBodyMotion: rigidBodyMeshMotion.C, rigidBodyMeshMotionSolver.C, sixDoFRigidBodyMotionSolver.C
# build the forces function object). Prescribed motion keeps the FF-0583 warning. Refused at every motion edit
# (ops.edit -> combination_refusals), the page Save (solver_limits.motion_refusals), the time/scheme saves
# (save rule U-STEADY-FORCE-DRIVEN-BODY: general.settings.set, numerics.page.save,
# numerics.scheme_overrides.set), the preflight and Generate (stored_combination_refusals).
STEADY_FORCE_DRIVEN_BODY = (
    'Rigid body motion (rigid body dynamics, six-DoF motion or a Rigid Body Motion boundary) cannot run in a '
    'steady or local-time-stepping (localEuler) run: OpenFOAM 13 moves the body by the flow forces over the '
    'pseudo-time step (rigidBodyMeshMotion.C:325,361, sixDoFRigidBodyMotionSolver.C:210,241), but the steadyState '
    'and localEuler ddt schemes give the fluid no mesh-motion flux (steadyStateDdtScheme.C:322-333, '
    'localEulerDdtScheme.C:692-717), so nothing resists the motion and the body runs away; every OpenFOAM 13 '
    'rigid-body tutorial is transient. Accepted with Time set to Transient (General page) and the Euler or '
    'backward time scheme (Numerical Conditions).')


def steady_force_driven_refusal(motion, steady=None) -> str:
    """STEADY_FORCE_DRIVEN_BODY when ``motion`` (enabled; not a root whose region motions are written) is a
    flow-driven body (rigid_body_kind) and the run ignores the mesh flux (steady or localEuler), else ''."""
    if motion is None or not rigid_body_kind(motion) or not getattr(motion, 'enabled', True):
        return ''
    if hasattr(motion, 'regionMotions') and motion.regionMotions:
        return ''                                        # the region motions are written, not the root
    steady = _steady_now() if steady is None else steady
    return STEADY_FORCE_DRIVEN_BODY if steady else ''


_combination_refusals_before_ff_h1381 = combination_refusals


def combination_refusals(motion, module=None) -> list:     # noqa: F811
    """:func:`_combination_refusals_before_ff_h1381` plus the steady / localEuler flow-driven body (FF-H1381)."""
    out = list(_combination_refusals_before_ff_h1381(motion, module))
    if text := steady_force_driven_refusal(motion):
        out.insert(0, (text, 'not_applicable', 'mode'))
    return out


combination_refusals.__wrapped__ = _combination_refusals_before_ff_h1381

_steady_motion_warning_before_ff_h1381 = steady_motion_warning


def steady_motion_warning(motion, steady=None) -> str:     # noqa: F811
    """The FF-0583 warning, now only for prescribed motion: a flow-driven body is refused instead (FF-H1381)."""
    if motion is not None and rigid_body_kind(motion):
        return ''
    return _steady_motion_warning_before_ff_h1381(motion, steady)


steady_motion_warning.__wrapped__ = _steady_motion_warning_before_ff_h1381


# R2T-C (FF-H1382, owner decision 2026-11-27 on R2T-C Q3; retires the FF-0583 warning), at the tail (FF-H712; no
# line above moves). Prescribed mesh motion (every mover moves_mesh judges: a motion solver for a moving boundary,
# moving cell zone, solidBody / multiSolidBodyMotion, the mesh interpolator, inkJet, multiValveEngine) in a steady
# or localEuler run is REFUSED, like the flow-driven body (FF-H1381). v13: fvMesh moves the points and stores the
# swept-volume flux (fvMesh.C:1324-1332), but the flow sees the motion only through fvc::makeRelative, which
# subtracts fvc::meshPhi (fvcMeshPhi.C:94-96), and meshPhi is zero for steadyState (steadyStateDdtScheme.C:
# 322-332) and localEuler (localEulerDdtScheme.C:692-702): the flow never sees the motion and moving walls impart
# no velocity. Refused where FF-H1381 is (combination_refusals: motion edits, page Save, preflight, Generate;
# save rule U-STEADY-PRESCRIBED-MOTION for the time / scheme saves). steady_motion_warning now returns '' for
# every motion, so STEADY_MESH_MOTION_WARNING is no longer shown (its lines stay, FF-H712).
STEADY_PRESCRIBED_MOTION = (
    'Mesh motion (a prescribed motion: moving boundary, moving cell zone, solid-body or multi-solid-body motion, '
    'mesh interpolator, ink-jet or multi-valve engine mover) cannot run in a steady or local-time-stepping '
    '(localEuler) run: OpenFOAM 13 moves the mesh points (fvMesh.C:1324-1332), but the flow sees the motion only '
    'through fvc::makeRelative, which subtracts fvc::meshPhi (fvcMeshPhi.C:94-96), and the steadyState and '
    'localEuler ddt schemes return a zero meshPhi (steadyStateDdtScheme.C:322-332, localEulerDdtScheme.C:692-702), '
    'so the flow never sees the motion and moving walls impart no velocity. Accepted with Time set to Transient '
    '(General page) and the Euler or backward time scheme (Numerical Conditions).')


def steady_prescribed_motion_refusal(motion, steady=None) -> str:
    """STEADY_PRESCRIBED_MOTION when ``motion`` moves the mesh (moves_mesh) by a prescribed motion (not a
    flow-driven body, which FF-H1381 refuses with its own sentence) and the run is steady or localEuler."""
    if motion is None or is_flow_driven(motion) or not moves_mesh(motion):
        return ''
    steady = _steady_now() if steady is None else steady
    return STEADY_PRESCRIBED_MOTION if steady else ''


_combination_refusals_before_ff_h1382 = combination_refusals


def combination_refusals(motion, module=None) -> list:     # noqa: F811
    """:func:`_combination_refusals_before_ff_h1382` plus the steady / localEuler prescribed motion (FF-H1382)."""
    out = list(_combination_refusals_before_ff_h1382(motion, module))
    if text := steady_prescribed_motion_refusal(motion):
        out.insert(0, (text, 'not_applicable', 'mode'))
    return out


combination_refusals.__wrapped__ = _combination_refusals_before_ff_h1382

_steady_motion_warning_before_ff_h1382 = steady_motion_warning


def steady_motion_warning(motion, steady=None) -> str:     # noqa: F811
    """Retired (FF-H1382): every steady / localEuler moving mesh is refused, none is warned."""
    return ''


steady_motion_warning.__wrapped__ = _steady_motion_warning_before_ff_h1382


# FF-1118h (R11.16 w2), at the tail (FF-H712): the loadBalancer distributor with no CPU load source
# (topology_rules.load_balancer_cpu_load_refusal; v13 loadBalancer_fvMeshDistributor.C:89-95) joins the
# combinations every motion edit, the page Save, the preflight and Generate refuse.
_combination_refusals_before_ff1118h = combination_refusals


def combination_refusals(motion, module=None) -> list:     # noqa: F811
    """:func:`_combination_refusals_before_ff1118h` plus the loadBalancer with no CPU load (FF-1118h)."""
    from .topology_rules import load_balancer_cpu_load_refusal
    out = list(_combination_refusals_before_ff1118h(motion, module))
    if text := load_balancer_cpu_load_refusal(motion):
        out.append((text, 'not_applicable', 'distributor_type'))
    return out


combination_refusals.__wrapped__ = _combination_refusals_before_ff1118h


# FF-1118l / FF-1118m (R11.16 w4, 2026-12-16), at the tail (FF-H712): a meshToMesh topoChanger whose times have
# no mesh in constant/meshes/<t>/[<region>/] (topology_rules.mesh_to_mesh_meshes_refusal), or that runs with an
# adjustable time step under a writeControl other than adjustableRunTime (mesh_to_mesh_write_control_refusal).
# Read here, the two reach every motion edit (ops.edit), the page Save (solver_limits.motion_refusals), the
# preflight and the generation backstop (stored_combination_refusals). The run controls come from the store;
# a store that cannot answer (no case) adds nothing.
def mesh_to_mesh_run_controls(db=None) -> dict:
    """{transient, adaptive, write_control, time_format, precision} of the stored run conditions."""
    from foamflow.coredb import coredb
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.run_calculation_db import RunCalculationDB, TimeSteppingMethod, getTimeControl
    db = coredb.CoreDB() if db is None else db
    xpath = RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions'
    transient = GeneralDB.isTimeTransient()
    tc = getTimeControl(db)
    return {'transient': transient,
            'adaptive': transient and db.getValue(xpath + '/timeSteppingMethod') == TimeSteppingMethod.ADAPTIVE.value,
            'write_control': tc['writeControl'], 'time_format': tc['timeFormat'],
            'precision': db.getValue(xpath + '/timePrecision') or 6}


def mesh_to_mesh_refusals(motion, controls=None, case_root=None) -> list:
    """``[(sentence, reason, field)]`` of FF-1118l and FF-1118m for one motion."""
    from .topology_rules import (mesh_to_mesh_meshes_refusal, mesh_to_mesh_write_control_refusal,
                                 mesh_to_mesh_written)
    if not mesh_to_mesh_written(motion):
        return []
    if controls is None:
        try:
            controls = mesh_to_mesh_run_controls()
        except Exception:                       # noqa: BLE001 - no case open: nothing to judge
            _log_rbd.debug('meshToMesh run controls unreadable', exc_info=True)
            return []
    out = []
    if text := mesh_to_mesh_meshes_refusal(motion, case_root, controls.get('time_format', 'general'),
                                           controls.get('precision', 6)):
        out.append((text, 'required', 'topo_type'))
    if text := mesh_to_mesh_write_control_refusal(motion, bool(controls.get('adaptive')),
                                                  controls.get('write_control', 'auto')):
        out.append((text, 'not_applicable', 'topo_type'))
    return out


import logging as _logging  # noqa: E402
_log_rbd = _logging.getLogger(__name__)
_combination_refusals_before_ff_1118l = combination_refusals


def combination_refusals(motion, module=None) -> list:     # noqa: F811
    """:func:`_combination_refusals_before_ff_1118l` plus the meshToMesh meshes and write control (FF-1118l/m)."""
    return list(_combination_refusals_before_ff_1118l(motion, module)) + mesh_to_mesh_refusals(motion)


combination_refusals.__wrapped__ = _combination_refusals_before_ff_1118l
