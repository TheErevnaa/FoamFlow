#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging
from enum import Enum, IntEnum, auto
from uuid import UUID

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QLabel, QWidget, QHBoxLayout
from vtkmodules.vtkCommonColor import vtkNamedColors
from vtkmodules.vtkCommonCore import vtkCommand, vtkLookupTable
from vtkmodules.vtkCommonDataModel import vtkDataObject, vtkPolyData, vtkUnstructuredGrid
from vtkmodules.vtkFiltersCore import (vtkGlyph3D, vtkMaskPoints,
                                       vtkQuadricDecimation, vtkTriangleFilter)
from vtkmodules.vtkFiltersFlowPaths import vtkStreamTracer
from vtkmodules.vtkFiltersSources import vtkArrowSource
from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper

from PySide6.QtCore import QTimer
from vtkmodules.vtkFiltersCore import vtkThresholdPoints

from foamflow.base.graphic.graphic import Graphic, StreamlineType
from foamflow.base.graphic import props_xml as propsutil
from foamflow.base.graphic import stream_scale
from foamflow.base.graphic import vector_options
from foamflow.base.render import filters as rfilters
from foamflow.base.render import sources as rsources, safe_mask as rmask
from foamflow.base.render import unsteady_pathlines
from foamflow.base.render import vector_projection, vector_volume
from foamflow.volume_ops import flow_ops
from foamflow.base.render.animation import PulseAnimator
from foamflow.base.field import Field
from foamflow.core_utils import tasks
from foamflow.base.graphic.display_item import DisplayItem
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.openfoam.solver_field import getSolverFieldName
from foamflow.view.results.graphics import busy_overlay, graphic_eye, legend_units
from foamflow.view.results.graphics import offthread_jobs as offthread

from foamflow_core.vtk_threads import vtk_run_in_thread
from widgets.rendering.rendering_widget import RenderingWidget

logger = logging.getLogger(__name__)


def defaultLight(scalarColoured: bool = True):
    """R6-GFX-01: default (ambient, diffuse) of a graphic actor.

    A surface coloured by a field is drawn UNLIT (ambient 1, diffuse 0), so the
    rendered pixel is the legend colour (Fluent / STAR-CCM+ scalar contours are
    unlit; the lit 0.3 / 0.3 default measured pixel = 0.52 x legend + 97, CV-01).
    A solid-colour actor keeps the shaded 0.3 / 0.3 look.  The ``light.ambient``
    / ``light.diffuse`` properties still override this default."""
    return (1.0, 0.0) if scalarColoured else (0.3, 0.3)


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
        _amb, _dif = defaultLight(not displayItem.solidColor)
        self._scaffoldActor.GetProperty().SetDiffuse(_dif)
        self._scaffoldActor.GetProperty().SetOpacity(displayItem.opacity)
        self._scaffoldActor.GetProperty().SetAmbient(_amb)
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

        # GH S11 (FRZ-09): glyphs, streamlines (+ arrows) and contour lines of a
        # large input are computed in the VTK worker; one latest-wins job each.
        self._vectorJob = offthread.LatestJob(self._isAlive, 'vectors')
        self._streamJob = offthread.LatestJob(self._isAlive, 'streamlines')
        self._contourJob = offthread.LatestJob(self._isAlive, 'contour lines')
        busy_overlay.attach(view)     # GH S11 (H1): "Computing..." over the viewport
        self._inputCopies = {}      # slot -> (source, source MTime, shallow copy)
        self._outputCopies = {}     # slot -> (filter output, its MTime, detached copy)
        self._streamTraceData = None    # detached tracer output (arrows, pulse)
        self._streamTraceOwner = None   # the tracer _streamTraceData came from
        self.streamStatus = None        # GH RS S-P3: stream_scale.TraceStatus of the last trace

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

        graphic_eye.sync(self); self._applyLegendVisibility(); self._legendChanged()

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
            self._streamActor.GetProperty().SetColor(r, g, b)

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
        # GFX-011: the vector and stream mappers own their colour mode, array
        # and association (_setUpVectors / _setUpStreamlines), so they are not
        # re-selected to the graphic field here.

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
        from foamflow.view.results.graphics.colormap_scalar_rules import bandedOn; banded = bandedOn(self._graphic.renderOptions)   # noqa: E702  FF-0805: one rule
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
                     '_contourLinesActor', '_pulseActor', '_seedPreviewActor', '_capActor'):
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

        graphic_eye.sync(self); self._legendChanged()

        self._updateColorColumn()

        await _gfx.item_apply(self._displayItem)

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

        await _gfx.item_apply(self._displayItem)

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
        _amb, _dif = defaultLight(not self._displayItem.solidColor)
        if getattr(self, '_streamActor', None) is not None:
            self._streamActor.GetProperty().SetAmbient(_amb)
            self._streamActor.GetProperty().SetDiffuse(_dif)
        self._scaffoldActor.GetProperty().SetAmbient(
            propsutil.getFloat(props, 'light.ambient', _amb))
        self._scaffoldActor.GetProperty().SetDiffuse(
            propsutil.getFloat(props, 'light.diffuse', _dif))

    async def cullFrontFace(self):
        self._displayItem.frontFaceCulling = True
        self._scaffoldActor.GetProperty().FrontfaceCullingOn()
        await _gfx.item_apply(self._displayItem)

    async def revealFrontFace(self):
        self._displayItem.frontFaceCulling = False
        self._scaffoldActor.GetProperty().FrontfaceCullingOff()
        await _gfx.item_apply(self._displayItem)

    async def setOpacity(self, opacity):
        self._displayItem.opacity = opacity

        self._scaffoldActor.GetProperty().SetOpacity(opacity)

        if self._vectorActor is not None:
            self._vectorActor.GetProperty().SetOpacity(opacity)

        if self._streamActor is not None:
            self._streamActor.GetProperty().SetOpacity(opacity)
        _streamArrowFollows(self, opacity=opacity)       # FF-0748: the arrows too
        await _gfx.item_apply(self._displayItem)

    def applySceneDisplay(self, visible: bool, opacity: float):
        """Apply per-scene visibility/opacity without mutating the saved
        DisplayItem. Scene compositor settings are independent of the graphic's
        base display settings."""
        visible = bool(visible)
        opacity = float(opacity)
        self._scaffoldActor.GetProperty().SetOpacity(opacity)
        if self._vectorActor is not None:
            self._vectorActor.GetProperty().SetOpacity(opacity)
        if self._streamActor is not None:
            self._streamActor.GetProperty().SetOpacity(opacity)
        if self._streamArrowActor is not None:
            self._streamArrowActor.GetProperty().SetOpacity(opacity)
        graphic_eye.sync(self, visible)

    async def setActorColor(self, color: QColor):
        self._displayItem.color = color

        self._scaffoldActor.GetProperty().SetColor(color.redF(), color.greenF(), color.blueF())

        if self._vectorActor is not None:
            self._vectorActor.GetProperty().SetColor(color.redF(), color.greenF(), color.blueF())

        if self._streamActor is not None:
            self._streamActor.GetProperty().SetColor(color.redF(), color.greenF(), color.blueF())
        if self._streamArrowActor is not None:
            self._streamArrowActor.GetProperty().SetColor(color.redF(), color.greenF(), color.blueF())

        self._updateColorColumn()

        await _gfx.item_apply(self._displayItem)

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
        if not self._highlighted:
            self._applyDisplayMode()   # R6-GFX-01: lit/unlit follows the colour mode
        _streamArrowFollows(self, scalars=not self._displayItem.solidColor)   # FF-0748
        self._updateColorColumn()

        await _gfx.item_apply(self._displayItem)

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


    def _isAlive(self) -> bool:
        return not self._closed

    def isComputing(self) -> bool:
        """GH S11: True while a glyph / streamline / contour job of this control runs."""
        return any(job.pending for job in (self._vectorJob, self._streamJob, self._contourJob))

    def close(self):
        self._closed = True
        self._pipelineGeneration += 1
        for job in (self._vectorJob, self._streamJob, self._contourJob):
            job.supersede()     # a late result is dropped, never applied to a removed actor
        unsteady = getattr(self, '_unsteadyJob', None)
        if unsteady is not None:
            unsteady.supersede()    # A4-08: a pathlines trace stops with its graphic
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
        self._hideVectorLegend()
        self._hideStreamLegend()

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
        self._displayItem.vectorsOn = True
        # B-07: re-apply the panel options (stride/maxPoints/normal...) on
        # every show, not only when the actor does not exist yet.
        await self._setUpVectors()

        self._vectorActor.SetVisibility(True)

        await _gfx.item_apply(self._displayItem)

        self._updateColorColumn()

    async def hideVectors(self):
        if self._vectorActor is None:
            return

        self._displayItem.vectorsOn = False

        self._vectorActor.SetVisibility(False)

        await _gfx.item_apply(self._displayItem)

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
                vector_options.samplingMode(props),   # GH RV V-P2: '' = uniform
                vector_options.isTangential(props),   # GH R4V V-P11
                propsutil.getInt(props, 'vector.stride', 1),
                tuple(vector_options.planeNormal(self._displayItem))) + self._glyphShapeSignature(props)

    def _prepareVectorFilterPipeline(self):
        props = self._displayItem.properties
        self._vectorSignature = self._vectorPipelineSignature()
        style = rfilters.GlyphStyle(propsutil.getStr(props, 'vector.style', 'arrow'))

        cfg = rfilters.GlyphConfig(
            style=style,
            vectorArray=getSolverFieldName(self._graphic.vectorField),
            scaleFactor=self._vectorScaleFactor(),   # G-16
            fixedLength=self._graphic.vectorFixedLength,
            maxPoints=self._displayItem.maxNumberOfSamplePoints,
            randomSampling=vector_options.samplingMode(props) != 'stride',
            stride=propsutil.getInt(props, 'vector.stride', 1))

        self._vectorMask, self._vectorGlyph = self._makeVectorGlyphPipeline(cfg)
        self._vectorGlyph.SetColorModeToColorByScalar()

        # In-plane projection (G-V4): project U onto the scaffold plane
        self._vectorProjector = None
        if vector_options.isTangential(props) and not vector_options.isVolumeGrid(props):
            # GH R4V V-P11: tangential to the surface, with its normal at each point
            self._vectorProjector = vector_projection.TangentialProjector(
                getSolverFieldName(self._graphic.vectorField))
        elif propsutil.getBool(props, 'vector.inPlane', False):
            # GH RV V-P4: unit normal; a plane surface without a typed normal uses its own
            normal = vector_options.planeNormal(self._displayItem)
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

    def _vectorInputData(self):
        """GH RV V-P4: the arrows are sampled from the surface the Filters tab
        drew (clip, threshold, warp, smooth), not from the raw surface.  The
        raw surface is used when no filter is on, or when the filtered output
        does not carry the vector field."""
        data = self._displayItem.dataSet
        held = getattr(self, '_vectorFiltered', None)
        if held is None or held[0] is not data or held[1] is None:
            return data
        filtered = held[1]
        pointData = filtered.GetPointData() if hasattr(filtered, 'GetPointData') else None
        if pointData is None or pointData.GetArray(
                getSolverFieldName(self._graphic.vectorField)) is None:
            return data
        return filtered

    async def _setUpVectors(self):
        structural = (self._vectorActor is not None
                      and getattr(self, '_vectorSignature', None) != self._vectorPipelineSignature())
        if structural and self._vectorJob.busy:
            await self._vectorJob.drain()   # GH S11: the worker must leave the old chain first
        if structural:
            # structural options changed -> rebuild glyph pipeline
            self._removeActor(self._vectorActor)
            self._vectorActor = None

        if self._vectorActor is None:
            self._prepareVectorFilterPipeline()

        props = self._displayItem.properties
        data = self._vectorInputData()   # GH RV V-P4: the Filters tab applies to the arrows
        source = self._stableInput('vectors', data)   # GH S11: the chain reads a shallow copy

        if self._vectorProjector is not None:
            vectorField = f'{getSolverFieldName(self._graphic.vectorField)}_inPlane'
        else:
            vectorField = getSolverFieldName(self._graphic.vectorField)
        if isinstance(self._vectorProjector, vector_projection.TangentialProjector):
            vectorField = self._vectorProjector.GetResultArrayName()   # GH R4V V-P11
        maxPoints = self._displayItem.maxNumberOfSamplePoints

        # GH R4V V-P10: arrows on a grid in a box through the volume, probed
        # from the internal mesh (one arrow budget, as on a surface)
        # R11.14 A2.4 P3: the probe is the volume operation vector.volume, run
        # where the volume is; ``mesh`` is the graphic's VolumeRef (enforce phase)
        # or the grid it still holds (report phase).  The sample points come back.
        volume = vector_options.isVolumeGrid(props)
        mesh = getattr(self._graphic, 'internalMesh', None) if volume else None
        volumeSource = mesh
        volumeBox = vector_options.volumeBox(props, mesh) if volume else None
        if volume and flow_ops.isVolumeRef(mesh):
            await self._knowVolumeVectorRange(mesh)     # _vectorTop reads it
        if volume and getattr(self, '_volumeSampler', None) is None:
            self._volumeSampler = vector_volume.VolumeGridSampler()
        volumeSampler = getattr(self, '_volumeSampler', None)
        scaleFactor = self._vectorScaleFactor()   # G-16

        # length clamp (G-V2 / B-08): glyph scale = clip(|v|, min, max) in real
        # units; vtkGlyph3D's own clamping would normalise into 0..1 instead.
        clampMin = propsutil.getFloat(props, 'vector.clampMin', 0.0)
        clampMax = propsutil.getFloat(props, 'vector.clampMax', 0.0)
        self._vectorClamp = ((clampMin, clampMax or float('inf')) if clampMax > clampMin >= 0.0 or clampMax == 0.0 < clampMin
                             else self._defaultFloorClamp())   # R6 VEC: readable minimum; FA-A59-3: Max 0 = no cap

        # independent color field (G-V5); GH RV V-P4: '' -> the magnitude of
        # the vector field ("The vector field (magnitude)" in the editor)
        colorFieldName = propsutil.getStr(props, 'vector.colorField', '')
        vectorName = getSolverFieldName(self._graphic.vectorField)
        if colorFieldName == 'fixed':
            colorField = None
        elif colorFieldName:
            colorField = colorFieldName
        else:
            colorField = vectorName
        if (colorField is not None and data is not None
                and data.GetPointData().GetArray(colorField) is None):
            # R5-GFX-05: an array this surface does not carry coloured nothing (white arrows)
            colorField = (vectorName if data.GetPointData().GetArray(vectorName) is not None
                          else getSolverFieldName(self._graphic.field))
        if not colorFieldName and isinstance(self._vectorProjector,
                                             vector_projection.TangentialProjector):
            colorField = vectorField   # GH R4V V-P11: default colour = tangential magnitude
        noScaling = self._graphic.vectorFixedLength or self._scaleByNothing()
        mask, glyph, projector = self._vectorMask, self._vectorGlyph, self._vectorProjector

        def compute():
            # GH S11 (FRZ-09): this chain feeds no mapper (the mapper gets a
            # detached copy below), so it may run in the VTK worker; on a small
            # input it runs here, on the GUI thread, with the same output.
            arrowsFrom = source
            if volume:   # GH R4V V-P10: the grid points inside the mesh, probed
                arrowsFrom = volumeSampler.sample(
                    volumeSource, volumeBox, min(maxPoints, rmask.HARD_CAP), vectorName)
            if projector is not None:
                projector.SetInputData(arrowsFrom)
                mask.SetInputConnection(projector.GetOutputPort())
            else:
                mask.SetInputData(arrowsFrom)
            mask.SetMaximumNumberOfPoints(maxPoints)
            glyph.SetScaleFactor(scaleFactor)
            glyph.SetInputArrayToProcess(
                Glyph3DArray.VECTORS.value, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS, vectorField)
            glyph.ClampingOff()
            if colorField is not None:
                glyph.SetInputArrayToProcess(
                    Glyph3DArray.COLOR_SCALARS.value, 0, 0,
                    vtkDataObject.FIELD_ASSOCIATION_POINTS, colorField)
            if noScaling:
                glyph.SetScaleModeToDataScalingOff()
            elif self._vectorClamp is None:
                # (with a clamp, _applyVectorClamp scales by its scalar array; setting
                # ByVector first would modify the glyph on every save -> rebuild)
                glyph.SetScaleModeToScaleByVector()
            self._applyVectorClamp(vectorField)
            glyph.Update()
            drawn = mask.GetOutput().GetNumberOfPoints()
            return self._detachedOutput('vectors', glyph.GetOutput()), drawn

        def apply(result):
            glyphs, drawn = result
            self._displayItem.lastVectorSample = (drawn, maxPoints)   # GH RV V-P5
            self._vectorMapper.SetInputData(glyphs)
            if self._displayItem.solidColor or colorField is None:
                self._vectorMapper.ScalarVisibilityOff()
                color = self._displayItem.color
                self._vectorActor.GetProperty().SetColor(color.redF(), color.greenF(), color.blueF())
            else:
                self._vectorMapper.ScalarVisibilityOn()
                self._vectorMapper.SelectColorArray(colorField)
            self._applyVectorColorLut(colorField)   # B-09

            self._vectorMapper.Update()

            self._vectorActor.GetProperty().SetOpacity(self._displayItem.opacity)
            self._vectorActor.SetVisibility(self._displayItem.vectorsOn)

        # R11.14 A2 switch (FF-1116f): a volume in the data server is sampled from the
        # VTK worker (it waits for the answer there), never on the window loop
        remote = mesh if volume and flow_ops.isRemote(mesh) else None
        if (offthread.isLarge(data) or self._vectorJob.busy
                or (volume and (offthread.isLarge(mesh) or remote is not None))):
            await self._vectorJob.run(compute, apply, abortables=(mask, glyph),
                                      ref=remote)
        else:
            self._vectorJob.runSync(compute, apply, ref=remote)

    # ------------------------------------------------------------------ #
    # Streamlines / Pathlines (R2-T1..T5): seed framework, termination,
    # tube/ribbon-twist styles, ToF/seed-ID coloring and pulse animation.
    # ------------------------------------------------------------------ #
    def _prepareStreamFilterPipeline(self):
        self._streamMask = rmask.MaskPoints()   # G-02: bounded random sampling
        self._streamMask.SetOnRatio(1)
        self._streamMask.RandomModeOn()
        self._streamMask.SetRandomModeType(vtkMaskPoints.SPATIALLY_STRATIFIED)

        # R11.14 A2.4 P3: the window's tracer holds the settings and shows the
        # last trace; the trace itself is the volume operation stream.trace
        self._streamTracer = flow_ops.settingsTracer()
        self._streamTracer.SetIntegrationStepUnit(vtkStreamTracer.LENGTH_UNIT)

        self._streamMapper = vtkPolyDataMapper()
        self._streamMapper.SetColorModeToMapScalars()
        self._streamMapper.UseLookupTableScalarRangeOn()
        self._streamMapper.SetLookupTable(self._lookupTable)
        self._streamMapper.SetScalarModeToUsePointFieldData()

        self._streamActor = vtkActor()
        self._streamActor.SetMapper(self._streamMapper)
        _amb, _dif = defaultLight(not self._displayItem.solidColor)
        self._streamActor.GetProperty().SetDiffuse(_dif)
        self._streamActor.GetProperty().SetAmbient(_amb)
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
        if self.seedOverride:      # GH R4S (S-P5): seeds being placed, not yet saved
            props = {**props, **self.seedOverride}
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
        seedPolyData = None if seedCfg is None else rsources.makeSeedPoints(seedCfg)
        surface = (self._stableInput('streamSeeds', self._displayItem.dataSet)
                   if seedCfg is None else None)
        seedCount = self._surfaceSeedCount(props)

        self._updateSeedPreview(seedPolyData if propsutil.getBool(props, 'seed.preview') else None)

        # ---- integrator / termination (snapshot) ------------------------
        # Method (stream.integrator: rk45 / rk4 / rk2); without it the legacy rule:
        # accuracy control -> RK45 (adaptive), else RK4.
        # (stream.integrator is written by the graphics editor's Integration tab)
        # GH RS S-P1: new graphics count the step in cell lengths and the maximum
        # length in model diagonals; graphics saved before keep their metres
        # (foamflow.base.graphic.stream_scale).  The model size is measured
        # where the trace runs.
        integrator = self._streamIntegratorType(props)
        scale = stream_scale.snapshot(self._graphic)
        terminalSpeed = propsutil.getFloat(props, 'stream.terminalSpeed', 1.0e-12)
        forward = self._displayItem.streamlinesIntegrateForward
        backward = self._displayItem.streamlinesIntegrateBackward
        if not (forward or backward):
            raise AssertionError
        # GFX-004: the current volume.  R11.14 A2.4 P3: a VolumeRef (enforce phase)
        # or the grid the window still holds (report phase); the trace runs where
        # the volume is (volume_ops request stream.trace), never on it here.
        mesh = self._currentInternalMesh()
        # GH R3S (S-P4): pathlines / streaklines are traced by unsteady_stream;
        # the steady tracer is set up (seeds, settings) but not run
        traceSteady = not unsteady_pathlines.settings(props).unsteady

        # GH RS S-P2: trace the graphic's vector field, not the array named U
        vectorName = getSolverFieldName(self._graphic.vectorField)
        association = self._streamVectorAssociation(mesh, vectorName)
        if association is None:
            self._showNoStreamlines(stream_scale.missingFieldStatus(vectorName))
            return

        # ---- style: line / ribbon / tube (R2-T3) -------------------------
        styleName = propsutil.getStr(props, 'stream.style', '')
        if not styleName:
            styleName = self._graphic.streamlineType.value
        radiusBy = propsutil.getStr(props, 'tube.radiusByArray', '')
        if styleName == 'tube':
            spec = flow_ops.decoSpec(
                'tube', radius=stream_scale.tubeRadius(scale, props, 0.0),
                sides=propsutil.getInt(props, 'tube.sides', 12), radiusByArray=radiusBy or None,
                radiusFactor=propsutil.getFloat(props, 'tube.radiusFactor', 4.0))
        elif styleName == StreamlineType.RIBBON.value:
            spec = flow_ops.decoSpec('ribbon', width=stream_scale.ribbonWidth(scale, 0.0),
                                     twist=propsutil.getBool(props, 'ribbon.twist', False))
        elif styleName == StreamlineType.LINE.value:
            # FA-RR3-2: solid, dashed or dotted.  The Line pattern
            # (stream.linePattern) is cut into the lines by the dash filter
            # (foamflow.base.render.line_dash); the stipple pattern of vtkProperty
            # is not drawn by the VTK OpenGL2 back end.  The cut keeps the point
            # and cell data of every line, so field colouring and the direction
            # arrows work as on a solid line, steady and unsteady (unsteady_stream
            # feeds the same decorator).  A stored pattern other than these two
            # draws a solid line.
            spec = flow_ops.decoSpec('line', pattern=propsutil.getStr(props, 'stream.linePattern', 'solid'))
            self._streamActor.GetProperty().SetLineWidth(stream_scale.linePixels(scale))
        else:
            raise AssertionError
        # the window's decorator: unsteady_stream decorates its lines with it
        deco = flow_ops.makeDeco(spec)
        deco.SetInputConnection(rfilters.ribbonInput(deco, self._streamTracer.GetOutputPort()))   # FA-A58-2
        if styleName == 'tube' and self._isVolumeVector(mesh, radiusBy):
            deco.SetInputArrayToProcess(0, 0, 0, 0, f'{radiusBy}_mag')   # the radius follows |vector|

        colorMode = propsutil.getStr(props, 'stream.colorMode', 'field')
        arrowPlan = (self._streamArrowPlan(props)
                     if propsutil.getBool(props, 'stream.arrows', False) else None)
        if arrowPlan is not None:
            self._ensureStreamArrowFilters()
        streamMask, tracer = self._streamMask, self._streamTracer
        arrowMask, arrowGlyph = self._streamArrowMask, self._streamArrowGlyph
        abort = flow_ops.Abort()        # a superseded job aborts the trace where it runs

        def compute():
            # GH S11 (FRZ-09): the seed mask and the arrow glyphs feed no mapper
            # (the mappers get detached copies), so on a large mesh this runs in
            # the VTK worker; on a small one here, with the same output.
            # R11.14 A2.4 P3: the tracer and the decorator run in the volume
            # operation stream.trace; the window sends the seed points and the
            # settings and gets the traced and the decorated lines back.
            if seedPolyData is None:
                streamMask.SetInputData(surface)
                streamMask.SetMaximumNumberOfPoints(seedCount)
                tracer.SetSourceConnection(streamMask.GetOutputPort())
            else:
                tracer.SetSourceData(seedPolyData)
            diagonal = flow_ops.diagonalOf(mesh)
            tracer.SetIntegratorType(integrator)
            stream_scale.configure(tracer, stream_scale.integration(scale, diagonal))
            if styleName == 'tube':
                spec['radius'] = stream_scale.tubeRadius(scale, props, diagonal)
            elif styleName == StreamlineType.RIBBON.value:
                spec['width'] = stream_scale.ribbonWidth(scale, diagonal)
            flow_ops.sizeDeco(deco, spec)
            if arrowPlan is not None and arrowPlan['scale'] is None:
                arrowPlan['scale'] = max(1e-9, self.STREAM_ARROW_FRACTION * diagonal)
            tracer.SetTerminalSpeed(terminalSpeed)
            if forward and backward:
                tracer.SetIntegrationDirectionToBoth()
            elif forward:
                tracer.SetIntegrationDirectionToForward()
            else:
                tracer.SetIntegrationDirectionToBackward()
            if not traceSteady:
                return None, None, None, None
            if seedPolyData is None:
                streamMask.Update()
                seedData = streamMask.GetOutput()
            else:
                seedData = seedPolyData
            seeds = _pointsOf(seedData)
            found = flow_ops.call('stream.trace', {
                'seeds': seeds, 'vector': vectorName, 'tracer': flow_ops.tracerSettings(tracer),
                'deco': dict(spec), 'abort': abort.key}, mesh)
            if found.value:
                traced, lines = found.value['trace'], found.value['lines']
            else:           # the volume has no such field (missing:<vector>)
                traced, lines = vtkPolyData(), vtkPolyData()
            arrows = None
            if arrowPlan is not None:
                arrows = self._computeStreamArrows(arrowMask, arrowGlyph, arrowPlan, traced)
            return traced, lines, arrows, stream_scale.traceStatus(traced, len(seeds))

        def apply(result):
            traced, lines, arrows, status = result
            self._streamDeco = deco
            if traced is not None:
                self._setStreamStatus(status)
                flow_ops.showTrace(tracer, traced)
                self._streamTraceData, self._streamTraceOwner = traced, tracer
                self._streamMapper.SetInputData(lines)

            # ---- coloring: field / time-of-flight / seed id (R2-T4) ----------
            if self._displayItem.solidColor:
                self._streamMapper.ScalarVisibilityOff()
            elif colorMode == 'tof':
                self._streamMapper.ScalarVisibilityOn()
                self._streamMapper.SetScalarModeToUsePointFieldData()
                self._streamMapper.SelectColorArray('IntegrationTime')
                arr = lines.GetPointData().GetArray('IntegrationTime') if lines is not None else None
                self._useStreamOwnLut(self._streamMapper)   # GFX-FU-036
                if arr is not None:
                    self._streamMapper.SetScalarRange(arr.GetRange())
            elif colorMode == 'seedId':
                self._streamMapper.ScalarVisibilityOn()
                self._streamMapper.SetScalarModeToUseCellFieldData()
                self._streamMapper.SelectColorArray('SeedIds')
                arr = lines.GetCellData().GetArray('SeedIds') if lines is not None else None
                self._useStreamOwnLut(self._streamMapper)   # GFX-FU-036
                if arr is not None:
                    self._streamMapper.SetScalarRange(arr.GetRange())
            else:
                self._streamMapper.ScalarVisibilityOn()
                self._streamMapper.SetScalarModeToUsePointFieldData()
                self._useGraphicLutForStream(self._streamMapper)
                self._streamMapper.SelectColorArray(getSolverFieldName(self._graphic.field))

            if self._streamMapper.GetNumberOfInputConnections(0):   # unsteady: none yet
                self._streamMapper.Update()
            self._applyStreamLegend(colorMode)

            self._streamActor.GetProperty().SetOpacity(self._displayItem.opacity)
            self._streamActor.SetVisibility(self._displayItem.streamlinesOn)
            if traced is None:
                return      # GH R3S: unsteady_stream draws the lines, arrows and pulse

            if arrows is None:
                self._clearStreamArrows()
            else:
                self._applyStreamArrows(props, arrows)
            self._setUpPulse()

        # R11.14 A2 switch (FF-1116f): a volume in the data server is traced from the VTK
        # worker (it waits for the answer there; Abort is the server's soft cancel)
        remote = mesh if flow_ops.isRemote(mesh) else None
        if offthread.isLarge(mesh) or remote is not None or self._streamJob.busy:
            await self._streamJob.run(
                compute, apply,
                abortables=tuple(f for f in (streamMask, abort, arrowMask, arrowGlyph)
                                 if f is not None), ref=remote)
        else:
            self._streamJob.runSync(compute, apply, ref=remote)

    @staticmethod
    def _isVolumeVector(mesh, name) -> bool:
        """A three-component point array ``name`` on the volume (a ref: its metadata)."""
        if mesh is None or not name:
            return False
        if flow_ops.isVolumeRef(mesh):
            return mesh.meta.pointFields.get(name) == 3
        return rfilters.isVectorArray(mesh, name)

    @staticmethod
    def _streamVectorAssociation(mesh, name):
        """GH RS S-P2: where ``name`` lives on the traced mesh (point data
        first, as the reader writes it); None when the mesh has no such array.
        R11.14 A2.4 P3: a VolumeRef answers from its metadata."""
        where = flow_ops.vectorAssociation(mesh, name)
        if where == 'points':
            return vtkDataObject.FIELD_ASSOCIATION_POINTS
        if where == 'cells':
            return vtkDataObject.FIELD_ASSOCIATION_CELLS
        return None

    def _showNoStreamlines(self, status):
        """GH RS S-P2/S-P3: nothing to trace; clear the old lines and say why."""
        from vtkmodules.vtkCommonDataModel import vtkPolyData

        def apply(_):
            empty = vtkPolyData()
            self._streamTraceData, self._streamTraceOwner = empty, self._streamTracer
            self._streamMapper.SetInputData(empty)
            self._streamMapper.Update()
            self._clearStreamArrows()
            self._tearDownPulse()
            self._setStreamStatus(status)
        self._streamJob.runSync(lambda: None, apply)

    def _setStreamStatus(self, status):
        """GH RS S-P3: keep the trace status (read by the graphics editor) and
        tell the user when lines are missing or cut short."""
        changed = getattr(self, 'streamStatus', None)
        self.streamStatus = status
        if status.problem and (changed is None or changed.text != status.text):
            self._announceStreamStatus(status)
        if status.problem:
            logger.info('streamlines %s: %s', self._graphic.uuid, status.text)

    def _announceStreamStatus(self, status):
        from foamflow.view.results.graphics.results_notice import _statusBar
        try:
            bar = _statusBar(None)
            if bar is not None:
                bar.showMessage(f'{self._graphic.name}: {status.text}', 12000)
        except RuntimeError:
            logger.debug('stream status message', exc_info=True)

    STREAM_LEGEND_TITLES = {'tof': 'Time of flight [s]', 'seedId': 'Line (seed) ID'}

    def _applyStreamLegend(self, colorMode):
        """GH RS (S-D11): lines coloured by time of flight or seed ID get a
        legend of their own; the graphic's bar describes its field.  The bar
        reads the lines' own colour map, whose range the mapper sets."""
        from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
        title = self.STREAM_LEGEND_TITLES.get(colorMode)
        lut = getattr(self, '_streamOwnLut', None)
        bar = getattr(self, '_streamLegend', None)
        if (title is None or lut is None or self._displayItem.solidColor
                or not self._displayItem.streamlinesOn):
            self._hideStreamLegend()
            return
        if bar is None:
            bar = vtkScalarBarActor()
            bar.UnconstrainedFontSizeOn()
            bar.SetNumberOfLabels(5)
            bar.SetOrientationToVertical()
            bar.SetPosition(0.90, 0.20)
            bar.SetWidth(0.08)
            bar.SetHeight(0.60)
            self._streamLegend = bar
            self._addActor(bar)
        lut.SetTableRange(*self._streamMapper.GetScalarRange())
        bar.SetLookupTable(lut)
        bar.SetTitle(title + chr(10)); legend_units.labelFormat(bar, self._graphic)   # GH R4T: field [unit]; RG-154
        self._legendChanged()

    def _hideStreamLegend(self):
        bar = getattr(self, '_streamLegend', None)
        if bar is not None:
            self._removeActor(bar)
            self._streamLegend = None
            self._legendChanged()

    def _clearStreamArrows(self):
        if self._streamArrowActor is not None:
            self._removeActor(self._streamArrowActor)
        self._streamArrowMask = None
        self._streamArrowGlyph = None
        self._streamArrowMapper = None
        self._streamArrowActor = None

    def _traceOutput(self):
        """The traced lines the arrows and the pulse read: the detached copy of
        the steady tracer's output, or the output of a tracer put in its place
        (the unsteady pathlines' UnsteadyTracer, static data)."""
        tracer = self._streamTracer
        if tracer is None:
            return None
        if tracer is self._streamTraceOwner and self._streamTraceData is not None:
            return self._streamTraceData
        return tracer.GetOutput()

    STREAM_ARROW_FRACTION = 0.02   # GH RS S-P1: arrow length, model units, x model diagonal

    def _streamArrowPlan(self, props):
        """The arrow settings, read on the GUI thread.  Scale None: sized to the
        model where the trace runs (model units, no typed stream.arrowScale)."""
        if props.get('stream.arrowScale') not in (None, ''):
            scale = propsutil.getFloat(props, 'stream.arrowScale', 0.001)
        else:       # RG-183: the line width in pixels was read as metres
            scale = None
        return {'vectorField': getSolverFieldName(self._graphic.vectorField),
                'spacing': max(1, propsutil.getInt(props, 'stream.arrowSpacing', 20)),
                'scale': scale,
                # SeedIds is cell data on the traced lines; vtkMaskPoints drops
                # cell data, so the arrows get it as a per-point copy.
                'seedIds': (not self._displayItem.solidColor
                            and propsutil.getStr(props, 'stream.colorMode', 'field') == 'seedId')}

    def _ensureStreamArrowFilters(self):
        if self._streamArrowGlyph is not None:
            return
        self._streamArrowMask = vtkMaskPoints()  # A2 switch (FF-1116f): traced lines only, never the volume
        self._streamArrowMask.RandomModeOff()
        self._streamArrowSource = vtkArrowSource()
        self._streamArrowSource.SetTipResolution(12)
        self._streamArrowSource.SetTipLength(0.35)
        self._streamArrowSource.SetTipRadius(0.08)
        self._streamArrowGlyph = vtkGlyph3D()
        self._streamArrowGlyph.SetSourceConnection(self._streamArrowSource.GetOutputPort())
        self._streamArrowGlyph.SetInputConnection(
            self._streamArrowMask.GetOutputPort())
        self._streamArrowGlyph.SetVectorModeToUseVector()
        self._streamArrowGlyph.SetScaleModeToDataScalingOff()     # RG-183: one size; it was multiplied by a field value
        self._streamArrowGlyph.OrientOn()
        self._streamArrowGlyph.SetColorModeToColorByScalar()

    def _computeStreamArrows(self, mask, glyph, plan, output):
        """Arrow glyphs along ``output`` (worker or GUI thread); None when the
        traced lines carry no vector field."""
        pointData = output.GetPointData() if output is not None else None
        if pointData is None or pointData.GetArray(plan['vectorField']) is None:
            return None
        mask.SetInputData(self._seedIdsAsPointData(output) if plan['seedIds'] else output)
        mask.SetOnRatio(plan['spacing'])
        scale = plan['scale']
        if scale is None:          # GH RS S-P1: model units, sized to the lines here
            scale = max(1e-9, self.STREAM_ARROW_FRACTION * output.GetLength())
        glyph.SetScaleFactor(scale)
        glyph.SetInputArrayToProcess(
            Glyph3DArray.VECTORS.value, 0, 0,
            vtkDataObject.FIELD_ASSOCIATION_POINTS, plan['vectorField'])
        glyph.Update()
        return self._detachedOutput('streamArrows', glyph.GetOutput())

    def _applyStreamArrows(self, props, arrows):
        """Actor, mapper and colouring of the stream arrows (GUI thread)."""
        if self._streamArrowActor is None:
            self._streamArrowMapper = vtkPolyDataMapper()
            self._streamArrowMapper.SetLookupTable(self._lookupTable)
            self._streamArrowMapper.UseLookupTableScalarRangeOn()
            self._streamArrowMapper.SetScalarModeToUsePointFieldData()
            self._streamArrowActor = vtkActor()
            self._streamArrowActor.SetMapper(self._streamArrowMapper)
            self._streamArrowActor.SetObjectName(str(self._did))
            self._addActor(self._streamArrowActor)
        self._streamArrowMapper.SetInputData(arrows)

        if self._displayItem.solidColor:
            color = self._displayItem.color
            self._streamArrowMapper.ScalarVisibilityOff()
            self._streamArrowActor.GetProperty().SetColor(
                color.redF(), color.greenF(), color.blueF())
        else:
            # GFX-FU-007: the arrows follow the stream colour mode (field /
            # tof / seedId) with the streamlines' own array and range.
            self._applyStreamArrowColoring(props, None)
        self._streamArrowActor.GetProperty().SetOpacity(self._displayItem.opacity)
        self._streamArrowActor.SetVisibility(self._displayItem.streamlinesOn)
        self._streamArrowMapper.Update()

    # ---- seed preview (R2-T1) ------------------------------------------ #
    def _updateSeedPreview(self, seedPolyData):
        if self._seedPreviewActor is not None:
            self._removeActor(self._seedPreviewActor)
            self._seedPreviewActor = None
        if seedPolyData is None or not self._displayItem.streamlinesOn:   # GFX-FU-008
            return
        mapper = vtkPolyDataMapper()
        mapper.SetInputData(seedPolyData)
        mapper.ScalarVisibilityOff()
        actor = vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetRepresentationToPoints()
        actor.GetProperty().SetPointSize(6)
        actor.GetProperty().RenderPointsAsSpheresOff()  # VTK 9.5.2 draws nothing for sphere points on the AMD driver (see lagrangian.py, 7bb76af8)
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
            self._pulseActor.GetProperty().RenderPointsAsSpheresOff()  # VTK 9.5.2 draws nothing for sphere points on the AMD driver (see lagrangian.py, 7bb76af8)
            self._pulseActor.SetObjectName(str(self._did))
            self._addActor(self._pulseActor)

        # GH S11: the pulse thresholds the detached traced lines, never the
        # tracer port (a later trace may run in the VTK worker).
        self._pulseThreshold.SetInputData(self._traceOutput())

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
        output = self._traceOutput()
        arr = output.GetPointData().GetArray('IntegrationTime') if output else None
        if arr is None:
            return
        lo, hi = arr.GetRange()
        if hi <= lo:
            return
        self._pulseAnimator.advance(self._pulseTimer.interval() / 1000.0, self._pulseSpeed)
        if self._pulseAnimator.done:          # Single: one pass, then it stops
            self._tearDownPulse()
            return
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
        tail = self._smoothSurface(connect, props) or tail   # "Smooth" (surface.smooth)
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
            geo = vtkGeometryFilter()  # A2 switch (FF-1116f): the displayed surface, never the volume
            geo.SetInputConnection(tail.GetOutputPort())
            tail = geo; tail = _sectionCap().appendCap(tail, data, props, self) or tail  # P4 VIEW-16

        # ---- threshold / iso-volume (G-F2/F3)
        threshField = propsutil.getStr(props, 'thresh.field', '')
        if threshField:
            thresh = rfilters.makeThreshold(
                threshField,
                propsutil.getFloat(props, 'thresh.min', 0.0),
                propsutil.getFloat(props, 'thresh.max', 1.0),
                self._useNodeValues)
            tail = connect(thresh)
            geo = vtkGeometryFilter()  # A2 switch (FF-1116f): the displayed surface, never the volume
            geo.SetInputConnection(tail.GetOutputPort())
            tail = geo

        # ---- warp (G-C5/C6)
        warpMode = propsutil.getStr(props, 'warp.mode', '')
        if warpMode:
            warpField = propsutil.getStr(props, 'warp.field', '') \
                or getSolverFieldName(self._graphic.field)
            factor = propsutil.getFloat(props, 'warp.factor', 1.0)
            from foamflow.base.render import warp_validation as _wv
            # P0: array validated against the data; invalid -> pass-through
            warpFlt = _wv.makeValidatedWarp(data, warpMode, warpField, factor)
            tail = connect(warpFlt)
            geo = vtkGeometryFilter()  # A2 switch (FF-1116f): the displayed surface, never the volume
            geo.SetInputConnection(tail.GetOutputPort())
            tail = geo

        # ---- banded contours (G-C1)
        contourMode = propsutil.getStr(props, 'contour.mode', '')
        if contourMode in ('banded', 'both'):
            levels = self._contourLevels(props)
            banded = rfilters.makeBandedContours(
                getSolverFieldName(self._graphic.field), levels)
            tail = rfilters.connectBanded(banded, tail, data, getSolverFieldName(self._graphic.field)) or tail

        if tail is None:
            return None
        tail.Update()
        output = tail.GetOutputDataObject(0)
        detached = output.NewInstance()
        detached.DeepCopy(output)
        return detached

    def _updateContourLines(self):
        """Contour lines (+ labels) as an overlay actor (G-C2).

        GH S11 (FRZ-09): the contour filter feeds no mapper (the mapper gets a
        detached copy), so on a large surface it runs in the VTK worker and the
        task is returned; a small surface is contoured here (None returned)."""
        props = self._displayItem.properties
        mode = propsutil.getStr(props, 'contour.mode', '')
        wantLines = mode in ('lines', 'both')

        if not wantLines or self._displayItem.dataSet is None:
            self._contourJob.supersede()
            if getattr(self, '_contourLinesActor', None) is not None:
                self._removeActor(self._contourLinesActor)
                self._contourLinesActor = None
            return None

        data = self._displayItem.dataSet
        levels = self._contourLevels(props)
        fieldName = getSolverFieldName(self._graphic.field)
        if propsutil.getBool(props, 'contour.labels'):
            contour, tail, mapper = rfilters.makeLabeledContourPipeline(
                fieldName, levels, self._useNodeValues)
        else:
            contour = rfilters.makeContourLines(fieldName, levels, self._useNodeValues)
            tail = contour
            mapper = vtkPolyDataMapper()
            mapper.ScalarVisibilityOff()
        contour.SetInputDataObject(self._stableInput('contour', data))

        def compute():
            tail.Update()
            return offthread.detachedCopy(tail.GetOutput())

        def apply(lines):
            if getattr(self, '_contourLinesActor', None) is not None:
                self._removeActor(self._contourLinesActor)
                self._contourLinesActor = None
            mapper.SetInputData(lines)
            actor = vtkActor()
            actor.SetMapper(mapper)
            actor.GetProperty().SetColor(0.1, 0.1, 0.1)
            self._styleContourLines(actor, mapper, contour, fieldName, props)
            actor.SetObjectName(str(self._did))
            actor.SetVisibility(self._displayItem.visibility)
            self._contourLinesActor = actor
            self._addActor(actor)

        if offthread.isLarge(data) or self._contourJob.busy:
            task = tasks.spawn(
                self._contourJob.run(compute, apply, abortables=(contour, tail)),
                owner=tasks.PROJECT, name='contour lines', report=False)
            offthread.track(task)
            return task
        self._contourJob.runSync(compute, apply)
        return None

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
        # GH S11 (H2): busy until every step ran, so a capture that awaits
        # offthread.waitSettled() sees the finished overlays.
        async with offthread.working():
            await self._executePipelineSteps()

    async def _executePipelineSteps(self):
        self._pipelineGeneration += 1
        generation = self._pipelineGeneration
        unfiltered = self._displayItem.dataSet
        filtered = await vtk_run_in_thread(self._computeFilteredDataSet)
        if self._closed or generation != self._pipelineGeneration:
            return
        self._vectorFiltered = (unfiltered, filtered)   # GH RV V-P4: arrows follow the filters
        if filtered is not None:
            self._fullResMapperData = filtered
        else:
            self._fullResMapperData = self._displayItem.dataSet
        if not self._lodInteracting:
            self._scaffoldMapper.SetInputData(self._fullResMapperData)
        self._scheduleLodProxy(generation)

        contourTask = self._updateContourLines()
        if contourTask is not None:
            await contourTask              # GH S11: computed in the VTK worker
        _sectionCap().syncCapActor(self)   # P4 VIEW-16: solid-colour clip cap

        self._scaffoldMapper.Update()

        if self._displayItem.vectorsOn or self._vectorActor is not None:
            await self._setUpVectors()

        if self._displayItem.streamlinesOn or self._streamActor is not None:
            await self._setUpStreamlines()

        await self._setField(self._graphic.field, self._graphic.useNodeValues)
        await self._applyAllTimesRange()
        self._applyLegendVisibility(); self._legendChanged()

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
        geo = vtkGeometryFilter()  # A2 switch (FF-1116f): LOD of a large surface, never the volume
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

    # ------------------------------------------------------------------ #
    # Streamline show/hide (GFX-010 / B-01) and W1-C helpers.  Kept below
    # executePipeline so the line numbers cited above it do not move.
    # ------------------------------------------------------------------ #
    async def showStreamlines(self):
        """Build or rebuild the streamlines and show them.  Rebuilds on every
        call: the Pathlines panel OK path re-calls this on a visible control
        so the new seed/style/colour/pulse options take effect."""
        self._displayItem.streamlinesOn = True
        await self._setUpStreamlines()   # visibility, arrows and pulse follow streamlinesOn
        self._streamActor.SetVisibility(True)

        await _gfx.item_apply(self._displayItem)

        self._updateColorColumn()

    #: GH R4S (S-P5): ``seed.*`` values traced instead of the stored ones while
    #: the graphics editor places the seeds (None: the stored seeds)
    seedOverride = None

    async def previewSeeds(self, override):
        """GH R4S (S-P5): trace once from ``override`` (``seed.*`` property
        strings) without storing it; None goes back to the stored seeds.
        Unsteady lines keep their cache key (seeds included), so new seeds
        trace again and the saved ones reuse the preview's lines."""
        self.seedOverride = dict(override) if override else None
        if self._closed or self._streamActor is None or not self._displayItem.streamlinesOn:
            return
        await self._setUpStreamlines()
        self._view.refresh()

    async def hideStreamlines(self):
        if self._streamActor is None:
            return

        self._displayItem.streamlinesOn = False

        self._streamActor.SetVisibility(False)
        if self._streamArrowActor is not None:
            self._streamArrowActor.SetVisibility(False)
        if self._seedPreviewActor is not None:
            self._seedPreviewActor.SetVisibility(False)
        self._tearDownPulse()   # stops the comet timer and hides the pulse actor
        self._hideStreamLegend()

        await _gfx.item_apply(self._displayItem)

        self._updateColorColumn()

    def _currentInternalMesh(self):
        """GFX-004: Graphic.updatePolyMesh replaces graphic.internalMesh on
        every time change; trace through the current mesh, not the one this
        control was constructed with."""
        mesh = getattr(self._graphic, 'internalMesh', None)
        if mesh is not None:
            self._internalMesh = mesh
        return self._internalMesh

    def _stableInput(self, slot, data):
        """GH S11: a shallow copy of ``data`` for a detached filter chain (GUI
        thread).  The same copy is handed out while ``data`` is the same,
        unmodified object, so an unchanged input does not re-execute the chain."""
        if data is None:
            return None
        held = self._inputCopies.get(slot)
        mtime = data.GetMTime()
        if held is not None and held[0] is data and held[1] == mtime:
            return held[2]
        copy = offthread.shallowInput(data)
        self._inputCopies[slot] = (data, mtime, copy)
        return copy

    def _detachedOutput(self, slot, output):
        """GH S11: a deep copy of a filter output for a live mapper; reused
        while the filter did not re-execute.  Runs where the filter ran."""
        if output is None:
            return None
        held = self._outputCopies.get(slot)
        mtime = output.GetMTime()
        if held is not None and held[0] is output and held[1] == mtime:
            return held[2]
        copy = offthread.detachedCopy(output)
        self._outputCopies[slot] = (output, mtime, copy)
        return copy

    def _makeVectorGlyphPipeline(self, cfg):
        """Same configuration as rfilters.makeGlyphPipeline, but the glyph
        source is held in a variable (and on self) while it is connected:
        ``glyph.SetSourceConnection(makeGlyphSource(...).GetOutputPort())``
        with a temporary source aborts the process on VTK 9.5.2."""
        self._vectorSource = rfilters.makeGlyphSource(cfg.style)
        self._applyGlyphShape(self._vectorSource)

        mask = rmask.MaskPoints()   # G-02: vtkMaskPoints' random modes can spin forever
        mask.SetMaximumNumberOfPoints(max(1, cfg.maxPoints))
        if cfg.randomSampling:
            mask.SetRandomModeType(1)
            self._applyRandomSeed(mask)
            mask.RandomModeOn()
        else:
            mask.SetOnRatio(max(1, cfg.stride))
            mask.RandomModeOff()

        glyph = vtkGlyph3D()
        glyph.SetSourceConnection(self._vectorSource.GetOutputPort())
        glyph.SetInputConnection(mask.GetOutputPort())

        if cfg.vectorArray:
            glyph.SetInputArrayToProcess(Glyph3DArray.VECTORS.value, 0, 0, 0, cfg.vectorArray)
            glyph.SetVectorModeToUseVector()
            glyph.OrientOn()
        else:
            glyph.OrientOff()

        if cfg.fixedLength or cfg.vectorArray is None and cfg.scaleArray is None:
            glyph.SetScaleModeToDataScalingOff()
        elif cfg.scaleArray:
            glyph.SetInputArrayToProcess(Glyph3DArray.SCALARS.value, 0, 0, 0, cfg.scaleArray)
            glyph.SetScaleModeToScaleByScalar()
        else:
            glyph.SetScaleModeToScaleByVector()
        glyph.SetScaleFactor(cfg.scaleFactor)
        return mask, glyph

    _CLAMPED_SCALE_ARRAY = '__ffVectorClampedScale'

    def _applyVectorClamp(self, vectorField):
        """B-08: scale each glyph by clip(|v|, clampMin, clampMax) in the
        field's own units.  vtkGlyph3D's ClampingOn maps the clamped value to
        (s - min) / (max - min), so a capped arrow was not the capped length."""
        clamp = getattr(self, '_vectorClamp', None)
        if clamp is None or self._graphic.vectorFixedLength or self._scaleByNothing():
            self._vectorGlyph.SetInputConnection(self._vectorMask.GetOutputPort())
            return

        import numpy as np
        from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy

        self._vectorMask.Update()
        sampled = self._vectorMask.GetOutput()
        vectors = sampled.GetPointData().GetArray(vectorField)
        if vectors is None:
            self._vectorGlyph.SetInputConnection(self._vectorMask.GetOutputPort())
            self._vectorGlyph.SetScaleModeToScaleByVector()
            return

        # An unchanged save must not rebuild the glyphs: the clamped copy is
        # kept while the sampled points, the vectors and the clamp are the same.
        key = (sampled.GetMTime(), vectors.GetMTime(), vectorField, tuple(clamp))
        cached = getattr(self, '_vectorClampCache', None)
        if cached is not None and cached[0] == key:
            if self._vectorGlyph.GetInput() is not cached[1]:
                self._vectorGlyph.SetInputData(cached[1])
            return

        data = sampled.NewInstance()
        data.ShallowCopy(sampled)
        values = vtk_to_numpy(vectors).reshape(-1, vectors.GetNumberOfComponents())
        scale = numpy_to_vtk(
            np.clip(np.linalg.norm(values, axis=1), clamp[0], clamp[1]).astype(np.float64),
            deep=True)
        scale.SetName(self._CLAMPED_SCALE_ARRAY)
        data.GetPointData().AddArray(scale)

        self._vectorClampCache = (key, data)
        self._vectorGlyph.SetInputData(data)
        self._vectorGlyph.SetInputArrayToProcess(
            Glyph3DArray.SCALARS.value, 0, 0,
            vtkDataObject.FIELD_ASSOCIATION_POINTS, self._CLAMPED_SCALE_ARRAY)
        self._vectorGlyph.SetScaleModeToScaleByScalar()

    def _applyVectorColorLut(self, colorField):
        """B-09: an alternate vector colour field gets its own copy of the
        graphic's colour map and that field's own range; the graphic field
        keeps the shared lookup table (and its range) unchanged."""
        if colorField is None or (colorField == getSolverFieldName(self._graphic.field)
                                  and self._graphicLutShowsMagnitude()):
            self._vectorOwnLut = None   # GFX-FU-009: the sync observer goes quiet
            self._vectorMapper.SetLookupTable(self._lookupTable)
            self._vectorMapper.UseLookupTableScalarRangeOn()
            self._hideVectorLegend()
            return

        lut = getattr(self, '_vectorOwnLut', None) or self._lookupTable.NewInstance()
        lut.DeepCopy(self._lookupTable)
        lut.SetVectorModeToMagnitude()   # GH RV V-P4: a vector colour field is its magnitude
        self._vectorOwnLut = lut
        self._syncVectorLutWithGraphicLut()
        self._vectorMapper.SetLookupTable(lut)
        self._vectorMapper.UseLookupTableScalarRangeOff()

        array = None
        source = self._vectorMask.GetInputDataObject(0, 0)
        if source is not None:
            array = source.GetPointData().GetArray(colorField)
        if array is None:
            output = self._vectorGlyph.GetOutput()
            array = output.GetPointData().GetArray(colorField) if output is not None else None
        if array is None:
            self._vectorMapper.SetScalarRange(self._lookupTable.GetRange())
            self._hideVectorLegend()
            return
        component = -1 if array.GetNumberOfComponents() > 1 else 0
        self._vectorMapper.SetScalarRange(array.GetRange(component))
        self._showVectorLegend(colorField, array.GetRange(component))

    def _graphicLutShowsMagnitude(self) -> bool:
        """GH RV V-P4: the graphic colour map shows a vector field's magnitude
        (not one component), so arrows coloured by that field may share it."""
        from foamflow.base.constants import VectorComponent
        component = getattr(self._graphic, 'fieldComponent', VectorComponent.MAGNITUDE)
        return component in (None, VectorComponent.MAGNITUDE)

    def _showVectorLegend(self, colorField, rng):
        """R5-GFX-05: arrows coloured by another field than the graphic's get a
        legend of their own (the graphic's bar describes the surface)."""
        from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
        lut = self._vectorOwnLut
        lut.SetTableRange(*rng)
        bar = getattr(self, '_vectorLegend', None)
        if bar is None:
            bar = vtkScalarBarActor()
            bar.UnconstrainedFontSizeOn()
            bar.SetNumberOfLabels(5)
            self._vectorLegend = bar
            self._addActor(bar)
        bar.SetLookupTable(lut)
        # A4-07: the numbers in the unit of the title (Pa for kinematic pressure)
        # (the arrows' own field; the number format is the graphic's, RG-154)
        region = str((getattr(self._graphic, 'renderOptions', None) or {}).get('region', '') or '')
        legend_units.apply(bar, lut, self._graphic, legend_units.fieldDisplay(colorField, region))
        bar.SetTitle(self._legendFieldTitle(colorField) + chr(10))   # GH LX: field [unit], as every legend
        self._legendChanged()

    def _hideVectorLegend(self):
        bar = getattr(self, '_vectorLegend', None)
        if bar is not None:
            self._removeActor(bar)
            self._vectorLegend = None
            self._legendChanged()

    def _legendChanged(self):
        notify = getattr(self, '_onLegendChanged', None)
        if notify is not None:
            try:
                notify()
            except Exception:   # noqa: BLE001 - the layout never breaks the pipeline
                logger.debug('legend layout', exc_info=True)

    def _legendFieldTitle(self, solverName: str) -> str:
        """'Pressure [Pa]' for solver name 'p' (the name itself when unknown).
        GH R4T: tangential arrows ('U_tangential') read 'Velocity, tangential [m/s]'."""
        suffix = vector_projection.SUFFIX
        if solverName.endswith(suffix) and len(solverName) > len(suffix):
            base = solverName[:-len(suffix)]
            title = self._legendFieldTitle(base)
            if title == base:
                return f'{base}, tangential'
            head, sep, unit = title.partition(' [')
            return f'{head}, tangential{sep}{unit}'
        try:
            from foamflow.openfoam.solver_field import getAvailableFields
            from foamflow.view.results.graphics import field_picker, vector_colour
            for field in getAvailableFields():
                if getSolverFieldName(field) == solverName:
                    unit = field_picker.defaultUnitOf(self._graphic.time)(field)
                    return vector_colour.titleWithAutoUnit(field.text, field.text, unit)
        except Exception:   # noqa: BLE001 - a title never breaks the pipeline
            logger.debug('vector legend title', exc_info=True)
        return solverName

    def _applyStreamArrowColoring(self, props, output):
        """GFX-FU-007: colour the stream arrows the way _setUpStreamlines
        colours the streamlines.  In tof / seedId mode they were coloured by
        the graphic field over the graphic LUT range regardless."""
        mapper = self._streamArrowMapper
        mapper.ScalarVisibilityOn()
        mapper.SetScalarModeToUsePointFieldData()
        colorMode = propsutil.getStr(props, 'stream.colorMode', 'field')
        if colorMode == 'tof':
            mapper.SelectColorArray('IntegrationTime')
        elif colorMode == 'seedId':
            # The arrows carry SeedIds as point data (_streamArrowPlan /
            # _computeStreamArrows put the per-point copy on the mask input).
            mapper.SelectColorArray('SeedIds')
        else:
            self._useGraphicLutForStream(mapper)
            mapper.SelectColorArray(getSolverFieldName(self._graphic.field))
            return
        self._useStreamOwnLut(mapper)   # GFX-FU-036
        mapper.SetScalarRange(self._streamMapper.GetScalarRange())

    @staticmethod
    def _seedIdsAsPointData(output):
        import numpy as np
        from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy

        seeds = output.GetCellData().GetArray('SeedIds')
        lines = output.GetLines()
        if (seeds is None or lines is None
                or lines.GetNumberOfCells() != output.GetNumberOfCells()):
            return output
        offsets = vtk_to_numpy(lines.GetOffsetsArray())
        connectivity = vtk_to_numpy(lines.GetConnectivityArray())
        values = np.zeros(output.GetNumberOfPoints(), dtype=np.float64)
        values[connectivity] = np.repeat(
            vtk_to_numpy(seeds).astype(np.float64), np.diff(offsets))
        array = numpy_to_vtk(values, deep=True)
        array.SetName('SeedIds')
        data = output.NewInstance()
        data.ShallowCopy(output)
        data.GetPointData().AddArray(array)
        return data

    def _syncVectorLutWithGraphicLut(self):
        """GFX-FU-009: GraphicView edits the graphic LUT in place on a
        colour-map change (log scale, imported map, levels...) without
        running the pipeline, so the B-09 copy is refreshed from it on every
        modification.  Only the colours follow: the vector mapper keeps the
        alternate field's own scalar range.  The observer holds the control
        weakly and removes itself once the control is gone or closed."""
        if getattr(self, '_vectorLutSyncTag', None) is not None:
            return
        import weakref

        ref = weakref.ref(self)
        tag = []

        def sync(caller, _event):
            control = ref()
            if control is None or control._closed:
                if tag:
                    caller.RemoveObserver(tag[0])
                if control is not None:
                    control._vectorLutSyncTag = None
                return
            for name in ('_vectorOwnLut', '_streamOwnLut'):   # GFX-FU-036
                own = getattr(control, name, None)
                if own is not None and own is not caller:
                    own.DeepCopy(caller)
                    if name == '_vectorOwnLut':
                        own.SetVectorModeToMagnitude()   # GH RV V-P4

        tag.append(self._lookupTable.AddObserver(vtkCommand.ModifiedEvent, sync))
        self._vectorLutSyncTag = tag[0]

    def _useStreamOwnLut(self, mapper):
        """GFX-FU-036: tof / seedId colour with the mapper's own scalar range
        (UseLookupTableScalarRange off), and VTK writes that range into the
        mapper's lookup table at draw time.  The stream and stream-arrow
        mappers therefore get a copy of the graphic colour map, kept in step
        with it by the FU-009 observer, so the shared graphic LUT (main field,
        scaffold, colour legend) keeps its own range."""
        lut = getattr(self, '_streamOwnLut', None)
        if lut is None:
            lut = self._lookupTable.NewInstance()
            lut.DeepCopy(self._lookupTable)
            self._streamOwnLut = lut
        self._syncVectorLutWithGraphicLut()
        mapper.SetLookupTable(lut)
        mapper.UseLookupTableScalarRangeOff()

    def _useGraphicLutForStream(self, mapper):
        """GFX-FU-036: field mode colours through the shared graphic LUT."""
        self._streamOwnLut = None
        mapper.SetLookupTable(self._lookupTable)
        mapper.UseLookupTableScalarRangeOn()

    # ------------------------------------------------------------------ #
    # WP-C follow-up: graphics-editor options applied to the actors
    # ------------------------------------------------------------------ #
    CONTOUR_LINE_COLOURS = {'black': (0.0, 0.0, 0.0), 'white': (1.0, 1.0, 1.0)}
    STREAM_INTEGRATORS = {'rk45': vtkStreamTracer.RUNGE_KUTTA45,
                          'rk4': vtkStreamTracer.RUNGE_KUTTA4,
                          'rk2': vtkStreamTracer.RUNGE_KUTTA2}

    def _styleContourLines(self, actor, mapper, contour, fieldName, props):
        """Levels "Line width" (contour.lineWidth, px) and "Line colour"
        (contour.lineColor: field / black / white) on the contour-line actor.
        Without the keys the legacy look stays (1.5 px, near-black)."""
        actor.GetProperty().SetLineWidth(
            max(0.1, propsutil.getFloat(props, 'contour.lineWidth', 1.5)))
        colour = propsutil.getStr(props, 'contour.lineColor', '')
        lineMapper = mapper.GetPolyDataMapper() if hasattr(mapper, 'GetPolyDataMapper') \
            else mapper
        if colour == 'field':
            output = contour.GetOutput()
            hasArray = output is not None and \
                output.GetPointData().GetArray(fieldName) is not None
            lineMapper.SetLookupTable(self._lookupTable)
            lineMapper.UseLookupTableScalarRangeOn()
            lineMapper.SetColorModeToMapScalars()
            if hasArray:
                lineMapper.SetScalarModeToUsePointFieldData()
                lineMapper.SelectColorArray(fieldName)
            else:
                lineMapper.SetScalarModeToDefault()
            lineMapper.ScalarVisibilityOn()
        else:
            lineMapper.ScalarVisibilityOff()
            rgb = self.CONTOUR_LINE_COLOURS.get(colour)
            if rgb is not None:
                actor.GetProperty().SetColor(*rgb)

    def _glyphShapeSignature(self, props):
        return (propsutil.getStr(props, 'vector.tipLength', ''),
                propsutil.getStr(props, 'vector.shaftRadius', ''),
                propsutil.getStr(props, 'vector.randomSeed', ''))

    def _applyGlyphShape(self, source):
        """Glyphs "Tip · shaft" (vector.tipLength, vector.shaftRadius) on the
        arrow source; other glyph kinds have no tip or shaft."""
        if not isinstance(source, vtkArrowSource):
            return
        props = self._displayItem.properties
        if props.get('vector.tipLength') not in (None, ''):
            source.SetTipLength(min(1.0, max(0.0, propsutil.getFloat(
                props, 'vector.tipLength', source.GetTipLength()))))
        if props.get('vector.shaftRadius') not in (None, ''):
            source.SetShaftRadius(min(0.5, max(0.0, propsutil.getFloat(
                props, 'vector.shaftRadius', source.GetShaftRadius()))))
        source.Update()

    def _applyRandomSeed(self, mask):
        """Sampling "Random seed" (vector.randomSeed).  The random mode 1 is
        not seeded (a new pattern every run); with a seed the mask uses the
        uniform-spatial modes, so one seed draws the same arrows every time and
        another seed draws others.  GH RV V-P1/V-P2: those modes are sampled
        by area with the field interpolated at each arrow (safe_mask), and the
        "uniform" sampling uses them with a fixed seed when none is typed."""
        props = self._displayItem.properties
        seed = vector_options.samplingSeed(props)
        if vector_options.samplingMode(props) == 'uniform':
            seed = seed or rmask.vector_sampling.DEFAULT_SEED
        if seed <= 0:
            return
        data = self._displayItem.dataSet
        surface = data is not None and hasattr(data, 'GetNumberOfPolys') \
            and data.GetNumberOfPolys() > 0
        mask.SetRandomModeType(4 if surface else 3)   # uniform spatial surface / bounds
        mask.SetRandomSeed(seed)

    def _surfaceSeedCount(self, props) -> int:
        """Seeds "Seeds" for surface seeding (seed.count); an item that never
        had a seed count keeps the legacy budget (max sampling points)."""
        if props.get('seed.count') in (None, ''):
            return self._displayItem.maxNumberOfSamplePoints
        return max(1, propsutil.getInt(props, 'seed.count',
                                       self._displayItem.maxNumberOfSamplePoints))

    def _streamIntegratorType(self, props) -> int:
        method = propsutil.getStr(props, 'stream.integrator', '')
        if method in self.STREAM_INTEGRATORS:
            return self.STREAM_INTEGRATORS[method]
        # GH RS S-P1: model units adapt the step (RK45); metres keep the old rule
        return self.STREAM_INTEGRATORS[stream_scale.defaultIntegrator(self._graphic)]

    AUTO_VECTOR_SCALE_FRACTION = 0.1   # longest arrow = 10 % of the model diagonal

    def _vectorScaleFactor(self) -> float:
        """G-16: the untouched default scale ('1.0', metres per unit of the
        vector) drew arrows many times the model size.  At the default the
        scale is derived from the model extent and the largest |vector|, so
        the longest arrow is AUTO_VECTOR_SCALE_FRACTION of the model diagonal
        (ParaView's glyph default).  Any other value is used as typed."""
        text = str(self._graphic.vectorScaleFactor).strip()
        if text != Graphic.__dataclass_fields__['vectorScaleFactor'].default:
            return float(text)
        data = self._displayItem.dataSet
        mesh = getattr(self._graphic, 'internalMesh', None) or data
        diag = _diagonal(mesh) or _diagonal(data)
        if not diag:        # RG-82: no size known, nothing to draw; never 1 m per unit
            return 0.0
        length = self.AUTO_VECTOR_SCALE_FRACTION * diag
        if self._graphic.vectorFixedLength or self._scaleByNothing():
            return length
        top = self._vectorTop()
        return length / top if top > 0.0 else length   # RG-82: never 1 m per unit

    async def _knowVolumeVectorRange(self, ref) -> None:
        """R11.14 A2.4 P3: the |vector| range of the volume, asked once per
        volume (field.range); the ref keeps it for ``_vectorTop``."""
        name = getSolverFieldName(self._graphic.vectorField)
        comps = max(ref.meta.pointFields.get(name, 0), ref.meta.cellFields.get(name, 0))
        points = name in ref.meta.pointFields      # RG-82: a field held per cell only has no point range
        if ref.knownRange(name, 'magnitude', points) is not None or comps < 2:
            return
        try:
            from foamflow import volume_ops
            await volume_ops.request('field.range', {'field': name, 'component': 'magnitude',
                                                     'points': points}, ref)
        except Exception:   # noqa: BLE001 - the scale then falls back to the stored default
            logger.warning('volume vector range not known for %s', name, exc_info=True)

    def _vectorTop(self) -> float:
        """The largest |vector| of the displayed surface (0 when it has none)."""
        data = self._displayItem.dataSet
        if vector_options.isVolumeGrid(self._displayItem.properties):
            data = getattr(self._graphic, 'internalMesh', None) or data   # GH R4V V-P10
        if flow_ops.isVolumeRef(data):   # R11.14 A2.4 P3: from the volume's known range
            name = getSolverFieldName(self._graphic.vectorField)
            rng = data.knownRange(name, 'magnitude', True) or data.knownRange(name, 'magnitude', False)
            return float(rng[1]) if rng is not None and rng[1] == rng[1] else 0.0
        array = None
        if data is not None:
            array = data.GetPointData().GetArray(getSolverFieldName(self._graphic.vectorField))
        return array.GetRange(-1)[1] if array is not None and array.GetNumberOfComponents() > 1 else 0.0

    def _defaultFloorClamp(self):
        """R5-GFX-02 / R5-SCN-01 / R5-SURF-05: at the untouched scale an arrow was
        |U| / max|U| of the longest, so most of a plane drew 2-6 px glyphs.  The
        default now floors a glyph at FLOOR_FRACTION of the longest (the Colour
        tab's clamp, in the field's units); a typed scale, a typed clamp, a fixed
        length, Scale by Nothing or a scale field keep what was asked for."""
        from foamflow.view.results.graphics.vector_colour import FLOOR_FRACTION
        text = str(self._graphic.vectorScaleFactor).strip()
        if (text != Graphic.__dataclass_fields__['vectorScaleFactor'].default
                or self._graphic.vectorFixedLength or self._scaleByNothing()
                or propsutil.getStr(self._displayItem.properties, 'vector.scaleBy', 'mag') == 'field'):
            return None
        top = self._vectorTop()
        return (FLOOR_FRACTION * top, top) if top > 0.0 else None

    def _scaleByNothing(self) -> bool:
        """Glyphs "Scale by" = Nothing (vector.scaleBy 'none'): every glyph
        is drawn at the scale factor, not scaled by the vector magnitude."""
        return propsutil.getStr(self._displayItem.properties, 'vector.scaleBy', 'mag') == 'none'

    @staticmethod
    def _smoothSurface(connect, props):
        """Custom vortex "Smooth" (surface.smooth): a windowed-sinc smoothing of
        the iso-surface before the other filters.  Runs in the filter worker."""
        if not propsutil.getBool(props, 'surface.smooth', False):
            return None
        from vtkmodules.vtkFiltersCore import vtkWindowedSincPolyDataFilter
        smooth = vtkWindowedSincPolyDataFilter()
        smooth.SetNumberOfIterations(max(1, propsutil.getInt(props, 'surface.smoothIterations', 20)))
        smooth.SetPassBand(0.1)
        smooth.BoundarySmoothingOn()
        smooth.FeatureEdgeSmoothingOff()
        smooth.NonManifoldSmoothingOn()
        smooth.NormalizeCoordinatesOn()
        return connect(smooth)

    async def _applyAllTimesRange(self):
        """Colour Range "Automatic · all times" (renderOptions colormap.range
        'global'): the field's min / max over every time directory, on the
        graphic and its lookup table (a custom range still wins)."""
        from foamflow.view.results.graphics import all_times_range, time_playback
        graphic = self._graphic
        held = time_playback.rangeWhilePlaying(graphic)      # RG-97: one range while playing
        if (held is None and not all_times_range.wantsAllTimes(graphic)) or graphic.useCustomRange:
            return None
        source = getattr(self, '_allTimesSource', None) or {}
        try:
            rng = held if held is not None else await all_times_range.allTimesRange(graphic, **source)
        except Exception:
            logger.warning('all-times colour range could not be computed', exc_info=True)
            return None
        if rng is None or self._closed:
            return None
        graphic.rangeMin, graphic.rangeMax = rng
        if self._lookupTable is not None:
            self._lookupTable.SetTableRange(*rng)
        return rng

    def _owningGraphicView(self):
        """The GraphicView that built this control (its tree widget's
        ancestor), or None outside one (tests, report renders)."""
        try:
            widget = self.treeWidget()
        except RuntimeError:
            return None
        while widget is not None:
            if hasattr(widget, '_graphicLegendVisible') and hasattr(widget, 'setLegendsVisible'):
                return widget
            widget = widget.parent()
        return None

    def _applyLegendVisibility(self):
        view = self._owningGraphicView()
        if view is not None:
            applyLegendVisibility(view, self._graphic)


def applyLegendVisibility(graphicView, graphic) -> bool:
    """Colour "Legend · Show" (renderOptions colormap.show) on the graphic's
    scalar bar in ``graphicView``: the primary vtkScalarBarWidget is switched
    Off/On and an overlay graphic's vtkScalarBarActor hidden/shown, through
    the view's own per-graphic legend flags and ``setLegendsVisible``.

    Only a legend this option hid is shown again, so a graphic hidden from
    the scene keeps its legend hidden.  Returns True when anything changed."""
    flags = getattr(graphicView, '_graphicLegendVisible', None)
    if flags is None or graphic is None:
        return False
    uid = graphic.uuid
    if uid not in flags:
        return False
    hidden = graphicView.__dict__.setdefault('_optionHiddenLegends', set())
    show = propsutil.getBool(graphic.renderOptions, 'colormap.show', True)
    changed = False
    if not show and flags.get(uid, True):
        flags[uid] = False
        hidden.add(uid)
        changed = True
    elif show and uid in hidden:
        hidden.discard(uid)
        if not flags.get(uid, True):
            flags[uid] = True
            changed = True
    if changed:
        graphicView.setLegendsVisible(getattr(graphicView, '_legendsVisible', True))
    return changed


PROCESSOR_ARRAY_NAMES = ('processor', 'Processor', 'procID', 'procId', 'ProcID',
                         'ProcessId', 'ProcessID', 'vtkProcessId', 'vtkOriginalProcessIds')


def hasProcessorArray(data) -> bool:
    """G-06: True when ``data`` (a dataset or a multiblock of them) carries a
    point or cell array DisplayControl._applyProcessorColoring can colour by."""
    if data is None:
        return False
    if flow_ops.isVolumeRef(data):   # RG-70: the window holds a handle; it knows the field names
        return any(n in data.meta.cellFields or n in data.meta.pointFields for n in PROCESSOR_ARRAY_NAMES)
    if hasattr(data, 'GetNumberOfBlocks'):
        return any(hasProcessorArray(data.GetBlock(i)) for i in range(data.GetNumberOfBlocks()))
    for attrs in ('GetPointData', 'GetCellData'):
        bag = getattr(data, attrs, None)
        bag = bag() if bag is not None else None
        if bag is not None and any(bag.GetArray(n) is not None for n in PROCESSOR_ARRAY_NAMES):
            return True
    return False


def _sectionCap():
    """P4 VIEW-16: the clip cap helpers (imported late: workspace -> graphics)."""
    from foamflow.view.results.workspace import section_cap
    return section_cap

# P4 gfxa EOF seam: points/outline representation, shading/specular, feature
# edges, curvature + normal glyphs and surface LIC (display_extras.py).
from foamflow.view.results.graphics import display_extras as _p4dx  # noqa: E402

_p4dx.install(DisplayControl)

# --------------------------------------------------------------------------- #
# P4 GFX-09: glyph orientation and scale arrays apart from the vector field
# (vector.orientField, vector.scaleBy 'field' + vector.scaleField); the rules
# live in foamflow.base.render.glyph_arrays.  Appended: no cited line moves.
# --------------------------------------------------------------------------- #
_applyVectorClampBase = DisplayControl._applyVectorClamp


def _applyVectorClampAndGlyphArrays(self, vectorField):
    _applyVectorClampBase(self, vectorField)
    from foamflow.base.render import glyph_arrays
    glyph_arrays.applyToControl(self)


DisplayControl._applyVectorClamp = _applyVectorClampAndGlyphArrays


# --------------------------------------------------------------------------- #
# P4 GFX-12: time-dependent pathlines / streaklines across written times
# (stream.unsteady, stream.unsteady.release, stream.unsteady.steps); the
# integration lives in foamflow.base.render.unsteady_pathlines and the wrapper
# in foamflow.view.results.graphics.unsteady_stream.  Appended: no cited line moves.
# --------------------------------------------------------------------------- #
from foamflow.view.results.graphics import unsteady_stream as _unsteady_stream  # noqa: E402

_unsteady_stream.install(DisplayControl)


def _streamLineDeco(props):
    """FA-RR3-2: the Line style's decorator: a pass-through for a solid line,
    the dash filter for a dashed or dotted one (R11.14 A2.4 P3: flow_ops.makeDeco)."""
    return flow_ops.makeDeco(flow_ops.decoSpec(
        'line', pattern=propsutil.getStr(props, 'stream.linePattern', 'solid')))


def _pointsOf(data):
    """``(n, 3)`` coordinates of ``data``'s points (the seed points sent to stream.trace)."""
    import numpy as np
    from vtkmodules.util.numpy_support import vtk_to_numpy
    if data is None or not data.GetNumberOfPoints():
        return np.zeros((0, 3))
    return vtk_to_numpy(data.GetPoints().GetData()).astype(float).reshape(-1, 3)


# FF-0748: the streamline arrows follow the opacity and the colour mode of the
# streamlines.
def _streamArrowFollows(control, *, opacity=None, scalars=None):
    actor = getattr(control, '_streamArrowActor', None)
    mapper = getattr(control, '_streamArrowMapper', None)
    if opacity is not None and actor is not None:
        actor.GetProperty().SetOpacity(opacity)
    if scalars is not None and mapper is not None:
        mapper.SetScalarVisibility(bool(scalars))


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# ==== R11.14 A2.5 (FF-1115g): the graphics' interaction copy without stalls ====
# Appended so no register-cited line above moves (FF-H712).
#
# The G4-T2 proxy above ran vtkQuadricDecimation (after a geometry and a triangle
# filter) on every surface over 500 000 cells, as one VTK worker job.  The VTK
# Python wrapper keeps the GIL for a whole Update(), so the window stood still for
# the whole build: 1.4 s for a 0.5 M-quad surface, which it hardly reduced.  The
# copy then replaced the mapper's input at every drag start and the full surface
# was uploaded again at every release.
#
# Now (plan item 9, V1 Q6): a reduced copy is wanted only when the surface is large
# enough to rotate slowly (draw_staging.lodWanted: above 10 M triangles drawn with
# edges, 20 M without).  It is built by quadric clustering in pieces of about 1 M
# triangles, one VTK worker job each, so the window runs between them.  While the
# camera moves the actor draws a second mapper over the copy; at release its own
# mapper comes back unchanged, with its GPU buffers, so nothing is uploaded again.
# 'lod.disabled' is honoured as before.
from foamflow.base.render import draw_staging as _ds  # noqa: E402
from foamflow.base.render.interaction.interaction_lod import _copyMapperState as _copyLodState  # noqa: E402


def _lodBuildWanted(data) -> bool:
    """A copy is built when the surface could need one (the edge limit, the lower)."""
    return _ds.lodWanted(_ds.triangleCount(data), True)


def _scheduleLodProxyBounded(self, generation):
    if propsutil.getBool(self._displayItem.properties, 'lod.disabled'):
        self._lodProxyData = None
        return
    data = self._fullResMapperData
    if data is None:
        return
    old = self._lodTask
    if old is not None and not old.done():
        old.cancel()
    self._lodTask = None
    if not _lodBuildWanted(data):
        self._lodProxyData = None
        self._lodProxySource = None
        return

    async def build():
        jobs, finish = await vtk_run_in_thread(_ds.reducedCopyJobs, data)
        parts = []
        for job in jobs:
            if self._closed or generation != self._pipelineGeneration:
                return
            parts.append(await vtk_run_in_thread(job))
        proxy = finish(parts)
        if not self._closed and generation == self._pipelineGeneration:
            self._lodProxyData = proxy
            self._lodProxySource = data

    self._lodTask = tasks.spawn(build(), owner=self, name='graphic interaction copy')


def _onInteractionStartSwapped(self, *_):
    proxy = self._lodProxyData
    actor = self._scaffoldActor
    if proxy is None or actor is None or self._lodInteracting:
        return
    if getattr(self, '_lodProxySource', None) is not self._fullResMapperData:
        return      # made for other data: drawn in full until the new copy is ready
    if not _ds.lodWanted(_ds.triangleCount(self._fullResMapperData), _ds.edgesShown(actor)):
        return
    own = actor.GetMapper()
    if own is None or own.GetClassName() not in ('vtkOpenGLPolyDataMapper', 'vtkPolyDataMapper'):
        return      # a LIC or other special mapper keeps its look while moving
    lod = getattr(self, '_lodMapper', None)
    if lod is None:
        lod = vtkPolyDataMapper()
        lod.SetStatic(True)
        self._lodMapper = lod
    if lod.GetInput() is not proxy:
        lod.SetInputData(proxy)
    _copyLodState(lod, own)
    self._lodOwnMapper = own
    actor.SetMapper(lod)
    self._lodSwapped = True


def _onInteractionEndSwapped(self, *_):
    if not getattr(self, '_lodSwapped', False):
        return
    self._lodSwapped = False
    actor = self._scaffoldActor
    own, self._lodOwnMapper = getattr(self, '_lodOwnMapper', None), None
    if actor is not None and own is not None and actor.GetMapper() is self._lodMapper:
        actor.SetMapper(own)
    self._view.refresh()


_scheduleLodProxyBounded.__name__ = '_scheduleLodProxy'
_scheduleLodProxyBounded.__qualname__ = 'DisplayControl._scheduleLodProxy'
_scheduleLodProxyBounded.__wrapped__ = DisplayControl._scheduleLodProxy
_onInteractionStartSwapped.__name__ = '_onInteractionStart'
_onInteractionStartSwapped.__qualname__ = 'DisplayControl._onInteractionStart'
_onInteractionStartSwapped.__wrapped__ = DisplayControl._onInteractionStart
_onInteractionEndSwapped.__name__ = '_onInteractionEnd'
_onInteractionEndSwapped.__qualname__ = 'DisplayControl._onInteractionEnd'
_onInteractionEndSwapped.__wrapped__ = DisplayControl._onInteractionEnd
DisplayControl._lodProxySource = None
DisplayControl._lodMapper = None
DisplayControl._lodOwnMapper = None
DisplayControl._lodSwapped = False
DisplayControl._scheduleLodProxy = _scheduleLodProxyBounded
DisplayControl._onInteractionStart = _onInteractionStartSwapped
DisplayControl._onInteractionEnd = _onInteractionEndSwapped
# ==== end of the R11.14 A2.5 block ==========================================


# ---------------------------------------------------------------------------
# R11.26: a selected object is framed. The magenta edges of every cell hid the contour that was selected.
_FRAME_COLOUR = (0.29, 0.62, 1.0)


def _frameOn(self) -> None:
    bounds = self._scaffoldActor.GetBounds()
    if bounds is None or bounds[0] > bounds[1]:
        return
    from vtkmodules.vtkFiltersSources import vtkOutlineSource
    from vtkmodules.vtkRenderingCore import vtkActor as Actor, vtkPolyDataMapper as Mapper
    if getattr(self, '_frameActor', None) is None:
        self._frameSource = vtkOutlineSource()
        mapper = Mapper()
        mapper.SetInputConnection(self._frameSource.GetOutputPort())
        mapper.ScalarVisibilityOff()
        actor = Actor()
        actor.SetMapper(mapper)
        actor.PickableOff()
        actor.UseBoundsOff()
        look = actor.GetProperty()
        look.SetColor(*_FRAME_COLOUR)
        look.SetLineWidth(2.5)
        look.LightingOff()
        self._frameActor = actor
        self._addActor(actor)
    self._frameSource.SetBounds(bounds)
    _syncFrame(self)


def _frameOff(self) -> None:
    actor, self._frameActor = getattr(self, '_frameActor', None), None
    if actor is not None:
        self._removeActor(actor)


_updateScaffoldInfoUnframed = DisplayControl.updateScaffoldInfo
_closeUnframed = DisplayControl.close


async def _updateScaffoldInfoFramed(self, *args, **kwargs):
    result = await _updateScaffoldInfoUnframed(self, *args, **kwargs)
    if self._highlighted and not self._closed:
        _frameOn(self)       # the surface moved: so does its frame
    return result


def _closeFramed(self, *args, **kwargs):
    _frameOff(self)
    return _closeUnframed(self, *args, **kwargs)


DisplayControl._highlightOn = _frameOn
DisplayControl._highlightOff = _frameOff
DisplayControl.updateScaffoldInfo = _updateScaffoldInfoFramed
DisplayControl.close = _closeFramed


def _diagonal(data) -> float:
    """The diagonal of ``data``'s bounds; 0.0 when it has none (RG-82)."""
    try:
        b = data.GetBounds()
    except Exception:   # noqa: BLE001 - no geometry
        return 0.0
    if b[1] < b[0]:     # VTK's "empty" bounds
        return 0.0
    diag = ((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2) ** 0.5
    return diag if 0.0 < diag < float('inf') else 0.0


# RG-59: the selection frame is on the view only while something of its object is.  It was set once, when made.
def _syncFrame(self) -> None:
    frame = getattr(self, '_frameActor', None)
    if frame is not None:
        actors = (self._scaffoldActor, self._vectorActor, self._streamActor)
        frame.SetVisibility(any(a is not None and a.GetVisibility() for a in actors))


def _withFrame(name: str) -> None:
    import inspect
    plain = getattr(DisplayControl, name)
    if inspect.iscoroutinefunction(plain):
        async def run(self, *args, **kwargs):
            result = await plain(self, *args, **kwargs)
            _syncFrame(self)
            return result
    else:
        def run(self, *args, **kwargs):
            result = plain(self, *args, **kwargs)
            _syncFrame(self)
            return result
    run.__name__, run.__wrapped__ = name, plain
    setattr(DisplayControl, name, run)


for _name in ('setActorVisible', 'applySceneDisplay', 'showVectors', 'hideVectors', 'showStreamlines',
              'hideStreamlines'):
    _withFrame(_name)
