# -*- coding: utf-8 -*-
"""Moving-body remeshing group of the Dynamic Mesh page.

Tabs: General (Formulation, Bodies, Mesh source and eligibility, Run mode), Zones, Remeshing
(Trigger, Sizing, Mesh scale info), Layers & Contact, Recovery, Transfer, Acceptance. The panel edits ``dynamicMesh.remesh`` in memory
(``load`` / ``apply``) exactly like TopologyToolsPanel; the page's save path
and the DynamicMeshService write it to CoreDB under the CoreDB transaction.
Zones are built automatically from the mesh, so the user never draws or sizes
them: the Zones group only holds the advanced parameters, collapsed by default.
"""

import logging
from enum import Enum

import qasync
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QDialog, QDialogButtonBox, QListWidget, QListWidgetItem, QPushButton, QSpinBox, QTabWidget,
    QToolButton, QVBoxLayout, QWidget,
)

from foamflow.commands.errors import CommandError, ValidationFailed
from foamflow.commands.remesh import analysis as remesh_analysis, rules as remesh_rules
from foamflow.view.setup.fit_label import FitLabel
from foamflow.view.widgets.narrow_widgets import WrapCheckBox, wrapRow
from foamflow.view.widgets.layout_sizing import FORM_ROW_SPACING, GROUP_MARGIN, STANDARD_INPUT_HEIGHT
from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType
from foamflow.base.dynamic_mesh.remesh_settings import (
    ARCHIVE_MODE_LABELS, COMPRESSIBLE_LABELS, FORMULATION_LABELS, RUN_MODE_LABELS, VOLUME_POLICY_LABELS,
    DT_AFTER_EVENT_LABELS, TRANSFER_ORDER_LABELS, DtAfterEvent, TransferOrder,
    GMSH_PAUSED_REFUSAL, WHOLE_MESH_RIGID_NOTE, ArchiveMode, BackendOverride, CompressibleTransfer, MappingMethod, RemeshFormulation,
    ContactLubrication, RunMode, VolumePolicy, U_REF_DEFAULT, U_REF_MIN,
)
from foamflow.services.dynamic_mesh.remesh.contracts import (
    Generator, ProvenanceStatus, Remeshability, ZoneParameters,
)
from foamflow.services.dynamic_mesh.remesh.gui_adapter import defaultProvider
from foamflow.view.setup.dynamic_mesh import remesh_acceptance_panel as acceptance_panel
from foamflow.view.setup.dynamic_mesh import remesh_advanced_panel as advanced_panel
from foamflow.view.setup.dynamic_mesh import remesh_panel_ux as ux_mod
from foamflow.core_utils import tasks

logger = logging.getLogger(__name__)

# FA-RB-003: the remesh backends a user can pick. While snappyHexMesh is the only one, the Backend override row is
# hidden; the stored value is still loaded and saved unchanged.
AVAILABLE_BACKENDS = (BackendOverride.SNAPPY,)

_GENERATOR_LABELS = {
    Generator.SNAPPY: 'snappyHexMesh',
    Generator.GMSH: 'Gmsh',
    Generator.UNKNOWN: 'Unknown',
}
_STATUS_LABELS = {
    ProvenanceStatus.MATCHED: 'Matched',
    ProvenanceStatus.STALE: 'Stale (the record does not match the mesh on disk; ignored)',
    ProvenanceStatus.MISSING: 'Missing',
}
def _layerSourceText(view):
    if view.layer_source == 'recorded':
        text = "From the FoamMesh record (recorded per-cell membership)"
    elif view.layer_source == 'detected':
        text = "Reconstructed from mesh shape"
    else:
        return "Not evaluated"
    return text + (f". {view.layer_note}" if view.layer_note else "")


_REMESHABILITY_LABELS = {
    Remeshability.ELIGIBLE: 'Eligible',
    Remeshability.ELIGIBLE_RECONSTRUCTED: 'Eligible (some data reconstructed)',
    Remeshability.INELIGIBLE: 'Ineligible',
}


def _spin(parent, name, lo, hi, value, tip, decimals=None, step=None):
    box = ux_mod.SciSpinBox(parent) if decimals is not None else QSpinBox(parent)
    box.setObjectName(name)
    if decimals is not None:
        box.setDecimals(decimals)
    box.setRange(lo, hi)
    if step is not None:
        box.setSingleStep(step)
    box.setValue(value)
    box.setToolTip(tip)
    box.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    box.setFixedHeight(STANDARD_INPUT_HEIGHT)        # UI-F-017: one input height
    return box


def _combo(parent, name):
    combo = QComboBox(parent)
    combo.setObjectName(name)
    # A long item must not set the width of the page (the settings sheet is narrow).
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(8)
    return combo


def _group(title, name, parent):
    group = QGroupBox(title, parent)
    group.setObjectName(name)
    form = QFormLayout(group)
    form.setHorizontalSpacing(10)
    form.setVerticalSpacing(FORM_ROW_SPACING)
    form.setContentsMargins(GROUP_MARGIN, GROUP_MARGIN, GROUP_MARGIN, GROUP_MARGIN)  # UI-F-018
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    return group, form


def _note(text, name, parent):
    label = FitLabel(text, parent)
    label.setObjectName(name)
    return label


class MeshScaleInfoDialog(QDialog):
    """Cell count, cell size range, skewness and non-orthogonality of the case mesh."""

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.setObjectName('remeshMeshScaleInfoDialog')
        self.setWindowTitle(self.tr('Mesh scale info'))
        layout = QVBoxLayout(self)
        if info is None:
            text = self.tr('No mesh loaded')
        else:
            text = (self.tr('Cells: {n}\nSmallest cell size: {lo:.6g} m\nLargest cell size: {hi:.6g} m\n'
                            'Maximum skewness: {sk:.4g}\nMaximum non-orthogonality: {no:.4g} deg').format(
                n=info.n_cells, lo=info.min_cell_size, hi=info.max_cell_size,
                sk=info.max_skewness, no=info.max_non_orthogonality))
        self._label = QLabel(text, self)
        self._label.setObjectName('remeshMeshScaleInfoLabel')
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._label)
        layout.addWidget(_note(self.tr('Cell size is the cube root of the cell volume.'),
                               'remeshMeshScaleInfoNote', self))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class RemeshPanel(QGroupBox):
    """Editor and read-only status for moving-body local remeshing."""

    zonePreviewRequested = Signal()
    eligibilityRefreshRequested = Signal()
    meshScaleInfoRequested = Signal()

    def __init__(self, parent=None, provider=None, analyse=False, ux=True):
        """``analyse=True`` plugs in the real analysis: eligibility on the case
        mesh (off the GUI thread) and the working zone preview. Without it the
        panel only shows what ``provider`` says."""
        super().__init__("Moving-Body Remeshing", parent)
        self.setObjectName('remeshPanel')
        self._model = None
        self._rname = ''
        self._ux = ux                       # False only for the probe that reads the recommended values
        self._analyse = analyse
        self._previewDialog = None
        if analyse and provider is None:
            from foamflow.services.dynamic_mesh.remesh.eligibility_provider import RealEligibilityProvider
            provider = RealEligibilityProvider(self._analysisInputs)
        self._provider = provider if provider is not None else defaultProvider()
        self._view = None

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        self._checkMeshRemembered = None     # the user's own "check every step" while meshPreview forces it
        layout.addWidget(self._buildPresets())          # presets first, then the essentials, then the tabs
        self._essentials = self._buildEssentials()
        layout.addWidget(self._essentials)
        self._tabs = QTabWidget(self)
        self._tabs.setObjectName('remeshTabs')
        self._tabs.setDocumentMode(True)
        layout.addWidget(self._tabs)
        self._addTab('General', 'remeshGeneralTab',
                     self._buildFormulation(), self._buildBodies(), self._buildSource(), self._buildRun(),
                     self._buildStorage())
        self._addTab('Zones', 'remeshZonesTab', self._buildZones())
        self._addTab('Remeshing', 'remeshRemeshingTab', self._buildTrigger(), self._buildSizing())
        self._addTab('Layers && Contact', 'remeshLayersContactTab', self._buildLayers(), self._buildContact(),
                     self._buildContactModel())
        self._addTab('Recovery', 'remeshRecoveryTab', self._buildRecovery())
        self._addTab('Transfer', 'remeshTransferTab', self._buildTransfer())
        self._addTab('Acceptance', 'remeshAcceptanceTab', acceptance_panel.build(self, self._tabs))
        self._addTab('Advanced', 'remeshAdvancedTab', advanced_panel.build(self, self._tabs))
        self._wrapFormLabels()

        self._formulation.currentIndexChanged.connect(self._updateEnabledState)
        self._runMode.currentIndexChanged.connect(self._runModeChanged)
        self._archiveMode.currentIndexChanged.connect(self._updateEnabledState)
        self._archiveMode.activated.connect(self._confirmDeleteMode)      # user picks only (package A item 6)
        self._archiveOldTimes.toggled.connect(self._updateEnabledState)
        self._adaptiveNarrowing.toggled.connect(self._updateEnabledState)
        self._contactModel.toggled.connect(self._updateEnabledState)
        self._contactLubrication.currentIndexChanged.connect(self._updateEnabledState)
        self._compressible.currentIndexChanged.connect(self._updateEnabledState)
        self._meshScaleButton.clicked.connect(self.meshScaleInfoRequested)
        self._connectPresetWatchers()
        self._tabHelp()
        self._formulation.currentIndexChanged.connect(self._formulationChanged)
        if analyse:
            self.zonePreviewRequested.connect(self._previewZones)
            self.eligibilityRefreshRequested.connect(self._refreshAnalysis)
            from foamflow.base.event_bus import EventBus
            EventBus().onMeshLoading.asyncConnect(self._onMeshLoading, obj=self)
        self.meshScaleInfoRequested.connect(self._showMeshScaleInfo)
        if ux:
            self._uxBusy = True
            ux_mod.decorate(self)
        self._updateEnabledState()

    # ── construction ──────────────────────────────────────────────────────

    def _addTab(self, title, name, *groups):
        page = QWidget(self._tabs)
        page.setObjectName(name)
        box = QVBoxLayout(page)
        box.setContentsMargins(4, 8, 4, 4)
        box.setSpacing(8)
        for group in groups:
            box.addWidget(group)
        box.addStretch(1)
        self._tabs.addTab(page, title)

    def _buildRun(self):
        group, form = _group("Run mode and limits", 'remeshRunGroup', self)
        self._runMode = _combo(group, 'remeshRunModeCombo')
        for mode in RunMode:
            self._runMode.addItem(RUN_MODE_LABELS[mode], mode)
        self._runMode.setToolTip(
            "Full run solves the flow. Preview mesh motion moves the body and remeshes and checks the "
            "mesh at every step without solving any flow, to see whether the mesh survives the motion.")
        form.addRow("Run", self._runMode)
        self._archiveOldTimes = WrapCheckBox("Archive old time directories", group)
        self._archiveOldTimes.setObjectName('remeshArchiveOldTimesCheck')
        self._archiveOldTimes.setToolTip(
            "Move the time directories of earlier segments of the run into an archive folder so the "
            "case folder stays small. Turn off to leave them in place.")
        form.addRow(self._archiveOldTimes)
        self._keepTimes = _spin(group, 'remeshKeepTimesSpin', 1, 1000000, 3,
                                "How many of the latest time directories stay in the case folder "
                                "when old ones are archived.")
        form.addRow("Time directories kept", self._keepTimes)
        self._checkMeshEveryStep = WrapCheckBox("Check the mesh at every step", group)
        self._checkMeshEveryStep.setObjectName('remeshCheckMeshEveryStepCheck')
        self._checkMeshEveryStep.setToolTip(
            "Run checkMesh after every step instead of only at the check interval. Slower but catches a "
            "bad mesh at once. Always on for Preview mesh motion.")
        form.addRow(self._checkMeshEveryStep)
        self._maxTotalCells = _spin(group, 'remeshMaxTotalCellsSpin', 0, 2000000000, 0,
                                    "Stop the run with a named 'budget' stop when the remeshed mesh would hold "
                                    "more cells than this. The case stays at the last accepted event and can be "
                                    "resumed after raising the limit. 0 = no limit.")
        form.addRow("Total cell limit (0 = off)", self._maxTotalCells)
        return group

    def _buildStorage(self):
        group, form = _group("Storage", 'remeshStorageGroup', self)
        self._archiveMode = _combo(group, 'remeshArchiveModeCombo')
        for mode in ArchiveMode:
            self._archiveMode.addItem(ARCHIVE_MODE_LABELS[mode], mode)
        self._archiveMode.setToolTip(
            "What happens to old time directories when archiving is on (see Run). Moving them inside the case "
            "folder frees no disk space; compressing, moving to another drive or deleting does. A restart always "
            "keeps the newest times and every time that holds mesh files the latest time needs.")
        form.addRow("Old time directories", self._archiveMode)
        row = QWidget(group)
        box = QHBoxLayout(row)
        box.setContentsMargins(0, 0, 0, 0)
        self._archiveDir = QLineEdit(row)
        self._archiveDir.setObjectName('remeshArchiveDirEdit')
        self._archiveDir.setPlaceholderText("Folder or drive for archived times")
        self._archiveDir.setToolTip(
            "The folder old time directories are moved to (it can be on another drive). The case gets its own "
            "subfolder there. Used only when the old time directories are moved to another folder.")
        self._archiveDirBrowse = QPushButton("Browse...", row)
        self._archiveDirBrowse.setObjectName('remeshArchiveDirBrowseButton')
        self._archiveDirBrowse.clicked.connect(self._browseArchiveDir)
        box.addWidget(self._archiveDir, 1)
        box.addWidget(self._archiveDirBrowse)
        form.addRow("Archive folder", row)
        self._diskBudget = _spin(group, 'remeshDiskBudgetSpin', 0.0, 1000000.0, 0.0,
                                 "The most the case folder may hold, in GB. Before every solver chunk and every "
                                 "remesh event the run checks that the next step fits; if not, it archives what it "
                                 "can and otherwise stops with a disk stop that a restart resumes from. 0 means no limit.",
                                 decimals=2, step=1.0)
        self._diskBudget.setSpecialValueText("Off")
        form.addRow("Disk budget for the case (GB)", self._diskBudget)
        self._diskFloor = _spin(group, 'remeshDiskFloorSpin', 0.0, 1000000.0, 0.0,
                                "Free space that must stay on the drive of the case, in GB. The run stops cleanly "
                                "before a step would take the drive below it. 0 means no limit.",
                                decimals=2, step=1.0)
        self._diskFloor.setSpecialValueText("Off")
        form.addRow("Free space to keep (GB)", self._diskFloor)
        self._checkpointsKept = _spin(group, 'remeshCheckpointsKeptSpin', 1, 50, 2,
                                      "How many event checkpoints (full copies of the restart state taken before "
                                      "an event) stay on disk. Only the newest is used to undo an event; the "
                                      "others are for inspection.")
        form.addRow("Event checkpoints kept", self._checkpointsKept)
        self._compressCheckpoints = WrapCheckBox("Compress older event checkpoints", group)
        self._compressCheckpoints.setObjectName('remeshCompressCheckpointsCheck')
        self._compressCheckpoints.setToolTip(
            "Pack the kept checkpoints other than the newest into compressed files. The newest stays "
            "unpacked, so undoing an event is not slower.")
        form.addRow(self._compressCheckpoints)
        form.addRow(_note("Solver output stays in ASCII: remeshing reads the fields as text, so compression is "
                          "applied to old times and checkpoints, not to the times being written.",
                          'remeshStorageGuidance', group))
        return group

    DELETE_CONFIRM_TEXT = remesh_rules.DELETE_CONFIRM_TEXT     # the question of remesh.settings.check


    def _confirmDeleteMode(self, index):
        """Choosing 'Delete' asks first; declining puts the previous mode back. Programmatic loads do not ask."""
        if not remesh_rules.delete_needs_confirm(None, self._archiveMode.itemData(index)):
            self._lastArchiveIndex = index
            return
        from PySide6.QtWidgets import QMessageBox
        answer = QMessageBox.warning(self, "Delete old time directories", self.DELETE_CONFIRM_TEXT,
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                     QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self._lastArchiveIndex = index
        else:
            self._archiveMode.setCurrentIndex(getattr(self, '_lastArchiveIndex', 0))
    def _browseArchiveDir(self):
        chosen = QFileDialog.getExistingDirectory(self, "Archive folder", self._archiveDir.text())
        if chosen:
            self._archiveDir.setText(chosen)

    def _buildSizing(self):
        group, form = _group("Window and sizing", 'remeshSizingGroup', self)
        self._keepInteriorRefinement = WrapCheckBox("Keep interior refinement", group)
        self._keepInteriorRefinement.setObjectName('remeshKeepInteriorRefinementCheck')
        self._keepInteriorRefinement.setToolTip(
            "Keep the refinement regions of the original mesh inside the rebuilt window instead of "
            "meshing the window at one uniform size.")
        form.addRow(self._keepInteriorRefinement)
        self._gapCells = _spin(group, 'remeshGapCellsSpin', 0, 100, 3,
                               "Number of cells kept across a narrow gap between a body and a wall or "
                               "another body. 0 turns gap refinement off.")
        form.addRow("Cells across a gap (0 = off)", self._gapCells)
        self._maxLayerSizeJump = _spin(group, 'remeshMaxLayerSizeJumpSpin', 1.0, 1000.0, 4.0,
                                       "Largest allowed size ratio between neighbouring cells where "
                                       "the rebuilt mesh meets the layers.",
                                       decimals=3, step=0.5)
        form.addRow("Max layer size jump", self._maxLayerSizeJump)
        self._backgroundCellSize = _spin(group, 'remeshBackgroundCellSizeSpin', 0.0, 1e9, 0.0,
                                         "Cell size in metres of the coarse background mesh used to "
                                         "rebuild the window. 0 lets the program choose it from the "
                                         "existing mesh.",
                                         decimals=6, step=0.001)
        form.addRow("Background cell size (m, 0 = automatic)", self._backgroundCellSize)
        self._interfaceLevels = _spin(group, 'remeshInterfaceLevelsSpin', 0, 10, 0,
                                      "Extra refinement levels on the surface where the rebuilt window "
                                      "meets the rest of the mesh.")
        form.addRow("Interface refinement levels", self._interfaceLevels)
        self._featureExtraLevels = _spin(group, 'remeshFeatureExtraLevelsSpin', 0, 5, 1,
                                         "Extra refinement levels on the corners and edges of the stepped surface "
                                         "where the rebuilt window meets the rest of the mesh. 1 keeps the "
                                         "interface coverage. 0 drops 3D coverage to 0.82 and gives a 2D "
                                         "skewness of 10 (REPORT_windows2.md), but the window grows far less. "
                                         "If the coverage check fails, one more level than this setting may be "
                                         "added silently.")
        form.addRow("Extra refinement at window interfaces", self._featureExtraLevels)
        self._interfaceCornersOnly = WrapCheckBox("Refine only interface corners", group)
        self._interfaceCornersOnly.setObjectName('remeshInterfaceCornersOnlyCheck')
        self._interfaceCornersOnly.setToolTip(
            "Refine only the stair corners of the window interface by the extra levels above, not a "
            "cell-wide band along all of it. The rebuilt window has far fewer cells, so the mesh grows less.")
        form.addRow(self._interfaceCornersOnly)
        self._windowReleaseDistance = _spin(
            group, 'remeshWindowReleaseDistanceSpin', 0.0, 1000.0, 3.0,
            "Fine cells farther than this many blending distances (the body's outerDistance) from the body are "
            "returned to the background cell size when the window is rebuilt, one refinement level per event, so "
            "the trail a travelling body leaves does not keep the mesh growing. 0 keeps every fine cell. 3 is the default: it kept an oscillating or travelling body's mesh within 1.3 to 1.4 times its first size in the 2D ladder. The "
            "distance is never taken inside the band the growing window fills (see the hysteresis).",
            decimals=3, step=0.5)
        form.addRow("Release trail beyond (outerDistances, 0 = off)", self._windowReleaseDistance)
        self._windowReleaseHysteresis = _spin(
            group, 'remeshWindowReleaseHysteresisSpin', 0.0, 10.0, 0.25,
            "Safety band between the cells a growing window takes in and the cells the release coarsens, as a "
            "fraction of the growth distance. It stops a cell being refined by the growth and coarsened by the "
            "release on alternate events.",
            decimals=3, step=0.05)
        form.addRow("Release hysteresis", self._windowReleaseHysteresis)
        self._meshScaleButton = QPushButton("Mesh scale info...", group)
        self._meshScaleButton.setObjectName('remeshMeshScaleInfoButton')
        self._meshScaleButton.setToolTip(
            "Show the smallest and largest cell size, the worst skewness and non-orthogonality and the "
            "number of cells of the case mesh.")
        form.addRow(self._meshScaleButton)
        return group

    def _buildLayers(self):
        group, form = _group("Body layers", 'remeshLayersGroup', self)
        self._keepWallLayers = WrapCheckBox("Keep wall layers", group)
        self._keepWallLayers.setObjectName('remeshKeepWallLayersCheck')
        self._keepWallLayers.setToolTip(
            "Keep the boundary-layer cells on walls untouched when the window is rebuilt, so the near-wall "
            "resolution does not change.")
        form.addRow(self._keepWallLayers)
        self._rebuildBodyLayers = WrapCheckBox("Rebuild body layers", group)
        self._rebuildBodyLayers.setObjectName('remeshRebuildBodyLayersCheck')
        self._rebuildBodyLayers.setToolTip(
            "Release the moving body's rigid zone into the rebuilt window and add its prism layers again on the "
            "rebuilt surface, so the near-body mesh is regenerated at every event and the buffer ends on the wall. "
            "Off: the layers stay in the rigid zone and move with the body unchanged. The layer count, first "
            "thickness and expansion below default to the layers the mesh already has.")
        form.addRow(self._rebuildBodyLayers)
        self._bodyLayerCount = _spin(
            group, 'remeshBodyLayerCountSpin', 0, 60, 0,
            "Number of body layers to rebuild. 0 = the number the mesh has (measured from the case mesh).")
        form.addRow("Body layers", self._bodyLayerCount)
        self._bodyLayerFirst = _spin(
            group, 'remeshBodyLayerFirstSpin', 0.0, 1.0, 0.0,
            "Thickness of the first body layer next to the wall, in metres. 0 = the thickness the mesh has.",
            decimals=6, step=0.0005)
        form.addRow("First layer thickness", self._bodyLayerFirst)
        self._bodyLayerExpansion = _spin(
            group, 'remeshBodyLayerExpansionSpin', 0.0, 3.0, 0.0,
            "Growth ratio between successive body layers (a value below 1 is taken as 1). 0 = the ratio the mesh has.",
            decimals=3, step=0.05)
        form.addRow("Layer expansion ratio", self._bodyLayerExpansion)
        return group

    def _buildContact(self):
        group, form = _group("Contact detection", 'remeshContactGroup', self)
        self._adaptiveNarrowing = WrapCheckBox("Adaptive narrowing", group)
        self._adaptiveNarrowing.setObjectName('remeshAdaptiveNarrowingCheck')
        self._adaptiveNarrowing.setToolTip(
            "Let the protected zone around a body become thinner automatically when the body gets close "
            "to a wall or another body.")
        form.addRow(self._adaptiveNarrowing)
        self._minProtectedRings = _spin(group, 'remeshMinProtectedRingsSpin', 0, 50, 0,
                                        "Fewest rings of cells that stay protected around the body when "
                                        "the zone is narrowed.")
        form.addRow("Minimum protected rings", self._minProtectedRings)
        self._minBufferCellsFloor = _spin(group, 'remeshMinBufferCellsFloorSpin', 1, 200, 3,
                                          "Fewest buffer cells that are kept when the zone is narrowed.")
        form.addRow("Minimum buffer cells (floor)", self._minBufferCellsFloor)
        self._contactGapCells = _spin(group, 'remeshContactGapCellsSpin', 1.0, 1000.0, 1.0,
                                      "The run stops as contact when the gap between the body and a wall "
                                      "or body is smaller than this many local cell sizes.",
                                      decimals=3, step=0.1)
        form.addRow("Contact gap (cell sizes)", self._contactGapCells)
        return group

    def _buildContactModel(self):
        group, form = _group("Contact (bounce on a wall)", 'remeshContactModelGroup', self)
        self._contactModel = WrapCheckBox("Bounce on the wall (contact model)", group)
        self._contactModel.setObjectName('remeshContactModelCheck')
        self._contactModel.setToolTip(
            "Off: the run stops at the named 'contact' stop when the body gets within the contact gap of a wall. "
            "On: a soft-sphere spring and damper on the body (a rigid-body restraint evaluated every step) stops "
            "the body above the wall and lets it bounce with the restitution below.")
        form.addRow(self._contactModel)
        self._contactRestitution = _spin(group, 'remeshContactRestitutionSpin', 0.01, 1.0, 0.5,
                                         "Dry restitution coefficient of the body on the wall (rebound speed over "
                                         "impact speed without fluid). 0.5 is a generic mid-range placeholder, not a measured value: set it for your material.",
                                         decimals=3, step=0.01)
        form.addRow("Dry restitution", self._contactRestitution)
        self._contactDistance = _spin(group, 'remeshContactDistanceSpin', 0.0, 1e6, 0.0,
                                      "Physical contact distance in metres (surface roughness or asperity height): "
                                      "solid contact starts at this gap. 0: only the numerical minimum gap applies. "
                                      "The contact starts no closer to the wall than the Contact gap above allows, "
                                      "whatever is set here.", decimals=9, step=1e-5)
        form.addRow("Contact distance (m)", self._contactDistance)
        self._contactTime = _spin(group, 'remeshContactTimeSpin', 0.0, 1e6, 0.0,
                                  "Duration of the contact in seconds; sets the spring stiffness. 0: 20 solver "
                                  "steps. It must span at least 8 steps; the rebound must not change when it is "
                                  "halved (check once).", decimals=6, step=0.001)
        form.addRow("Contact time (s, 0 = 20 steps)", self._contactTime)
        self._contactStiffness = _spin(group, 'remeshContactStiffnessSpin', 0.0, 1e15, 0.0,
                                       "Spring stiffness in N/m. 0: from the contact time and the restitution "
                                       "(recommended).", decimals=3, step=100.0)
        form.addRow("Stiffness (N/m, 0 = from time)", self._contactStiffness)
        self._contactLubrication = _combo(group, 'remeshContactLubricationCombo')
        for key, label in ((ContactLubrication.NONE, 'Off'), (ContactLubrication.SPHERE, 'Sphere against a wall'),
                           (ContactLubrication.CYLINDER, 'Cylinder against a wall')):
            self._contactLubrication.addItem(label, key)
        self._contactLubrication.setToolTip(
            "Analytic lubrication force on the thin film the mesh cannot resolve. It acts only below the resolved "
            "gap and is zero at that gap, so lubrication the mesh resolves is not counted twice.")
        form.addRow("Lubrication", self._contactLubrication)
        self._contactResolvedCells = _spin(group, 'remeshContactResolvedCellsSpin', 0.0, 1000.0, 3.0,
                                           "Minimum resolved gap in local cell sizes: the flow is resolved above "
                                           "this gap, the analytic lubrication force acts below it.",
                                           decimals=2, step=0.5)
        form.addRow("Resolved gap (cell sizes)", self._contactResolvedCells)
        self._contactWall = QLineEdit(group)
        self._contactWall.setObjectName('remeshContactWallEdit')
        self._contactWall.setPlaceholderText('nearest wall')
        self._contactWall.setToolTip("Name of the wall patch the body bounces on. Empty: the nearest planar wall "
                                     "patch to each body.")
        form.addRow("Wall patch", self._contactWall)
        form.addRow(_note("Three separate scales: the physical contact distance, the lubrication gap (resolved gap) "
                          "and the numerical minimum gap the mesh keeps (Contact gap, in cell sizes).",
                          'remeshContactModelGuidance', group))
        return group

    def _buildCompressible(self, group, form):
        self._compressible = _combo(group, 'remeshCompressibleTransferCombo')
        for mode in CompressibleTransfer:
            self._compressible.addItem(COMPRESSIBLE_LABELS[mode], mode)
        self._compressible.setToolTip(
            "Whether density and temperature are transferred to the rebuilt mesh. Automatic decides "
            "from the fields on disk: rho present, or R and pressure dimensions.")
        form.addRow("Compressible transfer", self._compressible)
        self._gasConstant = _spin(group, 'remeshGasConstantSpin', 0.0, 1e9, 0.0,
                                  "Specific gas constant R in J/(kg K) used to rebuild the density. "
                                  "0 means not set: the value is read from the case.",
                                  decimals=4, step=1.0)
        form.addRow("Gas constant R (0 = not set)", self._gasConstant)
        self._cv = _spin(group, 'remeshCvSpin', 0.0, 1e9, 0.0,
                         "Specific heat at constant volume in J/(kg K) used to rebuild the internal "
                         "energy. 0 means not set: the value is read from the case.",
                         decimals=4, step=1.0)
        form.addRow("Heat capacity cv (0 = not set)", self._cv)
        self._volumePolicy = _combo(group, 'remeshVolumePolicyCombo')
        for pol in VolumePolicy:
            self._volumePolicy.addItem(VOLUME_POLICY_LABELS[pol], pol)
        self._volumePolicy.setToolTip(
            "What the field transfer keeps when the rebuilt window has a slightly different volume than the "
            "removed cells (the mesher does not reproduce every stair corner). Preserve constants: a uniform "
            "field stays uniform and the integral changes by the volume change. Conserve the integral: the "
            "integral is kept to round-off and a uniform field shifts by the volume mismatch. Both numbers "
            "are reported for every event.")
        form.addRow("Volume mismatch policy", self._volumePolicy)
        self._transferOrder = _combo(group, 'remeshTransferOrderCombo')
        for order in TransferOrder:
            self._transferOrder.addItem(TRANSFER_ORDER_LABELS[order], order)
        self._transferOrder.setToolTip(
            "Accuracy of the field transfer onto the rebuilt cells. First order: each new cell takes the "
            "volume-weighted mean of the old cells it covers (monotone, smears sharp features). Second order: "
            "a limited gradient (Barth and Jespersen) is integrated over the exact intersections of old and "
            "new cells; no new extrema appear and the window integral is conserved as before. Costs more time "
            "and memory per event; first order is the fallback. The VoF alpha, Prime2Mean second moment and "
            "cell-zone inheritance rules always transfer at first order.")
        form.addRow("Transfer accuracy", self._transferOrder)
        self._dtAfterEvent = _combo(group, 'remeshDtAfterEventCombo')
        for mode in DtAfterEvent:
            self._dtAfterEvent.addItem(DT_AFTER_EVENT_LABELS[mode], mode)
        self._dtAfterEvent.setToolTip(
            "Time step after an event. Keep: unchanged. Reduce: the step is scaled down so that the Courant "
            "number of the rebuilt cells does not exceed the limit (maxCo of the controlDict when it adjusts "
            "the step, otherwise the largest Courant number the run had before the event). It is never "
            "increased.")
        form.addRow("Time step after an event", self._dtAfterEvent)
        self._fluxTransfer = WrapCheckBox("Carry face fluxes onto the rebuilt window", group)
        self._fluxTransfer.setObjectName('remeshFluxTransferCheck')
        self._fluxTransfer.setToolTip(
            "Incompressible cases: write the face velocity Uf (all time levels) and phi on the rebuilt window, "
            "divergence free with the fluxes through the interfaces to the retained mesh fixed, so the first "
            "pressure correction after an event has nothing to repair. Off: the solver rebuilds Uf from U and "
            "projects the flux on the whole mesh. Compressible and VoF cases are refused with a named reason "
            "and keep the solver's rebuild.")
        form.addRow(self._fluxTransfer)
        self._keepRateState = WrapCheckBox("Keep old-time (ddt0) fields", group)
        self._keepRateState.setObjectName('remeshKeepRateStateCheck')
        self._keepRateState.setToolTip(
            "Interpolate the CrankNicolson old-time fields (ddt0) onto the rebuilt window. Off: they are dropped, "
            "so the first step after an event restarts the time scheme.")
        form.addRow(self._keepRateState)
        self._sharpenInterface = WrapCheckBox("Sharpen the VoF interface", group)
        self._sharpenInterface.setObjectName('remeshSharpenInterfaceCheck')
        self._sharpenInterface.setToolTip(
            "VoF cases: rebuild the alpha interface sharp on the rebuilt window. Off: alpha is only interpolated.")
        form.addRow(self._sharpenInterface)

    def _runModeChanged(self):
        preview = self._runMode.currentData() == RunMode.MESH_PREVIEW
        if preview and self._checkMeshRemembered is None:
            self._checkMeshRemembered = self._checkMeshEveryStep.isChecked()
            self._checkMeshEveryStep.setChecked(True)
        elif not preview and self._checkMeshRemembered is not None:
            self._checkMeshEveryStep.setChecked(self._checkMeshRemembered)
            self._checkMeshRemembered = None
        self._updateEnabledState()

    def _checkMeshValue(self):
        """The user's own choice (not the forced one) for 'check every step'."""
        if self._checkMeshRemembered is not None:
            return self._checkMeshRemembered
        return self._checkMeshEveryStep.isChecked()

    def _buildFormulation(self):
        group, form = _group("Essentials: turn remeshing on", 'remeshFormulationGroup', self)
        self._formulation = _combo(group, 'remeshFormulationCombo')
        for formulation in RemeshFormulation:
            self._formulation.addItem(FORMULATION_LABELS[formulation], formulation)
        self._formulation.setToolTip(
            "Off leaves the case exactly as it is. Local window remesh rebuilds a "
            "window of cells around each moving body as it travels. Whole-mesh rigid "
            "motion moves the entire mesh with the body.")
        form.addRow("Formulation", self._formulation)
        self._formulationNote = _note("", 'remeshFormulationNote', group)
        form.addRow(self._formulationNote)
        self._formulation.currentIndexChanged.connect(self._updateFormulationNote)
        self._updateFormulationNote()
        return group

    def _buildEssentials(self):
        """What matters most, at a glance, with a jump to the tab that holds each part."""
        group, form = _group("Essentials at a glance", 'remeshEssentialsGroup', self)
        self._essentialsSummary = _note("", 'remeshEssentialsSummary', group)
        self._essentialsSummary.setTextFormat(Qt.TextFormat.RichText)
        form.addRow(self._essentialsSummary)
        buttons = []
        for text, name, tab, tip in (
                ("Run mode", 'remeshEssentialsRunButton', 'remeshGeneralTab',
                 "Open the General tab: turn remeshing on and choose a full run or a mesh-motion preview."),
                ("Window and sizing", 'remeshEssentialsWindowButton', 'remeshRemeshingTab',
                 "Open the Remeshing tab: when to remesh and how big the rebuilt window is."),
                ("Quality and acceptance", 'remeshEssentialsQualityButton', 'remeshAcceptanceTab',
                 "Open the Acceptance tab: the quality target and the fail lines a rebuilt mesh must meet.")):
            btn = QPushButton(text, group)
            btn.setObjectName(name)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _=False, t=tab: self._tabs.setCurrentWidget(self.findChild(QWidget, t)))
            buttons.append(btn)
        form.addRow(wrapRow(buttons, 6, group))     # the three jump buttons wrap onto a second line when narrow
        return group

    def _wrapFormLabels(self):
        """A long form-row caption wraps instead of fixing the panel's minimum width (460 px page limit)."""
        for form in self.findChildren(QFormLayout):
            for i in range(form.rowCount()):
                item = form.itemAt(i, QFormLayout.ItemRole.LabelRole)
                label = item.widget() if item is not None else None
                if isinstance(label, QLabel):
                    label.setWordWrap(True)

    def _tabHelp(self):
        for i, tip in enumerate((
                "Turn remeshing on, choose the run mode, see the bodies and the mesh source, set the storage.",
                "Window zones (advanced): the automatic zones around each body. The defaults normally stay.",
                "When to remesh (trigger) and Window and sizing.",
                "Body layers, contact detection and the contact model (bounce on a wall).",
                "Run and recovery: what the run tries before it stops.",
                "Field transfer: how the solution is carried onto the rebuilt cells.",
                "Quality and acceptance: the checks a rebuilt mesh must pass.",
                "Advanced settings: the former fixed constants of the remesh pipeline, today's values by default.")):
            self._tabs.setTabToolTip(i, tip)

    @staticmethod
    def _caseIsMultiRegion():
        """FA-RW2-9: True when the open case has several regions (the remesh run refuses those, run_gate.py)."""
        from foamflow.coredb import coredb
        try:
            return coredb.loaded() and len(coredb.CoreDB().getRegions()) > 1
        except Exception:                          # no usable database (panel used outside a project)
            logger.debug("Region count unavailable", exc_info=True)
            return False

    def _offerLocalWindow(self, offer, stored=None):
        """FA-RW2-9: show or hide the Local window remesh choice; a stored Local window value stays shown."""
        i = self._formulation.findData(RemeshFormulation.LOCAL_WINDOW)
        hide = not offer and stored is not RemeshFormulation.LOCAL_WINDOW
        self._formulation.view().setRowHidden(i, hide)
        self._formulation.model().item(i).setEnabled(not hide)

    def _local(self):
        return self._formulation.currentData() == RemeshFormulation.LOCAL_WINDOW

    def _uxChanged(self, *_):
        if self._ux and not getattr(self, '_uxBusy', True):
            ux_mod.refresh(self)

    def _uxRestyle(self, *_):
        ux_mod.restyle(self)

    def _buildPresets(self):
        group, form = _group("Preset (quick start)", 'remeshPresetGroup', self)
        self._preset = _combo(group, 'remeshPresetCombo')
        self._preset.addItem("Custom", '')
        for preset in remesh_rules.presets():
            self._preset.addItem(preset['label'], preset['key'])
        self._preset.setToolTip(
            "Fast, Balanced and Accurate set four settings in one click: the check interval, whether the mesh "
            "is checked at every step, the trail release distance and the continuity limit. Nothing else "
            "changes, and you can edit any of them afterwards: the panel then shows Custom. The preset is "
            "not saved on its own, only the settings are.")
        form.addRow("Preset", self._preset)
        self._presetNote = _note("", 'remeshPresetNote', group)
        form.addRow(self._presetNote)
        self._modifiedLabel = _note("", 'remeshModifiedLabel', group)
        form.addRow(self._modifiedLabel)
        self._presetBusy = False
        self._presetBase = ''
        self._preset.activated.connect(self._presetChosen)
        self._updatePresetNote()
        return group

    def _presetWidgets(self):
        return {'check_interval_steps': self._interval, 'check_mesh_every_step': self._checkMeshEveryStep,
                'window_release_distance': self._windowReleaseDistance, 'max_continuity_error': self._contErr}

    def _connectPresetWatchers(self):
        for w in self._presetWidgets().values():
            (w.toggled if isinstance(w, QCheckBox) else w.valueChanged).connect(self._presetValuesChanged)

    def presetValues(self) -> dict:
        w = self._presetWidgets()
        return {'check_interval_steps': w['check_interval_steps'].value(),
                'check_mesh_every_step': w['check_mesh_every_step'].isChecked(),
                'window_release_distance': w['window_release_distance'].value(),
                'max_continuity_error': w['max_continuity_error'].value()}

    def applyPreset(self, key):
        """Write preset ``key`` into the four controls it owns (the user's other settings are left alone)."""
        values = remesh_rules.preset_values(key)
        self._presetBusy = True
        try:
            self._interval.setValue(values['trigger.check_interval_steps'])
            self._checkMeshEveryStep.setChecked(values['check_mesh_every_step'])
            self._windowReleaseDistance.setValue(values['window_release_distance'])
            self._contErr.setValue(values['recovery.max_continuity_error'])
        finally:
            self._presetBusy = False
        self._showPreset(key)

    def _presetChosen(self, index):
        key = self._preset.itemData(index)
        if key:
            self.applyPreset(key)
        else:
            self._showPreset('')

    def _presetValuesChanged(self, *_):
        if not self._presetBusy:
            self._showPreset(remesh_rules.preset_match(self.presetValues()))

    def _showPreset(self, key):
        if key:
            self._presetBase = key
        i = self._preset.findData(key)
        self._preset.blockSignals(True)
        self._preset.setCurrentIndex(max(0, i))
        self._preset.blockSignals(False)
        self._updatePresetNote()

    def _updatePresetNote(self):
        key = self._preset.currentData()
        if key:
            text = next(p['summary'] for p in remesh_rules.presets() if p['key'] == key)
        elif self._presetBase:
            text = ("Custom: edited after the %s preset. Your values are kept; choose a preset to replace the "
                    "four settings it owns." % next(p['label'] for p in remesh_rules.presets()
                                                    if p['key'] == self._presetBase))
        else:
            text = "Custom: the settings are set one by one."
        self._presetNote.setText(text)

    def _buildBodies(self):
        group, form = _group("Moving bodies", 'remeshBodiesGroup', self)
        form.addRow(_note("Taken from the prescribed-motion and rigid-body settings above "
                          "(read-only here).", 'remeshBodiesGuidance', group))
        self._bodies = QListWidget(group)
        self._bodies.setObjectName('remeshBodiesList')
        self._bodies.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self._bodies.setMaximumHeight(110)
        form.addRow(self._bodies)
        return group

    def _buildSource(self):
        group, form = _group("Mesh Source and Eligibility", 'remeshSourceGroup', self)
        self._generatorLabel = QLabel("Not evaluated", group)
        self._generatorLabel.setObjectName('remeshDetectedBackendLabel')
        form.addRow("Detected backend", self._generatorLabel)
        self._statusLabel = FitLabel("Not evaluated", group)
        self._statusLabel.setObjectName('remeshProvenanceStatusLabel')
        form.addRow("Provenance record", self._statusLabel)
        self._remeshabilityLabel = QLabel("Not evaluated", group)
        self._remeshabilityLabel.setObjectName('remeshEligibilityLabel')
        form.addRow("Eligibility", self._remeshabilityLabel)
        self._layerLabel = FitLabel("Not evaluated", group)
        self._layerLabel.setObjectName('remeshLayerSourceLabel')
        form.addRow("Layer source", self._layerLabel)
        self._rules = QListWidget(group)
        self._rules.setObjectName('remeshEligibilityRulesList')
        self._rules.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self._rules.setMaximumHeight(150)
        form.addRow("Rules", self._rules)
        self._missing = _note("", 'remeshEligibilityMissingLabel', group)
        form.addRow(self._missing)
        self._backendOverride = _combo(group, 'remeshBackendOverrideCombo')
        self._backendOverride.addItem("None (detected)", None)
        self._backendOverride.addItem("snappyHexMesh", BackendOverride.SNAPPY)
        # FF-0804 (owner decisions 2026-11-30, 2026-12-02): no Gmsh item is offered; a stored gmsh is shown as
        # "Gmsh (paused)" and refused on Save (_showStoredPausedBackend), never silently turned into None.
        self._backendOverride.setToolTip(
            "Only for meshes whose generator is unknown. The mesh is still eligible only if its geometry "
            "and meshing settings can be supplied. Moving-body remeshing supports snappyHexMesh and blockMesh "
            "meshes only.")
        form.addRow("Backend override", self._backendOverride)
        form.setRowVisible(self._backendOverride, len(AVAILABLE_BACKENDS) > 1)      # FA-RB-003
        self._backendForm, self._backendTip = form, self._backendOverride.toolTip()
        return group

    def _buildZones(self):
        outer = QWidget(self)
        outer.setObjectName('remeshZonesGroup')
        box = QVBoxLayout(outer)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(2)

        self._zonesToggle = QToolButton(outer)
        self._zonesToggle.setObjectName('remeshZonesToggle')
        self._zonesToggle.setText("Window zones (advanced)")
        self._zonesToggle.setCheckable(True)
        self._zonesToggle.setChecked(False)
        self._zonesToggle.setArrowType(Qt.ArrowType.RightArrow)
        self._zonesToggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._zonesToggle.setStyleSheet('QToolButton { font-weight: bold; }')
        box.addWidget(self._zonesToggle)

        body, form = _group("", 'remeshZonesBody', outer)
        body.setFlat(True)
        body.setVisible(False)
        self._zonesBody = body
        box.addWidget(body)
        self._zonesToggle.toggled.connect(self._toggleZones)

        form.addRow(_note("Zones are built automatically from the mesh. The defaults "
                          "normally stay untouched.", 'remeshZonesGuidance', body))
        self._rings = _spin(body, 'remeshExtraRingsSpin', 0, 50, 2,
                            "Extra protected rings k around each body.")
        form.addRow("Extra protected rings", self._rings)
        self._bufferCells = _spin(body, 'remeshMinBufferCellsSpin', 1, 200, 6,
                                  "Minimum number of buffer cells between protected and retained cells.")
        form.addRow("Minimum buffer cells", self._bufferCells)
        self._safety = _spin(body, 'remeshDisplacementSafetySpin', 1.0, 100.0, 2.0,
                             "Safety factor on the predicted displacement over one interval.",
                             decimals=3, step=0.1)
        form.addRow("Displacement safety factor", self._safety)
        self._predicted = _spin(body, 'remeshPredictedDisplacementSpin', 0.0, 1e9, 0.0,
                                "Distance in metres the body is expected to travel over one remesh "
                                "interval. 0 turns the buffer-thickness rule off (nothing estimates it).",  # FA-A77-2
                                decimals=6, step=0.01)
        form.addRow("Predicted displacement (m, 0 = rule off)", self._predicted)
        self._clearance = _spin(body, 'remeshClearanceFactorSpin', 0.01, 1000.0, 2.0,
                                "Clearance to walls and other bodies, in local cell sizes.",
                                decimals=3, step=0.1)
        form.addRow("Clearance factor", self._clearance)
        self._gap = _spin(body, 'remeshMinBodyGapFactorSpin', 0.01, 1000.0, 4.0,
                          "Protected zones of two bodies keep this many cell sizes apart.",
                          decimals=3, step=0.1)
        form.addRow("Minimum body gap factor", self._gap)
        self._turn = _spin(body, 'remeshMaxNormalTurnSpin', 0.1, 180.0, 60.0,
                           "Largest turn of the interface normal accepted when cutting a window (degrees).",
                           decimals=2, step=1.0)
        form.addRow("Max interface normal turn (deg)", self._turn)
        self._aspect = _spin(body, 'remeshLayerAspectMinSpin', 1.001, 1000.0, 3.0,
                             "A cell counts as a boundary-layer cell above this aspect ratio.",
                             decimals=3, step=0.1)
        form.addRow("Layer cell aspect ratio", self._aspect)
        self._growthTol = _spin(body, 'remeshLayerGrowthTolSpin', 0.001, 0.999, 0.35,
                                "Relative tolerance on the layer growth ratio.",
                                decimals=3, step=0.05)
        form.addRow("Layer growth tolerance", self._growthTol)
        self._previewButton = QPushButton("Preview zones", body)
        self._previewButton.setObjectName('remeshZonePreviewButton')
        self._previewButton.setToolTip(
            "Build the zones for the current mesh, write them into constant/polyMesh and "
            "show their sizes and the rule results.")
        self._previewButton.clicked.connect(self.zonePreviewRequested)
        form.addRow(self._previewButton)
        return outer

    def _buildTrigger(self):
        group, form = _group("When to remesh (trigger)", 'remeshTriggerGroup', self)
        self._interval = _spin(group, 'remeshCheckIntervalSpin', 1, 1000000, 10,
                               "Buffer cells are checked every this many time steps.")
        form.addRow("Check interval (steps)", self._interval)
        self._maxNonOrtho = _spin(group, 'remeshMaxNonOrthSpin', 1.0, 180.0, 65.0,
                                  "Remesh when buffer-cell non-orthogonality exceeds this (degrees).",
                                  decimals=2, step=1.0)
        form.addRow("Max non-orthogonality (deg)", self._maxNonOrtho)
        self._maxSkew = _spin(group, 'remeshMaxSkewnessSpin', 0.01, 100.0, 4.0,
                              "Remesh when buffer-cell skewness exceeds this.",
                              decimals=3, step=0.1)
        form.addRow("Max skewness", self._maxSkew)
        self._minVolRatio = _spin(group, 'remeshMinVolumeRatioSpin', 0.001, 0.999, 0.2,
                                  "Remesh when a cell's volume falls below this fraction of its "
                                  "volume at zone construction, or grows above its inverse "
                                  "(1 / this value) times that volume.",
                                  decimals=3, step=0.05)
        form.addRow("Min volume ratio", self._minVolRatio)
        self._lookAhead = _spin(group, 'remeshLookAheadStepsSpin', 0, 1000, 5,
                                "Look ahead this many steps along the predicted motion for negative volumes.")
        form.addRow("Look-ahead (steps)", self._lookAhead); _linkLookAheadToInterval(self, form)  # FA-A76-1, RV-MESH-1
        self._lookAheadQuadratic = WrapCheckBox("Quadratic look-ahead", group)
        self._lookAheadQuadratic.setObjectName('remeshQuadraticLookAheadCheck')
        self._lookAheadQuadratic.setToolTip(
            "Extrapolate the moving points quadratically from the last two chunks instead of linearly, so the "
            "look-ahead follows a body that accelerates or turns round (an oscillation). Off: linear.")
        form.addRow(self._lookAheadQuadratic)
        self._morphPredictive = WrapCheckBox("Predict the morph strain and shorten chunks", group)
        self._morphPredictive.setObjectName('remeshMorphPredictiveCheck')
        self._morphPredictive.setToolTip(
            "Predict, from the body's joint state and the width of the morph band (innerDistance to "
            "outerDistance), how much the cells in the band will be compressed by the next steps. A chunk is cut "
            "short before the strain passes the limit, and the mesh is rebuilt when even the next step would pass "
            "it, so the event comes before the fold and not after it. On by default (FoamFlow's own default, from the "
            "2D ladder). Off: the chunk length is fixed and the "
            "trigger only reads the mesh at the end of a chunk.")
        form.addRow(self._morphPredictive)
        self._morphMaxStrain = _spin(group, 'remeshMorphMaxStrainSpin', 0.05, 2.0, 0.75,
                                     "Largest predicted compression of the cells in the morph band. The default 0.75 "
                                     "matches the min volume ratio 0.2 trigger and gave about today's event count on the "
                                     "2D ladder (REPORT_morph.md); 0.5 folds less but about doubles the events. 0.5 keeps the "
                                     "smallest cell volume at half of its volume on the mesh the case was built "
                                     "with; the volume-ratio limit above is reached at 0.75. From 1 up the strain only trips after a cell has "
                                     "collapsed.", decimals=2, step=0.05)
        form.addRow("Max predicted morph strain", self._morphMaxStrain)
        return group

    def _buildRecovery(self):
        group, form = _group("Run and recovery", 'remeshRecoveryGroup', self)
        self._candidates = _spin(group, 'remeshMaxCandidatesSpin', 1, 100, 4,
                                 "Candidate meshes tried per remesh event before the run stops.")
        form.addRow("Candidates per event", self._candidates)
        self._windowGrowth = _spin(group, 'remeshMaxWindowGrowthSpin', 1.0, 100.0, 3.0,
                                   "Largest window size, as a multiple of its default cell count.",
                                   decimals=2, step=0.5)
        form.addRow("Max window growth (x)", self._windowGrowth)
        self._halvings = _spin(group, 'remeshMaxDtHalvingsSpin', 0, 20, 3,
                               "Time-step halvings allowed to make an event less deforming. The same number is the run-wide budget of rollbacks of an accepted event after a solver failure in the next chunks.")  # FA-A76-2
        form.addRow("Max time-step halvings", self._halvings)
        self._extraRings = _spin(group, 'remeshMaxExtraRingsSpin', 0, 20, 2,
                                 "Rings of cells added to the window when the mesher refuses its input "
                                 "geometry (for example a cap that does not close at an earlier seam).")
        form.addRow("Max extra window rings", self._extraRings)
        self._postSnapSmoothing = WrapCheckBox("Smooth interior points after snapping", group)
        self._postSnapSmoothing.setObjectName('remeshPostSnapSmoothingCheck')
        self._postSnapSmoothing.setToolTip(
            "When a rebuilt region fails the mesh checks, move its interior points (never the interface points) "
            "to reduce non-orthogonality and skewness, and check it again before the attempt is given up.")
        form.addRow(self._postSnapSmoothing)
        self._smoothSkew = _spin(group, 'remeshSmoothSkewSpin', 0.0, 10.0, 3.0,
                                 "2D remeshing: interior points of the rebuilt cap are moved to cure faces whose "
                                 "skewness is above this value. The mesh check limit is 4. 0 ignores skewness.",
                                 decimals=2, step=0.1)
        form.addRow("Smoothing skewness target", self._smoothSkew)
        self._lastResortWindow = WrapCheckBox("Last resort: largest window", group)
        self._lastResortWindow.setObjectName('remeshLastResortWindowCheck')
        self._lastResortWindow.setToolTip(
            "When the candidates of an event are used up, try one more with the largest window allowed "
            "(window growth limit, all extra rings, the last mesher strategy) before the run stops.")
        form.addRow(self._lastResortWindow)
        form.addRow(_note("Past these limits the run stops cleanly on the last valid "
                          "checkpoint with a report of each attempt.",
                          'remeshRecoveryGuidance', group))
        return group

    def _buildTransfer(self):
        group, form = _group("Field transfer", 'remeshTransferGroup', self)
        self._mapping = _combo(group, 'remeshMappingMethodCombo')
        self._mapping.addItem("Refined sampling", MappingMethod.CONSERVATIVE)  # FA-A77-1: steps.MAPPING_LEVELS level 1
        self._mapping.addItem("Coarse sampling", MappingMethod.NEAREST)  # FA-A77-1: level 0
        self._mapping.setToolTip("Both choices transfer the volume-weighted mean of the old cells each new cell covers; this sets how finely the overlap is sampled (Refined: level 1, Coarse: level 0). If a transfer leaves the field bounds, the event retries with inverse-distance and then cell-point sampling.")
        form.addRow("Transfer sampling", self._mapping)
        self._uRef = _spin(group, 'remeshURefSpin', U_REF_MIN, 1e9, U_REF_DEFAULT,   # FF-0795: 0 cannot be entered
                           "Reference speed (inlet or characteristic) that normalises the "
                           "momentum-conservation check; it also sets the contact impact speed "
                           "(1.2 x U_ref) and so the contact onset gap. Must be above 0 m/s; the default is 1 m/s.",
                           decimals=6, step=0.1)
        form.addRow("Reference speed U_ref (m/s)", self._uRef)
        self._buildCompressible(group, form)
        return group

    # ── behaviour ─────────────────────────────────────────────────────────

    def setEligibilityProvider(self, provider):
        self._provider = provider if provider is not None else defaultProvider()
        self.refreshEligibility()

    def formulation(self):
        return self._formulation.currentData()

    def zoneParameters(self):
        """The zone parameters as currently shown (not yet applied to the model)."""
        return ZoneParameters(
            extra_protected_rings=self._rings.value(),
            min_buffer_cells=self._bufferCells.value(),
            displacement_safety=self._safety.value(),
            predicted_displacement=self._predicted.value(),
            clearance_factor=self._clearance.value(),
            min_body_gap_factor=self._gap.value(),
            max_interface_normal_turn_deg=self._turn.value(),
            layer_aspect_min=self._aspect.value(),
            layer_growth_tol=self._growthTol.value())

    # ── real analysis (analyse=True) ──────────────────────────────────────

    def _analysisInputs(self):
        """(case dir, region, bodies, zone parameters); runs on the GUI thread."""
        if self._model is None:
            return None
        # FA-A77-3: the zone and wall-contact values as shown (remesh.eligibility.evaluate, remesh.zones.preview)
        return remesh_analysis.inputs(self._model, self._rname, self.values())

    @qasync.asyncSlot()
    async def _refreshAnalysis(self):
        try:
            await self._provider.evaluate()
        except Exception:
            logger.debug("Remesh eligibility evaluation failed", exc_info=True)
        self.refreshEligibility()

    async def _onMeshLoading(self, oldMesh, newMesh):
        if self.formulation() == RemeshFormulation.LOCAL_WINDOW:
            tasks.spawn(self._refreshAnalysis(), owner=self, name='remesh analysis refresh')

    @qasync.asyncSlot()
    async def _previewZones(self):
        """remesh.zones.preview on the page's draft, with the values as shown."""
        from foamflow.view.setup.dynamic_mesh.remesh_zone_preview_dialog import RemeshZonePreviewDialog
        from widgets.async_message_box import AsyncMessageBox
        if self._model is None:
            return
        try:
            result = await remesh_analysis.preview_zones(self._model, self._rname, self.values())
        except CommandError as ex:
            prefix = '' if getattr(ex, 'reason', '') == 'zone_error' else self.tr('The zone preview failed: ')
            await AsyncMessageBox().warning(self, self.tr('Remesh zone preview'), prefix + ex.message)
            return
        self._previewDialog = RemeshZonePreviewDialog(result.preview, self, zonesRefreshed=result.zones_refreshed,
                                                      bandWarnings=result.band_warnings, bands=result.bands)
        self._previewDialog.open()

    @qasync.asyncSlot()
    async def _showMeshScaleInfo(self):
        info = None
        try:
            # remesh.mesh_scale.info: the polyMesh read is heavy, it runs off the GUI thread
            info = await remesh_analysis.mesh_scale(self._rname)
        except Exception:
            logger.debug("Mesh scale info failed", exc_info=True)
        self._scaleDialog = MeshScaleInfoDialog(info, self)
        self._scaleDialog.open()

    def _formulationChanged(self):
        if self._formulation.currentData() == RemeshFormulation.LOCAL_WINDOW:
            self.eligibilityRefreshRequested.emit()

    def _toggleZones(self, expanded):
        self._zonesBody.setVisible(expanded)
        self._zonesToggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def _updateFormulationNote(self):
        formulation = self._formulation.currentData()
        if formulation == RemeshFormulation.WHOLE_MESH_RIGID:
            text = WHOLE_MESH_RIGID_NOTE
        elif formulation == RemeshFormulation.LOCAL_WINDOW:
            text = ("A window of cells around each moving body is rebuilt when the mesh "
                    "quality limits below are reached; the rest of the mesh is kept.")
        else:
            text = "Remeshing is off. The case is written exactly as without this feature."
        self._formulationNote.setText(text)

    def _updateEnabledState(self):
        formulation = self._formulation.currentData()
        # Whole-mesh rigid motion never remeshes, so only the local-window
        # formulation has anything to configure beyond the body list.
        local = formulation == RemeshFormulation.LOCAL_WINDOW
        self._bodies.setEnabled(formulation != RemeshFormulation.OFF)
        for name in ('_zonesToggle', '_zonesBody', '_rules', '_missing',
                     '_generatorLabel', '_statusLabel', '_remeshabilityLabel', '_layerLabel',
                     '_interval', '_maxNonOrtho', '_maxSkew', '_minVolRatio', '_lookAhead', '_lookAheadQuadratic', '_morphPredictive', '_morphMaxStrain',
                     '_candidates', '_windowGrowth', '_halvings', '_extraRings', '_contErr',
                     '_postSnapSmoothing', '_smoothSkew', '_lastResortWindow',
                     '_mapping', '_uRef', '_previewButton',
                     '_runMode', '_archiveOldTimes', '_keepTimes', '_keepInteriorRefinement', '_gapCells',
                     '_archiveMode', '_diskBudget', '_diskFloor', '_checkpointsKept', '_compressCheckpoints',
                     '_maxLayerSizeJump', '_backgroundCellSize', '_interfaceLevels', '_featureExtraLevels', '_interfaceCornersOnly', '_keepWallLayers',
                     '_rebuildBodyLayers', '_bodyLayerCount', '_bodyLayerFirst', '_bodyLayerExpansion',
                     '_windowReleaseDistance', '_windowReleaseHysteresis', '_maxTotalCells',
                     '_adaptiveNarrowing', '_minBufferCellsFloor', '_contactGapCells', '_compressible',
                     '_volumePolicy', '_transferOrder', '_dtAfterEvent', '_contactModel', '_preset', '_fluxTransfer',
                     '_keepRateState', '_sharpenInterface'):
            getattr(self, name).setEnabled(local)
        modelOn = local and self._contactModel.isChecked()
        for name in ('_contactRestitution', '_contactDistance', '_contactTime', '_contactStiffness',
                     '_contactLubrication', '_contactWall'):
            getattr(self, name).setEnabled(modelOn)
        self._contactResolvedCells.setEnabled(modelOn and self._contactLubrication.currentData() != ContactLubrication.NONE)
        self._minProtectedRings.setEnabled(local and self._adaptiveNarrowing.isChecked())
        moving = local and self._archiveMode.currentData() == ArchiveMode.MOVE
        self._archiveDir.setEnabled(moving)
        self._archiveDirBrowse.setEnabled(moving)
        solvesCompressible = local and self._compressible.currentData() != CompressibleTransfer.OFF
        self._gasConstant.setEnabled(solvesCompressible)
        self._cv.setEnabled(solvesCompressible)
        preview = self._runMode.currentData() == RunMode.MESH_PREVIEW
        self._checkMeshEveryStep.setEnabled(local and not preview)
        acceptance_panel.set_enabled(self, local)
        advanced_panel.set_enabled(self, local)
        self._updateOverrideState()
        if self._ux and hasattr(self, '_uxResets'):
            ux_mod.refresh_tooltips(self)
            self._uxChanged()

    def _updateOverrideState(self):
        on = self._formulation.currentData() == RemeshFormulation.LOCAL_WINDOW
        unknown = self._view is None or self._view.generator == Generator.UNKNOWN
        self._backendOverride.setEnabled(on and unknown)

    def refreshEligibility(self):
        try:
            self._view = self._provider.current()
        except Exception:
            logger.debug("Remesh eligibility provider failed", exc_info=True)
            self._view = None
        view = self._view
        self._rules.clear()
        if view is None:
            self._generatorLabel.setText("Not evaluated")
            self._statusLabel.setText("Not evaluated")
            self._remeshabilityLabel.setText("Not evaluated")
            self._layerLabel.setText("Not evaluated")
            self._missing.setText("")
        else:
            self._generatorLabel.setText(_GENERATOR_LABELS.get(view.generator, view.generator.value))
            self._statusLabel.setText(_STATUS_LABELS.get(view.status, view.status.value))
            self._layerLabel.setText(_layerSourceText(view))
            report = view.report
            if report is None:
                self._remeshabilityLabel.setText("Not evaluated")
                self._missing.setText("")
            else:
                self._remeshabilityLabel.setText(
                    _REMESHABILITY_LABELS.get(report.remeshability, report.remeshability.value))
                # Failing rules first: those are what the user has to act on.
                for rule in sorted(report.rules, key=lambda r: r.passed):
                    mark = "PASS" if rule.passed else "FAIL"
                    item = QListWidgetItem(f"[{mark}] {rule.rule}"
                                           + (f": {rule.detail}" if rule.detail else ""))
                    item.setData(Qt.ItemDataRole.UserRole, rule.passed)
                    self._rules.addItem(item)
                self._missing.setText(
                    ("To supply: " + "; ".join(report.missing)) if report.missing else "")
        self._updateOverrideState()

    def _refreshBodies(self, dynamicMesh):
        self._bodies.clear()
        names = []
        for body in dynamicMesh.rigidBodyDynamics.bodies:
            patches = [self._patchName(b) for b in body.boundaries]
            names.append(f"{body.name} (rigid body: {', '.join(patches) or 'no patches'})")
        for entry in dynamicMesh.movingBoundaries:
            if entry.pointMotionType == PointMotionType.PRESCRIBED_MOTION:
                names.append(f"{self._patchName(entry.boundary)} (prescribed motion)")
        for text in names:
            self._bodies.addItem(text)
        if not names:
            self._bodies.addItem("No moving bodies defined")

    @staticmethod
    def _patchName(bcid):
        try:
            from foamflow.coredb.boundary_db import BoundaryDB
            return BoundaryDB.getBoundaryName(bcid) or str(bcid)
        except Exception:
            return str(bcid)

    def load(self, dynamicMesh, rname=''):
        busy = getattr(self, '_uxBusy', True)
        self._uxBusy = True                  # one presentation refresh at the end, not one per widget
        try:
            self._loadValues(dynamicMesh, rname)
        finally:
            self._uxBusy = busy
        self._lastArchiveIndex = self._archiveMode.currentIndex()   # FF-0382: declining Delete restores the loaded mode
        self._updateEnabledState()
        if self._analyse and dynamicMesh.storedRemeshForRegion(rname).formulation == RemeshFormulation.LOCAL_WINDOW:
            try:
                self._refreshAnalysis()
            except RuntimeError:           # no running event loop (panel used outside the app)
                logger.debug("Remesh analysis skipped: no event loop", exc_info=True)

    def _loadValues(self, dynamicMesh, rname):
        self._model = dynamicMesh
        self._rname = rname
        s = dynamicMesh.storedRemeshForRegion(rname)
        z, t, r = s.zones, s.trigger, s.recovery
        self._offerLocalWindow(not self._caseIsMultiRegion(), s.formulation)      # FA-RW2-9
        self._formulation.setCurrentIndex(max(0, self._formulation.findData(s.formulation)))
        self._rings.setValue(z.extra_protected_rings)
        self._bufferCells.setValue(z.min_buffer_cells)
        self._safety.setValue(z.displacement_safety)
        self._predicted.setValue(z.predicted_displacement)
        self._clearance.setValue(z.clearance_factor)
        self._gap.setValue(z.min_body_gap_factor)
        self._turn.setValue(z.max_interface_normal_turn_deg)
        self._aspect.setValue(z.layer_aspect_min)
        self._growthTol.setValue(z.layer_growth_tol)
        self._interval.setValue(t.check_interval_steps)
        self._maxNonOrtho.setValue(t.max_non_orthogonality)
        self._maxSkew.setValue(t.max_skewness)
        self._minVolRatio.setValue(t.min_volume_ratio)
        self._lookAhead.setValue(t.look_ahead_steps)
        self._candidates.setValue(r.max_candidates_per_event)
        self._windowGrowth.setValue(r.max_window_growth)
        self._halvings.setValue(r.max_dt_halvings)
        self._extraRings.setValue(r.max_extra_rings)
        advanced_panel.load(self, s)
        acceptance_panel.load(self, s)             # incl. the restart continuity limit (recovery.max_continuity_error)
        self._mapping.setCurrentIndex(max(0, self._mapping.findData(s.mapping_method)))
        self._uRef.setValue(s.u_ref if s.u_ref > 0.0 else U_REF_DEFAULT)   # FF-0795: an old stored 0 shows 1 m/s
        self._keepInteriorRefinement.setChecked(s.keep_interior_refinement)
        self._gapCells.setValue(s.gap_cells)
        self._maxLayerSizeJump.setValue(s.max_layer_size_jump)
        self._backgroundCellSize.setValue(s.background_cell_size)
        self._interfaceLevels.setValue(s.interface_levels)
        self._featureExtraLevels.setValue(s.feature_extra_levels)
        self._interfaceCornersOnly.setChecked(s.interface_corners_only)
        self._windowReleaseDistance.setValue(s.window_release_distance)
        self._windowReleaseHysteresis.setValue(s.window_release_hysteresis)
        self._maxTotalCells.setValue(s.max_total_cells)
        self._keepWallLayers.setChecked(s.keep_wall_layers)
        self._rebuildBodyLayers.setChecked(s.rebuild_body_layers)
        self._bodyLayerCount.setValue(s.body_layer_count)
        self._bodyLayerFirst.setValue(s.body_layer_first)
        self._bodyLayerExpansion.setValue(s.body_layer_expansion)
        self._adaptiveNarrowing.setChecked(s.adaptive_narrowing)
        self._minProtectedRings.setValue(s.min_protected_rings)
        self._minBufferCellsFloor.setValue(s.min_buffer_cells_floor)
        self._contactGapCells.setValue(s.contact_gap_cells)
        self._contactModel.setChecked(s.contact_model)
        self._contactRestitution.setValue(s.contact_restitution)
        self._contactDistance.setValue(s.contact_distance)
        self._contactTime.setValue(s.contact_time)
        self._contactStiffness.setValue(s.contact_stiffness)
        self._contactLubrication.setCurrentIndex(max(0, self._contactLubrication.findData(s.contact_lubrication)))
        self._contactResolvedCells.setValue(s.contact_resolved_cells)
        self._contactWall.setText(s.contact_wall)
        self._compressible.setCurrentIndex(max(0, self._compressible.findData(s.compressible_transfer)))
        self._gasConstant.setValue(s.gas_constant)
        self._cv.setValue(s.cv)
        self._volumePolicy.setCurrentIndex(max(0, self._volumePolicy.findData(s.volume_policy)))
        self._transferOrder.setCurrentIndex(max(0, self._transferOrder.findData(s.transfer_order)))
        self._dtAfterEvent.setCurrentIndex(max(0, self._dtAfterEvent.findData(s.dt_after_event)))
        self._fluxTransfer.setChecked(s.flux_transfer)
        self._keepRateState.setChecked(s.keep_rate_state)
        self._sharpenInterface.setChecked(s.sharpen_interface)
        self._lookAheadQuadratic.setChecked(s.look_ahead_quadratic)
        self._morphPredictive.setChecked(s.morph_predictive)
        self._morphMaxStrain.setValue(s.morph_max_strain)
        self._archiveOldTimes.setChecked(s.archive_old_times)
        self._keepTimes.setValue(s.keep_times)
        self._archiveMode.setCurrentIndex(max(0, self._archiveMode.findData(s.archive_mode)))
        self._archiveDir.setText(s.archive_dir)
        self._diskBudget.setValue(s.disk_budget_gb)
        self._diskFloor.setValue(s.disk_free_floor_gb)
        self._checkpointsKept.setValue(s.checkpoints_kept)
        self._compressCheckpoints.setChecked(s.compress_old_checkpoints)
        self._postSnapSmoothing.setChecked(s.post_snap_smoothing)
        self._smoothSkew.setValue(s.smooth_skew)
        self._lastResortWindow.setChecked(s.last_resort_window)
        self._checkMeshRemembered = None
        self._checkMeshEveryStep.setChecked(s.check_mesh_every_step)
        self._runMode.setCurrentIndex(max(0, self._runMode.findData(s.run_mode)))
        self._runModeChanged()
        self._showStoredPausedBackend(s.backend_override)
        self._backendOverride.setCurrentIndex(max(0, self._backendOverride.findData(s.backend_override)))
        self._presetBase = ''
        self._showPreset(remesh_rules.preset_match(self.presetValues()))
        self._refreshBodies(dynamicMesh)
        self.refreshEligibility()
        self._updateFormulationNote()

    def _showStoredPausedBackend(self, stored):
        """FF-0804 (owner decision 2026-12-02): a stored gmsh backend is shown as it is ("Gmsh (paused)", with
        the row visible), so Save refuses it with GMSH_PAUSED_REFUSAL instead of silently saving None. It is
        never offered otherwise; choosing another backend removes it."""
        index = self._backendOverride.findData(BackendOverride.GMSH)
        if stored == BackendOverride.GMSH:
            if index < 0:
                self._backendOverride.addItem("Gmsh (paused)", BackendOverride.GMSH)
            self._backendOverride.setToolTip(GMSH_PAUSED_REFUSAL)
            self._backendForm.setRowVisible(self._backendOverride, True)
        elif index >= 0:
            self._backendOverride.removeItem(index)
            self._backendOverride.setToolTip(self._backendTip)
            self._backendForm.setRowVisible(self._backendOverride, len(AVAILABLE_BACKENDS) > 1)

    def values(self) -> dict:
        """The settings as shown, as the plain dict of ``foamflow.commands.remesh.rules`` (enums by stored value)."""
        values = {
            'formulation': self._formulation.currentData(),
            'zones.extra_protected_rings': self._rings.value(),
            'zones.min_buffer_cells': self._bufferCells.value(),
            'zones.displacement_safety': self._safety.value(),
            'zones.predicted_displacement': self._predicted.value(),
            'zones.clearance_factor': self._clearance.value(),
            'zones.min_body_gap_factor': self._gap.value(),
            'zones.max_interface_normal_turn_deg': self._turn.value(),
            'zones.layer_aspect_min': self._aspect.value(),
            'zones.layer_growth_tol': self._growthTol.value(),
            'trigger.check_interval_steps': self._interval.value(),
            'trigger.max_non_orthogonality': self._maxNonOrtho.value(),
            'trigger.max_skewness': self._maxSkew.value(),
            'trigger.min_volume_ratio': self._minVolRatio.value(),
            'trigger.look_ahead_steps': self._lookAhead.value(),
            'recovery.max_candidates_per_event': self._candidates.value(),
            'recovery.max_window_growth': self._windowGrowth.value(),
            'recovery.max_dt_halvings': self._halvings.value(),
            'recovery.max_extra_rings': self._extraRings.value(),
            'mapping_method': self._mapping.currentData(),
            'u_ref': self._uRef.value(),
            'backend_override': self._backendOverride.currentData(),
            'keep_interior_refinement': self._keepInteriorRefinement.isChecked(),
            'gap_cells': self._gapCells.value(),
            'max_layer_size_jump': self._maxLayerSizeJump.value(),
            'background_cell_size': self._backgroundCellSize.value(),
            'interface_levels': self._interfaceLevels.value(),
            'feature_extra_levels': self._featureExtraLevels.value(),
            'interface_corners_only': self._interfaceCornersOnly.isChecked(),
            'window_release_distance': self._windowReleaseDistance.value(),
            'window_release_hysteresis': self._windowReleaseHysteresis.value(),
            'max_total_cells': self._maxTotalCells.value(),
            'keep_wall_layers': self._keepWallLayers.isChecked(),
            'rebuild_body_layers': self._rebuildBodyLayers.isChecked(),
            'body_layer_count': self._bodyLayerCount.value(),
            'body_layer_first': self._bodyLayerFirst.value(),
            'body_layer_expansion': self._bodyLayerExpansion.value(),
            'adaptive_narrowing': self._adaptiveNarrowing.isChecked(),
            'min_protected_rings': self._minProtectedRings.value(),
            'min_buffer_cells_floor': self._minBufferCellsFloor.value(),
            'contact_gap_cells': self._contactGapCells.value(),
            'contact_model': self._contactModel.isChecked(),
            'contact_restitution': self._contactRestitution.value(),
            'contact_distance': self._contactDistance.value(),
            'contact_time': self._contactTime.value(),
            'contact_stiffness': self._contactStiffness.value(),
            'contact_lubrication': self._contactLubrication.currentData() or ContactLubrication.NONE,
            'contact_resolved_cells': self._contactResolvedCells.value(),
            'contact_wall': self._contactWall.text().strip(),
            'compressible_transfer': self._compressible.currentData(),
            'gas_constant': self._gasConstant.value(),
            'cv': self._cv.value(),
            'volume_policy': self._volumePolicy.currentData(),
            'transfer_order': self._transferOrder.currentData(),
            'dt_after_event': self._dtAfterEvent.currentData(),
            'flux_transfer': self._fluxTransfer.isChecked(),
            'keep_rate_state': self._keepRateState.isChecked(),
            'sharpen_interface': self._sharpenInterface.isChecked(),
            'look_ahead_quadratic': self._lookAheadQuadratic.isChecked(),
            'morph_predictive': self._morphPredictive.isChecked(),
            'morph_max_strain': self._morphMaxStrain.value(),
            'run_mode': self._runMode.currentData(),
            'archive_old_times': self._archiveOldTimes.isChecked(),
            'keep_times': self._keepTimes.value(),
            'archive_mode': self._archiveMode.currentData(),
            'archive_dir': self._archiveDir.text(),
            'disk_budget_gb': self._diskBudget.value(),
            'disk_free_floor_gb': self._diskFloor.value(),
            'checkpoints_kept': self._checkpointsKept.value(),
            'compress_old_checkpoints': self._compressCheckpoints.isChecked(),
            'post_snap_smoothing': self._postSnapSmoothing.isChecked(),
            'smooth_skew': self._smoothSkew.value(),
            'last_resort_window': self._lastResortWindow.isChecked(),
            'check_mesh_every_step': self._checkMeshValue(),
        }
        values.update(acceptance_panel.values(self))
        values.update(advanced_panel.values(self))
        return {k: (v.value if isinstance(v, Enum) else v) for k, v in values.items()}

    def apply(self, dynamicMesh):
        """Write the widget values into the remesh settings of the region last passed to ``load``.

        Raises ValueError (message for the user) and leaves the model untouched
        when the values are not usable; the page shows it and refuses the save.
        The rule is ``foamflow.commands.remesh.rules.apply_values`` (the command
        ``remesh.settings.set`` runs it on the shared model).
        """
        try:
            remesh_rules.apply_values(dynamicMesh, self._rname, self.values())
        except ValidationFailed as e:
            raise ValueError(e.message) from None


def _linkLookAheadToInterval(panel, form):
    """FA-A76-1: the pipeline looks max(look-ahead, check interval) steps ahead
    (steps.py make_metrics_hook call). RV-MESH-1: the stored look-ahead is kept as entered;
    a note under the field shows the effective value instead of raising the spin box minimum."""
    look, interval = panel._lookAhead, panel._interval
    look.setToolTip(look.toolTip() + ' Never less than the check interval: each check already looks one '
                    'interval ahead.')
    note = _note("", 'remeshLookAheadEffectiveNote', look.parentWidget())
    form.addRow(note)

    def follow(*_):
        effective = max(int(look.value()), int(interval.value()))
        note.setText(f"Effective look-ahead: {effective} steps (the larger of the look-ahead and the "
                     "check interval).")

    interval.valueChanged.connect(follow)
    look.valueChanged.connect(follow)
    follow()


def _panelWallContact(panel):
    """FA-A77-3: the wall-contact values as currently shown, for the eligibility check and the zone preview."""
    return remesh_analysis.wall_contact(remesh_rules.from_dict(panel.values()))
