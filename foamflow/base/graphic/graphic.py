#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass
from dataclasses import field as dataClassField
from enum import Enum
from typing import ClassVar
from uuid import UUID

from PySide6.QtGui import QColor
from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet, vtkUnstructuredGrid
from vtkmodules.vtkFiltersFlowPaths import vtkStreamTracer

from foamflow.base.constants import FieldCategory, FieldType, VectorComponent
from foamflow.base.field import COORDINATE, VECTOR_COMPONENT_TEXTS, VELOCITY, Field, getFieldInstance
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.coredb import coredb
from foamflow.base.graphic.display_item import DisplayItem
from foamflow.coredb.libdb import E, nsmap
from foamflow.base.graphic.color_scheme import DEFAULT_COLORMAP, ColormapScheme
from foamflow.base.graphic.props_xml import propsToElement, propsFromElement
from foamflow.base.graphic import stream_scale
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.solver_field import getSolverFieldName
from foamflow_core.async_signal import AsyncSignal
from foamflow.base.graphic.internal_mesh_cache import addCoordinateVector, collectInternalMesh


class StreamlineIntegratorType(Enum):
    RUNGE_KUTTA2  = 'rungeKutta2'
    RUNGE_KUTTA4  = 'rungeKutta4'
    RUNGE_KUTTA45 = 'rungeKutta45'

    @property
    def vtkType(self):
        if self == StreamlineIntegratorType.RUNGE_KUTTA2:
            return vtkStreamTracer.RUNGE_KUTTA2
        elif self == StreamlineIntegratorType.RUNGE_KUTTA4:
            return vtkStreamTracer.RUNGE_KUTTA4
        elif self == StreamlineIntegratorType.RUNGE_KUTTA45:
            return vtkStreamTracer.RUNGE_KUTTA45
        else:
            raise AssertionError


class StreamlineType(Enum):
    LINE = 'line'
    RIBBON = 'ribbon'


@dataclass(kw_only=True)
class Graphic:
    GRAPHICS_PATH: ClassVar[str] = '/graphics'

    instanceUpdated: AsyncSignal = dataClassField(init=False)
    displayItemAdded: AsyncSignal = dataClassField(init=False)
    displayItemRemoving: AsyncSignal = dataClassField(init=False)
    displayItemRemoved: AsyncSignal = dataClassField(init=False)

    uuid: UUID
    name: str

    time: str = '0'

    # Not a configuration, Not saved in CoreDB
    polyMesh: vtkMultiBlockDataSet = None

    # Not a configuration, Not saved in CoreDB.
    # It is calculated and stored for caching.
    internalMesh: vtkUnstructuredGrid = None

    displayItems: dict[UUID, DisplayItem] = dataClassField(default_factory=dict)
    field: Field = VELOCITY
    fieldComponent: VectorComponent = VectorComponent.MAGNITUDE

    fieldDisplayName: str = ''
    numberOfLevels: int = 256
    useNodeValues: bool = True
    relevantScaffoldsOnly: bool = False
    useCustomRange: bool = False
    customRangeMin: str = '0.0'
    customRangeMax: str = '0.0'
    clipToRange: bool = False
    useCustomColorScheme: bool = False
    colorScheme: ColormapScheme = DEFAULT_COLORMAP
    customMinColor: QColor = dataClassField(default_factory=lambda: QColor.fromString('#000000'))
    customMaxColor: QColor = dataClassField(default_factory=lambda: QColor.fromString('#FFFFFF'))

    includeVectors: bool = False
    vectorField: Field = VELOCITY
    vectorScaleFactor: str = '1.0'
    vectorNumMax: int = 100   # GH RV V-P5: the same default as an item's arrow budget
    vectorFixedLength: bool = False

    # GH RS S-P1: a new graphic's streamline lengths are scaled to the model
    # (renderOptions['stream.units'] = 'model': step in cell lengths, maximum
    # length in model diagonals, width in pixels); a stored graphic without that
    # key keeps its metres (fromElement).  See foamflow.base.graphic.stream_scale.
    stepSize: str = stream_scale.MODEL_DEFAULTS['stepSize']
    maxSteps: int = stream_scale.MODEL_DEFAULTS['maxSteps']
    maxLength: str = stream_scale.MODEL_DEFAULTS['maxLength']
    accuracyControl: bool = False
    tolerance: str = '1.0e-6'
    streamlineType: StreamlineType = StreamlineType.RIBBON
    lineWidth: str = stream_scale.MODEL_DEFAULTS['lineWidth']

    # Results overhaul (schema v24): scene-level render options
    # (background, repeats, annotations, time/animation, camera bookmarks...)
    renderOptions: dict = dataClassField(default_factory=dict)

    rangeMin: float = 0  # Not a configuration, Not saved in CoreDB
    rangeMax: float = 0  # Not a configuration, Not saved in CoreDB

    def __post_init__(self):
        self.instanceUpdated = AsyncSignal(UUID)
        self.displayItemAdded = AsyncSignal(UUID)
        self.displayItemRemoving = AsyncSignal(UUID)
        self.displayItemRemoved = AsyncSignal(UUID)
        if not self.fieldDisplayName:  # this means empty string ('')
            self.fieldDisplayName = self.getDefaultFieldDisplayName()
        stream_scale.markNew(self.renderOptions)     # GH RS S-P1

    @classmethod
    def fromElement(cls, e):
        uuid = UUID(e.find('uuid', namespaces=nsmap).text)
        name = e.find('name', namespaces=nsmap).text

        fieldCategory = FieldCategory(e.find('fieldCategory', namespaces=nsmap).text)
        fieldCodeName = e.find('fieldCodeName', namespaces=nsmap).text
        field = getFieldInstance(fieldCategory, fieldCodeName)

        fieldComponent = VectorComponent(int(e.find('fieldComponent', namespaces=nsmap).text))

        time = e.find('time', namespaces=nsmap).text

        fieldDisplayName = e.find('fieldDisplayName', namespaces=nsmap).text
        numberOfLevels = int(e.find('numberOfLevels', namespaces=nsmap).text)
        useNodeValues = True if e.find('useNodeValues', namespaces=nsmap).text == 'true' else False
        relevantScaffoldsOnly = True if e.find('relevantScaffoldsOnly', namespaces=nsmap).text == 'true' else False
        useCustomRange = True if e.find('useCustomRange', namespaces=nsmap).text == 'true' else False
        customRangeMin = e.find('customRangeMin', namespaces=nsmap).text
        customRangeMax = e.find('customRangeMax', namespaces=nsmap).text
        clipToRange = True if e.find('clipToRange', namespaces=nsmap).text == 'true' else False
        useCustomColorScheme = True if e.find('useCustomColorScheme', namespaces=nsmap).text == 'true' else False
        colorScheme = _storedColorScheme(e)
        customMinColor = QColor.fromString(e.find('customMinColor', namespaces=nsmap).text)
        customMaxColor = QColor.fromString(e.find('customMaxColor', namespaces=nsmap).text)

        includeVectors = True if e.find('includeVectors', namespaces=nsmap).text == 'true' else False
        vectorFieldCategory = FieldCategory(e.find('vectorFieldCategory', namespaces=nsmap).text)
        vectorFieldCodeName = e.find('vectorFieldCodeName', namespaces=nsmap).text
        vectorField = getFieldInstance(vectorFieldCategory, vectorFieldCodeName)
        vectorScaleFactor = e.find('vectorScaleFactor', namespaces=nsmap).text
        vectorNumMax = int(e.find('vectorNumMax', namespaces=nsmap).text)
        vectorFixedLength = True if e.find('vectorFixedLength', namespaces=nsmap).text == 'true' else False

        stepSize = e.find('stepSize', namespaces=nsmap).text
        maxSteps = int(e.find('maxSteps', namespaces=nsmap).text)
        maxLength = e.find('maxLength', namespaces=nsmap).text
        accuracyControl = True if e.find('accuracyControl', namespaces=nsmap).text == 'true' else False
        tolerance = e.find('tolerance', namespaces=nsmap).text
        streamlineType = StreamlineType(e.find('streamlineType', namespaces=nsmap).text)
        lineWidth = e.find('lineWidth', namespaces=nsmap).text

        renderOptions = stream_scale.markLegacy(propsFromElement(e, 'renderOptions'))   # GH RS S-P1

        displayItemsElement = e.find('displayItems', namespaces=nsmap)

        displayItems: dict[UUID, DisplayItem] = {}
        for displayItemElement in displayItemsElement.findall('displayItem', namespaces=nsmap):
            item = DisplayItem.fromElement(displayItemElement)
            displayItems[item.scaffoldUuid] = item

        graphic = Graphic(uuid=uuid,
                          name=name,
                          field=field,
                          fieldComponent=fieldComponent,
                          time=time,
                          fieldDisplayName=fieldDisplayName,
                          numberOfLevels=numberOfLevels,
                          useNodeValues=useNodeValues,
                          relevantScaffoldsOnly=relevantScaffoldsOnly,
                          useCustomRange=useCustomRange,
                          customRangeMin=customRangeMin,
                          customRangeMax=customRangeMax,
                          clipToRange=clipToRange,
                          useCustomColorScheme=useCustomColorScheme,
                          colorScheme=colorScheme,
                          customMinColor=customMinColor,
                          customMaxColor=customMaxColor,
                          includeVectors=includeVectors,
                          vectorField=vectorField,
                          vectorScaleFactor=vectorScaleFactor,
                          vectorNumMax=vectorNumMax,
                          vectorFixedLength=vectorFixedLength,
                          displayItems=displayItems,
                          stepSize=stepSize,
                          maxSteps=maxSteps,
                          maxLength=maxLength,
                          accuracyControl=accuracyControl,
                          tolerance=tolerance,
                          streamlineType=streamlineType,
                          lineWidth=lineWidth,
                          renderOptions=renderOptions)

        for item in displayItems.values():
            item.instanceUpdated.asyncConnect(graphic._displayItemUpdated)

        return graphic

    def toElement(self):
        displayItemsElement = E('displayItems')
        for item in self.displayItems.values():
            displayItemsElement.append(item.toElement())

        return E('graphic',
                 E('uuid', str(self.uuid)),
                 E('name', self.name),
                 E('fieldCategory', self.field.category.value),
                 E('fieldCodeName', self.field.codeName),
                 E('fieldComponent', str(self.fieldComponent.value)),
                 E('time', self.time),
                 E('fieldDisplayName', self.fieldDisplayName),
                 E('numberOfLevels', str(self.numberOfLevels)),
                 E('useNodeValues', self.useNodeValues),
                 E('relevantScaffoldsOnly', self.relevantScaffoldsOnly),
                 E('useCustomRange', self.useCustomRange),
                 E('customRangeMin', self.customRangeMin),
                 E('customRangeMax', self.customRangeMax),
                 E('clipToRange', self.clipToRange),
                 E('useCustomColorScheme', self.useCustomColorScheme),
                 E('colorScheme', self.colorScheme.value),
                 E('customMinColor', self.customMinColor.name()),
                 E('customMaxColor', self.customMaxColor.name()),
                 E('includeVectors', self.includeVectors),
                 E('vectorFieldCategory', self.vectorField.category.value),
                 E('vectorFieldCodeName', self.vectorField.codeName),
                 E('vectorScaleFactor', self.vectorScaleFactor),
                 E('vectorNumMax', str(self.vectorNumMax)),
                 E('vectorFixedLength', self.vectorFixedLength),
                 E('stepSize', self.stepSize),
                 E('maxSteps', str(self.maxSteps)),
                 E('maxLength', self.maxLength),
                 E('accuracyControl', self.accuracyControl),
                 E('tolerance', self.tolerance),
                 E('streamlineType', self.streamlineType.value),
                 E('lineWidth', self.lineWidth),
                 propsToElement('renderOptions', self.renderOptions),
                 displayItemsElement)

    def xpath(self):
        return f'/graphic[uuid="{str(self.uuid)}"]'

    def saveToCoreDB(self):
        # CoreDB writes must run inside a transaction (require_transaction).
        # Wrapped here so all callers (add/edit/display-item changes) are covered.
        with coredb.CoreDB():
            if coredb.CoreDB().exists(self.GRAPHICS_PATH + self.xpath()):
                coredb.CoreDB().removeElement(self.GRAPHICS_PATH + self.xpath())
            coredb.CoreDB().addElement(self.GRAPHICS_PATH, self.toElement())

    async def _displayItemUpdated(self, scaffold: UUID):
        self.saveToCoreDB()

    async def notifyReportUpdated(self):
        self.saveToCoreDB()
        await self.instanceUpdated.emit(self.uuid)

    def getValueRange(self, useNodeValues: bool, relevantScaffoldsOnly: bool) -> tuple[float, float]:
        if len(self.displayItems) == 0:
            return getattr(self, 'rangeWithoutSurfaces', (0, 1))        # RG-180: loaded streamlines

        rMin = float('inf')
        rMax = float('-inf')

        for item in self.displayItems.values():
            if getattr(item, 'dataSet', None) is None:
                continue   # W2-E A-12: its scaffold is gone (see updatePolyMesh)
            if relevantScaffoldsOnly:
                if  not item.visibility or item.solidColor:
                    continue

            if self.field.type == FieldType.VECTOR:
                valueRange = item.getVectorRange(self.field, self.fieldComponent, useNodeValues)
            else:
                valueRange = item.getScalarRange(self.field, useNodeValues)

            rMin = min(rMin, valueRange[0])
            rMax = max(rMax, valueRange[1])

        if rMin == float('inf') or rMax == float('-inf'):
            return 0, 1

        return rMin, rMax

    async def updatePolyMesh(self):
        # GH R3T: the read is readGraphicMesh (no change to the graphic until
        # it is complete; one shared mesh for every graphic at a time)
        mesh = await readGraphicMesh(self)
        mesh.applyTo(self)
        await self.instanceUpdated.emit(self.uuid)

    def getDefaultFieldDisplayName(self) -> str:
        if self.field.type == FieldType.VECTOR:
            return f'{self.field.text} ({VECTOR_COMPONENT_TEXTS[self.fieldComponent]})'
        else:
            return self.field.text

    def hasScaffold(self, scaffoldUuid: UUID) -> bool:
        return scaffoldUuid in self.displayItems

    def getScaffolds(self) -> list[UUID]:
        return list(self.displayItems.keys())

    def getDisplayItem(self, scaffoldUuid: UUID) -> DisplayItem:
        return self.displayItems[scaffoldUuid]

    async def addDisplayItem(self, item: DisplayItem):
        self.displayItems[item.scaffoldUuid] = item
        item.instanceUpdated.asyncConnect(self._displayItemUpdated)
        await self.displayItemAdded.emit(item.scaffoldUuid)
        self.saveToCoreDB()

    async def removeDisplayItem(self, scaffoldUuid: UUID):
        await self.displayItemRemoving.emit(scaffoldUuid)
        del self.displayItems[scaffoldUuid]
        await self.displayItemRemoved.emit(scaffoldUuid)
        self.saveToCoreDB()


@dataclass
class GraphicMesh:
    """What ``Graphic.updatePolyMesh`` sets, read for one time (GH R3T).

    ``readGraphicMesh`` reads it without changing the graphic; ``applyTo``
    sets it with no await, so the graphic dialog can run the read as a
    cancellable job and leave the graphic as it was on a cancel (T11)."""
    time: str
    polyMesh: vtkMultiBlockDataSet
    internalMesh: 'vtkUnstructuredGrid | VolumeRef'
    dataSets: dict = dataClassField(default_factory=dict)   # scaffold uuid -> dataset (None: scaffold gone)
    # R11.14 A2.4 P1: the handle on the volume (foamflow.volume_ops).  In the
    # enforce phase it is also ``internalMesh``; ``polyMesh`` is then boundary only.
    volumeRef: 'VolumeRef | None' = None

    def applyTo(self, graphic) -> None:
        graphic.time = self.time
        graphic.polyMesh = self.polyMesh
        graphic.internalMesh = self.internalMesh
        old = getattr(graphic, 'volumeRef', None)
        graphic.volumeRef = self.volumeRef
        if old is not None and old is not self.volumeRef:
            from foamflow import volume_ops
            volume_ops.release(old)     # the graphic's previous volume (A2.4 P1)
        for uid, item in graphic.displayItems.items():
            if uid in self.dataSets:
                item.dataSet = self.dataSets[uid]
        graphic.rangeMin, graphic.rangeMax = graphic.getValueRange(
            graphic.useNodeValues, graphic.relevantScaffoldsOnly)


async def readGraphicMesh(graphic, time: str = None, scaffolds=None) -> GraphicMesh:
    """``graphic``'s mesh at ``time`` (default: its own) with the surfaces
    ``scaffolds`` (default: its display items) cut from it; ``graphic`` is
    not changed.

    One mesh for every graphic: the block comes from the time cache (a
    shallow copy over the reader's arrays), the coordinate vector is added
    once per block and the internal mesh merged once per time and region set
    (internal_mesh_cache); each graphic gets its own shallow copies."""
    import logging
    from foamflow import volume_ops
    from foamflow.base.render.time_cache import schedulePrefetch
    from foamflow.volume_ops import _case_volume; from foamflow.volume_ops.rules import withPointFields
    from foamflow.services.results.results_context import TimeUnavailable
    from foamflow.services.results.results_service import ResultsService

    logger = logging.getLogger(__name__)
    time = str(graphic.time if time is None else time)
    caseRoot = FileSystem.caseRoot()
    context = ResultsService.instance().context(caseRoot)
    timeValue = float(time)
    try:
        mBlock = await _case_volume.caseTimeBlock(caseRoot, timeValue)
    except TimeUnavailable:
        # W1-B: never snap silently.  The graphic's time is gone (results
        # deleted, case switched): show the latest time and say so; with no
        # time at all, show the mesh.  AmbiguousTime propagates.
        latest = context.latest_value()
        if latest is None:
            logger.warning('graphic %s: t=%s unavailable and the case has no '
                           'time directories; showing the mesh only', graphic.uuid, time)
            mBlock = await _case_volume.caseMeshBlock()     # FF-1115a: the data server's reader
        else:
            retarget = context.resolve(latest).dir_name
            logger.warning('graphic %s: t=%s is not available; showing the latest '
                           'time t=%s instead', graphic.uuid, time, retarget)
            try:        # FA-A55-10: the user is told the picture is from another time
                from foamflow.view.results.graphics import results_notice
                results_notice.tell(f'Time {time} is no longer available; showing the '
                                    f'latest time {retarget} instead.')
            except Exception:       # noqa: BLE001 - DFX-A6: the retarget is logged above; so is this
                logger.warning('graphic %s: the time-change notice could not be shown',
                               graphic.uuid, exc_info=True)
            time = retarget
            timeValue = float(latest)
            mBlock = await _case_volume.caseTimeBlock(caseRoot, timeValue)

    coordsFieldName = getSolverFieldName(COORDINATE)
    polyMesh = regionView(await addCoordinateVector(mBlock, coordsFieldName), getattr(graphic, 'region', ''))
    if _case_volume.volumeInServer():
        # R11.14 A2 enforce: the read the data server holds is the graphic's volume (with the
        # coordinate vector added there); the window has its boundary only, no cells.
        internalMesh = None
        volumeRef = await _holdVolumeInServer(caseRoot, time, timeValue, graphic, mBlock, coordsFieldName)
    else:
        # GH S11 (FRZ-10): one merged internal mesh per time and region set, shared
        # by the graphics (internal_mesh_cache); padding and append in the VTK worker.
        internalMesh = await _case_volume.localInternalMesh(polyMesh, (coordsFieldName,), collectInternalMesh)
        # R11.14 A2.4 P1: the volume is held by volume_ops (local mode: here, on the
        # VTK worker; server mode: in A2.3's data server) and named by a VolumeRef.
        volumeRef = await _holdVolume(caseRoot, time, timeValue, graphic, polyMesh, internalMesh)
    if volume_ops.client.ENFORCE:
        internalMesh = volumeRef
        polyMesh = boundaryOnly(polyMesh)
        volume_ops.client.tagBlock(polyMesh, volumeRef)

    dataSets = {}
    for uid in (list(graphic.displayItems) if scaffolds is None else scaffolds):
        # W2-E A-12 (W1-E guard): a deleted scaffold leaves its item empty
        # instead of aborting the whole graphic.
        scaffold = ScaffoldsDB().findScaffold(uid)
        if scaffold is None:
            logger.warning('graphic %s: scaffold %s no longer exists; '
                           'its display item is skipped', graphic.uuid, uid)
            dataSets[uid] = None
            continue
        dataSets[uid] = await withPointFields(await scaffold.getDataSet(polyMesh))   # RG-83

    try:
        schedulePrefetch(caseRoot, timeValue, context.time_values())
    except Exception:
        logger.debug('time prefetch not scheduled', exc_info=True)
    return GraphicMesh(time=time, polyMesh=polyMesh, internalMesh=internalMesh, dataSets=dataSets,
                       volumeRef=volumeRef)


async def _holdVolume(caseRoot, time: str, timeValue: float, graphic, polyMesh, internalMesh) -> 'VolumeRef | None':
    """Hand the graphic's volume to volume_ops and return its ``VolumeRef`` (A2.4 P1)."""
    import logging
    from foamflow import volume_ops
    source = volume_ops.SERIAL
    try:
        from foamflow.services.results.results_service import ResultsService
        resolved = ResultsService.instance().context(caseRoot).resolve(timeValue).source
        source = resolved if isinstance(resolved, str) and resolved else source
    except Exception:       # noqa: BLE001 - no time directory (mesh only): one folder
        logging.getLogger(__name__).debug('source of t=%s not resolved', time, exc_info=True)
    try:
        from foamflow.base.render.time_cache import GLOBAL_TIME_CACHE
        generation = GLOBAL_TIME_CACHE.generation
    except Exception:       # noqa: BLE001 - no time cache: one generation
        generation = 0
    try:
        return await volume_ops.holdAsync(str(caseRoot), time, polyMesh, internalMesh,
                                          region=getattr(graphic, 'region', '') or '',
                                          source=source, generation=generation)
    except Exception:       # noqa: BLE001 - report phase: the window still has the grid
        if volume_ops.client.ENFORCE:
            raise
        logging.getLogger(__name__).warning('graphic %s: volume not handed to volume_ops',
                                            getattr(graphic, 'uuid', '?'), exc_info=True)
        return None


async def _holdVolumeInServer(caseRoot, time: str, timeValue: float, graphic, mBlock, coordinates):
    """The ref of the read the data server holds for ``graphic`` (enforce phase): one more
    holder of the read the time cache kept (``holdTime`` of that time answers with its ref, no
    second read; the time cache asked the server for the coordinate vector ``coordinates``)."""
    from foamflow import volume_ops
    source = volume_ops.SERIAL
    try:
        from foamflow.services.results.results_service import ResultsService
        resolved = ResultsService.instance().context(caseRoot).resolve(timeValue).source
        source = resolved if isinstance(resolved, str) and resolved else source
    except Exception:       # noqa: BLE001 - no time directory (mesh only): one folder
        import logging
        logging.getLogger(__name__).debug('source of t=%s not resolved', time, exc_info=True)
    try:
        from foamflow.base.render.time_cache import GLOBAL_TIME_CACHE
        generation = GLOBAL_TIME_CACHE.generation
    except Exception:       # noqa: BLE001
        generation = 0
    return await volume_ops.client.holdTime(str(caseRoot), timeValue, getattr(graphic, 'region', '') or '',
                                            source, generation, timeName=time)


def boundaryOnly(mBlock):
    """A copy of ``mBlock`` with only its polydata (volume_ops.view.boundaryOnly)."""
    from foamflow.volume_ops.view import boundaryOnly as _boundaryOnly
    return _boundaryOnly(mBlock)


# W3-P2: on a multiphaseEuler case the defaults field = vectorField = VELOCITY
# name `U`, which does not exist there; they become the first phase velocity.
_graphicPostInitPlainDefaults = Graphic.__post_init__


def _graphicPostInitPerPhaseDefaults(self):
    from foamflow.openfoam.solver_field import perPhaseDefault
    self.field = perPhaseDefault(self.field)
    self.vectorField = perPhaseDefault(self.vectorField)
    _graphicPostInitPlainDefaults(self)


Graphic.__post_init__ = _graphicPostInitPerPhaseDefaults


# Wave 4 GFX (S-OVR): saveToCoreDB validates before it writes and, when the
# save is refused or the write fails, rolls the LIVE object back to what is
# persisted.  Before, a refused value stayed on the in-memory graphic (and
# was rendered) while CoreDB kept the old one.
_graphicSaveToCoreDBUnchecked = Graphic.saveToCoreDB

#: Graphic fields toElement/fromElement persist (the live-rollback set).
_PERSISTED_GRAPHIC_FIELDS = (
    'name', 'field', 'fieldComponent', 'time', 'fieldDisplayName', 'numberOfLevels',
    'useNodeValues', 'relevantScaffoldsOnly', 'useCustomRange', 'customRangeMin',
    'customRangeMax', 'clipToRange', 'useCustomColorScheme', 'colorScheme',
    'customMinColor', 'customMaxColor', 'includeVectors', 'vectorField',
    'vectorScaleFactor', 'vectorNumMax', 'vectorFixedLength', 'stepSize', 'maxSteps',
    'maxLength', 'accuracyControl', 'tolerance', 'streamlineType', 'lineWidth')
_PERSISTED_ITEM_FIELDS = (
    'visibility', 'opacity', 'solidColor', 'color', 'edges', 'faces', 'frontFaceCulling',
    'vectorsOn', 'streamlinesOn', 'maxNumberOfSamplePoints',
    'streamlinesIntegrateForward', 'streamlinesIntegrateBackward', 'itemType')


def _persistedElement(graphic):
    try:
        path = Graphic.GRAPHICS_PATH + graphic.xpath()
        if coredb.CoreDB().exists(path):
            import copy
            return copy.deepcopy(coredb.CoreDB().getElement(path))
    except Exception:
        return None
    return None


def restoreGraphicFromElement(graphic, element) -> None:
    """Set ``graphic``'s persisted fields IN PLACE from ``element`` (dicts are
    mutated, not replaced, so views holding them keep the same objects)."""
    saved = Graphic.fromElement(element)
    for name in _PERSISTED_GRAPHIC_FIELDS:
        setattr(graphic, name, getattr(saved, name))
    graphic.renderOptions.clear()
    graphic.renderOptions.update(saved.renderOptions)
    for uid, savedItem in saved.displayItems.items():
        item = graphic.displayItems.get(uid)
        if item is None:
            continue
        for name in _PERSISTED_ITEM_FIELDS:
            setattr(item, name, getattr(savedItem, name))
        item.properties.clear()
        item.properties.update(savedItem.properties)


def _saveToCoreDBValidated(self):
    from foamflow.base.graphic.validation import GraphicValidationError, graphicProblems
    problems = graphicProblems(self)
    if problems:
        element = _persistedElement(self)
        if element is not None:
            restoreGraphicFromElement(self, element)
        raise GraphicValidationError(problems)
    before = _persistedElement(self)
    try:
        _graphicSaveToCoreDBUnchecked(self)
    except Exception:
        if before is not None:
            restoreGraphicFromElement(self, before)
        raise


Graphic.saveToCoreDB = _saveToCoreDBValidated


# Wave 4 GFX: the results API sets colours from '#rrggbb' text without
# importing QtGui itself (API_CONTRACTS GFX-03: QColor <-> '#rrggbb').
_HEX_COLOUR_DIGITS = frozenset('0123456789abcdefABCDEF')


def colorFromHex(text) -> QColor:
    """``QColor`` for ``'#rrggbb'``; ValueError for anything else."""
    value = str(text or '').strip()
    if len(value) != 7 or value[0] != '#' or not set(value[1:]) <= _HEX_COLOUR_DIGITS:
        raise ValueError(f'not a #rrggbb colour: {text!r}')
    colour = QColor.fromString(value)
    if not colour.isValid():
        raise ValueError(f'not a #rrggbb colour: {text!r}')
    return colour


# GH CM: the map a SAVED graphic draws with when its project stores no map (or
# an empty one).  It is what such graphics always drew with, and it equals the
# XSD default of graphic/colorScheme that migration backfills.  It is not the
# new-graphic default (color_scheme.DEFAULT_COLORMAP) and must not follow it:
# old projects must not change colours silently.
STORED_COLORMAP_FALLBACK = ColormapScheme.BlueToRedRainbow


def _storedColorScheme(e) -> ColormapScheme:
    """The colour map a saved graphic element stores.

    GH CM: a graphic saved without a map (or with an empty one) keeps drawing
    with the map it always drew with (STORED_COLORMAP_FALLBACK), never with the
    new-graphic default.  An unknown name still raises, as before.
    """
    text = (e.findtext('colorScheme', namespaces=nsmap) or '').strip()
    return ColormapScheme(text) if text else STORED_COLORMAP_FALLBACK


# --------------------------------------------------------------------------- #
# W4-GFX B1 (Phase E): a graphic showing an expression output pins that
# expression's output field name in the same CoreDB transaction as its save
# (decision D-4), and registers as the expressions' 'graphic' reference slot, so
# an expression in use cannot be deleted (EXP-10/11).  One save path for the
# Classic dialog, the workspace editor and the results API.
# --------------------------------------------------------------------------- #
_saveToCoreDBUnpinned = Graphic.saveToCoreDB


def _saveToCoreDBPinned(self):
    from foamflow.base.graphic.graphic_fields import graphicExpressionFields, pinExpressionOutputs
    if not graphicExpressionFields(self):
        return _saveToCoreDBUnpinned(self)
    with coredb.CoreDB():
        pinExpressionOutputs(self)
        _saveToCoreDBUnpinned(self)


Graphic.saveToCoreDB = _saveToCoreDBPinned

from foamflow.base.graphic.graphic_fields import registerExpressionSlot  # noqa: E402

registerExpressionSlot()


# --------------------------------------------------------------------------- #
# P3 G-17: a graphic drawn on one region of a multi-region case.  The region is
# the render option ``region`` ('' = every region, the default); updatePolyMesh
# hands the scaffolds a view of the read mesh in which the other regions keep
# their boundaries (a boundary surface of any region still draws) but lose
# their internal mesh, so a cut, iso-surface or region surface, and the
# graphic's internal mesh and value range, come from the chosen region only.
# --------------------------------------------------------------------------- #
GRAPHIC_REGION_OPTION = 'region'


def _graphicRegion(self) -> str:
    return str((self.renderOptions or {}).get(GRAPHIC_REGION_OPTION, '') or '')


Graphic.region = property(_graphicRegion)


def regionView(mBlock, region: str):
    """``mBlock`` with the internal mesh of every block but ``region``'s
    removed; ``mBlock`` itself for '' or a single-region case.  A region the
    read mesh does not have raises LookupError."""
    if not region:
        return mBlock
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
    from foamflow.services.results_api._plot_frames import _named_children, mesh_regions
    regions = mesh_regions(mBlock)
    if regions == ['']:
        return mBlock
    if region not in regions:
        raise LookupError(f'region {region!r} is not in the case read '
                          f'(regions: {", ".join(regions)})')
    out = vtkMultiBlockDataSet()
    out.SetNumberOfBlocks(mBlock.GetNumberOfBlocks())
    for i in range(mBlock.GetNumberOfBlocks()):
        block = mBlock.GetBlock(i)
        name = mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME()) if mBlock.HasMetaData(i) else None
        if isinstance(block, vtkMultiBlockDataSet) and name != region and name in _named_children(mBlock):
            kept = vtkMultiBlockDataSet()
            for j in range(block.GetNumberOfBlocks()):
                child = block.GetMetaData(j).Get(vtkCompositeDataSet.NAME()) if block.HasMetaData(j) else None
                if child == 'internalMesh':
                    continue
                k = kept.GetNumberOfBlocks()
                kept.SetBlock(k, block.GetBlock(j))
                if child is not None:
                    kept.GetMetaData(k).Set(vtkCompositeDataSet.NAME(), child)
            block = kept
        out.SetBlock(i, block)
        if name is not None:
            out.GetMetaData(i).Set(vtkCompositeDataSet.NAME(), name)
    return out


# ---- R11.26 D6: an edit of a shared colour scale reaches every graphic that shares it ---- #
_saveOne = Graphic.saveToCoreDB


def _saveWithSharers(self):
    _saveOne(self)
    if not (self.renderOptions or {}).get('colormap.linkGroup'):
        return
    from foamflow.base.graphic import colour_sharing
    from foamflow.base.graphic.graphics_db import GraphicsDB
    from foamflow.core_utils import tasks
    changed, left = colour_sharing.follow(self, list(GraphicsDB().getVisualReports().values()))
    if left:
        _saveOne(self)
    for other in changed:
        _saveOne(other)
        if hasattr(other, 'instanceUpdated'):
            redraw = other.instanceUpdated.emit(other.uuid)
            try:
                tasks.spawn(redraw, owner=tasks.PROJECT, name='shared colour scale')
            except RuntimeError:            # no event loop: nothing is on screen
                redraw.close()


_saveWithSharers.__doc__ = _saveOne.__doc__
Graphic.saveToCoreDB = _saveWithSharers
