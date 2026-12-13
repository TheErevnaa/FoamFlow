#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Rake scaffold (G1-T2).

A rake is an explicit named line of N sample points. It intentionally
shares the probe implementation with LineScaffold, but persists under its
own XML container so plots/pathlines can distinguish a user-authored rake
from an ordinary display line.
"""
from dataclasses import dataclass
from uuid import UUID

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.line_scaffold import LineScaffold
from foamflow.base.scaffold.scaffold import Scaffold


@dataclass
class RakeScaffold(LineScaffold):
    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}
        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH
                                             + '/rakeScaffolds/rakeScaffold'):
            s = RakeScaffold.fromElement(e)
            scaffolds[s.uuid] = s
        return scaffolds

    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        name = e.find('name', namespaces=nsmap).text
        point1X = e.find('point1/x', namespaces=nsmap).text
        point1Y = e.find('point1/y', namespaces=nsmap).text
        point1Z = e.find('point1/z', namespaces=nsmap).text
        point2X = e.find('point2/x', namespaces=nsmap).text
        point2Y = e.find('point2/y', namespaces=nsmap).text
        point2Z = e.find('point2/z', namespaces=nsmap).text
        numberOfSamples = int(e.find('numberOfSamples', namespaces=nsmap).text)
        return RakeScaffold(uuid=uuid,
                            name=name,
                            point1X=point1X,
                            point1Y=point1Y,
                            point1Z=point1Z,
                            point2X=point2X,
                            point2Y=point2Y,
                            point2Z=point2Z,
                            numberOfSamples=numberOfSamples)

    def toElement(self):
        return E('rakeScaffold',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('point1',
                   E('x', self.point1X),
                   E('y', self.point1Y),
                   E('z', self.point1Z)),
                 E('point2',
                   E('x', self.point2X),
                   E('y', self.point2Y),
                   E('z', self.point2Z)),
                 E('numberOfSamples', str(self.numberOfSamples)))

    def xpath(self):
        return f'/rakeScaffold[uuid="{str(self.uuid)}"]'

    def addElement(self):
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + '/rakeScaffolds',
                                   self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + '/rakeScaffolds'
                                      + self.xpath())
