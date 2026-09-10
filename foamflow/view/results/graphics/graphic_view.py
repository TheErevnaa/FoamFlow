#!/usr/bin/env python
# -*- coding: utf-8 -*-

from uuid import UUID, uuid4

from PySide6.QtGui import QAction, QColor

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QColorDialog, QHeaderView, QMenu, QToolButton,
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
from foamflow.view.results.graphics.display_item_dialog import DisplayItemDialog
from foamflow.view.results.graphics.scalar_bar_widget import ScalarBarWidget
from foamflow.view.widgets.rendering_view import RenderingView
from foamflow.base.render.scene import SceneManager
from foamflow.base.render import exporters as rexporters
from foamflow.view.results.graphics.pathlines_panel import PathlinesPanel
from foamflow.view.results.graphics.particles_panel import ParticlesPanel, applyParticleOptions
from foamflow.view.results.graphics.vectors_panel import VectorsPanel
from foamflow.view.results.graphics.filters_panel import FiltersPanel
from foamflow.view.results.graphics import scene_tools
from foamflow.view.results.graphics.time_toolbar import TimeToolbar

from resources import resource

from widgets.overlay_frame import OverlayFrame

from foamflow.view.results.graphics.display_control import ColorMode, DisplayMode, DisplayControl, Column
from widgets.progress_dialog import ProgressDialog


VTK_ORIENT_HORIZONTAL = 0
VTK_ORIENT_VERTICAL   = 1


class VisualReportView(RenderingView):
    """Persistent Results canvas with a rebindable active Graphic.

    ``graphic`` is optional so the canvas can exist as soon as a mesh exists;
    no synthetic Graphic/database row is required.  The VTK render window,
    camera and base-mesh actors live for the lifetime of this widget.
    """

    def renderingMode(self):
        # The Rendering Mode combobox is removed in __init__, but the Setup
        # MeshModel binds to this canvas via app.renderingView and still
        # queries the mode; report the Setup default instead of crashing.
        from foamflow.mesh.mesh_model import DisplayMode as MeshDisplayMode
        return MeshDisplayMode.DISPLAY_MODE_SURFACE_EDGE

    def __init__(self, parent: QWidget, graphic: Graphic | None = None):
        super().__init__(parent)

        # To Remove RenderingMode tool menu, which is not used in Visual Report
        layout = self._ui.renderingMode.parentWidget().layout()
        layout.removeWidget(self._ui.renderingMode)

        # Remove the combobox for "Rendering Mode"
        self._ui.renderingMode.setParent(None)  # type: ignore
        self._ui.renderingMode = None           # type: ignore

        self._dialog = None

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

        actor: vtkScalarBarActor = self._colormap.GetScalarBarActor()
        actor.SetLookupTable(self._lookupTable)
        actor.UnconstrainedFontSizeOn()

        actor.SetTitle(graphic.fieldDisplayName if graphic is not None else '')
        actor.SetLabelFormat('%-#6.5g')  # VTK default is "%-#6.3g". Now change the number of significant digits to "5"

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
            self._colormap.On()

        self._graphic = graphic

        # R1-T4: SceneManager wraps the existing renderer; typed display
        # items, annotations, repeats and backgrounds are managed through it.
        self._sceneManager = SceneManager(self._view.renderer(), self._view.interactor())
        from foamflow.view.results.graphics import interactor_styles
        interactor_styles.applyPreset(self._view, interactor_styles.currentPreset())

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

    def _connectSignalsSlots(self):
        if not self._commonSignalsConnected:
            self._treeWidget.customContextMenuRequested.connect(self._showContextMenu)
            self._treeWidget.itemSelectionChanged.connect(self._selectedItemsChanged)
            self._view.customContextMenuRequested.connect(self._showContextMenuOnRenderingView)
            self._view.actorPicked.connect(self._actorPicked)

            self._opacityDialog.accepted.connect(self._opacityChanged)
            self._colorDialog.accepted.connect(self._colorChanged)
            ScaffoldsDB().scaffoldUpdated.asyncConnect(self._scaffoldUpdated)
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
            self._commonSignalsConnected = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._overlayFrame.updateGeometry()

    def closeEvent(self, event):
        if getattr(self, '_clipWidgetController', None) is not None:
            self._clipWidgetController.off()
        self._closeDisplayControls()
        self.clearBaseMesh()
        self._disconnectSignalsSlots()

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
        for key in tuple(self._sceneManager.items()):
            self._sceneManager.removeItem(key)
        self._sceneManager.clearTextAnnotations()
        self._sceneManager.setTimeStamp(None)
        self._sceneManager.showScaleRuler(False)
        self._sceneManager.setLogoOverlay(None)
        self._sceneManager.setLayout('1')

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
        self._colormap.On()
        self._restackScalarBars()
        if fit:
            self._view.fitCamera()
        else:
            self._view.refresh()

    def bindGraphic(self, graphic: Graphic) -> bool:
        """Rebind the persistent render window without changing its camera."""
        if graphic is None:
            return False
        if self._graphic is graphic or (
                self._graphic is not None
                and getattr(self._graphic, 'uuid', None) == getattr(graphic, 'uuid', None)):
            self.clearOverlays()
            return True
        camera = self.serializeCamera()
        toolbar = getattr(self, '_timeToolbar', None)
        if toolbar is not None:
            toolbar.close()
            toolbar.deleteLater()
            self._timeToolbar = None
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
        return True

    def unbindGraphic(self) -> None:
        camera = self.serializeCamera()
        toolbar = getattr(self, '_timeToolbar', None)
        if toolbar is not None:
            toolbar.close()
            toolbar.deleteLater()
            self._timeToolbar = None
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
        lookupTable = lookupTable or self._graphicLookupTables.get(
            graphic.uuid, self._lookupTable)
        levels = graphic.numberOfLevels

        actor = scalarBarActor
        if actor is None and graphic is self._graphic:
            actor = self._colormap.GetScalarBarActor()
        from foamflow.base.graphic import props_xml as _props
        title = _props.getStr(graphic.renderOptions, 'colormap.title',
                              graphic.fieldDisplayName)
        if actor is not None:
            actor.SetLookupTable(lookupTable)
            actor.SetTitle(f'{graphic.name} : {title}\n')
            actor.SetMaximumNumberOfColors(levels)
            actor.SetNumberOfLabels(_props.getInt(
                graphic.renderOptions, 'colormap.labels', 5))
            actor.SetLabelFormat(_props.getStr(
                graphic.renderOptions, 'colormap.format', '%-#6.5g'))

        representation = (self._colormap.GetScalarBarRepresentation()
                          if graphic is self._graphic else None)
        orientation = _props.getStr(
            graphic.renderOptions, 'colormap.orientation', 'horizontal')
        if representation is not None and orientation == 'vertical':
            representation.SetOrientation(VTK_ORIENT_VERTICAL)
            representation.SetPosition(
                _props.getFloat(graphic.renderOptions, 'colormap.x', 0.88),
                _props.getFloat(graphic.renderOptions, 'colormap.y', 0.15))
            representation.SetPosition2(
                _props.getFloat(graphic.renderOptions, 'colormap.w', 0.08),
                _props.getFloat(graphic.renderOptions, 'colormap.h', 0.7))
        elif representation is not None:
            representation.SetOrientation(VTK_ORIENT_HORIZONTAL)
            representation.SetPosition(
                _props.getFloat(graphic.renderOptions, 'colormap.x', 0.35),
                _props.getFloat(graphic.renderOptions, 'colormap.y', 0.03))
            representation.SetPosition2(
                _props.getFloat(graphic.renderOptions, 'colormap.w', 0.3),
                _props.getFloat(graphic.renderOptions, 'colormap.h', 0.1))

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

        # R5-T1 (partial): imported ParaView preset overrides the scheme
        self._applyImportedColormap(graphic, lookupTable)

        # R3-T2: log scale (renderOptions 'colormap.log'), guarded to
        # strictly-positive ranges
        if _props.getBool(graphic.renderOptions, 'colormap.log'):
            tableRange = lookupTable.GetTableRange()
            if tableRange[0] > 0:
                lookupTable.SetScaleToLog10()
            else:
                lookupTable.SetScaleToLinear()
        else:
            lookupTable.SetScaleToLinear()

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

        def _rgba(key, default):
            color = QColor(_props.getStr(graphic.renderOptions, key, default))
            if not color.isValid():
                color = QColor(default)
            r, g, b, a = color.getRgbF()
            return r, g, b, a

        lookupTable.SetAboveRangeColor(
            *_rgba('colormap.aboveColor', '#00000000'))
        lookupTable.SetBelowRangeColor(
            *_rgba('colormap.belowColor', '#00000000'))

        # White for NaN Value, for missing fields in Solid Region for example
        # Transparent value of 0.5 might be better
        # But it did not work well on OpenGL
        lookupTable.SetNanColor(1, 1, 1, 1)

        if graphic.useCustomRange:
            lookupTable.SetTableRange(
                float(graphic.customRangeMin), float(graphic.customRangeMax))
        else:
            lookupTable.SetTableRange(graphic.rangeMin, graphic.rangeMax)

        if (graphic.clipToRange
                or _props.getBool(graphic.renderOptions, 'colormap.useAbove')
                or _props.getBool(graphic.renderOptions, 'colormap.useBelow')):
            lookupTable.UseAboveRangeColorOn()
            lookupTable.UseBelowRangeColorOn()
        else:
            lookupTable.UseAboveRangeColorOff()
            lookupTable.UseBelowRangeColorOff()

        lookupTable.Build()

    async def _scaffoldUpdated(self, uuid: UUID):
        if uuid not in self._scaffold2displayControl:
            return  # Not my scaffold

        scaffold = ScaffoldsDB().getScaffold(uuid)
        dataSet = await scaffold.getDataSet(self._graphic.polyMesh)

        displayUuid = self._scaffold2displayControl[uuid]
        control = self._controls[displayUuid]

        control.displayItem.dataSet = dataSet

        await control.updateScaffoldInfo()

        self._view.refresh()

    async def _reportUpdated(self, uuid: UUID):

        for did in self._controls:
            control = self._controls[did]
            await control.updateScaffoldInfo()

        self._updateLookupTable()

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

        self._menu.exec(pos)

    def _showContextMenu(self, pos):
        self._executeContextMenu(self._treeWidget.mapToGlobal(pos))

    def _showContextMenuOnRenderingView(self, pos):
        #  VTK ignores device pixel ratio and uses real pixel values only
        ratio = app.qApplication.primaryScreen().devicePixelRatio()
        x = pos.x() * ratio
        y = (self._view.height() - pos.y() - 1) * ratio
        actor = self._view.pickActor(x, y)
        if actor:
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
            menu.exec(globalPos)
            return
        menu.addAction(self.tr('Time / Animation...'), self._openTimeToolbar)
        menu.addSeparator()
        menu.addAction(self.tr('Particle Tracks...'), self._openParticlesPanel)
        menu.addAction(self.tr('Zone Surfaces...'), self._openZonesPanel)
        menu.addAction(self.tr('Oil-flow (Wall) Pathlines...'), self._openOilFlowDialog)
        menu.addAction(self.tr('Load streamLine FO Output'), self._loadSetsVtk)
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
                              (self.tr('Gradient'), 'gradient'),
                              (self.tr('White paper'), 'white-paper')):
            bgMenu.addAction(label, lambda pr=preset: self._setBackground(pr))
        stamp = menu.addAction(self.tr('Case / Time Stamp'))
        stamp.setCheckable(True)
        from foamflow.base.graphic import props_xml as _p
        stamp.setChecked(_p.getBool(self._graphic.renderOptions, 'scene.stamp'))
        stamp.toggled.connect(self._toggleStamp)
        mouseMenu = menu.addMenu(self.tr('Mouse Mapping'))
        from foamflow.view.results.graphics import interactor_styles
        currentMousePreset = interactor_styles.currentPreset()
        fluent = mouseMenu.addAction(self.tr('Fluent'))
        fluent.setCheckable(True)
        fluent.setChecked(currentMousePreset == interactor_styles.FLUENT)
        fluent.triggered.connect(lambda: self._setMouseMapping(interactor_styles.FLUENT))
        paraview = mouseMenu.addAction(self.tr('ParaView'))
        paraview.setCheckable(True)
        paraview.setChecked(currentMousePreset == interactor_styles.PARAVIEW)
        paraview.triggered.connect(lambda: self._setMouseMapping(interactor_styles.PARAVIEW))
        menu.addAction(self.tr('Annotations...'), self._openAnnotationsDialog)
        menu.addAction(self.tr('Lights...'), self._openLightsDialog)
        menu.addAction(self.tr('Import ParaView Colormap (.json)...'), self._importColormap)
        logAction = menu.addAction(self.tr('Log-scale Colormap'))
        logAction.setCheckable(True)
        logAction.setChecked(_p.getBool(self._graphic.renderOptions, 'colormap.log'))
        logAction.toggled.connect(self._toggleLogColormap)
        menu.addAction(self.tr('Mirror / Periodic Repeats...'), self._openRepeatsDialog)
        menu.addAction(self.tr('Viewports...'), self._openViewportsDialog)
        menu.addAction(self.tr('Publication Preset'), self._applyPublicationPreset)
        menu.addAction(self.tr('Generate Mesh-Quality Fields'), self._generateMeshQualityFields)
        menu.addSeparator()
        menu.addAction(self.tr('Screenshot...'), self._takeScreenshot)
        menu.exec(globalPos)

    # ---- scene tool slots (R3/R4/R5) --------------------------------- #
    def _openTimeToolbar(self):
        if self._graphic is None:
            return
        if getattr(self, '_timeToolbar', None) is None:
            if getattr(self, '_videoController', None) is None:
                self._videoController = scene_tools.VideoRecordingController(
                    self._view.renderer().GetRenderWindow())
            self._timeToolbar = TimeToolbar(self, self._graphic, self._sceneManager,
                                            self._view.refresh,
                                            self._videoController,
                                            applyTime=self._applyGlobalGraphicTime)
        self._timeToolbar.syncRecordingState()
        self._timeToolbar.show()
        self._timeToolbar.raise_()

    # Public entry points used by the Results workspace (Fluent rework,
    # increment 4): the workspace embeds this view and drives Scene / Animations
    # through these wrappers rather than the right-click menu.
    def openTimeToolbar(self):
        self._openTimeToolbar()

    async def _applyGlobalGraphicTime(self, timeValue) -> None:
        """Apply one time context to every displayed data-backed layer."""
        graphics = []
        if self._graphic is not None:
            graphics.append(self._graphic)
        graphics.extend(self._overlayGraphics.values())
        seen = set()
        for graphic in graphics:
            if graphic.uuid in seen:
                continue
            seen.add(graphic.uuid)
            graphic.time = str(timeValue)
            await graphic.updatePolyMesh()

        # Overlay Graphics deliberately do not subscribe to the active
        # Graphic's instanceUpdated signal. Refresh all controls once after
        # their shared cached timestep has been attached.
        for control in tuple(self._controls.values()):
            await control.updateScaffoldInfo()
        for graphic in graphics:
            lookupTable = self._graphicLookupTables.get(graphic.uuid)
            if lookupTable is None:
                continue
            actor = (self._colormap.GetScalarBarActor()
                     if graphic is self._graphic
                     else self._overlayScalarBars.get(graphic.uuid))
            self._updateLookupTable(graphic, lookupTable, actor)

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

    def serializeCamera(self) -> dict:
        return self._sceneManager.serializeCamera()

    def restoreCamera(self, data: dict):
        self._sceneManager.restoreCamera(data)
        self._view.refresh()

    @qasync.asyncSlot()
    async def _createQIso(self):
        await scene_tools.createVortexIsoSurface(self, self._graphic, 'Q')

    @qasync.asyncSlot()
    async def _createLambda2Iso(self):
        await scene_tools.createVortexIsoSurface(self, self._graphic, 'lambda2')

    @qasync.asyncSlot()
    async def _generateMeshQualityFields(self):
        """R3-T9: checkMesh -writeFields '(nonOrthoAngle skewness aspectRatio)'
        then refresh the reader so the fields are selectable."""
        from PySide6.QtWidgets import QMessageBox
        from foamflow_core.run import runUtility
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.openfoam.openfoam_reader import OpenFOAMReader
        progressDialog = ProgressDialog(self, self.tr('Mesh Quality'), openDelay=500)
        progressDialog.setLabelText(self.tr('Running checkMesh -writeFields ...'))
        progressDialog.open()
        try:
            proc = await runUtility('checkMesh', '-writeFields',
                                    '(nonOrthoAngle skewness aspectRatio)',
                                    '-time', self._graphic.time,
                                    cwd=FileSystem.caseRoot())
            rc = await proc.wait() if hasattr(proc, 'wait') else proc
            if rc not in (0, None):
                raise RuntimeError(self.tr('checkMesh exited with code {}').format(rc))
            async with OpenFOAMReader() as reader:
                await reader.refresh()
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
        self._graphic.saveToCoreDB()
        self._view.refresh()

    def _saveNamedView(self):
        scene_tools.saveNamedView(self, self._graphic, self._sceneManager)

    def _restoreNamedView(self):
        scene_tools.restoreNamedView(self, self._graphic, self._sceneManager,
                                     self._view.refresh)

    def _setBackground(self, preset):
        self._sceneManager.applyBackgroundPreset(preset)
        self._graphic.renderOptions['scene.background'] = preset
        self._graphic.saveToCoreDB()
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
        self._graphic.renderOptions['viewports.layout'] = layout
        self._graphic.renderOptions['viewports.linked'] = 'true' if linked else 'false'
        self._graphic.renderOptions['viewports.matrix'] = json.dumps(matrix)
        self._graphic.saveToCoreDB()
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
        self._sceneManager.applyBackgroundPreset('white-paper')
        self._graphic.renderOptions['scene.background'] = 'white-paper'
        self._graphic.renderOptions['colormap.orientation'] = 'horizontal'
        self._graphic.renderOptions['colormap.x'] = '0.30'
        self._graphic.renderOptions['colormap.y'] = '0.03'
        self._graphic.renderOptions['colormap.w'] = '0.40'
        self._graphic.renderOptions['colormap.h'] = '0.08'
        for control in self._controls.values():
            control.displayItem.edges = True
            control.displayItem.properties['edge.color'] = '#000000'
            control._applyDisplayMode()
        self._graphic.saveToCoreDB()
        self._updateLookupTable()
        self._view.refresh()

    def _toggleStamp(self, on):
        """R5-T2: case + time auto-stamp; updated by the time toolbar."""
        self._graphic.renderOptions['scene.stamp'] = 'true' if on else 'false'
        self._graphic.saveToCoreDB()
        self._updateStamp()
        self._view.refresh()

    def _setMouseMapping(self, preset):
        from foamflow.view.results.graphics import interactor_styles
        interactor_styles.savePreset(preset)
        interactor_styles.applyPreset(self._view, preset)
        self._view.refresh()

    def _updateStamp(self):
        from foamflow.base.graphic import props_xml as propsutil
        if propsutil.getBool(self._graphic.renderOptions, 'scene.stamp'):
            from foamflow.coredb.project import Project
            case = getattr(Project.instance(), 'name', '') or ''
            self._sceneManager.setTimeStamp(f'{case}  t = {self._graphic.time}')
        else:
            self._sceneManager.setTimeStamp(None)

    def _toggleLogColormap(self, on):
        self._graphic.renderOptions['colormap.log'] = 'true' if on else 'false'
        self._graphic.saveToCoreDB()
        self._updateLookupTable()
        self._view.refresh()

    def _openLightsDialog(self):
        """R5-T5: headlight intensity + ambient level."""
        from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QDoubleSpinBox,
                                       QFormLayout)
        from foamflow.base.graphic import props_xml as propsutil
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('Lights'))
        form = QFormLayout(dialog)
        head = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=2.0)
        head.setObjectName('openLightsDialogHead')
        head.setValue(propsutil.getFloat(self._graphic.renderOptions, 'lights.headlight', 1.0))
        form.addRow(self.tr('Headlight intensity'), head)
        ambient = QDoubleSpinBox(decimals=2, minimum=0.0, maximum=1.0)
        ambient.setObjectName('openLightsDialogAmbient')
        ambient.setValue(propsutil.getFloat(self._graphic.renderOptions, 'lights.ambient', 0.0))
        form.addRow(self.tr('Ambient level'), ambient)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._graphic.renderOptions['lights.headlight'] = str(head.value())
        self._graphic.renderOptions['lights.ambient'] = str(ambient.value())
        self._graphic.saveToCoreDB()
        self._applyLights()
        self._view.refresh()

    def _applyLights(self):
        from foamflow.base.graphic import props_xml as propsutil
        renderer = self._view.renderer()
        lights = renderer.GetLights()
        lights.InitTraversal()
        light = lights.GetNextItem()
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
            self, self.tr('Import Colormap'), '', 'ParaView colormap (*.json)')
        if not fileName:
            return
        try:
            with open(fileName, encoding='utf-8') as f:
                data = json.load(f)
            preset = data[0] if isinstance(data, list) else data
            rgbPoints = preset['RGBPoints']
        except Exception as exc:
            QMessageBox.warning(self, self.tr('Import Colormap'),
                                self.tr('Could not read preset: {}').format(exc))
            return
        self._graphic.renderOptions['colormap.imported'] = json.dumps(rgbPoints)
        self._graphic.renderOptions['colormap.importedName'] = str(preset.get('Name', ''))
        self._graphic.saveToCoreDB()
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

    def _loadSetsVtk(self):
        """R2-T7: render streamLine function-object output from
        postProcessing/sets/<name>/<time>/*.vtk as a pathlines item."""
        from PySide6.QtWidgets import QMessageBox
        from foamflow.base.render.sources import SetsVtkSource
        from foamflow.openfoam.file_system import FileSystem
        pp = FileSystem.caseRoot() / 'postProcessing'
        setsDirs = SetsVtkSource.discover(pp)
        if not setsDirs:
            QMessageBox.information(self, self.tr('streamLine Output'),
                                    self.tr('No postProcessing/sets VTK output found.'))
            return
        for setsDir in setsDirs:
            key = f'setsVtk:{setsDir.name}'
            item = SetsVtkSource(setsDir, name=key)
            self._sceneManager.addItem(key, item)
            item.setColorField(getSolverFieldName(self._graphic.field), self._lookupTable)
        self._graphic.renderOptions['setsVtk.enabled'] = 'true'
        self._graphic.saveToCoreDB()
        self._view.refresh()

    def restoreSceneItems(self):
        """Restore typed scene items from renderOptions on project load
        (R2-T14 persistence)."""
        from foamflow.base.graphic import props_xml as propsutil
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.base.graphic import props_xml as propsutil0
        try:
            self._updateStamp()
            self._applyLights()
            bg = self._graphic.renderOptions.get('scene.background')
            if bg:
                self._sceneManager.applyBackgroundPreset(bg)
            if propsutil0.getBool(self._graphic.renderOptions, 'views.parallel'):
                self._sceneManager.setParallelProjection(True)
            if self._graphic.renderOptions.get('viewports.layout'):
                self._applyViewportOptions()
            from foamflow.view.results.graphics.scene_tools import applyRepeatOptions
            if self._graphic.renderOptions.get('repeats.mirror') \
                    or self._graphic.renderOptions.get('repeats.count'):
                applyRepeatOptions(self._graphic, self._sceneManager)
            scene_tools.applyAnnotations(self._graphic, self._sceneManager)
            from foamflow.view.results.graphics.zones_panel import applyZoneOptions
            if self._graphic.renderOptions.get('zones.visible'):
                applyZoneOptions(self._graphic, self._sceneManager)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('scene option restore failed')
        try:
            if self._graphic.renderOptions.get('particles.cloud'):
                applyParticleOptions(self._graphic, self._sceneManager, FileSystem.caseRoot())
            if propsutil.getBool(self._graphic.renderOptions, 'setsVtk.enabled'):
                self._loadSetsVtk()
        except Exception:   # never block view construction on restore
            import logging
            logging.getLogger(__name__).exception('scene item restore failed')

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

    @qasync.asyncSlot()
    async def _colorChanged(self):
        color = self._colorDialog.selectedColor()
        for control in self._selectedControls:
            await control.setActorColor(color)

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
            scalarBar.UnconstrainedFontSizeOn()
            self._graphicLookupTables[uid] = lookupTable
            self._overlayGraphics[uid] = graphic
            self._overlayScalarBars[uid] = scalarBar
            self._graphicLegendVisible[uid] = True
            self._view.renderer().AddActor2D(scalarBar)
            self._updateLookupTable(graphic, lookupTable, scalarBar)
            controls = []
            for scaffoldUuid in graphic.getScaffolds():
                item = graphic.getDisplayItem(scaffoldUuid)
                controls.append(self._createDisplayControl(item, graphic))
            self._overlayGraphicControls[uid] = controls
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
        matched = False
        for control in self._controls.values():
            if getattr(control, 'graphicUuid', None) == graphicUuid:
                control.applySceneDisplay(visible=visible, opacity=opacity)
                matched = True
        if matched:
            self._graphicLegendVisible[graphicUuid] = bool(visible)
            if self._graphic is not None and graphicUuid == self._graphic.uuid:
                if visible and self._legendsVisible:
                    self._colormap.On()
                else:
                    self._colormap.Off()
            actor = self._overlayScalarBars.get(graphicUuid)
            if actor is not None:
                actor.SetVisibility(bool(visible and self._legendsVisible))
            self._restackScalarBars()
            self._view.refresh()
        return matched

    def _removeOverlayLegend(self, uid: UUID) -> None:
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
        if self._graphic is not None:
            primaryVisible = self._graphicLegendVisible.get(
                self._graphic.uuid, True)
            if self._legendsVisible and primaryVisible:
                self._colormap.On()
            else:
                self._colormap.Off()
        for uid, actor in self._overlayScalarBars.items():
            actor.SetVisibility(bool(
                self._legendsVisible
                and self._graphicLegendVisible.get(uid, True)))
        self._restackScalarBars()
        self._view.refresh()

    def _restackScalarBars(self) -> None:
        """Lay out every visible per-object legend without overlap."""
        entries = []
        if (self._graphic is not None and self._legendsVisible
                and self._graphicLegendVisible.get(self._graphic.uuid, True)):
            entries.append(('primary', self._colormap))
        for uid, actor in self._overlayScalarBars.items():
            if (self._legendsVisible
                    and self._graphicLegendVisible.get(uid, True)):
                entries.append((uid, actor))

        for index, (key, scalarBar) in enumerate(entries):
            column = index // 7
            row = index % 7
            x = 0.02 + 0.32 * column
            y = 0.02 + 0.115 * row
            if key == 'primary':
                representation = scalarBar.GetScalarBarRepresentation()
                representation.SetOrientation(VTK_ORIENT_HORIZONTAL)
                representation.SetPosition(x, y)
                representation.SetPosition2(0.29, 0.085)
            else:
                scalarBar.SetOrientationToHorizontal()
                scalarBar.SetPosition(x, y)
                scalarBar.SetWidth(0.29)
                scalarBar.SetHeight(0.085)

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
        self._colorDialog = QColorDialog(self)
        self._displayItemDialog = DisplayItemDialog(self)

        self._showAction: QAction = menu.addAction(self.tr('Show'), self._showActors)
        self._hideAction: QAction = menu.addAction(self.tr('Hide'), self._hideActors)

        self._opacityAction: QAction = menu.addAction(self.tr('Opacity'), self._openOpacityDialog)

        self._colorAction: QAction = menu.addAction(self.tr('Color'), self._openColorDialog)

        self._colorModeMenu: QMenu = menu.addMenu(self.tr('Color Mode'))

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
            self.tr('Pathline Options...'), self._openPathlinesPanel)
        self._vectorsPanelAction: QAction = menu.addAction(
            self.tr('Vector Options...'), self._openVectorsPanel)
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
        panel = PathlinesPanel(self, control.displayItem)
        if panel.exec() == PathlinesPanel.DialogCode.Accepted:
            panel.applyToItem()
            await control.displayItem.markUpdated()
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
                arr = ds.GetPointData().GetArray(getSolverFieldName(self._graphic.field))
                if arr is not None:
                    import numpy as np
                    fieldArray = vtk_to_numpy(arr)
                    if fieldArray.ndim > 1:
                        fieldArray = np.linalg.norm(fieldArray, axis=1)
        except Exception:
            logger.debug('Could not read filter field array', exc_info=True)
        panel = FiltersPanel(self, item, fieldArray)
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
            await item.markUpdated()
            await control.executePipeline()
            if panel.show3dWidget():
                if getattr(self, '_clipWidgetController', None) is None:
                    from foamflow.view.results.graphics.clip_widgets import ClipWidgetController
                    self._clipWidgetController = ClipWidgetController(self._view)
                self._clipWidgetController.showFor(control)
            elif getattr(self, '_clipWidgetController', None) is not None:
                self._clipWidgetController.off()
            self._syncViewports()
            self._view.refresh()

    @qasync.asyncSlot()
    async def _openVectorsPanel(self):
        control = self._selectedControls[0]
        panel = VectorsPanel(self, control.displayItem)
        if panel.exec() == VectorsPanel.DialogCode.Accepted:
            panel.applyToItem()
            await control.displayItem.markUpdated()
            if control.vectorsOn:
                await control.showVectors()
            self._syncViewports()
            self._view.refresh()

    def _exportPathlines(self):
        """R2-T8: write current tracer output to CSV / VTP."""
        from pathlib import Path
        from PySide6.QtWidgets import QFileDialog, QMessageBox
        control = self._selectedControls[0]
        tracer = getattr(control, '_streamTracer', None)
        if tracer is None or tracer.GetOutput() is None:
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
            rexporters.savePolyDataCsv(tracer.GetOutput(), path.with_suffix('.csv'))
        else:
            rexporters.savePolyDataVtp(tracer.GetOutput(), path.with_suffix('.vtp'))

    def _openDisplayItemDialog(self):
        self._displayItemDialog.setDisplayControl(self._selectedControls[0])  # this is for only one item
        self._displayItemDialog.open()
