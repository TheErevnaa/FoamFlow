#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Iso-clip scaffold (G1-T2, Fluent 'Iso-Clip', S-3).

The surface of the mesh region where fieldMin <= field <= fieldMax
(threshold between two values, then external surface).
"""
from dataclasses import dataclass
from uuid import UUID

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkPolyData

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.constants import FieldCategory, FieldType, VectorComponent
from foamflow.base.field import VELOCITY, Field, getFieldInstance
from foamflow.base.scaffold.scaffold import Scaffold
from foamflow.openfoam.solver_field import getSolverFieldName
from foamflow.volume_ops import scaffold_ops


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

    def requestParams(self) -> dict:
        """The plain inputs of ``scaffold.isoclip`` (R11.14 A2.4 P2)."""
        vector = self.field.type == FieldType.VECTOR
        component = None
        if vector and self.fieldComponent != VectorComponent.MAGNITUDE:
            component = {VectorComponent.X: 0, VectorComponent.Y: 1,
                         VectorComponent.Z: 2}.get(self.fieldComponent, 0)
        return {'field': getSolverFieldName(self.field), 'vector': vector, 'component': component,
                'lower': float(self.minValue), 'upper': float(self.maxValue)}

    async def getDataSet(self, mBlock: vtkMultiBlockDataSet) -> vtkPolyData:
        # R11.14 A2.4 P2: volume_ops request scaffold.isoclip: the field range
        # answers first (fault 15, FF-1115r: outside -> empty, inside -> the outer
        # surface), then threshold + the outer surface (processor faces dropped).
        return await scaffold_ops.dataSet('scaffold.isoclip', self.requestParams(), mBlock)


# W3-P2: on a multiphaseEuler case the default field VELOCITY names `U`, which
# does not exist there; it becomes the first phase velocity.
_IsoClipScaffoldPostInitPlainDefaults = IsoClipScaffold.__post_init__


def _IsoClipScaffoldPostInitPerPhaseDefaults(self):
    from foamflow.openfoam.solver_field import perPhaseDefault
    self.field = perPhaseDefault(self.field)
    _IsoClipScaffoldPostInitPlainDefaults(self)


IsoClipScaffold.__post_init__ = _IsoClipScaffoldPostInitPerPhaseDefaults
