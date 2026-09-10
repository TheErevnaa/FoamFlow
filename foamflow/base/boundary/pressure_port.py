#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass

from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.coredb import _CoreDB
from foamflow.coredb.libdb import E


@dataclass
class PressureInlet:
    pressure: str

    def applyToDB(self, db: _CoreDB, bcid: str):
        db.setValue(BoundaryDB.getXPath(bcid) + '/pressureInlet/pressure', self.pressure)


@dataclass
class PressureOutlet:
    pressureSpecification: str
    totalPressure: str
    staticPressure: str
    nonReflective: bool
    calculatedBackflow: bool
    backflowTemperatureSpecification: str = 'totalTemperature'
    backflowTotalTemperature: str = None
    backflowStaticTemperature: str = None

    def toElement(self):
        return E('pressureOutlet',
                    E('pressureSpecification',     self.pressureSpecification),
                    E('totalPressure',              self.totalPressure),
                    E('staticPressure',             self.staticPressure),
                    E('nonReflective',              self.nonReflective),
                    E('calculatedBackflow',         self.calculatedBackflow),
                    E('backflowTemperatureSpecification', self.backflowTemperatureSpecification),
                    E('backflowTotalTemperature',   self.backflowTotalTemperature),
                    E('backflowStaticTemperature',  self.backflowStaticTemperature))
