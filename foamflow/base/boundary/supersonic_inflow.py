#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass

from foamflow.base.xml_helper import Vector
from foamflow.coredb.libdb import E


@dataclass
class SupersonicInflow:
    velocity: Vector
    staticPressure: str
    staticTemperature: str

    def toElement(self):
        return E('supersonicInflow',
                 self.velocity.toElement('velocity'),
                 E('staticPressure',    self.staticPressure),
                 E('staticTemperature', self.staticTemperature))
