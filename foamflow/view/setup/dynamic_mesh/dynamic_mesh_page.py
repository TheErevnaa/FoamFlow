#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
from uuid import uuid4, UUID

import qasync

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
                                QGroupBox, QLabel, QLineEdit, QListWidgetItem,
                                QMenu, QPlainTextEdit, QPushButton, QSpinBox,
                                QSizePolicy, QWidget, QVBoxLayout, QHBoxLayout,
                                QMessageBox)

from foamflow.base.dynamic_mesh.dynamic_mesh import (
    MotionType, MoverType, resolveMotionSolverFlavor, resolveMoverType,
)
from foamflow.base.event_bus import EventBus
from foamflow.base.dynamic_mesh.motion_definition import MotionDefinition
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb import coredb
from foamflow.base.dynamic_mesh.moving_boundary import MovingBoundaryEntry
from foamflow.base.dynamic_mesh.rigid_body_dynamics import Body
from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodyDynamicsSolverType

from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService, CONSTRAINT_BOUNDARY_TYPE_MAP
from foamflow.openfoam.v13.dynamic_mesh_options import get_dynamic_mesh_options_registry
from foamflow.view.setup.dynamic_mesh.motion_type_dialog import MotionTypeDialog
from foamflow.view.setup.dynamic_mesh.moving_cell_zone.motion_definition_dialog import MotionDefinitionDialog
from foamflow.view.setup.dynamic_mesh.moving_boundary.point_motion_dialog import (
    PointMotionDialog, POINT_MOTION_TYPE_NAMES,
)
from foamflow.view.setup.dynamic_mesh.moving_boundary.moving_boundary_preset_dialog import (
    MovingBoundaryPresetDialog,
)
from foamflow.view.setup.dynamic_mesh.moving_boundary.solver_group import MovingBoundarySolverGroup
from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.body_dialog import BodyDialog
from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.body_wizard import BodyWizard
from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.solver_presets import (
    PRESET_LABELS as RBD_SOLVER_PRESET_LABELS,
    applyRigidBodySolverPreset,
)
from foamflow.view.setup.dynamic_mesh.multivalve_engine.engine_page import MultiValveEnginePage
from foamflow.view.setup.dynamic_mesh.preflight_status_panel import PreflightStatusPanel
from foamflow.view.setup.dynamic_mesh.dict_preview_panel import DictPreviewPanel
from foamflow.view.setup.dynamic_mesh.bc_impact_panel import BcImpactPanel
from foamflow.view.setup.dynamic_mesh.output_summary_panel import DynamicMeshOutputSummaryPanel
from foamflow.view.setup.dynamic_mesh.topology_tools_panel import TopologyToolsPanel
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.widgets.content_page import ContentPage

from widgets.async_message_box import AsyncMessageBox

from .dynamic_mesh_page_ui import Ui_DynamicMeshPage
from foamflow.view.theming import status_colors

logger = logging.getLogger(__name__)


MOTION_TYPE_NAMES = {
    MotionType.NONE: 'None',
    MotionType.MOVING_CELL_ZONE: 'Moving Cell Zone',
    MotionType.MOVING_BOUNDARY: 'Moving Boundary',
    MotionType.RIGID_BODY_DYNAMICS: 'Rigid Body Dynamics',
}


class DynamicMeshPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_DynamicMeshPage()
        self._ui.setupUi(self)

        self._dynamicMeshService = DynamicMeshService()
        self._dynamicMeshRoot = self._dynamicMeshService.getDynamicMesh()
        self._dynamicMesh = self._dynamicMeshRoot
        self._rname = ''
        self._buildRegionUi()
        self._topologyToolsPanel = TopologyToolsPanel(self)
        self._ui.mainLayout.addWidget(self._topologyToolsPanel)
        self._buildAdvancedOptionsUi()

        # ── V2-8: Preflight status panel ──────────────────────────────────────
        self._preflightPanel = PreflightStatusPanel(self)
        self._ui.mainLayout.addWidget(self._preflightPanel)

        self._outputSummaryPanel = DynamicMeshOutputSummaryPanel(self)
        self._outputSummaryDisclosure = self._addDisclosure(
            self.tr('Generated OpenFOAM Output'), 'dynamicMeshOutput',
            self._outputSummaryPanel)

        # ── V2-8: Dictionary preview panel ────────────────────────────────────
        self._bcImpactPanel = BcImpactPanel(self)
        self._bcImpactDisclosure = self._addDisclosure(
            self.tr('Boundary-Condition Impact'), 'dynamicMeshBcImpact',
            self._bcImpactPanel)

        self._dictPreviewPanel = DictPreviewPanel(self)
        self._dictPreviewDisclosure = self._addDisclosure(
            self.tr('dynamicMeshDict Preview'), 'dynamicMeshDictPreview',
            self._dictPreviewPanel)

        # multiValveEngine mover editor (added to the stack programmatically).
        self._enginePage = MultiValveEnginePage(self)
        self._ui.stack.addWidget(self._enginePage)

        # Size the motion-type stack to its current page, not its tallest page —
        # otherwise the short "None" page inherits the height of the tall rigid-body
        # page and shows a needless scrollbar / empty space.
        from foamflow.view.widgets.layout_sizing import makeStackSizeToCurrentPage
        makeStackSizeToCurrentPage(self._ui.stack)

        # Anchor content to top in each stacked page
        self._ui.mczLayout.addStretch()
        self._ui.mbLayout.addStretch()
        self._ui.rbdScrollLayout.addStretch()
        # Anchor the overall stack content to top in the main layout
        self._ui.mainLayout.addStretch()

        # Solver combo items
        self._ui.rbdSolverCombo.addItem('Newmark', RigidBodyDynamicsSolverType.NEWMARK)
        self._ui.rbdSolverCombo.addItem('Crank-Nicolson', RigidBodyDynamicsSolverType.CRANK_NICOLSON)
        self._ui.rbdSolverCombo.addItem('Symplectic', RigidBodyDynamicsSolverType.SYMPLECTIC)
        self._buildRigidBodySolverPresetUi()

        self._dialog = None

        self._connectSignalsSlots()

        self._updatePage()

    def _addDisclosure(self, title, object_name, widget):
        policy = widget.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        widget.setSizePolicy(policy)
        disclosure = CollapsibleGroup(title, object_name, self)
        disclosure.setBodyWidget(widget)
        self._ui.mainLayout.addWidget(disclosure)
        return disclosure

    def _buildRegionUi(self):
        self._regionGroup = QGroupBox(self.tr('Region Motion'), self)
        layout = QFormLayout(self._regionGroup)
        self._regionSelector = QComboBox(self._regionGroup)
        self._regionSelector.setObjectName('regionSelector')
        layout.addRow(self.tr('Region'), self._regionSelector)
        # Keep the page hierarchy stable: title/divider, optional region,
        # primary motion type, motion settings, then optional topology tools.
        self._ui.mainLayout.insertWidget(2, self._regionGroup)
        self._regionSelector.currentIndexChanged.connect(self._regionChanged)

    def _buildAdvancedOptionsUi(self):
        registry = get_dynamic_mesh_options_registry()
        self._advancedGroup = CollapsibleGroup(
            self.tr('Expert / Raw Overrides'), 'dynamicMeshExpertOverrides', self)
        advancedBody = QWidget(self._advancedGroup.body())
        advancedPolicy = advancedBody.sizePolicy()
        advancedPolicy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        advancedBody.setSizePolicy(advancedPolicy)
        form = QFormLayout(advancedBody)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._advancedGroup.setBodyWidget(advancedBody)
        # Guided moving-boundary motion-solver controls live in their own widget
        # on the Moving Boundary page (see solver_group.py).
        self._movingBoundarySolverGroup = MovingBoundarySolverGroup(self._ui.movingBoundaryPage)
        self._ui.mbLayout.addWidget(self._movingBoundarySolverGroup)

        # The topology-changer and parallel-distributor editors live in the
        # Topology Tools panel, which owns BOTH the first-class model and the
        # advancedOptions mirror. This group used to carry a second, complete
        # copy of each; because save() ran the panel's apply() last, every value
        # typed here was silently overwritten by the panel's widgets and never
        # reached dynamicMeshDict. One editor per setting — this group is now
        # only the raw escape hatch its title promises.
        self._rawAdvancedDict = QPlainTextEdit(advancedBody)
        self._rawAdvancedDict.setMinimumHeight(72)
        self._rawAdvancedDict.setPlaceholderText('extraKeyword:\n    type customOption')

        form.addRow(self.tr('Raw Advanced Dictionary'), self._rawAdvancedDict)
        self._ui.mainLayout.addWidget(self._advancedGroup)

    def _buildRigidBodySolverPresetUi(self):
        self._rbdSolverPresetCombo = QComboBox(self._ui.solverGroup)
        self._rbdSolverPresetCombo.setObjectName('rbdSolverPresetCombo')
        self._rbdSolverPresetCombo.addItem(self.tr('Custom'), None)
        for preset, label in RBD_SOLVER_PRESET_LABELS.items():
            self._rbdSolverPresetCombo.addItem(self.tr(label), preset)
        self._ui.solverFormLayout.insertRow(
            0, self.tr('Preset'), self._rbdSolverPresetCombo)

    def _buildMovingBoundaryPresetButton(self):
        self._mbPresetButton = QPushButton(self.tr('Preset'), self._ui.editMbWidget)
        self._mbPresetButton.setObjectName('mbPresetButton')
        self._mbPresetButton.setEnabled(False)
        self._mbPresetButton.clicked.connect(self._applyBoundaryPreset)
        self._ui.editMbLayout.insertWidget(0, self._mbPresetButton)

    def _movingBoundarySelectionChanged(self):
        selected = self._ui.mbList.currentRow() >= 0
        self._ui.editBoundaryButton.setEnabled(selected)
        self._mbPresetButton.setEnabled(selected)

    def _connectSignalsSlots(self):
        self._ui.changeTypeButton.clicked.connect(self._changeMotionType)

        # Moving Cell Zone
        self._ui.mdList.customContextMenuRequested.connect(self._showMdContextMenu)
        self._ui.mdList.itemDoubleClicked.connect(self._editMotionDefinition)
        self._ui.addMdButton.clicked.connect(self._addMotionDefinition)

        # Moving Boundary
        self._ui.mbList.itemDoubleClicked.connect(self._editBoundary)
        self._ui.editBoundaryButton.clicked.connect(self._editBoundary)
        self._buildMovingBoundaryPresetButton()
        self._ui.mbList.currentItemChanged.connect(
            self._movingBoundarySelectionChanged)

        # Rigid Body Dynamics
        self._ui.rbdSolverCombo.currentIndexChanged.connect(self._rbdSolverChanged)
        self._rbdSolverPresetCombo.currentIndexChanged.connect(self._rbdSolverPresetChanged)
        self._ui.bodyList.customContextMenuRequested.connect(self._showBodyContextMenu)
        self._ui.bodyList.itemDoubleClicked.connect(self._editBody)
        self._ui.addBodyButton.clicked.connect(self._addBody)

    def showEvent(self, ev):
        if not ev.spontaneous():
            self._updatePage()

        return super().showEvent(ev)

    @qasync.asyncSlot()
    async def save(self):
        options = self._dynamicMesh.advancedOptions
        try:
            self._movingBoundarySolverGroup.apply(options)
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return False
        options.rawAdvancedDict = self._rawAdvancedDict.toPlainText().strip()
        # The topology changer and the parallel distributor are owned by the
        # Topology Tools panel — it writes both the first-class model and the
        # advancedOptions mirror.
        self._topologyToolsPanel.apply(self._dynamicMesh)

        isEngine = resolveMoverType(self._dynamicMesh) == MoverType.MULTI_VALVE_ENGINE
        if isEngine:
            self._dynamicMesh.multiValveEngine = self._enginePage.buildMultiValveEngine()
            self._dynamicMesh.topoChanger = self._enginePage.buildTopoChanger()
            self._dynamicMesh.zonesGenerator = self._enginePage.buildZonesGenerator()
            self._dynamicMesh.meshSequence = self._enginePage.buildMeshSequence()

        if hasattr(self._dynamicMesh, 'enabled'):
            self._dynamicMesh.enabled = resolveMotionSolverFlavor(self._dynamicMesh) != MotionType.NONE or isEngine

        if resolveMotionSolverFlavor(self._dynamicMesh) == MotionType.RIGID_BODY_DYNAMICS:
            try:
                solverType = self._ui.rbdSolverCombo.currentData()
                if solverType == RigidBodyDynamicsSolverType.NEWMARK:
                    vic = self._ui.rbdVelCoeff.pFloat(self.tr('Velocity Integration Coefficient'))
                    pic = self._ui.rbdPosCoeff.pFloat(self.tr('Position Integration Coefficient'))

                elif solverType == RigidBodyDynamicsSolverType.CRANK_NICOLSON:
                    oac = self._ui.rbdAccOffCoeff.pFloat(self.tr('Acceleration Off-centering Coefficient'))
                    ovc = self._ui.rbdVelOffCoeff.pFloat(self.tr('Velocity Off-centering Coefficient'))

                relaxation = self._ui.rbdRelaxation.pFloat(self.tr('Acceleration Relaxation Factor'))
                damping = self._ui.rbdDamping.pFloat(self.tr('Acceleration Damping Factor'))

            except ValueError as e:
                await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
                return False

            rbd = self._dynamicMesh.rigidBodyDynamics
            solver = rbd.solver

            solver.solverType = solverType

            if solverType == RigidBodyDynamicsSolverType.NEWMARK:
                solver.velocityIntegrationCoefficient = vic
                solver.positionIntegrationCoefficient = pic

            elif solver.solverType == RigidBodyDynamicsSolverType.CRANK_NICOLSON:
                solver.offCenteringAccelerationCoefficient = oac
                solver.offCenteringVelocityCoefficient = ovc

            rbd.accelerationRelaxationFactor = relaxation
            rbd.accelerationDampingFactor = damping

        # ── V2-8: Run preflight and refresh preview after successful save ─────
        # Diagnostic panels must never block the save, but a failed refresh must
        # not leave stale content that looks like valid guidance — log it and put
        # the panel into an explicit 'unavailable' state.
        try:
            self._preflightPanel.refresh(self._dynamicMesh)
        except Exception as e:
            logger.warning("Dynamic-mesh preflight panel refresh failed: %s", e)
            self._preflightPanel.showUnavailable(str(e))
        try:
            self._outputSummaryPanel.refresh(
                self._dynamicMeshService.describeOpenFoamOutput(self._dynamicMesh, self._rname))
        except Exception as e:
            logger.warning("Dynamic-mesh output-summary panel refresh failed: %s", e)
            self._outputSummaryPanel.showUnavailable(str(e))
        try:
            self._bcImpactPanel.refresh(
                self._dynamicMeshService.describeBoundaryConditionImpact(self._dynamicMesh, self._rname))
        except Exception as e:
            logger.warning("Dynamic-mesh BC-impact panel refresh failed: %s", e)
            self._bcImpactPanel.showUnavailable(str(e))
        try:
            self._dictPreviewPanel.refresh(rname=self._rname)
        except Exception as e:
            logger.warning("Dynamic-mesh dict-preview panel refresh failed: %s", e)
            self._dictPreviewPanel.showUnavailable(str(e))

        return True

    def _updatePage(self):
        self._updateRegionSelector()
        options = self._dynamicMesh.advancedOptions
        self._movingBoundarySolverGroup.load(options)
        self._rawAdvancedDict.setPlainText(options.rawAdvancedDict)
        self._topologyToolsPanel.load(self._dynamicMesh)
        self._topologyToolsPanel.setVisible(
            resolveMoverType(self._dynamicMesh) != MoverType.MULTI_VALVE_ENGINE)

        if resolveMoverType(self._dynamicMesh) == MoverType.MULTI_VALVE_ENGINE:
            self._ui.motionTypeLabel.setText(self.tr('Engine / Reciprocating (multiValveEngine)'))
            self._ui.stack.setCurrentWidget(self._enginePage)
            self._enginePage.load(self._dynamicMesh.multiValveEngine,
                                  self._dynamicMesh.topoChanger,
                                  self._dynamicMesh.zonesGenerator,
                                  self._dynamicMesh.meshSequence)
            # ── V2-8: Preflight on page load ──────────────────────────────────
            try:
                self._preflightPanel.refresh(self._dynamicMesh)
            except Exception:
                logger.debug("Dynamic-mesh preflight refresh failed", exc_info=True)
            try:
                self._outputSummaryPanel.refresh(
                    self._dynamicMeshService.describeOpenFoamOutput(self._dynamicMesh, self._rname))
            except Exception:
                logger.debug("Dynamic-mesh output summary refresh failed", exc_info=True)
            try:
                self._bcImpactPanel.refresh(
                    self._dynamicMeshService.describeBoundaryConditionImpact(self._dynamicMesh, self._rname))
            except Exception:
                logger.debug("Dynamic-mesh BC-impact refresh failed", exc_info=True)
            return

        mt = resolveMotionSolverFlavor(self._dynamicMesh)
        self._ui.motionTypeLabel.setText(MOTION_TYPE_NAMES[mt])
        if mt == MotionType.NONE:
            self._ui.stack.setCurrentWidget(self._ui.nonePage)
        elif mt == MotionType.MOVING_CELL_ZONE:
            self._ui.stack.setCurrentWidget(self._ui.movingCellZonePage)
            self._updateMotionDefinitions()
        elif mt == MotionType.MOVING_BOUNDARY:
            self._ui.stack.setCurrentWidget(self._ui.movingBoundaryPage)
            self._updateMovingBoundaries()
        elif mt == MotionType.RIGID_BODY_DYNAMICS:
            self._ui.stack.setCurrentWidget(self._ui.rigidBodyDynamicsPage)
            self._updateRigidBodyDynamics()

        # ── V2-8: Preflight on every page refresh ─────────────────────────────
        try:
            self._preflightPanel.refresh(self._dynamicMesh)
        except Exception:
            logger.debug("Dynamic-mesh preflight refresh failed", exc_info=True)
        try:
            self._outputSummaryPanel.refresh(
                self._dynamicMeshService.describeOpenFoamOutput(self._dynamicMesh, self._rname))
        except Exception:
            logger.debug("Dynamic-mesh output summary refresh failed", exc_info=True)
        try:
            self._bcImpactPanel.refresh(
                self._dynamicMeshService.describeBoundaryConditionImpact(self._dynamicMesh, self._rname))
        except Exception:
            logger.debug("Dynamic-mesh BC-impact refresh failed", exc_info=True)

    def _changeMotionType(self):
        self._dialog = MotionTypeDialog(self, self._dynamicMesh.motionType,
                                        resolveMoverType(self._dynamicMesh))
        self._dialog.accepted.connect(self._motionTypeChanged)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _motionTypeChanged(self):
        newType = self._dialog.selectedType
        newMover = self._dialog.selectedMoverType
        if newType == self._dynamicMesh.motionType \
                and newMover == resolveMoverType(self._dynamicMesh):
            return

        confirm = await AsyncMessageBox().question(
            self, self.tr('Warning'),
            self.tr('Changing Motion Type will clear current configuration.\nContinue?'))
        if confirm != QMessageBox.StandardButton.Yes:
            return

        self._dynamicMesh.motionType = newType
        self._dynamicMesh.moverType = newMover
        self._dynamicMesh.motionSolverFlavor = newType if newMover == MoverType.MOTION_SOLVER else MotionType.NONE
        if hasattr(self._dynamicMesh, 'enabled'):
            self._dynamicMesh.enabled = (newType != MotionType.NONE
                                         or newMover == MoverType.MULTI_VALVE_ENGINE)

        self._updatePage()
        EventBus().onConfigChanged.emit()

    def _updateRegionSelector(self):
        regions = coredb.CoreDB().getRegions() if coredb.loaded() else []
        useRegions = len(regions) > 1
        self._regionGroup.setVisible(useRegions)
        if not useRegions:
            self._dynamicMesh = self._dynamicMeshRoot
            return

        current = self._regionSelector.currentData()
        self._regionSelector.blockSignals(True)
        self._regionSelector.clear()
        for rname in regions:
            self._dynamicMeshRoot.ensureRegionMotion(rname)
            self._regionSelector.addItem(rname or self.tr('Default Region'), rname)
        index = self._regionSelector.findData(current)
        self._regionSelector.setCurrentIndex(max(0, index))
        self._regionSelector.blockSignals(False)
        self._dynamicMesh = self._dynamicMeshRoot.ensureRegionMotion(self._regionSelector.currentData())

    def _regionChanged(self):
        if self._regionSelector.currentData() is None:
            return
        self._dynamicMesh = self._dynamicMeshRoot.ensureRegionMotion(self._regionSelector.currentData())
        # Keep preview panel in sync with region
        self._rname = self._regionSelector.currentData() or ''
        self._dictPreviewPanel.setRegion(self._rname)
        self._updatePage()

    # ── Moving Cell Zone ──

    def _updateMotionDefinitions(self):
        self._ui.mdList.clear()
        for md in self._dynamicMesh.motionDefinitions:
            self._addMdItem(md)

    def _addMotionDefinition(self):
        order = len(self._dynamicMesh.motionDefinitions) + 1
        existingNames = {md.name for md in self._dynamicMesh.motionDefinitions}
        n = order
        while f'Motion-{n}' in existingNames:
            n += 1
        md = MotionDefinition(name=f'Motion-{n}', order=order)
        self._dialog = MotionDefinitionDialog(self, md, existingNames)
        self._dialog.accepted.connect(lambda: self._motionDefinitionAdded(md))
        self._dialog.open()

    def _motionDefinitionAdded(self, md):
        self._dynamicMesh.motionDefinitions.append(md)
        self._addMdItem(md)

    def _addMdItem(self, md: MotionDefinition):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(0)
        nameLabel = QLabel(f'<b>{md.name}</b>')
        czText = ', '.join(CellZoneDB.getCellZoneText(z) for z in md.cellZones) if md.cellZones else self.tr('Entire Domain')
        czLabel = QLabel(czText)
        czLabel.setStyleSheet(f'color: {status_colors.muted()}')
        layout.addWidget(nameLabel)
        layout.addWidget(czLabel)
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 48))
        item.setData(Qt.ItemDataRole.UserRole, md.uuid)
        self._ui.mdList.addItem(item)
        self._ui.mdList.setItemWidget(item, widget)

    def _showMdContextMenu(self, pos):
        row = self._ui.mdList.currentRow()
        if row < 0:
            return
        menu = QMenu(self.window())
        if row > 0:
            menu.addAction(self.tr('Move Up')).triggered.connect(lambda: self._moveMd(row, row - 1))
        if row < self._ui.mdList.count() - 1:
            menu.addAction(self.tr('Move Down')).triggered.connect(lambda: self._moveMd(row, row + 1))
        menu.addAction(self.tr('Edit')).triggered.connect(self._editMotionDefinition)
        menu.addAction(self.tr('Remove')).triggered.connect(self._removeMd)
        menu.exec(self._ui.mdList.mapToGlobal(pos))

    def _moveMd(self, fromRow, toRow):
        mds = self._dynamicMesh.motionDefinitions
        mds[fromRow], mds[toRow] = mds[toRow], mds[fromRow]
        self._updateMotionDefinitions()
        self._ui.mdList.setCurrentRow(toRow)

    def _editMotionDefinition(self):
        row = self._ui.mdList.currentRow()
        if row < 0:
            return
        md = self._dynamicMesh.motionDefinitions[row]
        existingNames = {m.name for m in self._dynamicMesh.motionDefinitions if m is not md}
        self._dialog = MotionDefinitionDialog(self, md, existingNames)
        self._dialog.accepted.connect(self._updateMotionDefinitions)
        self._dialog.open()

    def _removeMd(self):
        row = self._ui.mdList.currentRow()
        if row >= 0:
            del self._dynamicMesh.motionDefinitions[row]
            self._ui.mdList.takeItem(row)

    # ── Moving Boundary ──

    def _updateMovingBoundaries(self):
        self._ui.mbList.clear()
        for entry in self._dynamicMesh.movingBoundaries:
            self._addMbItem(entry)

    def _addMbItem(self, entry: MovingBoundaryEntry):
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(8, 4, 8, 4)

        name = BoundaryDB.getBoundaryName(entry.boundary)
        nameLabel = QLabel(name)

        bctype = BoundaryDB.getBoundaryType(entry.boundary)
        constrained = bctype in CONSTRAINT_BOUNDARY_TYPE_MAP

        if constrained:
            summary = POINT_MOTION_TYPE_NAMES.get(CONSTRAINT_BOUNDARY_TYPE_MAP[bctype], '')
        else:
            summary = POINT_MOTION_TYPE_NAMES.get(entry.pointMotionType, '')
            if entry.useFixedNormal:
                summary = f'Fixed Normal {entry.normal} Slip'
        summaryLabel = QLabel(f'<b>{summary}</b>')

        layout.addWidget(nameLabel, 1)
        layout.addWidget(summaryLabel)

        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 40))
        item.setData(Qt.ItemDataRole.UserRole, entry.uuid)
        if constrained:
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled & ~Qt.ItemFlag.ItemIsSelectable)
            widget.setEnabled(False)
        self._ui.mbList.addItem(item)
        self._ui.mbList.setItemWidget(item, widget)

    def _editBoundary(self):
        item = self._ui.mbList.currentItem()
        if item is None:
            return
        uuid = item.data(Qt.ItemDataRole.UserRole)
        entry = next(mb for mb in self._dynamicMesh.movingBoundaries if mb.uuid == uuid)
        self._dialog = PointMotionDialog(self, entry)
        self._dialog.accepted.connect(self._updateMovingBoundaries)
        self._dialog.open()

    def _applyBoundaryPreset(self):
        item = self._ui.mbList.currentItem()
        if item is None:
            return
        uuid = item.data(Qt.ItemDataRole.UserRole)
        entry = next(mb for mb in self._dynamicMesh.movingBoundaries if mb.uuid == uuid)
        self._dialog = MovingBoundaryPresetDialog(self, entry)
        self._dialog.accepted.connect(self._movingBoundaryPresetApplied)
        self._dialog.open()

    def _movingBoundaryPresetApplied(self):
        self._updateMovingBoundaries()
        self._refreshReadOnlyDynamicMeshPanels()

    def _refreshReadOnlyDynamicMeshPanels(self):
        try:
            self._preflightPanel.refresh(self._dynamicMesh)
        except Exception:
            logger.debug("Dynamic-mesh preflight refresh failed", exc_info=True)
        try:
            self._outputSummaryPanel.refresh(
                self._dynamicMeshService.describeOpenFoamOutput(self._dynamicMesh, self._rname))
        except Exception:
            logger.debug("Dynamic-mesh output summary refresh failed", exc_info=True)
        try:
            self._bcImpactPanel.refresh(
                self._dynamicMeshService.describeBoundaryConditionImpact(self._dynamicMesh, self._rname))
        except Exception:
            logger.debug("Dynamic-mesh BC-impact refresh failed", exc_info=True)
        try:
            self._dictPreviewPanel.refresh(rname=self._rname)
        except Exception:
            logger.debug("Dynamic-mesh dictionary preview refresh failed", exc_info=True)

    # ── Rigid Body Dynamics ──

    def _updateRigidBodyDynamics(self):
        rbd = self._dynamicMesh.rigidBodyDynamics

        # Solver
        self._rbdSolverPresetCombo.setCurrentIndex(0)
        idx = self._ui.rbdSolverCombo.findData(rbd.solver.solverType)
        if idx >= 0:
            self._ui.rbdSolverCombo.setCurrentIndex(idx)
        self._ui.rbdVelCoeff.setPFloat(rbd.solver.velocityIntegrationCoefficient)
        self._ui.rbdPosCoeff.setPFloat(rbd.solver.positionIntegrationCoefficient)
        self._ui.rbdAccOffCoeff.setPFloat(rbd.solver.offCenteringAccelerationCoefficient)
        self._ui.rbdVelOffCoeff.setPFloat(rbd.solver.offCenteringVelocityCoefficient)

        self._ui.rbdRelaxation.setPFloat(rbd.accelerationRelaxationFactor)
        self._ui.rbdDamping.setPFloat(rbd.accelerationDampingFactor)

        # Bodies
        self._ui.bodyList.clear()
        for body in rbd.bodies:
            self._addBodyItem(body)

    def _rbdSolverChanged(self, index):
        solverType = self._ui.rbdSolverCombo.itemData(index)
        if solverType == RigidBodyDynamicsSolverType.NEWMARK:
            self._ui.rbdSolverStack.setCurrentIndex(0)
        elif solverType == RigidBodyDynamicsSolverType.CRANK_NICOLSON:
            self._ui.rbdSolverStack.setCurrentIndex(1)
        elif solverType == RigidBodyDynamicsSolverType.SYMPLECTIC:
            self._ui.rbdSolverStack.setCurrentIndex(2)
        else:
            self._ui.rbdSolverStack.setCurrentIndex(2)

    def _rbdSolverPresetChanged(self, index):
        preset = self._rbdSolverPresetCombo.itemData(index)
        if preset is None:
            return
        applyRigidBodySolverPreset(self._dynamicMesh.rigidBodyDynamics, preset)
        self._updateRigidBodyDynamics()
        self._refreshReadOnlyDynamicMeshPanels()

    def _addBodyItem(self, body: Body):
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(8, 4, 8, 4)
        nameLabel = QLabel(f'<b>{body.name}</b>')
        massLabel = QLabel(f'{body.mass} kg')
        massLabel.setStyleSheet(f'color: {status_colors.muted()}')
        layout.addWidget(nameLabel, 1)
        layout.addWidget(massLabel)
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 40))
        item.setData(Qt.ItemDataRole.UserRole, body.uuid)
        self._ui.bodyList.addItem(item)
        self._ui.bodyList.setItemWidget(item, widget)
        self._ui.bodyList.updateGeometry()

    def _showBodyContextMenu(self, pos):
        row = self._ui.bodyList.currentRow()
        if row < 0:
            return
        menu = QMenu(self.window())
        menu.addAction(self.tr('Edit')).triggered.connect(self._editBody)
        menu.addAction(self.tr('Remove')).triggered.connect(self._removeBody)
        menu.exec(self._ui.bodyList.mapToGlobal(pos))

    def _addBody(self):
        existingBodies = [(b.uuid, b.name) for b in self._dynamicMesh.rigidBodyDynamics.bodies]
        existingNames = {b.name for b in self._dynamicMesh.rigidBodyDynamics.bodies}
        n = len(existingBodies) + 1
        while f'Body-{n}' in existingNames:
            n += 1
        body = Body(uuid=uuid4(), name=f'Body-{n}', parent=UUID(int=0))
        self._dialog = BodyWizard(self, body, existingNames)
        self._dialog.accepted.connect(lambda: self._bodyAdded(body))
        self._dialog.open()

    def _bodyAdded(self, body):
        self._dynamicMesh.rigidBodyDynamics.bodies.append(body)
        self._addBodyItem(body)

    def _editBody(self):
        row = self._ui.bodyList.currentRow()
        if row < 0:
            return
        body = self._dynamicMesh.rigidBodyDynamics.bodies[row]
        existingBodies = [(b.uuid, b.name) for b in self._dynamicMesh.rigidBodyDynamics.bodies]
        self._dialog = BodyDialog(self, body, existingBodies)
        self._dialog.accepted.connect(self._updateRigidBodyDynamics)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _removeBody(self):
        row = self._ui.bodyList.currentRow()
        if row < 0:
            return

        body = self._dynamicMesh.rigidBodyDynamics.bodies[row]

        # Check if body is used as parent
        for b in self._dynamicMesh.rigidBodyDynamics.bodies:
            if b.parent == body.uuid:
                await AsyncMessageBox().warning(
                    self, self.tr('Warning'),
                    self.tr('Cannot remove body that is used as a parent.'))
                return

        confirm = await AsyncMessageBox().question(
            self, self.tr('Remove Body'),
            self.tr('Remove "{0}"?').format(body.name))
        if confirm == QMessageBox.StandardButton.Yes:
            del self._dynamicMesh.rigidBodyDynamics.bodies[row]
            self._ui.bodyList.takeItem(row)
            self._ui.bodyList.updateGeometry()
