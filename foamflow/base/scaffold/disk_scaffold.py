#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData, vtkStaticCellLocator
from vtkmodules.vtkFiltersCore import vtkPointDataToCellData, vtkResampleWithDataSet
from vtkmodules.vtkFiltersSources import vtkDiskSource

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow_core.openfoam.polymesh import collectInternalMesh
from foamflow_core.vtk_threads import vtk_run_in_thread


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

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        mesh = await collectInternalMesh(mBlock)

        disk = vtkDiskSource()
        disk.SetCenter(float(self.centerX), float(self.centerY), float(self.centerZ))
        disk.SetNormal(float(self.normalX), float(self.normalY), float(self.normalZ))
        disk.SetOuterRadius(float(self.outerRadius))
        disk.SetInnerRadius(float(self.innerRadius))
        disk.SetRadialResolution(self.radialSamples)
        disk.SetCircumferentialResolution(self.circumferentialSamples)

        resample = vtkResampleWithDataSet()
        locator = vtkStaticCellLocator()
        resample.SetCellLocatorPrototype(locator)
        resample.ComputeToleranceOff()  #  Computed tolerance is too small so that some field values are not interpolated
        resample.SetTolerance(1.0)  # "1.0" is the default value for "Tolerance" in vtkResampleWithDataSet
        resample.PassPartialArraysOn()
        resample.SetSourceData(mesh)
        resample.SetInputConnection(disk.GetOutputPort())

        p2c = vtkPointDataToCellData()
        p2c.PassPointDataOn()
        p2c.ProcessAllArraysOn()
        p2c.SetInputConnection(resample.GetOutputPort())

        await vtk_run_in_thread(p2c.Update)

        return p2c.GetPolyDataOutput()