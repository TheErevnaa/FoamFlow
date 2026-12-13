#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from dataclasses import field as dataClassField
from enum import Enum
from uuid import UUID, uuid4

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.dynamic_mesh.motion_function import MotionFunction
from foamflow.base.dynamic_mesh.point_displacement import PointDisplacementCoeffs
from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodySolver
from foamflow.base.dynamic_mesh.restraint import (
    Restraint,
)
from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat


class PointMotionType(Enum):
    FIXED             = 'fixed'
    SLIP              = 'slip'
    PRESCRIBED_MOTION = 'prescribedMotion'
    RIGID_BODY_MOTION = 'rigidBodyMotion'
    CYCLIC            = 'cyclic'
    SYMMETRY          = 'symmetry'
    EMPTY             = 'empty'
    WEDGE             = 'wedge'
    # pointDisplacement patch fields with their own coefficients (BFS-013, MA-045)
    OSCILLATING_DISPLACEMENT         = 'oscillatingDisplacement'
    ANGULAR_OSCILLATING_DISPLACEMENT = 'angularOscillatingDisplacement'
    WAVE_DISPLACEMENT                = 'waveDisplacement'
    SURFACE_SLIP_DISPLACEMENT        = 'surfaceSlipDisplacement'
    # GAP-V03-68: points free to follow the interior (zeroGradient point patch field)
    FREE                             = 'zeroGradient'


# Types that prescribe the patch displacement (they move the patch, so the wall velocity is
# the mesh velocity) and the full set that carries `displacement` coefficients.
PRESCRIBED_DISPLACEMENT_TYPES = (PointMotionType.OSCILLATING_DISPLACEMENT,
                                 PointMotionType.ANGULAR_OSCILLATING_DISPLACEMENT,
                                 PointMotionType.WAVE_DISPLACEMENT)
DISPLACEMENT_COEFF_TYPES = PRESCRIBED_DISPLACEMENT_TYPES + (PointMotionType.SURFACE_SLIP_DISPLACEMENT,)


class TranslationalConstraintType(Enum):
    FREE  = 'free'
    PLANE = 'plane'
    LINE  = 'line'
    FIXED = 'fixed'


class RotationalConstraintType(Enum):
    FREE  = 'free'
    AXIS  = 'axis'
    FIXED = 'fixed'


@dataclass
class RigidBodyMotion:
    mass: PFloat = PFloat('0')

    centerOfMass: Vector = dataClassField(default_factory=Vector.zero)
    centerOfRotation: Vector = dataClassField(default_factory=Vector.zero)

    orientation: list[PFloat] = dataClassField(default_factory=lambda: [PFloat('1'), PFloat('0'), PFloat('0'),
                                                                        PFloat('0'), PFloat('1'), PFloat('0'),
                                                                        PFloat('0'), PFloat('0'), PFloat('1')])
    momentOfInertia: list[PFloat] = dataClassField(default_factory=lambda: [PFloat('1'), PFloat('1'), PFloat('1')])

    translationalConstraintType: TranslationalConstraintType = TranslationalConstraintType.FREE
    rotationalConstraintType: RotationalConstraintType = RotationalConstraintType.FREE

    direction: Vector = dataClassField(default_factory=Vector.xUnit)
    normal: Vector = dataClassField(default_factory=Vector.yUnit)
    axis: Vector = dataClassField(default_factory=Vector.zUnit)

    # Q-DMPHYS-10 (owner yes 2026-11-19): limitAngle, clockwise and counterclockwise removed: v13's axis
    # constraint reads only axis (sixDoFRigidBodyMotion/constraints/axis/axis.C:95); a stored
    # element is read and ignored (notice on open), and no longer written.

    useBoundaryOrientation: bool = True
    constraintOrientation: list[PFloat] = dataClassField(default_factory=lambda: [PFloat('1'), PFloat('0'), PFloat('0'),
                                                                                   PFloat('0'), PFloat('1'), PFloat('0'),
                                                                                   PFloat('0'), PFloat('0'), PFloat('1')])

    restraints: list[Restraint] = dataClassField(default_factory=list)
    solver: RigidBodySolver = dataClassField(default_factory=RigidBodySolver)

    accelerationRelaxationFactor: PFloat = dataClassField(default_factory=lambda: PFloat('1.0'))   # v13 sixDoFRigidBodyMotion.C:131
    accelerationDampingFactor: PFloat = dataClassField(default_factory=lambda: PFloat('1.0'))

    @classmethod
    def fromElement(cls, e):
        mass = PFloat.fromElement(e.find('mass', namespaces=nsmap))

        centerOfMass = Vector.fromElement(e.find('centerOfMass', namespaces=nsmap))
        centerOfRotation = Vector.fromElement(e.find('centerOfRotation', namespaces=nsmap))

        oe = e.find('orientation', namespaces=nsmap)
        orientation =  [PFloat.fromElement(oe.find('r11', namespaces=nsmap)),
                        PFloat.fromElement(oe.find('r12', namespaces=nsmap)),
                        PFloat.fromElement(oe.find('r13', namespaces=nsmap)),
                        PFloat.fromElement(oe.find('r21', namespaces=nsmap)),
                        PFloat.fromElement(oe.find('r22', namespaces=nsmap)),
                        PFloat.fromElement(oe.find('r23', namespaces=nsmap)),
                        PFloat.fromElement(oe.find('r31', namespaces=nsmap)),
                        PFloat.fromElement(oe.find('r32', namespaces=nsmap)),
                        PFloat.fromElement(oe.find('r33', namespaces=nsmap))]
        me = e.find('momentOfInertia', namespaces=nsmap)
        momentOfInertia = [PFloat.fromElement(me.find('ixx', namespaces=nsmap)),
                           PFloat.fromElement(me.find('iyy', namespaces=nsmap)),
                           PFloat.fromElement(me.find('izz', namespaces=nsmap))]

        translationalConstraintType = TranslationalConstraintType(
            e.find('translationalConstraintType', namespaces=nsmap).text)
        rotationalConstraintType = RotationalConstraintType(
            e.find('rotationalConstraintType', namespaces=nsmap).text)

        direction = Vector.fromElement(e.find('direction', namespaces=nsmap))
        normal = Vector.fromElement(e.find('normal', namespaces=nsmap))
        axis = Vector.fromElement(e.find('axis', namespaces=nsmap))

        # Q-DMPHYS-10 (owner yes 2026-11-19): a stored limitAngle /
        # clockwise / counterclockwise element is ignored here (v13 never reads them,
        # axis.C:95); physics_notice names it when the project opens.

        useBoundaryOrientation = e.find('useBoundaryOrientation', namespaces=nsmap).text == 'true'

        coe = e.find('constraintOrientation', namespaces=nsmap)
        constraintOrientation = [PFloat.fromElement(coe.find('r11', namespaces=nsmap)),
                                 PFloat.fromElement(coe.find('r12', namespaces=nsmap)),
                                 PFloat.fromElement(coe.find('r13', namespaces=nsmap)),
                                 PFloat.fromElement(coe.find('r21', namespaces=nsmap)),
                                 PFloat.fromElement(coe.find('r22', namespaces=nsmap)),
                                 PFloat.fromElement(coe.find('r23', namespaces=nsmap)),
                                 PFloat.fromElement(coe.find('r31', namespaces=nsmap)),
                                 PFloat.fromElement(coe.find('r32', namespaces=nsmap)),
                                 PFloat.fromElement(coe.find('r33', namespaces=nsmap))]

        restraints = []
        for re_ in e.find('rigidBodyRestraints', namespaces=nsmap).findall('restraint', namespaces=nsmap):
            restraints.append(Restraint.fromElement(re_))
        restraints.sort(key=lambda r: r.order)

        solver = RigidBodySolver.fromElement(e.find('rigidBodySolverType', namespaces=nsmap))

        accelerationRelaxationFactor = PFloat.fromElement(e.find('accelerationRelaxationFactor', namespaces=nsmap))
        accelerationDampingFactor = PFloat.fromElement(e.find('accelerationDampingFactor', namespaces=nsmap))

        return RigidBodyMotion(
            mass=mass,
            centerOfMass=centerOfMass,
            centerOfRotation=centerOfRotation,
            orientation=orientation,
            momentOfInertia=momentOfInertia,
            translationalConstraintType=translationalConstraintType,
            rotationalConstraintType=rotationalConstraintType,
            direction=direction,
            normal=normal,
            axis=axis,
            # Q-DMPHYS-10 (owner yes 2026-11-19): limitAngle,
            # clockwise and counterclockwise are no model fields any more
            useBoundaryOrientation=useBoundaryOrientation,
            constraintOrientation=constraintOrientation,
            restraints=restraints, solver=solver,
            accelerationRelaxationFactor=accelerationRelaxationFactor,
            accelerationDampingFactor=accelerationDampingFactor)

    def toElement(self):
        return E('rigidBodyMotion',
                 self.mass.toElement('mass'),
                 self.centerOfMass.toElement('centerOfMass'),
                 self.centerOfRotation.toElement('centerOfRotation'),
                 E('orientation',
                    self.orientation[0].toElement('r11'),
                    self.orientation[1].toElement('r12'),
                    self.orientation[2].toElement('r13'),
                    self.orientation[3].toElement('r21'),
                    self.orientation[4].toElement('r22'),
                    self.orientation[5].toElement('r23'),
                    self.orientation[6].toElement('r31'),
                    self.orientation[7].toElement('r32'),
                    self.orientation[8].toElement('r33')),
                 E('momentOfInertia',
                    self.momentOfInertia[0].toElement('ixx'),
                    self.momentOfInertia[1].toElement('iyy'),
                    self.momentOfInertia[2].toElement('izz')),
                 E('translationalConstraintType', self.translationalConstraintType.value),
                 E('rotationalConstraintType', self.rotationalConstraintType.value),
                 self.direction.toElement('direction'),
                 self.normal.toElement('normal'),
                 self.axis.toElement('axis'),
                 # Q-DMPHYS-10 (owner yes 2026-11-19): limitAngle, clockwise and
                 # counterclockwise are not written (v13 axis.C:95 reads only axis); the XSD
                 # keeps them optional so an old project file stays valid
                 E('useBoundaryOrientation', self.useBoundaryOrientation),
                 E('constraintOrientation',
                    self.constraintOrientation[0].toElement('r11'),
                    self.constraintOrientation[1].toElement('r12'),
                    self.constraintOrientation[2].toElement('r13'),
                    self.constraintOrientation[3].toElement('r21'),
                    self.constraintOrientation[4].toElement('r22'),
                    self.constraintOrientation[5].toElement('r23'),
                    self.constraintOrientation[6].toElement('r31'),
                    self.constraintOrientation[7].toElement('r32'),
                    self.constraintOrientation[8].toElement('r33')),
                 E('rigidBodyRestraints', *[r.toElement('restraint') for r in self.restraints]),
                 self.solver.toElement(),
                 self.accelerationRelaxationFactor.toElement('accelerationRelaxationFactor'),
                 self.accelerationDampingFactor.toElement('accelerationDampingFactor'))


@dataclass(kw_only=True)
class MovingBoundaryEntry:
    uuid: UUID = dataClassField(default_factory=uuid4)
    boundary: str = '0'
    pointMotionType: PointMotionType = PointMotionType.FIXED

    useFixedNormal: bool = False
    normal: Vector = dataClassField(default_factory=Vector.yUnit)

    motionFunctions: list[MotionFunction] = dataClassField(default_factory=list)
    rigidBodyMotion: RigidBodyMotion = dataClassField(default_factory=RigidBodyMotion)
    displacement: PointDisplacementCoeffs = dataClassField(default_factory=PointDisplacementCoeffs)

    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        boundary = e.find('boundary', namespaces=nsmap).text
        pointMotionType = PointMotionType(e.find('pointMotionType', namespaces=nsmap).text)

        useFixedNormal = e.find('useFixedNormal', namespaces=nsmap).text == 'true'
        normal = Vector.fromElement(e.find('normal', namespaces=nsmap))

        motionFunctions = []
        for fe in e.find('motionFunctions', namespaces=nsmap).findall('motionFunction', namespaces=nsmap):
            motionFunctions.append(MotionFunction.fromElement(fe))
        motionFunctions.sort(key=lambda f: f.order)

        rigidBodyMotion = RigidBodyMotion.fromElement(
            e.find('rigidBodyMotion', namespaces=nsmap))

        de = e.find('displacementCoeffs', namespaces=nsmap)
        displacement = PointDisplacementCoeffs.fromElement(de) if de is not None else PointDisplacementCoeffs()

        return MovingBoundaryEntry(
            uuid=uuid, boundary=boundary, pointMotionType=pointMotionType,
            displacement=displacement,
            useFixedNormal=useFixedNormal,
            normal=normal,
            motionFunctions=motionFunctions,
            rigidBodyMotion=rigidBodyMotion)

    def toElement(self):
        element = E('boundary',  # one function: the address deriver reads this literal root

                 E('uuid', str(self.uuid)),
                 E('boundary', self.boundary),
                 E('pointMotionType', self.pointMotionType.value),
                 E('useFixedNormal', self.useFixedNormal),
                 self.normal.toElement('normal'),
                 E('motionFunctions', *[f.toElement() for f in self.motionFunctions]),
                 self.rigidBodyMotion.toElement())
        if self.pointMotionType in DISPLACEMENT_COEFF_TYPES:
            element.append(self.displacement.toElement('displacementCoeffs'))
        return element


# ---------------------------------------------------------------------------
# DMPHYS phase 3 (owner answer 2026-11-19): OpenFOAM 13 requires a six-DoF body's mass and
# momentOfInertia (sixDoFRigidBodyMotion.C:129-130, dict.lookup, no default), so FoamFlow keeps no
# default for them: a new Rigid Body Motion has no mass and no moments (None) until the user enters
# them; the project file stores them blank (inputOptionalNumberType). A stored value (an old
# project's 0) is kept as stored and refused at Save (solver_limits.motion_refusals).

_RBM_REQUIRED_MOMENTS = ('ixx', 'iyy', 'izz')
_rigid_body_motion_init_with_defaults = RigidBodyMotion.__init__


def _rigid_body_motion_init(self, *args, **kwargs):
    _rigid_body_motion_init_with_defaults(self, *args, **kwargs)
    if not args and 'mass' not in kwargs:
        self.mass = None
    if len(args) < 5 and 'momentOfInertia' not in kwargs:
        self.momentOfInertia = [None, None, None]


RigidBodyMotion.__init__ = _rigid_body_motion_init

_rigid_body_motion_from_element = RigidBodyMotion.fromElement.__func__
_rigid_body_motion_to_element = RigidBodyMotion.toElement


def _blank_text(e) -> bool:
    return e is not None and not (e.text or '').strip()


def _rigid_body_motion_from_blank(cls, e):
    import copy
    blanks = {}
    me = e.find('mass', namespaces=nsmap)
    ie = e.find('momentOfInertia', namespaces=nsmap)
    if _blank_text(me) or (ie is not None and any(_blank_text(ie.find(t, namespaces=nsmap))
                                                   for t in _RBM_REQUIRED_MOMENTS)):
        e = copy.deepcopy(e)
        if _blank_text(me := e.find('mass', namespaces=nsmap)):
            me.text, blanks['mass'] = '0', True
        ie = e.find('momentOfInertia', namespaces=nsmap)
        for i, tag in enumerate(_RBM_REQUIRED_MOMENTS):
            if _blank_text(te := ie.find(tag, namespaces=nsmap) if ie is not None else None):
                te.text, blanks[i] = '0', True
    rbm = _rigid_body_motion_from_element(cls, e)
    if blanks.pop('mass', False):
        rbm.mass = None
    for i in blanks:
        rbm.momentOfInertia[i] = None
    return rbm


RigidBodyMotion.fromElement = classmethod(_rigid_body_motion_from_blank)


def _rigid_body_motion_to_blank(self):
    mass, moments = self.mass, list(self.momentOfInertia)
    try:
        if mass is None:
            self.mass = PFloat('0')
        self.momentOfInertia = [PFloat('0') if m is None else m for m in moments]
        element = _rigid_body_motion_to_element(self)
    finally:
        self.mass, self.momentOfInertia = mass, moments
    if mass is None:
        element.find('mass', namespaces=nsmap).text = ''
    for i, tag in enumerate(_RBM_REQUIRED_MOMENTS):
        if moments[i] is None:
            element.find('momentOfInertia', namespaces=nsmap).find(tag, namespaces=nsmap).text = ''
    return element


RigidBodyMotion.toElement = _rigid_body_motion_to_blank

# The wrapped __init__ keeps the dataclass signature (inspect follows __wrapped__).
import functools as _functools  # noqa: E402
_functools.update_wrapper(_rigid_body_motion_init, _rigid_body_motion_init_with_defaults)


# ---------------------------------------------------------------------------
# Q-DMPHYS-10 (owner yes 2026-11-19): limitAngle, clockwise and counterclockwise are no model
# fields: OpenFOAM 13's axis constraint reads only ``axis`` (sixDoFRigidBodyMotion/constraints/
# axis/axis.C:95). An old project's stored elements are read and ignored; the names of those
# present are kept on the object (``ignoredStoredElements``); the open notice reads the project file
# (solver_limits.ignored_axis_limits).
# The next Save writes the rigid body without them.
IGNORED_AXIS_LIMIT_ELEMENTS = ('limitAngle', 'clockwise', 'counterclockwise')
_rigid_body_motion_from_element_noting = RigidBodyMotion.fromElement.__func__


def _rigid_body_motion_from_element_ignoring(cls, e):
    rbm = _rigid_body_motion_from_element_noting(cls, e)
    rbm.ignoredStoredElements = tuple(n for n in IGNORED_AXIS_LIMIT_ELEMENTS
                                      if e.find(n, namespaces=nsmap) is not None)
    return rbm


RigidBodyMotion.fromElement = classmethod(_rigid_body_motion_from_element_ignoring)
