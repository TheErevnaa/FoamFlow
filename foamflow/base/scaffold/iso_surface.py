#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData

from foamflow.base.constants import FieldCategory, FieldType, VectorComponent
from foamflow.base.field import Field, getFieldInstance, VELOCITY
from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.openfoam.solver_field import getSolverFieldName
from foamflow.volume_ops import scaffold_ops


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

    def requestParams(self) -> dict:
        """The plain inputs of ``scaffold.iso`` (R11.14 A2.4 P2)."""
        vector = self.field.type == FieldType.VECTOR
        component = None
        if vector and self.fieldComponent != VectorComponent.MAGNITUDE:
            component = {VectorComponent.X: 0, VectorComponent.Y: 1,
                         VectorComponent.Z: 2}.get(self.fieldComponent, 0)
        return {'field': getSolverFieldName(self.field), 'vector': vector,
                'component': component, 'values': self._getValues()}

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        # R11.14 A2.4 P2: volume_ops request scaffold.iso.  The contour filter is
        # chosen from the cell census (fault 14, FF-1115q: vtkContour3DLinearGrid
        # skips polyhedra) and a value outside the field range answers empty at
        # once, with the reason (fault 15, FF-1115r).
        return await scaffold_ops.dataSet('scaffold.iso', self.requestParams(), mBlock)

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
