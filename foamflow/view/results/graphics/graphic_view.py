#!/usr/bin/env python
# -*- coding: utf-8 -*-

from uuid import UUID, uuid4

from PySide6.QtGui import QAction, QColor

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QHeaderView, QMenu, QToolButton,
                               QWidget)

import qasync

from vtkmodules.vtkCommonCore import VTK_FONT_FILE, vtkLookupTable, vtkScalarsToColors
from vtkmodules.vtkRenderingAnnotation import vtkScalarBarActor
from vtkmodules.vtkRenderingCore import vtkActor, vtkTextProperty

from foamflow.app import app

from foamflow.base.constants import FieldType, VectorComponent
from foamflow.base.graphic.color_scheme import getColorTable
from foamflow.base.graphic.graphic import Graphic
from foamflow.base.graphic.display_item import DisplayItem
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.openfoam.solver_field import getSolverFieldName

from foamflow.view.results.graphics.colormap_dialog import ColormapDialog
from foamflow.view.results.graphics.display_control_panel_ui import Ui_DisplayControlPanel
from foamflow.view.results.graphics.opacity_dialog import OpacityDialog
from foamflow.view.widgets.colour_field import PaletteChooser
from foamflow.view.results.graphics.display_item_dialog import DisplayItemDialog
from foamflow.view.results.graphics.scalar_bar_widget import ScalarBarWidget
from foamflow.view.widgets.rendering_view import RenderingView
from foamflow.base.render.scene import SceneManager
from foamflow.base.render import exporters as rexporters
from foamflow.view.results.graphics.pathlines_panel import PathlinesPanel
from foamflow.view.results.graphics.particles_panel import ParticlesPanel, applyParticleOptions, seedParticleDefaults
from foamflow.view.results.graphics.vectors_panel import VectorsPanel
from foamflow.view.results.graphics.filters_panel import FiltersPanel
from foamflow.view.results.graphics import legend_layout, scene_tools
from foamflow.view.results.graphics import legend_clearance
from foamflow.view.results.graphics import legend_units as _legendUnits
from foamflow.view.results.graphics.time_toolbar import TimeToolbar

from resources import resource

from foamflow.view.widgets.overlay_frame import OverlayFrame

from foamflow.view.results.graphics.display_control import ColorMode, DisplayMode, DisplayControl, Column, applyLegendVisibility
from widgets.progress_dialog import ProgressDialog


VTK_ORIENT_HORIZONTAL = 0
VTK_ORIENT_VERTICAL   = 1


class VisualReportView(RenderingView):
    """Persistent Results canvas with a rebindable active Graphic.

    ``graphic`` is optional so the canvas can exist as soon as a mesh exists;
    no synthetic Graphic/database row is required.  The VTK render window,
    camera and base-mesh actors live for the lifetime of this widget.
    """

    # WP-23a: fires (controller) on create and (None) on dispose
    timeControllerChanged = Signal(object)

    # WP-37: 'select' | 'probe' | None; probe text ('' when nothing to show)
    pickModeChanged = Signal(object)
    probeReadoutChanged = Signal(str)

    def renderingMode(self):
        # The combobox is hidden in Classic and shown in the shell's top bar
        # (mockup rmode); the Setup MeshModel binds to this canvas and asks.
        # Surface With Edges until the combo says otherwise.
        from foamflow.mesh.mesh_model import DisplayMode as MeshDisplayMode
        return self._ui.renderingMode.currentData() or MeshDisplayMode.DISPLAY_MODE_SURFACE_EDGE

    def __init__(self, parent: QWidget, graphic: Graphic | None = None):
        super().__init__(parent)

        # The Rendering Mode combobox stays out of the Classic strip, as
        # before; the shell's top bar adopts it by name and shows it.
        layout = self._ui.renderingMode.parentWidget().layout(); self._ui.renderingMode.hide()

        self._ui.renderingMode.blockSignals(True)   # the mesh default
        self._ui.renderingMode.setCurrentIndex(3)   # Surface With Edges
        self._ui.renderingMode.blockSignals(False)

        self._dialog = None

        # W3-A: the recording controller is released on close AND on
        # destruction without a close; the hook holds the box, never `self`.
        videoBox = _videoBoxOf(self)
        self.destroyed.connect(lambda *_a: _disposeVideoBox(videoBox))

        self._lookupTable = vtkLookupTable()
        self._graphicLookupTables: dict[UUID, vtkLookupTable] = {}
        self._overlayGraphics: dict[UUID, Graphic] = {}
        self._overlayScalarBars: dict[UUID, vtkScalarBarActor] = {}
        self._graphicLegendVisible: dict[UUID, bool] = {}
        self._legendsVisible = True

        self._legendButton = QToolButton(self)
        self._legendButton.setObjectName('legendButton')
        self._legendButton.setText(self.tr('Legends'))
        self._legendButton.setToolTip(self.tr('Show or hide all result legends'))
        self._legendButton.setCheckable(True)
        self._legendButton.setChecked(True)
        self._legendButton.toggled.connect(self.setLegendsVisible)
        layout.addWidget(self._legendButton)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self._overlayFrame = OverlayFrame(self._view)
        self._overlayFrame.rememberState('displayControl')   # UI-B-019: collapse state kept in QSettings

        self._displayControlUi = Ui_DisplayControlPanel()
        self._displayControlUi.setupUi(self._overlayFrame)

        self._treeWidget = self._displayControlUi.treeWidget
        self._treeWidget.headerItem().setText(Column.NAME_COLUMN, self.tr('Name'))
        self._treeWidget.headerItem().setText(Column.TYPE_COLUMN, self.tr('Type'))
        self._treeWidget.headerItem().setText(Column.COLOR_COLUMN, '')

        self._menu = QMenu(self._treeWidget)
        self._setUpContextMenu(self._menu)

        self._controls: dict[UUID, DisplayControl] = {}
        self._selectedControls: list[DisplayControl] = []
        self._overlayGraphicControls: dict[UUID, list[UUID]] = {}

        self._treeWidget.setColumnWidth(Column.COLOR_COLUMN, 20)

        self._treeWidget.header().setSectionResizeMode(Column.NAME_COLUMN, QHeaderView.ResizeMode.Stretch)
        self._treeWidget.header().setSectionResizeMode(Column.TYPE_COLUMN, QHeaderView.ResizeMode.ResizeToContents)

        self._colormap = ScalarBarWidget(self, graphic, self._colormapDoubleClicked)
        self._colormap.SetInteractor(self._view.interactor())

        actor: vtkScalarBarActor = self._colormap.GetScalarBarActor(); self._legendActor = actor   # kept: it carries its number format
        actor.SetLookupTable(self._lookupTable)
        actor.UnconstrainedFontSizeOn()

        actor.SetTitle(graphic.fieldDisplayName if graphic is not None else '')
        _labelfmt.dress(actor, _labelfmt.DEFAULT_FORMAT)   # one number rule for every legend

        titleTextProp: vtkTextProperty = actor.GetTitleTextProperty()
        titleTextProp.SetFontFamily(VTK_FONT_FILE)
        titleTextProp.SetFontFile(str(resource.file('Pretendard-Bold.ttf')))
        titleTextProp.SetFontSize(15)

        labelTextProp: vtkTextProperty = actor.GetLabelTextProperty()
        labelTextProp.SetFontFamily(VTK_FONT_FILE)
        labelTextProp.SetFontFile(str(resource.file('PretendardVariable.ttf')))
        labelTextProp.SetFontSize(13)

        representation = self._colormap.GetScalarBarRepresentation()
        representation.SetOrientation(VTK_ORIENT_HORIZONTAL)
        representation.SetPosition(0.35, 0.03)
        representation.SetPosition2(0.3, 0.1)  # Relative position from position1

        if graphic is not None:
            self._colormap.SetEnabled(int(_legendShown(graphic)))  # Colour > Legend > Show
        self._overlayFrame.collapsed.connect(lambda _c=False: self.keepLegendClear())

        self._graphic = graphic

        # R1-T4: SceneManager wraps the existing renderer; typed display
        # items, annotations, repeats and backgrounds are managed through it.
        self._sceneManager = SceneManager(self._view.renderer(), self._view.interactor()); self._sceneManager.setRenderHook(self._view.refresh)  # R11.14 win: late (server) shells draw  # noqa: E702
        # GH RT T4: legend text that reads on whatever background is drawn
        self._view.renderer().AddObserver('StartEvent', self._applyLegendTextColour)
        from foamflow.view.results.graphics import interactor_styles
        interactor_styles.applyPreset(self._view, interactor_styles.currentPreset())
        from foamflow.view.results.graphics import viewport_interaction as _vpa; _vpa.install(self)  # P4 vpa: VIEW-02/05/12/13/14/21/24/25/30
        _installLegendClicks(self); legend_clearance.install(self)   # V-01: legends keep clear of the shell's floating panels

        # R7-T1: coarse rendering while interacting, full-res when still
        from foamflow.base.render.performance import enableInteractionLOD
        enableInteractionLOD(self._view.interactor())

        self._scaffold2displayControl: dict[UUID, UUID] = {}
        self._updatedScaffolds: set[UUID] = set()
        self._baseMeshActors = []
        self._commonSignalsConnected = False
        self._graphicSignalsConnected = False
        self._connectSignalsSlots()
        if graphic is not None:
            self._buildGraphicControls(graphic, fit=True)

    @property
    def sceneManager(self) -> SceneManager:
        return self._sceneManager

    @property
    def _videoController(self):
        """The recording controller (created lazily by the time toolbar or the
        workspace Record button); stored in a box the destroyed hook can see."""
        return _videoBoxOf(self)[0]

    @_videoController.setter
    def _videoController(self, controller):
        _videoBoxOf(self)[0] = controller

    def timeController(self):
        """WP-23a: the TimeController of the bound graphic (created on first
        use, disposed on rebind / unbind); None when no graphic is bound."""
        controller = getattr(self, '_timeController', None)
        if controller is not None and not controller.isDisposed():
            return controller
        if self._graphic is None:
            return None
        if getattr(self, '_videoController', None) is None:
            self._videoController = scene_tools.VideoRecordingController(
                self._view.renderer().GetRenderWindow())
        from foamflow.view.results.graphics.time_controller import TimeController
        controller = TimeController(self._graphic, self._sceneManager,
                                    self._view.refresh, self._videoController,
                                    applyTime=self._applyGlobalGraphicTime,
                                    owner=self, parent=self)
        self._timeController = controller
        self.timeControllerChanged.emit(controller)
        return controller

    def disposeVideoController(self):
        """Release the recording controller.  Idempotent (W3-A handoff)."""
        _disposeVideoBox(_videoBoxOf(self))

    def _connectSignalsSlots(self):
        if not self._commonSignalsConnected:
            self._treeWidget.customContextMenuRequested.connect(self._showContextMenu)
            self._treeWidget.itemSelectionChanged.connect(self._selectedItemsChanged)
            self._view.customContextMenuRequested.connect(self._showContextMenuOnRenderingView)
            self._view.actorPicked.connect(self._actorPicked)

            self._opacityDialog.accepted.connect(self._opacityChanged)
            self._colorDialog.accepted.connect(self._colorChanged)
            ScaffoldsDB().scaffoldUpdated.asyncConnect(self._scaffoldUpdated)
            self._subscribeOilFlowRefresh()
            self._commonSignalsConnected = True
        self._connectGraphicSignals()

    def _connectGraphicSignals(self):
        if self._graphic is None or self._graphicSignalsConnected:
            return
        self._graphic.instanceUpdated.asyncConnect(self._reportUpdated)
        self._graphic.displayItemAdded.asyncConnect(self._displayItemAdded)
        self._graphic.displayItemRemoving.asyncConnect(self._displayItemRemoving)
        self._graphicSignalsConnected = True

    def _disconnectGraphicSignals(self):
        if self._graphic is None or not self._graphicSignalsConnected:
            return
        for signal, slot in (
                (self._graphic.instanceUpdated, self._reportUpdated),
                (self._graphic.displayItemAdded, self._displayItemAdded),
                (self._graphic.displayItemRemoving, self._displayItemRemoving)):
            try:
                signal.disconnect(slot)
            except Exception:
                logger.debug('Graphic signal already disconnected',
                             exc_info=True)
        self._graphicSignalsConnected = False

    def _disconnectSignalsSlots(self):
        self._disconnectGraphicSignals()
        if self._commonSignalsConnected:
            try:
                ScaffoldsDB().scaffoldUpdated.disconnect(self._scaffoldUpdated)
            except Exception:
                logger.debug('Scaffold signal already disconnected',
                             exc_info=True)
            self._unsubscribeOilFlowRefresh()
            self._commonSignalsConnected = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._overlayFrame.updateGeometry()
        self.keepLegendClear()

    def keepLegendClear(self) -> bool:
        """UI-E-008: a legend still at its default position stays inside the free
        viewport: its x moves right of the display-control panel when they overlap.
        A legend the user placed (stored colormap.x) is never moved."""
        graphic = getattr(self, '_graphic', None)
        colormap = getattr(self, '_colormap', None)
        frame = getattr(self, '_overlayFrame', None)
        if graphic is None or colormap is None or frame is None:
            return False
        if 'colormap.x' in graphic.renderOptions or not frame.isVisibleTo(self._view):
            return False
        width, height = self._view.width(), self._view.height()
        if width < 50 or height < 50:
            return False
        rep = colormap.GetScalarBarRepresentation()
        x, y = rep.GetPosition()
        w, h = rep.GetPosition2()
        box = frame.geometry()
        # the panel in VTK fractions (origin bottom left)
        left, right = box.left() / width, (box.right() + 1) / width
        bottom, top = 1 - (box.bottom() + 1) / height, 1 - box.top() / height
        overlaps = x < right and x + w > left and y < top and y + h > bottom
        if not overlaps:
            return False
        newX = min(right + 0.01, max(0.0, 1.0 - w))
        if abs(newX - x) < 1e-6:
            return False
        rep.SetPosition(newX, y)
        self._view.refresh()
        return True

    def closeEvent(self, event):
        self.disposeVideoController()
        # WP-23a: stop playback; the strip and the dialog drop the controller.
        controller = getattr(self, '_timeController', None)
        if controller is not None:
            try:
                controller.shutdown()
            except Exception:
                logger.debug('time controller shutdown failed', exc_info=True)
            self._timeController = None
            self.timeControllerChanged.emit(None)
        if getattr(self, '_clipWidgetController', None) is not None:
            self._clipWidgetController.off()
        self._closeDisplayControls()
        self.clearBaseMesh()
        self._disconnectSignalsSlots()
        self._clearOilFlowOnClose()

        super().closeEvent(event)

    def _closeDisplayControls(self):
        for did, control in list(self._controls.items()):
            try:
                control.close()
            except Exception:
                logger.warning('Display control cleanup failed', exc_info=True)
            self._controls.pop(did, None)
        while self._treeWidget.topLevelItemCount():
            self._treeWidget.takeTopLevelItem(0)
        self._selectedControls.clear()
        self._overlayGraphicControls.clear()
        self._scaffold2displayControl.clear()
        self._clearOverlayLegends()
        self._graphicLookupTables.clear()
        self._graphicLegendVisible.clear()

    def _clearGraphicSceneItems(self):
        from foamflow.view.results.graphics import particles_panel
        particles_panel.detachLegends(self._sceneManager)
        for key in tuple(self._sceneManager.items()):
            self._sceneManager.removeItem(key)
        self._sceneManager.clearTextAnnotations()
        self._sceneManager.setTimeStamp(None)
        self._sceneManager.showScaleRuler(False)
        self._sceneManager.setLogoOverlay(None)
        self._sceneManager.setLayout('1')
        from foamflow.view.results.graphics import viewport_interaction as _vpa; _vpa.clearGraphicState(self)  # P4 vpa

    def _buildGraphicControls(self, graphic: Graphic, *, fit=False) -> None:
        self._graphic = graphic
        self._colormap._report = graphic
        self._graphicLookupTables[graphic.uuid] = self._lookupTable
        self._graphicLegendVisible[graphic.uuid] = True
        graphic.rangeMin, graphic.rangeMax = graphic.getValueRange(
            graphic.useNodeValues, graphic.relevantScaffoldsOnly)
        for scaffoldUuid in graphic.getScaffolds():
            item = graphic.getDisplayItem(scaffoldUuid)
            displayUuid = self._createDisplayControl(item)
            self._scaffold2displayControl[item.scaffoldUuid] = displayUuid
        self._updateLookupTable(graphic, self._lookupTable,
                                self._colormap.GetScalarBarActor())
        self.restoreSceneItems()
        self._connectGraphicSignals()
        self._colormap.SetEnabled(int(_legendShown(graphic)))  # no flash of a hidden legend
        self._restackScalarBars()
        if fit:
            self._view.fitCamera()
        else:
            self._view.refresh()

    def bindGraphic(self, graphic: Graphic) -> bool:
        """Rebind the persistent render window without changing its camera.

        Only the very same object is a no-op: a reloaded graphic with the same
        uuid (case reload, results invalidation) is a new object and is bound
        (E-03)."""
        if graphic is None:
            return False
        if self._graphic is graphic:
            self.clearOverlays()
            return True
        camera = self.serializeCamera()
        # WP-23a: playback stops on rebind; the controller is replaced and
        # every view (dialog, strip) rebinds to the new one.
        old = getattr(self, '_timeController', None)
        if old is not None:
            old.shutdown()
            self._timeController = None
            self.timeControllerChanged.emit(None)
        toolbar = getattr(self, '_timeToolbar', None)
        if toolbar is not None:
            toolbar.setController(None)
        self._disconnectGraphicSignals()
        self._closeDisplayControls()
        self._clearGraphicSceneItems()
        self._colormap.Off()
        self._graphic = None
        try:
            self._buildGraphicControls(graphic, fit=False)
        except Exception:
            self._closeDisplayControls()
            self._graphic = None
            self._colormap.Off()
            raise
        if camera:
            self.restoreCamera(camera)
        try:
            controller = self.timeController()
        except Exception:
            logger.exception('time controller could not be created')
            controller = None
        if toolbar is not None and controller is not None:
            toolbar.setController(controller)
        return True

    def unbindGraphic(self) -> None:
        camera = self.serializeCamera()
        old = getattr(self, '_timeController', None)
        if old is not None:
            old.shutdown()
            self._timeController = None
            self.timeControllerChanged.emit(None)
        toolbar = getattr(self, '_timeToolbar', None)
        if toolbar is not None:
            toolbar.setController(None)    # views show "no graphic", disabled
        self._disconnectGraphicSignals()
        self._closeDisplayControls()
        self._clearGraphicSceneItems()
        self._graphic = None
        self._colormap.Off()
        if camera:
            self.restoreCamera(camera)
        self._view.refresh()

    def setBaseMeshDatasets(self, datasets, *, fit=False) -> None:
        """Build Results-owned actors from view-neutral mesh datasets."""
        from foamflow.mesh.mesh_model import getActor
        self.clearBaseMesh(refresh=False)
        for index, dataset in enumerate(datasets or ()):
            if dataset is None:
                continue
            actor = getActor(dataset)
            actor.SetObjectName(f'results-base-mesh:{index}')
            prop = actor.GetProperty()
            prop.SetColor(0.78, 0.80, 0.84)
            prop.SetEdgeColor(0.25, 0.27, 0.32)
            prop.SetRepresentationToSurface()
            prop.EdgeVisibilityOn()
            prop.SetOpacity(0.38)
            self._view.addActor(actor)
            self._baseMeshActors.append(actor)
        if self._baseMeshActors and fit:
            self._view.fitCamera()
        else:
            self._view.refresh()

    def clearBaseMesh(self, *, refresh=True) -> None:
        for actor in self._baseMeshActors:
            try:
                self._view.removeActor(actor)
            except Exception:
                logger.debug('Base mesh actor already detached', exc_info=True)
        self._baseMeshActors.clear()
        if refresh:
            self._view.refresh()

    def _colormapDoubleClicked(self):
        if self._graphic is None:
            return
        self._dialog = ColormapDialog(self, self._graphic)
        self._dialog.accepted.connect(self._updateLookupTable)
        self._dialog.open()

    def _updateLookupTable(self, graphic: Graphic | None = None,
                           lookupTable: vtkLookupTable | None = None,
                           scalarBarActor: vtkScalarBarActor | None = None):
        graphic = graphic or self._graphic
        if graphic is None:
            return
        if lookupTable is None:
            lookupTable = self._graphicLookupTables.get(graphic.uuid)
            if lookupTable is None:
                primary = self._graphic
                if primary is None or getattr(primary, 'uuid', None) != graphic.uuid:
                    return   # RG-206: a graphic without a table here (one just removed) never recolours the primary legend
                lookupTable = self._lookupTable
        levels = graphic.numberOfLevels

        actor = scalarBarActor
        if actor is None and graphic is self._graphic:
            actor = self._colormap.GetScalarBarActor()
        from foamflow.base.graphic import props_xml as _props
        title = _props.getStr(graphic.renderOptions, 'colormap.title',
                              graphic.fieldDisplayName)
        title = _autoUnitTitle(graphic, title)   # R5-GFX-10
        if actor is not None:
            actor.SetLookupTable(lookupTable)
            # GH RT T4: field [unit] only; the newline keeps the title clear of the ticks
            actor.SetTitle(f'{title}\n')
            actor.SetMaximumNumberOfColors(levels)
            actor.SetNumberOfLabels(_props.getInt(
                graphic.renderOptions, 'colormap.labels', 5))
            # the numbers follow the range set below (label_format.dress)
            _legendUnits.labelFormat(actor, graphic)

        representation = (self._colormap.GetScalarBarRepresentation()
                          if graphic is self._graphic else None)
        if representation is not None:
            _placeStored(representation, graphic.renderOptions)   # GH RT T4

        if graphic.field.type == FieldType.VECTOR:
            if graphic.fieldComponent == VectorComponent.MAGNITUDE:
                if lookupTable.GetVectorMode() != vtkScalarsToColors.MAGNITUDE:
                    lookupTable.SetVectorMode(vtkScalarsToColors.MAGNITUDE)
            else:
                if lookupTable.GetVectorMode() != vtkScalarsToColors.COMPONENT:
                    lookupTable.SetVectorMode(vtkScalarsToColors.COMPONENT)

                if graphic.fieldComponent == VectorComponent.X:
                    if lookupTable.GetVectorComponent() != 0:
                        lookupTable.SetVectorComponent(0)
                elif graphic.fieldComponent == VectorComponent.Y:
                    if lookupTable.GetVectorComponent() != 1:
                        lookupTable.SetVectorComponent(1)
                elif graphic.fieldComponent == VectorComponent.Z:
                    if lookupTable.GetVectorComponent() != 2:
                        lookupTable.SetVectorComponent(2)

        lookupTable.SetNumberOfTableValues(levels)

        # R3-T2: log scale (renderOptions 'colormap.log'), guarded to
        # strictly-positive ranges.  W2-E A-09: decided from the range this
        # call is about to apply, not the table's previous range.
        if graphic.useCustomRange:
            try:
                newMin = float(graphic.customRangeMin)   # same sign in Pa and p/rho
            except (TypeError, ValueError):
                newMin = 0.0
        else:
            newMin = graphic.rangeMin
        # FF-0805: one log rule for the surface and the particle paths
        # (colormap_scalar_rules.applyLogScale: log10 only on a range above 0).
        from foamflow.view.results.graphics import colormap_scalar_rules as _csr
        _csr.applyLogScale(lookupTable, graphic.renderOptions, newMin)

        if graphic.useCustomColorScheme:
            rMin, gMin, bMin, _ = graphic.customMinColor.getRgbF()
            rMax, gMax, bMax, _ = graphic.customMaxColor.getRgbF()

            if levels > 1:
                rInc = (rMax - rMin) / (levels-1)
                gInc = (gMax - gMin) / (levels-1)
                bInc = (bMax - bMin) / (levels-1)
                for i in range(0, levels):
                    r = rMin + i * rInc
                    g = gMin + i * gInc
                    b = bMin + i * bInc
                    lookupTable.SetTableValue(i, r, g, b)
            else:
                lookupTable.SetTableValue(0, rMin, gMin, bMin)

        else:
            table = getColorTable(graphic.colorScheme, levels)
            for i in range(0, levels):
                lookupTable.SetTableValue(
                    i, table[i*3], table[i*3+1], table[i*3+2])

        # R5-T1 (partial): imported ParaView preset overrides the scheme.
        # W2-E A-05: applied after the scheme loop so it is not overwritten.
        self._applyImportedColormap(graphic, lookupTable)

        # FF-0805: the above / below colours ('colormap.aboveColor' /
        # 'colormap.belowColor', transparent by default) and their switches
        # are set after the table range below, by
        # colormap_scalar_rules.applyOutOfRange, the rule the particle path
        # (dpm particles and tracks) applies too.
        #
        # W2-E A-14: above and below are independent options; clip to range
        # turns both on.
        #
        #
        #

        # White for NaN Value, for missing fields in Solid Region for example
        # Transparent value of 0.5 might be better
        # But it did not work well on OpenGL
        lookupTable.SetNanColor(1, 1, 1, 1)

        if graphic.useCustomRange:
            # GH U-2: the custom range is typed in the shown unit (Pa for
            # kinematic pressure); the table colours the stored values.
            lookupTable.SetTableRange(*_legendUnits.storedRange(
                graphic, float(graphic.customRangeMin), float(graphic.customRangeMax)))
        else:
            lookupTable.SetTableRange(graphic.rangeMin, graphic.rangeMax)   # round-off ends: label_format

        # W2-E A-14: above and below are independent options.
        # FF-0805: colours and switches, one rule for both paths.
        _csr.applyOutOfRange(lookupTable, graphic)
        #
        #
        #
        #

        lookupTable.Build()

    async def _scaffoldUpdated(self, uuid: UUID):
        if uuid not in self._scaffold2displayControl:
            return  # Not my scaffold

        scaffold = ScaffoldsDB().findScaffold(uuid)
        if scaffold is None:
            return  # W1-E guard: the scaffold was removed meanwhile
        dataSet = await scaffold.getDataSet(self._graphic.polyMesh)

        displayUuid = self._scaffold2displayControl[uuid]
        control = self._controls[displayUuid]

        control.displayItem.dataSet = dataSet

        await control.updateScaffoldInfo()

        self._view.refresh()

    async def _reportUpdated(self, uuid: UUID):
        signature = _pipelineSignature(self._graphic, self._controls)   # G-14: one pass per change
        if signature is None or signature != getattr(self, '_lastPipelineSignature', None):
            self._updateLookupTable(); self._view.refresh()    # RG-65: the legend first, the data may take long
            for control in list(self._controls.values()):
                await control.updateScaffoldInfo()
            self._updateLookupTable()
            self._lastPipelineSignature = signature

        self._view.refresh()

    def _selectedItemsChanged(self):
        ids = []
        for control in self._controls.values():
            control.setHighlighted(control.isSelected())
            if control.isSelected():
                ids.append(control.did())

        self._view.refresh()

    def _executeContextMenu(self, pos):
        controls: list[DisplayControl] = self._treeWidget.selectedItems()
        if len(controls) == 0:
            return

        self._selectedControls = controls

        self._showAction.setVisible(not all([control.visibility for control in controls]))
        self._hideAction.setVisible(not all([not control.visibility for control in controls]))

        self._colorAction.setEnabled(not all([control.colorMode == ColorMode.FIELD for control in controls]))

        self._solidColorAction.setChecked(all([control.colorMode == ColorMode.SOLID for control in controls]))
        self._fieldColorAction.setChecked(all([control.colorMode == ColorMode.FIELD for control in controls]))

        self._wireFrameDisplayAction.setChecked(all([control.displayMode == DisplayMode.WIREFRAME for control in controls]))
        self._surfaceDisplayAction.setChecked(all([control.displayMode == DisplayMode.SURFACE for control in controls]))
        self._surfaceEdgeDisplayAction.setChecked(all([control.displayMode == DisplayMode.SURFACE_EDGE for control in controls]))
        _p4dx.syncRepresentationActions(self, controls)  # P4 GFX-17

        self._cullFrontFaceAction.setVisible(not all([control.frontFaceCulling for control in controls]))
        self._revealFrontFaceAction.setVisible(not all([not control.frontFaceCulling for control in controls]))

        self._showVectorsAction.setVisible(not all([control.vectorsOn for control in controls]))
        self._hideVectorsAction.setVisible(not all([not control.vectorsOn for control in controls]))

        self._showStreamsAction.setVisible(not all([control.streamlinesOn for control in controls]))
        self._hideStreamsAction.setVisible(not all([not control.streamlinesOn for control in controls]))

        self._moreAction.setVisible(len(controls)==1)  # This, detailed setting, is configured one by one because this may have complex settings.

        single = len(controls) == 1
        self._pathlinesPanelAction.setVisible(single)
        self._filtersPanelAction.setVisible(single)
        self._vectorsPanelAction.setVisible(single)
        self._exportPathlinesAction.setVisible(single and controls[0].streamlinesOn)

        from foamflow.view.results.graphics import legends_on_view
        legends_on_view.withShareActions(self._menu, getattr(controls[0], '_graphic', None) or self._graphic).exec(pos)

    def _showContextMenu(self, pos):
        self._executeContextMenu(self._treeWidget.mapToGlobal(pos))

    def _showContextMenuOnRenderingView(self, pos):
        #  VTK ignores device pixel ratio and uses real pixel values only
        ratio = app.qApplication.primaryScreen().devicePixelRatio()
        x = pos.x() * ratio
        y = (self._view.height() - pos.y() - 1) * ratio
        actor = self._view.pickActor(x, y)
        if actor and _isOwnRow(self, actor):
            self._actorPicked(actor, False, True)
            self._executeContextMenu(self._view.mapToGlobal(pos))
        else:
            self._showSceneMenu(self._view.mapToGlobal(pos))

    def _showSceneMenu(self, globalPos):
        """Scene-level features (Results overhaul)."""
        menu = QMenu(self)
        if self._graphic is None:
            menu.addAction(self.tr('Fit'), self._view.fitCamera)
            menu.addAction(self.tr('Screenshot...'), self._takeScreenshot)
            from foamflow.view.results.graphics import viewport_interaction as _vpa; _vpa.extendSceneMenu(self, menu)  # P4 vpa
            menu.exec(globalPos)
            return
        from foamflow.view.results.graphics import time_playback
        time_playback.fillMenu(menu.addMenu(self.tr('Time / Animation')), self, self.tr)
        menu.addSeparator()
        from foamflow.view.results.workspace.graphic_custom import gateDataEntry; gateDataEntry(menu.addAction(self.tr('Particle tracks...'), self._openParticlesPanel), 'particleTracks')  # OLD-P3-D3
        gateDataEntry(menu.addAction(self.tr('Zone Surfaces...'), self._openZonesPanel), 'custom:zone')  # OLD-P3-D5
        menu.addAction(self.tr('Oil-flow (wall) pathlines...'), self._openOilFlowDialog)
        gateDataEntry(menu.addAction(self.tr('Load streamLine FO Output'), self._loadSetsVtk), 'custom:loadfo')  # OLD-P3-D4
        menu.addSeparator()
        vortexMenu = menu.addMenu(self.tr('Vortex Cores'))
        vortexMenu.addAction(self.tr('Q-criterion Iso-surface'), self._createQIso)
        vortexMenu.addAction(self.tr('λ2 Iso-surface'), self._createLambda2Iso)
        menu.addSeparator()
        viewsMenu = menu.addMenu(self.tr('Views'))
        for key in ('+x', '-x', '+y', '-y', '+z', '-z', 'iso'):
            viewsMenu.addAction(key.upper(),
                                lambda k=key: self._setStandardView(k))
        viewsMenu.addSeparator()
        viewsMenu.addAction(self.tr('Fit'), self._view.fitCamera)
        parallel = viewsMenu.addAction(self.tr('Parallel Projection'))
        parallel.setCheckable(True)
        parallel.setChecked(
            bool(self._view.renderer().GetActiveCamera().GetParallelProjection()))
        parallel.toggled.connect(self._setParallel)
        viewsMenu.addSeparator()
        viewsMenu.addAction(self.tr('Save View...'), self._saveNamedView)
        viewsMenu.addAction(self.tr('Restore View...'), self._restoreNamedView)
        bgMenu = menu.addMenu(self.tr('Background'))
        for label, preset in ((self.tr('Default'), 'default'),
                              (self.tr('White paper'), 'white-paper')):
            bgMenu.addAction(label, lambda pr=preset: scene_tools.setBackgroundStyle(self, pr))
        stamp = menu.addAction(self.tr('Case / Time Stamp'))
        stamp.setCheckable(True)
        from foamflow.base.graphic import props_xml as _p
        stamp.setChecked(_p.getBool(self._graphic.renderOptions, 'scene.stamp'))
        stamp.toggled.connect(self._toggleStamp)
        mouseMenu = menu.addMenu(self.tr('Mouse Mapping'))
        from foamflow.view.results.graphics import interactor_styles
        currentMousePreset = interactor_styles.currentPreset()
        fluent = mouseMenu.addAction(self.tr('Standard'))
        fluent.setCheckable(True)
        fluent.setChecked(currentMousePreset == interactor_styles.FLUENT)
        fluent.triggered.connect(lambda: self._setMouseMapping(interactor_styles.FLUENT))
        paraview = mouseMenu.addAction(self.tr('Left-drag modifiers'))
        paraview.setCheckable(True)
        paraview.setChecked(currentMousePreset == interactor_styles.PARAVIEW)
        paraview.triggered.connect(lambda: self._setMouseMapping(interactor_styles.PARAVIEW))
        menu.addAction(self.tr('Annotations...'), self._openAnnotationsDialog)
        menu.addAction(self.tr('Lights...'), self._openLightsDialog)
        menu.addAction(self.tr('Volume Rendering...'), self._openVolumeDialog)  # P4 GFX-25
        menu.addAction(self.tr('Import ParaView Colour Map (.json)...'), self._importColormap)
        logAction = menu.addAction(self.tr('Log-scale Colour Map'))
        logAction.setCheckable(True)
        logAction.setChecked(_p.getBool(self._graphic.renderOptions, 'colormap.log'))
        logAction.toggled.connect(self._toggleLogColormap)
        menu.addAction(self.tr('Mirror / Periodic Repeats...'), self._openRepeatsDialog)
        menu.addAction(self.tr('Viewports...'), self._openViewportsDialog)
        menu.addAction(self.tr('Publication Preset'), self._applyPublicationPreset)
        menu.addAction(self.tr('Generate Mesh-Quality Fields'), self._generateMeshQualityFields)
        from foamflow.view.results.graphics import viewport_interaction as _vpa; _vpa.extendSceneMenu(self, menu)  # P4 vpa
        menu.addSeparator()
        menu.addAction(self.tr('Screenshot...'), self._takeScreenshot)
        menu.exec(globalPos)

    # ---- scene tool slots (R3/R4/R5) --------------------------------- #
    def _openTimeToolbar(self):
        if self._graphic is None:
            return
        controller = self.timeController()
        if controller is None:
            return
        if getattr(self, '_timeToolbar', None) is None:
            self._timeToolbar = TimeToolbar(self, self._graphic, self._sceneManager,
                                            self._view.refresh,
                                            self._videoController,
                                            applyTime=self._applyGlobalGraphicTime,
                                            controller=controller)
            self._timeToolbar.useAsTools()        # RG-88: no window; the time bar's menu uses it
        else:
            self._timeToolbar.setController(controller)   # no-op when current
        self._timeToolbar.syncRecordingState()

    # Public entry points used by the Results workspace (Fluent rework,
    # increment 4): the workspace embeds this view and drives Scene / Animations
    # through these wrappers rather than the right-click menu.
    def openTimeToolbar(self):
        self._openTimeToolbar()

    async def _applyGlobalGraphicTime(self, timeValue) -> str:
        """Apply one time context to every displayed data-backed layer.

        W2-E (GFX-017/A-04): the stored time is the case's DIRECTORY NAME
        resolved through the W1-B ResultsContext, not ``str(float)``.
        W2-E (GFX-013/B-05): scene items (particles, and any oil-flow item
        that implements ``updateTime``) follow the same time.  Returns the
        applied directory name so the time toolbar does not update the
        scene a second time.
        """
        applied = _resolveTimeDirName(timeValue)
        active, request = self._graphic, _beginTimeRequest(self)   # AH RV P1-13
        graphics = []
        if self._graphic is not None:
            graphics.append(self._graphic)
        graphics.extend(self._overlayGraphics.values())
        seen = set()
        for graphic in graphics:
            if graphic.uuid in seen:
                continue
            seen.add(graphic.uuid)
            previous, graphic.time = graphic.time, applied
            await _readGraphicAtTime(graphic, previous)
            if _timeRequestIsStale(self, active, request):
                return applied   # a rebind or a newer request owns the scene

        # Overlay Graphics deliberately do not subscribe to the active
        # Graphic's instanceUpdated signal. Refresh all controls once after
        # their shared cached timestep has been attached.
        for control in tuple(self._controls.values()):
            await control.updateScaffoldInfo()
        if _timeRequestIsStale(self, active, request):
            return applied
        for graphic in graphics:
            lookupTable = self._graphicLookupTables.get(graphic.uuid)
            if lookupTable is None:
                continue
            actor = (self._colormap.GetScalarBarActor()
                     if graphic is self._graphic
                     else self._overlayScalarBars.get(graphic.uuid))
            self._updateLookupTable(graphic, lookupTable, actor)

        sceneManager = getattr(self, '_sceneManager', None)
        if sceneManager is not None and hasattr(sceneManager, 'updateTime'):
            sceneManager.updateTime(float(timeValue))
            await self._refreshOilFlowNow()   # W2-H item 1: oil flow is a scene item
            await _retimeOverlayParts(self)
        return applied

    def openSceneMenu(self, globalPos=None):
        if globalPos is None:
            from PySide6.QtGui import QCursor
            globalPos = QCursor.pos()
        self._showSceneMenu(globalPos)

    def _firstControlForGraphic(self, graphicUuid: UUID):
        for control in self._controls.values():
            if getattr(control, 'graphicUuid', None) == graphicUuid:
                return control
        return None

    def openVectorOptionsForGraphic(self, graphicUuid: UUID) -> bool:
        control = self._firstControlForGraphic(graphicUuid)
        if control is None:
            return False
        self._selectedControls = [control]
        self._openVectorsPanel()
        return True

    def openPathlineOptionsForGraphic(self, graphicUuid: UUID) -> bool:
        control = self._firstControlForGraphic(graphicUuid)
        if control is None:
            return False
        self._selectedControls = [control]
        self._openPathlinesPanel()
        return True

    def openParticleOptionsForGraphic(self, graphicUuid: UUID) -> bool:
        if graphicUuid != getattr(self._graphic, 'uuid', None):
            return False
        self._openParticlesPanel()
        return True

    # -- WP-37: select / probe tools (TB-RIGHT) ---------------------------
    def pickToolController(self):
        """The PickToolController of this canvas, built on first use."""
        controller = getattr(self, '_pickTools', None)
        if controller is None:
            from PySide6.QtGui import QKeySequence, QShortcut
            from foamflow.view.results.graphics.interactor_styles import PickToolController
            controller = PickToolController(self._view, rulerButton=self._ui.ruler,
                                            readoutParent=self._view, parent=self)
            controller.modeChanged.connect(self.pickModeChanged)
            controller.modeChanged.connect(self._syncPickEscape)
            controller.readoutChanged.connect(self.probeReadoutChanged)
            self._pickEscape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self._view)
            self._pickEscape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self._pickEscape.setEnabled(False)
            self._pickEscape.activated.connect(controller.exitMode)
            self._pickTools = controller
        return controller

    def _syncPickEscape(self, mode):
        self._pickEscape.setEnabled(mode is not None)

    def setPickMode(self, mode) -> None:
        """'select', 'probe' or None. Turning either on switches the ruler off."""
        self.pickToolController().setMode(mode)
        self._view.refresh()

    def pickMode(self):
        controller = getattr(self, '_pickTools', None)
        return None if controller is None else controller.mode()

    def serializeCamera(self) -> dict:
        return self._sceneManager.serializeCamera()

    def restoreCamera(self, data: dict):
        self._sceneManager.restoreCamera(data)
        self._view.refresh()

    @qasync.asyncSlot()
    async def _createQIso(self):
        from PySide6.QtWidgets import QMessageBox
        from foamflow.services.results.vortex_fields import Lambda2Error
        try:
            await scene_tools.createVortexIsoSurface(self, self._graphic, 'Q')
        except Lambda2Error as exc:   # RV-X5-1: Q <= 0 everywhere has no surface; say so
            QMessageBox.warning(self, self.tr('Vortex preset'), str(exc))

    @qasync.asyncSlot()
    async def _createLambda2Iso(self):
        from PySide6.QtWidgets import QMessageBox
        from foamflow.services.results.vortex_fields import Lambda2Error
        try:
            await scene_tools.createVortexIsoSurface(self, self._graphic, 'lambda2')
        except Lambda2Error as exc:   # W4-GFX-D9: refuse visibly, never draw nothing
            QMessageBox.warning(self, self.tr('Vortex preset'), str(exc))

    @qasync.asyncSlot()
    async def _generateMeshQualityFields(self):
        """R3-T9 / W4-GFX-D10: nonOrthoAngle, skewness and aspectRatio at the
        graphic's time (v13 ``checkMesh -allGeometry`` + ``mesh_quality_fields``;
        v13 checkMesh has no -writeFields), then refresh the reader."""
        from PySide6.QtWidgets import QMessageBox
        # S6A S6-3: mesh_quality_fields.generate (at result_files.case_root()) and
        # ResultsService.fields_written run inside results.graphic_edit.quality_fields_write;
        # a failure reaches the box below as the service's own exception
        progressDialog = ProgressDialog(self, self.tr('Mesh Quality'), openDelay=500)
        progressDialog.setLabelText(self.tr('Running checkMesh -allGeometry ...'))
        progressDialog.open()
        try:
            # W1-B: new fields in an existing time -> TIMES invalidation of it (inside the
            # operation, as before: checkMesh, the fields, then fields_written)
            await _gfx.quality_fields_write(self._graphic.time,
                                            ('nonOrthoAngle', 'skewness', 'aspectRatio'))
            #
            await self._graphic.updatePolyMesh()
            self._view.refresh()
        except Exception as exc:
            QMessageBox.warning(self, self.tr('Mesh Quality'),
                                self.tr('Mesh-quality field generation failed: {}').format(exc))
        finally:
            progressDialog.close()

    def _setStandardView(self, key):
        self._sceneManager.setStandardView(key)
        self._view.refresh()

    def _setParallel(self, on):
        self._sceneManager.setParallelProjection(on)
        self._graphic.renderOptions['views.parallel'] = 'true' if on else 'false'
        _gfx.save(self._graphic)
        self._view.refresh()

    def _saveNamedView(self):
        scene_tools.saveNamedView(self, self._graphic, self._sceneManager)

    def _restoreNamedView(self):
        scene_tools.restoreNamedView(self, self._graphic, self._sceneManager,
                                     self._view.refresh)

    def _setBackground(self, preset):
        self._sceneManager.applyBackgroundPreset(preset)
        self._graphic.renderOptions['scene.background'] = preset
        _gfx.save(self._graphic)
        self._view.refresh()

    def _openRepeatsDialog(self):
        dialog = scene_tools.RepeatsDialog(self, self._graphic, self._sceneManager)
        if dialog.exec() == scene_tools.RepeatsDialog.DialogCode.Accepted:
            dialog.applyRepeats()
            self._view.refresh()

    def _openViewportsDialog(self):
        import json
        dialog = scene_tools.ViewportsDialog(
            self, self._graphic, self._controls.values())
        if dialog.exec() != scene_tools.ViewportsDialog.DialogCode.Accepted:
            return
        layout, linked, matrix = dialog.state()
        self.applyViewportState(layout, linked, matrix)

    def applyViewportState(self, layout, linked, matrix):
        """Store and apply a viewport split; the dialog and the WP-39 split
        menu both commit through here."""
        import json
        self._graphic.renderOptions['viewports.layout'] = layout
        self._graphic.renderOptions['viewports.linked'] = 'true' if linked else 'false'
        self._graphic.renderOptions['viewports.matrix'] = json.dumps(matrix)
        _gfx.save(self._graphic)
        self._applyViewportOptions()
        self._view.refresh()

    def _openAnnotationsDialog(self):
        scene_tools.editAnnotations(self, self._graphic, self._sceneManager,
                                    self._view.refresh)

    def _applyViewportOptions(self):
        import json
        from foamflow.base.graphic import props_xml as propsutil
        layout = self._graphic.renderOptions.get('viewports.layout', '1')
        linked = propsutil.getBool(self._graphic.renderOptions,
                                   'viewports.linked', True)
        self._sceneManager.setLayout(layout, linked)
        try:
            matrix = json.loads(
                self._graphic.renderOptions.get('viewports.matrix', '{}'))
        except ValueError:
            matrix = {}
        self._syncViewports(matrix)

    def _syncViewports(self, matrix=None):
        import json
        if matrix is None:
            try:
                matrix = json.loads(
                    self._graphic.renderOptions.get('viewports.matrix', '{}'))
            except ValueError:
                matrix = {}
        actorMap = {
            str(control.displayItem.scaffoldUuid): control.actors()
            for control in self._controls.values()
        }
        self._sceneManager.syncViewportActors(actorMap, matrix)

    def _openZonesPanel(self):
        from foamflow.view.results.graphics.zones_panel import ZonesPanel
        dialog = ZonesPanel(self, self._graphic, self._sceneManager)
        dialog.exec()
        self._view.refresh()

    def _openOilFlowDialog(self):
        from foamflow.view.results.graphics.oil_flow_dialog import OilFlowDialog
        dialog = OilFlowDialog(self, self._graphic, self._sceneManager)
        dialog.open()

    def _applyPublicationPreset(self):
        """RG-114: white paper, no cell edges, the legends beside the model; the parts are in
        publication_preset.

        One click changed the background, every cell edge (black lines on a fine
        mesh hide the colours) and the legend place, and nothing gave them back:
        the look before is kept, and `_undoPublicationPreset` restores it.
        """
        from foamflow.view.results.graphics import publication_preset
        publication_preset.apply(self)

    def _undoPublicationPreset(self) -> bool:
        """Back to the look before the preset, in one step."""
        from foamflow.view.results.graphics import publication_preset
        return publication_preset.undo(self)

    def _toggleStamp(self, on):
        """R5-T2: case + time auto-stamp; updated by the time toolbar."""
        self._graphic.renderOptions['scene.stamp'] = 'true' if on else 'false'
        _gfx.save(self._graphic)
        self._updateStamp()
        self._view.refresh()

    def _setMouseMapping(self, preset):
        from foamflow.view.results.graphics import interactor_styles
        interactor_styles.savePreset(preset)
        interactor_styles.applyPreset(self._view, preset)
        self._view.refresh()

    def _updateStamp(self):  # WP-G parts + corner (scene_tools); 8 lines, line 1046 is cited
        from foamflow.view.results.graphics import scene_tools as st
        props = self._graphic.renderOptions
        if not st.P.getBool(props, 'scene.stamp'):
            return self._sceneManager.setTimeStamp(None)
        self._sceneManager.setTimeStamp(st.stampText(self._graphic, st._caseName(), st.P.getBool(props, 'scene.stamp.case', True), st.P.getBool(props, 'scene.stamp.time', True)))  # noqa: E501
        stamp, corner = getattr(self._sceneManager, '_timeStamp', None), props.get('scene.stamp.corner')
        if stamp is not None: st.placeInCorner(stamp, corner if corner in st.CORNER_KEYS else 'bottom-left', 0)  # noqa: E701

    def _toggleLogColormap(self, on):
        self._graphic.renderOptions['colormap.log'] = 'true' if on else 'false'
        _gfx.save(self._graphic)
        self._updateLookupTable()
        self._view.refresh()

    def _openLightsDialog(self):
        """Lights dialog (P4 GFX-17/18 scene lights); defined here, not rebound at the module tail."""
        from foamflow.view.results.graphics.lights_dialog import openLightsDialog
        openLightsDialog(self)

    def _applyLights(self):
        from foamflow.base.graphic import props_xml as propsutil
        from foamflow.base.render.scene_lighting import mainLight
        renderer = self._view.renderer()
        light = mainLight(renderer)          # created when the renderer has none yet
        if light is not None:
            light.SetIntensity(propsutil.getFloat(
                self._graphic.renderOptions, 'lights.headlight', 1.0))
        renderer.SetAmbient(*([propsutil.getFloat(
            self._graphic.renderOptions, 'lights.ambient', 0.0)] * 3))

    def _importColormap(self):
        """R5-T1 (partial): import a ParaView .json colormap preset and
        apply it to the lookup table; persisted in renderOptions."""
        import json
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        fileName, _ = QFileDialog.getOpenFileName(
            self, self.tr('Import Colour Map'), '', 'ParaView colour map (*.json)')
        if not fileName:
            return
        try:
            # S6A S6-3: the reading rule is results_graphics.rules.read_colormap_preset
            # (results.graphic_edit.colormap_import reads the same way)
            rgbPoints, presetName = _gfxRules.read_colormap_preset(fileName)
            preset = {'Name': presetName}
        except Exception as exc:
            QMessageBox.warning(self, self.tr('Import Colour Map'),
                                self.tr('Could not read preset: {}').format(exc))
            return
        self._graphic.renderOptions['colormap.imported'] = json.dumps(rgbPoints)
        self._graphic.renderOptions['colormap.importedName'] = str(preset.get('Name', ''))
        _gfx.save(self._graphic)
        self._updateLookupTable()
        self._view.refresh()

    def _applyImportedColormap(self, graphic=None, lookupTable=None):
        import json
        graphic = graphic or self._graphic
        lookupTable = lookupTable or self._lookupTable
        raw = graphic.renderOptions.get('colormap.imported')
        if not raw:
            return False
        try:
            pts = json.loads(raw)
        except ValueError:
            return False
        # RGBPoints = flat [x, r, g, b, ...]; resample to table size
        xs = pts[0::4]
        rs = pts[1::4]
        gs = pts[2::4]
        bs = pts[3::4]
        if not xs:
            return False
        n = lookupTable.GetNumberOfTableValues()
        lo, hi = xs[0], xs[-1]
        span = (hi - lo) or 1.0

        def interp(vals, x):
            for i in range(1, len(xs)):
                if x <= xs[i]:
                    t = (x - xs[i - 1]) / ((xs[i] - xs[i - 1]) or 1.0)
                    return vals[i - 1] + t * (vals[i] - vals[i - 1])
            return vals[-1]

        for i in range(n):
            x = lo + span * i / max(1, n - 1)
            lookupTable.SetTableValue(
                i, interp(rs, x), interp(gs, x), interp(bs, x))
        return True

    def _takeScreenshot(self):
        scene_tools.takeScreenshot(self, self._view.renderer().GetRenderWindow(),
                                   self._sceneManager, self._view.refresh)

    def _openParticlesPanel(self):
        panel = ParticlesPanel(self, self._graphic, self._sceneManager)
        panel.exec()
        self._view.refresh()

    def _loadSetsVtk(self, quiet=False):
        """R2-T7: render streamLine function-object output from
        postProcessing/sets/<name>/<time>/*.vtk as a pathlines item.
        W2-E B-22: ``quiet`` (restore) logs instead of opening a modal."""
        from PySide6.QtWidgets import QMessageBox
        from foamflow.base.render.sources import SetsVtkSource
        from foamflow.view.results.graphics import graphic_eye
        from foamflow.services.results import result_files
        pp = result_files.post_processing_root()   # W3-B / D-28
        setsDirs = SetsVtkSource.discover(pp)
        if not setsDirs and quiet:
            logger.warning('setsVtk restore: no postProcessing/sets VTK output')
            return
        if not setsDirs:
            QMessageBox.information(self, self.tr('streamLine Output'),
                                    self.tr('No postProcessing/sets VTK output found.'))
            return
        if quiet:      # W4-GFX-G1: restore only the directory the graphic chose
            from foamflow.view.results.workspace.graphic_custom import chosenSetsDirs
            setsDirs = chosenSetsDirs(setsDirs, self._graphic.renderOptions)
            if not setsDirs:
                logger.warning('setsVtk restore: the chosen streamLine output is gone')
                return
        for setsDir in setsDirs:
            key = f'setsVtk:{setsDir.name}'
            item = SetsVtkSource(setsDir, name=key)
            self._sceneManager.addItem(key, item)
            item.setColorField(getSolverFieldName(self._graphic.field), self._lookupTable)
            graphic_eye.takeSceneRange(self._graphic, item)
        self._graphic.renderOptions['setsVtk.enabled'] = 'true'
        graphic_eye.syncScene(self._graphic, self._sceneManager)
        self._updateLookupTable()
        if not quiet:  # the "load all" menu action draws every directory
            self._graphic.renderOptions.pop('setsVtk.dirs', None)
        _gfx.save(self._graphic)
        self._view.refresh()

    def restoreSceneItems(self):
        """Restore typed scene items from renderOptions on project load
        (R2-T14 persistence)."""
        from foamflow.base.graphic import props_xml as propsutil
        from foamflow.services.results import result_files
        from foamflow.base.graphic import props_xml as propsutil0
        try:
            self._updateStamp()
            self._applyLights()
            bg = self._graphic.renderOptions.get('scene.background')
            if bg or getattr(self._view.renderer(), '_ffBackground', None):      # the last graphic's own is not kept
                self._sceneManager.applyBackgroundPreset(bg or 'default')
            if propsutil0.getBool(self._graphic.renderOptions, 'views.parallel'):
                self._sceneManager.setParallelProjection(True)
            if self._graphic.renderOptions.get('viewports.layout'):
                self._applyViewportOptions()
            from foamflow.view.results.graphics.scene_tools import applyRepeatOptions
            if self._graphic.renderOptions.get('repeats.mirror') \
                    or self._graphic.renderOptions.get('repeats.count'):
                applyRepeatOptions(self._graphic, self._sceneManager)
            scene_tools.applyAnnotations(self._graphic, self._sceneManager)
            from foamflow.view.results.graphics import viewport_interaction as _vpa; _vpa.restoreOptions(self)  # P4 vpa
            from foamflow.view.results.graphics.zones_panel import applyZoneOptions
            if self._graphic.renderOptions.get('zones.visible'):
                applyZoneOptions(self._graphic, self._sceneManager)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('scene option restore failed')
        try:
            if seedParticleDefaults(self._graphic, result_files.case_root()):   # G-05
                applyParticleOptions(self._graphic, self._sceneManager, result_files.case_root())
            if propsutil.getBool(self._graphic.renderOptions, 'setsVtk.enabled'):
                self._loadSetsVtk(quiet=True)
        except Exception:   # never block view construction on restore
            import logging
            logging.getLogger(__name__).exception('scene item restore failed')
        _restoreOilFlowSeam(self._graphic, self._sceneManager)

    @qasync.asyncSlot()
    async def _showActors(self):
        for control in self._selectedControls:
            await control.setActorVisible(True)

        self._view.refresh()

    @qasync.asyncSlot()
    async def _hideActors(self):
        for control in self._selectedControls:
            await control.setActorVisible(False)

        self._view.refresh()

    @qasync.asyncSlot()
    async def _displayWireframe(self):
        for control in self._selectedControls:
            await control.setDisplayMode(DisplayMode.WIREFRAME)

        self._view.refresh()

    @qasync.asyncSlot()
    async def _displaySurface(self):
        for control in self._selectedControls:
            await control.setDisplayMode(DisplayMode.SURFACE)

        self._view.refresh()

    @qasync.asyncSlot()
    async def _displayWireSurfaceWithEdges(self):
        for control in self._selectedControls:
            await control.setDisplayMode(DisplayMode.SURFACE_EDGE)

        self._view.refresh()

    @qasync.asyncSlot()
    async def _cullFrontFace(self):
        for control in self._selectedControls:
            await control.cullFrontFace()

        self._view.refresh()

    @qasync.asyncSlot()
    async def _revealFrontFace(self):
        for control in self._selectedControls:
            await control.revealFrontFace()

        self._view.refresh()

    @qasync.asyncSlot()
    async def _opacityChanged(self):
        opacity = self._opacityDialog.opacity()
        for control in self._selectedControls:
            await control.setOpacity(opacity)
        self._view.refresh()   # W2-E A-15

    @qasync.asyncSlot()
    async def _colorChanged(self):
        color = self._colorDialog.selectedColor()
        for control in self._selectedControls:
            await control.setActorColor(color)
        self._view.refresh()   # W2-E A-15

    @qasync.asyncSlot()
    async def _solidColorMode(self):
        self._colorAction.setEnabled(True)
        for control in self._selectedControls:
            await control.setColorMode(ColorMode.SOLID)

        self._view.refresh()

    @qasync.asyncSlot()
    async def _fieldColorMode(self):
        self._colorAction.setEnabled(False)
        for control in self._selectedControls:
            await control.setColorMode(ColorMode.FIELD)

        self._view.refresh()

    def _actorPicked(self, actor: vtkActor, ctrlKeyPressed=False, forContextMenu=False):
        if not ctrlKeyPressed and not forContextMenu:
            self._treeWidget.clearSelection()

        if actor:
            try:
                control = self._controls[UUID(actor.GetObjectName())]
            except (ValueError, KeyError, TypeError):
                # Base mesh, preview and annotation actors are not display rows.
                return
            if not control.isSelected() and forContextMenu:
                self._treeWidget.clearSelection()

            if ctrlKeyPressed:
                control.setSelected(not control.isSelected())
            else:
                control.setSelected(True)

    def _actorSourceUpdated(self, id_):
        pass

    @qasync.asyncSlot()
    async def _showVectors(self):
        progressDialog = ProgressDialog(self, self.tr('Vectors'), openDelay=500)
        progressDialog.setLabelText(self.tr('Setting up Vectors...'))
        progressDialog.open()

        for control in self._selectedControls:
                await control.showVectors()

        self._syncViewports()
        self._view.refresh()
        progressDialog.close()

    @qasync.asyncSlot()
    async def _hideVectors(self):
        for control in self._selectedControls:
            await control.hideVectors()

        self._syncViewports()
        self._view.refresh()

    @qasync.asyncSlot()
    async def _showStreams(self):
        progressDialog = ProgressDialog(self, self.tr('Streamlines'), openDelay=500)
        progressDialog.setLabelText(self.tr('Setting up Streamlines...'))
        progressDialog.open()

        for control in self._selectedControls:
            await control.showStreamlines()

        self._syncViewports()
        self._view.refresh()

        progressDialog.close()

    @qasync.asyncSlot()
    async def _hideStreams(self):
        for control in self._selectedControls:
            await control.hideStreamlines()

        self._syncViewports()
        self._view.refresh()

    def _createDisplayControl(self, displayItem: DisplayItem,
                              graphic: Graphic | None = None) -> UUID:
        did = uuid4()
        graphic = graphic or self._graphic
        lookupTable = self._graphicLookupTables.get(
            graphic.uuid, self._lookupTable)

        control = DisplayControl(
            self._treeWidget, did, graphic, displayItem,
            graphic.internalMesh, graphic.field, graphic.useNodeValues,
            lookupTable, self._view,
            layerRegistry=getattr(self, '_canonicalLayerRegistry', None),
            layerOwner=f'graphic:{graphic.uuid}:display:{did}')

        self._controls[did] = control
        control._onLegendChanged = self._restackScalarBars    # R5-GFX-05

        control.setupColorWidget(self._treeWidget)

        return did

    def clearOverlays(self):
        for controlUids in list(self._overlayGraphicControls.values()):
            for did in list(controlUids):
                self.removeDisplayControl(did)
        self._overlayGraphicControls.clear()
        self._clearOverlayLegends()
        self._view.refresh()

    def addOverlayGraphic(self, graphic: Graphic) -> bool:
        uid = getattr(graphic, 'uuid', None)
        if uid is None:
            return False
        if uid == self._graphic.uuid:
            return True

        if uid in self._overlayGraphicControls:
            for did in list(self._overlayGraphicControls.pop(uid)):
                self.removeDisplayControl(did)
            self._removeOverlayLegend(uid)

        try:
            graphic.rangeMin, graphic.rangeMax = graphic.getValueRange(
                graphic.useNodeValues, graphic.relevantScaffoldsOnly)
            lookupTable = vtkLookupTable()
            scalarBar = vtkScalarBarActor()
            scalarBar.SetLookupTable(lookupTable)
            scalarBar.UnconstrainedFontSizeOn(); _legendFonts(scalarBar)
            self._graphicLookupTables[uid] = lookupTable
            self._overlayGraphics[uid] = graphic
            self._overlayScalarBars[uid] = scalarBar
            self._graphicLegendVisible[uid] = True; self.__dict__.get('_sceneHidden', set()).discard(uid)
            self._view.renderer().AddActor2D(scalarBar)
            self._updateLookupTable(graphic, lookupTable, scalarBar)
            controls = []
            for scaffoldUuid in graphic.getScaffolds():
                item = graphic.getDisplayItem(scaffoldUuid)
                controls.append(self._createDisplayControl(item, graphic))
            self._overlayGraphicControls[uid] = controls
            _connectOverlaySignals(self, graphic)   # W2-E A-16
            _drawOverlayParts(self, graphic); _followShownTime(self, graphic); self.__dict__['_legendFront'] = uid
            self._restackScalarBars()
            self._view.refresh()
            return True
        except Exception:
            for did in self._overlayGraphicControls.pop(uid, []):
                self.removeDisplayControl(did)
            self._removeOverlayLegend(uid)
            raise

    def applyGraphicDisplayProperties(self, graphicUuid: UUID, *, visible=True,
                                      opacity=1.0) -> bool:
        from foamflow.view.results.graphics import graphic_eye
        matched = False
        for control in self._controls.values():
            if getattr(control, 'graphicUuid', None) == graphicUuid:
                control.applySceneDisplay(visible=visible, opacity=opacity)
                graphic = getattr(control, '_graphic', None)
                matched = True
        parts = _viewGraphic(self, graphicUuid)
        if parts is not None and (graphic_eye.hasSceneParts(parts) or graphic_eye.hasParticles(parts)):
            from foamflow.view.results.graphics import overlay_parts
            scene = self._sceneManager if parts is self._graphic else overlay_parts.layer(self, graphicUuid)
            graphic_eye.syncScene(parts, scene, visible)
            if not matched:
                graphic, matched = parts, True
        if matched:
            self._graphicLegendVisible[graphicUuid] = bool(visible)
            hidden = self.__dict__.setdefault('_sceneHidden', set())
            (hidden.discard if visible else hidden.add)(graphicUuid)
            _rescaleGroup(self, graphic)
            if visible and graphic is not None:
                applyLegendVisibility(self, graphic)
            if visible and graphic is not None and graphic_eye.isShown(graphic):
                self._drawMissingParts(graphicUuid)
            self._restackScalarBars()
            self._view.refresh()
        return matched

    def _removeOverlayLegend(self, uid: UUID) -> None:
        _disconnectOverlaySignals(self, uid); _clearOverlayParts(self, uid)   # W2-E A-16
        actor = self._overlayScalarBars.pop(uid, None)
        if actor is not None:
            try:
                self._view.renderer().RemoveActor2D(actor)
            except Exception:
                logger.debug('Overlay scalar bar already detached',
                             exc_info=True)
        self._overlayGraphics.pop(uid, None)
        self._graphicLookupTables.pop(uid, None)
        self._graphicLegendVisible.pop(uid, None)

    def _clearOverlayLegends(self) -> None:
        for uid in tuple(self._overlayScalarBars):
            self._removeOverlayLegend(uid)

    def setLegendsVisible(self, visible: bool) -> None:
        """Viewport-toolbar global legend toggle."""
        self._legendsVisible = bool(visible)
        self._restackScalarBars()
        self._view.refresh()

    def _restackScalarBars(self) -> None:
        """Lay out every visible per-object legend without overlap.

        GH RT T4: a primary legend with a stored placement (orientation,
        position) keeps it and the others stack around it; the automatic ones
        stack inside CLEAR (the canvas not under a floating sheet)."""
        from foamflow.view.results.graphics import legends_on_view
        legends_on_view.restack(self)

    def _legendBars(self):
        """(vtkScalarBarActor, renderOptions) for every legend on this canvas."""
        out = []
        colormap = getattr(self, '_colormap', None)
        if colormap is not None and self._graphic is not None:
            out.append((colormap.GetScalarBarActor(), self._graphic.renderOptions))
        overlays = getattr(self, '_overlayGraphics', {})
        for uid, actor in getattr(self, '_overlayScalarBars', {}).items():
            graphic = overlays.get(uid)
            out.append((actor, getattr(graphic, 'renderOptions', None) or {}))
        for control in getattr(self, '_controls', {}).values():
            for bar in (getattr(control, '_vectorLegend', None), getattr(control, '_streamLegend', None)):
                if bar is not None:
                    graphic = getattr(control, '_graphic', None)
                    out.append((bar, getattr(graphic, 'renderOptions', None) or {}))
        return out + [(bar, {}) for _key, bar in _particleBarEntries(self)]   # FF-0751

    def _applyLegendTextColour(self, *_args) -> None:
        """GH RT T4: before each render, legend text without a colour of its
        own (Colour > Legend > Text colour) takes the theme text colour that
        reads on the background behind it (light or dark theme, or a BG
        preset).  A few property sets per legend; nothing scales with the mesh."""
        try:
            from foamflow.base.render.colormap_options import TEXT_COLOR; _restackOnNewParticleBars(self)   # FF-0751
            colour = legend_layout.textColourFor(self._view.renderer().GetBackground())
            if colour is None:
                return
            for actor, options in self._legendBars():
                if TEXT_COLOR in options:
                    continue
                for prop in (actor.GetTitleTextProperty(), actor.GetLabelTextProperty()):
                    if tuple(prop.GetColor()) != colour:
                        prop.SetColor(*colour)
        except Exception:   # noqa: BLE001 - a legend colour never stops a render
            logger.debug('legend text colour not applied', exc_info=True)

    def removeDisplayControl(self, did: UUID):
        if did not in self._controls:
            return

        for i in range(self._treeWidget.topLevelItemCount()):
            control: DisplayControl = self._treeWidget.topLevelItem(i)
            if control.did() != did:
                continue

            self._treeWidget.takeTopLevelItem(i)

            control.close()

            del self._controls[did]
            del control

            break

    async def _displayItemAdded(self, scaffoldUuid: UUID):
        item = self._graphic.getDisplayItem(scaffoldUuid)
        controlUuid = self._createDisplayControl(item)

        self._scaffold2displayControl[item.scaffoldUuid] = controlUuid

        self._syncViewports()
        self._view.refresh()

    async def _displayItemRemoving(self, scaffoldUuid: UUID):
        item = self._graphic.getDisplayItem(scaffoldUuid)
        controlUuid = self._scaffold2displayControl[item.scaffoldUuid]
        self.removeDisplayControl(controlUuid)

        del self._scaffold2displayControl[item.scaffoldUuid]

        self._syncViewports()
        self._view.refresh()

    def _setUpContextMenu(self, menu: QMenu):
        self._opacityDialog = OpacityDialog(self)
        self._colorDialog = PaletteChooser(self, title=self.tr('Colour'))
        self._displayItemDialog = DisplayItemDialog(self)

        self._showAction: QAction = menu.addAction(self.tr('Show'), self._showActors)
        self._hideAction: QAction = menu.addAction(self.tr('Hide'), self._hideActors)

        self._opacityAction: QAction = menu.addAction(self.tr('Opacity'), self._openOpacityDialog)

        self._colorAction: QAction = menu.addAction(self.tr('Colour'), self._openColorDialog)

        self._colorModeMenu: QMenu = menu.addMenu(self.tr('Colour Mode'))

        self._solidColorAction: QAction = self._colorModeMenu.addAction(self.tr('Solid'), self._solidColorMode)
        self._solidColorAction.setCheckable(True)

        self._fieldColorAction: QAction = self._colorModeMenu.addAction(self.tr('Field'), self._fieldColorMode)
        self._fieldColorAction.setCheckable(True)

        self._displayModeMenu: QMenu = menu.addMenu(self.tr('Display Mode'))

        self._wireFrameDisplayAction: QAction = self._displayModeMenu.addAction(self.tr('Wireframe'), self._displayWireframe)
        self._wireFrameDisplayAction.setCheckable(True)

        self._surfaceDisplayAction: QAction = self._displayModeMenu.addAction(self.tr('Surface'), self._displaySurface)
        self._surfaceDisplayAction.setCheckable(True)

        self._surfaceEdgeDisplayAction: QAction = self._displayModeMenu.addAction(self.tr('Surface with Edges'), self._displayWireSurfaceWithEdges)
        self._surfaceEdgeDisplayAction.setCheckable(True)
        # P4 GFX-17: points and outline-only representations
        self._pointsDisplayAction: QAction = self._displayModeMenu.addAction(self.tr('Points'), self._displayPoints)
        self._pointsDisplayAction.setCheckable(True)
        self._outlineDisplayAction: QAction = self._displayModeMenu.addAction(self.tr('Outline'), self._displayOutline)
        self._outlineDisplayAction.setCheckable(True)

        self._cullFrontFaceAction: QAction = menu.addAction(self.tr('Cull Front-face'), self._cullFrontFace)
        self._revealFrontFaceAction: QAction = menu.addAction(self.tr('Reveal Front-face'), self._revealFrontFace)

        menu.addSeparator()

        self._showVectorsAction: QAction = menu.addAction(self.tr('Show Vectors'), self._showVectors)
        self._hideVectorsAction: QAction = menu.addAction(self.tr('Hide Vectors'), self._hideVectors)

        menu.addSeparator()

        self._showStreamsAction: QAction = menu.addAction(self.tr('Show Streamlines'), self._showStreams)
        self._hideStreamsAction: QAction = menu.addAction(self.tr('Hide Streamlines'), self._hideStreams)

        menu.addSeparator()

        # Results overhaul (R2-T14 / R3-T4): Fluent-style option panels
        self._pathlinesPanelAction: QAction = menu.addAction(
            self.tr('Streamline options...'), self._openPathlinesPanel)
        self._vectorsPanelAction: QAction = menu.addAction(
            self.tr('Vector options...'), self._openVectorsPanel)
        self._filtersPanelAction: QAction = menu.addAction(
            self.tr('Filters && Contours...'), self._openFiltersPanel)
        self._exportPathlinesAction: QAction = menu.addAction(
            self.tr('Export Pathlines...'), self._exportPathlines)

        menu.addSeparator()

        self._moreAction: QAction = menu.addAction(self.tr('More...'), self._openDisplayItemDialog)

    def _openOpacityDialog(self):
        if all([control.opacity == self._selectedControls[0].opacity for control in self._selectedControls]):
            opacity = self._selectedControls[0].opacity
        else:
            opacity = 0.9

        self._opacityDialog.setOpacity(opacity)
        self._opacityDialog.open()

    def _openColorDialog(self):
        if all([control.color == self._selectedControls[0].color for control in self._selectedControls]):
            color = self._selectedControls[0].color
        else:
            color = Qt.GlobalColor.white

        self._colorDialog.setCurrentColor(color)
        self._colorDialog.open()

    @qasync.asyncSlot()
    async def _openPathlinesPanel(self):
        control = self._selectedControls[0]
        panel = PathlinesPanel(self, control.displayItem, graphic=self._graphic)
        if panel.exec() == PathlinesPanel.DialogCode.Accepted:
            panel.applyToItem()
            await _gfx.item_apply(control.displayItem)
            if control.streamlinesOn:
                await control.showStreamlines()
            self._syncViewports()
            self._view.refresh()

    @qasync.asyncSlot()
    async def _openFiltersPanel(self):
        from vtkmodules.util.numpy_support import vtk_to_numpy
        control = self._selectedControls[0]
        item = control.displayItem
        fieldArray = None
        try:
            ds = item.dataSet
            if ds is not None:
                # W2-E B-21: histogram of the field the threshold acts on
                from foamflow.base.graphic import props_xml as _fprops
                fieldName = (_fprops.getStr(item.properties, 'thresh.field', '')
                             or getSolverFieldName(self._graphic.field))
                arr = ds.GetPointData().GetArray(fieldName)
                if arr is None:
                    arr = ds.GetCellData().GetArray(fieldName)
                if arr is not None:
                    import numpy as np
                    fieldArray = vtk_to_numpy(arr)
                    if fieldArray.ndim > 1:
                        fieldArray = np.linalg.norm(fieldArray, axis=1)
        except Exception:
            logger.debug('Could not read filter field array', exc_info=True)
        panel = FiltersPanel(self, item, fieldArray, fieldLookup=_filterFieldLookup(item, self._graphic))
        if panel.exec() == FiltersPanel.DialogCode.Accepted:
            # R7-T3: memory guard for heavy filters on big meshes
            from foamflow.base.render.performance import memoryWarning
            try:
                nCells = self._graphic.internalMesh.GetNumberOfCells() \
                    if self._graphic.internalMesh is not None else 0
            except Exception:
                nCells = 0
            warning = memoryWarning(nCells, copies=2)
            if warning is not None:
                from PySide6.QtWidgets import QMessageBox
                if QMessageBox.question(self, self.tr('Memory Warning'), warning) \
                        != QMessageBox.StandardButton.Yes:
                    return
            panel.applyToItem()
            await _gfx.item_apply(item)
            await control.executePipeline()
            self.syncClipWidget(control, panel.show3dWidget())
            self._syncViewports()
            self._view.refresh()

    @qasync.asyncSlot()
    async def _openVectorsPanel(self):
        control = self._selectedControls[0]
        panel = VectorsPanel(self, control.displayItem)
        if panel.exec() == VectorsPanel.DialogCode.Accepted:
            panel.applyToItem()
            await _gfx.item_apply(control.displayItem)
            if control.vectorsOn:
                await control.showVectors()
            self._syncViewports()
            self._view.refresh()

    def _exportPathlines(self):
        """R2-T8: write current tracer output to CSV / VTP."""
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        from foamflow.base.render import stream_export
        control = self._selectedControls[0]
        tracer = getattr(control, '_streamTracer', None)
        # GH LX (RS B2): the settled trace, not the live tracer a job may re-run
        output = control._traceOutput() if tracer is not None else None
        if output is None or not output.GetNumberOfPoints():
            QMessageBox.information(self, self.tr('Export Pathlines'),
                                    self.tr('No pathline data to export. Show streamlines first.'))
            return
        fileName, selectedFilter = QFileDialog.getSaveFileName(
            self, self.tr('Export Pathlines'), '',
            'VTK PolyData (*.vtp);;CSV (*.csv)')
        if not fileName:
            return
        path = Path(fileName)
        if path.suffix.lower() == '.csv' or 'CSV' in selectedFilter:
            # line_id, seed_id, point_index, arc_length, as the graphic editor's export
            stream_export.saveStreamlinesCsv(output, path.with_suffix('.csv'))
        else:
            rexporters.savePolyDataVtp(output, path.with_suffix('.vtp'))

    def _openDisplayItemDialog(self):
        self._displayItemDialog.setDisplayControl(self._selectedControls[0])  # this is for only one item
        self._displayItemDialog.open()

    # ---- W2-H item 1: oil-flow lines follow the time and the results ---- #
    # Oil flow is ON while its scene item exists (oil_flow_dialog: not
    # persisted), so there is nothing to restore and _OilFlowItem needs no
    # updateTime: the view re-traces it here, where a failure can be shown.
    OIL_FLOW_PASSES = 3
    OIL_FLOW_DEBOUNCE_MS = 200

    def _subscribeOilFlowRefresh(self):
        if getattr(self, '_oilFlowSubscribed', False):
            return
        from foamflow.services.results.results_service import ResultsService
        ResultsService.instance().resultsInvalidated.connect(self._onResultsInvalidatedOilFlow)
        self._oilFlowSubscribed = True

    def _unsubscribeOilFlowRefresh(self):
        if not getattr(self, '_oilFlowSubscribed', False):
            return
        try:
            from foamflow.services.results.results_service import ResultsService
            ResultsService.instance().resultsInvalidated.disconnect(
                self._onResultsInvalidatedOilFlow)
        except Exception:
            logger.debug('resultsInvalidated already disconnected', exc_info=True)
        self._oilFlowSubscribed = False

    def _oilFlowShown(self) -> bool:
        sceneManager = getattr(self, '_sceneManager', None)
        if sceneManager is None:
            return False
        from foamflow.view.results.graphics import oil_flow_dialog
        try:
            return oil_flow_dialog.hasOilFlow(sceneManager)
        except Exception:
            logger.debug('oil-flow state unreadable', exc_info=True)
            return False

    def _onResultsInvalidatedOilFlow(self, generation, scope):
        """Coalesce a burst of invalidations into one re-trace.  The oil-flow
        path's own wallShearStress write is not a reason to re-trace
        (GFX-FU-029): the trace that wrote it reads it."""
        from foamflow.view.results.graphics import oil_flow_dialog
        if oil_flow_dialog.isOwnWallShearStressWrite():
            return
        if getattr(self, '_oilFlowRunning', False):
            self._oilFlowDirty = True
            return
        if not self._oilFlowShown() or getattr(self, '_oilFlowRefreshPending', False):
            return
        self._oilFlowRefreshPending = True
        from PySide6.QtCore import QTimer
        QTimer.singleShot(self.OIL_FLOW_DEBOUNCE_MS, self._flushOilFlowRefresh)

    def _flushOilFlowRefresh(self):
        self._oilFlowRefreshPending = False
        if getattr(self, '_oilFlowClosed', False):
            return
        import asyncio
        # the qasync loop drives the Qt timer, so it is the current loop here
        self._oilFlowTask = asyncio.ensure_future(self._refreshOilFlowNow())

    async def _refreshOilFlowNow(self) -> bool:
        """Re-trace the oil-flow lines at the graphic's time, one run at a
        time; a request that arrives during a run re-runs it once more
        (bounded).  Every failure is shown, never swallowed."""
        if getattr(self, '_oilFlowRunning', False):
            self._oilFlowDirty = True
            return False
        sceneManager = getattr(self, '_sceneManager', None)
        graphic = getattr(self, '_graphic', None)
        if sceneManager is None or graphic is None or not self._oilFlowShown():
            return False
        from foamflow.services.results.results_context import TimeUnavailable
        from foamflow.view.results.graphics import oil_flow_dialog
        self._oilFlowRunning = True
        refreshed = False
        try:
            for _ in range(self.OIL_FLOW_PASSES):
                self._oilFlowDirty = False
                try:
                    refreshed = await oil_flow_dialog.refreshOilFlow(graphic, sceneManager)
                except (oil_flow_dialog.OilFlowError, TimeUnavailable) as exc:
                    self._reportOilFlowFailure(str(exc))
                    return False
                except Exception as exc:
                    logger.exception('oil-flow refresh failed')
                    self._reportOilFlowFailure(f'{type(exc).__name__}: {exc}')
                    return False
                if getattr(self, '_oilFlowClosed', False):
                    oil_flow_dialog.clearOilFlow(sceneManager)
                    return False
                if not (refreshed and self._oilFlowDirty):
                    break
        finally:
            self._oilFlowRunning = False
        if refreshed:
            view = getattr(self, '_view', None)
            if view is not None:
                view.refresh()
        return refreshed

    def _reportOilFlowFailure(self, message: str):
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(self, self.tr('Oil-flow'), self.tr(
            'The oil-flow lines could not be redrawn for this time and were '
            'removed.') + '\n\n' + message[:1500])

    def _clearOilFlowOnClose(self):
        self._oilFlowClosed = True
        sceneManager = getattr(self, '_sceneManager', None)
        if sceneManager is None:
            return
        from foamflow.view.results.graphics import oil_flow_dialog
        try:
            oil_flow_dialog.clearOilFlow(sceneManager)
        except Exception:
            logger.exception('oil-flow clear on close failed')

    # ---- AH RV helpers (kept at the end of the class) ------------------ #
    def removeOverlayGraphic(self, uid) -> bool:
        """P2-03: a deleted overlay leaves the view: its display controls (and
        their actors), its legend, lookup table and signal links.  False when
        ``uid`` is not an overlay of this view."""
        if uid not in self._overlayGraphicControls and uid not in self._overlayGraphics:
            return False
        for did in list(self._overlayGraphicControls.pop(uid, [])):
            self.removeDisplayControl(did)
        gone = self._overlayGraphics.get(uid)
        self._removeOverlayLegend(uid); _rescaleGroup(self, gone)
        self._restackScalarBars()
        self._view.refresh()
        return True

    def syncClipWidget(self, control, show: bool) -> None:
        """FA-RR3-1: Show 3D widget (clip.widget) puts the clip's interactive
        widget on this view for ``control``, or takes it away."""
        if show:
            if getattr(self, '_clipWidgetController', None) is None:
                from foamflow.view.results.graphics.clip_widgets import ClipWidgetController
                self._clipWidgetController = ClipWidgetController(self._view)
            self._clipWidgetController.showFor(control)
        elif getattr(self, '_clipWidgetController', None) is not None:
            self._clipWidgetController.off()


def _resolveTimeDirName(timeValue) -> str:
    """W2-E A-04: map a time value to its case directory name through the
    W1-B ResultsContext; fall back to a plain number when it cannot."""
    try:
        from foamflow.services.results import result_files
        from foamflow.services.results.results_service import ResultsService
        return ResultsService.instance().context(
            result_files.case_root()).resolve(float(timeValue)).dir_name
    except Exception:   # LookupError (unavailable/ambiguous) or no case
        logger.debug('ResultsContext cannot resolve time %r; plain number used', timeValue, exc_info=True)
    try:
        text = repr(float(timeValue))
    except (TypeError, ValueError):
        return str(timeValue)
    return text[:-2] if text.endswith('.0') else text


def _restoreOilFlowSeam(graphic, sceneManager) -> None:
    """W2-E B-13 seam (oil-flow is owned by W2-C): restore the persisted
    oil-flow scene item when ``oil_flow_dialog.restoreOilFlowOptions`` exists."""
    try:
        from foamflow.view.results.graphics import oil_flow_dialog
        restore = getattr(oil_flow_dialog, 'restoreOilFlowOptions', None)
        if restore is not None:
            restore(graphic, sceneManager)
    except Exception:
        logger.exception('oil-flow restore failed')
        from foamflow.view.results.graphics import results_notice
        results_notice.tell('The saved oil-flow options could not be restored.')


def _connectOverlaySignals(view, graphic) -> None:
    """W2-E A-16: an overlay Graphic's display items added or removed after
    it was overlaid get (or lose) their display controls."""
    uid = graphic.uuid
    _disconnectOverlaySignals(view, uid)
    slots = getattr(view, '_overlaySignalSlots', None)
    if slots is None:
        slots = view._overlaySignalSlots = {}

    async def added(scaffoldUuid):
        if uid not in view._overlayGraphicControls:
            return
        item = graphic.getDisplayItem(scaffoldUuid)
        did = view._createDisplayControl(item, graphic)
        view._overlayGraphicControls[uid].append(did)
        view._syncViewports()
        view._view.refresh()

    async def removing(scaffoldUuid):
        for did in list(view._overlayGraphicControls.get(uid, [])):
            control = view._controls.get(did)
            item = getattr(control, 'displayItem', None)
            if getattr(item, 'scaffoldUuid', None) == scaffoldUuid:
                view.removeDisplayControl(did)
                view._overlayGraphicControls[uid].remove(did)
        view._syncViewports()
        view._view.refresh()

    async def updated(_uuid):
        """RG-65: an edit of an overlaid graphic reaches its legend and its parts too."""
        controls = {did: view._controls[did] for did in view._overlayGraphicControls.get(uid, [])
                    if did in view._controls}
        signature = _pipelineSignature(graphic, controls)
        if signature is None or signature != view.__dict__.setdefault('_overlaySignatures', {}).get(uid):
            view._updateLookupTable(graphic)
            view._view.refresh()
            for control in controls.values():
                await control.updateScaffoldInfo()
            if uid not in view._overlayGraphicControls:
                return
            view._updateLookupTable(graphic)
            view._overlaySignatures[uid] = signature
        view._view.refresh()

    pairs = []
    for signal, slot in ((getattr(graphic, 'instanceUpdated', None), updated),
                         (getattr(graphic, 'displayItemAdded', None), added),
                         (getattr(graphic, 'displayItemRemoving', None), removing)):
        if signal is not None:
            signal.asyncConnect(slot)
            pairs.append((signal, slot))
    slots[uid] = pairs


def _disconnectOverlaySignals(view, uid) -> None:
    for signal, slot in (getattr(view, '_overlaySignalSlots', None) or {}).pop(uid, []):
        try:
            signal.disconnect(slot)
        except Exception:
            logger.debug('overlay signal already disconnected', exc_info=True)


# A-08: module logger, defined at the end so cited lines above stay in place
import logging  # noqa: E402
logger = logging.getLogger(__name__)


def _filterFieldLookup(item, graphic):
    """W2-H item 8: name -> histogram array for the Filters panel; an empty
    name means the graphic's colour field (the B-21 default)."""
    def lookup(name):
        from vtkmodules.util.numpy_support import vtk_to_numpy
        import numpy as np
        ds = item.dataSet
        if ds is None:
            return None
        fieldName = name or getSolverFieldName(graphic.field)
        arr = ds.GetPointData().GetArray(fieldName)
        if arr is None:
            arr = ds.GetCellData().GetArray(fieldName)
        if arr is None:
            return None
        values = vtk_to_numpy(arr)
        return np.linalg.norm(values, axis=1) if values.ndim > 1 else values
    return lookup


# ---- W3-A handoff: recording controller lifetime ------------------------- #
def _videoBoxOf(view) -> list:
    """The one-slot holder of ``view``'s recording controller.  Lives in the
    instance dict (not on the class), so a view built without __init__ works."""
    box = view.__dict__.get('_videoBox')
    if box is None:
        box = [None]
        view.__dict__['_videoBox'] = box
    return box


def _disposeVideoBox(box) -> None:
    """Dispose and forget the boxed controller; a second call finds nothing."""
    controller, box[0] = box[0], None
    if controller is None:
        return
    dispose = getattr(controller, 'dispose', None)
    if dispose is None:
        return
    try:
        dispose()
    except Exception:
        logger.debug('video controller dispose failed', exc_info=True)


# W3-B batch 2: option saves go through ResultsObjectsService.  Imported
# here so no line above moves (the gui-options ledger cites them).
from foamflow.services.results.results_objects_service import ResultsObjectsService  # noqa: E402


def _legendShown(graphic) -> bool:
    """The graphic's Colour > Legend > Show (renderOptions colormap.show)."""
    from foamflow.base.graphic import props_xml as propsutil
    return propsutil.getBool(getattr(graphic, 'renderOptions', None) or {}, 'colormap.show', True)


def _placeStored(representation, options):
    """GH RT T4: put the primary legend where its options say.

    A stored placement (``legend_layout.isUserPlaced``) is applied whole; an
    automatic horizontal bar keeps the place `_restackScalarBars` gave it, so a
    redraw no longer throws it back to the old default.  Returns
    (orientation, x, y, w, h) of the stored placement."""
    placement = legend_layout.storedPlacement(options)
    orientation, x, y, w, h = placement
    if orientation == 'vertical':
        representation.SetOrientation(VTK_ORIENT_VERTICAL)
    else:
        representation.SetOrientation(VTK_ORIENT_HORIZONTAL)
    if legend_layout.isUserPlaced(options):
        representation.SetPosition(x, y)
        representation.SetPosition2(w, h)
    return placement


# Phase 1 section tool (EOF seam): while a plane is being dragged the live cut
# drives the display, so the full getDataSet + executePipeline that every
# scaffoldUpdated triggers is skipped for the uuids registered here
# (section_save.DragSuppression owns the registry entries).
_SUPPRESSED_SCAFFOLD_UPDATES: dict = {}
_scaffoldUpdatedUnsuppressed = VisualReportView._scaffoldUpdated


async def _scaffoldUpdatedUnlessDragging(self, uuid):
    if _SUPPRESSED_SCAFFOLD_UPDATES.get(uuid, 0) > 0:
        return
    await _scaffoldUpdatedUnsuppressed(self, uuid)


VisualReportView._scaffoldUpdated = _scaffoldUpdatedUnlessDragging

from foamflow.base.render import label_format as _labelfmt  # noqa: E402


def _pipelineSignature(graphic, controls):
    """G-14: what the display pipelines of ``graphic`` read -- its persisted
    settings, the live value range and meshes, and each control's dataset
    (identity + VTK MTime).  A save emits instanceUpdated twice (the Data
    dialog's updatePolyMesh, then notifyReportUpdated); the second, identical
    pass re-ran every pipeline on the GUI thread.  None = always run."""
    if graphic is None:
        return None
    try:
        from lxml import etree
        xml = etree.tostring(graphic.toElement())
        data = []
        for did, control in controls.items():
            ds = control.displayItem.dataSet
            data.append((str(did), id(ds), ds.GetMTime() if ds is not None else 0))
        return (xml, tuple(data), getattr(graphic, 'rangeMin', None), getattr(graphic, 'rangeMax', None),
                id(getattr(graphic, 'polyMesh', None)), id(getattr(graphic, 'internalMesh', None)))
    except Exception:   # noqa: BLE001 - an unreadable state is never "unchanged"
        logging.getLogger(__name__).debug('pipeline signature unavailable', exc_info=True)
        return None


# P4 REP-20: scene annotation lines may show a live report value ({report:<name>}).
from foamflow.view.results.graphics import report_annotation as _p4ReportAnnotation  # noqa: E402

_p4ReportAnnotation.install()

# P4 cmap: colour-map options on every table and legend (colormap_view_hooks)
from foamflow.view.results.graphics import colormap_view_hooks as _cmapHooks  # noqa: E402
_cmapHooks.install(VisualReportView)

# P4 gfxa EOF seam: points/outline display modes (GFX-17), light colour and
# position (GFX-31), volume rendering (GFX-25).
import qasync as _p4qasync  # noqa: E402
from foamflow.view.results.graphics import display_extras as _p4dx  # noqa: E402
from foamflow.view.results.graphics import volume_panel as _p4vol  # noqa: E402


async def _p4SetRepresentation(self, rep):
    for control in self._selectedControls:
        await control.setRepresentation(rep)
    self._syncViewports()
    self._view.refresh()


@_p4qasync.asyncSlot()
async def _displayPoints(self):
    await _p4SetRepresentation(self, 'points')


@_p4qasync.asyncSlot()
async def _displayOutline(self):
    await _p4SetRepresentation(self, 'outline')


def _openVolumeDialog(self):
    if _p4vol.openVolumeDialog(self):
        self._view.refresh()


_p4ApplyLightsBase = VisualReportView._applyLights


def _p4ApplyLights(self):
    _p4ApplyLightsBase(self)
    from foamflow.base.render.scene_lighting import applySceneLight
    applySceneLight(self._view.renderer(), self._graphic.renderOptions)


_p4ReportUpdatedBase = VisualReportView._reportUpdated


async def _p4ReportUpdated(self, uuid):
    await _p4ReportUpdatedBase(self, uuid)
    before = getattr(self, '_p4Volume', None)
    _p4vol.syncVolume(self)
    if getattr(self, '_p4Volume', None) is not before:
        self._view.refresh()


_p4RestoreBase = VisualReportView.restoreSceneItems


def _p4Restore(self):
    _p4RestoreBase(self)
    try:
        _p4vol.syncVolume(self)
    except Exception:   # never block view construction on restore
        logging.getLogger(__name__).exception('volume restore failed')


VisualReportView._displayPoints = _displayPoints
VisualReportView._displayOutline = _displayOutline
VisualReportView._openVolumeDialog = _openVolumeDialog
VisualReportView._applyLights = _p4ApplyLights
VisualReportView._reportUpdated = _p4ReportUpdated
VisualReportView.restoreSceneItems = _p4Restore


def _autoUnitTitle(graphic, title: str) -> str:
    """R5-GFX-10: an automatic legend title carries the field's unit, as the
    Field combos do (a typed title or the Units option is left as it is)."""
    options = graphic.renderOptions or {}
    if 'colormap.title' in options or str(options.get('colormap.units', '') or '').strip():
        return title
    try:
        from foamflow.view.results.graphics import vector_colour
        display = _legendUnits.graphicDisplay(graphic)
        text = graphic.field.text
        if display.kinematic and title.startswith(text):   # GH U-2: the switch is on
            kinematic = _legendUnits.field_units.kinematicText(text)
            title, text = kinematic + title[len(text):], kinematic
        return vector_colour.titleWithAutoUnit(title, text, '' if display.unit == '-' else display.unit)
    except Exception:   # noqa: BLE001 - a missing unit never breaks the legend
        logger.debug('legend unit not found', exc_info=True)
        return title


# ---- AH RV P1-13 module helpers (module level so unbound-call stand-ins work) #
def _beginTimeRequest(view):
    """A new time request on ``view``; an older one still reading is stale."""
    request = object()
    view._timeRequest = request
    return request


def _timeRequestIsStale(view, active, request) -> bool:
    """After an awaited read, the request is stale when the bound graphic was
    replaced (rebind / unbind) or a newer request started."""
    return (getattr(view, '_graphic', None) is not active
            or getattr(view, '_timeRequest', None) is not request)


async def _readGraphicAtTime(graphic, previous):
    """A cancelled read leaves the graphic at the time its data has."""
    import asyncio
    try:
        await graphic.updatePolyMesh()
    except asyncio.CancelledError:
        graphic.time = previous
        raise


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# ---- S6A S6-3: the graphic views as a provider of the command layer ------- #
# results.graphic_view.* (foamflow/commands/results_graphics/window.py) reach
# the open views through shell.host part 'results_graphic'.  Plain values in
# and out; the window's own objects never leave this module.
_RENDERING_MODES = {'feature': 'DISPLAY_MODE_FEATURE', 'points': 'DISPLAY_MODE_POINTS',
                    'surface': 'DISPLAY_MODE_SURFACE', 'surface_edge': 'DISPLAY_MODE_SURFACE_EDGE',
                    'wireframe': 'DISPLAY_MODE_WIREFRAME'}


class GraphicViewsProvider:
    """The open ``VisualReportView`` widgets, by plain values."""

    @staticmethod
    def views() -> list:
        from PySide6.QtWidgets import QApplication
        qapp = QApplication.instance()
        if qapp is None:
            return []
        out = []
        for widget in qapp.allWidgets():
            try:
                if isinstance(widget, VisualReportView):
                    out.append(widget)
            except RuntimeError:        # a widget being deleted
                continue
        return out

    def view(self, graphic=None):
        """The view showing ``graphic`` (uuid text), else the one the user works
        in: the one holding the focus, else the first one shown."""
        from PySide6.QtWidgets import QApplication
        from foamflow.commands.errors import NotFound, PreconditionFailed
        views = self.views()
        if graphic:
            for v in views:
                g = getattr(v, '_graphic', None)
                if g is not None and str(g.uuid) == str(graphic):
                    return v
            raise NotFound(f'no open view shows graphic {graphic}', field='graphic', reason='no_view',
                           id=str(graphic))
        focus = QApplication.focusWidget()
        for v in views:
            if focus is not None and (focus is v or v.isAncestorOf(focus)):
                return v
        shown = [v for v in views if v.isVisible()]
        if not (shown or views):
            raise PreconditionFailed('no graphic view is open', reason='no_graphic_view')
        return (shown or views)[0]

    @staticmethod
    def _control(view, scaffold=None, traced=False):
        from foamflow.commands.errors import NotFound
        controls = getattr(view, '_controls', {}) or {}
        if scaffold:
            for uid, control in controls.items():
                if _scaffoldKey(uid, control) == str(scaffold):    # FF-0743
                    return control
            raise NotFound(f'the view shows no surface {scaffold}', field='scaffold', reason='unknown_item',
                           id=str(scaffold))
        selected = list(getattr(view, '_selectedControls', []) or [])
        if selected:
            return selected[0]
        if traced:
            withTrace = [c for c in controls.values() if getattr(c, '_streamTracer', None) is not None]
            if len(withTrace) == 1:
                return withTrace[0]
        return None

    # -- results.graphic_view.state / items_select / rendering_mode_set
    def state(self, graphic=None) -> dict:
        view = self.view(graphic)
        g = getattr(view, '_graphic', None)
        items = []
        for uid, control in (getattr(view, '_controls', {}) or {}).items():
            item = control.displayItem
            items.append({'scaffold': _scaffoldKey(uid, control), 'selected': bool(control.isSelected()),
                          'visible': bool(item.visibility), 'vectors': bool(item.vectorsOn),
                          'streamlines': bool(item.streamlinesOn),
                          'traced': getattr(control, '_streamTracer', None) is not None})
        mode = view.renderingMode()
        name = next((k for k, v in _RENDERING_MODES.items() if getattr(mode, 'name', '') == v), None)
        return {'graphic': None if g is None else str(g.uuid), 'name': None if g is None else g.name,
                'items': items, 'rendering_mode': name,
                'views': [str(v._graphic.uuid) for v in self.views() if getattr(v, '_graphic', None) is not None]}

    def selectItems(self, scaffolds, graphic=None) -> dict:
        from foamflow.commands.errors import NotFound
        view = self.view(graphic)
        controls = getattr(view, '_controls', {}) or {}
        known = {_scaffoldKey(uid, c): c for uid, c in controls.items()}   # FF-0743
        missing = [s for s in scaffolds if s not in known]
        if missing:
            raise NotFound(f'the view shows no surface {missing[0]}', field='scaffolds', reason='unknown_item',
                           id=missing[0])
        tree = getattr(view, '_treeWidget', None)
        if tree is not None:
            tree.clearSelection()
        for key, control in known.items():
            control.setSelected(key in scaffolds)
        return {'selected': [k for k, c in known.items() if c.isSelected()]}

    def setRenderingMode(self, mode, graphic=None) -> dict:
        from foamflow.mesh.mesh_model import DisplayMode as MeshDisplayMode
        view = self.view(graphic)
        combo = view._ui.renderingMode
        wanted = MeshDisplayMode[_RENDERING_MODES[mode]]
        index = combo.findData(wanted)
        if index < 0:
            index = next((i for i in range(combo.count()) if combo.itemData(i) == wanted), -1)
        if index >= 0:
            combo.setCurrentIndex(index)
        return {'rendering_mode': mode}

    # -- results.graphic_view.streamlines_export (Export Pathlines / Export streamlines)
    def exportStreamlines(self, path, format='vtp', scaffold=None, graphic=None) -> dict:
        from pathlib import Path
        from foamflow.base.render import stream_export
        from foamflow.commands.errors import ExecutionFailed, PreconditionFailed
        view = self.view(graphic)
        control = self._control(view, scaffold, traced=True)
        tracer = getattr(control, '_streamTracer', None) if control is not None else None
        output = control._traceOutput() if tracer is not None else None
        if output is None or not output.GetNumberOfPoints():
            raise PreconditionFailed('No pathline data to export. Show streamlines first.', reason='no_trace')
        target = Path(path).with_suffix('.' + format)
        try:
            if format == 'csv':
                stream_export.saveStreamlinesCsv(output, target)
            else:
                rexporters.savePolyDataVtp(output, target)
        except OSError as exc:
            raise ExecutionFailed(str(exc), cause=exc, reason='not_written') from exc
        return {'path': str(target), 'format': format, 'points': int(output.GetNumberOfPoints())}

    # -- results.graphic_view.streamline_output_load (Load streamLine FO Output)
    def loadStreamlineOutput(self, graphic=None) -> dict:
        from foamflow.base.render.sources import SetsVtkSource
        from foamflow.commands.errors import PreconditionFailed
        from foamflow.services.results import result_files
        view = self.view(graphic)
        found = SetsVtkSource.discover(result_files.post_processing_root())
        if not found:
            raise PreconditionFailed('No postProcessing/sets VTK output found.', reason='no_output')
        view._loadSetsVtk()           # draws every directory, stores setsVtk.enabled (results.graphic_edit.save)
        return {'loaded': [d.name for d in found]}

    # -- results.graphic_view.vortex_preset (Vortex Cores > Q-criterion / lambda2 Iso-surface)
    async def vortexPreset(self, kind, value=None, graphic=None) -> dict:
        from foamflow.base.constants import FieldCategory
        from foamflow.base.field import getFieldInstance
        from foamflow.commands.errors import PreconditionFailed, ValidationFailed
        from foamflow.services.results.vortex_fields import Lambda2Error
        view = self.view(graphic)
        codeName = 'Q' if kind == 'Q' else 'lambda2'
        try:                  # the preset's own first check, as a refusal instead of its message box
            getFieldInstance(FieldCategory.COLLATERAL, codeName)
        except Exception:     # noqa: BLE001 - the preset's rule: any failure is "not available"
            raise PreconditionFailed(f'Field "{codeName}" is not available. Generate it under Collateral '
                                     'Fields first.', reason='no_field') from None
        try:
            scaffold = await scene_tools.createVortexIsoSurface(view, view._graphic, kind, value)
        except Lambda2Error as exc:
            raise ValidationFailed(str(exc), cause=exc) from exc
        return {'scaffold': None if scaffold is None else str(scaffold.uuid),
                'name': None if scaffold is None else scaffold.name,
                'iso_values': None if scaffold is None else str(scaffold.isoValues)}


    # -- results.graphic_view.time_toolbar_show (Time / Animation...)
    def showTimeToolbar(self, graphic=None) -> dict:
        view = self.view(graphic)
        view._openTimeToolbar()
        from foamflow.view.results.graphics.time_strip import revealTimeStrip
        return {'shown': revealTimeStrip(view)}

    # -- results.graphic_view.oil_flow / oil_flow_clear (Oil-flow (wall) pathlines...)
    @staticmethod
    def _wallPatches() -> list:
        from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
        return [item.data for item in BoundaryDB.getBoundarySelectorItems(
            types=[BoundaryType.WALL, BoundaryType.THERMO_COUPLED_WALL])]

    async def oilFlow(self, patch, seeds=200, max_steps=2000, graphic=None) -> dict:
        """The dialog's Apply: the options stored (oilflow.on true), then the
        wallShearStress made at the graphic's time and the lines traced."""
        from foamflow.commands.errors import ExecutionFailed, NotFound, PreconditionFailed
        from foamflow.view.results.graphics import oil_flow_dialog as of
        view = self.view(graphic)
        g = getattr(view, '_graphic', None)
        if g is None:
            raise PreconditionFailed('the view shows no graphic', reason='no_graphic')
        walls = self._wallPatches()
        if str(patch) not in {str(w) for w in walls}:
            raise NotFound(f'{patch} is not a wall patch of the case', field='patch', reason='no_wall_patch',
                           id=str(patch))
        patchId = next(w for w in walls if str(w) == str(patch))
        props = g.renderOptions
        props[of.OILFLOW_ON] = 'true'
        props['oilflow.patch'] = str(patchId)
        props['oilflow.seeds'] = str(int(seeds))
        props['oilflow.maxSteps'] = str(int(max_steps))
        _gfx.save(g)
        try:
            polyData = await of.buildOilFlow(g, patchId, int(seeds), int(max_steps))
        except Exception as exc:     # noqa: BLE001 - the dialog shows any failure; here it is the error
            raise ExecutionFailed(str(exc)[:1500], cause=exc, reason='not_traced') from exc
        of._show(g, view._sceneManager, polyData)
        return {'patch': str(patchId), 'seeds': int(seeds), 'max_steps': int(max_steps),
                'points': int(polyData.GetNumberOfPoints()) if hasattr(polyData, 'GetNumberOfPoints') else None}

    def clearOilFlow(self, graphic=None) -> dict:
        """The user's "off": the lines removed, oilflow.on false stored."""
        from foamflow.view.results.graphics import oil_flow_dialog as of
        view = self.view(graphic)
        of.clearOilFlow(view._sceneManager, view._graphic)
        return {'on': False}


    # ======================================================================
    # step 2: the window parts the 3D view, the time toolbar and the open
    # editors hold (viewport tools, playback, camera animation, video,
    # navigation, read-only tables)
    # ======================================================================
    def _tools(self, graphic=None):
        from foamflow.commands.errors import PreconditionFailed
        from foamflow.view.results.graphics import viewport_interaction
        view = self.view(graphic)
        tools = viewport_interaction.toolsOf(view)
        if tools is None:
            raise PreconditionFailed('the view has no viewport tools', reason='no_tools')
        return view, tools

    @staticmethod
    def _rows(rows) -> list:
        return [[str(c) for c in row] if isinstance(row, (list, tuple)) else [str(row)] for row in (rows or [])]

    # -- results.graphic_view.zoom_box (Zoom to Box: the rectangle the drag gives)
    def zoomBox(self, x0, y0, x1, y1, graphic=None) -> dict:
        _view, tools = self._tools(graphic)
        return {'zoomed': bool(tools.zoomToBox(x0, y0, x1, y1))}

    # -- results.graphic_view.find_by_id (Find Cell / Node by ID dialog)
    def findById(self, id, source=None, kind='cell', mesh_ids=False, centre=True, graphic=None) -> dict:
        from foamflow.commands.errors import NotFound, PreconditionFailed
        _view, tools = self._tools(graphic)
        sources = tools.sources()
        if not sources:
            raise PreconditionFailed('Nothing is displayed to search', reason='nothing_shown')
        labels = [label for label, _d in sources]
        if source is None:
            dataset = sources[0][1]
        elif str(source) in labels:
            dataset = sources[labels.index(str(source))][1]
        else:
            raise NotFound(f'no displayed object {source!r} (shown: {labels})', field='source',
                           reason='unknown_source', id=str(source))
        if _serverVolume(dataset):
            # R11.14 win: the volume is in the data server; the op waits for its answer
            async def answer():
                header, rows = await tools.showByIdAsync(dataset, kind, int(id), meshIds=bool(mesh_ids),
                                                         centre=bool(centre))
                return {'header': str(header), 'rows': self._rows(rows), 'sources': labels}
            return answer()
        header, rows = tools.showById(dataset, kind, int(id), meshIds=bool(mesh_ids), centre=bool(centre))
        return {'header': str(header), 'rows': self._rows(rows), 'sources': labels}

    # -- results.graphic_view.cells_select (Select Cells in Rectangle / Polygon)
    def selectCells(self, polygon, visible_only=None, graphic=None) -> dict:
        _view, tools = self._tools(graphic)
        polygon = [tuple(float(v) for v in point) for point in polygon]

        def summary():
            header, rows = tools.selectionSummary()
            data = tools.selection
            return {'cells': 0 if data is None else int(data.GetNumberOfCells()), 'header': str(header),
                    'rows': self._rows(rows)}
        if _serverMode() and hasattr(type(tools), 'selectPolygonAsync'):
            # R11.14 win: a selection through the depth is made in the data server; wait for it
            async def answer():
                await tools.selectPolygonAsync(polygon, visible_only)
                return summary()
            return answer()
        tools.selectPolygon(polygon, visible_only)
        return summary()

    # -- results.graphic_view.selection_visible_only_set (Select Visible Surface Only)
    def setSelectVisibleOnly(self, on, graphic=None) -> dict:
        _view, tools = self._tools(graphic)
        tools.selectVisibleOnly = bool(on)
        return {'visible_only': tools.selectVisibleOnly}

    # -- results.graphic_view.selection_read / selection_clear / selection_extract
    def selection(self, graphic=None) -> dict:
        _view, tools = self._tools(graphic)
        header, rows = tools.selectionSummary()
        data = tools.selection
        return {'cells': 0 if data is None else int(data.GetNumberOfCells()), 'header': str(header),
                'rows': self._rows(rows)}

    def clearSelection(self, graphic=None) -> dict:
        _view, tools = self._tools(graphic)
        tools.clearSelection()
        return {'cells': 0}

    def extractSelection(self, path, graphic=None) -> dict:
        from foamflow.commands.errors import ExecutionFailed, PreconditionFailed
        _view, tools = self._tools(graphic)
        if tools.selection is None:
            raise PreconditionFailed('Nothing is selected', reason='no_selection')
        written = tools.extractSelection(path)
        if written is None:
            raise ExecutionFailed(f'Could not write {path}', reason='not_written')
        return {'path': str(written), 'cells': int(tools.selection.GetNumberOfCells())}

    # -- results.graphic_view.tool_cancel (Esc: leave the active tool)
    def cancelTool(self, graphic=None) -> dict:
        view, tools = self._tools(graphic)
        tools.cancelTool()
        from foamflow.view.results.graphics.time_playback import stopOrbit
        stopOrbit(view)
        return {'tool': tools.tool()}

    # -- results.graphic_view.shortcuts / shortcut_press (Keyboard Shortcuts, the letter keys)
    @staticmethod
    def shortcuts(graphic=None) -> dict:
        from foamflow.view.results.graphics.viewport_interaction import SHORTCUTS
        return {'rows': [{'key': k, 'action': t} for k, t, _m, _a in SHORTCUTS]}

    def pressShortcut(self, key, graphic=None) -> dict:
        from foamflow.commands.errors import NotFound
        from foamflow.view.results.graphics.viewport_interaction import SHORTCUTS
        _view, tools = self._tools(graphic)
        for k, _t, method, args in SHORTCUTS:
            if k == key and method is not None:
                getattr(tools, method)(*args)
                return {'key': key, 'tool': tools.tool()}
        if key == 'Esc':
            tools.cancelTool()
            return {'key': key, 'tool': tools.tool()}
        raise NotFound(f'no viewport shortcut {key!r}', field='key', reason='unknown_key', id=str(key))

    # -- results.graphic_view.cursor_readout_set (Cursor Coordinates: a preference of the application)
    def setCursorReadout(self, on, graphic=None) -> dict:
        _view, tools = self._tools(graphic)
        tools.setCursorReadout(bool(on))
        return {'on': bool(tools.cursor.enabled())}

    # -- results.graphic_view.field_values / field_values_copy (the probe's values dialog)
    @staticmethod
    def _valuesDialog():
        from PySide6.QtWidgets import QApplication
        from foamflow.commands.errors import PreconditionFailed
        from foamflow.view.results.graphics.viewport_dialogs import FieldValuesDialog
        found = [w for w in QApplication.allWidgets() if isinstance(w, FieldValuesDialog)]
        shown = [w for w in found if w.isVisible()]
        if not (shown or found):
            raise PreconditionFailed('no field values are shown (probe a point first)', reason='no_values')
        return (shown or found)[0]

    def fieldValues(self, graphic=None) -> dict:
        from foamflow.view.results.graphics.viewport_dialogs import tableText
        dialog = self._valuesDialog()
        table = dialog.table
        rows = [[table.item(r, c).text() if table.item(r, c) is not None else ''
                 for c in range(table.columnCount())] for r in range(table.rowCount())]
        return {'header': dialog.header.text(), 'rows': rows, 'text': tableText(table)}

    def copyFieldValues(self, graphic=None) -> dict:
        from PySide6.QtWidgets import QApplication
        from foamflow.view.results.graphics.viewport_dialogs import tableText
        dialog = self._valuesDialog()
        text = dialog.header.text() + '\n' + tableText(dialog.table)
        QApplication.clipboard().setText(text)
        return {'text': text}

    # -- results.graphic_view.playback_set (play, loop, speed, play mode, follow latest)
    def _controller(self, graphic=None):
        from foamflow.commands.errors import PreconditionFailed
        view = self.view(graphic)
        controller = view.timeController() if getattr(view, '_graphic', None) is not None else None
        if controller is None:
            raise PreconditionFailed('the view has no time controller (no transient graphic)', reason='no_time')
        return view, controller

    @staticmethod
    def _playback(controller) -> dict:
        return {'playing': bool(controller.isPlaying() or controller.isPreparing()), 'loop': bool(controller.isLoop()),
                'fps': float(controller.fps()), 'play_mode': controller.playMode(),
                'follow_latest': bool(controller.isFollowLatest()), 'index': int(controller.currentIndex()),
                'count': int(controller.count()), 'time': controller.timeText(),
                'colour_range': str(controller.playbackRange())}

    def setPlayback(self, play=None, loop=None, fps=None, play_mode=None, follow_latest=None,
                    colour_range=None, graphic=None) -> dict:
        _view, controller = self._controller(graphic)
        if fps is not None:
            controller.setFps(float(fps))
        if loop is not None:
            controller.setLoop(bool(loop))
        if play_mode is not None:
            controller.setPlayMode(play_mode)
        if follow_latest is not None:
            controller.setFollowLatest(bool(follow_latest))
        if colour_range is not None:
            controller.setPlaybackRange(colour_range)
        if play is not None and bool(play) != bool(controller.isPlaying() or controller.isPreparing()):
            controller.play() if play else controller.pause()
        return self._playback(controller)

    # -- results.graphic_view.camera_animation (orbit / camera path of the time toolbar)
    async def cameraAnimation(self, kind, views=None, duration=None, fps=None, graphic=None) -> dict:
        import asyncio
        import time as _time
        from foamflow.commands.errors import NotFound, PreconditionFailed
        view = self.view(graphic)
        g = getattr(view, '_graphic', None)
        if g is None:
            raise PreconditionFailed('the view shows no graphic', reason='no_graphic')
        video = getattr(view, '_videoController', None)
        renderer = view._sceneManager.renderer()
        frames = 0
        if kind == 'orbit':
            from foamflow.view.results.graphics.scene_tools import orbitFramesOf
            from foamflow.view.results.graphics.time_playback import orbitFrames
            frames = await orbitFrames(renderer, orbitFramesOf(g), view._view.refresh, video, view)
            return {'kind': kind, 'frames': frames}
        from foamflow.base.graphic import props_xml as P
        from foamflow.base.render.animation import CameraAnimator, CameraKeyframe
        from foamflow.view.results.graphics.scene_tools import cameraPathViews, framePause
        known = cameraPathViews(g)
        names = list(views or [])
        missing = [n for n in names if n not in known]
        if missing:
            raise NotFound(f'no named view {missing[0]!r} (saved: {sorted(known)})', field='views',
                           reason='unknown_view', id=str(missing[0]))
        if len(names) < 2:
            raise PreconditionFailed('Select at least two named views.', reason='too_few_views')
        duration = float(duration if duration is not None else P.getFloat(g.renderOptions, 'camera.duration', 5.0))
        fps = float(fps if fps is not None else P.getFloat(g.renderOptions, 'camera.fps', 25.0))
        animator = CameraAnimator([CameraKeyframe(n, known[n]) for n in names], duration, fps)
        g.renderOptions['camera.duration'] = str(duration)
        g.renderOptions['camera.fps'] = str(fps)
        _gfx.save(g)
        camera = renderer.GetActiveCamera()
        for frame in range(animator.frameCount()):
            began = _time.perf_counter()
            animator.applyFrame(camera, frame)
            renderer.ResetCameraClippingRange()
            view._view.refresh()
            recording = video is not None and video.recording
            if recording:
                video.grab()
            frames += 1
            await asyncio.sleep(0 if recording else framePause(began, _time.perf_counter(), fps))
        return {'kind': kind, 'frames': frames, 'views': names, 'duration': duration, 'fps': fps}

    # -- results.graphic_view.video_record (Record of the time toolbar)
    def recordVideo(self, on, path=None, fps=15.0, scale=1, quality=80, bitrate=0, loop=True, offscreen=False,
                    legend=True, annotations=True, frame_range=False, frame_start=1, frame_end=None,
                    graphic=None) -> dict:
        from foamflow.commands.errors import ExecutionFailed, PreconditionFailed
        from foamflow.view.results.graphics import scene_tools
        view = self.view(graphic)
        video = getattr(view, '_videoController', None)
        if video is None:
            raise PreconditionFailed('the view has no video recorder', reason='no_video')
        if not on:
            if video.recording:
                video.stop(view)
            return {'recording': bool(video.recording)}
        if video.recording:
            return {'recording': True}
        from pathlib import Path
        bar = getattr(view, '_timeToolbar', None)
        count = max(1, int(bar._clock.count())) if frame_range and bar is not None else 1
        # the Record dialog's Start / End frame boxes: 1..frame count, either order
        first = min(max(1, int(frame_start or 1)), count)
        last = min(max(1, int(frame_end if frame_end is not None else count)), count)
        given = {'path': Path(path), 'fps': float(fps), 'scale': int(scale), 'quality': int(quality),
                 'bitrate': int(bitrate), 'loop': bool(loop), 'offscreen': bool(offscreen),
                 'includeLegend': bool(legend), 'includeAnnotations': bool(annotations),
                 'recordRange': bool(frame_range) and count > 1 and bar is not None,
                 'frameStart': min(first, last) - 1, 'frameEnd': max(first, last) - 1}

        class _Given:
            """The settings dialog, answered with the caller's values."""
            def __init__(self, *_a, **_k):
                pass

            @staticmethod
            def exec():
                from PySide6.QtWidgets import QDialog
                return QDialog.DialogCode.Accepted

            @staticmethod
            def options():
                return dict(given)
        dialogClass = scene_tools.VideoSettingsDialog
        scene_tools.VideoSettingsDialog = _Given
        try:
            started = video.start(view, float(fps), sceneManager=view._sceneManager, refresh=view._view.refresh)
        finally:
            scene_tools.VideoSettingsDialog = dialogClass
        if not started:
            raise ExecutionFailed('Recording could not start', reason='not_started')
        if given['recordRange']:     # the toolbar's own frame-by-frame range recording
            from foamflow.core_utils import tasks
            tasks.spawn(bar._recordConfiguredRange(), owner=bar, name='record time range')
        if bar is not None:
            bar.syncRecordingState()
        return {'recording': bool(video.recording), 'path': str(given['path'])}

    # -- results.graphic_view.page_select / pages / histogram / editor_button (the open editors)
    WINDOWS = {'colormap': 'ColormapDialog', 'graphic_editor': 'GraphicEditor', 'graphic_dialog': 'GraphicDialog'}

    def _window(self, window):
        from PySide6.QtWidgets import QApplication
        from foamflow.commands.errors import PreconditionFailed
        name = self.WINDOWS[window]
        found = []
        for w in QApplication.allWidgets():
            try:
                if type(w).__name__ == name:
                    found.append(w)
            except RuntimeError:
                continue
        shown = [w for w in found if w.isVisible()]
        if not (shown or found):
            raise PreconditionFailed(f'no {window} window is open', reason='no_window_part')
        return (shown or found)[0]

    @staticmethod
    def _navValue(widget):
        from PySide6.QtWidgets import (QAbstractButton, QComboBox, QLineEdit, QListWidget, QTabBar,
                                       QTabWidget)
        if isinstance(widget, (QTabWidget, QTabBar)):
            texts = [widget.tabText(i) for i in range(widget.count())]
            return 'tabs', texts[widget.currentIndex()] if 0 <= widget.currentIndex() < len(texts) else None, texts
        if isinstance(widget, QComboBox):
            return 'choice', widget.currentText(), [widget.itemText(i) for i in range(widget.count())]
        if isinstance(widget, QListWidget):
            item = widget.currentItem()
            return 'list', None if item is None else item.text(), [widget.item(i).text()
                                                                   for i in range(widget.count())]
        if isinstance(widget, QLineEdit):
            return 'text', widget.text(), None
        if isinstance(widget, QAbstractButton):
            return 'flag', bool(widget.isChecked()), None
        return 'other', None, None

    def _navWidgets(self, window):
        root = self._window(window)
        out = {}
        for name in NAV_CONTROLS:
            from PySide6.QtWidgets import QWidget
            for w in root.findChildren(QWidget, name):
                if name not in out or (w.isVisible() and not out[name].isVisible()):
                    out[name] = w
        return out

    def pages(self, window, graphic=None) -> dict:
        rows = []
        for name, widget in self._navWidgets(window).items():
            kind, value, options = self._navValue(widget)
            rows.append({'control': name, 'kind': kind, 'value': value, 'options': options})
        return {'window': window, 'controls': rows}

    def selectPage(self, window, control, value, graphic=None) -> dict:
        from PySide6.QtWidgets import (QAbstractButton, QComboBox, QLineEdit, QListWidget, QTabBar,
                                       QTabWidget)
        from foamflow.commands.errors import NotFound, ValidationFailed, FieldError
        widget = self._navWidgets(window).get(control)
        if widget is None:
            raise NotFound(f'the {window} window shows no {control}', field='control', reason='unknown_control',
                           id=str(control))

        def bad(text):
            return ValidationFailed(text, errors=[FieldError('value', 'not_a_choice', text, reason='not_in_choices')])
        kind, _now, options = self._navValue(widget)
        if kind in ('tabs', 'choice', 'list'):
            index = value if isinstance(value, int) and not isinstance(value, bool) else (
                options.index(str(value)) if str(value) in options else -1)
            if not 0 <= index < len(options):
                raise bad(f'{value!r} is not one of {options}')
            if isinstance(widget, (QTabWidget, QTabBar, QComboBox)):
                widget.setCurrentIndex(index)
            elif isinstance(widget, QListWidget):
                widget.setCurrentRow(index)
        elif kind == 'text' and isinstance(widget, QLineEdit):
            widget.setText('' if value is None else str(value))
        elif kind == 'flag' and isinstance(widget, QAbstractButton):
            if not isinstance(value, bool):
                raise bad(f'{control} takes true or false')
            if widget.isCheckable():
                widget.setChecked(value)
        kind, now, options = self._navValue(widget)
        return {'window': window, 'control': control, 'value': now}

    def histogram(self, window, graphic=None) -> dict:
        from PySide6.QtWidgets import QWidget
        from foamflow.commands.errors import PreconditionFailed
        root = self._window(window)
        found = root.findChildren(QWidget, 'cmapHistogram')
        shown = [w for w in found if w.isVisible()]
        if not (shown or found):
            raise PreconditionFailed(f'the {window} window shows no histogram', reason='no_histogram')
        h = (shown or found)[0]
        rng = getattr(h, '_range', None)
        return {'counts': [int(c) for c in h.counts()], 'edges': [float(e) for e in getattr(h, '_edges', [])],
                'range': None if rng is None else [float(rng[0]), float(rng[1])]}

    def pressEditorButton(self, control, graphic=None) -> dict:
        from PySide6.QtWidgets import QPushButton
        from foamflow.commands.errors import NotFound, PreconditionFailed
        root = self._window('graphic_editor')
        buttons = root.findChildren(QPushButton, control)
        shown = [b for b in buttons if b.isVisible()] or buttons
        if not shown:
            raise NotFound(f'the graphic editor shows no {control}', field='control', reason='unknown_control',
                           id=str(control))
        if not shown[0].isEnabled():
            raise PreconditionFailed(f'{control} is disabled', reason='disabled')
        shown[0].click()
        return {'control': control}

    # -- results.graphic_view.display_list_set (the display list's pill and pin)
    def setDisplayList(self, open=None, pinned=None, graphic=None) -> dict:
        from PySide6.QtWidgets import QApplication
        from foamflow.commands.errors import PreconditionFailed
        lists = [w for w in QApplication.allWidgets() if type(w).__name__ == 'DisplayList']
        shown = [w for w in lists if w.isVisible()] or lists
        if not shown:
            raise PreconditionFailed('no display list is shown', reason='no_display_list')
        dl = shown[0]
        if pinned is not None:
            dl.setPinned(bool(pinned))
        if open is not None:
            dl.setOpen(bool(open))
        return {'open': bool(dl.isOpen()), 'pinned': bool(dl.isPinned())}


NAV_CONTROLS = ('cmapSections', 'qt_tabwidget_tabbar', 'fieldSearch', 'results.graphicEditor.item',
                'results.graphicEditor.search', 'results.graphicEditor.showAdvanced', 'results.graphicEditor.tabs')

_GRAPHIC_VIEWS = GraphicViewsProvider()


# FF-0743: the results.graphic_view.* operations name a display item by its
# SCAFFOLD uuid (as their parameters say); ``_controls`` is keyed by the
# display uuid _createDisplayControl draws, so every lookup and every result
# goes through this key.
def _scaffoldKey(uid, control) -> str:
    item = getattr(control, 'displayItem', None)
    scaffold = getattr(item, 'scaffoldUuid', None)
    return str(uid if scaffold is None else scaffold)


# FF-0751: the dpm particle and track legends (particles_panel._attachBar) join
# the legend stack and the theme text colour like every other legend on the
# canvas.
def _particleBarEntries(view) -> list:
    from foamflow.view.results.graphics.particles_panel import ITEM_KEY, TRACKS_KEY
    scene = getattr(view, '_sceneManager', None)
    out = []
    if scene is None:
        return out
    from foamflow.view.results.graphics.overlay_parts import split
    others = [k for k in getattr(scene, 'items', dict)() if split(k)[0] and split(k)[1] in (ITEM_KEY, TRACKS_KEY)]
    for key in (ITEM_KEY, TRACKS_KEY, *others):
        item = scene.item(key)
        bar = getattr(item, 'scalarBarActor', None) if item is not None else None
        if bar is not None:
            out.append(((key,), bar))
    return out


def _restackOnNewParticleBars(view) -> None:
    """Before a render: restack once when the set of particle bars changed
    (built, rebuilt or removed by applyParticleOptions)."""
    from foamflow.view.results.graphics import legends_on_view
    now = legends_on_view.state(view)
    if now != getattr(view, '_legendState', ()):
        view._legendState = now
        view._restackScalarBars()


def _attachGraphicViews():
    from foamflow.commands.shell import host as _host
    _host.attach('results_graphic', _GRAPHIC_VIEWS)


_attachGraphicViews()


from foamflow.commands.results_graphics import rules as _gfxRules  # noqa: E402


# S6Bc: results.graphic_view.time_step (the clock's step buttons and slider,
# by value), and the display list's selection as results.graphic_view.items_select
# with a project open. The operation's own selection changes re-enter the slot
# while it runs; they take the slot's own path (highlight, refresh).
def _timeStep(self, action, index=None, graphic=None) -> dict:
    from foamflow.commands.errors import FieldError, ValidationFailed
    _view, controller = self._controller(graphic)
    if action == 'index':
        count = int(controller.count())
        if not 0 <= int(index) < max(1, count):
            raise ValidationFailed(errors=[FieldError('index', 'out_of_range',
                                                      f'index must be within 0..{max(0, count - 1)}')])
        try:
            from foamflow.base.render.time_cache import cancelPrefetch
            cancelPrefetch()
        except Exception:       # noqa: BLE001 - as the slider's slot: logged, the step still runs
            logger.exception('failed to cancel time prefetch')
        controller.setIndex(int(index))
    else:
        getattr(controller, action)()
    return self._playback(controller)


GraphicViewsProvider.timeStep = _timeStep


def _selectionGraphic(view):
    from foamflow.commands import session
    from foamflow.commands.shell import host
    from foamflow.coredb import coredb
    try:
        g = getattr(view, '_graphic', None)
        if g is None or not coredb.loaded() or session().depth:
            return None
        if host.attached('results_graphic') is not _GRAPHIC_VIEWS or _GRAPHIC_VIEWS.view(str(g.uuid)) is not view:
            return None
        return str(g.uuid)
    except Exception:       # noqa: BLE001 - no view shows the graphic
        return None


def _selectedItemsChangedRouted(self):
    graphic = _selectionGraphic(self)
    if graphic is None:
        return VisualReportView._selectedItemsChangedLocal(self)
    from foamflow.commands import execute
    scaffolds = [_scaffoldKey(uid, control) for uid, control in self._controls.items() if control.isSelected()]
    res = execute('results.graphic_view.items_select', {'scaffolds': scaffolds, 'graphic': graphic})
    if not res['ok']:
        _tellRefused('results.graphic_view.items_select', res['error'], logger)
    # the highlight follows the selection the operation left (an empty selection
    # it set emits no change of its own)
    return VisualReportView._selectedItemsChangedLocal(self)


VisualReportView._selectedItemsChangedLocal = VisualReportView._selectedItemsChanged
_selectedItemsChangedRouted.__name__ = '_selectedItemsChanged'
_selectedItemsChangedRouted.__qualname__ = 'VisualReportView._selectedItemsChanged'
_selectedItemsChangedRouted.__wrapped__ = VisualReportView._selectedItemsChangedLocal
VisualReportView._selectedItemsChanged = _selectedItemsChangedRouted


# FF-0511 (2026-11-21; module tail): a refusal of the routed slots above that call ``execute`` (or
# ``call_async``) themselves is told through the main window's one refusal notice
# (commands.shell.host.refused, FF-0468), which also logs it; it reached only the debug log.
# Appended so no cited line moves (FF-H712).
def _tellRefused(op, error, log=None):
    from foamflow.commands.shell import host as _refusalHost
    return _refusalHost.refused(op, error, log)


# ==== R11.14 A2.5 (FF-1115h): a time change keeps its picture =================
# Appended so no register-cited line above moves (FF-H712).
# The new time's data is read and applied graphic by graphic, with control
# updates (and filters) in between; each step used to ask for a frame, so the
# canvas showed some layers at the new time and others at the old one, and the
# interaction style could draw a half-built scene.  Now the canvas holds its
# picture (RenderingWidget.keepPicture) for the whole change and draws the new
# time once, complete.  A superseded or cancelled change lets go the same way.
import contextlib as _a25contextlib  # noqa: E402

_applyGlobalGraphicTimeLocal = VisualReportView._applyGlobalGraphicTime


async def _applyGlobalGraphicTimeKeepingPicture(self, timeValue) -> str:
    view = getattr(self, '_view', None)
    keep = getattr(view, 'keepPicture', None)
    holder = keep() if callable(keep) else _a25contextlib.nullcontext()
    with holder:
        return await _applyGlobalGraphicTimeLocal(self, timeValue)


_applyGlobalGraphicTimeKeepingPicture.__wrapped__ = _applyGlobalGraphicTimeLocal
_applyGlobalGraphicTimeKeepingPicture.__name__ = '_applyGlobalGraphicTime'
_applyGlobalGraphicTimeKeepingPicture.__qualname__ = 'VisualReportView._applyGlobalGraphicTime'
_applyGlobalGraphicTimeKeepingPicture.__doc__ = _applyGlobalGraphicTimeLocal.__doc__
VisualReportView._applyGlobalGraphicTime = _applyGlobalGraphicTimeKeepingPicture
# ==== end of the R11.14 A2.5 block ==========================================


# ==== R11.14 win tail block: server-mode answers of the viewport API ====
def _serverMode() -> bool:
    """volume_ops runs in the data server (R11.14 switch); local mode keeps every sync answer."""
    from foamflow.volume_ops import client
    return client.serverActive()


def _serverVolume(dataset) -> bool:
    """``dataset`` is a volume held by the data server: its lookups answer later."""
    if not _serverMode():
        return False
    from foamflow.volume_ops import VolumeRef, client
    return isinstance(dataset, VolumeRef) and client.isRemote(dataset)


# ==== R11.14 win tail block: the volume panel's sync may answer later (lane flow) ====
# ``volume_panel.syncVolume(view)`` returns a bool (local mode, as before) or an awaitable (server mode:
# ``volume.image`` is a data-server request).  The report update awaits it; a restore spawns it and
# draws when it lands.  Appended so no register-cited line moves.
async def _p4ReportUpdatedAnySync(self, uuid):
    import inspect as _inspect
    await _p4ReportUpdatedBase(self, uuid)
    before = getattr(self, '_p4Volume', None)
    drawn = _p4vol.syncVolume(self)
    if _inspect.isawaitable(drawn):
        await drawn
    if getattr(self, '_p4Volume', None) is not before:
        self._view.refresh()


def _p4RestoreAnySync(self):
    import inspect as _inspect
    _p4RestoreBase(self)
    try:
        drawn = _p4vol.syncVolume(self)
    except Exception:   # never block view construction on restore
        logging.getLogger(__name__).exception('volume restore failed')
        return
    if not _inspect.isawaitable(drawn):
        return

    async def landed():
        try:
            if await drawn:
                self._view.refresh()
        except Exception:   # noqa: BLE001 - a failed volume leaves the scene as it is
            logging.getLogger(__name__).exception('volume restore failed')
    from foamflow.core_utils import tasks as _tasks
    try:
        _tasks.spawn(landed(), owner=self, name='volume restore', report=False)
    except RuntimeError:    # no event loop (scripts, tests): nothing can await it
        drawn.close() if hasattr(drawn, 'close') else None


_p4ReportUpdatedAnySync.__name__ = '_reportUpdated'
_p4RestoreAnySync.__name__ = 'restoreSceneItems'
VisualReportView._reportUpdated = _p4ReportUpdatedAnySync
VisualReportView.restoreSceneItems = _p4RestoreAnySync


# ==== R11.17 v3 tail block (FF-1119g): a plane that cuts no cell is said so ====
# A plane surface of the shown graphic whose cut has no point is told to the user (the
# notice toast and Notifications list) with the mesh bounds, once per graphic, plane and
# position; the view itself shows only the mesh and a 0 .. 1 legend for it. Checked after
# the controls are built, a scaffold is updated, the report is updated and an item is added.
# Appended so no register-cited line moves.
def _tellEmptyPlaneCuts(self) -> None:
    graphic = getattr(self, '_graphic', None)
    if graphic is None:
        return
    try:
        from foamflow.base.scaffold import plane_cut
        from foamflow.services.results.results_service import ResultsService
        from foamflow.view.results.graphics import results_notice
        from foamflow.view.results.workspace import empty_cut_notice
        records = plane_cut.emptyPlaneCuts(graphic); empty_cut_notice.sync(self, records)  # RG-149  # noqa: E702
        for record in records:
            if ResultsService.instance().notice_once(plane_cut.noticeKey(graphic, record)):
                results_notice.tell(f"Graphic '{graphic.name}', surface '{record['name']}': "
                                    f"{record['reason']}", self)
    except Exception:       # noqa: BLE001 - the check never blocks the view
        logging.getLogger(__name__).debug('empty plane check failed', exc_info=True)


_v3BuildGraphicControlsBase = VisualReportView._buildGraphicControls
_v3ScaffoldUpdatedBase = VisualReportView._scaffoldUpdated
_v3ReportUpdatedBase = VisualReportView._reportUpdated
_v3DisplayItemAddedBase = VisualReportView._displayItemAdded


def _v3BuildGraphicControls(self, graphic, *, fit=False) -> None:
    _v3BuildGraphicControlsBase(self, graphic, fit=fit)
    self._tellEmptyPlaneCuts()


async def _v3ScaffoldUpdated(self, uuid):
    await _v3ScaffoldUpdatedBase(self, uuid); await _updateOtherDrawings(self, uuid)
    self._tellEmptyPlaneCuts()


async def _v3ReportUpdated(self, uuid):
    await _v3ReportUpdatedBase(self, uuid)
    self._tellEmptyPlaneCuts()


async def _v3DisplayItemAdded(self, scaffoldUuid):
    await _v3DisplayItemAddedBase(self, scaffoldUuid)
    self._tellEmptyPlaneCuts()


for _v3fn, _v3base in ((_v3BuildGraphicControls, _v3BuildGraphicControlsBase),
                       (_v3ScaffoldUpdated, _v3ScaffoldUpdatedBase),
                       (_v3ReportUpdated, _v3ReportUpdatedBase),
                       (_v3DisplayItemAdded, _v3DisplayItemAddedBase)):
    _v3fn.__wrapped__ = _v3base
    _v3fn.__name__ = _v3base.__name__
VisualReportView._tellEmptyPlaneCuts = _tellEmptyPlaneCuts
VisualReportView._buildGraphicControls = _v3BuildGraphicControls
VisualReportView._scaffoldUpdated = _v3ScaffoldUpdated
VisualReportView._reportUpdated = _v3ReportUpdated
VisualReportView._displayItemAdded = _v3DisplayItemAdded


import weakref  # noqa: E402
from foamflow.base.graphic import graphics_db  # noqa: E402

# R11.26: the open views, for the graphics that are not on screen when a surface moves (graphics_db._surfaceMoved).
_OPEN_VIEWS = weakref.WeakSet()
_connectSignalsSlotsUnlisted = VisualReportView._connectSignalsSlots


def _connectSignalsSlotsListed(self):
    _connectSignalsSlotsUnlisted(self)
    _OPEN_VIEWS.add(self)


def _drawnItems(surface: UUID) -> set:
    out = set()
    for view in list(_OPEN_VIEWS):
        control = view._controls.get(view._scaffold2displayControl.get(surface))
        if control is not None:
            out.add(id(control.displayItem))
    return out


VisualReportView._connectSignalsSlots = _connectSignalsSlotsListed
graphics_db.drawnItems = _drawnItems


#: ``point -> bool``: the right-click is on a surface sheet, whose own menu opens (workspace.pick_to_select).
sheetUnder = None
_showContextMenuOnGraphics = VisualReportView._showContextMenuOnRenderingView


def _showContextMenuUnlessSheet(self, pos):
    from foamflow.view.results.graphics import legends_on_view
    legend = legends_on_view.hit(self, pos)
    if legend is not None and legend.graphic is not None:
        self._legendMenu = legends_on_view.legendMenu(self, legend)
        self._legendMenu.popup(self._view.mapToGlobal(pos))
    elif sheetUnder is None or not sheetUnder(pos):
        _showContextMenuOnGraphics(self, pos)


VisualReportView._showContextMenuOnRenderingView = _showContextMenuUnlessSheet


def _legendFonts(bar) -> None:
    """The first legend's fonts on every other one (they were in VTK's bold italic Arial)."""
    for look, name, size in ((bar.GetTitleTextProperty(), 'Pretendard-Bold.ttf', 15),
                             (bar.GetLabelTextProperty(), 'PretendardVariable.ttf', 13)):
        look.SetFontFamily(VTK_FONT_FILE)
        look.SetFontFile(str(resource.file(name)))
        look.SetFontSize(size)
        look.BoldOff()
        look.ItalicOff()
        look.ShadowOff()


# ---- R11.26: the eye of a graphic (RG-53/54/110/122) and one reset for a closed project (RG-128) ---- #
def _controlsOf(view, uid) -> list:
    return [c for c in view._controls.values() if getattr(c, 'graphicUuid', None) == uid]


def _viewGraphic(view, uid):
    if view._graphic is not None and view._graphic.uuid == uid:
        return view._graphic
    return view._overlayGraphics.get(uid)


def _setGraphicShown(self, uid, shown: bool) -> bool:
    """The one switch of a graphic: faces, arrows, lines, particles, labels and legend together. Writes the eye into
    the graphic; the caller saves it."""
    from foamflow.view.results.graphics import graphic_eye
    graphic = _viewGraphic(self, uid)
    if graphic is None:
        return False
    graphic_eye.setShown(graphic, shown)
    self.syncGraphicShown(uid)
    return True


def _graphicShown(self, uid) -> bool:
    from foamflow.view.results.graphics import graphic_eye
    graphic = _viewGraphic(self, uid)
    return graphic is not None and self._graphicLegendVisible.get(uid) is not None and graphic_eye.isShown(graphic)


def _syncGraphicShown(self, uid) -> None:
    """Draw ``uid`` as its eye says (after the eye was written into the graphic)."""
    from foamflow.view.results.graphics import graphic_eye
    graphic = _viewGraphic(self, uid)
    if graphic is None:
        return
    for control in _controlsOf(self, uid):
        graphic_eye.sync(control)
        control._updateColorColumn()
    self._drawMissingParts(uid)
    if not (graphic_eye.hasSceneParts(graphic) or graphic_eye.hasParticles(graphic)):
        pass
    elif graphic is self._graphic:
        _syncParticles(self, graphic, self._sceneManager)
        graphic_eye.syncScene(graphic, self._sceneManager)
    else:
        from foamflow.view.results.graphics import overlay_parts
        _syncParticles(self, graphic, overlay_parts.layer(self, uid))
        graphic_eye.syncScene(graphic, overlay_parts.layer(self, uid))
    self._graphicLegendVisible[uid] = True
    self.__dict__.get('_sceneHidden', set()).discard(uid)
    applyLegendVisibility(self, graphic)
    _rescaleGroup(self, graphic)
    self._restackScalarBars()
    self._view.refresh()


def _rescaleGroup(view, graphic) -> None:
    """A shared scale covers the shown members: one more or one less changes the range."""
    from foamflow.base.graphic import colour_sharing
    from foamflow.view.results.graphics.colormap_view_hooks import viewGraphics
    if graphic is not None and colour_sharing.groupOf(graphic):
        primary = getattr(getattr(view, '_graphic', None), 'uuid', None)
        for member in colour_sharing.members(graphic, viewGraphics(view)):
            if member.uuid == primary or member.uuid in view._graphicLookupTables:   # RG-206: only those still drawn here
                view._updateLookupTable(member)


def _drawMissingParts(self, uid) -> None:
    """Arrows or lines of a graphic that was opened with its eye off are built now."""
    from foamflow.core_utils import tasks
    from foamflow.view.results.graphics import graphic_eye
    for control in _controlsOf(self, uid):
        if hasattr(control, '_displayItem') and graphic_eye.missingParts(control):
            try:
                running = [t for t in self.__dict__.get('_partTasks', []) if not t.done()]
                self._partTasks = running + [tasks.spawn(control.executePipeline(), owner=self,
                                                         name='draw the parts of a graphic')]
            except RuntimeError:        # no event loop: the next pipeline run draws them
                logger.debug('no event loop to draw the missing parts', exc_info=True)


def _drawOverlayParts(view, graphic) -> None:
    from foamflow.view.results.graphics import overlay_parts
    overlay_parts.draw(view, graphic)


def _clearOverlayParts(view, uid) -> None:
    from foamflow.view.results.graphics import overlay_parts
    overlay_parts.clear(view, uid)


async def _retimeOverlayParts(view) -> None:
    from foamflow.view.results.graphics import overlay_parts
    await overlay_parts.retime(view)


def _syncParticles(view, graphic, scene) -> None:
    from foamflow.view.results.graphics import graphic_eye
    from foamflow.view.results.graphics.particles_panel import ITEM_KEY, TRACKS_KEY, applyParticleOptions
    if not graphic_eye.hasParticles(graphic):
        return
    if (scene.item(ITEM_KEY) is not None, scene.item(TRACKS_KEY) is not None) == graphic_eye.particleParts(graphic):
        return
    from foamflow.services.results import result_files
    try:
        applyParticleOptions(graphic, scene, result_files.case_root())
    except Exception:   # noqa: BLE001 - a missing particle file never stops the eye
        logger.warning('particles could not follow the eye', exc_info=True)


def _resetForClosedProject(self) -> None:
    """Nothing of the closed project stays on the persistent canvas."""
    from foamflow.view.results.graphics import particles_panel
    if self._graphic is not None:
        self.unbindGraphic()
    particles_panel.detachLegends(self._sceneManager)
    self.clearBaseMesh(refresh=False)
    self._sceneManager.setParallelProjection(False)
    self._view._applyThemeBackground()
    for name in ('_legendFront', '_sceneHidden', '_legendSuffix', '_legendSignature', '_legendState'):
        self.__dict__.pop(name, None)
    self._restackScalarBars()
    self._view.refresh()


VisualReportView.setGraphicShown = _setGraphicShown
VisualReportView.graphicShown = _graphicShown
VisualReportView.syncGraphicShown = _syncGraphicShown
VisualReportView._drawMissingParts = _drawMissingParts
VisualReportView.resetForClosedProject = _resetForClosedProject


def _installLegendClicks(view) -> None:
    from foamflow.view.results.graphics import legends_on_view
    legends_on_view.install(view)


# R11.26: the case/time stamp takes the same colour as the legend texts, so it reads on any background.
_legendTextColourOnly = VisualReportView._applyLegendTextColour


def _legendAndStampTextColour(self, *args) -> None:
    _legendTextColourOnly(self, *args)
    try:
        scene_tools.tintStamp(self, legend_layout.textColourFor(self._view.renderer().GetBackground()))
    except Exception:   # noqa: BLE001 - a text colour never stops a render
        logger.debug('stamp text colour not applied', exc_info=True)


VisualReportView._applyLegendTextColour = _legendAndStampTextColour


# R11.26 RG-71: one editor. The right-click windows that repeated the graphic editor open it on the matching tab.
def _installOneEditor() -> None:
    from foamflow.view.results.workspace import page_layout
    page_layout.installOnView(VisualReportView)


_installOneEditor()


def _isOwnRow(view, actor) -> bool:
    """``actor`` is a part of a graphic on the view; the case walls and marks are not: they give the scene menu."""
    try:
        return UUID(actor.GetObjectName()) in view._controls
    except (ValueError, TypeError):
        return False


async def _updateOtherDrawings(view, uuid) -> None:
    """A changed surface is redrawn by every graphic on the view that uses it: ``_scaffold2displayControl`` knows
    only the first graphic's, so a second graphic kept the old plane."""
    if _SUPPRESSED_SCAFFOLD_UPDATES.get(uuid, 0) > 0:
        return
    own = view._scaffold2displayControl.get(uuid)
    scaffold = ScaffoldsDB().findScaffold(uuid)
    if scaffold is None:
        return
    drawn = False
    for did, control in list(view._controls.items()):
        item = getattr(control, 'displayItem', None)
        mesh = getattr(getattr(control, '_graphic', None), 'polyMesh', None)
        if did == own or mesh is None or getattr(item, 'scaffoldUuid', None) != uuid:
            continue
        item.dataSet = await scaffold.getDataSet(mesh)
        if view._controls.get(did) is control:          # still on the view after the cut
            await control.updateScaffoldInfo()
            drawn = True
    if drawn:
        view._view.refresh()


# RG-158 (R11.26): a graphic opens at the latest time. Added to a view whose time bar stands at another
# time it kept its own: two times in one picture, one of them unlabelled.
def _followShownTime(view, graphic) -> None:
    """Bring a graphic just added to ``view`` to the time the view shows."""
    active = getattr(view, '_graphic', None)
    shown = getattr(active, 'time', None)
    if not isinstance(shown, str) or not isinstance(getattr(graphic, 'time', None), str) or graphic.time == shown:
        return
    from foamflow.core_utils import tasks
    uid = graphic.uuid

    async def follow():
        previous, graphic.time = graphic.time, shown
        await _readGraphicAtTime(graphic, previous)
        if view._overlayGraphics.get(uid) is not graphic or graphic.time != shown:
            return          # taken off the view, or the bar moved on meanwhile
        for did in tuple(view._overlayGraphicControls.get(uid, ())):
            control = view._controls.get(did)
            if control is not None:
                await control.updateScaffoldInfo()
        view._updateLookupTable(graphic)
        _drawOverlayParts(view, graphic)
        view._view.refresh()

    tasks.spawn(follow(), owner=view, name='added graphic follows the shown time')
