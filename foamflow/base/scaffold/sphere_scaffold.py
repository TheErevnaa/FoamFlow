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
class SphereScaffold(Scaffold):
    centerX: str = '0'
    centerY: str = '0'
    centerZ: str = '0'

    radius: str = '1'

    longitudeSamples: int = 40
    latitudeSamples: int = 20

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}

        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH + '/sphereScaffolds/sphereScaffold'):
            s = SphereScaffold.fromElement(e)
            scaffolds[s.uuid] = s

        return scaffolds

    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        name = e.find('name', namespaces=nsmap).text

        centerX = e.find('center/x', namespaces=nsmap).text
        centerY = e.find('center/y', namespaces=nsmap).text
        centerZ = e.find('center/z', namespaces=nsmap).text

        radius = e.find('radius', namespaces=nsmap).text

        longitudeSamples = int(e.find('longitudeSamples', namespaces=nsmap).text)
        latitudeSamples = int(e.find('latitudeSamples', namespaces=nsmap).text)

        return SphereScaffold(uuid=uuid,
                          name=name,
                          centerX=centerX,
                          centerY=centerY,
                          centerZ=centerZ,
                          radius=radius,
                          longitudeSamples=longitudeSamples,
                          latitudeSamples=latitudeSamples)

    def toElement(self):
        return E('sphereScaffold',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('center',
                     E('x', self.centerX),
                     E('y', self.centerY),
                     E('z', self.centerZ)),
                 E('radius', self.radius),
                 E('longitudeSamples', str(self.longitudeSamples)),
                 E('latitudeSamples', str(self.latitudeSamples)))

    def xpath(self):
        return f'/sphereScaffold[uuid="{str(self.uuid)}"]'

    def addElement(self):
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + '/sphereScaffolds', self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + '/sphereScaffolds' + self.xpath())

    def requestParams(self) -> dict:
        """The plain inputs of ``scaffold.sample`` (R11.14 A2.4 P2)."""
        return {'shape': 'sphere',
                'center': [float(self.centerX), float(self.centerY), float(self.centerZ)],
                'radius': float(self.radius),
                'longitudeSamples': int(self.longitudeSamples),
                'latitudeSamples': int(self.latitudeSamples)}

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        # R11.14 A2.4 P2: runs where the volume is (volume_ops request scaffold.sample).
        return await scaffold_ops.dataSet('scaffold.sample', self.requestParams(), mBlock)
