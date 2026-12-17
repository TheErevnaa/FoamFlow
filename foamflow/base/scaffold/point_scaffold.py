#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Point scaffold (G1-T2, Fluent 'Point Surface', S-5).

A single probe point: usable as a display item (one vertex carrying all
interpolated fields), a pathline seed and a plot source.
"""
from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.volume_ops import scaffold_ops


@dataclass
class PointScaffold(Scaffold):
    pointX: str = '0'
    pointY: str = '0'
    pointZ: str = '0'

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}
        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH
                                             + '/pointScaffolds/pointScaffold'):
            s = PointScaffold.fromElement(e)
            scaffolds[s.uuid] = s
        return scaffolds

    @classmethod
    def fromElement(cls, e):
        return PointScaffold(
            uuid=UUID(e.find('uuid', namespaces=nsmap).text),
            name=e.find('name', namespaces=nsmap).text,
            pointX=e.find('point/x', namespaces=nsmap).text,
            pointY=e.find('point/y', namespaces=nsmap).text,
            pointZ=e.find('point/z', namespaces=nsmap).text)

    def toElement(self):
        return E('pointScaffold',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('point',
                   E('x', self.pointX),
                   E('y', self.pointY),
                   E('z', self.pointZ)))

    def xpath(self):
        return f'/pointScaffold[uuid="{str(self.uuid)}"]'

    def addElement(self):
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + '/pointScaffolds',
                                   self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + '/pointScaffolds'
                                      + self.xpath())

    def requestParams(self) -> dict:
        """The plain inputs of ``scaffold.probe`` (R11.14 A2.4 P2)."""
        return {'shape': 'point', 'point': [float(self.pointX), float(self.pointY), float(self.pointZ)]}

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        # R11.14 A2.4 P2: runs where the volume is (volume_ops request scaffold.probe).
        return await scaffold_ops.dataSet('scaffold.probe', self.requestParams(), mBlock)
