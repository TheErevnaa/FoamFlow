#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from dataclasses import field as dataClassField
from uuid import UUID

from PySide6.QtGui import QColor

from vtkmodules.vtkCommonDataModel import vtkDataSet

from foamflow.coredb.libdb import E, nsmap
from foamflow.base.constants import VectorComponent
from foamflow.base.field import Field
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.core_utils.util import getScalarRange, getVectorRange
from foamflow.base.graphic.props_xml import propsToElement, propsFromElement
from foamflow.base.graphic import vector_options

from foamflow_core.async_signal import AsyncSignal


@dataclass
class DisplayItem:
    instanceUpdated: AsyncSignal = dataClassField(init=False)

    scaffoldUuid: UUID  = UUID(int = 0)
    dataSet: vtkDataSet = None

    visibility: bool = True
    opacity: float = 1
    solidColor: bool = False
    color: QColor = dataClassField(default_factory=lambda: QColor.fromString('#FFFFFF'))
    edges: bool = False
    faces: bool = True
    frontFaceCulling: bool = False
    vectorsOn: bool = False
    streamlinesOn: bool = False
    maxNumberOfSamplePoints: int = 100
    streamlinesIntegrateForward: bool = True
    streamlinesIntegrateBackward: bool = False

    # Results overhaul (schema v24): typed display items.
    # itemType: 'scaffold' (legacy default) | 'contour' | 'vectors' |
    #           'pathlines' | 'particles' | 'particleTracks' | 'clip' |
    #           'threshold' | 'isoVolume' | 'setsVtk'
    itemType: str = 'scaffold'
    # per-type controls as flat string dict (see foamflow.base.render docs)
    properties: dict = dataClassField(default_factory=dict)

    #: (drawn, requested) arrows of the last vectors draw; set by the renderer,
    #: not saved (GH RV V-P5: "Drawn N of M" on the Sampling tab)
    lastVectorSample = None

    def __post_init__(self):
        self.instanceUpdated = AsyncSignal(UUID)

    @classmethod
    def fromElement(cls, e):
        scaffoldUuid = UUID(e.find('scaffoldUuid', namespaces=nsmap).text)
        visibility = (e.find('visibility', namespaces=nsmap).text == 'true')
        opacity = float(e.find('opacity', namespaces=nsmap).text)
        solidColor = (e.find('solidColor', namespaces=nsmap).text == 'true')
        color = QColor.fromString(e.find('color', namespaces=nsmap).text)
        edges = (e.find('edges', namespaces=nsmap).text == 'true')
        faces = (e.find('faces', namespaces=nsmap).text == 'true')
        frontFaceCulling = (e.find('frontFaceCulling', namespaces=nsmap).text == 'true')
        vectorsOn = (e.find('vectorsOn', namespaces=nsmap).text == 'true')
        streamlinesOn = (e.find('streamlinesOn', namespaces=nsmap).text == 'true')
        maxNumberOfSamplePoints = int(e.find('maxNumberOfSamplePoints', namespaces=nsmap).text)
        streamlinesIntegrateForward = True if e.find('streamlinesIntegrateForward', namespaces=nsmap).text == 'true' else False
        streamlinesIntegrateBackward = True if e.find('streamlinesIntegrateBackward', namespaces=nsmap).text == 'true' else False

        # v24 typed items: tolerate absence in projects saved before v24
        itemTypeElement = e.find('itemType', namespaces=nsmap)
        itemType = itemTypeElement.text if itemTypeElement is not None and itemTypeElement.text else 'scaffold'
        properties = propsFromElement(e, 'properties')

        item = DisplayItem(scaffoldUuid=scaffoldUuid,
                           visibility=visibility,
                           opacity=opacity,
                           solidColor=solidColor,
                           color=color,
                           edges=edges,
                           faces=faces,
                           frontFaceCulling=frontFaceCulling,
                           vectorsOn=vectorsOn,
                           streamlinesOn=streamlinesOn,
                           maxNumberOfSamplePoints=maxNumberOfSamplePoints,
                           streamlinesIntegrateForward=streamlinesIntegrateForward,
                           streamlinesIntegrateBackward=streamlinesIntegrateBackward,
                           itemType=itemType,
                           properties=properties)
        vector_options.pinStoredSampling(item)   # GH RV V-P2: a stored item keeps its sampling
        return item

    def toElement(self):
        vector_options.setSavedDefault(self)
        return E('displayItem',
                 E('scaffoldUuid', str(self.scaffoldUuid)),
                 E('visibility', self.visibility),
                 E('opacity', str(self.opacity)),
                 E('solidColor', self.solidColor),
                 E('color', self.color.name()),
                 E('edges', self.edges),
                 E('faces', self.faces),
                 E('frontFaceCulling', self.frontFaceCulling),
                 E('vectorsOn', self.vectorsOn),
                 E('streamlinesOn', self.streamlinesOn),
                 E('maxNumberOfSamplePoints', str(self.maxNumberOfSamplePoints)),
                 E('streamlinesIntegrateForward', self.streamlinesIntegrateForward),
                 E('streamlinesIntegrateBackward', self.streamlinesIntegrateBackward),
                 E('itemType', self.itemType),
                 propsToElement('properties', self.properties))

    async def markUpdated(self):
        await self.instanceUpdated.emit(self.scaffoldUuid)

    @property
    def name(self):
        scaffold = ScaffoldsDB().getScaffold(self.scaffoldUuid)
        return scaffold.name

    def getScalarRange(self, scalar: Field, useNodeValues: bool) -> tuple[float, float]:
        return getScalarRange(self.dataSet, scalar, useNodeValues)

    def getVectorRange(self, scalar: Field, vectorComponent: VectorComponent, useNodeValues: bool) -> tuple[float, float]:
        return getVectorRange(self.dataSet, scalar, vectorComponent, useNodeValues)


def _setDisplayItemField(self, name, value):
    """RG-83: whatever route sets an item's surface (create, time step, preview,
    API), the drawn surface has point values for every field it has per cell."""
    if name == 'dataSet' and value is not None:
        from foamflow.volume_ops.rules import fillPointFields
        value = fillPointFields(value)
    object.__setattr__(self, name, value)


DisplayItem.__setattr__ = _setDisplayItemField
