#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass

from foamflow.base.xml_helper import Vector
from foamflow.coredb.boundary_db import FlowDirectionSpecificationMethod
from foamflow.coredb.general_db import GeneralDB


@dataclass
class ABLFlowDirection:
    specificationMethod: FlowDirectionSpecificationMethod
    value: Vector = None


@dataclass
class AtmosphericBoundaryLayer:
    flowDirection: ABLFlowDirection
    groundNormalDirection: Vector
    referenceFlowSpeed: str
    referenceHeight: str
    surfaceRoughnessLength: str
    minimumZCoordinate: str
    # MA-036: optional atmBoundaryLayer.C:115-130 constants {name: text}; None leaves the DB as is
    profileConstants: dict = None

    PROFILE_CONSTANTS = ('kappa', 'Cmu', 'Ulower', 'kLower', 'epsilonLower')
