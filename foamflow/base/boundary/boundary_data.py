#!/usr/bin/env python
# -*- coding: utf-8 -*-

import copy
from dataclasses import dataclass, field
from functools import lru_cache
from uuid import UUID

from lxml import etree

from resources import resource

from foamflow.base.base import UUID_ZERO
from foamflow.base.boundary.boundary import SpecieRatios, PatchInteraction, userDefinedScalarsFromElement
from foamflow.base.boundary.boundary import speciesFromElement
from foamflow.base.boundary.temperature import BoundaryTemperature
from foamflow.base.boundary.velocity_inlet import VelocityInlet
from foamflow.base.boundary.wall import Wall
from foamflow.coredb.boundary_db import BoundaryType, GeometricalType
from foamflow.coredb.libdb import nsmap


BOUNDARY_CONDITION_ELEMENT_PATH = 'configurations/boundary_condition.xml'


@lru_cache(maxsize=1)
def _templateElement():
    """The parsed boundary-condition template, read once (GH WB2: a mesh load wrote
    300 boundaries and read and parsed the file for each).  Callers take a copy."""
    with open(resource.file(BOUNDARY_CONDITION_ELEMENT_PATH), 'rb') as file:
        return etree.fromstring(file.read())


@dataclass
class BoundaryData:
    bcid: str                               = None

    name: str                               = None
    geometricalType: GeometricalType        = GeometricalType.PATCH
    bctype: BoundaryType                    = BoundaryType.WALL

    velocityInlet: VelocityInlet            = field(default_factory=VelocityInlet)
    # flowRateInlet: FlowRateInlet
    # flowRateOutlet: FlowRateOutlet
    # pressureInlet: PressureInlet
    # pressureOutlet: PressureOutlet
    # openChannelInlet: OpenChannelInlet
    # openChannelOutlet: OpenChannelOutlet
    # freeStream: FreeStream
    # subsonicOutflow: SubsonicOutflow
    # supersonicInflow: SupersonicInflow
    wall: Wall                              = field(default_factory=Wall)
    # thermoCoupledWall: ThermoCoupledWall
    # interface: Interface
    # porousJump: PorousJump

    # turbulence: BoundaryTurbulence
    temperature: BoundaryTemperature        = field(default_factory=BoundaryTemperature)
    coupledBoundary: str                    = '0'
    volumeFractions: list                   = None
    userDefinedScalars: list                = None
    species: SpecieRatios                   = None
    pressure: str                           = '0'
    fanCurveName: UUID                      = UUID_ZERO
    patchInteraction: PatchInteraction      = field(default_factory=PatchInteraction)

    def toElement(self):
        element = copy.deepcopy(_templateElement())
        element.set('bcid', self.bcid)
        element.find('name', namespaces=nsmap).text = self.name
        element.find('geometricalType', namespaces=nsmap).text = self.geometricalType.value
        element.find('physicalType', namespaces=nsmap).text = self.bctype.value

        element.find('pressure', namespaces=nsmap).text = self.pressure
        element.find('coupledBoundary', namespaces=nsmap).text = self.coupledBoundary
        element.replace(element.find('patchInteraction', namespaces=nsmap), self.patchInteraction.toElement())

        return element

        # return E('boundaryCondition',
        #             E('name', self.name),
        #             E('geometricalType', self.geometricalType),
        #             E('physicalType', self.bctype),
        #             E('group', '0'),
        #             E('members'),
        #             self.velocityInlet.toElement(),
        #             self.flowRateInlet.toElement(),
        #             self.flowRateOutlet.toElement(),
        #             self.pressureInlet.toElement(),
        #             self.pressureOutlet.toElement(),
        #             self.openChannelInlet.toElement(),
        #             self.openChannelOutlet.toElement(),
        #             self.freeStream.toElement(),
        #             self.subsonicOutflow.toElement(),
        #             self.supersonicInflow.toElement(),
        #             self.wall.toElement(),
        #             self.thermoCoupledWall.toElement(),
        #             self.interface.toElement(),
        #             self.porousJump.toElement(),
        #             self.turbulence.toElement(),
        #             self.temperature.toElement(),
        #             self.coupledBoundary.toElement(),
        #             self.volumeFractions.toElement(),
        #             self.userDefinedScalars.toElement(),
        #             self.species.toElement(),
        #             E('pressure', self.pressure),
        #             E('fanCurveName', self.fanCurveName),
        #             self.patchInteraction.toElement(),
        #             bcid=self.bcid,
        #          )

    @staticmethod
    def fromElement(e):
        return BoundaryData(
            bcid=e.get('bcid'),
            name=e.find('name', namespaces=nsmap).text,
            geometricalType=GeometricalType(e.find('geometricalType', namespaces=nsmap).text),
            bctype=BoundaryType(e.find('physicalType', namespaces=nsmap).text),
            # velocityInlet=VelocityInlet.fromElement(e.find('velocityInlet', namespaces=nsmap)),
            wall=Wall.fromElement(e.find('wall', namespaces=nsmap)),
            # temperature=BoundaryTemperature.fromElement(e.find('temperature', namespaces=nsmap)),
            coupledBoundary=e.find('coupledBoundary', namespaces=nsmap).text,
            userDefinedScalars=userDefinedScalarsFromElement(e.find('userDefinedScalars', namespaces=nsmap)),
            species=speciesFromElement(e.find('species', namespaces=nsmap)),
            fanCurveName=UUID(e.find('fanCurveName', namespaces=nsmap).text),
            patchInteraction=PatchInteraction.fromElement(e.find('patchInteraction', namespaces=nsmap)))
