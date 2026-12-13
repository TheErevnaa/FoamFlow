# -*- coding: utf-8 -*-
"""Coefficients of the v13 pointDisplacement patch fields that are not solid-body motions
(BFS-013, MA-045). Every leaf is optional in the XML and falls back to the default here.

src/fvMotionSolver/pointPatchFields/derived:
  oscillatingDisplacement      amplitude (vector), omega (rad/s)            C:48-49
  angularOscillatingDisplacement  axis, origin, angle0, amplitude (rad), omega, p0 (optional)  C:48-52,59
  waveDisplacement             amplitude, omega, waveNumber (default 0), startRamp / endRamp /
                               timeRamp (Function1, default 1)              C:44-75
  surfaceSlipDisplacement      geometry (subDict), projectMode, projectDirection,
                               wedgePlane (default -1), frozenPointsZone (default none)  C:310-314
"""

from dataclasses import dataclass
from dataclasses import field as dataClassField
from enum import Enum

from foamflow.base.base import Function1Scalar
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat


class ProjectMode(Enum):
    NEAREST = 'nearest'
    POINT_NORMAL = 'pointNormal'
    FIXED_NORMAL = 'fixedNormal'


_RAMPS = ('startRamp', 'endRamp', 'timeRamp')


@dataclass
class PointDisplacementCoeffs:
    amplitude: Vector = dataClassField(default_factory=Vector.zero)
    omega: PFloat = dataClassField(default_factory=lambda: PFloat('0'))

    # angularOscillatingDisplacement
    axis: Vector = dataClassField(default_factory=Vector.zUnit)
    origin: Vector = dataClassField(default_factory=Vector.zero)
    angle0: PFloat = dataClassField(default_factory=lambda: PFloat('0'))
    angularAmplitude: PFloat = dataClassField(default_factory=lambda: PFloat('0'))

    # waveDisplacement
    waveNumber: Vector = dataClassField(default_factory=Vector.zero)
    startRamp: Function1Scalar | None = None
    endRamp: Function1Scalar | None = None
    timeRamp: Function1Scalar | None = None

    # surfaceSlipDisplacement; geometry is the `geometry` sub-dictionary as JSON text
    projectMode: ProjectMode = ProjectMode.NEAREST
    projectDirection: Vector = dataClassField(default_factory=Vector.zUnit)
    geometry: str = '{}'
    wedgePlane: int = -1
    frozenPointsZone: str = ''

    @classmethod
    def fromElement(cls, e):
        c = cls()

        def find(tag):
            return e.find(tag, namespaces=nsmap)

        for tag in ('amplitude', 'axis', 'origin', 'waveNumber', 'projectDirection'):
            if (el := find(tag)) is not None:
                setattr(c, tag, Vector.fromElement(el))
        for tag, attr in (('omega', 'omega'), ('angle0', 'angle0'), ('angularAmplitude', 'angularAmplitude')):
            if (el := find(tag)) is not None:
                setattr(c, attr, PFloat.fromElement(el))
        for tag in _RAMPS:
            if (el := find(tag)) is not None:
                setattr(c, tag, Function1Scalar.fromElement(el))
        if (el := find('projectMode')) is not None:
            c.projectMode = ProjectMode(el.text)
        if (el := find('geometry')) is not None:
            c.geometry = el.text or '{}'
        if (el := find('wedgePlane')) is not None:
            c.wedgePlane = int(el.text)
        if (el := find('frozenPointsZone')) is not None:
            c.frozenPointsZone = el.text or ''
        return c

    def _same(self, d, name):
        mine, theirs = getattr(self, name), getattr(d, name)
        if isinstance(mine, Vector):
            return mine.toFloatList() == theirs.toFloatList()
        return float(mine) == float(theirs)

    def toElement(self, tag):
        """Leaves that equal their default are left out; the order is the XSD sequence."""
        d = type(self)()
        out = E(tag)
        if not self._same(d, 'amplitude'):
            out.append(self.amplitude.toElement('amplitude'))
        if not self._same(d, 'omega'):
            out.append(self.omega.toElement('omega'))
        if not self._same(d, 'axis'):
            out.append(self.axis.toElement('axis'))
        if not self._same(d, 'origin'):
            out.append(self.origin.toElement('origin'))
        if not self._same(d, 'angle0'):
            out.append(self.angle0.toElement('angle0'))
        if not self._same(d, 'angularAmplitude'):
            out.append(self.angularAmplitude.toElement('angularAmplitude'))
        if not self._same(d, 'waveNumber'):
            out.append(self.waveNumber.toElement('waveNumber'))
        if self.startRamp is not None:
            out.append(self.startRamp.toElement('startRamp'))
        if self.endRamp is not None:
            out.append(self.endRamp.toElement('endRamp'))
        if self.timeRamp is not None:
            out.append(self.timeRamp.toElement('timeRamp'))
        if self.projectMode != d.projectMode:
            out.append(E('projectMode', self.projectMode.value))
        if self.projectDirection.toFloatList() != d.projectDirection.toFloatList():
            out.append(self.projectDirection.toElement('projectDirection'))
        if self.geometry.strip() not in ('', '{}'):
            out.append(E('geometry', self.geometry))
        if self.wedgePlane != d.wedgePlane:
            out.append(E('wedgePlane', str(self.wedgePlane)))
        if self.frozenPointsZone:
            out.append(E('frozenPointsZone', self.frozenPointsZone))
        return out
