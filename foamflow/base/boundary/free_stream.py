#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass

from foamflow.base.base import DirectionSpecificationMethod
from foamflow.base.xml_helper import Vector
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.coredb import _CoreDB
from foamflow.coredb.libdb import nsmap


@dataclass
class FlowDirection:
    specificationMethod: DirectionSpecificationMethod
    flowDirection: Vector   = None
    dragDirection: Vector   = None
    liftDirection: Vector   = None
    angleOfAttack: str      = None
    angleOfSideslip: str    = None

    def validate(self):
        """ValueError for a direction the writer cannot turn into a unit vector."""
        from foamflow_core.math import directionsAreParallel
        if self.specificationMethod == DirectionSpecificationMethod.DIRECT:
            if not any(self.flowDirection.toFloatList()):
                raise ValueError('The flow direction is the zero vector; give a non-zero flow direction.')
        elif directionsAreParallel(self.dragDirection.toFloatList(), self.liftDirection.toFloatList()):
            raise ValueError('The drag and lift directions are zero or parallel; '
                             'the angle of attack needs two independent directions.')

    def applyToDBByPath(self, db: _CoreDB, parentPath: str):
        element = db.getElement(parentPath + '/flowDirection')
        element.find('specificationMethod', namespaces=nsmap).text = self.specificationMethod.value
        if self.specificationMethod == DirectionSpecificationMethod.DIRECT:
            element.replace(element.find('flowDirection', namespaces=nsmap),
                            self.flowDirection.toElement('flowDirection'))
        elif self.specificationMethod == DirectionSpecificationMethod.AOA_AOS:
            element.replace(element.find('dragDirection', namespaces=nsmap),
                            self.dragDirection.toElement('dragDirection'))
            element.replace(element.find('liftDirection', namespaces=nsmap),
                            self.liftDirection.toElement('liftDirection'))
            element.find('angleOfAttack', namespaces=nsmap).text = self.angleOfAttack
            element.find('angleOfSideslip', namespaces=nsmap).text = self.angleOfSideslip


@dataclass
class FreeStream:
    flowDirection: FlowDirection
    speed: str
    pressure: str

    def applyToDB(self, db: _CoreDB, bcid: str):
        xpath = BoundaryDB.getXPath(bcid) + '/freeStream'
        self.flowDirection.applyToDBByPath(db, xpath)
        db.setValue(xpath + '/speed', self.speed)
        db.setValue(xpath + '/pressure', self.pressure)
