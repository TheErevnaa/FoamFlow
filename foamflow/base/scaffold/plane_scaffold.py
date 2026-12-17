#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData
# R11.14 A2.4 P2: the cut is volume_ops request scaffold.plane (scaffold_ops)

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.volume_ops import scaffold_ops
# (no volume filter or volume read in this module)


@dataclass
class PlaneScaffold(Scaffold):
    originX: str = '0'
    originY: str = '0'
    originZ: str = '0'

    normalX: str = '1'
    normalY: str = '0'
    normalZ: str = '0'

    # bounded plane (S-1): clip the cut to an axis-aligned box (optional)
    bounded: bool = False
    boundsMinX: str = '0'
    boundsMinY: str = '0'
    boundsMinZ: str = '0'
    boundsMaxX: str = '1'
    boundsMaxY: str = '1'
    boundsMaxZ: str = '1'

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}

        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH + '/planeScaffolds/planeScaffold'):
            s = PlaneScaffold.fromElement(e)
            scaffolds[s.uuid] = s

        return scaffolds

    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        name = e.find('name', namespaces=nsmap).text

        originX = e.find('origin/x', namespaces=nsmap).text
        originY = e.find('origin/y', namespaces=nsmap).text
        originZ = e.find('origin/z', namespaces=nsmap).text

        normalX = e.find('normal/x', namespaces=nsmap).text
        normalY = e.find('normal/y', namespaces=nsmap).text
        normalZ = e.find('normal/z', namespaces=nsmap).text

        # optional (projects saved before bounded planes existed)
        boundedElement = e.find('bounded', namespaces=nsmap)
        bounded = boundedElement is not None and boundedElement.text == 'true'

        def _opt(path, default):
            el = e.find(path, namespaces=nsmap)
            return el.text if el is not None and el.text else default

        return PlaneScaffold(bounded=bounded,
                          boundsMinX=_opt('boundsMin/x', '0'),
                          boundsMinY=_opt('boundsMin/y', '0'),
                          boundsMinZ=_opt('boundsMin/z', '0'),
                          boundsMaxX=_opt('boundsMax/x', '1'),
                          boundsMaxY=_opt('boundsMax/y', '1'),
                          boundsMaxZ=_opt('boundsMax/z', '1'),
                          uuid=uuid,
                          name=name,
                          originX=originX,
                          originY=originY,
                          originZ=originZ,
                          normalX=normalX,
                          normalY=normalY,
                          normalZ=normalZ)

    def toElement(self):
        return E('planeScaffold',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('origin',
                     E('x', self.originX),
                     E('y', self.originY),
                     E('z', self.originZ)),
                 E('normal',
                     E('x', self.normalX),
                     E('y', self.normalY),
                     E('z', self.normalZ)),
                 E('bounded', self.bounded),
                 E('boundsMin',
                     E('x', self.boundsMinX),
                     E('y', self.boundsMinY),
                     E('z', self.boundsMinZ)),
                 E('boundsMax',
                     E('x', self.boundsMaxX),
                     E('y', self.boundsMaxY),
                     E('z', self.boundsMaxZ)))

    def xpath(self):
        return f'/planeScaffold[uuid="{str(self.uuid)}"]'

    def addElement(self):
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + '/planeScaffolds', self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + '/planeScaffolds' + self.xpath())

    def requestParams(self) -> dict:
        """The plain inputs of ``scaffold.plane`` (R11.14 A2.4 P2)."""
        bounds = None
        if self.bounded:
            bounds = [float(self.boundsMinX), float(self.boundsMaxX),
                      float(self.boundsMinY), float(self.boundsMaxY),
                      float(self.boundsMinZ), float(self.boundsMaxZ)]
        return {'origin': [float(self.originX), float(self.originY), float(self.originZ)],
                'normal': [float(self.normalX), float(self.normalY), float(self.normalZ)],
                'bounds': bounds}

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        # R11.14 A2.4 P2: the cut (and the W4-GEO-02 box clip) runs where the
        # volume is, as volume_ops request scaffold.plane.
        return await scaffold_ops.dataSet('scaffold.plane', self.requestParams(), mBlock)
