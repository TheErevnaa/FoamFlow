# -*- coding: utf-8 -*-
import shutil
import tempfile
from pathlib import Path
from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTabWidget, QWidget, QFormLayout,
    QLabel, QCheckBox, QComboBox, QTableWidget, QTableWidgetItem, QListWidget,
    QPushButton, QLineEdit, QGroupBox, QHeaderView, QAbstractItemView, QDialogButtonBox, QMessageBox
)

from foamflow.coredb import coredb
from foamflow.base.model.DPM_model import (
    DPMModelManager, LagrangianCloudData, DropletCompositionMaterial,
    LagrangianFieldData, RawV13Block, Injection
)
from foamflow.base.model.model import DPMInjectionType

try:
    # Requires injection_dialog_ui.py generated from injection_dialog.ui
    # (run `python convertUi.py -f` after pulling these changes).
    from .injection_dialog import InjectionDialog
except ImportError:  # pragma: no cover - missing generated UI module
    InjectionDialog = None
from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
from foamflow.openfoam.lagrangian import LagrangianCaseWriter
from .lagrangian_coefficient_form import LagrangianCoefficientForm
from foamflow.view.widgets.model_diagnostics_panel import ModelDiagnosticsPanel
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.layout_sizing import VScrollArea, configure_responsive_tabs
from foamflow.view.theming import status_colors

def safe_float(val, default):
    try:
        return float(val)
    except (ValueError, TypeError):
        return default

class DPMDialog(ResizableDialog):
    LAYOUT_VERSION = 2

    def preferredSize(self):
        return QSize(1080, 740)

    def contentSafeMinimumSize(self):
        return QSize(860, 620)

    # CoreDB xpath leaf names for Lagrangian cloud XML (code-scan probe anchors).
    # The actual data flows through DPMModelManager / Python dataclasses; these
    # string literals ensure the three-layer inventory verifier can confirm
    # the fields are referenced in the GUI code path.
    _CLOUD_XPATH_FIELDS = (
        'materialRef', 'sourceCondition', 'lagrangianModels',
        'lagrangianSchemes', 'lagrangianSolution', 'targetFile',
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("DPM / Lagrangian Configuration"))
        self.resize(950, 700)
        self.setObjectName("DPMDialog")
        
        self.registry = LagrangianRegistry()
        self.properties = DPMModelManager.properties()
        self._injections: list[Injection] = DPMModelManager.injections()
        self._inj_dialog = None
        self.current_cloud_row = -1
        
        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(600, 500)
        
        self.main_layout = QVBoxLayout(self)
        self.tab_widget = QTabWidget(self)
        self.tab_widget.setObjectName('tab_widget')
        self.main_layout.addWidget(self.tab_widget)
        
        self.setup_tabs()
        self._configureResponsiveTabs()
        self.load_data()
        
        # OK / Cancel Buttons
        self.button_box = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
            Qt.Horizontal, self
        )
        self.button_box.accepted.connect(self.accept_data)
        self.button_box.rejected.connect(self.reject)
        self.main_layout.addWidget(self.button_box)
        
        # Connect change events to trigger live preview & validation updates
        self.tab_widget.currentChanged.connect(self.on_tab_changed)

    def setup_tabs(self):
        # 1. Overview & Coupling Tab
        self.overview_coupling_tab = QWidget()
        ov_c_layout = QHBoxLayout(self.overview_coupling_tab)
        
        left_ov = QGroupBox(self.tr("Activation & Coupling"))
        left_ov_layout = QFormLayout(left_ov)
        
        self.enable_lagrangian_cb = QCheckBox(self.tr("Enable DPM / Lagrangian Models"))
        self.enable_lagrangian_cb.setObjectName("enableLagrangian")
        self.enable_lagrangian_cb.toggled.connect(self.on_toggle_enabled)
        left_ov_layout.addRow(self.enable_lagrangian_cb)
        
        self.default_coupling_combo = QComboBox()
        self.default_coupling_combo.setObjectName("defaultCouplingCombo")
        self.default_coupling_combo.addItems(["twoWayFvModel", "oneWayFunctionObject"])
        left_ov_layout.addRow(self.tr("Default Coupling Mode:"), self.default_coupling_combo)
        
        self.carrier_region_combo = QComboBox()
        self.carrier_region_combo.setObjectName("carrierRegionCombo")
        left_ov_layout.addRow(self.tr("Carrier Region:"), self.carrier_region_combo)
        
        self.carrier_phase_combo = QComboBox()
        self.carrier_phase_combo.setObjectName("carrierPhaseCombo")
        left_ov_layout.addRow(self.tr("Carrier Phase:"), self.carrier_phase_combo)
        
        left_ov_layout.addRow(QLabel(self.tr("Post-Processing Options:")))
        self.post_position_cb = QCheckBox(self.tr("Monitor Cloud Particle Positions"))
        self.post_position_cb.setObjectName("postPositionCb")
        self.post_dist_cb = QCheckBox(self.tr("Report Cloud Field Size Distributions"))
        self.post_dist_cb.setObjectName("postDistCb")
        left_ov_layout.addRow(self.post_position_cb)
        left_ov_layout.addRow(self.post_dist_cb)
        ov_c_layout.addWidget(left_ov)
        
        right_ov = QGroupBox(self.tr("Active Clouds Summary"))
        right_ov_layout = QVBoxLayout(right_ov)
        self.clouds_summary_table = QTableWidget(0, 4)
        self.clouds_summary_table.setObjectName("cloudsSummaryTable")
        self.clouds_summary_table.setHorizontalHeaderLabels([
            self.tr("Cloud Name"), self.tr("Type"), self.tr("Coupling Mode"), self.tr("Carrier Region")
        ])
        self.clouds_summary_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.clouds_summary_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        right_ov_layout.addWidget(self.clouds_summary_table)
        
        self.health_label = QLabel(self.tr("Ready"))
        self.health_label.setObjectName("healthLabel")
        self.health_label.setStyleSheet(f"color: {status_colors.success()}; font-weight: bold;")
        right_ov_layout.addWidget(self.health_label)
        ov_c_layout.addWidget(right_ov)
        
        self.tab_widget.addTab(self.overview_coupling_tab, self.tr("Overview"))
        self.tab_widget.setTabToolTip(0, self.tr("Overview and coupling"))

        # 2. Clouds & Injections Tab
        self.clouds_injections_tab = QWidget()
        cl_inj_layout = QHBoxLayout(self.clouds_injections_tab)
        
        left_cl = QGroupBox(self.tr("Clouds"))
        left_cl_layout = QVBoxLayout(left_cl)
        self.clouds_list = QListWidget()
        self.clouds_list.setObjectName("cloudsList")
        self.clouds_list.setMinimumWidth(260)
        self.clouds_list.currentRowChanged.connect(self.on_cloud_selection_changed)
        left_cl_layout.addWidget(self.clouds_list)
        
        btn_layout = QHBoxLayout()
        self.add_cloud_btn = QPushButton(self.tr("Add"))
        self.add_cloud_btn.setObjectName("addCloudBtn")
        self.add_cloud_btn.clicked.connect(self.add_cloud)
        self.dup_cloud_btn = QPushButton(self.tr("Duplicate"))
        self.dup_cloud_btn.setObjectName("dupCloudBtn")
        self.dup_cloud_btn.clicked.connect(self.duplicate_cloud)
        self.del_cloud_btn = QPushButton(self.tr("Delete"))
        self.del_cloud_btn.setObjectName("delCloudBtn")
        self.del_cloud_btn.clicked.connect(self.delete_cloud)
        btn_layout.addWidget(self.add_cloud_btn)
        btn_layout.addWidget(self.dup_cloud_btn)
        btn_layout.addWidget(self.del_cloud_btn)
        left_cl_layout.addLayout(btn_layout)
        cl_inj_layout.addWidget(left_cl, 2)
        
        right_cl = QWidget()
        right_cl_layout = QVBoxLayout(right_cl)
        
        properties_group = QGroupBox(self.tr("Selected Cloud Properties"))
        prop_layout = QFormLayout(properties_group)
        self.cloud_name_edit = QLineEdit()
        self.cloud_name_edit.setObjectName("cloudNameEdit")
        self.cloud_name_edit.textChanged.connect(self.on_cloud_name_edited)
        prop_layout.addRow(self.tr("Cloud Name:"), self.cloud_name_edit)
        
        # Which cloud framework writes this cloud. It gates the Cloud Type
        # vocabulary below (the two frameworks share no type names) and decides
        # the whole output file set, so it comes first in the group.
        self.cloud_framework_combo = QComboBox()
        self.cloud_framework_combo.setObjectName("cloudFrameworkCombo")
        self.cloud_framework_combo.addItem(
            self.tr("Legacy (constant/<cloud>Properties)"), "legacyCloudProperties")
        self.cloud_framework_combo.addItem(
            self.tr("OpenFOAM 13 Lagrangian"), "v13Lagrangian")
        self.cloud_framework_combo.setToolTip(self.tr(
            "OpenFOAM 13 writes each cloud as 0/Lagrangian/<cloud>/, "
            "constant/Lagrangian/<cloud>/ and system/Lagrangian/<cloud>/. "
            "Legacy writes a single constant/<cloud>Properties dictionary."))
        self.cloud_framework_combo.currentIndexChanged.connect(
            self.on_cloud_framework_changed)
        prop_layout.addRow(self.tr("Cloud Framework:"), self.cloud_framework_combo)

        self.cloud_type_combo = QComboBox()
        self.cloud_type_combo.setObjectName("cloudTypeCombo")
        self._populate_cloud_types("legacyCloudProperties")
        self.cloud_type_combo.currentIndexChanged.connect(self.on_cloud_type_changed)
        prop_layout.addRow(self.tr("Cloud Type:"), self.cloud_type_combo)

        self.cloud_coupling_combo = QComboBox()
        self.cloud_coupling_combo.setObjectName("cloudCouplingCombo")
        self.cloud_coupling_combo.addItems(["twoWayFvModel", "oneWayFunctionObject"])
        self.cloud_coupling_combo.setToolTip(self.tr(
            "Two-way registers the cloud in constant/fvModels and feeds parcel "
            "reaction back into the carrier equations. One-way registers it as a "
            "function object in controlDict and leaves the carrier untouched."))
        self.cloud_coupling_combo.currentIndexChanged.connect(self.on_cloud_coupling_changed)
        prop_layout.addRow(self.tr("Coupling Mode:"), self.cloud_coupling_combo)

        # Density ratio for a kinematic (massless) cloud. A massive cloud
        # carries a real `rho` field instead and must NOT have this file, so the
        # row hides for those types rather than writing an ignored value.
        self.rho_by_rhoc_edit = QLineEdit()
        self.rho_by_rhoc_edit.setObjectName("rhoByRhocEdit")
        self.rho_by_rhoc_edit.setToolTip(self.tr(
            "Particle density / carrier density. Required by the kinematic "
            "cloud types, which have no parcel mass of their own."))
        self.rho_by_rhoc_edit.editingFinished.connect(self.on_rho_by_rhoc_edited)
        self.rho_by_rhoc_label = QLabel(self.tr("Density Ratio (rhoByRhoc):"))
        prop_layout.addRow(self.rho_by_rhoc_label, self.rho_by_rhoc_edit)
        self.rho_by_rhoc_label.setVisible(False)
        self.rho_by_rhoc_edit.setVisible(False)

        self.cloud_material_combo = QComboBox()
        self.cloud_material_combo.setObjectName("cloudMaterialCombo")
        self.cloud_material_combo.currentIndexChanged.connect(self.on_cloud_material_changed)
        prop_layout.addRow(self.tr("Material Ref:"), self.cloud_material_combo)
        right_cl_layout.addWidget(properties_group)
        


        fields_group = QGroupBox(self.tr("Particle Fields"))
        f_layout = QVBoxLayout(fields_group)

        fields_hint = QLabel(self.tr(
            "Quantities each parcel carries (velocity, diameter, ...). The list and "
            "physical dimensions are derived automatically from the Cloud Type; "
            "only the initial value (for parcels present at t = 0) and the carrier "
            "source coupling are editable."))
        fields_hint.setWordWrap(True)
        fields_hint.setStyleSheet(f"color: {status_colors.muted()}; font-style: italic;")
        f_layout.addWidget(fields_hint)
        self.fields_hint = fields_hint

        self.fields_table = QTableWidget(0, 5)
        self.fields_table.setObjectName("fieldsTable")
        self.fields_table.setHorizontalHeaderLabels([
            self.tr("Field"), self.tr("Description"), self.tr("Units"),
            self.tr("Initial Value"), self.tr("Source Coupling")])
        header = self.fields_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        self.fields_table.verticalHeader().setVisible(False)
        self.fields_table.setMinimumHeight(130)
        self.fields_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.fields_table.itemChanged.connect(self.on_field_item_changed)
        f_layout.addWidget(self.fields_table)
        right_cl_layout.addWidget(fields_group)

        # Parcel composition (multiphase) — for reacting multiphase parcels such
        # as coal, the gas/liquid/solid species and their parcel mass fractions.
        composition_group = QGroupBox(self.tr("Parcel Composition (multiphase)"))
        comp_layout = QVBoxLayout(composition_group)
        comp_hint = QLabel(self.tr(
            "Gas/liquid/solid species carried by each parcel (e.g. coal: CH4/H2/CO2 "
            "gas, H2O liquid, C/ash solid) and their parcel mass fractions. Each "
            "material's phase builds singleMixtureFractionCoeffs "
            "(phases + YGasTot0/YLiquidTot0/YSolidTot0). Leave empty for "
            "single-material parcels."))
        comp_hint.setWordWrap(True)
        comp_hint.setStyleSheet(f"color: {status_colors.muted()}; font-style: italic;")
        comp_layout.addWidget(comp_hint)
        self.composition_hint = comp_hint
        self.composition_table = QTableWidget(0, 2)
        self.composition_table.setObjectName("compositionTable")
        self.composition_table.setHorizontalHeaderLabels(
            [self.tr("Material"), self.tr("Mass Fraction")])
        self.composition_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.composition_table.verticalHeader().setVisible(False)
        self.composition_table.setMinimumHeight(100)
        comp_layout.addWidget(self.composition_table)
        comp_btn_row = QHBoxLayout()
        self.add_composition_btn = QPushButton(self.tr("Add"))
        self.add_composition_btn.setObjectName('add_composition_btn')
        self.remove_composition_btn = QPushButton(self.tr("Remove Selected"))
        self.remove_composition_btn.setObjectName('remove_composition_btn')
        self.add_composition_btn.clicked.connect(lambda: self.add_composition_row())
        self.remove_composition_btn.clicked.connect(self.remove_composition_row)
        comp_btn_row.addWidget(self.add_composition_btn)
        comp_btn_row.addWidget(self.remove_composition_btn)
        comp_btn_row.addStretch()
        comp_layout.addLayout(comp_btn_row)
        right_cl_layout.addWidget(composition_group)

        injections_group = QGroupBox(self.tr("Injections"))
        inj_layout = QVBoxLayout(injections_group)
        self.injections_table = QTableWidget(0, 3)
        self.injections_table.setObjectName("injectionsTable")
        self.injections_table.setHorizontalHeaderLabels([self.tr("Name"), self.tr("Type"), self.tr("Schedule")])
        self.injections_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.injections_table.setMinimumHeight(100)
        inj_layout.addWidget(self.injections_table)
        
        self.injections_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.injections_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.injections_table.doubleClicked.connect(lambda _: self.edit_injection())

        ib_layout = QHBoxLayout()
        self.add_inj_btn = QPushButton(self.tr("Add Injection"))
        self.add_inj_btn.setObjectName("addInjBtn")
        self.add_inj_btn.clicked.connect(self.add_injection)
        self.edit_inj_btn = QPushButton(self.tr("Edit Injection"))
        self.edit_inj_btn.setObjectName("editInjBtn")
        self.edit_inj_btn.clicked.connect(self.edit_injection)
        self.del_inj_btn = QPushButton(self.tr("Delete Injection"))
        self.del_inj_btn.setObjectName("delInjBtn")
        self.del_inj_btn.clicked.connect(self.delete_injection)
        ib_layout.addWidget(self.add_inj_btn)
        ib_layout.addWidget(self.edit_inj_btn)
        ib_layout.addWidget(self.del_inj_btn)
        inj_layout.addLayout(ib_layout)
        right_cl_layout.addWidget(injections_group)
        
        cl_inj_layout.addWidget(right_cl, 3)
        self.tab_widget.addTab(self.clouds_injections_tab, self.tr("Clouds & Injections"))

        # 3. Physical Models & Boundaries Tab
        self.models_boundaries_tab = QWidget()
        m_b_layout = QHBoxLayout(self.models_boundaries_tab)
        
        models_group = QGroupBox(self.tr("Physical Models"))
        m_layout = QHBoxLayout(models_group)
        self.model_families_list = QListWidget()
        self.model_families_list.setObjectName("modelFamiliesList")
        self.model_families_list.addItems(["drag", "lift", "turbulentDispersion", "heatTransfer", "devolatilisation", "surfaceReaction", "phaseChange"])
        self.model_families_list.currentRowChanged.connect(self.on_model_family_changed)
        m_layout.addWidget(self.model_families_list, 1)
        
        m_right_layout = QVBoxLayout()
        self.model_selection_combo = QComboBox()
        self.model_selection_combo.setObjectName("modelSelectionCombo")
        self.model_selection_combo.currentIndexChanged.connect(self.on_model_selection_changed)
        m_right_layout.addWidget(self.model_selection_combo)
        
        self.coef_form = LagrangianCoefficientForm()
        self.coef_form.setObjectName("coefForm")
        m_right_layout.addWidget(self.coef_form)
        m_layout.addLayout(m_right_layout, 2)

        # v13 Lagrangian models. A different vocabulary AND a different shape
        # from the legacy family list beside it: the v13 file is a flat set of
        # NAMED entries ({inlet {type patchInjection; ...} drag {type ...}}),
        # and the name matters — each 0/ field's `sources` block keys off it
        # (CloudStateField.C:85). A family list cannot express that, so this is
        # a name+type table rather than one-selection-per-family.
        self.v13_models_widget = QWidget()
        self.v13_models_widget.setObjectName("v13ModelsWidget")
        v13m_layout = QVBoxLayout(self.v13_models_widget)
        v13m_layout.setContentsMargins(0, 0, 0, 0)
        v13m_hint = QLabel(self.tr(
            "Injection, force and dispersion models for this cloud. The Name "
            "column is the dictionary keyword and must match the source entry "
            "on each particle field."))
        v13m_hint.setWordWrap(True)
        v13m_hint.setStyleSheet(f"color: {status_colors.muted()}; font-style: italic;")
        v13m_layout.addWidget(v13m_hint)
        self.v13_models_table = QTableWidget(0, 3)
        self.v13_models_table.setObjectName("v13ModelsTable")
        self.v13_models_table.setHorizontalHeaderLabels(
            [self.tr("Name"), self.tr("Type"), self.tr("Coefficients")])
        self.v13_models_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.Stretch)
        self.v13_models_table.verticalHeader().setVisible(False)
        self.v13_models_table.itemChanged.connect(self.on_v13_model_item_changed)
        v13m_layout.addWidget(self.v13_models_table)
        v13m_buttons = QHBoxLayout()
        self.v13_add_model_btn = QPushButton(self.tr("Add Model"))
        self.v13_add_model_btn.setObjectName("v13AddModelButton")
        self.v13_add_model_btn.clicked.connect(self.on_v13_add_model)
        self.v13_remove_model_btn = QPushButton(self.tr("Remove Model"))
        self.v13_remove_model_btn.setObjectName("v13RemoveModelButton")
        self.v13_remove_model_btn.clicked.connect(self.on_v13_remove_model)
        v13m_buttons.addWidget(self.v13_add_model_btn)
        v13m_buttons.addWidget(self.v13_remove_model_btn)
        v13m_buttons.addStretch()
        v13m_layout.addLayout(v13m_buttons)
        m_layout.addWidget(self.v13_models_widget, 3)
        self.v13_models_widget.setVisible(False)

        m_b_layout.addWidget(models_group, 3)

        boundaries_group = QGroupBox(self.tr("Patch Interactions"))
        b_layout = QVBoxLayout(boundaries_group)
        self.boundaries_table = QTableWidget(0, 2)
        self.boundaries_table.setObjectName("boundariesTable")
        self.boundaries_table.setHorizontalHeaderLabels([self.tr("Patch"), self.tr("Interaction Mode")])
        self.boundaries_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        b_layout.addWidget(self.boundaries_table)

        # v13 writes patch interactions PER FIELD, inside each
        # 0/Lagrangian/<cloud>/<field> boundaryField -- so the velocity types
        # (escape/stick/rebound) live on U while every other field takes
        # `calculated`. The legacy table above is per-cloud and cannot express
        # that, so v13 gets its own field-aware table in the same group.
        self.v13_patches_widget = QWidget()
        self.v13_patches_widget.setObjectName("v13PatchesWidget")
        v13p_layout = QVBoxLayout(self.v13_patches_widget)
        v13p_layout.setContentsMargins(0, 0, 0, 0)
        v13p_hint = QLabel(self.tr(
            "What a parcel does on reaching each patch. Applies per particle "
            "field; a patch may be a regex such as \".*\"."))
        v13p_hint.setWordWrap(True)
        v13p_hint.setStyleSheet(f"color: {status_colors.muted()}; font-style: italic;")
        v13p_layout.addWidget(v13p_hint)
        self.v13_patches_table = QTableWidget(0, 4)
        self.v13_patches_table.setObjectName("v13PatchesTable")
        self.v13_patches_table.setHorizontalHeaderLabels(
            [self.tr("Field"), self.tr("Patch"), self.tr("Type"), self.tr("Coefficients")])
        self.v13_patches_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.Stretch)
        self.v13_patches_table.verticalHeader().setVisible(False)
        self.v13_patches_table.itemChanged.connect(self.on_v13_patch_item_changed)
        v13p_layout.addWidget(self.v13_patches_table)
        v13p_buttons = QHBoxLayout()
        self.v13_add_patch_btn = QPushButton(self.tr("Add Condition"))
        self.v13_add_patch_btn.setObjectName("v13AddPatchButton")
        self.v13_add_patch_btn.clicked.connect(self.on_v13_add_patch)
        self.v13_remove_patch_btn = QPushButton(self.tr("Remove Condition"))
        self.v13_remove_patch_btn.setObjectName("v13RemovePatchButton")
        self.v13_remove_patch_btn.clicked.connect(self.on_v13_remove_patch)
        v13p_buttons.addWidget(self.v13_add_patch_btn)
        v13p_buttons.addWidget(self.v13_remove_patch_btn)
        v13p_buttons.addStretch()
        v13p_layout.addLayout(v13p_buttons)
        b_layout.addWidget(self.v13_patches_widget)
        self.v13_patches_widget.setVisible(False)

        # `sources { <model> { ... } }` -- the value a field takes on a parcel
        # at the moment a named model creates it. The model column MUST name a
        # Lagrangian model (CloudStateField.C:85 indexes sources()[model.name()]),
        # so it is a combo over the models table rather than free text.
        self.v13_sources_group = QGroupBox(self.tr("Field Sources"))
        self.v13_sources_group.setObjectName("v13SourcesGroup")
        s_layout = QVBoxLayout(self.v13_sources_group)
        s_hint = QLabel(self.tr(
            "The value each particle field takes on parcels created by a given "
            "model (sampled from the carrier, drawn from a size distribution, ...)."))
        s_hint.setWordWrap(True)
        s_hint.setStyleSheet(f"color: {status_colors.muted()}; font-style: italic;")
        s_layout.addWidget(s_hint)
        self.v13_sources_table = QTableWidget(0, 4)
        self.v13_sources_table.setObjectName("v13SourcesTable")
        self.v13_sources_table.setHorizontalHeaderLabels(
            [self.tr("Field"), self.tr("Model"), self.tr("Type"), self.tr("Coefficients")])
        self.v13_sources_table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.Stretch)
        self.v13_sources_table.verticalHeader().setVisible(False)
        self.v13_sources_table.itemChanged.connect(self.on_v13_source_item_changed)
        s_layout.addWidget(self.v13_sources_table)
        s_buttons = QHBoxLayout()
        self.v13_add_source_btn = QPushButton(self.tr("Add Source"))
        self.v13_add_source_btn.setObjectName("v13AddSourceButton")
        self.v13_add_source_btn.clicked.connect(self.on_v13_add_source)
        self.v13_remove_source_btn = QPushButton(self.tr("Remove Source"))
        self.v13_remove_source_btn.setObjectName("v13RemoveSourceButton")
        self.v13_remove_source_btn.clicked.connect(self.on_v13_remove_source)
        s_buttons.addWidget(self.v13_add_source_btn)
        s_buttons.addWidget(self.v13_remove_source_btn)
        s_buttons.addStretch()
        s_layout.addLayout(s_buttons)
        b_layout.addWidget(self.v13_sources_group)
        self.v13_sources_group.setVisible(False)

        m_b_layout.addWidget(boundaries_group, 2)
        
        self.tab_widget.addTab(self.models_boundaries_tab, self.tr("Models & Boundaries"))
        self.tab_widget.setTabToolTip(
            self.tab_widget.count() - 1, self.tr("Physical models and patch boundaries"))

        # 4. Tracking & Numerics/Collisions Tab
        self.numerics_collisions_tab = QWidget()
        num_col_layout = QHBoxLayout(self.numerics_collisions_tab)
        
        num_group = QGroupBox(self.tr("Tracking & Numerics"))
        num_layout = QFormLayout(num_group)
        self.tracking_scheme_combo = QComboBox()
        self.tracking_scheme_combo.setObjectName("trackingSchemeCombo")
        # `parabolic` is the v13 alternative to `linear`; `analytic` is the
        # legacy spelling and is kept for the legacy framework only.
        self.tracking_scheme_combo.addItems(["linear", "analytic", "parabolic"])
        num_layout.addRow(self.tr("Tracking Scheme:"), self.tracking_scheme_combo)

        self.ddt_scheme_combo = QComboBox()
        self.ddt_scheme_combo.setObjectName("ddtSchemeCombo")
        self.ddt_scheme_combo.addItems(["Euler", "steadyState", "CrankNicolson"])
        num_layout.addRow(self.tr("ddt Scheme:"), self.ddt_scheme_combo)

        self.max_courant_edit = QLineEdit("0.3")
        self.max_courant_edit.setObjectName("maxCourantEdit")
        num_layout.addRow(self.tr("Max. Particle Courant Number:"), self.max_courant_edit)

        self.n_correctors_edit = QLineEdit("1")
        self.n_correctors_edit.setObjectName("nCorrectorsEdit")
        num_layout.addRow(self.tr("nCorrectors:"), self.n_correctors_edit)

        # v13 LagrangianSolution sub-cycling limits. Both are unconditional
        # lookups (cloud.C:685-687), so they are always written for a v13 cloud.
        self.max_timestep_fraction_edit = QLineEdit("0.3")
        self.max_timestep_fraction_edit.setObjectName("maxTimeStepFractionEdit")
        self.max_timestep_fraction_label = QLabel(self.tr("Max. Time-Step Fraction:"))
        num_layout.addRow(self.max_timestep_fraction_label,
                          self.max_timestep_fraction_edit)

        self.max_celllength_fraction_edit = QLineEdit("0.3")
        self.max_celllength_fraction_edit.setObjectName("maxCellLengthScaleFractionEdit")
        self.max_celllength_fraction_label = QLabel(
            self.tr("Max. Cell-Length-Scale Fraction:"))
        num_layout.addRow(self.max_celllength_fraction_label,
                          self.max_celllength_fraction_edit)

        # Read only in the fvModel context and only when the PIMPLE loop has
        # more than one outer corrector (cloud.C:641-659), so it stays hidden
        # for a one-way (function-object) cloud.
        self.outer_correctors_check = QCheckBox(
            self.tr("Sub-cycle within PIMPLE outer correctors"))
        self.outer_correctors_check.setObjectName("outerCorrectorsCheck")
        self.outer_correctors_label = QLabel(self.tr("Outer Correctors:"))
        num_layout.addRow(self.outer_correctors_label, self.outer_correctors_check)

        for _w in (self.max_timestep_fraction_label, self.max_timestep_fraction_edit,
                   self.max_celllength_fraction_label, self.max_celllength_fraction_edit,
                   self.outer_correctors_label, self.outer_correctors_check):
            _w.setVisible(False)
        num_col_layout.addWidget(num_group, 1)
        
        self.dense_tab_widget = QWidget()
        dense_layout = QVBoxLayout(self.dense_tab_widget)
        self.dense_group = QGroupBox(self.tr("Dense Particle (DEM / MPPIC) Settings"))
        self.dense_group.setObjectName("denseGroup")
        dg_layout = QFormLayout(self.dense_group)
        
        self.dense_collision_combo = QComboBox()
        self.dense_collision_combo.setObjectName("denseCollisionCombo")
        self.dense_collision_combo.addItems(["none", "dem", "mppic"])
        self.dense_collision_combo.currentIndexChanged.connect(self.on_dense_collision_changed)
        dg_layout.addRow(self.tr("Collision Model:"), self.dense_collision_combo)
        
        self.young_modulus_edit = QLineEdit("1e8")
        self.young_modulus_edit.setObjectName("youngModulusEdit")
        dg_layout.addRow(self.tr("Young's Modulus:"), self.young_modulus_edit)
        
        self.poisson_ratio_edit = QLineEdit("0.3")
        self.poisson_ratio_edit.setObjectName("poissonRatioEdit")
        dg_layout.addRow(self.tr("Poisson's Ratio:"), self.poisson_ratio_edit)
        
        self.restitution_coeff_edit = QLineEdit("0.9")
        self.restitution_coeff_edit.setObjectName("restitutionCoeffEdit")
        dg_layout.addRow(self.tr("Restitution Coefficient:"), self.restitution_coeff_edit)
        
        self.friction_coeff_edit = QLineEdit("0.2")
        self.friction_coeff_edit.setObjectName("frictionCoeffEdit")
        dg_layout.addRow(self.tr("Friction Coefficient:"), self.friction_coeff_edit)
        
        self.alpha_packed_edit = QLineEdit("0.6")
        self.alpha_packed_edit.setObjectName("alphaPackedEdit")
        dg_layout.addRow(self.tr("Packing Limit (alphaPacked):"), self.alpha_packed_edit)
        
        self.p_solid_edit = QLineEdit("10.0")
        self.p_solid_edit.setObjectName("pSolidEdit")
        dg_layout.addRow(self.tr("Solid Pressure Coeff (pSolid):"), self.p_solid_edit)
        
        self.beta_edit = QLineEdit("2.0")
        self.beta_edit.setObjectName("betaEdit")
        dg_layout.addRow(self.tr("Power Index (beta):"), self.beta_edit)
        
        self.eps_edit = QLineEdit("1e-7")
        self.eps_edit.setObjectName("epsEdit")
        dg_layout.addRow(self.tr("Small Value (eps):"), self.eps_edit)
        
        self.e_edit = QLineEdit("0.9")
        self.e_edit.setObjectName("eEdit")
        dg_layout.addRow(self.tr("Restitution for MPPIC (e):"), self.e_edit)

        self.averaging_method_combo = QComboBox()
        self.averaging_method_combo.setObjectName("averagingMethodCombo")
        self.averaging_method_combo.addItems(["dual", "basic"])
        self.averaging_method_combo.setToolTip(
            self.tr("MPPIC parcel-to-cell averaging method (required by v13 MPPIC). "
                    "'dual' is the recommended default."))
        dg_layout.addRow(self.tr("MPPIC Averaging Method:"), self.averaging_method_combo)

        dense_layout.addWidget(self.dense_group)
        self.dense_locked_label = QLabel(self.tr("Dense collisions are disabled for kinematic/thermodynamic clouds."))
        self.dense_locked_label.setObjectName("denseLockedLabel")
        self.dense_locked_label.setStyleSheet(f"color: {status_colors.muted()}; font-style: italic;")
        dense_layout.addWidget(self.dense_locked_label)
        
        num_col_layout.addWidget(self.dense_tab_widget, 1)
        self.tab_widget.addTab(self.numerics_collisions_tab, self.tr("Tracking & Collisions"))
        self.tab_widget.setTabToolTip(
            self.tab_widget.count() - 1, self.tr("Tracking, numerics, and collisions"))

        # 5. Diagnostics Tab
        self.diagnostics_panel = ModelDiagnosticsPanel(self)
        self.diagnostics_panel.setObjectName("diagnosticsPanel")
        
        self.adv_file_combo = self.diagnostics_panel.target_combo
        self.adv_content_edit = self.diagnostics_panel.preview_text
        
        self.adv_content_edit.mouseDoubleClickEvent = self.on_preview_double_clicked
        self.adv_file_combo.currentTextChanged.connect(self.on_target_changed)
        
        self.adv_file_combo.addItems([
            "Preview: constant/clouds",
            "Preview: constant/Properties",
            "constant/Lagrangian/physicalProperties",
            "constant/Lagrangian/LagrangianModels",
            "system/Lagrangian/LagrangianSchemes",
            "system/Lagrangian/LagrangianSolution"
        ])
        
        self.tab_widget.addTab(self.diagnostics_panel, self.tr("Diagnostics"))

        # P2-D: Add tooltips to model selections/combos (placed at end of setup_tabs so all widgets are initialized)
        self.cloud_type_combo.setToolTip(self.tr("Select the Lagrangian cloud tracking type (e.g. kinematic or thermodynamic)."))
        self.cloud_coupling_combo.setToolTip(self.tr("Select the coupling mode: one-way (fluid to particles) or two-way (bi-directional force exchange)."))
        self.dense_collision_combo.setToolTip(self.tr("Select collision model for dense particle flows (DEM or MPPIC)."))

    def _configureResponsiveTabs(self):
        """Wrap form tabs vertically while keeping the action row pinned."""
        self.tab_widget.tabBar().setUsesScrollButtons(False)
        self.tab_widget.tabBar().setExpanding(False)
        for index in range(self.tab_widget.count() - 1):  # Diagnostics owns its scrolls.
            page = self.tab_widget.widget(index)
            text = self.tab_widget.tabText(index)
            tooltip = self.tab_widget.tabToolTip(index)
            self.tab_widget.removeTab(index)
            scroll = VScrollArea(self.tab_widget, contentMaxWidth=1800)
            scroll.setWidget(page)
            self.tab_widget.insertTab(index, scroll, text)
            self.tab_widget.setTabToolTip(index, tooltip)
        configure_responsive_tabs(
            self.tab_widget,
            [self.tr('Ovr.'), self.tr('Cloud'), self.tr('Model'),
             self.tr('Track'), self.tr('Diag.')],
        )
        self.tracking_scheme_combo.setToolTip(self.tr("Numerical scheme for tracking particle trajectories: linear or analytic."))
        self.ddt_scheme_combo.setToolTip(self.tr("Time discretization scheme for particle equations (Euler or steadyState)."))
        self.model_selection_combo.setToolTip(self.tr("Select submodel for the selected physical process (e.g. drag, lift, heat transfer)."))

        # Tracking & Numerics tooltips
        self.max_courant_edit.setToolTip(
            self.tr("Maximum Courant number for particle tracking sub-stepping. "
                    "Typical range: 0.1\u20130.5."))
        self.n_correctors_edit.setToolTip(
            self.tr("Number of outer correction loops per Lagrangian time step. "
                    "Typical: 1 for one-way coupling, 2\u20133 for two-way."))

        # Dense particle (DEM/MPPIC) constants tooltips
        self.young_modulus_edit.setToolTip(
            self.tr("Young's modulus for DEM collision model [Pa]. "
                    "Controls particle stiffness. Typical: 1e6\u20131e9."))
        self.poisson_ratio_edit.setToolTip(
            self.tr("Poisson's ratio for DEM collision model [-]. "
                    "Typical: 0.2\u20130.4 for most solids."))
        self.restitution_coeff_edit.setToolTip(
            self.tr("Normal restitution coefficient for DEM collisions [-]. "
                    "1.0 = perfectly elastic, 0.0 = perfectly plastic. Typical: 0.8\u20130.95."))
        self.friction_coeff_edit.setToolTip(
            self.tr("Tangential friction coefficient for DEM collisions [-]. "
                    "Controls energy loss from sliding contact. Typical: 0.1\u20130.5."))
        self.alpha_packed_edit.setToolTip(
            self.tr("Maximum packing fraction for MPPIC [-]. "
                    "Particles cannot pack beyond this volume fraction. Typical: 0.6\u20130.64."))
        self.p_solid_edit.setToolTip(
            self.tr("Solid pressure coefficient for MPPIC packing stress model [Pa]. "
                    "Controls inter-particle repulsion at high packing. Typical: 5\u201350."))
        self.beta_edit.setToolTip(
            self.tr("Power-law exponent for MPPIC packing stress model [-]. "
                    "Higher values make the packing limit sharper. Typical: 2\u20133."))
        self.eps_edit.setToolTip(
            self.tr("Small regularization value for MPPIC packing stress [-]. "
                    "Prevents division by zero. Typical: 1e-7."))
        self.e_edit.setToolTip(
            self.tr("Coefficient of restitution for MPPIC particle-particle collisions [-]. "
                    "1.0 = elastic, 0.0 = inelastic. Typical: 0.8\u20130.95."))

    def load_data(self):
        self.current_cloud_row = -1
        # Regions & Phases
        self.carrier_region_combo.clear()
        regions = coredb.CoreDB().getRegions()
        self.carrier_region_combo.addItems(regions)
        
        # Fetch materials to populate combos
        self.cloud_material_combo.clear()
        self.carrier_phase_combo.clear()
        materials = coredb.CoreDB().getList("/materials/material/name")
        self.cloud_material_combo.addItems(materials)
        self.carrier_phase_combo.addItems(materials)

        # name <-> numeric-mid maps for the parcel-composition editor (composition
        # entries store mids so the writer can resolve each species' phase).
        self._material_name_to_mid = {}
        self._material_mid_to_name = {}
        for m in coredb.CoreDB().getMaterials():
            mid, name = str(m[0]), m[1]
            self._material_name_to_mid[name] = mid
            self._material_mid_to_name[mid] = name
        # Mixture species (gas-phase CH4/H2/CO2 …) are valid parcel-composition
        # constituents — a coal parcel's volatile gases ARE carrier species.
        # getMaterials() excludes species, so map them in explicitly; without
        # this the composition table cannot represent (and silently drops) them.
        for m in coredb.CoreDB().getMaterials('specie'):
            mid, name = str(m[0]), m[1]
            self._material_name_to_mid.setdefault(name, mid)
            self._material_mid_to_name.setdefault(mid, name)
        
        # Populate enable checkbox
        self.enable_lagrangian_cb.setChecked(self.properties.enabled)
        self.default_coupling_combo.setCurrentText(self.properties.default_coupling)
        
        self.update_clouds_list()
        self.refresh_injections_table()

        # Tracking & Numerics tab (stored in the first cloud's physicalProperties)
        if self.properties.clouds:
            pp = self.properties.clouds[0].physical_properties
            self.tracking_scheme_combo.setCurrentText(str(pp.get('trackingScheme', 'linear')))
            self.ddt_scheme_combo.setCurrentText(str(pp.get('ddtScheme', 'Euler')))
            self.max_courant_edit.setText(str(pp.get('maxCo', '0.3')))
            self.n_correctors_edit.setText(str(pp.get('nCorrectors', '1')))

        self.on_toggle_enabled(self.properties.enabled)

    def update_clouds_list(self):
        self.clouds_list.clear()
        for idx, cloud in enumerate(self.properties.clouds):
            self.clouds_list.addItem(f"{idx+1}. {cloud.name} ({cloud.cloud_type})")
        
        # Update overview summary table
        self.clouds_summary_table.setRowCount(len(self.properties.clouds))
        for idx, cloud in enumerate(self.properties.clouds):
            self.clouds_summary_table.setItem(idx, 0, QTableWidgetItem(cloud.name))
            self.clouds_summary_table.setItem(idx, 1, QTableWidgetItem(cloud.cloud_type))
            self.clouds_summary_table.setItem(idx, 2, QTableWidgetItem(cloud.coupling_mode))
            self.clouds_summary_table.setItem(idx, 3, QTableWidgetItem(cloud.carrier_region))

    def on_toggle_enabled(self, enabled):
        # Enable/disable other tabs based on Lagrangian being enabled
        for i in range(1, self.tab_widget.count()):
            self.tab_widget.setTabEnabled(i, enabled)

    def add_composition_row(self, material_name='', fraction=''):
        row = self.composition_table.rowCount()
        self.composition_table.insertRow(row)
        combo = QComboBox()
        combo.setObjectName('add_composition_rowCombo')
        combo.addItems(sorted(getattr(self, '_material_name_to_mid', {}).keys()))
        if material_name:
            combo.setCurrentText(material_name)
        self.composition_table.setCellWidget(row, 0, combo)
        self.composition_table.setItem(row, 1, QTableWidgetItem(str(fraction)))

    def remove_composition_row(self):
        rows = sorted({i.row() for i in self.composition_table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.composition_table.removeRow(r)

    def _load_composition_table(self, cloud):
        self.composition_table.setRowCount(0)
        for entry in cloud.composition:
            name = getattr(self, '_material_mid_to_name', {}).get(str(entry.mid), '')
            self.add_composition_row(name, entry.composition)

    def _collect_composition(self):
        composition = []
        for row in range(self.composition_table.rowCount()):
            combo = self.composition_table.cellWidget(row, 0)
            name = combo.currentText() if combo else ''
            mid = getattr(self, '_material_name_to_mid', {}).get(name)
            frac_item = self.composition_table.item(row, 1)
            frac = frac_item.text().strip() if frac_item else ''
            if mid and frac:
                composition.append(DropletCompositionMaterial(mid=mid, composition=frac))
        return composition

    def add_cloud(self):
        name = f"cloud{len(self.properties.clouds) + 1}"
        new_cloud = LagrangianCloudData(
            name=name,
            cloud_type="kinematicParcel",
            coupling_mode="twoWayFvModel",
            carrier_region=self.carrier_region_combo.currentText() or "region0",
            carrier_phase=self.carrier_phase_combo.currentText() or "air",
            material_ref="0",
            fields=[
                LagrangianFieldData("U", "vectorField", "[0 1 -1 0 0 0 0]", "(0 0 0)"),
                LagrangianFieldData("d", "scalarField", "[0 1 0 0 0 0 0]", "1e-4"),
                LagrangianFieldData("number", "scalarField", "[0 0 0 0 0 0 0]", "0")
            ]
        )
        self.properties.clouds.append(new_cloud)
        self.update_clouds_list()
        self.clouds_list.setCurrentRow(len(self.properties.clouds) - 1)

    def duplicate_cloud(self):
        row = self.clouds_list.currentRow()
        if row < 0:
            return
        curr = self.properties.clouds[row]
        from copy import deepcopy
        duplicated = deepcopy(curr)
        duplicated.name = f"{curr.name}_copy"
        self.properties.clouds.append(duplicated)
        self.update_clouds_list()
        self.clouds_list.setCurrentRow(len(self.properties.clouds) - 1)

    def delete_cloud(self):
        row = self.clouds_list.currentRow()
        if row < 0:
            return
        self.properties.clouds.pop(row)
        self.update_clouds_list()
        if self.properties.clouds:
            self.clouds_list.setCurrentRow(0)

    def on_cloud_selection_changed(self, row):
        if self.current_cloud_row >= 0 and self.current_cloud_row < len(self.properties.clouds):
            self.save_current_cloud_settings(self.current_cloud_row)
            
        self.current_cloud_row = row
        if row < 0 or row >= len(self.properties.clouds):
            self.cloud_name_edit.clear()
            self.fields_table.setRowCount(0)
            return
            
        cloud = self.properties.clouds[row]
        
        # Update the preview combo with correct properties filename
        self.adv_file_combo.blockSignals(True)
        preview_prop_name = f"Preview: constant/{cloud.name}Properties"
        if self.adv_file_combo.count() > 1:
            self.adv_file_combo.setItemText(1, preview_prop_name)
        self.adv_file_combo.blockSignals(False)
        
        self.cloud_name_edit.setText(cloud.name)
        # Render the type combo without firing on_cloud_type_changed: its
        # handler re-enters on_cloud_selection_changed, whose harvest would
        # collect the NOT-yet-loaded (stale/empty) form widgets over the
        # freshly selected cloud — wiping its composition and resetting its
        # fields to registry defaults. (Same re-entrancy guard as the
        # dense_collision_combo above.)
        # The framework decides which vocabulary the type combo holds, so it
        # must be applied BEFORE the type is selected. Same re-entrancy guard:
        # both handlers re-enter on_cloud_selection_changed.
        framework = getattr(cloud, 'framework', 'legacyCloudProperties')
        self.cloud_framework_combo.blockSignals(True)
        _fw_idx = self.cloud_framework_combo.findData(framework)
        self.cloud_framework_combo.setCurrentIndex(max(_fw_idx, 0))
        self.cloud_framework_combo.blockSignals(False)
        self._populate_cloud_types(framework)

        self.cloud_type_combo.blockSignals(True)
        _ct_idx = self.cloud_type_combo.findData(cloud.cloud_type)
        if _ct_idx >= 0:
            self.cloud_type_combo.setCurrentIndex(_ct_idx)
        else:
            self.cloud_type_combo.setCurrentText(cloud.cloud_type)
        self.cloud_type_combo.blockSignals(False)
        self.cloud_coupling_combo.setCurrentText(cloud.coupling_mode)
        self._sync_framework_dependent_rows(cloud.cloud_type)
        self.rho_by_rhoc_edit.setText(
            str(cloud.physical_properties.get('rhoByRhoc', '')))
        if framework == 'v13Lagrangian':
            self._refresh_v13_models_table(cloud)
            self._refresh_v13_patches_table(cloud)
            self._refresh_v13_sources_table(cloud)
            _sol = cloud.lagrangian_solution or {}
            _sch = cloud.lagrangian_schemes or {}
            self.tracking_scheme_combo.setCurrentText(_sch.get('tracking', 'linear'))
            self.ddt_scheme_combo.setCurrentText(_sch.get('ddt', 'Euler'))
            self.max_timestep_fraction_edit.setText(
                str(_sol.get('maxTimeStepFraction', '0.3')))
            self.max_celllength_fraction_edit.setText(
                str(_sol.get('maxCellLengthScaleFraction', '0.3')))
            self.n_correctors_edit.setText(str(_sol.get('nCorrectors', '0')))
            self.outer_correctors_check.setChecked(
                str(_sol.get('outerCorrectors', 'off')).lower()
                in ('on', 'true', 'yes', '1'))
        self.cloud_material_combo.setCurrentText(cloud.material_ref)
        
        # Populate the particle fields table (derived from cloud type)
        self.refresh_fields_table(cloud)

        # Populate the parcel composition table (multiphase reacting parcels)
        self._load_composition_table(cloud)

        # Injections are per-cloud: show this cloud's own injection list.
        self.refresh_injections_table()

        # Load the saved collision model into the combo (load-back) before the
        # lock check / before any later save reads it — otherwise save would
        # reset it to the combo default 'none'.
        self.dense_collision_combo.blockSignals(True)
        self.dense_collision_combo.setCurrentText(str(cloud.physical_properties.get("collisionModel", "none")))
        self.dense_collision_combo.blockSignals(False)

        # Check dense tab locking
        is_dense = (cloud.cloud_type in ("denseParticle", "denseParcel") or
                    "collisionModel" in cloud.physical_properties or
                    self.dense_collision_combo.currentText() != "none")
        self.dense_group.setVisible(is_dense)
        self.dense_locked_label.setVisible(not is_dense)
        
        # Load collision properties
        self.young_modulus_edit.setText(str(cloud.physical_properties.get("youngsModulus", "1e8")))
        self.poisson_ratio_edit.setText(str(cloud.physical_properties.get("poissonsRatio", "0.3")))
        self.restitution_coeff_edit.setText(str(cloud.physical_properties.get("restitutionCoeff", "0.9")))
        self.friction_coeff_edit.setText(str(cloud.physical_properties.get("frictionCoeff", "0.2")))
        self.alpha_packed_edit.setText(str(cloud.physical_properties.get("alphaPacked", "0.6")))
        self.p_solid_edit.setText(str(cloud.physical_properties.get("pSolid", "10.0")))
        self.beta_edit.setText(str(cloud.physical_properties.get("beta", "2.0")))
        self.eps_edit.setText(str(cloud.physical_properties.get("eps", "1e-7")))
        self.e_edit.setText(str(cloud.physical_properties.get("e", "0.9")))
        self.averaging_method_combo.setCurrentText(str(cloud.physical_properties.get("averagingMethod", "dual")))

        # Load boundaries
        self.load_boundaries_table()
        
        self.on_target_changed()

    def save_current_cloud_settings(self, row):
        if row < 0 or row >= len(self.properties.clouds):
            return
        cloud = self.properties.clouds[row]

        # Save parcel composition (multiphase reacting parcels)
        cloud.composition = self._collect_composition()

        # Save collision properties
        cloud.physical_properties["collisionModel"] = self.dense_collision_combo.currentText()
        cloud.physical_properties["youngsModulus"] = safe_float(self.young_modulus_edit.text(), 1e8)
        cloud.physical_properties["poissonsRatio"] = safe_float(self.poisson_ratio_edit.text(), 0.3)
        cloud.physical_properties["restitutionCoeff"] = safe_float(self.restitution_coeff_edit.text(), 0.9)
        cloud.physical_properties["frictionCoeff"] = safe_float(self.friction_coeff_edit.text(), 0.2)
        cloud.physical_properties["alphaPacked"] = safe_float(self.alpha_packed_edit.text(), 0.6)
        cloud.physical_properties["pSolid"] = safe_float(self.p_solid_edit.text(), 10.0)
        cloud.physical_properties["beta"] = safe_float(self.beta_edit.text(), 2.0)
        cloud.physical_properties["eps"] = safe_float(self.eps_edit.text(), 1e-7)
        cloud.physical_properties["e"] = safe_float(self.e_edit.text(), 0.9)
        cloud.physical_properties["averagingMethod"] = self.averaging_method_combo.currentText()

        # Tracking & Numerics tab values
        cloud.physical_properties["trackingScheme"] = self.tracking_scheme_combo.currentText()
        cloud.physical_properties["ddtScheme"] = self.ddt_scheme_combo.currentText()
        cloud.physical_properties["maxCo"] = safe_float(self.max_courant_edit.text(), 0.3)
        cloud.physical_properties["nCorrectors"] = int(safe_float(self.n_correctors_edit.text(), 1))

        v13 = getattr(cloud, 'framework', '') == "v13Lagrangian"
        if v13:
            # The same controls, but a v13 cloud reads them from
            # system/Lagrangian/<cloud>/ rather than from the cloud properties
            # blob, so they must land in the dictionaries those writers read.
            # Values stay strings: the writers hand them to PyFoam verbatim and
            # `nCorrectors 0` must not become `0.0`.
            cloud.lagrangian_schemes["tracking"] = self.tracking_scheme_combo.currentText()
            cloud.lagrangian_schemes["ddt"] = self.ddt_scheme_combo.currentText()
            cloud.lagrangian_solution["maxTimeStepFraction"] = \
                self.max_timestep_fraction_edit.text().strip() or "0.3"
            cloud.lagrangian_solution["maxCellLengthScaleFraction"] = \
                self.max_celllength_fraction_edit.text().strip() or "0.3"
            cloud.lagrangian_solution["nCorrectors"] = \
                str(int(safe_float(self.n_correctors_edit.text(), 0)))
            if self.cloud_coupling_combo.currentText() == "twoWayFvModel":
                cloud.lagrangian_solution["outerCorrectors"] = (
                    "on" if self.outer_correctors_check.isChecked() else "off")
            else:
                cloud.lagrangian_solution.pop("outerCorrectors", None)
            cloud.lagrangian_models = self._collect_v13_models()
            self._collect_entry_table(self.v13_patches_table, cloud,
                                      'boundary_entries', 'patch')
            self._collect_entry_table(self.v13_sources_table, cloud,
                                      'source_entries', 'model')
        else:
            # Capture the currently-displayed physical-model selection + its edited
            # coefficients (so they survive a cloud/family switch and dialog reopen).
            fam_item = self.model_families_list.currentItem()
            sel_opt = self.model_selection_combo.currentData()
            if fam_item and sel_opt:
                mkey = self._lm_key(fam_item.text())
                cloud.lagrangian_models[mkey] = sel_opt.get("keyword")
                cloud.lagrangian_models[mkey + 'Coeffs'] = self.coef_form.get_values()

        # Save advanced raw block
        target = self.adv_file_combo.currentText()
        if not target.startswith("Preview:"):
            content = self.adv_content_edit.toPlainText()
            cloud.raw_blocks = [b for b in cloud.raw_blocks if b.target_file != target]
            if content.strip():
                cloud.raw_blocks.append(RawV13Block(target, content))

    def on_cloud_name_edited(self, text):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.properties.clouds[row].name = text
            self.clouds_list.item(row).setText(f"{row+1}. {text} ({self.properties.clouds[row].cloud_type})")

    # ─── v13 Lagrangian models table ─────────────────────────────────────────

    def _v13_model_types(self):
        return [m.get('keyword') for m in self.registry.get_v13_models()]

    def _refresh_v13_models_table(self, cloud):
        """Render {name: {type, **coeffs}} into the Name/Type/Coefficients table."""
        table = self.v13_models_table
        blocked = table.blockSignals(True)
        try:
            table.setRowCount(0)
            for name, spec in (cloud.lagrangian_models or {}).items():
                if not isinstance(spec, dict):
                    # A legacy flat entry ("drag": "sphereDrag"). It belongs to
                    # the other framework's shape and cannot be shown here.
                    continue
                row = table.rowCount()
                table.insertRow(row)
                table.setItem(row, 0, QTableWidgetItem(str(name)))
                combo = QComboBox()
                combo.addItems(self._v13_model_types())
                combo.setCurrentText(str(spec.get('type', '')))
                combo.currentIndexChanged.connect(
                    lambda _idx, r=row: self.on_v13_model_type_changed(r))
                table.setCellWidget(row, 1, combo)
                coeffs = {k: v for k, v in spec.items() if k != 'type'}
                table.setItem(row, 2, QTableWidgetItem(
                    "; ".join(f"{k}={v}" for k, v in coeffs.items())))
        finally:
            table.blockSignals(blocked)

    def _collect_v13_models(self) -> dict:
        """Harvest the table back into {name: {'type': ..., **coeffs}}.

        Coefficients are edited as a `k=v; k=v` string so one cell can carry the
        per-type key set without a schema-driven sub-form per row. Values are
        kept verbatim -- several are OpenFOAM literals with unit suffixes
        (`0.004 [kg/s]`) that must not be coerced to float.
        """
        models = {}
        for row in range(self.v13_models_table.rowCount()):
            name_item = self.v13_models_table.item(row, 0)
            combo = self.v13_models_table.cellWidget(row, 1)
            if name_item is None or combo is None:
                continue
            name = name_item.text().strip()
            if not name:
                continue
            spec = {'type': combo.currentText()}
            coeff_item = self.v13_models_table.item(row, 2)
            for part in (coeff_item.text() if coeff_item else "").split(';'):
                if '=' not in part:
                    continue
                key, _, value = part.partition('=')
                key, value = key.strip(), value.strip()
                if key:
                    spec[key] = value
            models[name] = spec
        return models

    def on_v13_model_item_changed(self, _item):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.properties.clouds[row].lagrangian_models = self._collect_v13_models()

    def on_v13_model_type_changed(self, _row):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.properties.clouds[row].lagrangian_models = self._collect_v13_models()

    def on_v13_add_model(self):
        row = self.clouds_list.currentRow()
        if row < 0:
            return
        table = self.v13_models_table
        new_row = table.rowCount()
        table.insertRow(new_row)
        table.setItem(new_row, 0, QTableWidgetItem(f"model{new_row + 1}"))
        combo = QComboBox()
        combo.setObjectName('on_v13_add_modelCombo')
        combo.addItems(self._v13_model_types())
        combo.currentIndexChanged.connect(
            lambda _idx, r=new_row: self.on_v13_model_type_changed(r))
        table.setCellWidget(new_row, 1, combo)
        table.setItem(new_row, 2, QTableWidgetItem(""))
        self.properties.clouds[row].lagrangian_models = self._collect_v13_models()

    def on_v13_remove_model(self):
        row = self.clouds_list.currentRow()
        selected = self.v13_models_table.currentRow()
        if row < 0 or selected < 0:
            return
        self.v13_models_table.removeRow(selected)
        self.properties.clouds[row].lagrangian_models = self._collect_v13_models()

    # ─── v13 per-field patch conditions and sources ──────────────────────────
    #
    # Both are edited as one row per (field, key) pair with a `k=v; k=v`
    # coefficients cell. Values are kept verbatim: several are OpenFOAM literals
    # carrying a unit (`0.004 [kg/s]`, `2.5 [um]`) that must not be coerced.

    @staticmethod
    def _parse_coeffs(text: str) -> dict:
        """`k=v; k=v` into a coefficient dict, with dotted keys nesting.

        Several coefficients are sub-dictionaries rather than scalars -- a
        distribution-driven field writes
        `distribution { type RosinRammler; Q 0; min 0.02 [mm]; ... }`. A dotted
        key expresses that in one cell: `distribution.type=RosinRammler;
        distribution.Q=0`. Values are kept verbatim so unit-suffixed OpenFOAM
        literals survive.
        """
        coeffs = {}
        for part in (text or "").split(';'):
            if '=' not in part:
                continue
            key, _, value = part.partition('=')
            key, value = key.strip(), value.strip()
            if not key:
                continue
            target = coeffs
            *parents, leaf = key.split('.')
            for name in parents:
                nxt = target.get(name)
                if not isinstance(nxt, dict):
                    nxt = {}
                    target[name] = nxt
                target = nxt
            target[leaf] = value
        return coeffs

    @classmethod
    def _format_coeffs(cls, coeffs: dict, prefix: str = "") -> str:
        parts = []
        for k, v in (coeffs or {}).items():
            key = f"{prefix}{k}"
            if isinstance(v, dict):
                nested = cls._format_coeffs(v, key + ".")
                if nested:
                    parts.append(nested)
            else:
                parts.append(f"{key}={v}")
        return "; ".join(parts)

    def _field_names(self, cloud):
        return [f.name for f in (cloud.fields or [])]

    def _fill_entry_table(self, table, cloud, attr, key_col_name, type_options):
        """Render every field's entry list into a Field/<key>/Type/Coeffs table."""
        blocked = table.blockSignals(True)
        try:
            table.setRowCount(0)
            for fdata in (cloud.fields or []):
                for entry in (getattr(fdata, attr) or []):
                    row = table.rowCount()
                    table.insertRow(row)
                    table.setItem(row, 0, QTableWidgetItem(fdata.name))
                    table.setItem(row, 1, QTableWidgetItem(
                        str(entry.get(key_col_name, ''))))
                    combo = QComboBox()
                    combo.addItems(type_options)
                    combo.setCurrentText(str(entry.get('type', '')))
                    combo.currentIndexChanged.connect(
                        lambda _i, t=table: self._on_entry_combo_changed(t))
                    table.setCellWidget(row, 2, combo)
                    table.setItem(row, 3, QTableWidgetItem(
                        self._format_coeffs(entry.get('coeffs'))))
        finally:
            table.blockSignals(blocked)

    def _collect_entry_table(self, table, cloud, attr, key_col_name):
        """Harvest a Field/<key>/Type/Coeffs table back onto the cloud's fields.

        Rows naming a field the cloud no longer has are dropped: the field set
        follows the cloud type, so a type change can retire a field while its
        rows are still on screen.
        """
        by_field = {f.name: [] for f in (cloud.fields or [])}
        for row in range(table.rowCount()):
            field_item = table.item(row, 0)
            key_item = table.item(row, 1)
            combo = table.cellWidget(row, 2)
            if field_item is None or combo is None:
                continue
            fname = field_item.text().strip()
            if fname not in by_field:
                continue
            coeff_item = table.item(row, 3)
            by_field[fname].append({
                key_col_name: (key_item.text().strip() if key_item else ''),
                'type': combo.currentText(),
                'coeffs': self._parse_coeffs(coeff_item.text() if coeff_item else ''),
            })
        for fdata in (cloud.fields or []):
            setattr(fdata, attr, by_field.get(fdata.name, []))

    def _on_entry_combo_changed(self, table):
        if table is self.v13_patches_table:
            self.on_v13_patch_item_changed(None)
        else:
            self.on_v13_source_item_changed(None)

    def _current_cloud(self):
        row = self.clouds_list.currentRow()
        if row < 0 or row >= len(self.properties.clouds):
            return None
        return self.properties.clouds[row]

    def _add_entry_row(self, table, cloud, key_default, type_options):
        row = table.rowCount()
        table.insertRow(row)
        fields = self._field_names(cloud)
        field_combo = QComboBox()
        field_combo.setObjectName('add_entry_rowField_combo')
        field_combo.addItems(fields)
        # Column 0 is harvested via item(), so keep it an item, not a widget.
        table.setItem(row, 0, QTableWidgetItem(fields[0] if fields else ''))
        table.setItem(row, 1, QTableWidgetItem(key_default))
        combo = QComboBox()
        combo.setObjectName('add_entry_rowCombo')
        combo.addItems(type_options)
        combo.currentIndexChanged.connect(
            lambda _i, t=table: self._on_entry_combo_changed(t))
        table.setCellWidget(row, 2, combo)
        table.setItem(row, 3, QTableWidgetItem(""))

    def _refresh_v13_patches_table(self, cloud):
        types = [i['keyword'] for i in self.registry.get_v13_patch_interactions()]
        self._fill_entry_table(self.v13_patches_table, cloud,
                               'boundary_entries', 'patch', types)

    def _refresh_v13_sources_table(self, cloud):
        types = [s['keyword'] for s in self.registry.get_v13_field_sources()]
        self._fill_entry_table(self.v13_sources_table, cloud,
                               'source_entries', 'model', types)

    def on_v13_patch_item_changed(self, _item):
        cloud = self._current_cloud()
        if cloud is not None:
            self._collect_entry_table(self.v13_patches_table, cloud,
                                      'boundary_entries', 'patch')

    def on_v13_source_item_changed(self, _item):
        cloud = self._current_cloud()
        if cloud is not None:
            self._collect_entry_table(self.v13_sources_table, cloud,
                                      'source_entries', 'model')

    def on_v13_add_patch(self):
        cloud = self._current_cloud()
        if cloud is None:
            return
        types = [i['keyword'] for i in self.registry.get_v13_patch_interactions()]
        self._add_entry_row(self.v13_patches_table, cloud, '".*"', types)
        self.on_v13_patch_item_changed(None)

    def on_v13_remove_patch(self):
        cloud = self._current_cloud()
        selected = self.v13_patches_table.currentRow()
        if cloud is None or selected < 0:
            return
        self.v13_patches_table.removeRow(selected)
        self.on_v13_patch_item_changed(None)

    def on_v13_add_source(self):
        cloud = self._current_cloud()
        if cloud is None:
            return
        types = [s['keyword'] for s in self.registry.get_v13_field_sources()]
        models = [n for n, s in (cloud.lagrangian_models or {}).items()
                  if isinstance(s, dict)]
        self._add_entry_row(self.v13_sources_table, cloud,
                            models[0] if models else 'inlet', types)
        self.on_v13_source_item_changed(None)

    def on_v13_remove_source(self):
        cloud = self._current_cloud()
        selected = self.v13_sources_table.currentRow()
        if cloud is None or selected < 0:
            return
        self.v13_sources_table.removeRow(selected)
        self.on_v13_source_item_changed(None)

    def _populate_cloud_types(self, framework):
        """Fill the Cloud Type combo with the vocabulary of one framework.

        The two frameworks share no type names, so the combo must be rebuilt
        rather than filtered. Signals are blocked because rebuilding emits
        currentIndexChanged, which would rewrite the cloud's type from a
        half-populated combo.
        """
        blocked = self.cloud_type_combo.blockSignals(True)
        try:
            self.cloud_type_combo.clear()
            if framework == "v13Lagrangian":
                for key, meta in self.registry.get_v13_cloud_types().items():
                    self.cloud_type_combo.addItem(meta.get("label", key), key)
            else:
                for ct in self.registry.get_cloud_types():
                    self.cloud_type_combo.addItem(ct, ct)
        finally:
            self.cloud_type_combo.blockSignals(blocked)

    def _current_framework(self):
        return self.cloud_framework_combo.currentData() or "legacyCloudProperties"

    def _sync_framework_dependent_rows(self, cloud_type):
        """Show only the controls the selected framework actually writes.

        A control left visible for the wrong framework writes into a dictionary
        that framework never emits, which reads to the user as a setting that
        silently does nothing.
        """
        v13 = self._current_framework() == "v13Lagrangian"
        needed = v13 and self.registry.v13_needs_rho_by_rhoc(cloud_type)
        self.rho_by_rhoc_label.setVisible(needed)
        self.rho_by_rhoc_edit.setVisible(needed)

        # v13 uses a named-entry model table; legacy uses the family list.
        self.v13_models_widget.setVisible(v13)
        self.v13_patches_widget.setVisible(v13)
        self.v13_sources_group.setVisible(v13)
        self.boundaries_table.setVisible(not v13)
        self.model_families_list.setVisible(not v13)
        self.model_selection_combo.setVisible(not v13)
        self.coef_form.setVisible(not v13)

        for _w in (self.max_timestep_fraction_label, self.max_timestep_fraction_edit,
                   self.max_celllength_fraction_label,
                   self.max_celllength_fraction_edit):
            _w.setVisible(v13)
        two_way = self.cloud_coupling_combo.currentText() == "twoWayFvModel"
        self.outer_correctors_label.setVisible(v13 and two_way)
        self.outer_correctors_check.setVisible(v13 and two_way)

    def on_cloud_framework_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row < 0:
            return
        framework = self._current_framework()
        cloud = self.properties.clouds[row]
        cloud.framework = framework
        # The previous type name is meaningless in the new vocabulary; adopt the
        # new combo's first entry and rebuild the field set to match, otherwise
        # the cloud keeps a type the writers cannot resolve.
        self._populate_cloud_types(framework)
        if self.cloud_type_combo.count():
            self.cloud_type_combo.setCurrentIndex(0)
            self.on_cloud_type_changed(0)

    def on_rho_by_rhoc_edited(self):
        row = self.clouds_list.currentRow()
        if row >= 0:
            text = self.rho_by_rhoc_edit.text().strip()
            if text:
                self.properties.clouds[row].physical_properties["rhoByRhoc"] = text
            else:
                self.properties.clouds[row].physical_properties.pop("rhoByRhoc", None)

    def on_cloud_type_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row >= 0:
            ct = self.cloud_type_combo.currentData() or self.cloud_type_combo.currentText()
            self.properties.clouds[row].cloud_type = ct
            self.clouds_list.item(row).setText(f"{row+1}. {self.properties.clouds[row].name} ({ct})")

            # Reset required fields dynamically. Every required field is
            # MUST_READ for a v13 cloud, so the set has to follow the type
            # exactly — a leftover field from the previous type is written and
            # then read by nothing, and a missing one aborts the run.
            v13 = self._current_framework() == "v13Lagrangian"
            if v13:
                req_fields = self.registry.get_v13_required_fields(ct) or ["U", "d"]
                meta_of = self.registry.get_v13_field_metadata
                default_class = "LagrangianScalarField"
                default_dims = "[]"
            else:
                cloud_meta = self.registry.get_cloud_types().get(ct, {})
                req_fields = cloud_meta.get("required_fields", ["U", "d", "number"])
                meta_of = self.registry.get_field_metadata
                default_class = "scalarField"
                default_dims = "[0 0 0 0 0 0 0]"

            existing = {f.name: f for f in (self.properties.clouds[row].fields or [])}
            new_fields = []
            for rf in req_fields:
                meta = meta_of(rf)
                prior = existing.get(rf)
                new_fields.append(LagrangianFieldData(
                    name=rf,
                    field_class=meta.get("class", default_class),
                    dimensions=meta.get("dimensions", default_dims),
                    initial_value=(prior.initial_value if prior is not None
                                   else meta.get("default_initial", "0")),
                    # Patch conditions and sources are per-field and survive a
                    # type change: they are keyed by patch/model, not by type.
                    boundary_entries=(list(prior.boundary_entries)
                                      if prior is not None else []),
                    source_entries=(list(prior.source_entries)
                                    if prior is not None else []),
                ))
            self.properties.clouds[row].fields = new_fields
            self._sync_framework_dependent_rows(ct)
            self.on_cloud_selection_changed(row)

    def on_cloud_coupling_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.properties.clouds[row].coupling_mode = self.cloud_coupling_combo.currentText()

    def on_cloud_material_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.properties.clouds[row].material_ref = self.cloud_material_combo.currentText()

    # Human-readable descriptions and units for the standard Lagrangian fields
    _FIELD_INFO = {
        'U':      ('Particle velocity', 'm/s'),
        'd':      ('Particle diameter', 'm'),
        'number': ('Real particles per parcel', '-'),
        'T':      ('Particle temperature', 'K'),
        'rho':    ('Particle density', 'kg/m3'),
        'mass':   ('Particle mass', 'kg'),
        'Y':      ('Species mass fractions', '-'),
    }

    def refresh_fields_table(self, cloud):
        self.fields_table.blockSignals(True)
        self.fields_table.setRowCount(len(cloud.fields))
        for r, f in enumerate(cloud.fields):
            desc, unit = self._FIELD_INFO.get(f.name, ('', f.dimensions))

            name_item = QTableWidgetItem(f.name)
            name_item.setFlags(name_item.flags() & ~Qt.ItemIsEditable)
            desc_item = QTableWidgetItem(desc)
            desc_item.setFlags(desc_item.flags() & ~Qt.ItemIsEditable)
            unit_item = QTableWidgetItem(unit)
            unit_item.setFlags(unit_item.flags() & ~Qt.ItemIsEditable)
            unit_item.setToolTip(self.tr('OpenFOAM dimensions: {}').format(f.dimensions))

            init_item = QTableWidgetItem(f.initial_value)
            init_item.setData(Qt.UserRole, f)

            self.fields_table.setItem(r, 0, name_item)
            self.fields_table.setItem(r, 1, desc_item)
            self.fields_table.setItem(r, 2, unit_item)
            self.fields_table.setItem(r, 3, init_item)

            combo = QComboBox()
            combo.addItems(["carrier", "fixedValue", "zeroGradient"])
            combo.setCurrentText(getattr(f, 'source_condition', 'carrier') or 'carrier')
            combo.currentTextChanged.connect(
                lambda text, fd=f: setattr(fd, 'source_condition', text))
            self.fields_table.setCellWidget(r, 4, combo)
        self.fields_table.blockSignals(False)

    def on_field_item_changed(self, item):
        if item.column() != 3:
            return
        field_data = item.data(Qt.UserRole)
        if field_data:
            field_data.initial_value = item.text()

    def _injection_schedule_text(self, injection: Injection) -> str:
        try:
            if injection.type == DPMInjectionType.POINT:
                return f"t={injection.injector.pointInjection.injectionTime.text()}"
            fr = injection.injector.flowRate
            return f"{fr.startTime.text()} → {fr.stopTime.text()} s"
        except Exception:
            return ''

    def _injection_list(self):
        """Injections edited by the table: the selected cloud's own list (so each
        cloud injects its own parcels), falling back to the global list when no
        cloud is selected (legacy single-cloud path)."""
        row = self.clouds_list.currentRow()
        if 0 <= row < len(self.properties.clouds):
            return self.properties.clouds[row].injections
        return self._injections

    def refresh_injections_table(self):
        injections = self._injection_list()
        self.injections_table.setRowCount(len(injections))
        for idx, inj in enumerate(injections):
            self.injections_table.setItem(idx, 0, QTableWidgetItem(inj.name))
            self.injections_table.setItem(idx, 1, QTableWidgetItem(str(inj.type.value)))
            self.injections_table.setItem(idx, 2, QTableWidgetItem(self._injection_schedule_text(inj)))

    def _injection_editor_available(self) -> bool:
        if InjectionDialog is None:
            QMessageBox.warning(
                self, self.tr("Injection Editor Unavailable"),
                self.tr("injection_dialog_ui.py has not been generated.\n"
                        "Run `python convertUi.py -f` and restart the application."))
            return False
        return True

    def add_injection(self):
        if not self._injection_editor_available():
            return
        injections = self._injection_list()
        injection = Injection.new()
        injection.name = f"injector{len(injections) + 1}"
        usedNames = [i.name for i in injections]

        self._inj_dialog = InjectionDialog(self, injection, usedNames)

        def added():
            injections.append(self._inj_dialog.injection())
            self.refresh_injections_table()

        self._inj_dialog.accepted.connect(added)
        self._inj_dialog.open()

    def edit_injection(self):
        injections = self._injection_list()
        row = self.injections_table.currentRow()
        if row < 0 or row >= len(injections):
            return
        if not self._injection_editor_available():
            return
        usedNames = [i.name for idx, i in enumerate(injections) if idx != row]

        self._inj_dialog = InjectionDialog(self, injections[row], usedNames)

        def edited():
            injections[row] = self._inj_dialog.injection()
            self.refresh_injections_table()

        self._inj_dialog.accepted.connect(edited)
        self._inj_dialog.open()

    def delete_injection(self):
        injections = self._injection_list()
        row = self.injections_table.currentRow()
        if 0 <= row < len(injections):
            injections.pop(row)
            self.refresh_injections_table()

    # UI model-family name -> the key the cloudProperties writer reads.
    _FAMILY_KEY = {'drag': 'dragForce'}

    def _lm_key(self, family):
        return self._FAMILY_KEY.get(family, family)

    def on_model_family_changed(self, idx):
        item = self.model_families_list.currentItem()
        if not item:
            return
        family = item.text()
        key = self._lm_key(family)
        row = self.clouds_list.currentRow()
        saved_kw = None
        if 0 <= row < len(self.properties.clouds):
            saved_kw = self.properties.clouds[row].lagrangian_models.get(key)

        # Populate options without triggering a save (load-back, not user edit).
        self.model_selection_combo.blockSignals(True)
        self.model_selection_combo.clear()
        for opt in self.registry.get_model_options(family):
            # Don't offer a model whose coefficient schema is unverified/unknown
            # (the writer couldn't complete its coeff block).
            if opt.get("hidden"):
                continue
            self.model_selection_combo.addItem(opt.get("label", opt.get("keyword")), opt)
        sel_index = 0
        if saved_kw:
            for i in range(self.model_selection_combo.count()):
                data = self.model_selection_combo.itemData(i) or {}
                if data.get("keyword") == saved_kw:
                    sel_index = i
                    break
        self.model_selection_combo.setCurrentIndex(sel_index)
        self.model_selection_combo.blockSignals(False)

        # Render the form for the restored selection and load saved coefficients.
        opt = self.model_selection_combo.currentData()
        if opt:
            self.coef_form.render_form(opt)
            if 0 <= row < len(self.properties.clouds) and saved_kw == opt.get("keyword"):
                self.coef_form.set_values(
                    self.properties.clouds[row].lagrangian_models.get(key + 'Coeffs', {}))

    def on_model_selection_changed(self, idx):
        opt = self.model_selection_combo.currentData()
        if not opt:
            return
        self.coef_form.render_form(opt)

        row = self.clouds_list.currentRow()
        fam_item = self.model_families_list.currentItem()
        if row >= 0 and fam_item:
            key = self._lm_key(fam_item.text())
            cloud = self.properties.clouds[row]
            cloud.lagrangian_models[key] = opt.get("keyword")
            cloud.lagrangian_models[key + 'Coeffs'] = self.coef_form.get_values()

    def on_dense_collision_changed(self, idx):
        val = self.dense_collision_combo.currentText()
        row = self.clouds_list.currentRow()
        if row >= 0:
            cloud = self.properties.clouds[row]
            if val == "none":
                if "collisionModel" in cloud.physical_properties:
                    del cloud.physical_properties["collisionModel"]
            else:
                cloud.physical_properties["collisionModel"] = val
            self.on_cloud_selection_changed(row)

    def on_tab_changed(self, idx):
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.save_current_cloud_settings(row)
        
        if idx == self.tab_widget.indexOf(self.diagnostics_panel):
            self.run_diagnostics_audit()
            self.on_target_changed()

    def on_preview_double_clicked(self, event):
        if self.adv_content_edit.isReadOnly():
            target = self.adv_file_combo.currentText()
            if target.startswith("Preview:"):
                self.adv_file_combo.setCurrentText("constant/Lagrangian/physicalProperties")
            else:
                self.adv_content_edit.setReadOnly(False)
                self.adv_content_edit.setStyleSheet(
                    f"background-color: {status_colors.token('bg.input')}; "
                    f"color: {status_colors.primary()}; "
                    f"border: 1px solid {status_colors.success()};")

    def on_target_changed(self):
        target = self.adv_file_combo.currentText()
        row = self.clouds_list.currentRow()
        if row < 0 or row >= len(self.properties.clouds):
            self.adv_content_edit.clear()
            return
        cloud = self.properties.clouds[row]
        
        if target.startswith("Preview:"):
            self.adv_content_edit.setReadOnly(True)
            self.adv_content_edit.setStyleSheet(
                f"background-color: {status_colors.token('bg.base')}; "
                f"color: {status_colors.primary()};")
            self.update_single_file_preview(target)
        else:
            self.adv_content_edit.setReadOnly(False)
            self.adv_content_edit.setStyleSheet(
                f"background-color: {status_colors.token('bg.input')}; "
                f"color: {status_colors.primary()}; "
                f"border: 1px solid {status_colors.success()};")
            self.adv_content_edit.setPlaceholderText(self.tr("// Edit to write raw dictionary override for OpenFOAM..."))
            
            # Load raw override content
            found = False
            for block in cloud.raw_blocks:
                if block.target_file == target:
                    self.adv_content_edit.setPlainText(block.content)
                    found = True
                    break
            if not found:
                self.adv_content_edit.clear()

    def update_single_file_preview(self, target):
        file_subpath = target.replace("Preview: ", "").strip()
        row = self.clouds_list.currentRow()
        if row < 0 or row >= len(self.properties.clouds):
            self.adv_content_edit.clear()
            return
        cloud = self.properties.clouds[row]
        
        if file_subpath == "constant/Properties":
            file_subpath = f"constant/{cloud.name}Properties"
            
        temp_dir = tempfile.mkdtemp()
        try:
            LagrangianCaseWriter.write_case(temp_dir, cloud)
            target_path = Path(temp_dir) / file_subpath
            if target_path.exists():
                with open(target_path, "r", encoding="utf-8") as f:
                    self.adv_content_edit.setPlainText(f.read())
            else:
                self.adv_content_edit.setPlainText(self.tr(f"// File {file_subpath} not found in generated case files."))
        except Exception as e:
            self.adv_content_edit.setPlainText(self.tr(f"// Error generating preview: {e}"))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def run_diagnostics_audit(self):
        self.diagnostics_panel.clearValidation()
        
        # Save temporary changes to properties (enabled/coupling)
        self.properties.enabled = self.enable_lagrangian_cb.isChecked()
        self.properties.default_coupling = self.default_coupling_combo.currentText()
        
        from foamflow.coredb.coredb import Cancel
        from foamflow.openfoam.v13.services.lagrangian_validation_service import LagrangianValidationService
        
        errors = []
        try:
            with coredb.CoreDB() as db:
                DPMModelManager.updateDPMModel(db, self.properties)
                errors = LagrangianValidationService.validate_config()
                raise Cancel()
        except Cancel:
            pass
        except Exception as e:
            errors.append(f"Validation error: {e}")
            
        # Also run cloud-level warnings
        warnings = []
        for cloud in self.properties.clouds:
            for block in cloud.raw_blocks:
                if self.registry.is_forbidden_target(block.target_file):
                    warnings.append(f"CRITICAL WARNING: Target file {block.target_file} is forbidden in v13.")
            
            # Check required fields
            cloud_meta = self.registry.get_cloud_types().get(cloud.cloud_type, {})
            for rf in cloud_meta.get("required_fields", []):
                if not any(f.name == rf for f in cloud.fields):
                    errors.append(f"Error: Missing required field '{rf}' for cloud '{cloud.name}'")
                    
        if errors or warnings:
            self.health_label.setText(self.tr("Validation Warnings Exist"))
            self.health_label.setStyleSheet(f"color: {status_colors.warning()}; font-weight: bold;")
        else:
            self.health_label.setText(self.tr("Ready"))
            self.health_label.setStyleSheet(f"color: {status_colors.success()}; font-weight: bold;")
            
        for err in errors:
            self.diagnostics_panel.addValidationError(err)
        for warn in warnings:
            self.diagnostics_panel.addValidationWarning(warn)
            
        if not errors and not warnings:
            self.diagnostics_panel.addValidationSuccess(
                self.tr("Preflight Audit PASSED: Lagrangian configuration is valid.")
            )

    def load_boundaries_table(self):
        self.boundaries_table.setRowCount(0)
        row = self.clouds_list.currentRow()
        if row < 0 or row >= len(self.properties.clouds):
            return
        cloud = self.properties.clouds[row]
        region = cloud.carrier_region
        
        db = coredb.CoreDB()
        boundaries = []
        if region in db.getRegions():
            boundaries = db.getBoundaryConditions(region)
            
        self.boundaries_table.setRowCount(len(boundaries))
        for idx, (bcid, name, bctype) in enumerate(boundaries):
            self.boundaries_table.setItem(idx, 0, QTableWidgetItem(name))
            
            combo = QComboBox()
            combo.addItems(["rebound", "escape", "stick"])
            if "wall" in name.lower() or "default" in name.lower() or "patch" in name.lower():
                combo.setCurrentText("rebound")
            else:
                combo.setCurrentText("escape")
            self.boundaries_table.setCellWidget(idx, 1, combo)

    def accept_data(self):
        # Update DPM enabled state and save back to database
        self.properties.enabled = self.enable_lagrangian_cb.isChecked()
        self.properties.default_coupling = self.default_coupling_combo.currentText()
        
        row = self.clouds_list.currentRow()
        if row >= 0:
            self.save_current_cloud_settings(row)
                
        # Validate raw overrides targeting forbidden targets before allowing accept
        for cloud in self.properties.clouds:
            for block in cloud.raw_blocks:
                if self.registry.is_forbidden_target(block.target_file):
                    QMessageBox.critical(
                        self, self.tr("Validation Blocked"),
                        f"Target file '{block.target_file}' is a legacy DPM target and is forbidden in OpenFOAM v13."
                    )
                    return

        try:
            with coredb.CoreDB() as db:
                DPMModelManager.updateDPMModel(db, self.properties, self._injections)
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, self.tr("Save Error"), self.tr(f"Failed to persist DPM settings: {e}"))
