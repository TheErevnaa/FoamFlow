#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
from enum import Enum, IntEnum, auto
from uuid import UUID

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QLabel, QWidget, QHBoxLayout
from vtkmodules.vtkCommonColor import vtkNamedColors
from vtkmodules.vtkCommonCore import vtkCommand, vtkLookupTable
from vtkmodules.vtkCommonDataModel import vtkDataObject, vtkUnstructuredGrid
from vtkmodules.vtkFiltersCore import (vtkGlyph3D, vtkMaskPoints, vtkPassThrough,
                                       vtkQuadricDecimation, vtkTriangleFilter)
from vtkmodules.vtkFiltersFlowPaths import vtkStreamTracer
from vtkmodules.vtkFiltersModeling import vtkRibbonFilter
from vtkmodules.vtkFiltersSources import vtkArrowSource
from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

from PySide6.QtCore import QTimer
from vtkmodules.vtkFiltersCore import vtkThresholdPoints

from foamflow.base.graphic.graphic import Graphic, StreamlineType
from foamflow.base.graphic import props_xml as propsutil
from foamflow.base.render import filters as rfilters
from foamflow.base.render import sources as rsources
from foamflow.base.render.animation import PulseAnimator
from foamflow.base.field import Field
from foamflow.base.graphic.display_item import DisplayItem
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.openfoam.solver_field import getSolverFieldName

from foamflow_core.vtk_threads import vtk_run_in_thread
from widgets.rendering.rendering_widget import RenderingWidget


class ColorMode(Enum):
    SOLID = auto()  # noqa: E221
    FIELD = auto()  # noqa: E221


class DisplayMode(Enum):
    WIREFRAME      = auto()  # noqa: E221
    SURFACE        = auto()  # noqa: E221
    SURFACE_EDGE   = auto()  # noqa: E221


class Glyph3DArray(IntEnum):
    SCALARS = 0
    VECTORS = 1
    NORMALS = 2
    COLOR_SCALARS = 3


class Column(IntEnum):
    NAME_COLUMN = 0
    TYPE_COLUMN = auto()
    COLOR_COLUMN = auto()
    # CUT_ICON_COLUMN = auto()
    # VISIBLE_ICON_COLUMN = auto()


class DisplayControl(QTreeWidgetItem):
    def __init__(self, parent, did: UUID, graphic: Graphic,
                 displayItem: DisplayItem, internalMesh: vtkUnstructuredGrid,
                 field: Field, useNodeValues: bool,
                 lookupTable: vtkLookupTable, view: RenderingWidget,
                 *, layerRegistry=None, layerOwner=''):
        super().__init__(parent)

        self._did = did
        self._graphic = graphic
        self._displayItem = displayItem
        self._internalMesh = internalMesh
        self._field = field
        self._useNodeValues = useNodeValues
        self._lookupTable = lookupTable
        self._view = view
        self._layerRegistry = layerRegistry
        self._layerOwner = layerOwner or f'display:{did}'
        self._processorLookupTable = vtkLookupTable()
        self._processorLookupTable.SetNumberOfTableValues(32)
        self._processorLookupTable.SetHueRange(0.0, 0.85)
        self._processorLookupTable.SetSaturationRange(0.75, 0.75)
        self._processorLookupTable.SetValueRange(0.85, 0.85)
        self._processorLookupTable.Build()

        self._scaffoldMapper: vtkPolyDataMapper = vtkPolyDataMapper()
        self._scaffoldMapper.SetInputData(self._displayItem.dataSet)
        self._fullResMapperData = self._displayItem.dataSet
        self._lodProxyData = None
        self._lodInteracting = False
        self._lodObserverTags = []
        if displayItem.solidColor:
            self._scaffoldMapper.ScalarVisibilityOff()
        else:
            self._scaffoldMapper.ScalarVisibilityOn()

        self._scaffoldMapper.SetColorModeToMapScalars()
        self._scaffoldMapper.UseLookupTableScalarRangeOn()
        self._scaffoldMapper.InterpolateScalarsBeforeMappingOn()
        self._scaffoldMapper.SetLookupTable(lookupTable)
        self._applyScalarInterpolationMode()

        self._scaffoldActor: vtkActor = vtkActor()
        self._scaffoldActor.SetMapper(self._scaffoldMapper)
        self._scaffoldActor.GetProperty().SetDiffuse(0.3)
        self._scaffoldActor.GetProperty().SetOpacity(displayItem.opacity)
        self._scaffoldActor.GetProperty().SetAmbient(0.3)
        self._scaffoldActor.SetObjectName(str(self._did))
        self._scaffoldActor.SetVisibility(displayItem.visibility)
        self._scaffoldActor.GetProperty().SetColor(displayItem.color.redF(),
                                                   displayItem.color.greenF(),
                                                   displayItem.color.blueF())
        self._scaffoldActor.GetProperty().SetEdgeColor(vtkNamedColors().GetColor3d('Gray'))
        self._scaffoldActor.GetProperty().SetLineWidth(1.0)
        if displayItem.frontFaceCulling:
            self._scaffoldActor.GetProperty().FrontfaceCullingOn()

        self._vectorMask: vtkMaskPoints = None
        self._vectorArrow: vtkArrowSource = None
        self._vectorGlyph: vtkGlyph3D = None
        self._vectorMapper: vtkPolyDataMapper = None
        self._vectorActor: vtkActor = None

        self._streamMask: vtkMaskPoints = None
        self._streamMapper: vtkPolyDataMapper = None
        self._streamActor: vtkActor = None
        self._streamArrowMask: vtkMaskPoints = None
        self._streamArrowGlyph: vtkGlyph3D = None
        self._streamArrowMapper: vtkPolyDataMapper = None
        self._streamArrowActor: vtkActor = None

        self._highlighted = False
        self._closed = False
        self._pipelineGeneration = 0
        self._lodTask = None

        self._colorWidget = QLabel()

        self.setText(Column.NAME_COLUMN, displayItem.name)
        typeString = ScaffoldsDB().scaffoldTypeString(displayItem.scaffoldUuid)
        self.setText(Column.TYPE_COLUMN, typeString)

        self._updateColorColumn()

        self._applyDisplayMode()

        self._addActor(self._scaffoldActor)
        self._installInteractionLod()

        # Re-apply appearance when the DisplayItem is edited from outside this
        # view (e.g. the Results workspace property panel). Persistence is
        # handled separately by Graphic._displayItemUpdated on the same signal.
        self._displayItem.instanceUpdated.asyncConnect(self._onDisplayItemAppearanceChanged)

        self._task = asyncio.create_task(self.updateScaffoldInfo(), name=str(self._did))

    async def updateScaffoldInfo(self):
        self.setText(Column.NAME_COLUMN, self._displayItem.name)
        await self.executePipeline()

    async def _onDisplayItemAppearanceChanged(self, scaffoldUuid: UUID):
        """Re-apply visibility / opacity / color / color-mode / display-mode
        from the DisplayItem to the live actors so an external edit (Results
        workspace) renders immediately. Mirrors the per-property setters; does
        not touch the data pipeline or call markUpdated()."""
        item = self._displayItem

        self._scaffoldActor.SetVisibility(item.visibility)

        opacity = item.opacity
        self._scaffoldActor.GetProperty().SetOpacity(opacity)
        if self._vectorActor is not None:
            self._vectorActor.GetProperty().SetOpacity(opacity)
        if self._streamActor is not None:
            self._streamActor.GetProperty().SetOpacity(opacity)

        r, g, b = item.color.redF(), item.color.greenF(), item.color.blueF()
        self._scaffoldActor.GetProperty().SetColor(r, g, b)
        if self._vectorActor is not None:
            self._vectorActor.GetProperty().SetColor(r, g, b)
        if self._streamArrowActor is not None:
            self._streamArrowActor.GetProperty().SetColor(r, g, b)
        if self._streamActor is not None:
            self._streamActor.GetProperty().SetCoatColor(r, g, b)

        if item.solidColor:
            self._scaffoldMapper.ScalarVisibilityOff()
            if self._vectorMapper is not None:
                self._vectorMapper.ScalarVisibilityOff()
            if self._streamMapper is not None:
                self._streamMapper.ScalarVisibilityOff()
            if self._streamArrowMapper is not None:
                self._streamArrowMapper.ScalarVisibilityOff()
        else:
            self._scaffoldMapper.ScalarVisibilityOn()
            if self._vectorMapper is not None:
                self._vectorMapper.ScalarVisibilityOn()
            if self._streamMapper is not None:
                self._streamMapper.ScalarVisibilityOn()
            if self._streamArrowMapper is not None:
                self._streamArrowMapper.ScalarVisibilityOn()

        if not self._highlighted:
            self._applyDisplayMode()

        self._updateColorColumn()
        self._view.refresh()

    # def setField(self, field: Field, useNodeValues: bool):
    #     if field == self._field and useNodeValues == self._useNodeValues:
    #         print('same field configured')
    #         return

    #     self._field = field
    #     self._useNodeValues = useNodeValues

    #     self._setField(field, useNodeValues)

    async def _setField(self, field: Field, useNodeValues: bool):
        self._applyScalarInterpolationMode()
        if self._applyProcessorColoring():
            self._scaffoldMapper.Update()
            return

        self._scaffoldMapper.SetLookupTable(self._lookupTable)
        self._scaffoldMapper.UseLookupTableScalarRangeOn()
        if useNodeValues:
            self._scaffoldMapper.SetScalarModeToUsePointFieldData()
        else:
            self._scaffoldMapper.SetScalarModeToUseCellFieldData()

        solverFieldName = getSolverFieldName(field)
        self._scaffoldMapper.SelectColorArray(solverFieldName)

        self._scaffoldMapper.Update()

        if self._vectorActor is not None:
            self._vectorMapper.SelectColorArray(solverFieldName)
            self._vectorMapper.Update()

        if self._streamActor is not None:
            self._streamMapper.SelectColorArray(solverFieldName)
            self._streamMapper.Update()

    def _applyProcessorColoring(self) -> bool:
        if not propsutil.getBool(self._displayItem.properties, 'color.processor'):
            return False
        data = self._fullResMapperData or self._displayItem.dataSet
        if data is None:
            return False
        names = ('processor', 'Processor', 'procID', 'procId', 'ProcID',
                 'ProcessId', 'ProcessID', 'vtkProcessId',
                 'vtkOriginalProcessIds')

        pointData = data.GetPointData() if hasattr(data, 'GetPointData') else None
        cellData = data.GetCellData() if hasattr(data, 'GetCellData') else None
        for name in names:
            if pointData is not None and pointData.GetArray(name) is not None:
                self._scaffoldMapper.SetScalarModeToUsePointFieldData()
                self._scaffoldMapper.SelectColorArray(name)
                self._scaffoldMapper.SetLookupTable(self._processorLookupTable)
                self._scaffoldMapper.UseLookupTableScalarRangeOff()
                self._scaffoldMapper.ScalarVisibilityOn()
                return True
            if cellData is not None and cellData.GetArray(name) is not None:
                self._scaffoldMapper.SetScalarModeToUseCellFieldData()
                self._scaffoldMapper.SelectColorArray(name)
                self._scaffoldMapper.SetLookupTable(self._processorLookupTable)
                self._scaffoldMapper.UseLookupTableScalarRangeOff()
                self._scaffoldMapper.ScalarVisibilityOn()
                return True
        return False

    def _applyScalarInterpolationMode(self):
        banded = propsutil.getBool(self._graphic.renderOptions, 'colormap.banded')
        mappers = [self._scaffoldMapper,
                   getattr(self, '_vectorMapper', None),
                   getattr(self, '_streamMapper', None)]
        for mapper in mappers:
            if mapper is None:
                continue
            if banded:
                mapper.InterpolateScalarsBeforeMappingOff()
            else:
                mapper.InterpolateScalarsBeforeMappingOn()

    @property
    def opacity(self) -> float:
        return self._displayItem.opacity

    @property
    def graphicUuid(self) -> UUID:
        return self._graphic.uuid

    @property
    def color(self) -> QColor:
        return self._displayItem.color

    @property
    def visibility(self) -> bool:
        return self._displayItem.visibility

    def did(self) -> UUID:
        return self._did

    @property
    def displayItem(self) -> DisplayItem:
        return self._displayItem

    def actors(self):
        actors = [self._scaffoldActor]
        for name in ('_vectorActor', '_streamActor', '_streamArrowActor',
                     '_contourLinesActor', '_pulseActor', '_seedPreviewActor'):
            actor = getattr(self, name, None)
            if actor is not None:
                actors.append(actor)
        return actors

    def _addActor(self, actor) -> None:
        if self._layerRegistry is not None:
            self._layerRegistry.add_actor(self._layerOwner, actor)
        else:
            self._view.addActor(actor)

    def _removeActor(self, actor) -> None:
        if actor is None:
            return
        if self._layerRegistry is not None:
            self._layerRegistry.remove_actor(self._layerOwner, actor)
        else:
            self._view.removeActor(actor)

    @property
    def colorMode(self) -> ColorMode:
        if self._displayItem.solidColor:
            return ColorMode.SOLID
        else:
            return ColorMode.FIELD

    @property
    def displayMode(self) -> DisplayMode:
        if self._displayItem.edges and self._displayItem.faces:
            return DisplayMode.SURFACE_EDGE
        elif self._displayItem.faces:
            return DisplayMode.SURFACE
        elif self._displayItem.edges:
            return DisplayMode.WIREFRAME
        else:
            raise AssertionError

    @property
    def frontFaceCulling(self) -> bool:
        return self._displayItem.frontFaceCulling

    @property
    def vectorsOn(self) -> bool:
        return self._displayItem.vectorsOn

    @property
    def streamlinesOn(self) -> bool:
        return self._displayItem.streamlinesOn

    def setupColorWidget(self, treeWidget: QTreeWidget):
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(9, 1, 9, 1)
        layout.addWidget(self._colorWidget)
        # self._colorWidget.setFrameShape(QFrame.Shape.Box)
        self._colorWidget.setMinimumSize(16, 16)
        treeWidget.setItemWidget(self, Column.COLOR_COLUMN, widget)

    async def setActorVisible(self, visibility):
        self._displayItem.visibility = visibility

        self._scaffoldActor.SetVisibility(visibility)

        self._updateColorColumn()

        await self._displayItem.markUpdated()

    async def setDisplayMode(self, mode: DisplayMode):
        if mode == DisplayMode.SURFACE_EDGE:
            self._displayItem.edges = True
            self._displayItem.faces = True
        elif mode == DisplayMode.SURFACE:
            self._displayItem.edges = False
            self._displayItem.faces = True
        elif mode == DisplayMode.WIREFRAME:
            self._displayItem.edges = True
            self._displayItem.faces = False
        else:
            raise AssertionError

        await self._displayItem.markUpdated()

        if not self._highlighted:
            self._applyDisplayMode()

    def _applyDisplayMode(self):
        props = self._displayItem.properties
        if self._displayItem.edges:
            self._scaffoldActor.GetProperty().EdgeVisibilityOn()
        else:
            self._scaffoldActor.GetProperty().EdgeVisibilityOff()

        if self._displayItem.faces:
            self._scaffoldActor.GetProperty().SetRepresentationToSurface()
        else:
            self._scaffoldActor.GetProperty().SetRepresentationToWireframe()

        edgeColor = QColor(propsutil.getStr(props, 'edge.color', '#808080'))
        if edgeColor.isValid():
            self._scaffoldActor.GetProperty().SetEdgeColor(
                edgeColor.redF(), edgeColor.greenF(), edgeColor.blueF())
        self._scaffoldActor.GetProperty().SetAmbient(
            propsutil.getFloat(props, 'light.ambient', 0.3))
        self._scaffoldActor.GetProperty().SetDiffuse(
            propsutil.getFloat(props, 'light.diffuse', 0.3))

    async def cullFrontFace(self):
        self._displayItem.frontFaceCulling = True
        self._scaffoldActor.GetProperty().FrontfaceCullingOn()
        await self._displayItem.markUpdated()

    async def revealFrontFace(self):
        self._displayItem.frontFaceCulling = False
        self._scaffoldActor.GetProperty().FrontfaceCullingOff()
        await self._displayItem.markUpdated()

    async def setOpacity(self, opacity):
        self._displayItem.opacity = opacity

        self._scaffoldActor.GetProperty().SetOpacity(opacity)

        if self._vectorActor is not None:
            self._vectorActor.GetProperty().SetOpacity(opacity)

        if self._streamActor is not None:
            self._streamActor.GetProperty().SetOpacity(opacity)

        await self._displayItem.markUpdated()

    def applySceneDisplay(self, visible: bool, opacity: float):
        """Apply per-scene visibility/opacity without mutating the saved
        DisplayItem. Scene compositor settings are independent of the graphic's
        base display settings."""
        visible = bool(visible)
        opacity = float(opacity)
        self._scaffoldActor.GetProperty().SetOpacity(opacity)
        self._scaffoldActor.SetVisibility(
            visible and self._displayItem.visibility)
        if self._vectorActor is not None:
            self._vectorActor.GetProperty().SetOpacity(opacity)
            self._vectorActor.SetVisibility(
                visible and self._displayItem.vectorsOn)
        if self._streamActor is not None:
            self._streamActor.GetProperty().SetOpacity(opacity)
            self._streamActor.SetVisibility(
                visible and self._displayItem.streamlinesOn)
        if self._streamArrowActor is not None:
            self._streamArrowActor.GetProperty().SetOpacity(opacity)
            self._streamArrowActor.SetVisibility(
                visible and self._displayItem.streamlinesOn)

    async def setActorColor(self, color: QColor):
        self._displayItem.color = color

        self._scaffoldActor.GetProperty().SetColor(color.redF(), color.greenF(), color.blueF())

        if self._vectorActor is not None:
            self._vectorActor.GetProperty().SetColor(color.redF(), color.greenF(), color.blueF())

        if self._streamActor is not None:
            self._streamActor.GetProperty().SetCoatColor(color.redF(), color.greenF(), color.blueF())
        if self._streamArrowActor is not None:
            self._streamArrowActor.GetProperty().SetColor(color.redF(), color.greenF(), color.blueF())

        self._updateColorColumn()

        await self._displayItem.markUpdated()

    async def setColorMode(self, mode: ColorMode):
        if mode == ColorMode.SOLID:
            self._displayItem.solidColor = True
            self._scaffoldMapper.ScalarVisibilityOff()
            if self._vectorActor is not None:
                self._vectorMapper.ScalarVisibilityOff()
            if self._streamMapper is not None:
                self._streamMapper.ScalarVisibilityOff()
        elif mode == ColorMode.FIELD:
            self._displayItem.solidColor = False
            self._scaffoldMapper.ScalarVisibilityOn()
            if self._vectorActor is not None:
                self._vectorMapper.ScalarVisibilityOn()
            if self._streamMapper is not None:
                self._streamMapper.ScalarVisibilityOn()
        else:
            raise AssertionError

        self._updateColorColumn()

        await self._displayItem.markUpdated()

    def setHighlighted(self, highlighted):
        if self._highlighted != highlighted:
            self._highlighted = highlighted
            if highlighted:
                self._highlightOn()
            else:
                self._highlightOff()

    def _highlightOn(self):
        self._scaffoldActor.GetProperty().SetRepresentationToSurface()
        self._scaffoldActor.GetProperty().EdgeVisibilityOn()
        self._scaffoldActor.GetProperty().SetDiffuse(0.6)
        self._scaffoldActor.GetProperty().SetEdgeColor(vtkNamedColors().GetColor3d('Magenta'))
        self._scaffoldActor.GetProperty().SetLineWidth(2)

    def _highlightOff(self):
        self._applyDisplayMode()
        self._scaffoldActor.GetProperty().SetDiffuse(0.3)
        self._scaffoldActor.GetProperty().SetEdgeColor(vtkNamedColors().GetColor3d('Gray'))
        self._scaffoldActor.GetProperty().SetLineWidth(1)

    def _updateColorColumn(self):
        if self._displayItem.visibility or self._displayItem.vectorsOn or self._displayItem.streamlinesOn:
            if self._displayItem.solidColor:
                color = self._displayItem.color
                self._colorWidget.setStyleSheet(
                    f'background-color: rgb({color.red()}, {color.green()}, {color.blue()});'
                    'border: 1px solid LightGrey; border-radius: 3px;')
            else:
                self._colorWidget.setStyleSheet(
                    'background-color: qlineargradient(x1: 0, y1: 0,x2: 1, y2: 1, stop: 0 #ff0000, stop: 0.33 #ffff00, stop: 0.66 #00c0ff, stop: 1 #c000ff);'
                    'border: 1px solid LightGrey; border-radius: 3px;')
        else:
            self._colorWidget.setStyleSheet('')


    def close(self):
        self._closed = True
        self._pipelineGeneration += 1
        task = getattr(self, '_task', None)
        if task is not None and not task.done():
            task.cancel()
        self._task = None
        lodTask = getattr(self, '_lodTask', None)
        if lodTask is not None and not lodTask.done():
            lodTask.cancel()
        self._lodTask = None
        try:
            self._displayItem.instanceUpdated.disconnect(self._onDisplayItemAppearanceChanged)
        except Exception:
            logger.debug('Display item update signal already disconnected',
                         exc_info=True)

        self._removeActor(self._scaffoldActor)

        if getattr(self, '_contourLinesActor', None) is not None:
            self._removeActor(self._contourLinesActor)

        if getattr(self, '_pulseTimer', None) is not None:
            self._pulseTimer.stop()
        if getattr(self, '_pulseActor', None) is not None:
            self._removeActor(self._pulseActor)
        if getattr(self, '_seedPreviewActor', None) is not None:
            self._removeActor(self._seedPreviewActor)
        if getattr(self, '_streamArrowActor', None) is not None:
            self._removeActor(self._streamArrowActor)

        interactor = self._view.interactor()
        for tag in getattr(self, '_lodObserverTags', []):
            try:
                interactor.RemoveObserver(tag)
            except Exception:
                logger.debug('VTK LOD observer already removed', exc_info=True)
        self._lodObserverTags = []

        if self._vectorActor is not None:
            self._removeActor(self._vectorActor)

        if self._streamActor is not None:
            self._removeActor(self._streamActor)

    async def showVectors(self):
        if self._vectorActor is None:
            await self._setUpVectors()

        self._displayItem.vectorsOn = True

        self._vectorActor.SetVisibility(True)

        await self._displayItem.markUpdated()

        self._updateColorColumn()

    async def hideVectors(self):
        if self._vectorActor is None:
            return

        self._displayItem.vectorsOn = False

        self._vectorActor.SetVisibility(False)

        await self._displayItem.markUpdated()

        self._updateColorColumn()

    # ------------------------------------------------------------------ #
    # Vectors (R1-T3 / R3-T4): pipeline delegates to foamflow.base.render.
    # Per-item typed controls come from DisplayItem.properties; when absent
    # the legacy defaults below reproduce pre-overhaul behavior exactly.
    # ------------------------------------------------------------------ #
    def _vectorPipelineSignature(self):
        props = self._displayItem.properties
        return (propsutil.getStr(props, 'vector.style', 'arrow'),
                propsutil.getBool(props, 'vector.inPlane', False),
                propsutil.getStr(props, 'vector.sampling', 'random'))

    def _prepareVectorFilterPipeline(self):
        props = self._displayItem.properties
        self._vectorSignature = self._vectorPipelineSignature()
        style = rfilters.GlyphStyle(propsutil.getStr(props, 'vector.style', 'arrow'))

        cfg = rfilters.GlyphConfig(
            style=style,
            vectorArray=getSolverFieldName(self._graphic.vectorField),
            scaleFactor=float(self._graphic.vectorScaleFactor),
            fixedLength=self._graphic.vectorFixedLength,
            maxPoints=self._displayItem.maxNumberOfSamplePoints,
            randomSampling=propsutil.getStr(props, 'vector.sampling', 'random') == 'random',
            stride=propsutil.getInt(props, 'vector.stride', 1))

        self._vectorMask, self._vectorGlyph = rfilters.makeGlyphPipeline(cfg)
        self._vectorGlyph.SetColorModeToColorByScalar()

        # In-plane projection (G-V4): project U onto the scaffold plane
        self._vectorProjector = None
        if propsutil.getBool(props, 'vector.inPlane', False):
            normal = propsutil.getFloats(props, 'vector.planeNormal', (0.0, 0.0, 1.0))
            self._vectorProjector = rfilters.makeInPlaneProjector(
                normal, getSolverFieldName(self._graphic.vectorField))

        self._vectorMapper = vtkPolyDataMapper()
        self._vectorMapper.SetColorModeToMapScalars()
        self._vectorMapper.UseLookupTableScalarRangeOn()
        self._vectorMapper.SetLookupTable(self._lookupTable)
        self._vectorMapper.SetScalarModeToUsePointFieldData()

        self._vectorActor = vtkActor()
        self._vectorActor.SetMapper(self._vectorMapper)
        self._vectorActor.GetProperty().SetDiffuse(0.3)
        self._vectorActor.GetProperty().SetAmbient(0.3)
        self._vectorActor.SetObjectName(str(self._did))

        self._addActor(self._vectorActor)

    async def _setUpVectors(self):
        if (self._vectorActor is not None
                and getattr(self, '_vectorSignature', None) != self._vectorPipelineSignature()):
            # structural options changed -> rebuild glyph pipeline
            self._removeActor(self._vectorActor)
            self._vectorActor = None

        if self._vectorActor is None:
            self._prepareVectorFilterPipeline()

        props = self._displayItem.properties

        if self._vectorProjector is not None:
            self._vectorProjector.SetInputData(self._displayItem.dataSet)
            self._vectorMask.SetInputConnection(self._vectorProjector.GetOutputPort())
            vectorField = f'{getSolverFieldName(self._graphic.vectorField)}_inPlane'
        else:
            self._vectorMask.SetInputData(self._displayItem.dataSet)
            vectorField = getSolverFieldName(self._graphic.vectorField)

        self._vectorMask.SetMaximumNumberOfPoints(self._displayItem.maxNumberOfSamplePoints)
        self._vectorGlyph.SetScaleFactor(float(self._graphic.vectorScaleFactor))
        self._vectorGlyph.SetInputArrayToProcess(
            Glyph3DArray.VECTORS.value, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS, vectorField)

        # length clamp (G-V2)
        clampMin = propsutil.getFloat(props, 'vector.clampMin', 0.0)
        clampMax = propsutil.getFloat(props, 'vector.clampMax', 0.0)
        if clampMax > clampMin > 0.0 or (clampMax > 0.0 and clampMin == 0.0 and clampMax > 0.0):
            self._vectorGlyph.ClampingOn()
            self._vectorGlyph.SetRange(clampMin, clampMax)
        else:
            self._vectorGlyph.ClampingOff()

        # independent color field (G-V5): '' -> legacy (graphic color field)
        colorFieldName = propsutil.getStr(props, 'vector.colorField', '')
        if colorFieldName == 'fixed':
            colorField = None
        elif colorFieldName:
            colorField = colorFieldName
        else:
            colorField = getSolverFieldName(self._graphic.field)

        if colorField is not None:
            self._vectorGlyph.SetInputArrayToProcess(
                Glyph3DArray.COLOR_SCALARS.value, 0, 0,
                vtkDataObject.FIELD_ASSOCIATION_POINTS, colorField)

        if self._graphic.vectorFixedLength:
            self._vectorGlyph.SetScaleModeToDataScalingOff()
        else:
            self._vectorGlyph.SetScaleModeToScaleByVector()

        # These pipeline objects feed an actor already owned by the live
        # renderer.  Mutating them in a worker races VTK's render traversal.
        # Detached, expensive scaffold filtering is handled separately below;
        # live pipeline attachment/mutation remains on the GUI thread.
        self._vectorGlyph.Update()

        self._vectorMapper.SetInputData(self._vectorGlyph.GetOutput())

        if self._displayItem.solidColor or colorField is None:
            self._vectorMapper.ScalarVisibilityOff()
            color = self._displayItem.color
            self._vectorActor.GetProperty().SetColor(color.redF(), color.greenF(), color.blueF())
        else:
            self._vectorMapper.ScalarVisibilityOn()
            self._vectorMapper.SelectColorArray(colorField)

        self._vectorMapper.Update()

        self._vectorActor.GetProperty().SetOpacity(self._displayItem.opacity)
        self._vectorActor.SetVisibility(self._displayItem.vectorsOn)

    # ------------------------------------------------------------------ #
    # Streamlines / Pathlines (R2-T1..T5): seed framework, termination,
    # tube/ribbon-twist styles, ToF/seed-ID coloring and pulse animation.
    # ------------------------------------------------------------------ #
    def _prepareStreamFilterPipeline(self):
        self._streamMask = vtkMaskPoints()
        self._streamMask.SetOnRatio(1)
        self._streamMask.RandomModeOn()
        self._streamMask.SetRandomModeType(vtkMaskPoints.SPATIALLY_STRATIFIED)

        self._streamTracer = vtkStreamTracer()
        self._streamTracer.SetComputeVorticity(True)
        self._streamTracer.SetIntegrationStepUnit(vtkStreamTracer.LENGTH_UNIT)

        self._streamMapper = vtkPolyDataMapper()
        self._streamMapper.SetColorModeToMapScalars()
        self._streamMapper.UseLookupTableScalarRangeOn()
        self._streamMapper.SetLookupTable(self._lookupTable)
        self._streamMapper.SetScalarModeToUsePointFieldData()

        self._streamActor = vtkActor()
        self._streamActor.SetMapper(self._streamMapper)
        self._streamActor.GetProperty().SetDiffuse(0.3)
        self._streamActor.GetProperty().SetAmbient(0.3)
        self._streamActor.SetObjectName(str(self._did))

        self._addActor(self._streamActor)

        # pulse (comet) support, built lazily
        self._pulseTimer = None
        self._pulseAnimator = None
        self._pulseThreshold = None
        self._pulseActor = None
        self._seedPreviewActor = None

    def _buildSeedConfig(self) -> 'rsources.SeedConfig | None':
        """Seed framework (R2-T1). Returns None for the legacy behavior
        (random sample of scaffold points)."""
        props = self._displayItem.properties
        seedType = propsutil.getStr(props, 'seed.type', 'scaffold')
        if seedType in ('', 'scaffold'):
            return None
        return rsources.SeedConfig(
            seedType=rsources.SeedType(seedType),
            point1=propsutil.getFloats(props, 'seed.p1', (0.0, 0.0, 0.0)),
            point2=propsutil.getFloats(props, 'seed.p2', (1.0, 0.0, 0.0)),
            normal=propsutil.getFloats(props, 'seed.normal', (0.0, 0.0, 1.0)),
            radius=propsutil.getFloat(props, 'seed.radius', 0.1),
            count=propsutil.getInt(props, 'seed.count', 20),
            nx=propsutil.getInt(props, 'seed.nx', 10),
            ny=propsutil.getInt(props, 'seed.ny', 10))

    async def _setUpStreamlines(self):
        if self._streamActor is None:
            self._prepareStreamFilterPipeline()

        props = self._displayItem.properties

        # ---- seeds -----------------------------------------------------
        seedCfg = self._buildSeedConfig()
        if seedCfg is None:
            self._streamMask.SetInputData(self._displayItem.dataSet)
            self._streamMask.SetMaximumNumberOfPoints(self._displayItem.maxNumberOfSamplePoints)
            self._streamTracer.SetSourceConnection(self._streamMask.GetOutputPort())
            seedPolyData = None
        else:
            seedPolyData = rsources.makeSeedPoints(seedCfg)
            self._streamTracer.SetSourceData(seedPolyData)

        self._updateSeedPreview(seedPolyData if propsutil.getBool(props, 'seed.preview') else None)

        # ---- integrator / termination -----------------------------------
        if self._graphic.accuracyControl:
            self._streamTracer.SetIntegratorType(vtkStreamTracer.RUNGE_KUTTA45)
        else:
            self._streamTracer.SetIntegratorType(vtkStreamTracer.RUNGE_KUTTA4)

        self._streamTracer.SetInitialIntegrationStep(float(self._graphic.stepSize))
        self._streamTracer.SetMinimumIntegrationStep(min(float(self._graphic.stepSize) * 0.1, 0.01))
        self._streamTracer.SetMaximumIntegrationStep(max(float(self._graphic.stepSize) * 10, 1.0))
        self._streamTracer.SetMaximumError(float(self._graphic.tolerance))
        self._streamTracer.SetMaximumNumberOfSteps(self._graphic.maxSteps)
        self._streamTracer.SetMaximumPropagation(float(self._graphic.maxLength))
        self._streamTracer.SetTerminalSpeed(
            propsutil.getFloat(props, 'stream.terminalSpeed', 1.0e-12))

        if self._displayItem.streamlinesIntegrateForward and self._displayItem.streamlinesIntegrateBackward:
            self._streamTracer.SetIntegrationDirectionToBoth()
        elif self._displayItem.streamlinesIntegrateForward:
            self._streamTracer.SetIntegrationDirectionToForward()
        elif self._displayItem.streamlinesIntegrateBackward:
            self._streamTracer.SetIntegrationDirectionToBackward()
        else:
            raise AssertionError

        self._streamTracer.SetInputData(self._internalMesh)

        # ---- style: line / ribbon / tube (R2-T3) -------------------------
        styleName = propsutil.getStr(props, 'stream.style', '')
        if not styleName:
            styleName = self._graphic.streamlineType.value
        if styleName == 'tube':
            self._streamDeco = rfilters.makeTubeFilter(rfilters.TubeConfig(
                radius=propsutil.getFloat(props, 'tube.radius', float(self._graphic.lineWidth) / 2),
                sides=propsutil.getInt(props, 'tube.sides', 12),
                radiusByArray=propsutil.getStr(props, 'tube.radiusByArray', '') or None,
                radiusFactor=propsutil.getFloat(props, 'tube.radiusFactor', 4.0)))
            self._streamDeco.SetInputConnection(self._streamTracer.GetOutputPort())
        elif styleName == StreamlineType.RIBBON.value:
            if propsutil.getBool(props, 'ribbon.twist', False):
                self._streamDeco = rfilters.makeRibbonFilter(
                    width=float(self._graphic.lineWidth) / 2, twistByVorticity=True)
            else:
                self._streamDeco = vtkRibbonFilter()
                self._streamDeco.SetWidth(float(self._graphic.lineWidth) / 2)
                self._streamDeco.SetAngle(0)
                self._streamDeco.VaryWidthOff()
            self._streamDeco.SetInputConnection(self._streamTracer.GetOutputPort())
        elif styleName == StreamlineType.LINE.value:
            self._streamDeco = vtkPassThrough()
            self._streamDeco.SetInputConnection(self._streamTracer.GetOutputPort())
            self._streamActor.GetProperty().SetLineWidth(float(self._graphic.lineWidth))
            pattern = propsutil.getStr(props, 'stream.linePattern', 'solid')
            prop = self._streamActor.GetProperty()
            if hasattr(prop, 'SetLineStipplePattern'):
                if pattern == 'dashed':
                    prop.SetLineStipplePattern(0xF0F0)
                    prop.SetLineStippleRepeatFactor(1)
                elif pattern == 'dotted':
                    prop.SetLineStipplePattern(0xAAAA)
                    prop.SetLineStippleRepeatFactor(1)
                else:
                    prop.SetLineStipplePattern(0xFFFF)
        else:
            raise AssertionError

        self._streamDeco.Update()

        self._streamMapper.SetInputData(self._streamDeco.GetOutput())

        # ---- coloring: field / time-of-flight / seed id (R2-T4) ----------
        colorMode = propsutil.getStr(props, 'stream.colorMode', 'field')
        if self._displayItem.solidColor:
            self._streamMapper.ScalarVisibilityOff()
        elif colorMode == 'tof':
            self._streamMapper.ScalarVisibilityOn()
            self._streamMapper.SetScalarModeToUsePointFieldData()
            self._streamMapper.SelectColorArray('IntegrationTime')
            arr = self._streamDeco.GetOutput().GetPointData().GetArray('IntegrationTime')
            self._streamMapper.UseLookupTableScalarRangeOff()
            if arr is not None:
                self._streamMapper.SetScalarRange(arr.GetRange())
        elif colorMode == 'seedId':
            self._streamMapper.ScalarVisibilityOn()
            self._streamMapper.SetScalarModeToUseCellFieldData()
            self._streamMapper.SelectColorArray('SeedIds')
            arr = self._streamDeco.GetOutput().GetCellData().GetArray('SeedIds')
            self._streamMapper.UseLookupTableScalarRangeOff()
            if arr is not None:
                self._streamMapper.SetScalarRange(arr.GetRange())
        else:
            self._streamMapper.ScalarVisibilityOn()
            self._streamMapper.SetScalarModeToUsePointFieldData()
            self._streamMapper.UseLookupTableScalarRangeOn()
            self._streamMapper.SelectColorArray(getSolverFieldName(self._graphic.field))

        self._streamMapper.Update()

        self._streamActor.GetProperty().SetOpacity(self._displayItem.opacity)
        self._streamActor.SetVisibility(self._displayItem.streamlinesOn)

        self._setUpStreamArrows(props)
        self._setUpPulse()

    def _clearStreamArrows(self):
        if self._streamArrowActor is not None:
            self._removeActor(self._streamArrowActor)
        self._streamArrowMask = None
        self._streamArrowGlyph = None
        self._streamArrowMapper = None
        self._streamArrowActor = None

    def _setUpStreamArrows(self, props):
        if not propsutil.getBool(props, 'stream.arrows', False):
            self._clearStreamArrows()
            return
        output = self._streamTracer.GetOutput() if self._streamTracer is not None else None
        vectorField = getSolverFieldName(self._graphic.vectorField)
        pointData = output.GetPointData() if output is not None else None
        if pointData is None or pointData.GetArray(vectorField) is None:
            self._clearStreamArrows()
            return

        if self._streamArrowActor is None:
            self._streamArrowMask = vtkMaskPoints()
            self._streamArrowMask.RandomModeOff()
            arrow = vtkArrowSource()
            arrow.SetTipResolution(12)
            arrow.SetTipLength(0.35)
            arrow.SetTipRadius(0.08)
            self._streamArrowGlyph = vtkGlyph3D()
            self._streamArrowGlyph.SetSourceConnection(arrow.GetOutputPort())
            self._streamArrowGlyph.SetInputConnection(
                self._streamArrowMask.GetOutputPort())
            self._streamArrowGlyph.SetVectorModeToUseVector()
            self._streamArrowGlyph.OrientOn()
            self._streamArrowGlyph.SetColorModeToColorByScalar()
            self._streamArrowMapper = vtkPolyDataMapper()
            self._streamArrowMapper.SetInputConnection(
                self._streamArrowGlyph.GetOutputPort())
            self._streamArrowMapper.SetLookupTable(self._lookupTable)
            self._streamArrowMapper.UseLookupTableScalarRangeOn()
            self._streamArrowMapper.SetScalarModeToUsePointFieldData()
            self._streamArrowActor = vtkActor()
            self._streamArrowActor.SetMapper(self._streamArrowMapper)
            self._streamArrowActor.SetObjectName(str(self._did))
            self._addActor(self._streamArrowActor)

        self._streamArrowMask.SetInputData(output)
        self._streamArrowMask.SetOnRatio(max(
            1, propsutil.getInt(props, 'stream.arrowSpacing', 20)))
        self._streamArrowGlyph.SetScaleFactor(
            propsutil.getFloat(props, 'stream.arrowScale',
                               max(0.001, float(self._graphic.lineWidth) * 0.15)))
        self._streamArrowGlyph.SetInputArrayToProcess(
            Glyph3DArray.VECTORS.value, 0, 0,
            vtkDataObject.FIELD_ASSOCIATION_POINTS, vectorField)

        if self._displayItem.solidColor:
            color = self._displayItem.color
            self._streamArrowMapper.ScalarVisibilityOff()
            self._streamArrowActor.GetProperty().SetColor(
                color.redF(), color.greenF(), color.blueF())
        else:
            self._streamArrowMapper.ScalarVisibilityOn()
            self._streamArrowMapper.SelectColorArray(
                getSolverFieldName(self._graphic.field))
        self._streamArrowActor.GetProperty().SetOpacity(self._displayItem.opacity)
        self._streamArrowActor.SetVisibility(self._displayItem.streamlinesOn)
        self._streamArrowMapper.Update()

    # ---- seed preview (R2-T1) ------------------------------------------ #
    def _updateSeedPreview(self, seedPolyData):
        if self._seedPreviewActor is not None:
            self._removeActor(self._seedPreviewActor)
            self._seedPreviewActor = None
        if seedPolyData is None:
            return
        mapper = vtkPolyDataMapper()
        mapper.SetInputData(seedPolyData)
        mapper.ScalarVisibilityOff()
        actor = vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetRepresentationToPoints()
        actor.GetProperty().SetPointSize(6)
        actor.GetProperty().RenderPointsAsSpheresOn()
        actor.GetProperty().SetColor(1.0, 0.85, 0.1)
        self._seedPreviewActor = actor
        self._addActor(actor)

    # ---- pulse animation / comets (R2-T5) ------------------------------- #
    def _setUpPulse(self):
        props = self._displayItem.properties
        mode = propsutil.getStr(props, 'pulse.mode', 'off')

        if mode == 'off' or not self._displayItem.streamlinesOn:
            self._tearDownPulse()
            return

        if self._pulseThreshold is None:
            self._pulseThreshold = vtkThresholdPoints()
            self._pulseThreshold.SetInputArrayToProcess(
                0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS, 'IntegrationTime')

            mapper = vtkPolyDataMapper()
            mapper.SetInputConnection(self._pulseThreshold.GetOutputPort())
            mapper.SetColorModeToMapScalars()
            mapper.SetLookupTable(self._lookupTable)
            mapper.UseLookupTableScalarRangeOn()
            mapper.SetScalarModeToUsePointFieldData()
            mapper.SelectColorArray(getSolverFieldName(self._graphic.field))
            mapper.ScalarVisibilityOn()

            self._pulseActor = vtkActor()
            self._pulseActor.SetMapper(mapper)
            self._pulseActor.GetProperty().SetRepresentationToPoints()
            self._pulseActor.GetProperty().SetPointSize(5)
            self._pulseActor.GetProperty().RenderPointsAsSpheresOn()
            self._pulseActor.SetObjectName(str(self._did))
            self._addActor(self._pulseActor)

        self._pulseThreshold.SetInputConnection(self._streamTracer.GetOutputPort())

        self._pulseAnimator = PulseAnimator(
            pulseWidth=propsutil.getFloat(props, 'pulse.width', 0.1),
            continuous=(mode == 'continuous'))
        self._pulseSpeed = propsutil.getFloat(props, 'pulse.speed', 0.2)

        # dim the carrier lines so comets stand out
        self._streamActor.GetProperty().SetOpacity(min(0.25, self._displayItem.opacity))

        if self._pulseTimer is None:
            self._pulseTimer = QTimer()
            self._pulseTimer.setInterval(33)   # ~30 fps (R2-T5 DoD)
            self._pulseTimer.timeout.connect(self._pulseTick)
        self._pulseTimer.start()

    def _tearDownPulse(self):
        if self._pulseTimer is not None:
            self._pulseTimer.stop()
        if self._pulseActor is not None:
            self._pulseActor.SetVisibility(False)
            self._view.refresh()

    def _pulseTick(self):
        if self._pulseAnimator is None or self._streamTracer is None:
            return
        output = self._streamTracer.GetOutput()
        arr = output.GetPointData().GetArray('IntegrationTime') if output else None
        if arr is None:
            return
        lo, hi = arr.GetRange()
        if hi <= lo:
            return
        self._pulseAnimator.advance(self._pulseTimer.interval() / 1000.0, self._pulseSpeed)
        start, end = self._pulseAnimator.window()
        span = hi - lo
        w0 = lo + (start % 1.0) * span
        w1 = lo + min(end, 1.0 if not self._pulseAnimator.continuous else end) * span
        if w1 > hi:           # wrap for continuous mode: show head segment
            w1 = hi
        self._pulseThreshold.ThresholdBetween(w0, min(w1, hi))
        self._pulseThreshold.Update()
        self._pulseActor.SetVisibility(True)
        self._view.refresh()

    # ------------------------------------------------------------------ #
    # Scaffold filter chain (R3-T1/T3/T5/T6): clip -> threshold/iso-volume
    # -> warp -> (banded) contours, all driven by DisplayItem.properties.
    # ------------------------------------------------------------------ #
    def _computeFilteredDataSet(self):
        """Runs in a worker thread. Returns filtered vtkPolyData, or None
        when no filter is active (legacy passthrough)."""
        props = self._displayItem.properties
        data = self._displayItem.dataSet
        if data is None:
            return None

        from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
        tail = None

        def connect(f):
            nonlocal tail
            if tail is None:
                f.SetInputDataObject(data)
            else:
                f.SetInputConnection(tail.GetOutputPort())
            return f

        # ---- clip (G-F1)
        shape = propsutil.getStr(props, 'clip.shape', '')
        if shape:
            cfg = rfilters.ClipConfig(
                shape=rfilters.ClipShape(shape),
                origin=propsutil.getFloats(props, 'clip.origin', (0, 0, 0)),
                normal=propsutil.getFloats(props, 'clip.normal', (0, 0, 1)),
                bounds=propsutil.getFloats(props, 'clip.bounds', (0, 1, 0, 1, 0, 1)),
                radius=propsutil.getFloat(props, 'clip.radius', 0.1),
                invert=propsutil.getBool(props, 'clip.invert'))
            if propsutil.getBool(props, 'clip.crinkle'):
                tail = connect(rfilters.makeCrinkleClip(cfg))
            else:
                tail = connect(rfilters.makeClipFilter(cfg))
            geo = vtkGeometryFilter()
            geo.SetInputConnection(tail.GetOutputPort())
            tail = geo

        # ---- threshold / iso-volume (G-F2/F3)
        threshField = propsutil.getStr(props, 'thresh.field', '')
        if threshField:
            thresh = rfilters.makeThreshold(
                threshField,
                propsutil.getFloat(props, 'thresh.min', 0.0),
                propsutil.getFloat(props, 'thresh.max', 1.0),
                self._useNodeValues)
            tail = connect(thresh)
            geo = vtkGeometryFilter()
            geo.SetInputConnection(tail.GetOutputPort())
            tail = geo

        # ---- warp (G-C5/C6)
        warpMode = propsutil.getStr(props, 'warp.mode', '')
        if warpMode:
            warpField = propsutil.getStr(props, 'warp.field', '') \
                or getSolverFieldName(self._graphic.field)
            factor = propsutil.getFloat(props, 'warp.factor', 1.0)
            if warpMode == 'vector':
                tail = connect(rfilters.makeWarpByVector(warpField, factor))
            else:
                tail = connect(rfilters.makeWarpByScalar(warpField, factor))
            geo = vtkGeometryFilter()
            geo.SetInputConnection(tail.GetOutputPort())
            tail = geo

        # ---- banded contours (G-C1)
        contourMode = propsutil.getStr(props, 'contour.mode', '')
        if contourMode in ('banded', 'both'):
            levels = self._contourLevels(props)
            banded = rfilters.makeBandedContours(
                getSolverFieldName(self._graphic.field), levels)
            tail = connect(banded)

        if tail is None:
            return None
        tail.Update()
        output = tail.GetOutputDataObject(0)
        detached = output.NewInstance()
        detached.DeepCopy(output)
        return detached

    def _updateContourLines(self):
        """Contour lines (+ labels) as an overlay actor (G-C2)."""
        props = self._displayItem.properties
        mode = propsutil.getStr(props, 'contour.mode', '')
        wantLines = mode in ('lines', 'both')

        if getattr(self, '_contourLinesActor', None) is not None:
            self._removeActor(self._contourLinesActor)
            self._contourLinesActor = None

        if not wantLines or self._displayItem.dataSet is None:
            return

        levels = self._contourLevels(props)
        fieldName = getSolverFieldName(self._graphic.field)
        if propsutil.getBool(props, 'contour.labels'):
            contour, _stripper, mapper = rfilters.makeLabeledContourPipeline(
                fieldName, levels, self._useNodeValues)
        else:
            contour = rfilters.makeContourLines(fieldName, levels, self._useNodeValues)
            mapper = vtkPolyDataMapper()
            mapper.SetInputConnection(contour.GetOutputPort())
            mapper.ScalarVisibilityOff()
        contour.SetInputDataObject(self._displayItem.dataSet)
        contour.Update()

        actor = vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetColor(0.1, 0.1, 0.1)
        actor.GetProperty().SetLineWidth(1.5)
        actor.SetObjectName(str(self._did))
        actor.SetVisibility(self._displayItem.visibility)
        self._contourLinesActor = actor
        self._addActor(actor)

    def _contourLevels(self, props):
        text = propsutil.getStr(props, 'contour.levels', '')
        if text:
            levels = []
            for raw in text.replace(';', ',').split(','):
                try:
                    levels.append(float(raw.strip()))
                except ValueError:
                    pass
            if len(levels) >= 2:
                return sorted(levels)
        bands = propsutil.getInt(props, 'contour.bands', 10)
        return rfilters.levelValues(self._graphic.rangeMin,
                                    self._graphic.rangeMax, bands)

    async def executePipeline(self):
        self._pipelineGeneration += 1
        generation = self._pipelineGeneration
        filtered = await vtk_run_in_thread(self._computeFilteredDataSet)
        if self._closed or generation != self._pipelineGeneration:
            return
        if filtered is not None:
            self._fullResMapperData = filtered
        else:
            self._fullResMapperData = self._displayItem.dataSet
        if not self._lodInteracting:
            self._scaffoldMapper.SetInputData(self._fullResMapperData)
        self._scheduleLodProxy(generation)

        self._updateContourLines()

        self._scaffoldMapper.Update()

        if self._displayItem.vectorsOn or self._vectorActor is not None:
            await self._setUpVectors()

        if self._displayItem.streamlinesOn or self._streamActor is not None:
            await self._setUpStreamlines()

        await self._setField(self._graphic.field, self._graphic.useNodeValues)

    # ------------------------------------------------------------------ #
    # Interaction LOD (G4-T2)
    # ------------------------------------------------------------------ #
    def _installInteractionLod(self):
        interactor = self._view.interactor()
        if interactor is None:
            return
        self._lodObserverTags = [
            interactor.AddObserver(vtkCommand.StartInteractionEvent,
                                   self._onInteractionStart),
            interactor.AddObserver(vtkCommand.EndInteractionEvent,
                                   self._onInteractionEnd),
        ]

    @staticmethod
    def _buildLodProxy(data):
        """Build a detached interaction proxy; safe to run in a worker."""
        if data is None:
            return None
        try:
            nCells = data.GetNumberOfCells()
        except Exception:
            return None
        if nCells <= 500000:
            return None
        geo = vtkGeometryFilter()
        geo.SetInputDataObject(data)
        tri = vtkTriangleFilter()
        tri.SetInputConnection(geo.GetOutputPort())
        dec = vtkQuadricDecimation()
        dec.SetInputConnection(tri.GetOutputPort())
        dec.SetTargetReduction(max(0.0, min(0.95, 1.0 - 500000.0 / nCells)))
        dec.VolumePreservationOn()
        dec.Update()
        output = dec.GetOutput()
        detached = output.NewInstance()
        detached.DeepCopy(output)
        return detached

    def _scheduleLodProxy(self, generation):
        if propsutil.getBool(self._displayItem.properties, 'lod.disabled'):
            self._lodProxyData = None
            return
        data = self._fullResMapperData
        if data is None:
            return
        try:
            nCells = data.GetNumberOfCells()
        except Exception:
            return
        if nCells <= 500000:
            self._lodProxyData = None
            return
        old = self._lodTask
        if old is not None and not old.done():
            old.cancel()

        async def build():
            proxy = await vtk_run_in_thread(self._buildLodProxy, data)
            if (not self._closed
                    and generation == self._pipelineGeneration):
                self._lodProxyData = proxy

        self._lodTask = asyncio.create_task(build())

    def _onInteractionStart(self, *_):
        proxy = self._lodProxyData
        if proxy is None:
            return
        self._lodInteracting = True
        self._scaffoldMapper.SetInputData(proxy)
        self._view.refresh()

    def _onInteractionEnd(self, *_):
        if not self._lodInteracting:
            return
        self._lodInteracting = False
        self._scaffoldMapper.SetInputData(self._fullResMapperData)
        self._view.refresh()
