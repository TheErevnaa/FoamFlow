#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
from uuid import uuid4, UUID  # noqa: F401  (kept for importers; Add Body names via rbd_rules.new_body)

import qasync

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
                                QGroupBox, QLabel, QLineEdit, QListWidgetItem,
                                QMenu, QPlainTextEdit, QPushButton, QSpinBox,
                                QSizePolicy, QWidget, QVBoxLayout, QHBoxLayout,
                                QMessageBox)

from foamflow.base.dynamic_mesh.dynamic_mesh import (
    MotionType, MoverType, regionCarriesWriterOutput, resolveMotionSolverFlavor, resolveMoverType,
)
from foamflow.base.event_bus import EventBus
from foamflow.commands.dynamic_mesh import rules as dm_rules
from foamflow.commands.dynamic_mesh import motion_rules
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
# DMPHYS A1 (owner yes 2026-11-19): the solver Preset combo is removed (not an OpenFOAM 13
# concept); solver_presets.py stays as a dead stub (its lines are register-cited). These
# comment lines keep every cited line of this file where it was (FF-H712).
#
from foamflow.view.setup.dynamic_mesh.multivalve_engine.engine_page import MultiValveEnginePage
from foamflow.view.setup.dynamic_mesh.simple_mover_page import SimpleMoverPage
from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.rbd_extra_options import RigidBodyExtraOptions
from foamflow.view.setup.dynamic_mesh.preflight_status_panel import PreflightStatusPanel
from foamflow.view.setup.dynamic_mesh.dict_preview_panel import DictPreviewPanel
from foamflow.view.setup.dynamic_mesh.bc_impact_panel import BcImpactPanel
from foamflow.view.setup.dynamic_mesh.output_summary_panel import DynamicMeshOutputSummaryPanel
from foamflow.view.setup.dynamic_mesh.topology_tools_panel import TopologyToolsPanel
from foamflow.view.setup.dynamic_mesh.remesh_panel import RemeshPanel
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.widgets.content_page import ContentPage

from widgets.async_message_box import AsyncMessageBox

from .dynamic_mesh_page_ui import Ui_DynamicMeshPage
from foamflow.view.theming import status_colors
from foamflow.view.setup.themed_style import themedStyle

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
        self._rname = ''; self._dynamicMeshRoot = self._dynamicMesh = self._newDraft()  # P1-07: the page edits a draft
        self._buildRegionUi()
        self._topologyToolsPanel = TopologyToolsPanel(self)
        self._ui.mainLayout.addWidget(self._topologyToolsPanel)
        self._remeshPanel = RemeshPanel(self, analyse=True)
        self._ui.mainLayout.addWidget(self._remeshPanel)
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
        self._simpleMoverPage = SimpleMoverPage(self)  # inkJet / interpolator (SMC-043)
        self._ui.stack.addWidget(self._simpleMoverPage)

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
        self._rbdExtraOptions = RigidBodyExtraOptions(self._ui.accGroup)  # SMC-046: ramp, pointZones (rigidBodyMeshMotion.C:118,183)
        self._ui.accFormLayout.addRow(self._rbdExtraOptions)
        return  # DMPHYS A1: the solver Preset combo is removed; line 200 is unreachable, kept for FF-H712
        self._rbdSolverPresetCombo = QComboBox(self._ui.solverGroup)
        # DMPHYS A1 (owner yes 2026-11-19): the Preset combo ("Custom", "Stable Newmark",
        # "Damped Crank-Nicolson", "Symplectic") and its row in the Solver group are removed:
        # a solver preset is not an OpenFOAM 13 concept. The solver and its coefficients are
        # typed in the Solver group; their defaults are the v13 lookupOrDefault values.
        #
        #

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
        # (DMPHYS A1: the solver Preset combo and its slot are removed)
        self._ui.bodyList.customContextMenuRequested.connect(self._showBodyContextMenu)
        self._ui.bodyList.itemDoubleClicked.connect(self._editBody)
        self._ui.addBodyButton.clicked.connect(self._addBody)

    def showEvent(self, ev):
        if not ev.spontaneous():
            self._resyncCleanDraft(); self._updatePage()  # P1-07

        return super().showEvent(ev)

    @qasync.asyncSlot()
    async def save(self):
        # P1-07: every panel is applied to a staged copy of the page's draft first. A panel that
        try:  # refuses a value leaves nothing of another panel applied; then the copy is committed.
            self._commitDraft(self._stagedCopy())
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return False
        return self._refreshPanelsAfterSave()

    def _applyPanels(self):
        """Write every panel into self._dynamicMesh and self._dynamicMeshRoot. P1-07: called only
        by _stagedCopy, which binds staged copies there, never the draft or the shared model.
        ValueError (a sentence for the user) when a panel cannot; the copies are then dropped."""
        options = self._dynamicMesh.advancedOptions
        self._movingBoundarySolverGroup.apply(options)
        # Raw Advanced Dictionary (FA-A64-1: refused at entry): the rule of
        # foamflow/commands/dynamic_mesh/page_rules.py, which dynamic_mesh.raw_advanced.set calls;
        # its DynamicMeshInputError is a ValueError carrying the page's sentence.
        dm_page_rules.apply_raw_advanced(options, self.rawAdvancedValues())
        # The topology changer and the parallel distributor are owned by the
        # Topology Tools panel — it writes both the first-class model and the
        # advancedOptions mirror. AUD-136: text the panel cannot turn into numbers or zones is said.
        self._topologyToolsPanel.apply(self._dynamicMesh)
        # Remeshing is configured once per case, on the root dynamic mesh.
        self._remeshPanel.apply(self._dynamicMeshRoot)

        isSimpleMover = resolveMoverType(self._dynamicMesh) in (MoverType.INK_JET, MoverType.INTERPOLATOR)
        if isSimpleMover:
            self._simpleMoverPage.apply(options)
        isEngine = resolveMoverType(self._dynamicMesh) == MoverType.MULTI_VALVE_ENGINE
        if isEngine:
            # AUD-122 / AUD-138 / AUD-110: the engine page's own check runs before any
            # engine object is built. The ValueError it raises reaches save(), which
            # says it and refuses the save; a region switch says it and stays on the
            # region (P1-07).
            self._enginePage.validate()
            self._dynamicMesh.multiValveEngine = self._enginePage.buildMultiValveEngine()
            # AUD-135: update the objects the Topology Tools panel just wrote instead of replacing them,
            # so begin / cycle / timesInline / velocityFields / zone target / refiner survive the save.
            self._dynamicMesh.topoChanger = self._enginePage.buildTopoChanger(self._dynamicMesh.topoChanger)
            self._dynamicMesh.zonesGenerator = self._enginePage.buildZonesGenerator(self._dynamicMesh.zonesGenerator)
            self._dynamicMesh.meshSequence = self._enginePage.buildMeshSequence(self._dynamicMesh.meshSequence)

        dm_rules.refresh_enabled(self._dynamicMesh)  # the region moves or carries writer output


        if resolveMotionSolverFlavor(self._dynamicMesh) == MotionType.RIGID_BODY_DYNAMICS:
            # The rigid-body Solver group: the rule of foamflow/commands/dynamic_mesh/rbd_rules.py
            # (apply_solver), which dynamic_mesh.rigid_body.solver.set calls. It writes the
            # solver, the coefficients of that solver only (the other solver's boxes are not
            # read), relaxation and damping.
            #
            # Every value is read before anything of the rigid body is written; a text that
            # is not a number or a $PARAMETER raises DynamicMeshInputError, a ValueError
            # naming the field, which save() shows.
            #
            # Nothing of the page reaches the draft or the shared model before every
            # panel has been applied (P1-07): this writes the staged copy only.






            rbd = self._dynamicMesh.rigidBodyDynamics
            dm_rbd_rules.apply_solver(rbd, self.rbdSolverValues())













            # SMC-046: ramp and pointZones. A ValueError here is the latest refusal of
            # all, after every panel above has been applied -- to the staged copy only,
            # so the draft and the shared model keep every value they had (P1-07).
            # The user's text stays in the widgets.
            self._rbdExtraOptions.apply(rbd)

    def _refreshPanelsAfterSave(self):
        # ── V2-8: Run preflight and refresh preview after successful save ─────
        # Diagnostic panels must never block the save, but a failed refresh must not leave
        # stale content that looks like valid guidance — log it and put the panel into an explicit 'unavailable' state.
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
        self._rawAdvancedDict.setPlainText(dm_page_rules.raw_advanced_values(options)['raw_advanced_dict'])
        self._topologyToolsPanel.load(self._dynamicMesh)
        self._topologyToolsPanel.setVisible(
            resolveMoverType(self._dynamicMesh) != MoverType.MULTI_VALVE_ENGINE)
        self._remeshPanel.load(self._dynamicMeshRoot, (self._regionSelector.currentData() if self._regionGroup.isEnabled() and not self._regionGroup.isHidden() else self._rname) or '')
        self._remeshPanel.setVisible(
            resolveMoverType(self._dynamicMesh) != MoverType.MULTI_VALVE_ENGINE)

        if resolveMoverType(self._dynamicMesh) == MoverType.MULTI_VALVE_ENGINE:
            self._ui.motionTypeLabel.setText(self.tr('Engine / Reciprocating (multiValveEngine)'))
            self._ui.stack.setCurrentWidget(self._enginePage)
            self._enginePage.load(self._dynamicMesh.multiValveEngine,
                                  self._dynamicMesh.topoChanger,
                                  self._dynamicMesh.zonesGenerator,
                                  self._dynamicMesh.meshSequence)
            # ── V2-8: Preflight on page load ──────────────────────────────────
            self._refreshDiagnosticPanels()
            return

        simpleMover = resolveMoverType(self._dynamicMesh)
        if simpleMover in (MoverType.INK_JET, MoverType.INTERPOLATOR):
            self._ui.motionTypeLabel.setText(
                self.tr('Ink-jet mesh scaling (inkJet)') if simpleMover == MoverType.INK_JET
                else self.tr('Interpolated point motion (interpolator)'))
            self._ui.stack.setCurrentWidget(self._simpleMoverPage)
            self._simpleMoverPage.load(self._dynamicMesh.advancedOptions, simpleMover)
            self._refreshDiagnosticPanels()  # FF-0851: not the previous mover's content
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
        self._refreshDiagnosticPanels()

    def _refreshDiagnosticPanels(self):
        """V2-8 / FF-0851: preflight, OpenFOAM output summary and BC impact of the shown mover
        (every branch of _updatePage ends here)."""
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
        # The dialog's choice as a plain dict ({'mode': ...}); the rules of
        # foamflow/commands/dynamic_mesh/rules.py (the command
        # dynamic_mesh.motion_type.set calls the same ones).
        values = self._dialog.values()
        if not dm_rules.motion_type_changes(self._dynamicMesh, values):
            return

        confirm = await AsyncMessageBox().question(
            self, self.tr('Warning'),
            self.tr('Changing Motion Type changes the dictionary that is written; bodies and motion definitions stay stored.\nContinue?'))
        if confirm != QMessageBox.StandardButton.Yes:
            return

        dm_rules.set_motion_type(self._dynamicMesh, values)
        # (motionType, moverType, motionSolverFlavor and the region's enabled flag)

        self._updatePage()
        EventBus().onConfigChanged.emit()

    def _updateRegionSelector(self):
        regions = coredb.CoreDB().getRegions() if coredb.loaded() else []
        useRegions = len(regions) > 1
        self._regionGroup.setVisible(useRegions)
        if not useRegions:
            self._dynamicMesh = self._dynamicMeshRoot; self._rname = ''; self._dictPreviewPanel.setRegion(self._rname)
            return

        current = self._regionSelector.currentData()
        self._regionSelector.blockSignals(True)
        self._regionSelector.clear()
        for choice in dm_page_rules.region_choices(regions):  # what dynamic_mesh.regions.list offers
            self._dynamicMeshRoot.ensureRegionMotion(choice['region'])
            self._regionSelector.addItem(choice['label'], choice['region'])
        index = self._regionSelector.findData(current)
        self._regionSelector.setCurrentIndex(max(0, index))
        self._regionSelector.blockSignals(False)
        self._dynamicMesh = self._dynamicMeshRoot.ensureRegionMotion(self._regionSelector.currentData()); self._rname = self._regionSelector.currentData() or ''; self._dictPreviewPanel.setRegion(self._rname)  # FF-0176

    def _regionChanged(self):
        if self._regionSelector.currentData() is None or not self._stageRegionDraft():  # P1-07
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
        existingNames = {md.name for md in self._dynamicMesh.motionDefinitions}
        md = motion_rules.new_motion_definition(self._dynamicMesh)  # Motion-<n>, order = count + 1
        self._dialog = MotionDefinitionDialog(self, md, existingNames)
        self._dialog.accepted.connect(lambda: self._motionDefinitionAdded(md))
        self._dialog.open()

    def _motionDefinitionAdded(self, md):
        motion_rules.add_motion_definition(self._dynamicMesh, md)
        self._addMdItem(md)

    def _addMdItem(self, md: MotionDefinition):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(0)
        nameLabel = QLabel(f'<b>{md.name}</b>')
        czText = ', '.join(CellZoneDB.getCellZoneText(z) for z in md.cellZones) if md.cellZones else self.tr('Entire Domain')
        czLabel = QLabel(czText)
        themedStyle(czLabel, lambda: f'color: {status_colors.muted()}')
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
        motion_rules.move_motion_definition(self._dynamicMesh, fromRow, toRow)  # FA-A33-3: renumbered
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
            motion_rules.remove_motion_definition(self._dynamicMesh, row)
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
        # (DMPHYS A1: no solver Preset combo to reset)
        idx = self._ui.rbdSolverCombo.findData(rbd.solver.solverType)
        if idx >= 0:
            self._ui.rbdSolverCombo.setCurrentIndex(idx)
        self._ui.rbdVelCoeff.setPFloat(rbd.solver.velocityIntegrationCoefficient)
        self._ui.rbdPosCoeff.setPFloat(rbd.solver.positionIntegrationCoefficient)
        self._ui.rbdAccOffCoeff.setPFloat(rbd.solver.offCenteringAccelerationCoefficient)
        self._ui.rbdVelOffCoeff.setPFloat(rbd.solver.offCenteringVelocityCoefficient)

        self._ui.rbdRelaxation.setPFloat(rbd.accelerationRelaxationFactor)
        self._ui.rbdDamping.setPFloat(rbd.accelerationDampingFactor)
        self._rbdExtraOptions.load(rbd)

        self._refreshBodyList()

    def _refreshBodyList(self):
        # Body edits refresh only the list: reloading the solver widgets from
        # the DB here threw away unsaved page edits (accelerationRelaxation
        # 0.4 typed, Body dialog accepted, field read back 0.7 - LWB-059).
        self._ui.bodyList.clear()
        for body in self._dynamicMesh.rigidBodyDynamics.bodies:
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

    # DMPHYS A1 (owner yes 2026-11-19): _rbdSolverPresetChanged is removed with the solver
    # Preset combo it served (applyRigidBodySolverPreset wrote the solver, its coefficients,
    # a FoamFlow relaxation of 0.7 and damping 0.9 that are not OpenFOAM 13 values).
    #
    #
    #
    #

    def _addBodyItem(self, body: Body):
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(8, 4, 8, 4)
        nameLabel = QLabel(f'<b>{body.name}</b>')
        massLabel = QLabel(f'{body.mass} kg')
        themedStyle(massLabel, lambda: f'color: {status_colors.muted()}')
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
        existingNames = {b.name for b in self._dynamicMesh.rigidBodyDynamics.bodies}
        # Body-<n>, n the first free number from count + 1, no parent: the rule
        # dynamic_mesh.rigid_body.body.add calls (rbd_rules.new_body); the wizard
        # applies its values with rbd_rules.apply_wizard, and the accepted body
        # joins the draft's list below, as the command appends it to the model's.
        body = dm_rbd_rules.new_body(self._dynamicMesh.rigidBodyDynamics)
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
        self._dialog.accepted.connect(self._refreshBodyList)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _removeBody(self):
        row = self._ui.bodyList.currentRow()
        if row < 0:
            return

        body = self._dynamicMesh.rigidBodyDynamics.bodies[row]

        # A parent or a merge target stays (FA-A33-1: rigidBodyModel.C:186-190
        # bodyIndex(mergeWith) is fatal on a missing body): the rule
        # dynamic_mesh.rigid_body.body.remove calls (rbd_rules.remove_body_issue),
        # whose answer is the sentence said here.
        issue = dm_rbd_rules.remove_body_issue(self._dynamicMesh.rigidBodyDynamics, body)
        if issue:
            await AsyncMessageBox().warning(self, self.tr('Warning'), self.tr(issue))
            return
        # FF-0425: the rule translates both sentences as templates in this page's context,
        # the body name placed after the lookup (rbd_rules.remove_body_issue, its tail).




        confirm = await AsyncMessageBox().question(
            self, self.tr('Remove Body'),
            self.tr('Remove "{0}"?').format(body.name))
        if confirm == QMessageBox.StandardButton.Yes:
            del self._dynamicMesh.rigidBodyDynamics.bodies[row]
            self._ui.bodyList.takeItem(row)
            self._ui.bodyList.updateGeometry()

    # ── P1-07: drafts per region and a staged, all-or-nothing save ──────────
    # The page edits a DRAFT: a deep copy of the shared DynamicMesh the service
    # holds. A region switch stages the panels into the draft of the region it
    # leaves, so Raw Advanced, Mesh Sequence and every other panel come back as
    # typed. save() applies every panel to a copy of the draft and commits that
    # copy to the draft and to the shared model in one step, or not at all.

    def _newDraft(self):
        """A fresh draft of the shared model, with one regionMotion per mesh region (as
        _updateRegionSelector would add), and the baseline that tells an edited draft."""
        import copy
        draft = copy.deepcopy(self._dynamicMeshService.getDynamicMesh())
        regions = coredb.CoreDB().getRegions() if coredb.loaded() else []
        if len(regions) > 1:
            for rname in regions:
                draft.ensureRegionMotion(rname)
        self._draftBaseline = draft.toElement('dynamicMesh')
        return draft

    def _draftIsClean(self):
        baseline = getattr(self, '_draftBaseline', None)
        return baseline is not None and DynamicMeshService._sameElement(
            baseline, self._dynamicMeshRoot.toElement('dynamicMesh'))

    def _resyncCleanDraft(self):
        """On show: a draft nobody edited follows the shared model, which another part of
        the application may have changed; a draft with edits is kept."""
        if self._draftIsClean():
            self._dynamicMeshRoot = self._dynamicMesh = self._newDraft()

    def _stagedCopy(self):
        """A copy of the draft with every panel applied (ValueError: nothing changed)."""
        import copy
        root = copy.deepcopy(self._dynamicMeshRoot)
        region = root if self._dynamicMesh is self._dynamicMeshRoot \
            else root.ensureRegionMotion(self._dynamicMesh.region)
        draft = self._dynamicMeshRoot, self._dynamicMesh
        self._dynamicMeshRoot, self._dynamicMesh = root, region
        try:
            self._applyPanels()
        finally:
            self._dynamicMeshRoot, self._dynamicMesh = draft
        return root

    @staticmethod
    def _adoptDynamicMesh(target, source):
        """Make *target* hold the values of *source*, keeping the identity of *target* and of
        its regionMotion objects (other code holds them). Regions only *target* has stay.
        The rule is foamflow/commands/dynamic_mesh/rules.adopt."""
        dm_rules.adopt(target, source)

    def _commitDraft(self, staged):
        """The staged copy becomes the draft and, in one step, the shared model. Nothing
        that can refuse runs after the first assignment (rules.commit)."""
        dm_rules.commit_draft(self._dynamicMeshRoot, self._dynamicMeshService.getDynamicMesh(), staged)
        self._draftBaseline = self._dynamicMeshRoot.toElement('dynamicMesh')

    def _stageRegionDraft(self):
        """Before the page shows another region, the panels go into the draft of the region
        it leaves. False (and the selector back on that region, with a warning) when a panel
        refuses a value: the user's text stays in the widgets."""
        target = self._regionSelector.currentData()
        leaving = getattr(self._dynamicMesh, 'region', None)
        if self._dynamicMesh is self._dynamicMeshRoot or leaving is None or leaving == target:
            return True
        try:
            self._adoptDynamicMesh(self._dynamicMeshRoot, self._stagedCopy())
            return True
        except ValueError as e:
            self._regionSelector.blockSignals(True)
            self._regionSelector.setCurrentIndex(max(0, self._regionSelector.findData(leaving)))
            self._regionSelector.blockSignals(False)
            try:
                self._warnRegionStay(str(e))
            except RuntimeError:  # no running event loop (page used outside the app)
                logger.warning("Dynamic-mesh region switch refused: %s", e)
            return False

    @qasync.asyncSlot(str)
    async def _warnRegionStay(self, message):
        await AsyncMessageBox().warning(
            self, self.tr('Warning'),
            self.tr('The region was not changed. Correct this value first:') + '\n' + message)


# ── S5-1 part 4: the page's own controls through foamflow/commands/dynamic_mesh/page_rules.py ──
# (appended at the module tail so no register-cited line above moves)
from foamflow.commands.dynamic_mesh import page_rules as dm_page_rules  # noqa: E402


def _rawAdvancedValues(self) -> dict:
    """The Raw Advanced Dictionary box as the plain dict dynamic_mesh.raw_advanced.set takes."""
    return {'raw_advanced_dict': self._rawAdvancedDict.toPlainText()}


DynamicMeshPage.rawAdvancedValues = _rawAdvancedValues


# ── S5-1 part 4: the rigid-body Solver group and the Bodies list through
# foamflow/commands/dynamic_mesh/rbd_rules.py (the rules of dynamic_mesh.rigid_body.*) ──
from foamflow.commands.dynamic_mesh import rbd_rules as dm_rbd_rules  # noqa: E402

_RBD_SOLVER_BOXES = (('velocity_integration_coefficient', 'rbdVelCoeff'),
                     ('position_integration_coefficient', 'rbdPosCoeff'),
                     ('off_centering_acceleration_coefficient', 'rbdAccOffCoeff'),
                     ('off_centering_velocity_coefficient', 'rbdVelOffCoeff'),
                     ('acceleration_relaxation_factor', 'rbdRelaxation'),
                     ('acceleration_damping_factor', 'rbdDamping'))


def _rbdSolverValues(self) -> dict:
    """The Solver group as the plain dict dynamic_mesh.rigid_body.solver.set takes: the
    solver and the text of every box (the rule reads the chosen solver's boxes only)."""
    values = {'solver': self._ui.rbdSolverCombo.currentData().value}
    for key, name in _RBD_SOLVER_BOXES:
        values[key] = getattr(self._ui, name).text()
    return values


DynamicMeshPage.rbdSolverValues = _rbdSolverValues


# ── R-DM2 (one code path, owner's answer to Q-RDM-1 of 2026-11-18: option B) ──
# The page keeps its draft. Save applies every panel to a staged copy of the draft (the
# panels' sentences as before), then sends that copy to dynamic_mesh.model.set, the
# operation an API client calls with the same model: it checks it by the rules the Save
# applies and stores /dynamicMesh at once. Only then does the copy become the draft. The old
# body is kept as DynamicMeshPage._saveLocal (no project open only).
@qasync.asyncSlot()
async def _DynamicMeshPage_save_routed(self):
    if not coredb.loaded():
        return await self._saveLocal.__wrapped__(self)
    try:
        staged = self._stagedCopy()
    except ValueError as e:
        await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
        return False
    from lxml import etree
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    from foamflow.commands.dynamic_mesh import held_imports
    imports = held_imports.collect(staged)     # D-DM3 item 2: the six-DoF tables the draft holds
    params = {'xml': etree.tostring(staged.toElement('dynamicMesh'), encoding='unicode'),
              **({'imports': imports} if imports else {})}
    try:
        result = session().call('dynamic_mesh.model.set', params)
    except CommandError as exc:
        await AsyncMessageBox().warning(self, self.tr('Warning'), exc.message)
        return False
    dm_rules.adopt(self._dynamicMeshRoot, staged)      # the draft follows what was stored
    held_imports.drop(self._dynamicMeshRoot)           # stored with the model
    self._draftBaseline = self._dynamicMeshRoot.toElement('dynamicMesh')
    from foamflow.view.setup.dynamic_mesh.physics_notice import show_warnings
    show_warnings(self, (result or {}).get('warnings'))     # DMPHYS A1-A3: accepted, with the consequence
    return self._refreshPanelsAfterSave()


DynamicMeshPage._saveLocal = DynamicMeshPage.save
DynamicMeshPage.save = DynamicMeshPage._DynamicMeshPage_save_routed = _DynamicMeshPage_save_routed


# D-DM3 item 2: a draft that holds an imported six-DoF table not yet saved has an edit, though
# its XML may equal the baseline (the same file name imported again); showing the page again
# keeps it.
_DynamicMeshPage_draftIsClean_xml = DynamicMeshPage._draftIsClean


def _DynamicMeshPage_draftIsClean(self):
    from foamflow.commands.dynamic_mesh import held_imports
    return _DynamicMeshPage_draftIsClean_xml(self) and not held_imports.any_held(self._dynamicMeshRoot)


DynamicMeshPage._draftIsClean = _DynamicMeshPage_draftIsClean


# DMPHYS phase 5, FF-0393 (2026-11-20), at the tail (FF-H712: lines 334-361 are cited): after a
# successful Save the engine page is reloaded from the adopted model, so its baseline is the stored
# engine and a later Save merges against what was stored, not against the first load.
_DynamicMeshPage_refreshPanelsAfterSave_engineStale = DynamicMeshPage._refreshPanelsAfterSave


def _DynamicMeshPage_refreshPanelsAfterSave(self):
    out = _DynamicMeshPage_refreshPanelsAfterSave_engineStale(self)
    if resolveMoverType(self._dynamicMesh) == MoverType.MULTI_VALVE_ENGINE:
        self._enginePage.load(self._dynamicMesh.multiValveEngine, self._dynamicMesh.topoChanger,
                              self._dynamicMesh.zonesGenerator, self._dynamicMesh.meshSequence)
    return out


DynamicMeshPage._refreshPanelsAfterSave = _DynamicMeshPage_refreshPanelsAfterSave


# GW.6 lane A (widget audit out_D1 pages_setup/07_dynamic_mesh, owner decision 2026-12-07; module tail, FF-H712).
# Page order: Motion, Moving-Body Remeshing, then Topology Tools (collapsed while every tool is off, its rows in
# four sub-groups, topology_tools_panel.py), then one "Checks and generated output" heading over Preflight,
# Expert / Raw Overrides, Generated OpenFOAM Output, Boundary-Condition Impact and the dynamicMeshDict
# Preview. Widgets are moved, never renamed; the engine rule that hides Topology Tools hides its block too.
from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType  # noqa: E402
def _topologyToolsOn(panel) -> bool:
    return bool((panel._topoType.currentData() or TopoChangerType.NONE) != TopoChangerType.NONE
                or panel._meshSequenceEnabled.isChecked() or panel._distributorEnabled.isChecked()
                or panel._zonesText.toPlainText().strip())


def _syncTopologyBlock(self):
    block = getattr(self, '_topologyToolsSection', None)
    if block is None:
        return
    block.setVisible(not self._topologyToolsPanel.isHidden())
    if _topologyToolsOn(self._topologyToolsPanel):
        block.setCollapsed(False)


def _regroupDynamicMesh(self):
    from PySide6.QtWidgets import QLabel
    layout = self._ui.mainLayout
    panel = self._topologyToolsPanel
    layout.removeWidget(panel)
    section = CollapsibleGroup(self.tr('Topology Tools'), 'dynamicMeshTopologyTools', self)
    panel.setTitle('')
    panel.setFlat(True)
    section.setBodyWidget(panel)
    layout.insertWidget(layout.indexOf(self._remeshPanel) + 1, section)
    self._topologyToolsSection = section
    section.setCollapsed(True)
    _syncTopologyBlock(self)

    layout.removeWidget(self._advancedGroup)
    heading = QLabel(self.tr('Checks and generated output'), self)
    heading.setObjectName('dynamicMeshChecksHeading')
    heading.setProperty('role', 'heading')
    heading.setStyleSheet('font-weight: bold; margin-top: 8px;')
    at = layout.indexOf(self._preflightPanel)
    layout.insertWidget(at, heading)
    layout.insertWidget(layout.indexOf(self._preflightPanel) + 1, self._advancedGroup)
    self._checksHeading = heading
    _remeshFormulationFirst(self)


def _remeshFormulationFirst(self):
    """Formulation is the first row of Moving-Body Remeshing; while it is Off the panel's other blocks
    (presets, essentials, the tabs) hide; the formulation's own note says the case is written as without it.
    The blocks keep their values and the panel's apply() reads them as before."""
    from PySide6.QtWidgets import QGroupBox
    from foamflow.base.dynamic_mesh.remesh_settings import RemeshFormulation
    panel = self._remeshPanel
    group = panel.findChild(QGroupBox, 'remeshFormulationGroup')
    host = group.parentWidget() if group is not None else None
    if group is None or host is None or host.layout() is None:
        return
    host.layout().removeWidget(group)
    lay = panel.layout()
    lay.insertWidget(0, group)
    from foamflow.view.widgets.layout_items import layoutWidgets
    others = [w for w in layoutWidgets(lay) if w is not group]
    held = []

    def sync(*_):
        off = panel._formulation.currentData() in (None, RemeshFormulation.OFF)
        if off:
            for w in others:
                if not w.isHidden() and w not in held:
                    held.append(w)
                    w.hide()
        else:
            while held:
                held.pop().show()
    panel._formulation.currentIndexChanged.connect(sync)
    self._remeshOffSync = sync
    sync()


def _afterUpdatePageGw6(self):
    _syncTopologyBlock(self)
    if hasattr(self, '_remeshOffSync'):
        self._remeshOffSync()


# view wiring only (gw6_regroup.wrap_method): the regroup runs after the page's own build and refresh
from foamflow.view.setup import gw6_regroup as _gw6  # noqa: E402
_gw6.wrap_method(DynamicMeshPage, '_updatePage', _afterUpdatePageGw6)
_gw6.wrap_method(DynamicMeshPage, '__init__', _regroupDynamicMesh)


# owner 2026-12-17 (lane r1119-f): the engine page's read-only "Mesh Location" follows the region edited here
# (the Topology Tools panel reads it from the motion it loads).
def _afterUpdatePageMeshLocation(self):
    self._enginePage.setMeshRegion(self._rname)


_gw6.wrap_method(DynamicMeshPage, '_updatePage', _afterUpdatePageMeshLocation)
