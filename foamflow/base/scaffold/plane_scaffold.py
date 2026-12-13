#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPlane, vtkPolyData
from vtkmodules.vtkFiltersCore import vtkCutter, vtkClipPolyData

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow_core.openfoam.polymesh import collectInternalMesh
from foamflow_core.vtk_threads import vtk_run_in_thread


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

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        mesh = await collectInternalMesh(mBlock)

        plane = vtkPlane()
        plane.SetOrigin(float(self.originX), float(self.originY), float(self.originZ))
        plane.SetNormal(float(self.normalX), float(self.normalY), float(self.normalZ))

        cutter = vtkCutter()
        cutter.SetInputData(mesh)
        cutter.SetCutFunction(plane)

        if not self.bounded:
            await vtk_run_in_thread(cutter.Update)
            return cutter.GetOutput()

        # W4 SCF (W4-GEO-02): keep the part inside the box by clipping with its
        # six half-spaces, one plane at a time.  A vtkBox clip function is a
        # distance field that is not linear across a cell, so the interpolated
        # cut points fell inside the box and the kept polygon lost 5-8 % of its
        # area.  A plane is linear, so each clip is exact: the result is the
        # polygon boundedPlanePolygon previews and the function-object plan uses.
        bounds = (float(self.boundsMinX), float(self.boundsMaxX),
                  float(self.boundsMinY), float(self.boundsMaxY),
                  float(self.boundsMinZ), float(self.boundsMaxZ))
        last = cutter
        for axis in range(3):
            for value, sign in ((bounds[2 * axis], 1.0), (bounds[2 * axis + 1], -1.0)):
                origin, normal = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
                origin[axis], normal[axis] = value, sign
                half = vtkPlane()
                half.SetOrigin(*origin)
                half.SetNormal(*normal)     # keeps sign * (x - value) >= 0
                clip = vtkClipPolyData()
                clip.SetInputConnection(last.GetOutputPort())
                clip.SetClipFunction(half)
                last = clip

        await vtk_run_in_thread(last.Update)
        return last.GetOutput()