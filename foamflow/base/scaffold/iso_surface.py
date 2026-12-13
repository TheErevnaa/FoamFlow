#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkDataObject, vtkMultiBlockDataSet, vtkPolyData
from vtkmodules.vtkFiltersCore import vtkArrayCalculator, vtkContourFilter

from foamflow.base.constants import FieldCategory, FieldType, VectorComponent
from foamflow.base.field import Field, getFieldInstance, VELOCITY
from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.openfoam.solver_field import getSolverFieldName
from foamflow_core.openfoam.polymesh import collectInternalMesh
from foamflow_core.vtk_threads import vtk_run_in_thread


@dataclass
class IsoSurface(Scaffold):
    field: Field = VELOCITY
    fieldComponent: VectorComponent = VectorComponent.MAGNITUDE
    isoValues: str = '0'
    surfacePerValue: int = 1
    spacing: str = '1'

    @classmethod
    def parseScaffolds(cls) -> dict[UUID, Scaffold]:
        scaffolds: dict[UUID, Scaffold] = {}

        for e in coredb.CoreDB().getElements(Scaffold.SCAFFOLDS_PATH + '/isoSurfaces/surface'):
            s = IsoSurface.fromElement(e)
            scaffolds[s.uuid] = s

        return scaffolds

    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        name = e.find('name', namespaces=nsmap).text
        fieldCategory = FieldCategory(e.find('fieldCategory', namespaces=nsmap).text)
        fieldCodeName = e.find('fieldCodeName', namespaces=nsmap).text
        field = getFieldInstance(fieldCategory, fieldCodeName)
        fieldComponent = VectorComponent(int(e.find('fieldComponent', namespaces=nsmap).text))
        isoValues = e.find('isoValues', namespaces=nsmap).text
        surfacePerValue = int(e.find('surfacesPerValue', namespaces=nsmap).text)
        spacing = e.find('spacing', namespaces=nsmap).text

        return IsoSurface(uuid=uuid,
                          name=name,
                          field=field,
                          fieldComponent=fieldComponent,
                          isoValues=isoValues,
                          surfacePerValue=surfacePerValue,
                          spacing=spacing)

    def toElement(self):
        return E('surface',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('fieldCategory', self.field.category.value),
                 E('fieldCodeName', self.field.codeName),
                 E('fieldComponent', str(self.fieldComponent.value)),
                 E('isoValues', self.isoValues),
                 E('surfacesPerValue', str(self.surfacePerValue)),
                 E('spacing', self.spacing))

    def xpath(self):
        return f'/surface[uuid="{str(self.uuid)}"]'

    def addElement(self):
        coredb.CoreDB().addElement(Scaffold.SCAFFOLDS_PATH + '/isoSurfaces', self.toElement())

    def removeElement(self):
        coredb.CoreDB().removeElement(Scaffold.SCAFFOLDS_PATH + '/isoSurfaces' + self.xpath())

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        values = self._getValues()
        mesh = await collectInternalMesh(mBlock)

        solverFieldName = getSolverFieldName(self.field)
        contour = vtkContourFilter()
        contour.ComputeNormalsOn()
        contour.GenerateTrianglesOn()
        if self.field.type == FieldType.VECTOR:
            calc = vtkArrayCalculator()
            calc.ReplaceInvalidValuesOn()
            calc.SetReplacementValue(0.0)
            calc.SetInputData(mesh)
            calc.SetAttributeTypeToPointData()
            if self.fieldComponent == VectorComponent.MAGNITUDE:
                calc.AddVectorArrayName(solverFieldName)
                calc.SetFunction(f'mag({solverFieldName})')
            else:
                if self.fieldComponent == VectorComponent.X:
                    componentIndex = 0
                elif self.fieldComponent == VectorComponent.Y:
                    componentIndex = 1
                elif self.fieldComponent == VectorComponent.Z:
                    componentIndex = 2
                else:
                    componentIndex = 0
                calc.AddScalarVariable('component', solverFieldName, componentIndex)
                calc.SetFunction('component')

            calc.SetResultArrayName('isoScalar')
            contour.SetInputConnection(calc.GetOutputPort())
            contour.SetInputArrayToProcess(0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS, 'isoScalar')
        else:  # FieldType.SCALAR
            contour.SetInputData(mesh)
            contour.SetInputArrayToProcess(0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS, solverFieldName)

        for i, v in enumerate(values):
            contour.SetValue(i, v)

        await vtk_run_in_thread(contour.Update)

        return contour.GetOutput()

    def _getValues(self):
        values: list[float] = []

        for s in self.isoValues.split():
            v = float(s)
            for i in range(int(self.surfacePerValue)):
                values.append(v + i * float(self.spacing))

        return sorted(values)


# W3-P2: on a multiphaseEuler case the default field VELOCITY names `U`, which
# does not exist there; it becomes the first phase velocity.
_IsoSurfacePostInitPlainDefaults = IsoSurface.__post_init__


def _IsoSurfacePostInitPerPhaseDefaults(self):
    from foamflow.openfoam.solver_field import perPhaseDefault
    self.field = perPhaseDefault(self.field)
    _IsoSurfacePostInitPlainDefaults(self)


IsoSurface.__post_init__ = _IsoSurfacePostInitPerPhaseDefaults
