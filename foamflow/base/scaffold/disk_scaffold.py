#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData
# R11.14 A2.4 P2: the resample onto the disk is volume_ops request
# scaffold.sample (scaffold_ops)

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.volume_ops import scaffold_ops
# (no volume filter or volume read in this module)


@dataclass
class DiskScaffold(Scaffold):
    centerX: str = '0'
    centerY: str = '0'
    centerZ: str = '0'

    normalX: str = '1'
    normalY: str = '0'
    normalZ: str = '0'

    outerRadius: str = '1'
    innerRadius: str = '0'

    radialSamples: int = 10
    circumferentialSamples: int = 20

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}

        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH + '/diskScaffolds/diskScaffold'):
            s = DiskScaffold.fromElement(e)
            scaffolds[s.uuid] = s

        return scaffolds

    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        name = e.find('name', namespaces=nsmap).text

        centerX = e.find('center/x', namespaces=nsmap).text
        centerY = e.find('center/y', namespaces=nsmap).text
        centerZ = e.find('center/z', namespaces=nsmap).text

        normalX = e.find('normal/x', namespaces=nsmap).text
        normalY = e.find('normal/y', namespaces=nsmap).text
        normalZ = e.find('normal/z', namespaces=nsmap).text

        outerRadius = e.find('outerRadius', namespaces=nsmap).text
        innerRadius = e.find('innerRadius', namespaces=nsmap).text

        radialSamples = int(e.find('radialSamples', namespaces=nsmap).text)
        circumferentialSamples = int(e.find('circumferentialSamples', namespaces=nsmap).text)

        return DiskScaffold(uuid=uuid,
                          name=name,
                          centerX=centerX,
                          centerY=centerY,
                          centerZ=centerZ,
                          normalX=normalX,
                          normalY=normalY,
                          normalZ=normalZ,
                          outerRadius=outerRadius,
                          innerRadius=innerRadius,
                          radialSamples=radialSamples,
                          circumferentialSamples=circumferentialSamples)

    def toElement(self):
        return E('diskScaffold',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('center',
                     E('x', self.centerX),
                     E('y', self.centerY),
                     E('z', self.centerZ)),
                 E('normal',
                     E('x', self.normalX),
                     E('y', self.normalY),
                     E('z', self.normalZ)),
                 E('outerRadius', self.outerRadius),
                 E('innerRadius', self.innerRadius),
                 E('radialSamples', str(self.radialSamples)),
                 E('circumferentialSamples', str(self.circumferentialSamples)))

    def xpath(self):
        return f'/diskScaffold[uuid="{str(self.uuid)}"]'

    def addElement(self):
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + '/diskScaffolds', self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + '/diskScaffolds' + self.xpath())

    def requestParams(self) -> dict:
        """The plain inputs of ``scaffold.sample`` (R11.14 A2.4 P2)."""
        return {'shape': 'disk',
                'center': [float(self.centerX), float(self.centerY), float(self.centerZ)],
                'normal': [float(self.normalX), float(self.normalY), float(self.normalZ)],
                'outerRadius': float(self.outerRadius), 'innerRadius': float(self.innerRadius),
                'radialSamples': int(self.radialSamples),
                'circumferentialSamples': int(self.circumferentialSamples)}

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        # R11.14 A2.4 P2: runs where the volume is (volume_ops request scaffold.sample).
        return await scaffold_ops.dataSet('scaffold.sample', self.requestParams(), mBlock)
