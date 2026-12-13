#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData, vtkStaticCellLocator
from vtkmodules.vtkFiltersCore import vtkPointDataToCellData, vtkResampleWithDataSet
from vtkmodules.vtkFiltersSources import vtkSphereSource

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow_core.openfoam.polymesh import collectInternalMesh
from foamflow_core.vtk_threads import vtk_run_in_thread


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

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        mesh = await collectInternalMesh(mBlock)

        sphere = vtkSphereSource()
        sphere.SetCenter(float(self.centerX), float(self.centerY), float(self.centerZ))
        sphere.SetRadius(float(self.radius))
        sphere.SetThetaResolution(self.longitudeSamples)
        sphere.SetPhiResolution(self.latitudeSamples)

        resample = vtkResampleWithDataSet()
        locator = vtkStaticCellLocator()
        resample.SetCellLocatorPrototype(locator)
        resample.ComputeToleranceOff()  #  Computed tolerance is too small so that some field values are not interpolated
        resample.SetTolerance(1.0)  # "1.0" is the default value for "Tolerance" in vtkResampleWithDataSet
        resample.PassPartialArraysOn()
        resample.SetSourceData(mesh)
        resample.SetInputConnection(sphere.GetOutputPort())

        p2c = vtkPointDataToCellData()
        p2c.PassPointDataOn()
        p2c.ProcessAllArraysOn()
        p2c.SetInputConnection(resample.GetOutputPort())

        await vtk_run_in_thread(p2c.Update)

        return p2c.GetPolyDataOutput()