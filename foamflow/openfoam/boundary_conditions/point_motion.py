#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Dynamic mesh point-motion field writers for OpenFOAM v13.

Fields:
  PointMotionU  : pointVectorField 'pointMotionU'  – for compressible/isothermal moving-mesh
  PointMotionUx : pointScalarField 'pointMotionUx' – for incompressible movingCone-type cases

These fields are distinct from 'pointDisplacement' (which is a structural
displacement field).  OpenFOAM v13 tutorials use pointMotionU/Ux specifically
for mesh-motion boundary velocity fields.

Both fields use pointVectorField / pointScalarField classes and have
velocity dimensions [0 1 -1 0 0 0 0].
"""

import logging; from foamflow.openfoam.generation_report import writer_fault
import math

from foamflow.coredb.boundary_db import BoundaryType
from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition; from foamflow.openfoam.boundary_conditions.constraint_patch_fields import constraint_entry  # noqa: E702
from foamflow_core.openfoam.dictionary.dictionary_file import DataClass


class _PointMotionBase(BoundaryCondition):
    """Shared base for point-motion fields."""

    def build0(self):
        self._data = {
            'dimensions': self._dimensions,
            'internalField': ('uniform', self._initialValue),
            'boundaryField': self._constructBoundaryField(),
        }
        return self

    # 'velocity' (pointMotionU*) or 'displacement' (pointDisplacement<c>);
    # None component means a vector field.
    _quantity = 'velocity'
    _component = None

    def _constructBoundaryField(self):
        field = self._constructDefaultBoundaryField()
        # The Moving Boundary page's per-patch point motion (Fixed / Slip /
        # Prescribed Motion) is the same model the pointDisplacement writer
        # reads; a velocity or component field that ignored it wrote a
        # prescribed wall as fixedValue 0 and the wall never moved
        # (shockFluid/movingCone: movingWall uniformFixedValue constant 150).
        entries = _movingBoundaryEntries(self._region)
        if entries:
            for bcid, name, type_ in self._region.boundaries:
                entry = entries.get(str(bcid))
                if entry is None or type_ in _CONSTRAINT_PATCH_TYPES:
                    continue
                configured = pointMotionBoundaryCondition(
                    entry, self._quantity, self._component, self._zeroValue)
                if configured is not None:
                    field[name] = configured
        return field

    def _constructDefaultBoundaryField(self):
        field = {}
        for bcid, name, type_ in self._region.boundaries:
            if type_ == BoundaryType.EMPTY.value:
                field[name] = {'type': 'empty'}
            elif type_ == BoundaryType.SYMMETRY.value:
                field[name] = self._constructSymmetry()
            elif type_ == BoundaryType.WEDGE.value:
                field[name] = self._constructWedge()
            elif type_ in (BoundaryType.CYCLIC.value,
                           BoundaryType.POROUS_JUMP.value,
                           BoundaryType.FAN.value):
                field[name] = self._constructCyclic()
            elif type_ == BoundaryType.NON_CONFORMAL_CYCLIC.value:
                field[name] = self._constructNonConformalCyclic()
            elif type_ == BoundaryType.NON_CONFORMAL_ERROR.value:
                # Constraint patch: the pointPatchField type MUST match the
                # patch type ("inconsistent patch and patchField types" fatal
                # in decomposePar otherwise — ballValve case 13).
                field[name] = {'type': 'nonConformalError'}
            elif type_ == BoundaryType.WALL.value:
                # Stationary walls: fixedValue(zero)
                field[name] = self._constructFixedValue(self._zeroValue)
            elif type_ == BoundaryType.THERMO_COUPLED_WALL.value:
                field[name] = self._constructFixedValue(self._zeroValue)
            else:
                # Inlets / outlets / free-stream: slip (unconstrained mesh motion)
                field[name] = constraint_entry(self, bcid, type_) or {'type': 'slip'}  # FF-0898: Interface pair = cyclic
        return field


class PointMotionU(_PointMotionBase):
    """
    pointVectorField 'pointMotionU' for compressible / isothermal moving-mesh cases.

    Used in:
      - compressible_isothermal_single_phase (isothermalFluid)
      - density_based_compressible (shockFluid)

    Gate: spec.dynamic_mesh_enabled
    """

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'pointMotionU',
                         class_=DataClass.CLASS_POINT_VECTOR_FIELD)
        self._dimensions = '[0 1 -1 0 0 0 0]'
        self._initialValue = [0, 0, 0]
        self._zeroValue = [0, 0, 0]


class PointMotionUx(_PointMotionBase):
    """
    pointScalarField 'pointMotionUx' for incompressible movingCone-type cases.

    Used in:
      - incompressible_single_phase (incompressibleFluid)

    Gate: spec.dynamic_mesh_enabled
    """

    def __init__(self, region, time, processorNo):
        super().__init__(region, time, processorNo, 'pointMotionUx',
                         class_=DataClass.CLASS_POINT_SCALAR_FIELD)
        self._dimensions = '[0 1 -1 0 0 0 0]'
        self._initialValue = 0.0
        self._zeroValue = 0.0
        self._component = 'x'


class PointMotionUComponent(_PointMotionBase):
    """
    pointScalarField 'pointMotionU<c>' read by the v13 velocityComponentLaplacian
    motion solver (componentVelocityMotionSolver: "pointMotionU" + component).

    Chosen by foamflow.openfoam.v13.point_motion_fields from the configured
    motion solver and component; same boundary conditions as PointMotionUx.
    """

    def __init__(self, region, time, processorNo, component='x'):
        super().__init__(region, time, processorNo, 'pointMotionU' + component,
                         class_=DataClass.CLASS_POINT_SCALAR_FIELD)
        self._dimensions = '[0 1 -1 0 0 0 0]'
        self._initialValue = 0.0
        self._zeroValue = 0.0
        self._component = component


class PointDisplacementComponent(_PointMotionBase):
    """
    pointScalarField 'pointDisplacement<c>' read by the v13
    displacementComponentLaplacian motion solver
    (componentDisplacementMotionSolver: "pointDisplacement" + component,
    IOobject::MUST_READ, a pointScalarField).

    Chosen by foamflow.openfoam.v13.point_motion_fields from the configured
    motion solver and component.
    """

    _quantity = 'displacement'

    def __init__(self, region, time, processorNo, component='x'):
        super().__init__(region, time, processorNo, 'pointDisplacement' + component,
                         class_=DataClass.CLASS_POINT_SCALAR_FIELD)
        self._dimensions = '[0 1 0 0 0 0 0]'
        self._initialValue = 0.0
        self._zeroValue = 0.0
        self._component = component


# ---------------------------------------------------------------------------
# Per-patch point motion from the Moving Boundary page (MovingBoundaryEntry)
# ---------------------------------------------------------------------------

_log = logging.getLogger(__name__)

_COMPONENT_INDEX = {'x': 0, 'y': 1, 'z': 2}

# Patch types whose point field is fixed by the patch constraint itself.
_CONSTRAINT_PATCH_TYPES = frozenset(t.value for t in (
    BoundaryType.EMPTY, BoundaryType.SYMMETRY, BoundaryType.WEDGE,
    BoundaryType.CYCLIC, BoundaryType.POROUS_JUMP, BoundaryType.FAN,
    BoundaryType.NON_CONFORMAL_CYCLIC,
    BoundaryType.NON_CONFORMAL_ERROR, BoundaryType.INTERFACE,
))


def _movingBoundaryEntries(region):
    """{bcid: MovingBoundaryEntry} of *region* when its mover is a moving
    boundary motion solver; {} otherwise (or when it cannot be resolved)."""
    try:
        from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        mesh = DynamicMeshService().getDynamicMesh(getattr(region, 'rname', None))
        if resolveMotionSolverFlavor(mesh) != MotionType.MOVING_BOUNDARY:
            return {}
        return {str(mb.boundary): mb for mb in (getattr(mesh, 'movingBoundaries', None) or [])}
    except Exception as exc:
        writer_fault('point_motion._movingBoundaryEntries', exc); _log.debug('moving-boundary entries unavailable for point-motion field', exc_info=True)
        return {}


def _number(v):
    f = float(v)
    return int(f) if f.is_integer() else f


def _vector(v):
    return [float(x) for x in v.toFloatList()]


def _pick(vec, component):
    """The vector itself for a vector field, its component for a scalar one."""
    if component is None:
        return [_number(x) for x in vec]
    return _number(vec[_COMPONENT_INDEX.get(component, 0)])


def _isZero(value):
    return all(x == 0 for x in value) if isinstance(value, list) else value == 0


def pointMotionBoundaryCondition(entry, quantity, component, zero):
    """Patch entry of a point-motion field for one MovingBoundaryEntry.

    *quantity* is 'velocity' (pointMotionU / pointMotionU<c>) or
    'displacement' (pointDisplacement<c>); *component* is None for a vector
    field. Returns None when the entry carries nothing this field can express
    (rigid-body motion, or a prescribed motion that is not uniform over the
    patch) so the caller keeps its default.

    A prescribed motion is a sum of solidBodyMotionFunctions. Only the ones
    whose motion is the same at every point of the patch map onto a
    uniformFixedValue Function1 (OpenFOAM v13 motion function sources):
      linearMotion             displacement = velocity*t
      oscillatingLinearMotion  displacement = amplitude*sin(omega*t)
    so velocity = sum(velocity) + amplitude*omega*cos(omega*t), written as the
    v13 Function1 ``sine`` (a*sin(2*pi*f*(t - start)) + level) with
    start = -1/(4f); displacement = amplitude*sin(omega*t) + sum(velocity)*t,
    ``sine`` with start 0 and a ``polynomial`` (0 v) level.
    """
    from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType

    pmt = entry.pointMotionType
    if pmt == PointMotionType.FIXED:
        return {'type': 'fixedValue', 'value': ('uniform', zero)}
    if pmt == PointMotionType.FREE:  # GAP-V03-68: zeroGradientPointPatchField.H:58
        return {'type': 'zeroGradient'}
    if pmt == PointMotionType.SLIP:
        if entry.useFixedNormal and component is None and quantity == 'velocity':
            return {'type': 'fixedNormalSlip', 'n': _vector(entry.normal)}
        return {'type': 'slip'}
    if quantity == 'velocity' and component is None and pmt in (
            PointMotionType.OSCILLATING_DISPLACEMENT, PointMotionType.ANGULAR_OSCILLATING_DISPLACEMENT):
        return _oscillatingVelocity(entry)  # GAP-V03-61, GAP-V03-64
    if pmt != PointMotionType.PRESCRIBED_MOTION:
        return None

    velocity = [0.0, 0.0, 0.0]
    oscillations = []
    squares = []
    unsupported = []
    for f in entry.motionFunctions:
        if f.functionType == MotionFunctionType.LINEAR_TRANSLATION:
            velocity = [a + b for a, b in zip(velocity, _vector(f.velocity))]
        elif f.functionType == MotionFunctionType.LINEAR_OSCILLATION:
            if f.frequency is not None and float(f.frequency) != 0 and any(_vector(f.linearAmplitude)):
                oscillations.append(f)
        elif f.functionType == MotionFunctionType.SQUARE_WAVE:
            squares.append(f) if f.frequency is not None else unsupported.append('squareWave without a frequency')
        else:
            unsupported.append(f.functionType.value)
    if squares and quantity != 'velocity':
        # A square-wave VELOCITY integrates to a triangle wave; v13 has no
        # Function1 for that displacement.
        unsupported.append(MotionFunctionType.SQUARE_WAVE.value)
    if unsupported or len(oscillations) + len(squares) > 1:
        _log.warning(
            'Point motion of boundary %s: %s cannot be written as a uniform %s; '
            'the patch keeps its default point-motion condition. Use a '
            'displacement motion solver for this motion.',
            entry.boundary, unsupported or 'more than one periodic motion', quantity)
        return None

    if quantity == 'velocity' and squares:
        # v13 Function1s::Square (Function1/Square/Square.C:38-43):
        # amplitude, frequency, start, level; markSpace keeps its default 1.
        f = squares[0]
        level = [a + b for a, b in zip(velocity, _vector(f.velocity))]
        return {'type': 'uniformFixedValue',
                'uniformValue': {'type': 'square',
                                 'amplitude': _pick(_vector(f.linearAmplitude), component),
                                 'frequency': _number(float(f.frequency)),
                                 'start': _number(float(f.start)),
                                 'level': _pick(level, component)}}

    if quantity == 'velocity':
        level = _pick(velocity, component)
        if not oscillations:
            return {'type': 'uniformFixedValue', 'uniformValue': ('constant', level)}
        f = oscillations[0]
        freq = float(f.frequency)
        omega = 2 * math.pi * freq
        amplitude = _pick([a * omega for a in _vector(f.linearAmplitude)], component)
        return {'type': 'uniformFixedValue',
                'uniformValue': {'type': 'sine', 'amplitude': amplitude,
                                 'frequency': _number(freq),
                                 'start': _number(-1.0 / (4.0 * freq)),
                                 'level': level}}

    # displacement (component field)
    rate = _pick(velocity, component)
    drift = zero if _isZero(rate) else {'type': 'polynomial', 'coeffs': [0, rate]}
    if not oscillations:
        if _isZero(rate):
            return {'type': 'uniformFixedValue', 'uniformValue': ('constant', zero)}
        return {'type': 'uniformFixedValue', 'uniformValue': drift}
    f = oscillations[0]
    return {'type': 'uniformFixedValue',
            'uniformValue': {'type': 'sine',
                             'amplitude': _pick(_vector(f.linearAmplitude), component),
                             'frequency': _number(float(f.frequency)),
                             'start': 0,
                             'level': drift}}


# GAP-V03-61, GAP-V03-64: the oscillating point motions of the Moving Boundary page on the
# velocity motion solver's pointMotionU. OpenFOAM 13 src/fvMotionSolver/pointPatchFields/derived/
#   oscillatingVelocity/oscillatingVelocityPointPatchVectorField.C:48-49 (amplitude, omega;
#     value optional :51, p0 optional :56; motion amplitude*sin(omega*t) :141)
#   angularOscillatingVelocity/angularOscillatingVelocityPointPatchVectorField.C:48-52 (axis,
#     origin, angle0, amplitude, omega; value optional :54, p0 optional :59)
# The same coefficients as the oscillating(Displacement) / angularOscillatingDisplacement
# patch fields the page already writes on pointDisplacement.
def _oscillatingVelocity(entry):
    c = entry.displacement
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
    typ = ('oscillatingVelocity' if entry.pointMotionType == PointMotionType.OSCILLATING_DISPLACEMENT
           else 'angularOscillatingVelocity')
    zero = ('uniform', [0, 0, 0])
    if typ == 'oscillatingVelocity':
        return {'type': typ, 'amplitude': _vector(c.amplitude), 'omega': float(c.omega), 'value': zero}
    return {'type': typ, 'axis': _vector(c.axis), 'origin': _vector(c.origin),
            'angle0': float(c.angle0), 'amplitude': float(c.angularAmplitude),
            'omega': float(c.omega), 'value': zero}
