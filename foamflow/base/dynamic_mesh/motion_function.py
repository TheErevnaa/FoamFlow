#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from dataclasses import field as dataClassField
from enum import Enum
from uuid import UUID, uuid4

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat


class MotionFunctionType(Enum):
    ROTATION              = 'rotation'
    ROTATING_OSCILLATION  = 'rotatingOscillation'
    LINEAR_TRANSLATION    = 'linearTranslation'
    LINEAR_OSCILLATION    = 'linearOscillation'
    MANUAL_POSITION       = 'manualPosition'
    SDA                   = 'sda'  # Ship Design Analysis (roll/sway/heave), OpenFOAM solidBodyMotionFunction SDA
    SIX_DOF_MOTION        = 'sixDoFMotion'  # prescribed 6-DoF from tabulated translation/rotation


@dataclass
class SDAParameters:
    """Parameters of the OpenFOAM 'SDA' solidBodyMotionFunction
    (cf. tutorials/incompressibleVoF/sloshingTank2D). CofG is taken from
    MotionFunction.origin."""
    scaleRatio:  float = 50.0     # 'lambda' — model-scale ratio
    rollAmax:    float = 0.0      # maximum roll amplitude [rad]
    rollAmin:    float = 0.0      # minimum roll amplitude [rad]
    heaveA:      float = 0.0      # heave amplitude [m]
    swayA:       float = 0.0      # sway amplitude [m]
    Q:           float = 2.0      # damping coefficient
    Tp:          float = 0.0      # time period for liquid [s]
    Tpn:         float = 0.0      # natural period of ship [s]
    dTi:         float = 0.0      # reference time step [s]
    dTp:         float = 0.0      # incremental change in Tp [s]

    _FIELDS = ('scaleRatio', 'rollAmax', 'rollAmin', 'heaveA', 'swayA', 'Q', 'Tp', 'Tpn', 'dTi', 'dTp')

    @classmethod
    def fromElement(cls, e):
        if e is None:  # configurations saved before SDA support
            return SDAParameters()
        kwargs = {}
        for name in cls._FIELDS:
            child = e.find(name, namespaces=nsmap)
            if child is not None and child.text:
                kwargs[name] = float(child.text)
        return SDAParameters(**kwargs)

    def toElement(self):
        return E('sda', *[E(name, str(getattr(self, name))) for name in self._FIELDS])


@dataclass
class SixDoFMotionParameters:
    """Parameters of the OpenFOAM `sixDoFMotion` solidBodyMotionFunction
    (cf. tutorials/incompressibleVoF/sloshingTank3D6DoF).

    sixDoFMotion::read builds `translation` and `rotation` as Function1<vector>
    entries — in the tutorials a `table` reading two columns of a shared data
    file — and looks CofG up directly. CofG is taken from MotionFunction.origin,
    matching the SDA and manual-position conventions."""
    translationFile:    str = ''
    translationColumns: str = '0 1'
    rotationFile:       str = ''
    rotationColumns:    str = '0 2'

    _FIELDS = ('translationFile', 'translationColumns',
               'rotationFile', 'rotationColumns')

    @classmethod
    def fromElement(cls, e):
        if e is None:  # configurations saved before sixDoFMotion support
            return SixDoFMotionParameters()
        kwargs = {}
        for name in cls._FIELDS:
            child = e.find(name, namespaces=nsmap)
            if child is not None and child.text:
                kwargs[name] = child.text
        return SixDoFMotionParameters(**kwargs)

    def toElement(self):
        return E('sixDoF', *[E(name, str(getattr(self, name))) for name in self._FIELDS])


@dataclass
class Positions:
    t:     list[float] = dataClassField(default_factory=list)
    surge: list[float] = dataClassField(default_factory=list)
    sway:  list[float] = dataClassField(default_factory=list)
    heave: list[float] = dataClassField(default_factory=list)
    roll:  list[float] = dataClassField(default_factory=list)
    pitch: list[float] = dataClassField(default_factory=list)
    yaw:   list[float] = dataClassField(default_factory=list)

    @classmethod
    def fromElement(cls, e):
        def parse(name):
            text = e.find(name, namespaces=nsmap).text or ''
            return [float(v) for v in text.split()]

        return Positions(t=parse('t'), surge=parse('surge'), sway=parse('sway'),
                         heave=parse('heave'), roll=parse('roll'),
                         pitch=parse('pitch'), yaw=parse('yaw'))

    def toElement(self):
        def joinFloats(values):
            return ' '.join(str(v) for v in values)

        return E('positions',
                 E('t', joinFloats(self.t)),
                 E('surge', joinFloats(self.surge)),
                 E('sway', joinFloats(self.sway)),
                 E('heave', joinFloats(self.heave)),
                 E('roll', joinFloats(self.roll)),
                 E('pitch', joinFloats(self.pitch)),
                 E('yaw', joinFloats(self.yaw)))

    @classmethod
    def fromRows(cls, rows: list[list[float]]):
        columns = [list(c) for c in zip(*rows)] if rows else [[]] * 7
        return Positions(t=columns[0], surge=columns[1], sway=columns[2], heave=columns[3],
                         roll=columns[4], pitch=columns[5], yaw=columns[6])

    def toRows(self) -> list[list[float]]:
        return [list(r) for r in zip(self.t, self.surge, self.sway, self.heave,
                                     self.roll, self.pitch, self.yaw)]


@dataclass
class OmegaFunction:
    """OpenFOAM Function1 omega for rotatingMotion."""
    functionType: str = 'none'
    values: list[list[float]] = dataClassField(default_factory=list)
    value: PFloat = dataClassField(default_factory=lambda: PFloat('0'))

    @property
    def enabled(self) -> bool:
        return self.functionType != 'none'

    @classmethod
    def fromElement(cls, e):
        if e is None:
            return OmegaFunction()
        functionType = e.findtext('functionType', default='none', namespaces=nsmap) or 'none'
        values = []
        valuesEl = e.find('values', namespaces=nsmap)
        if valuesEl is not None and valuesEl.text:
            tokens = valuesEl.text.split()
            for i in range(0, len(tokens), 2):
                if i + 1 < len(tokens):
                    values.append([float(tokens[i]), float(tokens[i + 1])])
        valueEl = e.find('value', namespaces=nsmap)
        value = PFloat.fromElement(valueEl) if valueEl is not None else PFloat('0')
        return OmegaFunction(functionType=functionType, values=values, value=value)

    def toElement(self):
        values = ' '.join(f'{row[0]} {row[1]}' for row in self.values)
        return E('omegaFunction',
                 E('functionType', self.functionType),
                 E('values', values),
                 self.value.toElement('value'))


@dataclass(kw_only=True)
class MotionFunction:
    uuid: UUID = dataClassField(default_factory=uuid4)
    order: int
    functionType: MotionFunctionType

    origin: Vector = dataClassField(default_factory=Vector.zero)
    axis: Vector = dataClassField(default_factory=Vector.zUnit)
    rpm: PFloat = dataClassField(default_factory=lambda: PFloat('0'))
    omegaFunction: OmegaFunction = None

    velocity: Vector = dataClassField(default_factory=Vector.zero)
    angularAmplitude: Vector = dataClassField(default_factory=Vector.zero)
    linearAmplitude: Vector = dataClassField(default_factory=Vector.zero)

    frequency: PFloat = dataClassField(default_factory=lambda: PFloat('0'))

    positions: Positions = None

    sda: SDAParameters = None

    sixDoF: SixDoFMotionParameters = None

    def __post_init__(self):
        if self.positions is None:
            self.positions = Positions()
        if self.sda is None:
            self.sda = SDAParameters()
        if self.sixDoF is None:
            self.sixDoF = SixDoFMotionParameters()
        if self.omegaFunction is None:
            self.omegaFunction = OmegaFunction()

    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        order = int(e.find('order', namespaces=nsmap).text)
        functionType = MotionFunctionType(e.find('functionType', namespaces=nsmap).text)

        origin = Vector.fromElement(e.find('origin', namespaces=nsmap))
        axis = Vector.fromElement(e.find('axis', namespaces=nsmap))
        rpm = PFloat.fromElement(e.find('rpm', namespaces=nsmap))
        omegaFunction = OmegaFunction.fromElement(e.find('omegaFunction', namespaces=nsmap))

        velocity = Vector.fromElement(e.find('velocity', namespaces=nsmap))
        angularAmplitude = Vector.fromElement(e.find('angularAmplitude', namespaces=nsmap))
        linearAmplitude = Vector.fromElement(e.find('linearAmplitude', namespaces=nsmap))

        frequency = PFloat.fromElement(e.find('frequency', namespaces=nsmap))

        positions = Positions.fromElement(e.find('positions', namespaces=nsmap))

        sda = SDAParameters.fromElement(e.find('sda', namespaces=nsmap))

        sixDoF = SixDoFMotionParameters.fromElement(e.find('sixDoF', namespaces=nsmap))

        return MotionFunction(uuid=uuid, order=order, functionType=functionType,
                              origin=origin,
                              axis=axis,
                              rpm=rpm,
                              omegaFunction=omegaFunction,
                              velocity=velocity,
                              angularAmplitude=angularAmplitude,
                              linearAmplitude=linearAmplitude,
                              frequency=frequency,
                              positions=positions,
                              sda=sda,
                              sixDoF=sixDoF)

    def toElement(self):
        return E('motionFunction',
                 E('uuid', str(self.uuid)),
                 E('order', str(self.order)),
                 E('functionType', self.functionType.value),
                 self.origin.toElement('origin'),
                 self.axis.toElement('axis'),
                 self.rpm.toElement('rpm'),
                 self.omegaFunction.toElement(),
                 self.velocity.toElement('velocity'),
                 self.angularAmplitude.toElement('angularAmplitude'),
                 self.linearAmplitude.toElement('linearAmplitude'),
                 self.frequency.toElement('frequency'),
                 self.positions.toElement(),
                 self.sda.toElement(),
                 self.sixDoF.toElement())
