#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.volume_ops import scaffold_ops


@dataclass
class LineScaffold(Scaffold):
    point1X: str = '0'
    point1Y: str = '0'
    point1Z: str = '0'

    point2X: str = '1'
    point2Y: str = '0'
    point2Z: str = '0'

    numberOfSamples: int = 10

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}

        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH + '/lineScaffolds/lineScaffold'):
            s = LineScaffold.fromElement(e)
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

        return LineScaffold(uuid=uuid,
                          name=name,
                          point1X=point1X,
                          point1Y=point1Y,
                          point1Z=point1Z,
                          point2X=point2X,
                          point2Y=point2Y,
                          point2Z=point2Z,
                          numberOfSamples=numberOfSamples)

    def toElement(self):
        return E('lineScaffold',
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
        return f'/lineScaffold[uuid="{str(self.uuid)}"]'

    def addElement(self):
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + '/lineScaffolds', self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + '/lineScaffolds' + self.xpath())

    def requestParams(self) -> dict:
        """The plain inputs of ``scaffold.probe`` (R11.14 A2.4 P2)."""
        return {'shape': 'line',
                'point1': [float(self.point1X), float(self.point1Y), float(self.point1Z)],
                'point2': [float(self.point2X), float(self.point2Y), float(self.point2Z)],
                'samples': int(self.numberOfSamples),
                'segments': displaySegments(self.numberOfSamples)}     # D-9

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        # R11.14 A2.4 P2: runs where the volume is (volume_ops request scaffold.probe).
        return await scaffold_ops.dataSet('scaffold.probe', self.requestParams(), mBlock)


def displaySegments(numberOfSamples) -> int:
    """vtkProbeLineFilter LineResolution (segments) for ``numberOfSamples`` points (D-9)."""
    return max(int(numberOfSamples) - 1, 1)


def lineUniformPoints(point1, point2, nPoints):
    """The positions OpenFOAM's ``lineUniform`` samples: nPoints, point1..point2 inclusive."""
    n = int(nPoints)
    return [tuple(float(a) + (float(b) - float(a)) * i / (n - 1) for a, b in zip(point1, point2))
            for i in range(n)]
