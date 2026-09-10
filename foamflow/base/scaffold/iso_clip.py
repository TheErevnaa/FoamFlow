#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Iso-clip scaffold (G1-T2, Fluent 'Iso-Clip', S-3).

The surface of the mesh region where fieldMin <= field <= fieldMax
(threshold between two values, then external surface).
"""
from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkDataObject, vtkMultiBlockDataSet, vtkPolyData
from vtkmodules.vtkFiltersCore import vtkThreshold
from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.constants import FieldCategory, VectorComponent
from foamflow.base.field import VELOCITY, Field, getFieldInstance
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.openfoam.solver_field import getSolverFieldName
from foamflow_core.openfoam.polymesh import collectInternalMesh
from foamflow_core.vtk_threads import vtk_run_in_thread


@dataclass
class IsoClipScaffold(Scaffold):
    field: Field = VELOCITY
    fieldComponent: VectorComponent = VectorComponent.MAGNITUDE
    minValue: str = '0'
    maxValue: str = '1'

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}
        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH
                                             + '/isoClips/isoClip'):
            s = IsoClipScaffold.fromElement(e)
            scaffolds[s.uuid] = s
        return scaffolds

    @classmethod
    def fromElement(cls, e):
        fieldCategory = FieldCategory(e.find('fieldCategory', namespaces=nsmap).text)
        fieldCodeName = e.find('fieldCodeName', namespaces=nsmap).text
        return IsoClipScaffold(
            uuid=UUID(e.find('uuid', namespaces=nsmap).text),
            name=e.find('name', namespaces=nsmap).text,
            field=getFieldInstance(fieldCategory, fieldCodeName),
            fieldComponent=VectorComponent(int(e.find('fieldComponent',
                                                      namespaces=nsmap).text)),
            minValue=e.find('minValue', namespaces=nsmap).text,
            maxValue=e.find('maxValue', namespaces=nsmap).text)

    def toElement(self):
        return E('isoClip',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('fieldCategory', self.field.category.value),
                 E('fieldCodeName', self.field.codeName),
                 E('fieldComponent', str(self.fieldComponent.value)),
                 E('minValue', self.minValue),
                 E('maxValue', self.maxValue))

    def xpath(self):
        return f'/isoClip[uuid="{str(self.uuid)}"]'

    def addElement(self):
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + '/isoClips',
                                   self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + '/isoClips'
                                      + self.xpath())

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        mesh = await collectInternalMesh(mBlock)

        threshold = vtkThreshold()
        threshold.SetInputData(mesh)
        threshold.SetInputArrayToProcess(
            0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS,
            getSolverFieldName(self.field))
        threshold.SetLowerThreshold(float(self.minValue))
        threshold.SetUpperThreshold(float(self.maxValue))
        threshold.SetThresholdFunction(vtkThreshold.THRESHOLD_BETWEEN)

        geometry = vtkGeometryFilter()
        geometry.SetInputConnection(threshold.GetOutputPort())

        await vtk_run_in_thread(geometry.Update)
        return geometry.GetOutput()
