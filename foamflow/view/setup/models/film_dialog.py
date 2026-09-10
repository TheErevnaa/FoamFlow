# -*- coding: utf-8 -*-
"""Surface Film settings dialog — Fluent-style guided workflow.

All 6 exposure phases (mode cards, pickers, BC impact, interaction gating,
numerics presets, thermal dependency) are implemented here.  The underlying
ModelsDB persistence API is unchanged; only the presentation layer changed.

Backward-compatibility note:
    enable_checkbox, module_combo, coupling_combo, mesh_mode_combo,
    numerics_table, boundaries_table, and _boundary_rows are kept as
    attributes (hidden or in tabs) so existing tests continue to work.
"""
from __future__ import annotations

import re

import logging

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPushButton, QRadioButton,
    QScrollArea, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QSizePolicy,
)

from foamflow.coredb import coredb
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB, FilmModel
from foamflow.services.surface_film.surface_film_service import SurfaceFilmService
from foamflow.view.widgets.model_diagnostics_panel import ModelDiagnosticsPanel
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.theming import status_colors
from foamflow.view.widgets.layout_sizing import (
    configure_form_layout, configure_responsive_tabs,
)

_service = SurfaceFilmService()
logger = logging.getLogger(__name__)

# ── Mode definitions ──────────────────────────────────────────────────────────
# (key, label, short_desc, enabled, solver_module, coupling, mesh_mode)
_MODE_DEFS = [
    ('off',       'Off',
     'Surface film disabled',
     False, 'isothermalFilm', 'standalone', 'existing'),
    ('iso_sa',    'Isothermal\nStandalone',
     'Single-region thin film on wall surfaces\n(foamRun -solver isothermalFilm)',
     True,  'isothermalFilm', 'standalone', 'existing'),
    ('iso_co',    'Isothermal\nCoupled',
     'Film coupled to primary flow region\n(foamMultiRun)',
     True,  'isothermalFilm', 'coupled',    'existing'),
    ('therm_co',  'Thermal\nCoupled',
     'Energy-coupled film with heat transfer\n(foamMultiRun)',
     True,  'film',           'coupled',    'existing'),
    ('gen_mesh',  'Generated\nFilm-Region Mesh',
     'Extrude film region from wall patches\n(foamRun -solver isothermalFilm)',
     True,  'isothermalFilm', 'standalone', 'generate'),
]


# ── Patch-picker helper dialog ────────────────────────────────────────────────

class _PatchPickerDialog(QDialog):
    """Multi-select patch picker populated from the current project."""

    def __init__(self, title: str, current_text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr(title))
        self.resize(320, 400)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr("Available patches (multi-select):")))

        self._list = QListWidget()
        self._list.setObjectName('list')
        self._list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)

        try:
            db = coredb.CoreDB()
            from foamflow.coredb.boundary_db import BoundaryDB
            for item in BoundaryDB.getBoundarySelectorItems():
                litem = QListWidgetItem(item.text)
                self._list.addItem(litem)
                if item.text in [s.strip() for s in current_text.split(',')]:
                    litem.setSelected(True)
        except Exception:
            logger.debug(
                'Could not populate the surface-film patch picker',
                exc_info=True,
            )

        layout.addWidget(self._list)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        layout.addWidget(bb)

    def selected_patches(self) -> str:
        return ', '.join(i.text() for i in self._list.selectedItems())


# ── Film Boundary Sub-dialog ──────────────────────────────────────────────────

class FilmBoundaryDialog(ResizableDialog):
    """Per-boundary film property editor with project-aware neighbor pickers."""

    def __init__(self, parent=None, bc_name="", film_bc=None, has_t=False):
        super().__init__(parent)
        self.setWindowTitle(self.tr(f"Boundary Settings - {bc_name}"))
        self.resize(440, 420)
        self._initUI(film_bc, has_t)

    def _initUI(self, film_bc, has_t):
        film_bc = film_bc or {}
        layout = QFormLayout(self)

        self.delta_value = QLineEdit(str(film_bc.get('deltaValue', 1e-4)))
        self.delta_value.setObjectName('delta_value')
        layout.addRow(self.tr("delta value [m]:"), self.delta_value)

        self.delta_fluctuation_scale = QLineEdit(str(film_bc.get('deltaFluctuationScale', 0.05)))
        self.delta_fluctuation_scale.setObjectName('delta_fluctuation_scale')
        layout.addRow(self.tr("delta fluctuation scale:"), self.delta_fluctuation_scale)

        self.delta_alpha = QLineEdit(str(film_bc.get('deltaAlpha', 0.1)))
        self.delta_alpha.setObjectName('delta_alpha')
        layout.addRow(self.tr("delta alpha:"), self.delta_alpha)

        self.contact_angle_model = QComboBox()
        self.contact_angle_model.setObjectName('contact_angle_model')
        self.contact_angle_model.addItems(["constant", "gravitational"])
        self.contact_angle_model.setCurrentText(str(film_bc.get('contactAngleModel', 'constant')))
        layout.addRow(self.tr("Contact Angle Model:"), self.contact_angle_model)

        self.contact_angle = QLineEdit(str(film_bc.get('contactAngle', 90.0)))
        self.contact_angle.setObjectName('contact_angle')
        layout.addRow(self.tr("Contact Angle (theta0) [deg]:"), self.contact_angle)

        self.advancing_contact_angle = QLineEdit(str(film_bc.get('advancingContactAngle', 90.0)))
        self.advancing_contact_angle.setObjectName('advancing_contact_angle')
        layout.addRow(self.tr("Advancing Contact Angle [deg]:"), self.advancing_contact_angle)

        self.receding_contact_angle = QLineEdit(str(film_bc.get('recedingContactAngle', 90.0)))
        self.receding_contact_angle.setObjectName('receding_contact_angle')
        layout.addRow(self.tr("Receding Contact Angle [deg]:"), self.receding_contact_angle)

        self.g_theta = QLineEdit(str(film_bc.get('gTheta', 0.0)))
        self.g_theta.setObjectName('g_theta')
        layout.addRow(self.tr("gTheta:"), self.g_theta)

        uv = film_bc.get('UValue', {'x': 0.0, 'y': 0.0, 'z': 0.0})
        uv_w = QWidget()
        uv_l = QHBoxLayout(uv_w); uv_l.setContentsMargins(0, 0, 0, 0)
        self.uv_x = QLineEdit(str(uv.get('x', 0.0)))
        self.uv_x.setObjectName('uv_x')
        self.uv_y = QLineEdit(str(uv.get('y', 0.0)))
        self.uv_y.setObjectName('uv_y')
        self.uv_z = QLineEdit(str(uv.get('z', 0.0)))
        self.uv_z.setObjectName('uv_z')
        for lbl, w in (("X:", self.uv_x), ("Y:", self.uv_y), ("Z:", self.uv_z)):
            uv_l.addWidget(QLabel(lbl)); uv_l.addWidget(w)
        layout.addRow(self.tr("U fixed value [m/s]:"), uv_w)

        self.t_value = QLineEdit(str(film_bc.get('TValue', 300.0)))
        self.t_value.setObjectName('t_value')
        self.t_value.setEnabled(has_t)
        layout.addRow(self.tr("T fixed value [K]:"), self.t_value)

        sv = film_bc.get('surfaceVelocity', {'x': 0.0, 'y': 0.0, 'z': 0.0})
        sv_w = QWidget()
        sv_l = QHBoxLayout(sv_w); sv_l.setContentsMargins(0, 0, 0, 0)
        self.sv_x = QLineEdit(str(sv.get('x', 0.0)))
        self.sv_x.setObjectName('sv_x')
        self.sv_y = QLineEdit(str(sv.get('y', 0.0)))
        self.sv_y.setObjectName('sv_y')
        self.sv_z = QLineEdit(str(sv.get('z', 0.0)))
        self.sv_z.setObjectName('sv_z')
        for lbl, w in (("X:", self.sv_x), ("Y:", self.sv_y), ("Z:", self.sv_z)):
            sv_l.addWidget(QLabel(lbl)); sv_l.addWidget(w)
        layout.addRow(self.tr("Surface Velocity [m/s]:"), sv_w)

        # ── Project-aware neighbor pickers ──
        layout.addRow(_sep_label(self.tr("Mapped Neighbor (for mappedPressure / coupledTemperature):")))

        self.neighbor_region = QComboBox()
        self.neighbor_region.setObjectName('neighbor_region')
        self.neighbor_region.setEditable(True)
        try:
            for r in coredb.CoreDB().getRegions():
                self.neighbor_region.addItem(r)
        except Exception:
            logger.debug(
                'Could not populate surface-film neighbor regions',
                exc_info=True,
            )
        nr = str(film_bc.get('neighborRegion', ''))
        idx = self.neighbor_region.findText(nr)
        if idx >= 0:
            self.neighbor_region.setCurrentIndex(idx)
        else:
            self.neighbor_region.setCurrentText(nr)
        self.neighbor_region.currentTextChanged.connect(self._repopulate_neighbor_patches)
        layout.addRow(self.tr("Neighbor Region:"), self.neighbor_region)

        self.neighbor_patch = QComboBox()
        self.neighbor_patch.setObjectName('neighbor_patch')
        self.neighbor_patch.setEditable(True)
        layout.addRow(self.tr("Neighbor Patch:"), self.neighbor_patch)
        self._repopulate_neighbor_patches(nr)
        np_ = str(film_bc.get('neighborPatch', ''))
        idx = self.neighbor_patch.findText(np_)
        if idx >= 0:
            self.neighbor_patch.setCurrentIndex(idx)
        else:
            self.neighbor_patch.setCurrentText(np_)

        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addRow(self.button_box)

    def _repopulate_neighbor_patches(self, region_text: str):
        self.neighbor_patch.clear()
        try:
            db = coredb.CoreDB()
            for _, bcname, _ in db.getBoundaryConditions(region_text):
                self.neighbor_patch.addItem(bcname)
        except Exception:
            logger.debug(
                'Could not populate neighbor patches for region %r',
                region_text,
                exc_info=True,
            )

    def get_data(self) -> dict:
        return {
            'deltaValue': float(self.delta_value.text() or 1e-4),
            'deltaFluctuationScale': float(self.delta_fluctuation_scale.text() or 0.05),
            'deltaAlpha': float(self.delta_alpha.text() or 0.1),
            'contactAngleModel': self.contact_angle_model.currentText(),
            'contactAngle': float(self.contact_angle.text() or 90.0),
            'advancingContactAngle': float(self.advancing_contact_angle.text() or 90.0),
            'recedingContactAngle': float(self.receding_contact_angle.text() or 90.0),
            'gTheta': float(self.g_theta.text() or 0.0),
            'UValue': {
                'x': float(self.uv_x.text() or 0.0),
                'y': float(self.uv_y.text() or 0.0),
                'z': float(self.uv_z.text() or 0.0),
            },
            'TValue': float(self.t_value.text() or 300.0),
            'surfaceVelocity': {
                'x': float(self.sv_x.text() or 0.0),
                'y': float(self.sv_y.text() or 0.0),
                'z': float(self.sv_z.text() or 0.0),
            },
            'neighborRegion': self.neighbor_region.currentText(),
            'neighborPatch': self.neighbor_patch.currentText(),
        }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _sep_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet(f'color:{status_colors.muted()}; padding-top:6px;')
    return lbl


def _status_label(text: str = '', color: str | None = None) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setStyleSheet(f'color:{color or status_colors.muted()};')
    return lbl


# ── Main dialog ───────────────────────────────────────────────────────────────

class FilmDialog(ResizableDialog):
    """Fluent-style Surface Film settings dialog — all six exposure phases."""

    LAYOUT_VERSION = 2

    def preferredSize(self):
        return QSize(1040, 720)

    def contentSafeMinimumSize(self):
        return QSize(860, 620)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Surface Film Settings"))
        self.resize(860, 680)
        self._initUI()
        self._load()
        self._updateTabStates()

    # ── UI construction ───────────────────────────────────────────────────────

    def _initUI(self):
        main = QHBoxLayout(self)
        main.setSpacing(8)

        # ── Left panel ──────────────────────────────────────────
        left = self._buildLeftPanel()
        main.addWidget(left)

        # ── Right panel: tabs + button box ──────────────────────
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)

        self.tabs = QTabWidget()
        self.tabs.setObjectName('tabs')
        self.tabs.addTab(self._createModelRegionTab(),    self.tr("Model & Region"))
        self.tabs.addTab(self._createFieldsMaterialTab(), self.tr("Fields & Material"))
        self.tabs.addTab(self._createInteractionsTab(),   self.tr("Interactions"))
        self.tabs.addTab(self._createNumericsTab(),       self.tr("Numerics"))
        self.tabs.addTab(self._createBoundariesTab(),     self.tr("Boundaries"))

        self._diagnosticsPanel = ModelDiagnosticsPanel(self)
        self.tabs.addTab(self._diagnosticsPanel, self.tr("Diagnostics"))
        self.tabs.tabBar().setUsesScrollButtons(False)
        self.tabs.tabBar().setExpanding(False)
        for scroll in self.tabs.findChildren(QScrollArea):
            scroll.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        configure_responsive_tabs(
            self.tabs,
            [self.tr('M'), self.tr('Fld.'), self.tr('Int.'),
             self.tr('Num.'), self.tr('BC'), self.tr('D')],
        )

        # Diagnostics preview target
        self.preview_combo = self._diagnosticsPanel.target_combo
        for lbl, key in [
            ("constant/physicalProperties",       "physicalProperties"),
            ("constant/momentumTransport",         "momentumTransport"),
            ("constant/fvModels",                  "fvModels"),
            ("system/extrudeToRegionMeshDict",     "extrudeToRegionMeshDict"),
        ]:
            self.preview_combo.addItem(self.tr(lbl), key)
        self.preview_combo.currentTextChanged.connect(self._refreshPreview)
        self.preview_text = self._diagnosticsPanel.preview_text
        self.tabs.currentChanged.connect(self._tabChanged)

        rl.addWidget(self.tabs)

        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.button_box.accepted.connect(self._accept)
        self.button_box.rejected.connect(self.reject)
        rl.addWidget(self.button_box)

        main.addWidget(right, 1)

    # ── Left panel (Phase 1: mode cards + solver summary) ────────────────────

    def _buildLeftPanel(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(260)
        panel.setMaximumWidth(300)
        panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        title = QLabel(self.tr("Surface Film"))
        f = QFont()
        f.setBold(True)
        title.setFont(f)
        title.setStyleSheet(f'color:{status_colors.primary()};')
        layout.addWidget(title)

        layout.addWidget(_sep_label(self.tr("Configuration Mode:")))

        self._mode_group = QButtonGroup(self)
        self._mode_cards = []
        self._mode_description_labels = []
        for i, (key, label, desc, *_) in enumerate(_MODE_DEFS):
            card = self._buildModeCard(i, label, desc)
            layout.addWidget(card)

        layout.addSpacing(8)

        # Solver & Files summary
        self._summary_group = QGroupBox(self.tr("Solver & Files"))
        sg = QVBoxLayout(self._summary_group)
        sg.setSpacing(2)
        self._solver_exec_label = QLabel("Off")
        self._solver_exec_label.setWordWrap(True)
        bold = QFont(); bold.setBold(True)
        self._solver_exec_label.setFont(bold)
        self._solver_exec_label.setStyleSheet(f'color:{status_colors.success()};')
        sg.addWidget(self._solver_exec_label)
        self._solver_files_label = QLabel("")
        self._solver_files_label.setWordWrap(True)
        self._solver_files_label.setStyleSheet(
            f'color:{status_colors.muted()}; font-family:Consolas,monospace;'
        )
        sg.addWidget(self._solver_files_label)
        layout.addWidget(self._summary_group)

        layout.addStretch()

        # Hidden backward-compat widgets — still functional, just not visible
        self.enable_checkbox = QCheckBox()
        self.enable_checkbox.setObjectName('enable_checkbox')
        self.enable_checkbox.setVisible(False)
        self.enable_checkbox.toggled.connect(self._on_enable_toggled)
        layout.addWidget(self.enable_checkbox)

        self.module_combo = QComboBox()
        self.module_combo.setObjectName('module_combo')
        self.module_combo.addItem(self.tr("Isothermal Film"), "isothermalFilm")
        self.module_combo.addItem(self.tr("Thermal Film"),    "film")
        self.module_combo.setVisible(False)
        self.module_combo.currentIndexChanged.connect(self._on_module_changed)
        layout.addWidget(self.module_combo)

        self.coupling_combo = QComboBox()
        self.coupling_combo.setObjectName('coupling_combo')
        self.coupling_combo.addItem(self.tr("Standalone"), "standalone")
        self.coupling_combo.addItem(self.tr("Coupled"),    "coupled")
        self.coupling_combo.setVisible(False)
        self.coupling_combo.currentIndexChanged.connect(self._on_coupling_changed)
        layout.addWidget(self.coupling_combo)

        return panel

    def _buildModeCard(self, index: int, label: str, desc: str) -> QFrame:
        card = QFrame()
        card.setFrameShape(QFrame.Shape.StyledPanel)
        card.setStyleSheet(
            f'QFrame {{ border:1px solid {status_colors.token("border")}; border-radius:4px; '
            f'background:{status_colors.token("bg.base")}; }}'
        )
        card.setCursor(Qt.CursorShape.PointingHandCursor)

        cl = QHBoxLayout(card)
        cl.setContentsMargins(6, 4, 6, 4)
        cl.setSpacing(6)

        radio = QRadioButton()
        radio.setObjectName(f'modeCardRadio_{index}')
        self._mode_group.addButton(radio, index)
        cl.addWidget(radio)

        text_col = QVBoxLayout()
        text_col.setSpacing(0)
        lbl = QLabel(label.replace('\n', ' '))
        lbl_font = lbl.font(); lbl_font.setBold(True)
        lbl.setFont(lbl_font)
        text_col.addWidget(lbl)
        desc_lbl = QLabel(desc)
        desc_lbl.setStyleSheet(f'color:{status_colors.muted()};')
        desc_lbl.setWordWrap(True)
        self._mode_description_labels.append(desc_lbl)
        text_col.addWidget(desc_lbl)
        cl.addLayout(text_col, 1)

        self._mode_cards.append((card, radio))
        radio.toggled.connect(lambda checked, i=index: self._onModeCardToggled(i, checked))
        card.mousePressEvent = lambda e, i=index: self._mode_group.button(i).setChecked(True)
        return card

    # ── Tab: Model & Region ───────────────────────────────────────────────────

    def _createModelRegionTab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        w = QWidget()
        w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scroll.setWidget(w)
        layout = QVBoxLayout(w)

        # Model Setup
        model_group = QGroupBox(self.tr("Model Setup"))
        ml = QFormLayout(model_group)
        configure_form_layout(ml, wrap=True)

        self.film_region_name = QLineEdit("film")
        self.film_region_name.setObjectName('film_region_name')
        self.film_region_name.setPlaceholderText("e.g. film")
        self.film_region_name.textChanged.connect(self._updateSolverSummary)
        ml.addRow(self.tr("Film Region Name:"), self.film_region_name)

        # Primary region: project-aware picker
        self.primary_region_name = QComboBox()
        self.primary_region_name.setObjectName('primary_region_name')
        self.primary_region_name.setEditable(True)
        self.primary_region_name.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        ml.addRow(self.tr("Primary Region:"), self.primary_region_name)

        self.solver_preview_label = QLabel()
        self.solver_preview_label.setStyleSheet(
            f"font-weight:bold; color:{status_colors.success()};"
        )
        ml.addRow(self.tr("Solver Preview:"), self.solver_preview_label)
        layout.addWidget(model_group)

        # Momentum Transport (Phase 5: promoted out of Advanced)
        mt_group = QGroupBox(self.tr("Momentum Transport"))
        mt_l = QFormLayout(mt_group)
        configure_form_layout(mt_l, wrap=True)
        self.film_sim_type_combo = QComboBox()
        self.film_sim_type_combo.setObjectName('film_sim_type_combo')
        for v in ('laminar', 'RAS'):
            self.film_sim_type_combo.addItem(v, v)
        self.film_sim_type_combo.setToolTip(
            self.tr('OpenFOAM: <film>/momentumTransport → simulationType')
        )
        mt_l.addRow(self.tr("Simulation Type:"), self.film_sim_type_combo)
        v13_note = QLabel(self.tr("Note: laminar → Stokes mapping applied by v13 writer."))
        v13_note.setStyleSheet(f'color:{status_colors.muted()};')
        mt_l.addRow(v13_note)
        layout.addWidget(mt_group)

        # Region Configuration
        region_group = QGroupBox(self.tr("Region Configuration"))
        rl = QFormLayout(region_group)
        configure_form_layout(rl, wrap=True)

        self.mesh_mode_combo = QComboBox()
        self.mesh_mode_combo.setObjectName('mesh_mode_combo')
        self.mesh_mode_combo.addItem(self.tr("Existing mesh"),              "existing")
        self.mesh_mode_combo.addItem(self.tr("Generate from wall patches"), "generate")
        self.mesh_mode_combo.currentIndexChanged.connect(self._on_mesh_mode_changed)
        rl.addRow(self.tr("Mesh Mode:"), self.mesh_mode_combo)

        # Source patches — QLineEdit + Browse button
        src_w = self._buildPatchLineWithBrowse('source_patches',
                                               self.tr("Browse source patches…"))
        rl.addRow(self.tr("Source Patches:"), src_w)

        fw_w = self._buildPatchLineWithBrowse('film_wall_patches',
                                              self.tr("Browse film wall patches…"))
        rl.addRow(self.tr("Film Wall Patches:"), fw_w)

        fs_w = self._buildPatchLineWithBrowse('film_surface_patches',
                                              self.tr("Browse film surface patches…"))
        rl.addRow(self.tr("Film Surface Patches:"), fs_w)

        # Extrude panel (visible in "generate" mode)
        self.extrude_panel = QGroupBox(self.tr("Extrude to Region Mesh"))
        ep_l = QFormLayout(self.extrude_panel)
        configure_form_layout(ep_l, wrap=True)
        self.extrude_layers = QLineEdit("1")
        self.extrude_layers.setObjectName('extrude_layers')
        ep_l.addRow(self.tr("Layers (nLayers):"), self.extrude_layers)
        self.extrude_thickness = QLineEdit("1e-4")
        self.extrude_thickness.setObjectName('extrude_thickness')
        ep_l.addRow(self.tr("Thickness [m]:"), self.extrude_thickness)
        self.run_extrude_btn = QPushButton(self.tr("Run Extrude Mesh"))
        self.run_extrude_btn.setObjectName('run_extrude_btn')
        self.run_extrude_btn.clicked.connect(self._run_extrude_mesh)
        ep_l.addWidget(self.run_extrude_btn)
        rl.addRow(self.extrude_panel)
        self.extrude_panel.setVisible(False)
        layout.addWidget(region_group)

        # Advanced (collapsed) — extrudeModel, filmPatch, rawOverrides
        from foamflow.view.widgets.collapsible_group import CollapsibleGroup as _CG
        self._advancedGroup = _CG(
            self.tr('Advanced Film Options'), 'filmAdvancedOptions', self)
        _advBody = QWidget()
        _advForm = QFormLayout(_advBody)

        self.extrude_model_combo = QComboBox()
        self.extrude_model_combo.setObjectName('extrude_model_combo')
        for v in ('linearNormal', 'linearDirection', 'linearRadial', 'wedge'):
            self.extrude_model_combo.addItem(v, v)
        _advForm.addRow(self.tr('Extrude Model:'), self.extrude_model_combo)

        self.film_ttm_edit = QLineEdit('none')
        self.film_ttm_edit.setObjectName('film_ttm_edit')
        self.film_ttm_edit.setToolTip(
            self.tr('Thermophysical transport model (thermal films only).')
        )
        _advForm.addRow(self.tr('Thermo Transport Model:'), self.film_ttm_edit)

        self.film_patch_edit = QLineEdit()
        self.film_patch_edit.setObjectName('film_patch_edit')
        _advForm.addRow(self.tr('Film Patch (isothermal):'), self.film_patch_edit)

        self.film_raw_overrides_edit = QLineEdit()
        self.film_raw_overrides_edit.setObjectName('film_raw_overrides_edit')
        self.film_raw_overrides_edit.setToolTip(
            self.tr('Expert raw dict overrides merged into film dicts. '
                    'Use only when no guided control exists for the needed key.')
        )
        raw_lbl = QLabel(self.tr('Raw Overrides (expert):'))
        raw_lbl.setStyleSheet(f'color:{status_colors.warning()};')
        _advForm.addRow(raw_lbl, self.film_raw_overrides_edit)

        self._advancedGroup.setBodyWidget(_advBody)
        layout.addWidget(self._advancedGroup)

        layout.addStretch()
        return scroll

    def _buildPatchLineWithBrowse(self, attr: str, btn_label: str) -> QWidget:
        w = QWidget()
        hl = QHBoxLayout(w)
        hl.setContentsMargins(0, 0, 0, 0)
        line = QLineEdit()
        line.setObjectName('buildPatchLineWithBrowseLine')
        setattr(self, attr, line)
        hl.addWidget(line, 1)
        btn = QPushButton("…")
        btn.setObjectName('buildPatchLineWithBrowseBtn')
        btn.setFixedWidth(28)
        btn.setToolTip(btn_label)
        btn.clicked.connect(lambda _, a=attr: self._browsePatch(a))
        hl.addWidget(btn)
        return w

    def _browsePatch(self, attr: str):
        current = getattr(self, attr).text()
        dlg = _PatchPickerDialog(self.tr("Select Patches"), current, self)
        if dlg.exec() == QDialog.Accepted:
            getattr(self, attr).setText(dlg.selected_patches())

    # ── Tab: Fields & Material ────────────────────────────────────────────────

    def _createFieldsMaterialTab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        w = QWidget()
        w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scroll.setWidget(w)
        layout = QVBoxLayout(w)

        # Required fields card
        fields_group = QGroupBox(self.tr("Initial Fields"))
        fl = QFormLayout(fields_group)

        self.field_delta = QLineEdit("1e-4")
        self.field_delta.setObjectName('field_delta')
        self.field_delta.setPlaceholderText("> 0")
        fl.addRow(self.tr("Thickness delta [m]:"), self.field_delta)

        u_w = QWidget()
        u_l = QHBoxLayout(u_w); u_l.setContentsMargins(0, 0, 0, 0)
        self.field_u_x = QLineEdit("0"); self.field_u_y = QLineEdit("0"); self.field_u_z = QLineEdit("0")
        self.field_u_x.setObjectName('field_u_x')
        self.field_u_y.setObjectName('field_u_y')
        self.field_u_z.setObjectName('field_u_z')
        for lbl, e in (("X:", self.field_u_x), ("Y:", self.field_u_y), ("Z:", self.field_u_z)):
            u_l.addWidget(QLabel(lbl)); u_l.addWidget(e)
        fl.addRow(self.tr("Velocity U [m/s]:"), u_w)

        self.field_p = QLineEdit("0.0")
        self.field_p.setObjectName('field_p')
        fl.addRow(self.tr("Pressure p [Pa]:"), self.field_p)

        self.advanced_fields_check = QCheckBox(self.tr("Show alpha (volume fraction)"))
        self.advanced_fields_check.setObjectName('advanced_fields_check')
        self.advanced_fields_check.toggled.connect(self._on_advanced_fields_toggled)
        fl.addRow(self.advanced_fields_check)

        self.field_alpha_label = QLabel(self.tr("Volume Fraction alpha:"))
        self.field_alpha = QLineEdit("1.0")
        self.field_alpha.setObjectName('field_alpha')
        fl.addRow(self.field_alpha_label, self.field_alpha)
        layout.addWidget(fields_group)

        # Thermal Film card (Phase 5: dependency panel)
        self.thermal_card = QGroupBox(self.tr("Thermal Film"))
        tc_l = QFormLayout(self.thermal_card)

        self._energy_dep_label = _status_label()
        tc_l.addRow(self.tr("Energy Model:"), self._energy_dep_label)

        self.field_t_label = QLabel(self.tr("Temperature T [K]:"))
        self.field_t = QLineEdit("300")
        self.field_t.setObjectName('field_t')
        tc_l.addRow(self.field_t_label, self.field_t)
        layout.addWidget(self.thermal_card)

        # Material Properties (Phase 2)
        mat_group = QGroupBox(self.tr("Material Properties"))
        mat_l = QFormLayout(mat_group)

        self.material_combo = QComboBox()
        self.material_combo.setObjectName('material_combo')
        self.material_combo.addItem(self.tr("Manual Settings"), "")
        liquids = [m for m in MaterialDB.getMaterials() if m[3] == 'liquid']
        for mid, name, _, _ in liquids:
            self.material_combo.addItem(name, mid)
        self.material_combo.currentIndexChanged.connect(self._on_material_changed)
        mat_l.addRow(self.tr("Preset Material:"), self.material_combo)

        self.mat_density = QLineEdit("1000")
        self.mat_density.setObjectName('mat_density')
        mat_l.addRow(self.tr("Density [kg/m³]:"), self.mat_density)

        self.viscosity_unit_combo = QComboBox()
        self.viscosity_unit_combo.setObjectName('viscosity_unit_combo')
        self.viscosity_unit_combo.addItem(self.tr("Dynamic (mu) [Pa·s]"), "dynamic")
        self.viscosity_unit_combo.addItem(self.tr("Kinematic (nu) [m²/s]"), "kinematic")
        self.viscosity_unit_combo.currentIndexChanged.connect(self._on_visc_unit_changed)
        mat_l.addRow(self.tr("Viscosity Unit:"), self.viscosity_unit_combo)

        self.mat_viscosity = QLineEdit("1e-6")
        self.mat_viscosity.setObjectName('mat_viscosity')
        mat_l.addRow(self.tr("Viscosity value:"), self.mat_viscosity)

        # OpenFOAM value preview (Phase 2)
        self._visc_preview_label = _status_label(
            self.tr("→ OF value: 1e-6 m²/s (kinematic nu)"),
            status_colors.accent()
        )
        mat_l.addRow(self._visc_preview_label)
        self.mat_viscosity.textChanged.connect(self._updateViscPreview)
        self.viscosity_unit_combo.currentIndexChanged.connect(self._updateViscPreview)
        self.mat_density.textChanged.connect(self._updateViscPreview)

        self.mat_surface_tension = QLineEdit("0.07")
        self.mat_surface_tension.setObjectName('mat_surface_tension')
        mat_l.addRow(self.tr("Surface Tension [N/m]:"), self.mat_surface_tension)
        layout.addWidget(mat_group)

        # Advanced Thermo (collapsed)
        from foamflow.view.widgets.collapsible_group import CollapsibleGroup as _CG
        self._thermoGroup = _CG(
            self.tr("Thermodynamic & Species (Advanced)"), 'filmThermoAdvanced', self)
        thermo_body = QWidget()
        thermo_form = QFormLayout(thermo_body)

        self.thermo_type_combo = QComboBox()
        self.thermo_type_combo.setObjectName('thermo_type_combo')
        self.thermo_type_combo.addItems(
            ["heRhoThermo", "hePsiThermo", "pureMixtureThermo", "multiphaseMixtureThermo"]
        )
        thermo_form.addRow(self.tr("Thermo type:"), self.thermo_type_combo)

        self.thermo_mixture_combo = QComboBox()
        self.thermo_mixture_combo.setObjectName('thermo_mixture_combo')
        self.thermo_mixture_combo.addItems(
            ["pureMixture", "homogeneousMixture", "singleStepReactingMixture", "multicomponentMixture"]
        )
        thermo_form.addRow(self.tr("Mixture:"), self.thermo_mixture_combo)

        self.thermo_properties_combo = QComboBox()
        self.thermo_properties_combo.setObjectName('thermo_properties_combo')
        self.thermo_properties_combo.addItems(
            ["liquid", "liquidMultiphase", "gas", "gasMultiphase"]
        )
        thermo_form.addRow(self.tr("Properties:"), self.thermo_properties_combo)

        self.thermo_energy_combo = QComboBox()
        self.thermo_energy_combo.setObjectName('thermo_energy_combo')
        self.thermo_energy_combo.addItems(
            ["sensibleInternalEnergy", "sensibleEnthalpy",
             "absoluteInternalEnergy", "absoluteEnthalpy"]
        )
        thermo_form.addRow(self.tr("Energy:"), self.thermo_energy_combo)

        self.delta_wet_edit = QLineEdit("1e-8")
        self.delta_wet_edit.setObjectName('delta_wet_edit')
        thermo_form.addRow(self.tr("deltaWet [m]:"), self.delta_wet_edit)

        self.species_edit = QLineEdit("H2O")
        self.species_edit.setObjectName('species_edit')
        thermo_form.addRow(self.tr("Species:"), self.species_edit)

        self._thermoGroup.setBodyWidget(thermo_body)
        layout.addWidget(self._thermoGroup)

        layout.addStretch()
        return scroll

    # ── Tab: Interactions (Phase 4) ───────────────────────────────────────────

    def _createInteractionsTab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        w = QWidget()
        w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scroll.setWidget(w)
        layout = QVBoxLayout(w)

        layout.addWidget(_sep_label(
            self.tr("Interaction controls are gated on active DPM / VoF models. "
                    "Set up those models before enabling transfer here.")
        ))

        # Film → Cloud card
        cloud_card = QGroupBox(self.tr("Film → Cloud (filmCloudTransfer)"))
        cl_l = QFormLayout(cloud_card)

        self._cloud_dep_label = _status_label()
        cl_l.addRow(self.tr("DPM Status:"), self._cloud_dep_label)

        self.cloud_transfer_check = QCheckBox(self.tr("Enable filmCloudTransfer"))
        self.cloud_transfer_check.setObjectName('cloud_transfer_check')
        cl_l.addRow(self.cloud_transfer_check)

        self.cloud_region_combo = QComboBox()
        self.cloud_region_combo.setObjectName('cloud_region_combo')
        self.cloud_region_combo.setEditable(True)
        cl_l.addRow(self.tr("Target Cloud Region:"), self.cloud_region_combo)

        self.ejection_combo = QComboBox()
        self.ejection_combo.setObjectName('ejection_combo')
        self.ejection_combo.addItems(["none", "BrunDripping"])
        cl_l.addRow(self.tr("Ejection Model:"), self.ejection_combo)

        self.inter_delta_stable = QLineEdit("0.0")
        self.inter_delta_stable.setObjectName('inter_delta_stable')
        cl_l.addRow(self.tr("deltaStable [m]:"), self.inter_delta_stable)

        self.inter_dcoeff = QLineEdit("0.0")
        self.inter_dcoeff.setObjectName('inter_dcoeff')
        cl_l.addRow(self.tr("dCoeff [m]:"), self.inter_dcoeff)
        layout.addWidget(cloud_card)

        # Film → VoF card
        vof_card = QGroupBox(self.tr("Film → VoF (filmVoFTransfer)"))
        vl = QFormLayout(vof_card)

        self._vof_dep_label = _status_label()
        vl.addRow(self.tr("VoF Status:"), self._vof_dep_label)

        self.vof_transfer_check = QCheckBox(self.tr("Enable filmVoFTransfer"))
        self.vof_transfer_check.setObjectName('vof_transfer_check')
        vl.addRow(self.vof_transfer_check)

        self.vof_region_combo = QComboBox()
        self.vof_region_combo.setObjectName('vof_region_combo')
        self.vof_region_combo.setEditable(True)
        vl.addRow(self.tr("Target VoF Region:"), self.vof_region_combo)

        self.vof_phase_combo = QComboBox()
        self.vof_phase_combo.setObjectName('vof_phase_combo')
        self.vof_phase_combo.setEditable(True)
        self.vof_phase_combo.addItems(["liquid", "water", "oil"])
        vl.addRow(self.tr("Target Phase:"), self.vof_phase_combo)

        self.vof_delta_factor = QLineEdit("0.0")
        self.vof_delta_factor.setObjectName('vof_delta_factor')
        vl.addRow(self.tr("deltaFactorToVoF:"), self.vof_delta_factor)

        self.vof_alpha_to_vof = QLineEdit("0.0")
        self.vof_alpha_to_vof.setObjectName('vof_alpha_to_vof')
        vl.addRow(self.tr("alphaToVoF:"), self.vof_alpha_to_vof)

        self.vof_transfer_rate_coeff = QLineEdit("0.0")
        self.vof_transfer_rate_coeff.setObjectName('vof_transfer_rate_coeff')
        vl.addRow(self.tr("transferRateCoeff:"), self.vof_transfer_rate_coeff)
        layout.addWidget(vof_card)

        layout.addStretch()
        return scroll

    # ── Tab: Numerics (Phase 5) ───────────────────────────────────────────────

    def _createNumericsTab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        w = QWidget()
        w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scroll.setWidget(w)
        layout = QVBoxLayout(w)

        # Preset selector
        preset_group = QGroupBox(self.tr("Numerics Preset"))
        pg = QHBoxLayout(preset_group)
        self._preset_combo = QComboBox()
        self._preset_combo.setObjectName('preset_combo')
        for key, label in _service.PRESET_LABELS:
            self._preset_combo.addItem(self.tr(label), key)
        pg.addWidget(self._preset_combo, 1)
        apply_btn = QPushButton(self.tr("Apply Preset"))
        apply_btn.setObjectName('createNumericsTabApply_btn')
        apply_btn.clicked.connect(self._applyNumericsPreset)
        pg.addWidget(apply_btn)
        layout.addWidget(preset_group)

        # Key controls
        key_group = QGroupBox(self.tr("Time Controls & PIMPLE"))
        kl = QFormLayout(key_group)
        self.num_max_co = QLineEdit("1.0")
        self.num_max_co.setObjectName('num_max_co')
        kl.addRow(self.tr("maxCo:"), self.num_max_co)
        self.num_max_deltat = QLineEdit("1.0")
        self.num_max_deltat.setObjectName('num_max_deltat')
        kl.addRow(self.tr("maxDeltaT:"), self.num_max_deltat)
        self.num_outer_correctors = QLineEdit("1")
        self.num_outer_correctors.setObjectName('num_outer_correctors')
        kl.addRow(self.tr("nOuterCorrectors:"), self.num_outer_correctors)
        self.num_correctors = QLineEdit("1")
        self.num_correctors.setObjectName('num_correctors')
        kl.addRow(self.tr("nCorrectors:"), self.num_correctors)
        self.num_non_ortho = QLineEdit("0")
        self.num_non_ortho.setObjectName('num_non_ortho')
        kl.addRow(self.tr("nNonOrthogonalCorrectors:"), self.num_non_ortho)
        layout.addWidget(key_group)

        # Advanced schemes/solvers table (collapsed)
        from foamflow.view.widgets.collapsible_group import CollapsibleGroup as _CG
        self._schemesGroup = _CG(
            self.tr("Advanced Schemes & Solvers"), 'filmAdvancedNumerics', self)
        schemes_body = QWidget()
        schemes_layout = QVBoxLayout(schemes_body)
        self.numerics_table = QTableWidget()
        self.numerics_table.setColumnCount(6)
        self.numerics_table.setHorizontalHeaderLabels([
            self.tr("Variable"), self.tr("Divergence Scheme"), self.tr("Solver"),
            self.tr("Tolerance"), self.tr("Rel. Tolerance"), self.tr("Relaxation")
        ])
        self.numerics_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.numerics_table.setMinimumHeight(180)
        schemes_layout.addWidget(self.numerics_table)
        self._schemesGroup.setBodyWidget(schemes_body)
        layout.addWidget(self._schemesGroup)

        layout.addStretch()
        return scroll

    # ── Tab: Boundaries (Phase 3) ─────────────────────────────────────────────

    def _createBoundariesTab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)

        # BC impact panel
        from foamflow.view.setup.dynamic_mesh.bc_impact_panel import BcImpactPanel
        self._bc_impact_panel = BcImpactPanel(self)
        layout.addWidget(self._bc_impact_panel)

        self.boundaries_table = QTableWidget()
        self.boundaries_table.setColumnCount(6)
        self.boundaries_table.setHorizontalHeaderLabels([
            self.tr("Boundary Name"), self.tr("delta BC"), self.tr("U BC"),
            self.tr("p BC"), self.tr("T BC"), self.tr("Actions")
        ])
        self.boundaries_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.boundaries_table, 1)
        return w

    # ── Mode card logic (Phase 1) ─────────────────────────────────────────────

    def _onModeCardToggled(self, index: int, checked: bool):
        if not checked:
            return
        _, _, _, enabled, module, coupling, mesh_mode = _MODE_DEFS[index]

        # Update hidden compat widgets (triggers their signal chains)
        self._blockSignals(True)
        self.enable_checkbox.setChecked(enabled)
        idx = self.module_combo.findData(module)
        self.module_combo.setCurrentIndex(max(0, idx))
        idx = self.coupling_combo.findData(coupling)
        self.coupling_combo.setCurrentIndex(max(0, idx))
        idx = self.mesh_mode_combo.findData(mesh_mode)
        self.mesh_mode_combo.setCurrentIndex(max(0, idx))
        self._blockSignals(False)

        # Manually trigger the downstream updates
        self._on_enable_toggled(enabled)
        self._on_module_changed(self.module_combo.currentIndex())
        self._on_coupling_changed(self.coupling_combo.currentIndex())
        self._updateSolverSummary()

    def _blockSignals(self, block: bool):
        for w in (self.enable_checkbox, self.module_combo,
                  self.coupling_combo):
            w.blockSignals(block)

    def _selectModeCardFromState(self):
        """Visually select the mode card matching current hidden widget state."""
        enabled = self.enable_checkbox.isChecked()
        module   = self.module_combo.currentData()
        coupling = self.coupling_combo.currentData()
        mesh     = self.mesh_mode_combo.currentData() if hasattr(self, 'mesh_mode_combo') else 'existing'

        if not enabled:
            idx = 0
        elif mesh == 'generate':
            idx = 4
        elif module == 'film':
            idx = 3
        elif coupling == 'coupled':
            idx = 2
        else:
            idx = 1

        btn = self._mode_group.button(idx)
        if btn and not btn.isChecked():
            btn.blockSignals(True)
            btn.setChecked(True)
            btn.blockSignals(False)
            self._highlightCard(idx)

    def _highlightCard(self, selected: int):
        for i, (card, _) in enumerate(self._mode_cards):
            active = (i == selected)
            card.setStyleSheet(
                f'QFrame {{ border:1px solid '
                f'{status_colors.primary() if active else status_colors.token("border")}; '
                f'border-radius:4px; '
                f'background:{status_colors.token("bg.elevated") if active else status_colors.token("bg.base")}; }}'
            )

    # ── Solver & Files summary ────────────────────────────────────────────────

    def _updateSolverSummary(self):
        enabled  = self.enable_checkbox.isChecked()
        module   = self.module_combo.currentData() or 'isothermalFilm'
        coupling = self.coupling_combo.currentData() or 'standalone'
        mesh     = self.mesh_mode_combo.currentData() if hasattr(self, 'mesh_mode_combo') else 'existing'
        region   = self.film_region_name.text() if hasattr(self, 'film_region_name') else '<film>'

        if not enabled:
            self._solver_exec_label.setText(self.tr("Surface Film: Off"))
            self._solver_files_label.setText("")
            return

        if coupling == 'coupled':
            exec_str = "foamMultiRun"
        else:
            exec_str = f"foamRun -solver {module}"

        files = _service.generated_files(module, coupling, mesh, region or '<film>')
        self._solver_exec_label.setText(exec_str)
        self._solver_files_label.setText('\n'.join(files))

    # ── Dependency status ─────────────────────────────────────────────────────

    def _isDpmActive(self) -> bool:
        try:
            db = coredb.CoreDB()
            if db.getValue('/models/lagrangianModels/enabled') == 'true':
                return True
        except Exception:
            logger.debug(
                'Could not read the v13 Lagrangian enabled flag',
                exc_info=True,
            )
        try:
            if coredb.CoreDB().getValue('/models/DPMModels/enabled') == 'true':
                return True
        except Exception:
            logger.debug(
                'Could not read the legacy DPM enabled flag',
                exc_info=True,
            )
        return False

    def _isVofActive(self) -> bool:
        try:
            m = ModelsDB.getMultiphaseModel().value
            return m in ('volumeOfFluid', 'compressibleVoF')
        except Exception:
            return False

    def _isEnergyActive(self) -> bool:
        try:
            return ModelsDB.isEnergyModelOn()
        except Exception:
            return False

    def _updateInteractionGating(self):
        dpm = self._isDpmActive()
        self.cloud_transfer_check.setEnabled(dpm)
        if dpm:
            self._cloud_dep_label.setText(self.tr("✔ DPM/Lagrangian active"))
            self._cloud_dep_label.setStyleSheet(f'color:{status_colors.success()};')
        else:
            self._cloud_dep_label.setText(
                self.tr("⚠ Requires DPM/Lagrangian model — set up DPM first")
            )
            self._cloud_dep_label.setStyleSheet(f'color:{status_colors.warning()};')

        vof = self._isVofActive()
        self.vof_transfer_check.setEnabled(vof)
        if vof:
            self._vof_dep_label.setText(self.tr("✔ VoF model active"))
            self._vof_dep_label.setStyleSheet(f'color:{status_colors.success()};')
        else:
            self._vof_dep_label.setText(
                self.tr("⚠ Requires VoF/compressibleVoF model — set up multiphase first")
            )
            self._vof_dep_label.setStyleSheet(f'color:{status_colors.warning()};')

    def _updateThermalCard(self):
        is_thermal = (self.module_combo.currentData() == 'film')
        self.thermal_card.setVisible(True)
        if is_thermal:
            energy = self._isEnergyActive()
            if energy:
                self._energy_dep_label.setText(self.tr("✔ Energy model enabled"))
                self._energy_dep_label.setStyleSheet(f'color:{status_colors.success()};')
            else:
                self._energy_dep_label.setText(
                    self.tr("⛔ Energy model required — enable it in Models > Energy")
                )
                self._energy_dep_label.setStyleSheet(f'color:{status_colors.danger()};')
        else:
            self._energy_dep_label.setText(
                self.tr("ℹ Thermal card active only for Thermal Coupled mode")
            )
            self._energy_dep_label.setStyleSheet(f'color:{status_colors.muted()};')

    # ── Viscosity preview (Phase 2) ───────────────────────────────────────────

    def _updateViscPreview(self):
        try:
            v = float(self.mat_viscosity.text())
            unit = self.viscosity_unit_combo.currentData()
            if unit == 'dynamic':
                try:
                    rho = float(self.mat_density.text())
                    nu = v / rho
                    preview = f"→ OF nu = {nu:.4g} m²/s (mu/rho)"
                except Exception:
                    preview = f"→ OF mu = {v:.4g} Pa·s (dynamic)"
            else:
                preview = f"→ OF nu = {v:.4g} m²/s (kinematic)"
            self._visc_preview_label.setText(preview)
        except Exception:
            self._visc_preview_label.setText("→ (enter a numeric value)")

    # ── Numerics preset apply (Phase 5) ──────────────────────────────────────

    def _applyNumericsPreset(self):
        key = self._preset_combo.currentData()
        preset = _service.numerics_preset(key)
        self.num_max_co.setText(str(preset.get('maxCo', 1.0)))
        self.num_max_deltat.setText(str(preset.get('maxDeltaT', 1.0)))
        self.num_outer_correctors.setText(str(preset.get('nOuterCorrectors', 1)))
        self.num_correctors.setText(str(preset.get('nCorrectors', 1)))
        self.num_non_ortho.setText(str(preset.get('nNonOrthogonalCorrectors', 0)))
        # Re-load numerics table from preset values baked into solution string
        num = {
            'schemes':  preset.get('schemes', ''),
            'solution': preset.get('solution', ''),
        }
        self._loadNumericsTableFromDict(num)

    # ── Region picker population ──────────────────────────────────────────────

    def _populateRegionPickers(self):
        try:
            regions = coredb.CoreDB().getRegions()
        except Exception:
            regions = []

        # Primary region picker
        current = self.primary_region_name.currentText()
        self.primary_region_name.blockSignals(True)
        self.primary_region_name.clear()
        for r in regions:
            self.primary_region_name.addItem(r)
        if current:
            idx = self.primary_region_name.findText(current)
            if idx >= 0:
                self.primary_region_name.setCurrentIndex(idx)
            else:
                self.primary_region_name.setCurrentText(current)
        self.primary_region_name.blockSignals(False)

        # Interaction region pickers
        for combo in (self.cloud_region_combo, self.vof_region_combo):
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            for r in regions:
                combo.addItem(r)
            if current:
                idx = combo.findText(current)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                else:
                    combo.setCurrentText(current)
            combo.blockSignals(False)

    # ── BC impact refresh (Phase 3) ───────────────────────────────────────────

    def _refreshBcImpact(self):
        module = self.module_combo.currentData() or 'isothermalFilm'
        boundaries = []
        for row_data in getattr(self, '_boundary_rows', []):
            bcid, name, delta_c, u_c, p_c, t_c, film_bc = row_data
            boundaries.append({
                'name': name,
                'delta': delta_c.currentText(),
                'U': u_c.currentText(),
                'p': p_c.currentText(),
                'T': t_c.currentText(),
                'neighborRegion': film_bc.get('neighborRegion', ''),
                'neighborPatch': film_bc.get('neighborPatch', ''),
            })
        fields = {
            'delta': self.field_delta.text(),
            'U': {'x': self.field_u_x.text(), 'y': self.field_u_y.text(), 'z': self.field_u_z.text()},
            'p': self.field_p.text(),
        }
        impact = _service.bc_impact(fields, boundaries, module)
        self._bc_impact_panel.refresh(impact)

    # ── Tab visibility & UI logic ─────────────────────────────────────────────

    def _on_enable_toggled(self, checked: bool):
        self._updateTabStates()
        self._updateSolverPreview()
        self._updateSolverSummary()
        self._selectModeCardFromState()

    def _on_module_changed(self, index: int):
        self._updateTabStates()
        self._updateSolverPreview()
        self._updateSolverSummary()
        self._updateThermalCard()
        self._loadBoundaryTable()
        if hasattr(self, 'numerics_table'):
            self._loadNumericsTable()

    def _on_coupling_changed(self, index: int):
        self._updateSolverPreview()
        self._updateSolverSummary()

    def _on_visc_unit_changed(self, index: int):
        self._updateViscPreview()

    def _on_advanced_fields_toggled(self, checked: bool):
        self.field_alpha_label.setVisible(checked)
        self.field_alpha.setVisible(checked)

    def _on_material_changed(self, index: int):
        mid = self.material_combo.currentData()
        if mid:
            self.mat_density.setText(str(MaterialDB.getDensity([(mid, 1)], 0, 0)))
            self.mat_viscosity.setText(str(MaterialDB.getViscosity([(mid, 1)], 0)))
            self.mat_surface_tension.setText(str(MaterialDB.getSurfaceTension(mid) or "0.07"))
            self.mat_density.setEnabled(False)
            self.mat_viscosity.setEnabled(False)
            self.mat_surface_tension.setEnabled(False)
        else:
            self.mat_density.setEnabled(True)
            self.mat_viscosity.setEnabled(True)
            self.mat_surface_tension.setEnabled(True)
        self._updateViscPreview()

    def _on_mesh_mode_changed(self):
        is_gen = (self.mesh_mode_combo.currentData() == "generate")
        self.extrude_panel.setVisible(is_gen)
        self._updateSolverSummary()

    def _updateTabStates(self):
        enabled = self.enable_checkbox.isChecked()
        for idx in range(1, self.tabs.count()):
            self.tabs.setTabEnabled(idx, enabled)
        # T is always visible (v13 quirk)
        self.field_t_label.setVisible(True)
        self.field_t.setVisible(True)
        self._on_advanced_fields_toggled(self.advanced_fields_check.isChecked())

    def _updateSolverPreview(self):
        enabled = self.enable_checkbox.isChecked()
        if not enabled:
            self.solver_preview_label.setText(self.tr("No thin film solver (Disabled)"))
            return
        module   = self.module_combo.currentData()
        coupling = self.coupling_combo.currentData()
        if coupling == 'coupled' or len(coredb.CoreDB().getRegions()) > 1:
            exec_name = "foamMultiRun"
            sol_module = "film"
        else:
            exec_name = "foamRun"
            sol_module = module
        self.solver_preview_label.setText(f"{exec_name} -solver {sol_module}")

    def _tabChanged(self, index: int):
        tab_text = self.tabs.tabText(index)
        if tab_text == self.tr("Diagnostics"):
            self._run_preflight_audit()
            self._refreshPreview()
        elif tab_text == self.tr("Boundaries"):
            self._refreshBcImpact()
        elif tab_text == self.tr("Interactions"):
            self._updateInteractionGating()
            self._populateRegionPickers()

    # ── Numerics table helpers ────────────────────────────────────────────────

    def _loadNumericsTable(self):
        num = ModelsDB.getFilmNumerics()
        self._loadNumericsTableFromDict(num)

    def _loadNumericsTableFromDict(self, num: dict):
        defaults = {
            'delta': {'scheme': 'Gauss upwind',                   'solver': 'smoothSolver', 'tol': '1e-6', 'reltol': '0',   'relax': '0.7'},
            'U':     {'scheme': 'Gauss linearUpwind grad(U)',      'solver': 'PBiCGStab',    'tol': '1e-6', 'reltol': '0.1', 'relax': '0.7'},
            'p':     {'scheme': 'N/A',                             'solver': 'PCG',           'tol': '1e-6', 'reltol': '0.1', 'relax': '0.3'},
            'T':     {'scheme': 'Gauss linearUpwind grad(T)',      'solver': 'PBiCGStab',    'tol': '1e-6', 'reltol': '0.1', 'relax': '0.7'},
        }

        schemes_str = num.get('schemes', '')
        if schemes_str.strip():
            for entry in schemes_str.split(';'):
                entry = entry.strip()
                if not entry:
                    continue
                parts = entry.split(None, 1)
                if len(parts) == 2:
                    m = re.match(r'div\(phi,(\w+)\)', parts[0])
                    if m and m.group(1) in defaults:
                        defaults[m.group(1)]['scheme'] = parts[1]

        sol_str = num.get('solution', '')
        if sol_str.strip():
            blocks = re.findall(r'(\w+)\s*\{([^}]+)\}', sol_str)
            for var_name, content in blocks:
                if var_name in defaults:
                    for line in content.split(';'):
                        kv = line.strip().split(None, 1)
                        if len(kv) == 2:
                            k, v = kv[0].strip(), kv[1].strip()
                            if k == 'solver':
                                defaults[var_name]['solver'] = v
                            elif k == 'tolerance':
                                defaults[var_name]['tol'] = v
                            elif k == 'relTol':
                                defaults[var_name]['reltol'] = v

        has_t = (self.module_combo.currentData() == 'film')
        self.numerics_table.setRowCount(4)
        self._numerics_rows = []
        for row, var in enumerate(['delta', 'U', 'p', 'T']):
            self.numerics_table.setItem(row, 0, QTableWidgetItem(var))
            data = defaults[var]
            if var == 'p':
                scheme_w = QLabel("N/A")
                scheme_w.setAlignment(Qt.AlignCenter)
                self.numerics_table.setCellWidget(row, 1, scheme_w)
            else:
                scheme_w = QComboBox()
                scheme_w.setObjectName(f'filmNumericsScheme_{var}')
                scheme_w.addItems([
                    "Gauss upwind",
                    f"Gauss linearUpwind grad({var})",
                    "Gauss linear",
                ])
                scheme_w.setCurrentText(data['scheme'])
                self.numerics_table.setCellWidget(row, 1, scheme_w)

            solver_c = QComboBox()
            solver_c.setObjectName(f'filmNumericsSolver_{var}')
            solver_c.addItems(["smoothSolver", "PBiCGStab", "PCG", "GAMG"])
            solver_c.setCurrentText(data['solver'])
            self.numerics_table.setCellWidget(row, 2, solver_c)

            tol_e   = QLineEdit(data['tol'])
            tol_e.setObjectName(f'filmNumericsTol_{var}')
            reltol_e = QLineEdit(data['reltol'])
            reltol_e.setObjectName(f'filmNumericsRelTol_{var}')
            relax_e  = QLineEdit(data.get('relax', ''))
            relax_e.setObjectName(f'filmNumericsRelax_{var}')
            self.numerics_table.setCellWidget(row, 3, tol_e)
            self.numerics_table.setCellWidget(row, 4, reltol_e)
            self.numerics_table.setCellWidget(row, 5, relax_e)

            if var == 'T':
                self.numerics_table.setRowHidden(row, not has_t)

            self._numerics_rows.append((var, scheme_w, solver_c, tol_e, reltol_e, relax_e))

    def _saveNumericsTable(self):
        schemes, solution_blocks = [], []
        has_t = (self.module_combo.currentData() == 'film')
        for var, scheme_w, solver_c, tol_e, reltol_e, relax_e in getattr(self, '_numerics_rows', []):
            if var == 'T' and not has_t:
                continue
            if var != 'p' and isinstance(scheme_w, QComboBox):
                schemes.append(f"div(phi,{var}) {scheme_w.currentText()}")
            solver_v  = solver_c.currentText()
            tol_v     = tol_e.text() or '1e-6'
            reltol_v  = reltol_e.text() or '0'
            block = f"{var} {{ solver {solver_v};"
            if solver_v == "smoothSolver":
                block += " smoother symGaussSeidel;"
            else:
                block += " preconditioner " + ("DIC" if var == 'p' else "DILU") + ";"
            block += f" tolerance {tol_v}; relTol {reltol_v}; }}"
            solution_blocks.append(block)
        schemes_str = "; ".join(schemes) + ";" if schemes else ""
        return schemes_str, " ".join(solution_blocks)

    # ── Boundary table ────────────────────────────────────────────────────────

    def _loadBoundaryTable(self):
        db = coredb.CoreDB()
        film_reg = self.film_region_name.text() if hasattr(self, 'film_region_name') else ''
        boundaries = []
        if film_reg in db.getRegions():
            boundaries = db.getBoundaryConditions(film_reg)

        self.boundaries_table.setRowCount(len(boundaries))
        self._boundary_rows = []
        for row, (bcid, name, _bctype) in enumerate(boundaries):
            self.boundaries_table.setItem(row, 0, QTableWidgetItem(name))
            film_bc = ModelsDB.getFilmBoundary(bcid)

            delta_c = QComboBox()
            delta_c.setObjectName(f'filmBcDelta_{name}')
            delta_c.addItems(["zeroGradient", "fixedValue", "turbulentInlet",
                               "constantContactAngle", "filmContactAngle"])
            delta_c.setCurrentText(film_bc.get('delta', 'zeroGradient'))
            self.boundaries_table.setCellWidget(row, 1, delta_c)

            u_c = QComboBox()
            u_c.setObjectName(f'filmBcU_{name}')
            u_c.addItems(["noSlip", "slip", "fixedValue", "filmSurfaceVelocity", "zeroGradient"])
            u_c.setCurrentText(film_bc.get('U', 'noSlip'))
            self.boundaries_table.setCellWidget(row, 2, u_c)

            p_c = QComboBox()
            p_c.setObjectName(f'filmBcP_{name}')
            p_c.addItems(["zeroGradient", "mappedPressure"])
            p_c.setCurrentText(film_bc.get('p', 'zeroGradient'))
            self.boundaries_table.setCellWidget(row, 3, p_c)

            t_c = QComboBox()
            t_c.setObjectName(f'filmBcT_{name}')
            t_c.addItems(["zeroGradient", "fixedValue", "coupledTemperature"])
            t_c.setCurrentText(film_bc.get('T', 'zeroGradient'))
            self.boundaries_table.setCellWidget(row, 4, t_c)

            btn = QPushButton(self.tr("Configure…"))
            btn.clicked.connect(
                lambda _, b=bcid, n=name, f=film_bc: self._configureBoundary(b, n, f)
            )
            self.boundaries_table.setCellWidget(row, 5, btn)
            self._boundary_rows.append((bcid, name, delta_c, u_c, p_c, t_c, film_bc))

    def _configureBoundary(self, bcid, name, film_bc):
        dlg = FilmBoundaryDialog(self, name, film_bc, True)
        if dlg.exec() == QDialog.Accepted:
            new_data = dlg.get_data()
            film_bc.update(new_data)
            for i, row_data in enumerate(self._boundary_rows):
                if row_data[0] == bcid:
                    self._boundary_rows[i] = (
                        bcid, row_data[1], row_data[2], row_data[3],
                        row_data[4], row_data[5], film_bc
                    )
                    break

    # ── Diagnostics preview ───────────────────────────────────────────────────

    def _refreshPreview(self):
        try:
            from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
        except ImportError:
            self.preview_text.setPlainText("// PyFoam not available — preview disabled.")
            return

        dict_name = self.preview_combo.currentData()
        film_reg  = self.film_region_name.text() if hasattr(self, 'film_region_name') else 'film'
        from foamflow.openfoam.v13.case_spec import CaseSpec
        from foamflow.openfoam.v13.adapters.film import FilmAdapter
        module = self.module_combo.currentData() or 'isothermalFilm'
        spec   = CaseSpec(solver_module=module, regions=[film_reg])
        adapter = FilmAdapter("film" if module == "film" else "isothermalFilm")
        content = ""
        try:
            writer = None
            writers = adapter.writer_objects(spec, film_reg)
            if dict_name == "physicalProperties":
                for w in writers:
                    if getattr(w, '_filename', '') in ("physicalProperties", "thermophysicalProperties"):
                        writer = w; break
            elif dict_name in ("momentumTransport", "fvModels"):
                for w in writers:
                    if getattr(w, '_filename', '') == dict_name:
                        writer = w; break
            elif dict_name == "extrudeToRegionMeshDict":
                from foamflow.openfoam.system.extrude_to_region_mesh_dict import ExtrudeToRegionMeshDict
                writer = ExtrudeToRegionMeshDict()
            if writer:
                writer.build()
                content = str(FoamFileGenerator(writer._data, header=writer._header))
            else:
                content = "// Not generated under this configuration."
        except Exception as e:
            content = f"// Preview error:\n// {e}"
        self.preview_text.setPlainText(content)

    def _tabChanged(self, index: int):
        tab_text = self.tabs.tabText(index)
        if tab_text == self.tr("Diagnostics"):
            self._run_preflight_audit()
            self._refreshPreview()
        elif tab_text == self.tr("Boundaries"):
            self._refreshBcImpact()
        elif tab_text == self.tr("Interactions"):
            self._updateInteractionGating()
            self._populateRegionPickers()

    def _run_preflight_audit(self):
        enabled = self.enable_checkbox.isChecked()
        module  = self.module_combo.currentData()
        model_str = "off"
        if enabled:
            model_str = "thermal" if module == "film" else "isothermal"
        db = coredb.CoreDB()
        from foamflow.coredb.coredb import Cancel
        errors = ""
        with db:
            ModelsDB.setFilmModel(FilmModel(model_str))
            if enabled:
                self._writeParamsToDb()
            from foamflow.openfoam.validation.thin_film_validator import validate_thin_film
            errors = validate_thin_film()
            raise Cancel()
        self._diagnosticsPanel.clearValidation()
        if errors:
            for err in errors.split('\n'):
                if err.strip():
                    self._diagnosticsPanel.addValidationError(err)
        else:
            self._diagnosticsPanel.addValidationSuccess(
                self.tr("Preflight PASSED: Surface Film configuration is valid.")
            )

    # ── Load & Accept ─────────────────────────────────────────────────────────

    def _load(self):
        db = coredb.CoreDB()
        FILM = '/models/filmModels'

        def _fget(xp, default=''):
            try:
                return db.getValue(xp) or default
            except LookupError:
                return default

        # Advanced options
        idx = self.extrude_model_combo.findData(_fget(f'{FILM}/region/extrudeModel', 'linearNormal'))
        if idx >= 0:
            self.extrude_model_combo.setCurrentIndex(idx)
        idx = self.film_sim_type_combo.findData(
            _fget(f'{FILM}/momentumTransport/simulationType', 'laminar')
        )
        if idx >= 0:
            self.film_sim_type_combo.setCurrentIndex(idx)
        self.film_ttm_edit.setText(_fget(f'{FILM}/thermal/thermophysicalTransportModel', 'none'))
        self.film_patch_edit.setText(_fget(f'{FILM}/isothermal/filmPatch'))
        self.film_raw_overrides_edit.setText(_fget(f'{FILM}/expert/rawOverrides'))

        # Activation & mode (drives hidden widgets → mode card selection)
        film_model = ModelsDB.getFilmModel()
        self.enable_checkbox.blockSignals(True)
        self.enable_checkbox.setChecked(film_model != FilmModel.OFF)
        self.enable_checkbox.blockSignals(False)

        if film_model == FilmModel.THERMAL:
            self.module_combo.blockSignals(True)
            self.module_combo.setCurrentIndex(1)
            self.module_combo.blockSignals(False)
        else:
            self.module_combo.blockSignals(True)
            self.module_combo.setCurrentIndex(0)
            self.module_combo.blockSignals(False)

        params = ModelsDB.getFilmParams()
        coupling_mode = params.get('couplingMode', 'standalone')
        idx = self.coupling_combo.findData(coupling_mode)
        if idx >= 0:
            self.coupling_combo.blockSignals(True)
            self.coupling_combo.setCurrentIndex(idx)
            self.coupling_combo.blockSignals(False)

        mesh_mode = params.get('meshMode', 'existing')
        idx = self.mesh_mode_combo.findData(mesh_mode)
        if idx >= 0:
            self.mesh_mode_combo.blockSignals(True)
            self.mesh_mode_combo.setCurrentIndex(idx)
            self.mesh_mode_combo.blockSignals(False)

        self._on_mesh_mode_changed()

        # Region fields
        self.film_region_name.setText(params.get('filmRegionName', 'film'))
        self._populateRegionPickers()
        pr = params.get('primaryRegionName', 'fluid')
        idx = self.primary_region_name.findText(pr)
        if idx >= 0:
            self.primary_region_name.setCurrentIndex(idx)
        else:
            self.primary_region_name.setCurrentText(pr)

        self.source_patches.setText(params.get('sourcePatches', ''))
        self.film_wall_patches.setText(params.get('filmWallPatches', ''))
        self.film_surface_patches.setText(params.get('filmSurfacePatches', ''))
        self.extrude_layers.setText(str(params.get('nLayers', 1)))
        self.extrude_thickness.setText(str(params.get('thickness', 1e-4)))

        # Fields
        fields = ModelsDB.getFilmFields()
        self.field_delta.setText(str(fields.get('delta', '1e-4')))
        u = fields.get('U', {'x': 0.0, 'y': 0.0, 'z': 0.0})
        self.field_u_x.setText(str(u.get('x', '0')))
        self.field_u_y.setText(str(u.get('y', '0')))
        self.field_u_z.setText(str(u.get('z', '0')))
        self.field_p.setText(str(fields.get('p', '0.0')))
        self.field_alpha.setText(str(fields.get('alpha', '1.0')))

        thermal = ModelsDB.getFilmThermal()
        self.field_t.setText(str(thermal.get('temperature', '300')))

        # Material
        mat = ModelsDB.getFilmMaterial()
        mat_id = mat.get('materialID', '')
        if mat_id:
            idx = self.material_combo.findData(mat_id)
            if idx >= 0:
                self.material_combo.setCurrentIndex(idx)
        else:
            self.material_combo.setCurrentIndex(0)
            self.mat_density.setText(str(mat.get('density', '1000')))
            self.mat_viscosity.setText(str(mat.get('viscosity', '1e-6')))
            self.mat_surface_tension.setText(str(mat.get('surfaceTension', '0.07')))
        self.thermo_type_combo.setCurrentText(mat.get('thermoType_type', 'heRhoThermo'))
        self.thermo_mixture_combo.setCurrentText(mat.get('thermoType_mixture', 'pureMixture'))
        self.thermo_properties_combo.setCurrentText(mat.get('thermoType_properties', 'liquid'))
        self.thermo_energy_combo.setCurrentText(mat.get('thermoType_energy', 'sensibleInternalEnergy'))
        self.delta_wet_edit.setText(str(mat.get('deltaWet', 1e-8)))
        self.species_edit.setText(mat.get('species', 'H2O'))

        # Interactions
        inter = ModelsDB.getFilmInteractions()
        fct = inter.get('filmCloudTransfer', {})
        self.cloud_transfer_check.setChecked(fct.get('enabled', False))
        self.cloud_region_combo.setCurrentText(fct.get('targetCloudRegion', 'cloud'))
        self.ejection_combo.setCurrentText(fct.get('ejectionModel', 'none'))
        self.inter_delta_stable.setText(str(fct.get('deltaStable', '0.0')))
        self.inter_dcoeff.setText(str(fct.get('dCoeff', '0.0')))

        fvt = inter.get('filmVoFTransfer', {})
        self.vof_transfer_check.setChecked(fvt.get('enabled', False))
        self.vof_region_combo.setCurrentText(fvt.get('targetVoFRegion', 'fluid'))
        self.vof_phase_combo.setCurrentText(fvt.get('targetPhase', 'liquid'))
        self.vof_delta_factor.setText(str(fvt.get('deltaFactorToVoF', '0.0')))
        self.vof_alpha_to_vof.setText(str(fvt.get('alphaToVoF', '0.0')))
        self.vof_transfer_rate_coeff.setText(str(fvt.get('transferRateCoeff', '0.0')))

        # Numerics
        num = ModelsDB.getFilmNumerics()
        self.num_max_co.setText(str(num.get('maxCo', '1.0')))
        self.num_max_deltat.setText(str(num.get('maxDeltaT', '1.0')))
        self.num_outer_correctors.setText(str(num.get('nOuterCorrectors', '1')))
        self.num_correctors.setText(str(num.get('nCorrectors', '1')))
        self.num_non_ortho.setText(str(num.get('nNonOrthogonalCorrectors', '0')))
        self._loadNumericsTable()
        self._loadBoundaryTable()

        # Visual state
        self._selectModeCardFromState()
        self._highlightCard(self._currentModeIndex())
        self._updateSolverPreview()
        self._updateSolverSummary()
        self._updateThermalCard()
        self._updateViscPreview()
        self._refreshPreview()

    def _currentModeIndex(self) -> int:
        enabled = self.enable_checkbox.isChecked()
        if not enabled:
            return 0
        module   = self.module_combo.currentData()
        coupling = self.coupling_combo.currentData()
        mesh     = self.mesh_mode_combo.currentData() if hasattr(self, 'mesh_mode_combo') else 'existing'
        if mesh == 'generate':
            return 4
        if module == 'film':
            return 3
        if coupling == 'coupled':
            return 2
        return 1

    def _writeParamsToDb(self):
        module = self.module_combo.currentData()
        ModelsDB.setFilmParams({
            'enabled': True,
            'solverModule': module,
            'couplingMode': self.coupling_combo.currentData(),
            'filmRegionName': self.film_region_name.text(),
            'primaryRegionName': self.primary_region_name.currentText(),
            'sourcePatches': self.source_patches.text(),
            'filmWallPatches': self.film_wall_patches.text(),
            'filmSurfacePatches': self.film_surface_patches.text(),
            'meshMode': self.mesh_mode_combo.currentData(),
            'nLayers': int(self.extrude_layers.text() or 1),
            'thickness': float(self.extrude_thickness.text() or 1e-4),
        })
        ModelsDB.setFilmFields({
            'delta': float(self.field_delta.text() or 1e-4),
            'U': {
                'x': float(self.field_u_x.text() or 0.0),
                'y': float(self.field_u_y.text() or 0.0),
                'z': float(self.field_u_z.text() or 0.0),
            },
            'p': float(self.field_p.text() or 0.0),
            'alpha': float(self.field_alpha.text() or 1.0),
        })
        ModelsDB.setFilmThermal({
            'enabled': (module == 'film'),
            'temperature': float(self.field_t.text() or 300.0),
        })
        ModelsDB.setFilmMaterial({
            'materialID': self.material_combo.currentData() or '',
            'density': float(self.mat_density.text() or 1000.0),
            'viscosity': float(self.mat_viscosity.text() or 1e-6),
            'surfaceTension': float(self.mat_surface_tension.text() or 0.07),
            'thermoType_type': self.thermo_type_combo.currentText(),
            'thermoType_mixture': self.thermo_mixture_combo.currentText(),
            'thermoType_properties': self.thermo_properties_combo.currentText(),
            'thermoType_energy': self.thermo_energy_combo.currentText(),
            'species': self.species_edit.text(),
            'deltaWet': float(self.delta_wet_edit.text() or 1e-8),
        })
        ModelsDB.setFilmInteractions({
            'filmCloudTransfer': {
                'enabled': self.cloud_transfer_check.isChecked(),
                'targetCloudRegion': self.cloud_region_combo.currentText(),
                'ejectionModel': self.ejection_combo.currentText(),
                'deltaStable': float(self.inter_delta_stable.text() or 0.0),
                'dCoeff': float(self.inter_dcoeff.text() or 0.0),
            },
            'filmVoFTransfer': {
                'enabled': self.vof_transfer_check.isChecked(),
                'targetVoFRegion': self.vof_region_combo.currentText(),
                'targetPhase': self.vof_phase_combo.currentText(),
                'deltaFactorToVoF': float(self.vof_delta_factor.text() or 0.0),
                'alphaToVoF': float(self.vof_alpha_to_vof.text() or 0.0),
                'transferRateCoeff': float(self.vof_transfer_rate_coeff.text() or 0.0),
            },
        })
        schemes_str, solution_str = self._saveNumericsTable()
        ModelsDB.setFilmNumerics({
            'maxCo': float(self.num_max_co.text() or 1.0),
            'maxDeltaT': float(self.num_max_deltat.text() or 1.0),
            'nOuterCorrectors': int(self.num_outer_correctors.text() or 1),
            'nCorrectors': int(self.num_correctors.text() or 1),
            'nNonOrthogonalCorrectors': int(self.num_non_ortho.text() or 0),
            'schemes': schemes_str,
            'solution': solution_str,
        })

    def _accept(self):
        db = coredb.CoreDB()
        enabled  = self.enable_checkbox.isChecked()
        module   = self.module_combo.currentData()
        model_str = "off"
        if enabled:
            model_str = "thermal" if module == "film" else "isothermal"

        try:
            with db:
                ModelsDB.setFilmModel(FilmModel(model_str))

                FILM = '/models/filmModels'
                def _fset(xp, value):
                    try:
                        db.setValue(xp, str(value))
                    except LookupError:
                        pass
                _fset(f'{FILM}/region/extrudeModel',
                      self.extrude_model_combo.currentData())
                _fset(f'{FILM}/momentumTransport/simulationType',
                      self.film_sim_type_combo.currentData())
                _fset(f'{FILM}/thermal/thermophysicalTransportModel',
                      self.film_ttm_edit.text() or 'none')
                _fset(f'{FILM}/isothermal/filmPatch', self.film_patch_edit.text())
                _fset(f'{FILM}/expert/rawOverrides', self.film_raw_overrides_edit.text())

                if enabled:
                    self._writeParamsToDb()

                    # Boundary conditions
                    for bcid, name, dc, uc, pc, tc, film_bc in getattr(self, '_boundary_rows', []):
                        data = {
                            'delta': dc.currentText(),
                            'U':     uc.currentText(),
                            'p':     pc.currentText(),
                            'T':     tc.currentText(),
                        }
                        data.update({
                            k: film_bc.get(k, v) for k, v in [
                                ('deltaValue', 1e-4), ('deltaFluctuationScale', 0.05),
                                ('deltaAlpha', 0.1), ('contactAngleModel', 'constant'),
                                ('contactAngle', 90.0), ('advancingContactAngle', 90.0),
                                ('recedingContactAngle', 90.0), ('gTheta', 0.0),
                                ('UValue', {'x': 0.0, 'y': 0.0, 'z': 0.0}),
                                ('TValue', 300.0),
                                ('surfaceVelocity', {'x': 0.0, 'y': 0.0, 'z': 0.0}),
                                ('neighborRegion', ''), ('neighborPatch', ''),
                            ]
                        })
                        ModelsDB.setFilmBoundary(bcid, data)

            self.accept()
        except Exception as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self, self.tr("Error"), str(e))

    def _run_extrude_mesh(self):
        db = coredb.CoreDB()
        with db:
            ModelsDB.setFilmParams({
                'meshMode': self.mesh_mode_combo.currentData(),
                'nLayers': int(self.extrude_layers.text() or 1),
                'thickness': float(self.extrude_thickness.text() or 1e-4),
                'sourcePatches': self.source_patches.text(),
                'filmRegionName': self.film_region_name.text(),
            })
        from foamflow.openfoam.system.extrude_to_region_mesh_dict import ExtrudeToRegionMeshDict
        try:
            writer = ExtrudeToRegionMeshDict()
            writer.build()
            writer.write()
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(
                self, self.tr("Mesh Extrusion"),
                self.tr("extrudeToRegionMeshDict written. "
                        "Run extrudeToRegionMesh utility to generate the film region mesh.")
            )
        except Exception as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self, self.tr("Error"), str(e))
