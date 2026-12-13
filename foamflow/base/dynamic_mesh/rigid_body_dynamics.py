#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from dataclasses import field as dataClassField
from enum import Enum
from uuid import UUID, uuid4

from bidict import bidict

from foamflow.base.base import Function1Scalar
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodySolver
from foamflow.base.dynamic_mesh.restraint import Restraint
from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat


class JointType(Enum):
    PRISMATIC  = 'prismatic'
    REVOLUTE   = 'revolute'
    SPHERICAL  = 'spherical'
    ROTATING   = 'rotating'      # prescribed rotation about `axis`; the rate follows `motion` (OpenFOAM 13 `rotating`)
    FLOATING   = 'floating'   # joints/floating/floatingJoint.C: Pxyz + Rzyx, no coefficients
    RIGID      = 'rigid'      # joints/rigid/rigid.C:62-66: no degree of freedom, no keys
    # joints/function/function.C:56-57 and functionDot/functionDot.C:56-57: no degree of freedom; the
    # position follows `function` (Function1<scalar>) of the parent joint's position (function) or rate
    # (functionDot); `delta` (default rootSmall) is the step of its derivative
    FUNCTION     = 'function'
    FUNCTION_DOT = 'functionDot'


class BodyType(Enum):
    """rigidBody::New run-time selection (bodies/*/*.C addToRunTimeSelectionTable)."""
    RIGID_BODY    = 'rigidBody'      # mass, centreOfMass, inertia
    CUBOID        = 'cuboid'         # mass, centreOfMass, L (cuboidI.H:70-73)
    SPHERE        = 'sphere'         # mass, centreOfMass, radius (sphereI.H:60-63)
    MASSLESS_BODY = 'masslessBody'   # nothing (masslessBodyI.H)


@dataclass
class Joint:
    jointType: JointType

    direction: Vector = dataClassField(default_factory=Vector.xUnit)
    axis: Vector = dataClassField(default_factory=Vector.zUnit)
    # ROTATING only: the angular rate in rad/s as a function of time (see remesh/motion_input.py for the kinds)
    motion: dict = dataClassField(default_factory=lambda: {'type': 'constant', 'value': 1.0})
    # FUNCTION / FUNCTION_DOT only: the function of the parent joint's position (or rate), and `delta`
    # ('' = OpenFOAM's default rootSmall)
    function: Function1Scalar | None = None
    delta: str = ''

    @classmethod
    def fromElement(cls, e):
        jointType = JointType(e.find('jointType', namespaces=nsmap).text)
        direction = Vector.fromElement(e.find('direction', namespaces=nsmap))
        axis = Vector.fromElement(e.find('axis', namespaces=nsmap))
        if jointType in (JointType.FUNCTION, JointType.FUNCTION_DOT):
            fe = e.find('function', namespaces=nsmap)
            return Joint(jointType=jointType, direction=direction, axis=axis,
                         function=Function1Scalar.fromElement(fe) if fe is not None else None,
                         delta=e.findtext('delta', default='', namespaces=nsmap) or '')

        mot = e.find('motion', namespaces=nsmap)
        if mot is not None and mot.text:
            import json
            return Joint(jointType=jointType, direction=direction, axis=axis, motion=json.loads(mot.text))
        return Joint(jointType=jointType, direction=direction, axis=axis)

    def toElement(self, tag):
        if self.jointType == JointType.ROTATING:
            import json
            return E(tag,
                     E('jointType', self.jointType.value),
                     self.direction.toElement('direction'),
                     self.axis.toElement('axis'),
                     E('motion', json.dumps(self.motion)))
        if self.jointType in (JointType.FUNCTION, JointType.FUNCTION_DOT):
            element = E(tag,
                        E('jointType', self.jointType.value),
                        self.direction.toElement('direction'),
                        self.axis.toElement('axis'))
            if self.function is not None:
                element.append(self.function.toElement('function'))
            if self.delta:
                element.append(E('delta', self.delta))
            return element
        return E(tag,
                 E('jointType', self.jointType.value),
                 self.direction.toElement('direction'),
                 self.axis.toElement('axis'))


@dataclass(kw_only=True)
class Body:
    uuid: UUID = dataClassField(default_factory=uuid4)
    name: str
    parent: UUID

    mass: PFloat = dataClassField(default_factory=lambda: PFloat('0'))

    centerOfMass: Vector = dataClassField(default_factory=Vector.zero)
    localOrigin: Vector = dataClassField(default_factory=Vector.zero)

    orientation: list[PFloat] = dataClassField(default_factory=lambda: [PFloat('1'), PFloat('0'), PFloat('0'),
                                                                        PFloat('0'), PFloat('1'), PFloat('0'),
                                                                        PFloat('0'), PFloat('0'), PFloat('1')])
    momentOfInertia: list[PFloat] = dataClassField(default_factory=lambda: [PFloat('1'), PFloat('0'), PFloat('0'),
                                                                        PFloat('1'), PFloat('0'), PFloat('1')])

    boundaries: list[str] = dataClassField(default_factory=list)
    joints: list[Joint] = dataClassField(default_factory=list)
    restraints: list[Restraint] = dataClassField(default_factory=list)

    deformationOffset: PFloat = dataClassField(default_factory=lambda: PFloat('0'))
    deformationDistance: PFloat = dataClassField(default_factory=lambda: PFloat('0'))

    # Optional v13 body types and merging; all default to the historical rigidBody.
    bodyType: BodyType = BodyType.RIGID_BODY
    cuboidSize: Vector = dataClassField(default_factory=lambda: Vector(PFloat('1'), PFloat('1'), PFloat('1')))
    sphereRadius: PFloat = dataClassField(default_factory=lambda: PFloat('1'))
    # rigidBodyModel.C:186-192: `mergeWith <body>` replaces `parent` + `joint`.
    mergeWith: UUID = UUID(int=0)
    wizardShape: dict | None = None     # DMPHYS item 4: see the module tail
    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        name = e.find('name', namespaces=nsmap).text or ''  # D-DM3: '' written, '' read
        parent = UUID(e.find('parent', namespaces=nsmap).text)

        mass = PFloat.fromElement(e.find('mass', namespaces=nsmap))

        centerOfMass = Vector.fromElement(e.find('centerOfMass', namespaces=nsmap))
        localOrigin = Vector.fromElement(e.find('localOrigin', namespaces=nsmap))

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
                           PFloat.fromElement(me.find('ixy', namespaces=nsmap)),
                           PFloat.fromElement(me.find('ixz', namespaces=nsmap)),
                           PFloat.fromElement(me.find('iyy', namespaces=nsmap)),
                           PFloat.fromElement(me.find('iyz', namespaces=nsmap)),
                           PFloat.fromElement(me.find('izz', namespaces=nsmap))]

        boundariesText = e.find('boundaries', namespaces=nsmap).text or ''
        boundaries: list[str] = boundariesText.split() if boundariesText.strip() else []

        joints = []
        jointsElement = e.find('joints', namespaces=nsmap)
        for je in jointsElement.findall('joint', namespaces=nsmap):
            joints.append(Joint.fromElement(je))

        restraints = []
        for re_ in e.find('rigidBodyRestraints', namespaces=nsmap).findall('restraint', namespaces=nsmap):
            restraints.append(Restraint.fromElement(re_))
        restraints.sort(key=lambda r: r.order)

        deformationOffset = PFloat.fromElement(e.find('deformationOffset', namespaces=nsmap))
        deformationDistance = PFloat.fromElement(e.find('deformationDistance', namespaces=nsmap))

        bodyType = BodyType.RIGID_BODY
        cuboidSize = Vector(PFloat('1'), PFloat('1'), PFloat('1'))
        sphereRadius = PFloat('1')
        mergeWith = UUID(int=0)
        if (be_ := e.find('bodyType', namespaces=nsmap)) is not None:
            bodyType = BodyType(be_.text)
        if (be_ := e.find('cuboidSize', namespaces=nsmap)) is not None:
            cuboidSize = Vector.fromElement(be_)
        if (be_ := e.find('sphereRadius', namespaces=nsmap)) is not None:
            sphereRadius = PFloat.fromElement(be_)
        if (be_ := e.find('mergeWith', namespaces=nsmap)) is not None:
            mergeWith = UUID(be_.text)

        return Body(uuid=uuid, name=name, parent=parent,
                    bodyType=bodyType, cuboidSize=cuboidSize, sphereRadius=sphereRadius,
                    mergeWith=mergeWith,
                    mass=mass,
                    centerOfMass=centerOfMass,
                    localOrigin=localOrigin,
                    orientation=orientation,
                    momentOfInertia=momentOfInertia,
                    boundaries=boundaries,
                    joints=joints,
                    restraints=restraints,
                    deformationOffset=deformationOffset,
                    deformationDistance=deformationDistance)

    def toElement(self, tag):
        element = self._toElement(tag)
        if self.bodyType != BodyType.RIGID_BODY:
            element.append(E('bodyType', self.bodyType.value))
            if self.bodyType == BodyType.CUBOID:
                element.append(self.cuboidSize.toElement('cuboidSize'))
            elif self.bodyType == BodyType.SPHERE:
                element.append(self.sphereRadius.toElement('sphereRadius'))
        if self.mergeWith != UUID(int=0):
            element.append(E('mergeWith', str(self.mergeWith)))
        if self.wizardShape:
            element.append(E('wizardShape', E('shape', self.wizardShape['shape']),
                             E('dimensions', ' '.join(str(d) for d in self.wizardShape['dims'])),
                             E('axis', self.wizardShape.get('axis', 'x'))))
        return element

    def _toElement(self, tag):
        return E(tag,
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('parent', str(self.parent)),
                 self.mass.toElement('mass'),
                 self.centerOfMass.toElement('centerOfMass'),
                 self.localOrigin.toElement('localOrigin'),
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
                    self.momentOfInertia[1].toElement('ixy'),
                    self.momentOfInertia[2].toElement('ixz'),
                    self.momentOfInertia[3].toElement('iyy'),
                    self.momentOfInertia[4].toElement('iyz'),
                    self.momentOfInertia[5].toElement('izz')),
                 E('boundaries', ' '.join(self.boundaries)),
                 E('joints', *[j.toElement('joint') for j in self.joints]),
                 E('rigidBodyRestraints', *[r.toElement('restraint') for r in self.restraints]),
                 self.deformationOffset.toElement('deformationOffset'),
                 self.deformationDistance.toElement('deformationDistance'))

    def processMeshUpdate(self, oldBoundaries: bidict[str, str], newBoundaries: bidict[str, str]):
        boundaries: list[str] = []
        for boundary in self.boundaries:
            name = oldBoundaries.inverse[boundary]
            if name in newBoundaries:
                boundaries.append(newBoundaries[name])

        self.boundaries = boundaries


@dataclass
class RigidBodyDynamics:
    solver: RigidBodySolver = dataClassField(default_factory=RigidBodySolver)
    accelerationRelaxationFactor: PFloat = dataClassField(default_factory=lambda: PFloat('1.0'))   # v13 rigidBodyMotion.C:65,89
    accelerationDampingFactor: PFloat = dataClassField(default_factory=lambda: PFloat('1.0'))
    bodies: list[Body] = dataClassField(default_factory=list)
    # rigidBodyMeshMotion.C:183-190 `ramp` Function1<scalar> (default OneConstant, so None
    # writes nothing) and :118 `pointZones` (default empty).
    ramp: Function1Scalar | None = None
    pointZones: list[str] = dataClassField(default_factory=list)
    # rigidBodyMeshMotionSolver.C:113-124 (TypeName "rigidBodyMotionSolver"): the mesh follows a
    # displacement motion solver read from `meshSolver` instead of the distance interpolation.
    # '' = rigidBodyMotion (interpolation); otherwise the meshSolver's motionSolver type.
    meshSolver: str = ''
    meshSolverDiffusivity: str = 'inverseDistance'

    @classmethod
    def fromElement(cls, e):
        solver = RigidBodySolver.fromElement(e.find('rigidBodySolverType', namespaces=nsmap))
        accelerationRelaxationFactor = PFloat.fromElement(e.find('accelerationRelaxationFactor', namespaces=nsmap))
        accelerationDampingFactor = PFloat.fromElement(e.find('accelerationDampingFactor', namespaces=nsmap))

        bodies = []
        bodiesElement = e.find('bodies', namespaces=nsmap)
        for be in bodiesElement.findall('body', namespaces=nsmap):
            bodies.append(Body.fromElement(be))

        return RigidBodyDynamics(
            solver=solver,
            accelerationRelaxationFactor=accelerationRelaxationFactor,
            accelerationDampingFactor=accelerationDampingFactor,
            bodies=bodies,
            ramp=(Function1Scalar.fromElement(e.find('ramp', namespaces=nsmap))
                  if e.find('ramp', namespaces=nsmap) is not None else None),
            pointZones=((e.find('pointZones', namespaces=nsmap).text or '').split()
                        if e.find('pointZones', namespaces=nsmap) is not None else []),
            meshSolver=e.findtext('meshSolver', default='', namespaces=nsmap) or '',
            meshSolverDiffusivity=(e.findtext('meshSolverDiffusivity', default='', namespaces=nsmap)
                                   or 'inverseDistance'))

    def toElement(self):
        bodiesElement = E('bodies')
        for b in self.bodies:
            bodiesElement.append(b.toElement('body'))

        element = E('rigidBodyDynamics',
                    self.solver.toElement(),
                    self.accelerationRelaxationFactor.toElement('accelerationRelaxationFactor'),
                    self.accelerationDampingFactor.toElement('accelerationDampingFactor'))
        if self.ramp is not None:
            element.append(self.ramp.toElement('ramp'))
        if self.pointZones:
            element.append(E('pointZones', ' '.join(self.pointZones)))
        if self.meshSolver:
            element.append(E('meshSolver', self.meshSolver))
            element.append(E('meshSolverDiffusivity', self.meshSolverDiffusivity))
        element.append(bodiesElement)
        return element


# DMPHYS item 4 (owner-approved 2026-11-19), at the module tail so no register-cited line moves
# (FF-H712): a rigidBody the Guided Rigid Body wizard made from a cylinder (OpenFOAM 13 has no
# cylinder body type) keeps the shape it was made from, ``{'shape': 'cylinder', 'dims': [A, B, C]
# (texts as typed), 'axis': 'x' | 'y' | 'z'}``, so a later mass edit recomputes the inertia
# (commands/dynamic_mesh/rbd_rules.apply_body); stored as the optional <wizardShape> element.
_Body_fromElement_without_shape = Body.fromElement.__func__


def _Body_fromElement(cls, e):
    body = _Body_fromElement_without_shape(cls, e)
    se = e.find('wizardShape', namespaces=nsmap)
    if se is not None:
        body.wizardShape = {'shape': se.findtext('shape', default='', namespaces=nsmap) or '',
                            'dims': (se.findtext('dimensions', default='', namespaces=nsmap) or '').split(),
                            'axis': se.findtext('axis', default='x', namespaces=nsmap) or 'x'}
    return body


_Body_fromElement.__wrapped__ = _Body_fromElement_without_shape
Body.fromElement = classmethod(_Body_fromElement)


# DMPHYS phase 4, Q-DMPHYS-12 (2026-11-19), at the module tail (FF-H712: :101 is cited): a body
# the user has not given a mass or an inertia yet (rbd_rules.new_body: OpenFOAM 13 reads both with
# no default, rigidBodyInertiaI.H:67, :69) holds None; the project file stores it blank
# (inputOptionalNumberType), as the six-DoF mass (moving_boundary.py).
_BODY_INERTIA_TAGS = ('ixx', 'ixy', 'ixz', 'iyy', 'iyz', 'izz')
_Body_toElement_entered = Body._toElement


def _Body_toElement_blank(self, tag):
    mass, moments = self.mass, list(self.momentOfInertia)
    try:
        if mass is None:
            self.mass = PFloat('0')
        self.momentOfInertia = [PFloat('0') if m is None else m for m in moments]
        element = _Body_toElement_entered(self, tag)
    finally:
        self.mass, self.momentOfInertia = mass, moments
    if mass is None:
        element.find('mass', namespaces=nsmap).text = ''
    for i, name in enumerate(_BODY_INERTIA_TAGS):
        if moments[i] is None:
            element.find('momentOfInertia', namespaces=nsmap).find(name, namespaces=nsmap).text = ''
    return element


_Body_toElement_blank.__wrapped__ = _Body_toElement_entered
Body._toElement = _Body_toElement_blank
_Body_fromElement_entered = Body.fromElement.__func__


def _Body_fromElement_blank(cls, e):
    import copy

    def _blank(x):
        return x is not None and not (x.text or '').strip()

    me = e.find('mass', namespaces=nsmap)
    ie = e.find('momentOfInertia', namespaces=nsmap)
    blanks = {'mass': _blank(me)}
    if ie is not None:
        blanks.update({i: _blank(ie.find(t, namespaces=nsmap)) for i, t in enumerate(_BODY_INERTIA_TAGS)})
    if not any(blanks.values()):
        return _Body_fromElement_entered(cls, e)
    e = copy.deepcopy(e)
    if blanks['mass']:
        e.find('mass', namespaces=nsmap).text = '0'
    ie = e.find('momentOfInertia', namespaces=nsmap)
    for i, t in enumerate(_BODY_INERTIA_TAGS):
        if blanks.get(i):
            ie.find(t, namespaces=nsmap).text = '0'
    body = _Body_fromElement_entered(cls, e)
    if blanks['mass']:
        body.mass = None
    for i in range(6):
        if blanks.get(i):
            body.momentOfInertia[i] = None
    return body


_Body_fromElement_blank.__wrapped__ = _Body_fromElement_entered
Body.fromElement = classmethod(_Body_fromElement_blank)
