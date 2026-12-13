#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Model for the OpenFOAM v13 ``multiValveEngine`` mover (Layer-1 authoring).

Generic "prescribed reciprocating components" representation: N moving
components, each a set of patches translating along an axis according to a
1-D motion law (crank-connecting-rod or a time->lift table). One component is
the piston; the rest are valves. The writer maps this to the v13
``mover { type multiValveEngine; piston{} valves{} }`` structure.

Patches are stored as plain mesh patch names (strings): engine meshes carry
interface/sliding patches that are not GUI boundary conditions, so names are the
robust currency here.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dataClassField
from enum import Enum

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat


def _axis(x='0', y='0', z='1') -> Vector:
    return Vector(PFloat(str(x)), PFloat(str(y)), PFloat(str(z)))


class MotionLawType(Enum):
    CRANK_CONNECTING_ROD = 'crankConnectingRodMotion'
    TABLE                = 'table'


@dataclass
class MotionLaw:
    lawType: MotionLawType = MotionLawType.TABLE
    # crankConnectingRodMotion
    conRodLength: str = ''     # Q-DMPHYS-16: no default (crankConnectingRodMotion.C:49)
    stroke: str = ''           # Q-DMPHYS-16: no default (crankConnectingRodMotion.C:50)
    # table (time -> lift)
    values: list = dataClassField(default_factory=list)   # list[(t, lift)] as strings
    outOfBounds: str = 'repeat'
    interpolationScheme: str = 'linear'

    @classmethod
    def fromElement(cls, e):
        if e is None:
            return MotionLaw()
        values = []
        valuesEl = e.find('values', namespaces=nsmap)
        if valuesEl is not None:
            for p in valuesEl.findall('point', namespaces=nsmap):
                values.append((p.findtext('t', default='0', namespaces=nsmap),
                               p.findtext('lift', default='0', namespaces=nsmap)))
        return MotionLaw(
            lawType=MotionLawType(e.findtext('lawType', default='table', namespaces=nsmap)),
            conRodLength=e.findtext('conRodLength', default='', namespaces=nsmap) or '',
            stroke=e.findtext('stroke', default='', namespaces=nsmap) or '',
            values=values,
            outOfBounds=e.findtext('outOfBounds', default='repeat', namespaces=nsmap) or 'repeat',
            interpolationScheme=e.findtext('interpolationScheme', default='linear', namespaces=nsmap) or 'linear',
        )

    def toElement(self):
        valuesEl = E('values')
        for t, lift in self.values:
            valuesEl.append(E('point', E('t', str(t)), E('lift', str(lift))))
        return E('motionLaw',
                 E('lawType', self.lawType.value),
                 E('conRodLength', str(self.conRodLength)),
                 E('stroke', str(self.stroke)),
                 valuesEl,
                 E('outOfBounds', self.outOfBounds),
                 E('interpolationScheme', self.interpolationScheme))


@dataclass
class EngineComponent:
    name: str = ''
    patches: list = dataClassField(default_factory=list)   # list[str] mesh patch names
    axis: Vector = dataClassField(default_factory=_axis)
    motionLaw: MotionLaw = dataClassField(default_factory=MotionLaw)
    minLift: str = '0.01'             # valves only
    movingFrozenLayerThickness: str = '0'
    travelInterval: str = ''   # DF-27: blank = v13 great, not written (movingObject.C:313-316)
    cosineScale: str = ''   # DF-26: blank = v13 0, not written (movingObject.C:309-312)
    # SMC-045: movingObject.C:278/286 optional keys; '' / '0' = v13 default (not written).
    maxMotionDistance: str = ''
    staticFrozenLayerThickness: str = '0'
    # Cell zones that move rigidly with this component / stay frozen. Optional:
    # a flat-crown piston needs neither, a bowl-in-piston needs movingZones
    # (e.g. pistonBowl) + frozenZones (e.g. cylinderHead). list[str] zone names.
    movingZones: list = dataClassField(default_factory=list)
    frozenZones: list = dataClassField(default_factory=list)

    @classmethod
    def fromElement(cls, e):
        def _names(tag):
            el = e.find(tag, namespaces=nsmap)
            return el.text.split() if (el is not None and el.text) else []
        axisEl = e.find('axis', namespaces=nsmap)
        axis = Vector.fromElement(axisEl) if axisEl is not None else None   # Q-DMPHYS-16: none stored = blank (movingObject.C:273)
        return EngineComponent(
            name=e.findtext('name', default='', namespaces=nsmap) or '',
            patches=_names('patches'),
            axis=axis,
            motionLaw=MotionLaw.fromElement(e.find('motionLaw', namespaces=nsmap)),
            minLift=e.findtext('minLift', default='0.01', namespaces=nsmap) or '0.01',
            movingFrozenLayerThickness=e.findtext('movingFrozenLayerThickness', default='0', namespaces=nsmap) or '0',
            travelInterval=e.findtext('travelInterval', default='', namespaces=nsmap) or '',
            cosineScale=e.findtext('cosineScale', default='', namespaces=nsmap) or '',
            maxMotionDistance=e.findtext('maxMotionDistance', default='', namespaces=nsmap) or '',
            staticFrozenLayerThickness=e.findtext('staticFrozenLayerThickness', default='0', namespaces=nsmap) or '0',
            movingZones=_names('movingZones'),
            frozenZones=_names('frozenZones'),
        )

    def toElement(self, tag):
        children = [
            E('name', self.name),
            E('patches', ' '.join(self.patches)),
            *([self.axis.toElement('axis')] if self.axis is not None else []),   # Q-DMPHYS-16: a blank axis is not stored
            self.motionLaw.toElement(),
            E('minLift', str(self.minLift)),
            E('movingFrozenLayerThickness', str(self.movingFrozenLayerThickness)),
            E('travelInterval', str(self.travelInterval)),
            E('cosineScale', str(self.cosineScale)),
        ]
        if str(self.maxMotionDistance).strip():
            children.append(E('maxMotionDistance', str(self.maxMotionDistance).strip()))
        if str(self.staticFrozenLayerThickness).strip() not in ('', '0'):
            children.append(E('staticFrozenLayerThickness', str(self.staticFrozenLayerThickness).strip()))
        # Emit zone lists only when present (a flat piston / simple valve has none).
        if self.movingZones:
            children.append(E('movingZones', ' '.join(self.movingZones)))
        if self.frozenZones:
            children.append(E('frozenZones', ' '.join(self.frozenZones)))
        return E(tag, *children)


@dataclass
class MultiValveEngine:
    slidingPatches: list = dataClassField(default_factory=list)   # list[str]
    linerPatches: list = dataClassField(default_factory=list)     # list[str]
    piston: EngineComponent = dataClassField(default_factory=lambda: EngineComponent(name='piston', axis=None))  # Q-DMPHYS-16
    valves: list = dataClassField(default_factory=list)           # list[EngineComponent]

    @classmethod
    def fromElement(cls, e):
        if e is None:
            return MultiValveEngine()

        def _names(tag):
            el = e.find(tag, namespaces=nsmap)
            return el.text.split() if (el is not None and el.text) else []

        pistonEl = e.find('piston', namespaces=nsmap)
        piston = EngineComponent.fromElement(pistonEl) if pistonEl is not None else EngineComponent(name='piston', axis=None)

        valves = []
        valvesEl = e.find('valves', namespaces=nsmap)
        if valvesEl is not None:
            for ve in valvesEl.findall('valve', namespaces=nsmap):
                valves.append(EngineComponent.fromElement(ve))

        return MultiValveEngine(
            slidingPatches=_names('slidingPatches'),
            linerPatches=_names('linerPatches'),
            piston=piston,
            valves=valves,
        )

    def toElement(self):
        valvesEl = E('valves')
        for v in self.valves:
            valvesEl.append(v.toElement('valve'))
        return E('multiValveEngine',
                 E('slidingPatches', ' '.join(self.slidingPatches)),
                 E('linerPatches', ' '.join(self.linerPatches)),
                 self.piston.toElement('piston'),
                 valvesEl)
