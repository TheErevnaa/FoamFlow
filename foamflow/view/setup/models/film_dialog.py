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
    QLineEdit, QListWidget, QPushButton, QRadioButton,
    QScrollArea, QTabWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QSizePolicy,
)

from foamflow.coredb import coredb
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB, FilmModel
from foamflow.coredb.region_db import RegionDB
from foamflow.services.surface_film.surface_film_service import SurfaceFilmService
from foamflow.view.widgets.model_diagnostics_panel import ModelDiagnosticsPanel
from foamflow.view.widgets.patch_picker_dialog import (
    fill_patch_list, parse_patch_names, patch_list_status,
)
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.lazy_rows import LazyTableRows
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle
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
     'Single-region thin film on wall surfaces\n(foamRun -solver isothermalFilm; foamMultiRun when the case has more than one region)',
     True,  'isothermalFilm', 'standalone', 'existing'),
    ('iso_co',    'Isothermal\nCoupled',
     'Film coupled to primary flow region\n(foamMultiRun)',
     True,  'isothermalFilm', 'coupled',    'existing'),
    ('therm_co',  'Thermal\nCoupled',
     'Energy-coupled film with heat transfer\n(foamMultiRun)',
     True,  'film',           'coupled',    'existing'),
    ('gen_mesh',  'Generated\nFilm-Region Mesh',
     'Extrude film region from wall patches\n(foamRun -solver isothermalFilm; foamMultiRun when the case has more than one region)',
     True,  'isothermalFilm', 'standalone', 'generate'),
    # FA-A28-16: film.C:36 registers the thermal `film` module, which runs
    # standalone as `foamRun -solver film` on a single film mesh.
    ('therm_sa',  'Thermal\nStandalone',
     'Single-region thin film with energy\n(foamRun -solver film)',
     True,  'film',           'standalone', 'existing'),
]
# FA-A42-7: cards that need a primary fluid region (foamMultiRun reads
# regionSolvers, regionSolvers.C:36-62); not offered on a single-region case.
_COUPLED_CARDS = (2, 3)


# ── Patch-picker helper dialog ────────────────────────────────────────────────

class _PatchPickerDialog(QDialog):
    """Multi-select patch picker populated from the current project."""

    def __init__(self, title: str, current_text: str, parent=None, regions=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr(title))
        self.resize(320, 400)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr("Available patches (multi-select):")))

        self._list = QListWidget()
        self._list.setObjectName('list')
        self._list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)

        # FF-0050: the fill and the empty-list status are the public picker's,
        # shared, so a failed read is logged at a level the shipped root logger
        # passes AND shown in this dialog, distinct from a mesh with no patches.
        error = fill_patch_list(self._list, parse_patch_names(current_text),
                                log=logger, regions=regions)

        layout.addWidget(self._list)
        layout.addWidget(patch_list_status(self, self._list, error))

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        # A failed read must not be accepted: OK would return '' and
        # _browsePatch would write it over the field the user already had.
        # Cancel stays live, and the status line above says to press it.
        bb.button(QDialogButtonBox.Ok).setEnabled(error is None)
        layout.addWidget(bb)

    def selected_patches(self) -> str:
        return ', '.join(i.text() for i in self._list.selectedItems())


# ── Film Boundary Sub-dialog ──────────────────────────────────────────────────

class FilmBoundaryDialog(ResizableDialog):
    """Per-boundary film property editor."""

    def __init__(self, parent=None, bc_name="", film_bc=None, has_t=False):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Boundary Settings - {0}").format(bc_name))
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
        self.contact_angle_model.addItems(["constant", "gravitational", "dynamic", "temperatureDependent"])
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

        # MA-005: dynamicContactAngle.C:46 (uTheta) / temperatureDependentContactAngle.C:54 (T)
        self.u_theta = QLineEdit(str(film_bc.get('uTheta', 1.0)))
        self.u_theta.setObjectName('u_theta')
        layout.addRow(self.tr("uTheta (dynamic model) [m/s]:"), self.u_theta)

        self.contact_angle_t_name = QLineEdit(str(film_bc.get('contactAngleTName', 'T')))
        self.contact_angle_t_name.setObjectName('contact_angle_t_name')
        layout.addRow(self.tr("Temperature field (temperatureDependent):"), self.contact_angle_t_name)

        # FA-A74-6: theta0 of temperatureDependent is a table of T (temperatureDependentContactAngle.C:55)
        self.contact_angle_table = QLineEdit(str(film_bc.get('contactAngleTable', '')))
        self.contact_angle_table.setObjectName('contact_angle_table')
        self.contact_angle_table.setToolTip(self.tr("T:angle pairs, e.g. 273:80; 373:60 (empty = Contact Angle constant)"))
        layout.addRow(self.tr("Contact angle table T:angle (temperatureDependent):"), self.contact_angle_table)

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
        self.t_value.setVisible(has_t)                 # FA-A28-17: isothermal film writes 'calculated'
        layout.labelForField(self.t_value).setVisible(has_t)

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
        layout.addRow(self.tr("Surface Velocity initial value [m/s]:"), sv_w)

        # MA-031: filmSurfaceVelocity Cs (v13 default 0; the cylinder tutorials use 0.005)
        self.sv_cs = QLineEdit(str(film_bc.get('surfaceVelocityCs', 0.0)))
        self.sv_cs.setObjectName('sv_cs')
        self.sv_cs.setToolTip(self.tr("filmSurfaceVelocity coefficient Cs (0 = off)"))
        layout.addRow(self.tr("Surface Velocity Cs [-]:"), self.sv_cs)

        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addRow(self.button_box)
        self._contactAngleLayout = layout
        self.contact_angle_model.currentTextChanged.connect(self._showContactAngleInputs)
        self._showContactAngleInputs(self.contact_angle_model.currentText())

    # FA-A28-17: the keys each v13 contact-angle model reads (contactAngleModels/*/*ContactAngle.C)
    _CONTACT_ANGLE_INPUTS = {
        'constant': (),
        'gravitational': ('g_theta', 'advancing_contact_angle', 'receding_contact_angle'),
        'dynamic': ('u_theta', 'advancing_contact_angle', 'receding_contact_angle'),
        'temperatureDependent': ('contact_angle_t_name',),
    }

    def _showContactAngleInputs(self, model: str):
        shown = self._CONTACT_ANGLE_INPUTS.get(model, ())
        for attr in ('g_theta', 'u_theta', 'advancing_contact_angle',
                     'receding_contact_angle', 'contact_angle_t_name'):
            w = getattr(self, attr)
            w.setVisible(attr in shown)
            lbl = self._contactAngleLayout.labelForField(w)
            if lbl is not None:
                lbl.setVisible(attr in shown)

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
            'uTheta': float(self.u_theta.text() or 1.0),
            'contactAngleTName': self.contact_angle_t_name.text().strip() or 'T',
            'contactAngleTable': self.contact_angle_table.text().strip(),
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
            'surfaceVelocityCs': float(self.sv_cs.text() or 0.0),
        }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _sep_label(text: str) -> QLabel:
    lbl = QLabel(text)
    themedStyle(lbl, lambda: f'color:{status_colors.muted()}; padding-top:6px;')
    return lbl


def _status_label(text: str = '', color=None) -> QLabel:
    """``color`` is a status_colors function (re-evaluated on a theme switch)."""
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    themedStyle(lbl, lambda: f'color:{(color or status_colors.muted)()};')
    return lbl


# ── Main dialog ───────────────────────────────────────────────────────────────

class _StoredChoice:
    """A boundary-table choice whose combo is not built yet: what the combo would show."""

    def __init__(self, items, value):
        self._text = value if value in items else (items[0] if items else '')

    def currentText(self):
        return self._text


class FilmDialog(ResizableDialog):
    """Fluent-style Surface Film settings dialog — all six exposure phases."""

    LAYOUT_VERSION = 2

    # R2-fix5 GBCS: per-patch film choices and the one momentum model v13 has.
    # BFS-006: zeroInletOutlet (VoFToFilm 0/film/delta); BFS-001: the p type is
    # `mappedFilmPressure` (the old `mappedPressure` selector value still loads);
    # MA-001: isothermalFilm registers only a laminar film momentum model
    # (filmCompressibleMomentumTransportModels.C:40-58).
    _FILM_DELTA_TYPES = ("zeroGradient", "fixedValue", "turbulentInlet", "zeroInletOutlet",
                         "constantContactAngle", "filmContactAngle")
    _FILM_P_TYPES = ("zeroGradient", "mappedFilmPressure")
    _FILM_SIM_TYPES = ("laminar",)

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
        self._hideUnreadRows()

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
        themedStyle(title, lambda: f'color:{status_colors.primary()};')
        layout.addWidget(title)

        layout.addWidget(_sep_label(self.tr("Configuration Mode:")))

        self._mode_group = QButtonGroup(self)
        self._mode_cards = []
        self._mode_description_labels = []
        multi_region = RegionDB.isMultiRegion()
        for i, (key, label, desc, *_) in enumerate(_MODE_DEFS):
            card = self._buildModeCard(i, label, desc)
            layout.addWidget(card)
            # FF-0190: the coupling follows the region count, so only the cards of this
            # case's count are offered (_cardsForRegionCount; re-applied after extrusion)
            card.setVisible(i in _cardsForRegionCount(multi_region))


        layout.addSpacing(8)

        # Solver & Files summary
        self._summary_group = QGroupBox(self.tr("Solver & Files"))
        sg = QVBoxLayout(self._summary_group)
        sg.setSpacing(2)
        self._solver_exec_label = QLabel("Off")
        self._solver_exec_label.setWordWrap(True)
        bold = QFont(); bold.setBold(True)
        self._solver_exec_label.setFont(bold)
        themedStyle(self._solver_exec_label, lambda: f'color:{status_colors.success()};')
        sg.addWidget(self._solver_exec_label)
        self._solver_files_label = QLabel("")
        self._solver_files_label.setWordWrap(True)
        themedStyle(self._solver_files_label, lambda: f'color:{status_colors.muted()}; font-family:Consolas,monospace;')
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
        themedStyle(card, lambda: (
            f'QFrame {{ border:1px solid {status_colors.token("border")}; border-radius:4px; '
            f'background:{status_colors.token("bg.base")}; }}'
        ))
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
        themedStyle(desc_lbl, lambda: f'color:{status_colors.muted()};')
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
        themedStyle(self.solver_preview_label, lambda: f"font-weight:bold; color:{status_colors.success()};")
        ml.addRow(self.tr("Solver Preview:"), self.solver_preview_label)
        layout.addWidget(model_group)

        # Momentum Transport (Phase 5: promoted out of Advanced)
        mt_group = QGroupBox(self.tr("Momentum Transport"))
        mt_l = QFormLayout(mt_group)
        configure_form_layout(mt_l, wrap=True)
        self.film_sim_type_combo = QComboBox()
        self.film_sim_type_combo.setObjectName('film_sim_type_combo')
        for v in FilmDialog._FILM_SIM_TYPES:
            self.film_sim_type_combo.addItem(v, v)
        self.film_sim_type_combo.setToolTip(
            self.tr('OpenFOAM: <film>/momentumTransport → simulationType')
        )
        mt_l.addRow(self.tr("Simulation Type:"), self.film_sim_type_combo)
        v13_note = QLabel(self.tr("Note: laminar → Stokes mapping applied by v13 writer."))
        themedStyle(v13_note, lambda: f'color:{status_colors.muted()};')
        mt_l.addRow(v13_note)
        self._buildFilmLaminarRows(mt_l)  # GAP-V05-40..44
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
        self._buildCreatedPatchRows(ep_l)   # FILM-F5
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
        # AUD-102: linearDirection / linearRadial / wedge need direction / R / axisPt
        # (extrudeModel linearDirection.C:48, linearRadial.C:46, wedge) which this
        # dialog cannot enter; extrudeToRegionMesh exits on them, so only the model
        # that needs nothing more is offered.
        for v in ('linearNormal',):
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
        themedStyle(raw_lbl, lambda: f'color:{status_colors.warning()};')
        _advForm.addRow(raw_lbl, self.film_raw_overrides_edit)

        self._advancedGroup.setBodyWidget(_advBody)
        layout.addWidget(self._advancedGroup)

        layout.addStretch()
        return scroll

    @staticmethod
    def _markUnused(widget, why):
        """Mark an input no v13 reader consumes; _hideUnreadRows hides its row
        (FA-RE-003: offered options must work, no not-used notes). `why` stays
        as the source note."""
        widget.setProperty('unusedByV13', True)

    def _hideUnreadRows(self):
        """FA-RE-003 / FA-RE-007 / FA-RE-010: hide the rows no v13 film reader
        consumes: the marked inputs, the initial U / p / alpha / T values (only
        delta reaches 0/delta), the thermophysical transport model and film
        patch texts and the transfer-only box (ejection none is the
        bare transfer)."""
        widgets = [w for w in self.findChildren(QWidget) if w.property('unusedByV13')]
        widgets += [self.field_p, self.film_ttm_edit, self.film_patch_edit,
                    self.cloud_transfer_only_check, self.advanced_fields_check,
                    self.primary_region_name]  # FA-RP2-13: no v13 reader
        u_row = self.field_u_x.parentWidget()
        if u_row is not None:
            widgets.append(u_row)
        for w in widgets:
            w.setProperty('unusedByV13', True)
            lay = w.parentWidget().layout() if w.parentWidget() is not None else None
            if isinstance(lay, QFormLayout) and lay.indexOf(w) >= 0:
                lay.setRowVisible(w, False)
            else:
                w.setVisible(False)
        for w in (self.field_alpha_label, self.field_alpha, self.field_t_label, self.field_t):
            w.setVisible(False)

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

    def _patchPickerRegions(self):
        """FA-A40-14: the source patches are the primary region's; never the film region's."""
        try:
            regions = list(coredb.CoreDB().getRegions())
        except Exception:
            return None
        primary = (self.primary_region_name.currentText() or '').strip()
        if primary in regions:
            return [primary]
        film_name = self._filmRegionName()
        others = [r for r in regions if r != film_name]
        return others or None

    def _browsePatch(self, attr: str):
        current = getattr(self, attr).text()
        dlg = _PatchPickerDialog(self.tr("Select Patches"), current, self,
                                 regions=self._patchPickerRegions())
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

        # DFX-E9 / DFX-E10: no density or viscosity input (nor unit or
        # preview): no film rho or mu is written (FA-RE-007) and v13 takes both
        # from the liquid species (liquidProperties/liquid/liquid.C:74).
        # Stored leaves stay loadable.

        self.mat_surface_tension = QLineEdit("0.07")
        self.mat_surface_tension.setObjectName('mat_surface_tension')
        mat_l.addRow(self.tr("Surface Tension [N/m]:"), self.mat_surface_tension)

        # MA-006: surfaceTensionModelNew.C:37-58 (constant | temperatureDependent)
        self.surface_tension_model_combo = QComboBox()
        self.surface_tension_model_combo.setObjectName('surface_tension_model_combo')
        self.surface_tension_model_combo.addItem(self.tr("Constant"), "constant")
        self.surface_tension_model_combo.addItem(self.tr("Temperature dependent"), "temperatureDependent")
        mat_l.addRow(self.tr("Surface Tension Model:"), self.surface_tension_model_combo)
        # DFX-E12: the film runs the two models of interfaceProperties
        # (constantSurfaceTension.C:37, temperatureDependentSurfaceTension.C:37-43);
        # temperatureDependent takes sigma(T) as a table of (T, sigma) rows.
        from foamflow.base.function1 import Function1Type
        from foamflow.view.widgets.function1_editor import Function1Editor
        self.surface_tension_function = Function1Editor(
            self.tr("Surface tension sigma(T) [N/m]"), self, types=(Function1Type.TABLE,),
            xLabel=self.tr("Temperature [K]"))
        self.surface_tension_function.setObjectName('surface_tension_function')
        mat_l.addRow(self.tr("Surface Tension sigma(T):"), self.surface_tension_function)
        self.surface_tension_model_combo.currentIndexChanged.connect(self._syncSurfaceTensionRows)
        self._syncSurfaceTensionRows()
        # DFX-E10: no temperature-field input: the film registers T, the
        # model's default (temperatureDependentSurfaceTension.C:56), and the
        # writer emits no name (FA-A40-11).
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
            ["heRhoThermo"]  # FA-RE-005: the v13 film thermo (tutorials multiRegion/film/*)
        )
        thermo_form.addRow(self.tr("Thermo type:"), self.thermo_type_combo)

        self.thermo_mixture_combo = QComboBox()
        self.thermo_mixture_combo.setObjectName('thermo_mixture_combo')
        self.thermo_mixture_combo.addItems(
            ["pureMixture"]  # DFX-E10: v13 film thermo is heRhoThermo<pureMixture<liquid,..>> only (basic/liquidThermo/liquidThermos.C)
        )
        thermo_form.addRow(self.tr("Mixture:"), self.thermo_mixture_combo)

        self.thermo_properties_combo = QComboBox()
        self.thermo_properties_combo.setObjectName('thermo_properties_combo')
        self.thermo_properties_combo.addItems(
            ["liquid"]  # FA-RE-005 / DFX-E10: v13 registers the film rhoFluidThermo only with liquid properties (basic/liquidThermo/liquidThermos.C)
        )
        thermo_form.addRow(self.tr("Properties:"), self.thermo_properties_combo)

        self.thermo_energy_combo = QComboBox()
        self.thermo_energy_combo.setObjectName('thermo_energy_combo')
        self.thermo_energy_combo.addItems(
            ["sensibleInternalEnergy", "sensibleEnthalpy"]  # FA-RE-005: no absolute* in v13
        )
        thermo_form.addRow(self.tr("Energy:"), self.thermo_energy_combo)

        self.delta_wet_edit = QLineEdit("1e-8")
        self.delta_wet_edit.setObjectName('delta_wet_edit')
        thermo_form.addRow(self.tr("deltaWet [m]:"), self.delta_wet_edit)

        # DFX-E13: pureMixture takes one species (liquidThermos.C:39-60), a bare
        # name selecting a v13 liquidProperties class (liquidProperties/<name>/<name>.C:37).
        from foamflow.openfoam.constant.thermophysical_properties import BUILTIN_LIQUID_CLASSES
        self.species_combo = QComboBox()
        self.species_combo.setObjectName('species_combo')
        self.species_combo.addItems(sorted(BUILTIN_LIQUID_CLASSES))
        self.species_combo.setCurrentText('H2O')
        thermo_form.addRow(self.tr("Liquid species:"), self.species_combo)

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
        self._markUnused(self.cloud_region_combo, 'v13 reads no target cloud region for the film '
                         'cloud transfer (AUD-143).')

        self.ejection_combo = QComboBox()
        self.ejection_combo.setObjectName('ejection_combo')
        self.ejection_combo.addItems(
            ["none", "BrunDripping", "dripping", "curvatureSeparation"])
        cl_l.addRow(self.tr("Ejection Model:"), self.ejection_combo)
        self.ejection_combo.currentTextChanged.connect(self._syncEjectionRows)

        self.inter_delta_stable = QLineEdit("0.0")
        self.inter_delta_stable.setObjectName('inter_delta_stable')
        cl_l.addRow(self.tr("deltaStable [m]:"), self.inter_delta_stable)

        self.inter_dcoeff = QLineEdit("3.3")  # DF-08: v13 default, BrunDripping.C:55-59
        self.inter_dcoeff.setObjectName('inter_dcoeff')
        cl_l.addRow(self.tr("dCoeff:"), self.inter_dcoeff)  # DF-08: a plain scalar, no unit

        # SMC-028: optional per-model ejection keys. Blank = not written, so
        # the v13 default applies.
        self.inter_min_parcels = QLineEdit()
        self.inter_min_parcels.setObjectName('inter_min_parcels')
        self.inter_min_parcels.setPlaceholderText("1")
        cl_l.addRow(self.tr("minParticlesPerParcel (dripping, BrunDripping):"),
                    self.inter_min_parcels)
        self.inter_ubar_star = QLineEdit()
        self.inter_ubar_star.setObjectName('inter_ubar_star')
        self.inter_ubar_star.setPlaceholderText("1.62208")
        cl_l.addRow(self.tr("ubarStar (BrunDripping):"), self.inter_ubar_star)
        self.inter_delta_by_r1 = QLineEdit()
        self.inter_delta_by_r1.setObjectName('inter_delta_by_r1')
        self.inter_delta_by_r1.setPlaceholderText("0")
        cl_l.addRow(self.tr("deltaByR1Min (curvatureSeparation):"),
                    self.inter_delta_by_r1)
        self.inter_patch_radii = QLineEdit()
        self.inter_patch_radii.setObjectName('inter_patch_radii')
        self.inter_patch_radii.setPlaceholderText("((patchName radius) ...)")
        cl_l.addRow(self.tr("patchRadii (curvatureSeparation):"),
                    self.inter_patch_radii)
        self.inter_parcel_dist = QLineEdit()
        self.inter_parcel_dist.setObjectName('inter_parcel_dist')
        self.inter_parcel_dist.setPlaceholderText(
            "{type: RosinRammler, Q: 0, min: 1e-3, max: 2e-3, d: 7.5e-5, n: 0.5}")
        cl_l.addRow(self.tr("parcelDistribution (dripping, YAML):"),
                    self.inter_parcel_dist)
        self._buildParcelDistributionRows(cl_l)  # GAP-V05-49
        self.cloud_transfer_only_check = QCheckBox(
            self.tr("Cloud-to-film transfer only (no ejection model)"))
        self.cloud_transfer_only_check.setObjectName('cloud_transfer_only_check')
        cl_l.addRow(self.cloud_transfer_only_check)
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
        self._markUnused(self.vof_region_combo, 'filmVoFTransfer.C:66-74 reads only deltaFactorToVoF, '
                         'alphaToVoF and transferRateCoeff (AUD-143).')

        self.vof_phase_combo = QComboBox()
        self.vof_phase_combo.setObjectName('vof_phase_combo')
        self.vof_phase_combo.setEditable(True)
        self.vof_phase_combo.addItems(["liquid", "water", "oil"])
        vl.addRow(self.tr("Target Phase:"), self.vof_phase_combo)
        self._markUnused(self.vof_phase_combo, 'filmVoFTransfer.C:66-74 reads only deltaFactorToVoF, '
                         'alphaToVoF and transferRateCoeff (AUD-143).')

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
        self._preset_combo.addItem(self.tr("Custom"), 'custom')   # FA-A40-13: shown when the table matches no preset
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
        self._markUnused(self.num_max_co, 'maxCo and maxDeltaT of a film are set in Run Conditions '
                         '(controlDict); nothing reads this value (AUD-119).')
        self.num_max_deltat = QLineEdit("1.0")
        self.num_max_deltat.setObjectName('num_max_deltat')
        kl.addRow(self.tr("maxDeltaT:"), self.num_max_deltat)
        self._markUnused(self.num_max_deltat, 'maxCo and maxDeltaT of a film are set in Run Conditions '
                         '(controlDict); nothing reads this value (AUD-119).')
        self.num_outer_correctors = QLineEdit("1")
        self.num_outer_correctors.setObjectName('num_outer_correctors')
        kl.addRow(self.tr("nOuterCorrectors:"), self.num_outer_correctors)
        if RegionDB.isMultiRegion():
            self._markUnused(self.num_outer_correctors, 'FA-RE-006: foamMultiRun reads nOuterCorrectors from the '
                             'top-level PIMPLE (pimpleLoop.C:40), owned by Numerical Conditions max iterations.')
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
        self._boundaryRowWidgets = LazyTableRows(self.boundaries_table, self._buildBoundaryRow)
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
        idx = self.coupling_combo.findData(_derivedCoupling())   # FF-0190: not the card's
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
        elif module == 'film' and coupling != 'coupled' and not RegionDB.isMultiRegion():
            idx = 5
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
            themedStyle(card, lambda active=active: (
                f'QFrame {{ border:1px solid '
                f'{status_colors.primary() if active else status_colors.token("border")}; '
                f'border-radius:4px; '
                f'background:{status_colors.token("bg.elevated") if active else status_colors.token("bg.base")}; }}'
            ))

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

        # FA-A40-15: control_dict.py:433-447 writes foamMultiRun for every multi-region case
        try:
            multiRegion = RegionDB.isMultiRegion()
        except Exception:
            multiRegion = False
        if coupling == 'coupled' or multiRegion:
            exec_str = "foamMultiRun"
        else:
            exec_str = f"foamRun -solver {module}"

        files = _service.generated_files(module, coupling, mesh, region or '<film>')
        self._solver_exec_label.setText(exec_str)
        self._solver_files_label.setText('\n'.join(files))

    # ── Dependency status ─────────────────────────────────────────────────────

    def _isDpmActive(self) -> bool:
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
            m = {x.value for x in ModelsDB.multiphaseModelsInCase()}
            return bool(m & {'volumeOfFluid', 'compressibleVoF'})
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
            themedStyle(self._cloud_dep_label, lambda: f'color:{status_colors.success()};')
        else:
            self._cloud_dep_label.setText(
                self.tr("⚠ Requires DPM/Lagrangian model — set up DPM first")
            )
            themedStyle(self._cloud_dep_label, lambda: f'color:{status_colors.warning()};')

        vof = self._isVofActive()
        self.vof_transfer_check.setEnabled(vof)
        if vof:
            self._vof_dep_label.setText(self.tr("✔ VoF model active"))
            themedStyle(self._vof_dep_label, lambda: f'color:{status_colors.success()};')
        else:
            self._vof_dep_label.setText(
                self.tr("⚠ Requires VoF/compressibleVoF model — set up multiphase first")
            )
            themedStyle(self._vof_dep_label, lambda: f'color:{status_colors.warning()};')

    def _updateThermalCard(self):
        is_thermal = (self.module_combo.currentData() == 'film')
        self.thermal_card.setVisible(True)
        if is_thermal:
            energy = self._isEnergyActive()
            if energy:
                self._energy_dep_label.setText(self.tr("✔ Energy model enabled"))
                themedStyle(self._energy_dep_label, lambda: f'color:{status_colors.success()};')
            else:
                self._energy_dep_label.setText(
                    self.tr("⛔ Energy model required — enable it in Models > Energy")
                )
                themedStyle(self._energy_dep_label, lambda: f'color:{status_colors.danger()};')
        else:
            self._energy_dep_label.setText(
                self.tr("ℹ Thermal card active only for Thermal Coupled mode")
            )
            themedStyle(self._energy_dep_label, lambda: f'color:{status_colors.muted()};')

    def _loadStoredNumerics(self):
        num = ModelsDB.getFilmNumerics()
        self.num_max_co.setText(str(num.get('maxCo', '1.0')))
        self.num_max_deltat.setText(str(num.get('maxDeltaT', '1.0')))
        self.num_outer_correctors.setText(str(num.get('nOuterCorrectors', '1')))
        self.num_correctors.setText(str(num.get('nCorrectors', '1')))
        self.num_non_ortho.setText(str(num.get('nNonOrthogonalCorrectors', '0')))
        self._loadNumericsTable()

    def _numericsSnapshot(self):
        scalars = tuple(float(w.text() or 0) for w in (
            self.num_max_co, self.num_max_deltat, self.num_outer_correctors,
            self.num_correctors, self.num_non_ortho))
        rows = []
        for var, scheme_w, solver_c, tol_e, reltol_e, relax_e in self._numerics_rows:
            rows.append((var, scheme_w.currentText() if isinstance(scheme_w, QComboBox) else '',
                         solver_c.currentText(), float(tol_e.text() or 0),
                         float(reltol_e.text() or 0), relax_e.text().strip()))
        return scalars, rows

    def _selectPresetMatchingStored(self):
        """FA-A40-13: show the preset the stored numerics equal, else Custom."""
        try:
            current = self._numericsSnapshot()
            match = 'custom'
            for key in _service.preset_keys():
                self._preset_combo.setCurrentIndex(max(0, self._preset_combo.findData(key)))
                self._applyNumericsPreset()
                if self._numericsSnapshot() == current:
                    match = key
                    break
        except (ValueError, TypeError):
            match = 'custom'
        self._loadStoredNumerics()
        self._preset_combo.setCurrentIndex(max(0, self._preset_combo.findData(match)))

    # ── Numerics preset apply (Phase 5) ──────────────────────────────────────

    def _applyNumericsPreset(self):
        key = self._preset_combo.currentData()
        if key == 'custom':
            return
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
        for r in self._primaryCandidates(regions):  # FF-0101: not the film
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
        # FA-A28-18: keep the unsaved Boundaries / Numerics rows; only the T
        # row depends on the module (T is solved by `film`, not isothermalFilm).
        if not hasattr(self, '_boundary_rows'):
            self._loadBoundaryTable()
        if hasattr(self, 'numerics_table'):
            if getattr(self, '_numerics_rows', None):
                has_t = (self.module_combo.currentData() == 'film')
                for row, r in enumerate(self._numerics_rows):
                    if r[0] == 'T':
                        self.numerics_table.setRowHidden(row, not has_t)
            else:
                self._loadNumericsTable()

    def _on_coupling_changed(self, index: int):
        self._updateSolverPreview()
        self._updateSolverSummary()

    def _on_advanced_fields_toggled(self, checked: bool):
        # FA-RE-003: no v13 film reader takes an initial alpha value.
        self.field_alpha_label.setVisible(False)
        self.field_alpha.setVisible(False)

    def _syncSurfaceTensionRows(self, *_):
        """DFX-E12: the constant value for `constant`, the sigma(T) table for
        `temperatureDependent`."""
        td = self.surface_tension_model_combo.currentData() == 'temperatureDependent'
        lay = self.mat_surface_tension.parentWidget().layout()
        lay.setRowVisible(self.mat_surface_tension, not td)
        lay.setRowVisible(self.surface_tension_function, td)

    def _loadSpecies(self, value: str):
        """DFX-E13: a stored value that is not one v13 liquid name is shown as
        it is (a marked extra item) and refused on save, never changed."""
        c = self.species_combo
        for i in reversed(range(c.count())):
            if c.itemData(i) == 'notOneLiquid':
                c.removeItem(i)
        if c.findText(value) < 0:
            c.insertItem(0, value, 'notOneLiquid')
        c.setCurrentIndex(c.findText(value))

    def _materialError(self):
        """DFX-E12/E13: a plain refusal for a material input v13 would reject, else None."""
        if self.species_combo.currentData() == 'notOneLiquid':
            return self.tr("Film liquid species \"{0}\" is not one liquid OpenFOAM 13 knows: "
                           "choose one liquid from the list.").format(self.species_combo.currentText())
        if self.surface_tension_model_combo.currentData() == 'temperatureDependent':
            try:
                self.surface_tension_function.validate()
            except ValueError as e:
                return self.tr("Surface tension: {0}").format(e)
        return None

    def _on_material_changed(self, index: int):
        # DFX-E11: v13 reads sigma whatever the species (constantSurfaceTension.C:51,
        # 73-79; isothermalFilm.C:371): the field stays editable, and a preset's own
        # constant sigma is only a starting value on a user pick (_load blocks this).
        sigma = _presetSigma(self.material_combo.currentData())
        if sigma is not None:
            self.mat_surface_tension.setText(sigma)

    def _on_mesh_mode_changed(self):
        is_gen = (self.mesh_mode_combo.currentData() == "generate")
        self.extrude_panel.setVisible(is_gen)
        self._updateSolverSummary()

    def _updateTabStates(self):
        enabled = self.enable_checkbox.isChecked()
        for idx in range(1, self.tabs.count()):
            self.tabs.setTabEnabled(idx, enabled)
        # FA-RE-003: the initial film T is read by no writer (hidden).
        self.field_t_label.setVisible(False)
        self.field_t.setVisible(False)
        self._on_advanced_fields_toggled(self.advanced_fields_check.isChecked())

    def _updateSolverPreview(self):
        enabled = self.enable_checkbox.isChecked()
        if not enabled:
            self.solver_preview_label.setText(self.tr("No thin film solver (Disabled)"))
            return
        module   = self.module_combo.currentData()
        coupling = _derivedCoupling()
        if coupling == 'coupled':  # FF-0190: as the generator, by the region count alone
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
            'delta': {'scheme': 'Gauss upwind',                   'solver': 'PBiCGStab',    'tol': '1e-10', 'reltol': '0', 'relax': '1'},  # PF-29: all nine v13 film fvSolution / fvSchemes
            'U':     {'scheme': 'Gauss upwind',                   'solver': 'PBiCGStab',    'tol': '1e-10', 'reltol': '0', 'relax': '1'},
            'p':     {'scheme': 'N/A',                             'solver': 'PCG',           'tol': '1e-6', 'reltol': '0.1', 'relax': '0.3'},
            'T':     {'scheme': 'Gauss upwind',                   'solver': 'PBiCGStab',    'tol': '1e-10', 'reltol': '0', 'relax': '1'},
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
        # FA-RE-011: the v13 film solves alpha, U and e (no p equation); the
        # rows keep their stored names and the writers map them.
        self.numerics_table.setRowCount(3)
        self._numerics_rows = []
        # R2-fix2 H: the default shown for a row with nothing stored; an
        # untouched default cell stores nothing, so the case keeps '".*" 1'.
        self._numerics_relax_default = {}
        for row, var in enumerate(['delta', 'U', 'T']):
            v13_name = {'delta': 'alpha', 'T': 'e'}.get(var, var)
            self.numerics_table.setItem(row, 0, QTableWidgetItem(v13_name))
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
                    f"Gauss linearUpwind grad({v13_name})",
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
            relax_e  = QLineEdit(self._relaxationText(num, var, data))
            if (num.get('relaxation') or {}).get(var) is None:
                self._numerics_relax_default[var] = data['relax']
            relax_e.setObjectName(f'filmNumericsRelax_{var}')
            self.numerics_table.setCellWidget(row, 3, tol_e)
            self.numerics_table.setCellWidget(row, 4, reltol_e)
            self.numerics_table.setCellWidget(row, 5, relax_e); relax_e.setVisible(var != 'p')  # FA-RL7-3: no film field is relaxed

            if var == 'T':
                self.numerics_table.setRowHidden(row, not has_t)

            self._numerics_rows.append((var, scheme_w, solver_c, tol_e, reltol_e, relax_e))

    def _saveNumericsTable(self):
        schemes, solution_blocks, self._numerics_relax = [], [], {}
        has_t = (self.module_combo.currentData() == 'film')
        for var, scheme_w, solver_c, tol_e, reltol_e, relax_e in getattr(self, '_numerics_rows', []):
            if var == 'T' and not has_t:
                continue
            if var != 'p' and isinstance(scheme_w, QComboBox):
                schemes.append(f"div(phi,{var}) {scheme_w.currentText()}")
            solver_v  = solver_c.currentText()
            tol_v     = tol_e.text() or '1e-10'
            reltol_v  = reltol_e.text() or '0'
            relax_v = relax_e.text().strip()
            if relax_v == getattr(self, '_numerics_relax_default', {}).get(var):
                relax_v = ''  # the shown default, never typed: store nothing
            self._numerics_relax[var] = relax_v
            block = f"{var} {{ solver {solver_v};"
            if solver_v == "smoothSolver":
                block += " smoother symGaussSeidel;"
            elif solver_v == "GAMG":
                # FA-A40-16: LduMatrixSmoother.C:39 looks up `smoother`
                # (mandatory for GAMG); GAMG takes no preconditioner.
                block += " smoother GaussSeidel;"
            else:
                block += " preconditioner " + ("DIC" if var == 'p' else "DILU") + ";"
            block += f" tolerance {tol_v}; relTol {reltol_v}; }}"
            solution_blocks.append(block)
        schemes_str = "; ".join(schemes) + ";" if schemes else ""
        return schemes_str, " ".join(solution_blocks)

    # ── Boundary table ────────────────────────────────────────────────────────

    @staticmethod
    def _filmChoiceItems(bcid, u_stored, p_stored, t_stored, db=None, meshType=None):
        """U, p and T choice lists of one film patch.

        filmSurfaceVelocity, mappedFilmPressure and coupledTemperature need a mapped patch
        (filmSurfaceVelocityFvPatchVectorField.C:105, mappedFilmPressureFvPatchScalarField.C:77,
        coupledTemperatureFvPatchScalarField.C:139; mappedFvPatchBaseBase.C:59-63), so they are
        offered on mapped patches only. A value already stored stays in its list.
        FILM-F8: ``meshType`` is the patch type in constant/<region>/polyMesh/boundary (read
        here when None); a mapped film type, which the DB stores as `patch`, counts as mapped."""
        from foamflow.services import film_extrude as fe
        db = db or coredb.CoreDB()
        base = f'regions/region/boundaryConditions/boundaryCondition[@bcid="{bcid}"]'
        try:
            geometrical = db.getValue(base + '/geometricalType')
            physical = db.getValue(base + '/physicalType')
        except (LookupError, ValueError, TypeError):
            geometrical = physical = ''
        if meshType is None:
            meshType = _meshPatchType(bcid)
        mapped = (physical == 'mapped' or meshType in fe.MAPPED_PATCH_TYPES
                  or geometrical in ('mappedPatch', 'mappedWall', 'nonConformalMappedWall', 'mapped'))
        u = ["noSlip", "slip", "fixedValue", "zeroGradient"]
        p = ["zeroGradient"]
        t = ["zeroGradient", "fixedValue"]
        if mapped or u_stored == 'filmSurfaceVelocity':
            u.insert(3, "filmSurfaceVelocity")
        if mapped or p_stored == 'mappedFilmPressure':
            p.append("mappedFilmPressure")
        if mapped or t_stored == 'coupledTemperature':
            t.append("coupledTemperature")
        return u, p, t

    def _loadBoundaryTable(self):
        db = coredb.CoreDB()
        film_reg = _filmRegionForTable(db, self.film_region_name.text() if hasattr(self, 'film_region_name') else '')  # LWB-083
        boundaries = []
        if film_reg in db.getRegions():
            boundaries = db.getBoundaryConditions(film_reg)

        _resetTable(self.boundaries_table, len(boundaries))  # A2-09 P3: no stale row widgets
        self._boundary_rows = []
        self._boundaryRowSpecs = []
        meshTypes = _meshPatchTypes(film_reg) if boundaries else {}   # FILM-F8: read once
        for row, (bcid, name, _bctype) in enumerate(boundaries):
            self.boundaries_table.setItem(row, 0, QTableWidgetItem(name))
            film_bc = ModelsDB.getFilmBoundary(bcid)
            _p_stored = film_bc.get('p', 'zeroGradient')
            _p_stored = 'mappedFilmPressure' if _p_stored == 'mappedPressure' else _p_stored
            _u_items, _p_items, _t_items = self._filmChoiceItems(
                bcid, film_bc.get('U', 'noSlip'), _p_stored, film_bc.get('T', 'zeroGradient'), db=db,
                meshType=meshTypes.get(name, ''))
            specs = (
                (f'filmBcDelta_{name}', list(self._FILM_DELTA_TYPES), film_bc.get('delta', 'zeroGradient')),
                (f'filmBcU_{name}', _u_items, film_bc.get('U', 'noSlip')),
                (f'filmBcP_{name}', _p_items, _p_stored),
                (f'filmBcT_{name}', _t_items, film_bc.get('T', 'zeroGradient')),
            )
            self._boundaryRowSpecs.append(specs)
            # FRZ-15 (S15-3): until the row is in view its choices stand in for the combos
            self._boundary_rows.append((bcid, name, *(_StoredChoice(items, value) for _n, items, value in specs),
                                        film_bc))
        self._boundaryRowWidgets.reset(len(boundaries))

    def _buildBoundaryRow(self, row):
        bcid, name = self._boundary_rows[row][:2]
        combos = []
        for col, (objectName, items, _value) in enumerate(self._boundaryRowSpecs[row], start=1):
            combo = QComboBox()
            combo.setObjectName(objectName)
            combo.addItems(items)
            combo.setCurrentText(self._boundary_rows[row][1 + col].currentText())
            self.boundaries_table.setCellWidget(row, col, combo)
            combos.append(combo)
        btn = QPushButton(self.tr("Configure…"))
        btn.clicked.connect(
            lambda _, r=row: self._configureBoundary(*self._boundary_rows[r][:2], self._boundary_rows[r][6])
        )
        self.boundaries_table.setCellWidget(row, 5, btn)
        film_bc = self._boundary_rows[row][6]
        self._boundary_rows[row] = (bcid, name, *combos, film_bc)

    def _configureBoundary(self, bcid, name, film_bc):
        dlg = FilmBoundaryDialog(self, name, film_bc, self.module_combo.currentData() == 'film')   # FA-A28-17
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
        from foamflow.openfoam.v13.adapters.film import FilmAdapter; from foamflow.coredb.region_db import RegionDB
        module = self.module_combo.currentData() or 'isothermalFilm'
        spec   = CaseSpec(solver_module=module, regions=[film_reg])
        adapter = FilmAdapter(("film" if module == "film" else "isothermalFilm") + ("_coupled" if RegionDB.isMultiRegion() else ""))  # the generator's rule (capability_registry)
        content = ""
        try:
            writer = None
            writers = adapter.writer_objects(spec, film_reg)
            if dict_name == "physicalProperties":
                for w in writers:
                    if getattr(w, '_header', {}).get('object', '') in ("physicalProperties", "thermophysicalProperties"):
                        writer = w; break
            elif dict_name in ("momentumTransport", "fvModels"):
                for w in writers:
                    if getattr(w, '_header', {}).get('object', '') == dict_name:
                        writer = w; break
            elif dict_name == "extrudeToRegionMeshDict":
                from foamflow.openfoam.system.extrude_to_region_mesh_dict import ExtrudeToRegionMeshDict
                writer = ExtrudeToRegionMeshDict()
            if writer:
                writer.build()
                content = str(FoamFileGenerator(writer._data, header=writer._header)) if writer._data else "// Not generated under this configuration."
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
        # S1-6 D: the preflight is models.film.validate (the model and the
        # sections stored in a transaction it rolls back, then the validation).
        errors = ""
        with _FilmSettings().collecting() as sink:
            sink.model = model_str
            if enabled:
                self._writeParamsToDb()
                sink.sections = self._filmSections
            errors = _filmCall('models.film.validate', {'model': sink.model, **_filmPlain(sink.sections)})['errors']
        self._filmSections = {}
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
        self._loadFilmLaminar(db)  # GAP-V05-40..44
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
        coupling_mode = _derivedCoupling()   # FF-0190: a stored card of the other count is stale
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
        self.film_region_name.setText(coredb.CoreDB().getValue('/models/filmModels/filmRegionName') if coredb.CoreDB().exists('/models/filmModels/filmRegionName') else '')  # WB-242: the stored leaf, '' kept
        self.film_region_name.setPlaceholderText(self.tr("empty: film") if RegionDB.isMultiRegion() else self.tr("empty: the case's single region is the film"))  # ModelsDB.isFilmRegion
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
        self._loadCreatedPatchParams(params)   # FILM-F5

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
        # DFX-E11: the preset is selected without its starting value, and the
        # project's own sigma is restored whatever the preset.
        self.material_combo.blockSignals(True)
        idx = self.material_combo.findData(mat_id) if mat_id else 0
        self.material_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.material_combo.blockSignals(False)
        self.mat_surface_tension.setText(str(mat.get('surfaceTension', '0.07')))
        self.thermo_type_combo.setCurrentText(mat.get('thermoType_type', 'heRhoThermo'))
        self.thermo_mixture_combo.setCurrentText(mat.get('thermoType_mixture', 'pureMixture'))
        self.thermo_properties_combo.setCurrentText(mat.get('thermoType_properties', 'liquid'))
        self.thermo_energy_combo.setCurrentText(mat.get('thermoType_energy', 'sensibleInternalEnergy'))
        self.delta_wet_edit.setText(str(mat.get('deltaWet', 1e-8)))
        _stm = self.surface_tension_model_combo.findData(mat.get('surfaceTensionModel', 'constant'))
        self.surface_tension_model_combo.setCurrentIndex(_stm if _stm >= 0 else 0)
        from foamflow.base.function1 import Function1, Function1Type  # DFX-E12
        self.surface_tension_function.load(ModelsDB.getFilmSurfaceTensionFunction()
                                           or Function1(type=Function1Type.TABLE))
        self._syncSurfaceTensionRows()
        self._loadSpecies(str(mat.get('species', 'H2O')))  # DFX-E13

        # Interactions
        inter = ModelsDB.getFilmInteractions()
        fct = inter.get('filmCloudTransfer', {})
        self.cloud_transfer_check.setChecked(fct.get('enabled', False))
        self.cloud_region_combo.setCurrentText(fct.get('targetCloudRegion', 'cloud'))
        self.ejection_combo.setCurrentText(fct.get('ejectionModel', 'none'))
        self._syncEjectionRows()
        self.inter_delta_stable.setText(str(fct.get('deltaStable', '0.0')))
        self.inter_dcoeff.setText(str(fct.get('dCoeff', '3.3')))
        self.inter_min_parcels.setText(str(fct.get('minParticlesPerParcel', '')))
        self.inter_ubar_star.setText(str(fct.get('ubarStar', '')))
        self.inter_delta_by_r1.setText(str(fct.get('deltaByR1Min', '')))
        self.inter_patch_radii.setText(str(fct.get('patchRadii', '')))
        self.inter_parcel_dist.setText(str(fct.get('parcelDistribution', '')))
        self._loadParcelDistribution()  # GAP-V05-49
        self.cloud_transfer_only_check.setChecked(bool(fct.get('transferOnly', False)))

        fvt = inter.get('filmVoFTransfer', {})
        self.vof_transfer_check.setChecked(fvt.get('enabled', False))
        self.vof_region_combo.setCurrentText(fvt.get('targetVoFRegion', 'fluid'))
        self.vof_phase_combo.setCurrentText(fvt.get('targetPhase', 'liquid'))
        self.vof_delta_factor.setText(str(fvt.get('deltaFactorToVoF', '1.0')))
        self.vof_alpha_to_vof.setText(str(fvt.get('alphaToVoF', '0.5')))
        self.vof_transfer_rate_coeff.setText(str(fvt.get('transferRateCoeff', '0.1')))

        # Numerics
        self._loadStoredNumerics()
        self._selectPresetMatchingStored()
        self._loadBoundaryTable()

        # Visual state
        self._selectModeCardFromState()
        self._highlightCard(self._currentModeIndex())
        self._updateSolverPreview()
        self._updateSolverSummary()
        self._updateThermalCard()
        self._refreshPreview()

    def _syncEjectionRows(self, *_):
        # fv_models_film.py:35-54 (OpenFOAM 13 dripping.C, BrunDripping.C, curvatureSeparation.C):
        # deltaStable is read by the three ejection models, dCoeff by BrunDripping only.
        model = self.ejection_combo.currentText()
        layout = self.inter_delta_stable.parentWidget().layout()
        layout.setRowVisible(self.inter_delta_stable, model != 'none')
        layout.setRowVisible(self.inter_dcoeff, model == 'BrunDripping')

    def _currentModeIndex(self) -> int:
        enabled = self.enable_checkbox.isChecked()
        if not enabled:
            return 0
        module   = self.module_combo.currentData()
        coupling = self.coupling_combo.currentData()
        mesh     = self.mesh_mode_combo.currentData() if hasattr(self, 'mesh_mode_combo') else 'existing'
        if mesh == 'generate':
            return 4
        if module == 'film' and coupling != 'coupled' and not RegionDB.isMultiRegion():
            return 5
        if module == 'film':
            return 3
        if coupling == 'coupled':
            return 2
        return 1

    def _writeParamsToDb(self):
        module, out = self.module_combo.currentData(), {}   # S1-6 D: the sections models.film.save takes
        out['params'] = dict({
            'enabled': True,
            'solverModule': module,
            'couplingMode': _derivedCoupling(),   # FF-0190: follows the region count
            'filmRegionName': self.film_region_name.text(),
            'sourcePatches': self.source_patches.text(),
            'filmWallPatches': self.film_wall_patches.text(),
            'filmSurfacePatches': self.film_surface_patches.text(),
            'meshMode': self.mesh_mode_combo.currentData(),
            'nLayers': int(self.extrude_layers.text() or 1),
            'thickness': float(self.extrude_thickness.text() or 1e-4),
            **self._createdPatchParams(),   # FILM-F5
        })
        out['fields'] = dict({
            'delta': float(self.field_delta.text() or 1e-4),
            'U': {
                'x': float(self.field_u_x.text() or 0.0),
                'y': float(self.field_u_y.text() or 0.0),
                'z': float(self.field_u_z.text() or 0.0),
            },
            'p': float(self.field_p.text() or 0.0),
            'alpha': float(self.field_alpha.text() or 1.0),
        })
        out['thermal'] = dict({
            'enabled': (module == 'film'),
            'temperature': float(self.field_t.text() or 300.0),
        })
        out['material'] = dict({
            'materialID': self.material_combo.currentData() or '',
            'surfaceTension': float(self.mat_surface_tension.text() or 0.07),
            'thermoType_type': self.thermo_type_combo.currentText(),
            'thermoType_mixture': self.thermo_mixture_combo.currentText(),
            'thermoType_properties': self.thermo_properties_combo.currentText(),
            'thermoType_energy': self.thermo_energy_combo.currentText(),
            'species': self.species_combo.currentText(),
            'deltaWet': float(self.delta_wet_edit.text() or 1e-8),
            'surfaceTensionModel': self.surface_tension_model_combo.currentData() or 'constant',
            **({'surfaceTensionFunction': self.surface_tension_function.toFunction1()}  # DFX-E12
               if self.surface_tension_model_combo.currentData() == 'temperatureDependent' else {})})
        # DFX-E10: density and the sigma temperature-field name are not saved:
        # neither is written for v13 (stored leaves stay loadable).
        out['interactions'] = dict({
            'filmCloudTransfer': {
                'enabled': self.cloud_transfer_check.isChecked(),
                'targetCloudRegion': self.cloud_region_combo.currentText(),
                'ejectionModel': self.ejection_combo.currentText(),
                'deltaStable': float(self.inter_delta_stable.text() or 0.0),
                'dCoeff': float(self.inter_dcoeff.text() or 3.3),
                'minParticlesPerParcel': self.inter_min_parcels.text().strip(),
                'ubarStar': self.inter_ubar_star.text().strip(),
                'deltaByR1Min': self.inter_delta_by_r1.text().strip(),
                'patchRadii': self.inter_patch_radii.text().strip(),
                'parcelDistribution': self._parcelDistributionText(),  # GAP-V05-49
                'transferOnly': self.cloud_transfer_only_check.isChecked(),
            },
            'filmVoFTransfer': {
                'enabled': self.vof_transfer_check.isChecked(),
                'targetVoFRegion': self.vof_region_combo.currentText(),
                'targetPhase': self.vof_phase_combo.currentText(),
                'deltaFactorToVoF': float(self.vof_delta_factor.text() or 1.0),
                'alphaToVoF': float(self.vof_alpha_to_vof.text() or 0.5),
                'transferRateCoeff': float(self.vof_transfer_rate_coeff.text() or 0.1),
            },
        })
        schemes_str, solution_str = self._saveNumericsTable()
        out['numerics'] = dict({
            'maxCo': float(self.num_max_co.text() or 1.0),
            'maxDeltaT': float(self.num_max_deltat.text() or 1.0),
            'nOuterCorrectors': int(self.num_outer_correctors.text() or 1),
            'nCorrectors': int(self.num_correctors.text() or 1),
            'nNonOrthogonalCorrectors': int(self.num_non_ortho.text() or 0),
            'schemes': schemes_str,
            'solution': solution_str, 'relaxation': self._numerics_relax,
        }); self._filmSections = out; return out

    def _accept(self):
        db = _FilmSettings()   # S1-6 D: collects what models.film.save stores
        enabled  = self.enable_checkbox.isChecked()
        module   = self.module_combo.currentData()
        model_str = "off" if not enabled else (
            "thermal" if module == "film" else "isothermal")
        if self._refusesModeForRegions(enabled):  # FA-A42-7, FA-A40-12
            return
        _mat_err = self._materialError()  # DFX-E12
        if _mat_err:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, self.tr("Film Material"), _mat_err)
            return
        _lam_err = self._filmLaminarError() or self._parcelDistributionError()  # GAP-V05-40..44, GAP-V05-49
        if _lam_err:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, self.tr("Film Laminar Model"), _lam_err)
            return
        from foamflow.openfoam.raw_dict_text import raw_dict_problem  # FA-A64-1: refused at entry
        if problem := raw_dict_problem(self.film_raw_overrides_edit.text()):
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, self.tr("Raw Overrides"), self.tr("Raw overrides: {0}.").format(problem))
            return
        try:
            with db.collecting():
                db.model = model_str

                FILM = '/models/filmModels'
                def _fset(xp, value):
                    try:
                        db.setValue(xp, str(value))
                    except LookupError:
                        raise  # FA-A56-13: a missing leaf is a save error, not a silent skip
                _fset(f'{FILM}/region/extrudeModel',
                      self.extrude_model_combo.currentData())
                _fset(f'{FILM}/momentumTransport/simulationType',
                      self.film_sim_type_combo.currentData())
                db.laminar(self.film_laminar_model_combo.currentData(), self._filmLaminarCoeffs())  # GAP-V05-40..44
                _fset(f'{FILM}/thermal/thermophysicalTransportModel',
                      self.film_ttm_edit.text() or 'none')
                _fset(f'{FILM}/isothermal/filmPatch', self.film_patch_edit.text())
                _fset(f'{FILM}/expert/rawOverrides', self.film_raw_overrides_edit.text())

                if enabled:
                    db.sections = self._writeParamsToDb()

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
                                ('uTheta', 1.0), ('contactAngleTName', 'T'), ('contactAngleTable', ''),
                                ('UValue', {'x': 0.0, 'y': 0.0, 'z': 0.0}),
                                ('TValue', 300.0),
                                ('surfaceVelocity', {'x': 0.0, 'y': 0.0, 'z': 0.0}),
                                ('surfaceVelocityCs', 0.0),
                            ]
                        })
                        db.boundaries.append({'bcid': int(bcid), 'data': data})

            _filmCall('models.film.save', {**db.payload(), 'film_region_name': self._filmRegionName()})
            self.accept()
        except Exception as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self, self.tr("Error"), str(e))

    def _run_extrude_mesh(self):
        """The button: run off the GUI thread's call stack, as a task on the event loop."""
        if getattr(self, '_extrudeBusy', False):
            return
        from foamflow.core_utils import tasks
        tasks.spawn(self._runExtrudeGuarded(), name='film extrusion')

    async def _runExtrudeGuarded(self):
        self._extrudeBusy = True
        self.run_extrude_btn.setEnabled(False)
        try:
            await self.runExtrudeNow()
        finally:
            self._extrudeBusy = False
            self.run_extrude_btn.setEnabled(True)

    async def runExtrudeNow(self):
        """GAP-V03-72: write system/<region>/extrudeToRegionMeshDict, run OpenFOAM 13
        extrudeToRegionMesh -region <primary> (multiRegion/film/cylinder/Allrun:9) through the
        mesh-repair runner, then reload the mesh like any mesh changed on disk.  Awaitable so
        tests drive it without qasync; the runner, console and reload are injectable."""
        from PySide6.QtWidgets import QMessageBox
        from foamflow.services import film_extrude as fe
        from foamflow.openfoam.file_system import FileSystem
        db = coredb.CoreDB()
        try:
            regions = list(db.getRegions())
        except Exception:   # noqa: BLE001 - no project: refused as "no mesh"
            regions = []
        source = '' if regions == [''] else (self.primary_region_name.currentText() or '').strip()
        patchNames = ([name for _, name, _ in db.getBoundaryConditions(source)]
                      if source in regions else [])
        request = fe.ExtrudeRequest(
            case=FileSystem.caseRoot(), sourceRegion=source,
            filmRegion=(self.film_region_name.text() or '').strip(),
            patches=tuple(fe.parsePatches(self.source_patches.text())),
            nLayers=self.extrude_layers.text(), thickness=self.extrude_thickness.text(),
            startTime=_startTime())
        # FILM-F5: the created patches, as the dict writer reads them back
        created = self._createdPatchParams()
        request.direction = created['extrudeDirection']
        request.wallNames = fe.parsePatchMap(created['filmWallPatchNames'])
        request.topTypes = fe.parsePatchMap(created['topPatchTypes'])
        request.topNames = fe.parsePatchMap(created['topPatchNames'])

        def writeDict():
            # S1-6 D: models.film.extrude_settings.save stores the settings and
            # writes system/<source>/extrudeToRegionMeshDict from them
            _filmCall('models.film.extrude_settings.save', {'params': {
                'meshMode': self.mesh_mode_combo.currentData(),
                'nLayers': int(request.nLayers),
                'thickness': float(request.thickness),
                'sourcePatches': self.source_patches.text(),
                'filmRegionName': request.filmRegion,
                **created,
            }, 'source_region': request.sourceRegion})

        resetText = self.tr(
            "After extrudeToRegionMesh has run, FoamFlow reloads the mesh. This resets, "
            "in every region, the material, the boundary conditions, the cell zone "
            "settings and the initial values to their defaults, deletes all monitors and "
            "user-defined scalars, and switches the particle (DPM) model off.")
        if fe.isUnnamedCase(request, regions):
            # FILM-F1: the same question, with the name the unnamed region gets (default fluid)
            if fe.refusal(request, regions, patchNames, checkName=False) is None:
                confirmName = getattr(self, '_extrudeConfirmName', None) or self._confirmExtrudeName
                name = confirmName(self.tr(
                    "This case has one unnamed region. Before the extrusion, FoamFlow makes it a "
                    "two-region case: the region gets the name below, and its mesh moves from "
                    "constant/polyMesh to constant/<name>/polyMesh (its fields, constant and "
                    "system files move to <time>/<name>, constant/<name> and system/<name> the "
                    "same way). The film becomes the second region.\n\n"
                    "{0}\n\nPrimary region name:").format(resetText), fe.DEFAULT_PRIMARY_REGION)
                if name is None:
                    self.lastExtrudeResult = fe.ExtrudeResult(
                        status='cancelled', message='Cancelled: nothing was written, moved or run.',
                        argv=request.argv())
                    return self.lastExtrudeResult
                request.primaryName = (name or '').strip() or fe.DEFAULT_PRIMARY_REGION
        # FILM-F2: the reload after a success rebuilds the regions (PolyMeshLoader
        # ._clearForNewMesh + RegionService.replace); ask first. Cancel: nothing written or run.
        elif fe.refusal(request, regions, patchNames) is None:
            confirm = getattr(self, '_extrudeConfirm', None) or self._confirmExtrudeReset
            if not confirm(self.tr("{0}\n\nRun the extrusion?").format(resetText)):
                self.lastExtrudeResult = fe.ExtrudeResult(
                    status='cancelled', message='Cancelled: nothing was written or run.',
                    argv=request.argv())
                return self.lastExtrudeResult

        from foamflow.mesh import mesh_change
        console = getattr(self, '_extrudeConsole', None) or mesh_change._console
        res = await fe.runExtrude(request, regions, patchNames,
                                  getattr(self, '_extrudeRunner', None), console, writeDict)
        self.lastExtrudeResult = res
        if not res.ok:
            QMessageBox.warning(self, self.tr("Mesh extrusion"), res.message)
            return res
        if source != request.sourceRegion:
            # FILM-F1: settings kept outside /regions follow the region to its new name
            _carryUnnamedRegionTo(request.sourceRegion)
            self.primary_region_name.setCurrentText(request.sourceRegion)
        reload = getattr(self, '_extrudeReload', None) or mesh_change.publishMeshChangeOnDisk
        try:
            await reload('film extrusion')
        except Exception as e:   # noqa: BLE001 - the region is on disk; tell how to see it
            QMessageBox.warning(
                self, self.tr("Mesh extrusion"),
                self.tr("The film region was created, but the mesh could not be reloaded ({0}). "
                        "Reopen the project to load it.").format(e))
            return res
        try:
            self._applyFilmPatchDefaults(request.filmRegion)   # FILM-F5
        except Exception:   # noqa: BLE001 - the user can still set the film BCs by hand
            logging.getLogger(__name__).warning('film patch defaults not set', exc_info=True)
        try:
            self._populateRegionPickers(); self._applyRegionCountToCards()   # FF-0190
            self._loadBoundaryTable()
        except Exception:   # noqa: BLE001 - the tables refresh when the dialog reopens
            logging.getLogger(__name__).debug('film tables not refreshed', exc_info=True)
        from foamflow.view.widgets.notice import showNotice
        showNotice(self, self.tr("Mesh extrusion"), res.message)
        return res

    def _confirmExtrudeReset(self, text):
        """FILM-F2: Yes / Cancel before the extrusion run; Cancel is the default."""
        from PySide6.QtWidgets import QMessageBox
        answer = QMessageBox.question(
            self, self.tr("Mesh extrusion"), text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        return answer == QMessageBox.StandardButton.Yes

    def _confirmExtrudeName(self, text, default):
        """FILM-F1: the FILM-F2 question for an unnamed region, with its name to edit (OK runs,
        Cancel returns None and nothing is written)."""
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, self.tr("Mesh extrusion"), text, text=default)
        return name if ok else None

    # -- FILM-F5: the patches extrudeToRegionMesh creates ---------------------
    # extrudeToRegionMesh.C:556-728; the choices are film_extrude.OUTWARD / INTO_PRIMARY
    # with the types each allows (FILM_WALL_TYPE, TOP_TYPES).

    _CP_SOURCE, _CP_WALL_TYPE, _CP_WALL_NAME, _CP_TOP_TYPE, _CP_TOP_NAME = range(5)

    def _buildCreatedPatchRows(self, form):
        from foamflow.services import film_extrude as fe
        self._createdPatchValues = {'wallNames': {}, 'topTypes': {}, 'topNames': {}}
        self.extrude_direction_combo = QComboBox()
        self.extrude_direction_combo.setObjectName('extrude_direction_combo')
        self.extrude_direction_combo.addItem(
            self.tr("Outward (adds mapped walls to the primary mesh)"), fe.OUTWARD)
        self.extrude_direction_combo.addItem(
            self.tr("Into the primary region (source patches are mappedExtrudedWall)"),
            fe.INTO_PRIMARY)
        self.extrude_direction_combo.setToolTip(self.tr(
            'OpenFOAM: extrudeToRegionMeshDict → adaptMesh yes (outward) or intrude yes, '
            'adaptMesh no (into the primary region)'))
        self.extrude_direction_combo.currentIndexChanged.connect(self._refreshCreatedPatchRows)
        form.addRow(self.tr("Extrude Direction:"), self.extrude_direction_combo)

        self.created_patches_table = QTableWidget(0, 5)
        self.created_patches_table.setObjectName('created_patches_table')
        self.created_patches_table.setHorizontalHeaderLabels([
            self.tr("Source Patch"), self.tr("Film Wall Type"), self.tr("Film Wall Name"),
            self.tr("Top Patch Type"), self.tr("Top Patch Name")])
        self.created_patches_table.verticalHeader().setVisible(False)
        self.created_patches_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)
        self.created_patches_table.setToolTip(self.tr(
            'OpenFOAM: extrudeToRegionMeshDict → regionPatchTypes, regionPatchNames, '
            'regionOppositePatchTypes, regionOppositePatchNames (one entry per source patch). '
            'An empty name is the name extrudeToRegionMesh gives the patch.'))
        form.addRow(self.tr("Created Patches:"), self.created_patches_table)
        self.source_patches.textChanged.connect(self._refreshCreatedPatchRows)
        self._refreshCreatedPatchRows()

    def _createdPatchDirection(self):
        from foamflow.services import film_extrude as fe
        return self.extrude_direction_combo.currentData() or fe.OUTWARD

    def _refreshCreatedPatchRows(self, *_):
        from foamflow.services import film_extrude as fe
        table = self.created_patches_table
        direction = self._createdPatchDirection()
        values = self._createdPatchValues
        film = (self.film_region_name.text() if hasattr(self, 'film_region_name') else '') \
            .strip() or fe.DEFAULT_FILM_REGION
        primary = (self.primary_region_name.currentText()
                   if hasattr(self, 'primary_region_name') else '').strip() \
            or fe.DEFAULT_PRIMARY_REGION
        patches = fe.parsePatches(self.source_patches.text())
        table.setRowCount(len(patches))
        for row, patch in enumerate(patches):
            for col, text in ((self._CP_SOURCE, patch),
                              (self._CP_WALL_TYPE, fe.FILM_WALL_TYPE[direction])):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(row, col, item)
            for col, key, default in (
                    (self._CP_WALL_NAME, 'wallNames', fe.defaultFilmWallName(film, primary, patch)),
                    (self._CP_TOP_NAME, 'topNames', fe.defaultTopName(patch))):
                edit = QLineEdit(values[key].get(patch, ''))
                edit.setPlaceholderText(default)
                edit.textChanged.connect(
                    lambda text, k=key, p=patch: values[k].__setitem__(p, text.strip()))
                table.setCellWidget(row, col, edit)
            combo = QComboBox(objectName=f'filmCreatedTopType_{patch}')
            for type_ in fe.TOP_TYPES[direction]:
                combo.addItem(type_, type_)
            combo.setCurrentIndex(max(0, combo.findData(values['topTypes'].get(patch))))
            combo.currentIndexChanged.connect(
                lambda _i, c=combo, p=patch: values['topTypes'].__setitem__(p, c.currentData()))
            table.setCellWidget(row, self._CP_TOP_TYPE, combo)

    def _createdPatchParams(self):
        """The stored form of the table (ModelsDB film params): only what differs from
        extrudeToRegionMesh's defaults, for the patches now listed."""
        from foamflow.services import film_extrude as fe
        direction = self._createdPatchDirection()
        patches = fe.parsePatches(self.source_patches.text())
        values = self._createdPatchValues
        tops = fe.TOP_TYPES[direction]
        pick = lambda d, keep=lambda v: True: {  # noqa: E731
            p: d[p] for p in patches if d.get(p) and keep(d[p])}
        return {
            'extrudeDirection': direction,
            'filmWallPatchNames': fe.formatPatchMap(pick(values['wallNames'])),
            'topPatchTypes': fe.formatPatchMap(
                pick(values['topTypes'], lambda v: v in tops and v != tops[0])),
            'topPatchNames': fe.formatPatchMap(pick(values['topNames'])),
        }

    def _loadCreatedPatchParams(self, params):
        from foamflow.services import film_extrude as fe
        self._createdPatchValues = {
            'wallNames': fe.parsePatchMap(params.get('filmWallPatchNames', '')),
            'topTypes': fe.parsePatchMap(params.get('topPatchTypes', '')),
            'topNames': fe.parsePatchMap(params.get('topPatchNames', '')),
        }
        idx = self.extrude_direction_combo.findData(params.get('extrudeDirection', fe.OUTWARD))
        self.extrude_direction_combo.blockSignals(True)
        self.extrude_direction_combo.setCurrentIndex(max(0, idx))
        self.extrude_direction_combo.blockSignals(False)
        self._refreshCreatedPatchRows()

    def _applyFilmPatchDefaults(self, film):
        """FILM-F5 / F7: after the reload, the film patches get the tutorial defaults of their
        role (film_extrude.filmPatchDefaults); a patch whose film BC is already stored keeps
        the user's values."""
        _filmCall('models.film.patch_defaults.apply', {'film': film})   # S1-6 D (FILM-F7 there)

    def _relaxationText(self, num: dict, var: str, data: dict) -> str:
        """FF-0095: the stored factor for this row, else its default."""
        stored = (num.get('relaxation') or {}).get(var)
        return data['relax'] if stored is None else f'{stored:g}'

    # -- FF-0101: the film region is never its own primary region ------------

    # -- GAP-V05-40..44: film laminar stress model --------------------------
    # filmCompressibleMomentumTransportModels.C:63-79 registers Stokes,
    # generalisedNewtonian, lambdaThixotropic, Maxwell, Giesekus and PTT; the
    # rows follow the material dialog's Stress Model rows (same coefficients).

    def _buildFilmLaminarRows(self, form):
        from foamflow.openfoam.v13 import film_laminar_models as flm
        self.film_laminar_model_combo = QComboBox()
        self.film_laminar_model_combo.setObjectName('film_laminar_model_combo')
        for key, label in flm.MODELS:
            self.film_laminar_model_combo.addItem(self.tr(label), key)
        self.film_laminar_model_combo.setToolTip(
            self.tr('OpenFOAM: <film>/momentumTransport → laminar { model }'))
        form.addRow(self.tr("Laminar Model:"), self.film_laminar_model_combo)

        self.film_laminar_coeffs_group = QGroupBox(self.tr("Laminar Model Coefficients"))
        self.film_laminar_coeffs_group.setObjectName('film_laminar_coeffs_group')
        cf = QFormLayout(self.film_laminar_coeffs_group)
        configure_form_layout(cf, wrap=True)
        self._filmLaminarForm = cf
        self._filmLaminarEdits = {}

        def _row(group, name, label, unit, default):
            e = QLineEdit(default)
            e.setObjectName(f'film_laminar_{group}_{name}'.replace('/', '_'))
            if not default:
                e.setPlaceholderText(self.tr('not written'))
            text = f'{label} [{unit}]:' if unit else f'{label}:'
            cf.addRow(self.tr(text), e)
            self._filmLaminarEdits[(group, name)] = e

        for name, label, unit, default, _req in flm.VISCOELASTIC_COEFFS:
            _row('viscoelastic', name, label, unit, default)
        for name, label, unit, default, _req in flm.THIXOTROPIC_COEFFS:
            _row('thixotropic', name, label, unit, default)
        self.film_gn_viscosity_combo = QComboBox()
        self.film_gn_viscosity_combo.setObjectName('film_gn_viscosity_combo')
        for sub in flm.GN_MODELS:
            self.film_gn_viscosity_combo.addItem(sub, sub)
        cf.addRow(self.tr("Viscosity Model:"), self.film_gn_viscosity_combo)
        for sub, spec in flm.GN_MODELS.items():
            for name, label, unit, default, _req in spec:
                _row(f'generalisedNewtonian/{sub}', name, label, unit, default)
        form.addRow(self.film_laminar_coeffs_group)

        self.film_laminar_model_combo.currentIndexChanged.connect(self._updateFilmLaminarRows)
        self.film_gn_viscosity_combo.currentIndexChanged.connect(self._updateFilmLaminarRows)
        self._updateFilmLaminarRows()

    def _updateFilmLaminarRows(self):
        model = self.film_laminar_model_combo.currentData()
        sub = self.film_gn_viscosity_combo.currentData()
        cf = self._filmLaminarForm
        self.film_laminar_coeffs_group.setVisible(model != 'Stokes')
        for (group, name), e in self._filmLaminarEdits.items():
            if group == 'viscoelastic':
                show = model in ('Maxwell', 'Giesekus', 'PTT') and (
                    name not in ('alphaG', 'epsilon')
                    or (name == 'alphaG' and model == 'Giesekus')
                    or (name == 'epsilon' and model == 'PTT'))
            elif group == 'thixotropic':
                show = model == 'lambdaThixotropic'
            else:
                show = model == 'generalisedNewtonian' and group == f'generalisedNewtonian/{sub}'
            cf.setRowVisible(e, show)
        cf.setRowVisible(self.film_gn_viscosity_combo, model == 'generalisedNewtonian')

    def _loadFilmLaminar(self, db):
        from foamflow.openfoam.v13 import film_laminar_models as flm
        idx = self.film_laminar_model_combo.findData(flm.stored_model(db))
        self.film_laminar_model_combo.setCurrentIndex(max(idx, 0))
        c = flm.get_coeffs(db)
        gn = c['generalisedNewtonian']
        idx = self.film_gn_viscosity_combo.findData(gn['viscosityModel'])
        self.film_gn_viscosity_combo.setCurrentIndex(max(idx, 0))
        for (group, name), e in self._filmLaminarEdits.items():
            if group.startswith('generalisedNewtonian/'):
                value = gn[group.split('/', 1)[1]].get(name, '')
            else:
                value = c[group].get(name, '')
            e.setText(value)
        self._updateFilmLaminarRows()

    def _filmLaminarCoeffs(self) -> dict:
        out = {'viscoelastic': {}, 'thixotropic': {},
               'generalisedNewtonian': {'viscosityModel': self.film_gn_viscosity_combo.currentData()}}
        for (group, name), e in self._filmLaminarEdits.items():
            if group.startswith('generalisedNewtonian/'):
                out['generalisedNewtonian'].setdefault(group.split('/', 1)[1], {})[name] = e.text().strip()
            else:
                out[group][name] = e.text().strip()
        return out

    def _filmLaminarError(self) -> str:
        """Refuse a missing or non-numeric coefficient of the chosen model."""
        from foamflow.openfoam.v13 import film_laminar_models as flm
        from foamflow.openfoam.v13.single_phase_stress import parse_modes
        model = self.film_laminar_model_combo.currentData()
        c = self._filmLaminarCoeffs()
        if model in flm.VISCOELASTIC:
            used = {'nuM', 'lambda', {'Giesekus': 'alphaG', 'PTT': 'epsilon'}.get(model)}
            spec = [(n, l, r) for n, l, _u, _d, r in flm.VISCOELASTIC_COEFFS if n in used]
            values = c['viscoelastic']
            for lam, extra in parse_modes(values.get('modes', '')):
                for v in (lam, extra):
                    if v:
                        try:
                            float(v)
                        except ValueError:
                            return self.tr('Modes: "{0}" is not a number.').format(v)
        elif model == 'lambdaThixotropic':
            spec = [(n, l, r) for n, l, _u, _d, r in flm.THIXOTROPIC_COEFFS]
            values = c['thixotropic']
        elif model == 'generalisedNewtonian':
            sub = c['generalisedNewtonian']['viscosityModel']
            spec = [(n, l, r) for n, l, _u, _d, r in flm.GN_MODELS[sub]]
            values = c['generalisedNewtonian'].get(sub, {})
            if values.get('tauStar'):
                spec = [(n, l, r and n != flm._TAUSTAR_REPLACES.get(sub)) for n, l, r in spec]
        else:
            return ''
        for name, label, required in spec:
            v = values.get(name, '')
            if not v:
                if required:
                    return self.tr('{0} is required by the {1} model.').format(label, model)
                continue
            try:
                float(v)
            except ValueError:
                return self.tr('{0}: "{1}" is not a number.').format(label, v)
        return ''

    def _saveFilmLaminar(self, db):
        """S1-6 D: hands the laminar model to the settings collector ``db``
        (``_FilmSettings``); models.film.save stores it."""
        db.laminar(self.film_laminar_model_combo.currentData(), self._filmLaminarCoeffs())

    # -- GAP-V05-49: dripping parcelDistribution as typed rows ---------------
    # dripping.C:60-66 reads subDict("parcelDistribution"), a v13 distribution
    # (distributionNew.C); keys as the DPM injection size distribution writes
    # them (cloud_properties.py _constructSizeDistribution): fixedValue.C:57,
    # uniform.C:75-76, RosinRammler.C:81-84, normal.C:87-90,
    # exponential.C:80-82, Q from distribution.C:85 (not read by fixedValue).
    _PARCEL_DIST_KEYS = {
        'fixedValue': ('value',),
        'uniform': ('min', 'max'),
        'RosinRammler': ('min', 'max', 'd', 'n'),
        'normal': ('min', 'max', 'mu', 'sigma'),
        'exponential': ('min', 'max', 'lambda'),
    }
    _PARCEL_DIST_LABELS = {
        'value': ('Diameter', 'm'), 'min': ('Minimum diameter', 'm'),
        'max': ('Maximum diameter', 'm'), 'd': ('Characteristic diameter d', 'm'),
        'n': ('Spread n', '-'), 'mu': ('Mean diameter mu', 'm'),
        'sigma': ('Standard deviation sigma', 'm'), 'lambda': ('Rate lambda', '-'),
    }
    _PARCEL_DIST_DEFAULTS = {  # tutorials/multiRegion/film/cylinderDripping/constant/film/fvModels:33-41
        'value': '1e-3', 'min': '1e-3', 'max': '2e-3', 'd': '7.5e-05', 'n': '0.5',
        'mu': '1.5e-3', 'sigma': '2.5e-4', 'lambda': '1',
    }

    def _buildParcelDistributionRows(self, form):
        form.setRowVisible(self.inter_parcel_dist, False)  # the stored text is composed from the rows below
        box = QGroupBox(self.tr("Parcel Size Distribution (dripping)"))
        box.setObjectName('parcel_dist_group')
        pf = QFormLayout(box)
        configure_form_layout(pf, wrap=True)
        self._parcelDistForm = pf
        self.parcel_dist_type_combo = QComboBox()
        self.parcel_dist_type_combo.setObjectName('parcel_dist_type_combo')
        for t in self._PARCEL_DIST_KEYS:
            self.parcel_dist_type_combo.addItem(t, t)
        pf.addRow(self.tr("Distribution:"), self.parcel_dist_type_combo)
        self.parcel_dist_q_combo = QComboBox()
        self.parcel_dist_q_combo.setObjectName('parcel_dist_q_combo')
        self.parcel_dist_q_combo.addItem(self.tr("Number weighted (Q 0)"), 0)
        self.parcel_dist_q_combo.addItem(self.tr("Mass weighted (Q 3)"), 3)
        pf.addRow(self.tr("Weighting Q:"), self.parcel_dist_q_combo)
        self._parcelDistEdits = {}
        for key, (label, unit) in self._PARCEL_DIST_LABELS.items():
            e = QLineEdit(self._PARCEL_DIST_DEFAULTS[key])
            e.setObjectName(f'parcel_dist_{key}')
            pf.addRow(self.tr('{0} [{1}]:').format(label, unit), e)
            self._parcelDistEdits[key] = e
        self._parcelDistStored = None   # a stored dict of a type the rows do not offer
        form.addRow(box)
        self._parcelDistBox = box
        self.parcel_dist_type_combo.currentIndexChanged.connect(self._updateParcelDistributionRows)
        self.ejection_combo.currentIndexChanged.connect(self._updateParcelDistributionRows)
        self._updateParcelDistributionRows()

    def _updateParcelDistributionRows(self):
        kind = self.parcel_dist_type_combo.currentData()
        self._parcelDistBox.setVisible(self.ejection_combo.currentText() == 'dripping')
        keys = self._PARCEL_DIST_KEYS.get(kind, ())
        for key, e in self._parcelDistEdits.items():
            self._parcelDistForm.setRowVisible(e, key in keys)
        self._parcelDistForm.setRowVisible(self.parcel_dist_q_combo,
                                           kind in self._PARCEL_DIST_KEYS and kind != 'fixedValue')

    def _loadParcelDistribution(self):
        import yaml
        text = self.inter_parcel_dist.text().strip()
        try:
            d = yaml.safe_load(text) if text else None
        except yaml.YAMLError:
            d = None
        if not isinstance(d, dict):
            return
        kind = str(d.get('type', ''))
        if kind not in self._PARCEL_DIST_KEYS:
            # a type these rows do not offer (e.g. tabulatedDensity typed earlier): kept as stored
            self._parcelDistStored = text
            self.parcel_dist_type_combo.addItem(self.tr('{0} (stored)').format(kind), '__stored__')
            self.parcel_dist_type_combo.setCurrentIndex(self.parcel_dist_type_combo.count() - 1)
            return
        self.parcel_dist_type_combo.setCurrentIndex(self.parcel_dist_type_combo.findData(kind))
        q = self.parcel_dist_q_combo.findData(3 if str(d.get('Q', 0)) in ('3', '3.0') else 0)
        self.parcel_dist_q_combo.setCurrentIndex(max(q, 0))
        aliases = {'min': 'minValue', 'max': 'maxValue', 'mu': 'expectation'}  # lookupBackwardsCompatible
        for key in self._PARCEL_DIST_KEYS[kind]:
            v = d.get(key, d.get(aliases.get(key, key)))
            if v is not None:
                self._parcelDistEdits[key].setText(str(v))
        self._updateParcelDistributionRows()

    def _parcelDistributionError(self) -> str:
        if self.ejection_combo.currentText() != 'dripping':
            return ''
        kind = self.parcel_dist_type_combo.currentData()
        for key in self._PARCEL_DIST_KEYS.get(kind, ()):
            v = self._parcelDistEdits[key].text().strip()
            try:
                float(v)
            except ValueError:
                return self.tr('Parcel size distribution: {0} "{1}" is not a number.').format(
                    self._PARCEL_DIST_LABELS[key][0], v)
        return ''

    def _parcelDistributionText(self) -> str:
        """The parcelDistribution YAML mapping the writer reads (fv_models_film.py)."""
        import yaml
        kind = self.parcel_dist_type_combo.currentData()
        if kind == '__stored__':
            return self._parcelDistStored or ''
        if self.ejection_combo.currentText() != 'dripping' and not self.inter_parcel_dist.text().strip():
            return ''
        d = {'type': kind}
        if kind != 'fixedValue':
            d['Q'] = int(self.parcel_dist_q_combo.currentData())
        for key in self._PARCEL_DIST_KEYS[kind]:
            v = self._parcelDistEdits[key].text().strip()
            try:
                d[key] = float(v)
            except ValueError:
                d[key] = v
        return yaml.safe_dump(d, default_flow_style=True, sort_keys=False).strip()

    def _filmRegionName(self):
        """The film region's name as the dialog currently has it (FF-0101)."""
        name = ''
        if hasattr(self, 'film_region_name'):
            name = (self.film_region_name.text() or '').strip()
        if not name:
            try:
                name = ModelsDB.getFilmParams().get('filmRegionName') or ''
            except (LookupError, ValueError, TypeError):
                # No project open, or no film node yet: an empty name means
                # "nothing to exclude", which is correct.
                name = ''
        return name

    def _primaryCandidates(self, regions):
        """The regions the primary-region picker may offer. Naming the film
        region as its own primary is self-referential, and the BC writers
        used to put the solid region into the film branch because of it."""
        film_name = self._filmRegionName()
        return [r for r in regions if not (film_name and r == film_name)]

    def _refusesModeForRegions(self, enabled):
        """FA-A42-7: a coupled film needs a primary region (foamMultiRun
        regionSolvers, regionSolvers.C:36-62). FA-A40-12: Off on a case that
        still holds the film mesh region would solve that region as a fluid."""
        from PySide6.QtWidgets import QMessageBox
        multi = RegionDB.isMultiRegion()
        # FF-0190: the coupling is no longer a choice. It is derived from the region
        # count (_derivedCoupling): foamMultiRun solves every region of a
        # multi-region case together (regionSolvers.C:32-48) and a single-region
        # case runs foamRun on its one mesh (foamRun.C:106). The Coupled cards are
        # not offered on a single-region case, so a coupled film without a primary
        # region cannot be stored and there is nothing to refuse here.
        if not enabled and multi and ModelsDB.isFilmModelOn():
            film_name = self._filmRegionName() or 'film'
            if film_name in coredb.CoreDB().getRegions():
                QMessageBox.warning(
                    self, self.tr("Thin Film"),
                    self.tr("The case still has the film region \"{0}\". With the film "
                            "Off it would be solved as a fluid region. Keep a film mode, "
                            "or remove the film region from the mesh first.").format(film_name))
                return True
        return False

    def _refusesFilmAsPrimary(self):
        """Refuse, rather than store, a primary region that is the film. The
        combo is editable and an older project can already carry the value,
        so dropping the item from the list is not enough on its own. The
        message names BOTH controls: either may be the one to change."""
        film_name = self._filmRegionName()
        primary = (self.primary_region_name.currentText() or '').strip()
        if not (film_name and primary == film_name):
            return False
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(
            self, self.tr("Primary Region"),
            self.tr("The primary region cannot be the film region "
                    "(\"{0}\"). Choose the region the film sits on, "
                    "or change the Film Region Name.").format(film_name))
        return True

def _startTime():
    """FILM-F1: the start time whose fields move with an unnamed region ('0' without a project)."""
    try:
        from foamflow.coredb.run_calculation_db import RunCalculationDB
        return RunCalculationDB.getStartTime()
    except Exception:   # noqa: BLE001 - no project: the fields are in 0
        return '0'


def _carryUnnamedRegionTo(name):
    """FILM-F1: the unnamed region's stored settings that the mesh reload keeps (they live
    outside /regions, which the reload rebuilds) follow the region to ``name``: the
    solidification / melting entries and the film's primary region name."""
    _filmCall('models.film.region.carry', {'name': name})   # S1-6 D


def _filmRegionForTable(db, film_reg):
    """LWB-083 / WB-026 / WB-243..246 (t022 rivuletPanel).

    A standalone film case has ONE region and it is the film whatever it is
    called -- the rule the BC writers apply (ModelsDB.isFilmRegion) -- so its
    patches are the film's. Matching only the Film Region Name (default
    'film') against the case regions left the Boundaries table empty, and the
    writers then fell back to noSlip / zeroGradient / calculated.
    """
    regions = db.getRegions()
    if film_reg not in regions and len(regions) == 1:
        return regions[0]
    return film_reg


def _presetSigma(mid):
    """DFX-E11: the preset's own constant sigma (its stored liquidProperties
    `sigma`, liquid.C:65-79) as text, else None: a starting value only."""
    if not mid:
        return None
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.openfoam.constant.liquid_properties import storedSpecs
    try:
        spec = storedSpecs(CoreDBReader(), MaterialDB.getXPath(mid)).get('sigma')
    except (LookupError, TypeError, ValueError):
        return None
    if spec and spec.get('type') == 'constant' and str(spec.get('value') or '').strip():
        return str(spec['value']).strip()
    return None


def _presetLiquid(mid):
    """WB-070 follow-up: (density, dynamic viscosity) of a preset film material at
    the case's initial state. MaterialDB.getDensity/getViscosity/getSurfaceTension
    do not exist (every preset pick raised AttributeError), and T = 0 K divided by
    zero for a perfectGas material."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.region_db import RegionDB
    from foamflow.openfoam.constant.case_density import case_density
    db = CoreDBReader()
    try:
        t = float(db.getValue(RegionDB.getXPath('') + '/initialization/initialValues/temperature'))
    except (LookupError, ValueError, TypeError):
        t = 300.0
    return case_density(db, '', mid), db.getViscosity([(mid, 1)], t if t > 0 else 300.0)


def _resetTable(table, rows):
    """A2-09 P3: drop the previous fill's items and cell widgets, then size the
    table. ``setRowCount`` alone keeps them on every row that stays."""
    table.clearContents()
    table.setRowCount(rows)


def _meshPatchTypes(region):
    """FILM-F8: {patch: type} of the region's polyMesh/boundary; {} with no case or file."""
    from foamflow.services import film_extrude as fe
    try:
        from foamflow.openfoam.file_system import FileSystem
        return fe.meshPatchTypes(FileSystem.caseRoot(), region)
    except Exception:   # no open case (unit tests, a new project)
        return {}


def _meshPatchType(bcid):
    """FILM-F8: the mesh type of one boundary, '' when it cannot be read."""
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        name = BoundaryDB.getBoundaryName(bcid)
        return _meshPatchTypes(BoundaryDB.getBoundaryRegion(bcid)).get(name, '')
    except Exception:
        return ''


def _derivedCoupling():
    """FF-0190: the film's coupling follows the region count. foamMultiRun solves every
    region a multi-region case lists, the film with its primary (regionSolvers.C:32-48;
    the film's mapped patches read the neighbour region's mesh, mappedPatchBaseBase.C:188-193),
    and a single-region case runs foamRun on its one mesh (foamRun.C:106-109). A
    standalone film inside a multi-region case is not a set-up OpenFOAM 13 runs."""
    try:
        return 'coupled' if RegionDB.isMultiRegion() else 'standalone'
    except Exception:
        return 'standalone'


def _cardsForRegionCount(multi):
    """FF-0190: the mode cards offered for the case's region count. Single region:
    Off, Isothermal Standalone, Generated Film-Region Mesh, Thermal Standalone.
    Multi-region: Off, Isothermal Coupled, Thermal Coupled, Generated Film-Region Mesh."""
    return (0, 2, 3, 4) if multi else (0, 1, 4, 5)


def _applyRegionCountToCards(self):
    """FF-0190: after the extrusion turned a single-region case into a multi-region one
    (FILM-F1), offer the cards of the new count and re-derive the coupling."""
    multi = RegionDB.isMultiRegion()
    for i, (card, _radio) in enumerate(self._mode_cards):
        card.setVisible(i in _cardsForRegionCount(multi))
    self.coupling_combo.blockSignals(True)
    self.coupling_combo.setCurrentIndex(max(0, self.coupling_combo.findData(_derivedCoupling())))
    self.coupling_combo.blockSignals(False)
    self._selectModeCardFromState()
    self._updateSolverSummary()


FilmDialog._applyRegionCountToCards = _applyRegionCountToCards


# ---------------------------------------------------------------------------- S1-6 part D
class _FilmSettings:
    """What FilmDialog._accept stores, collected for models.film.save: the
    model, the leaves under /models/filmModels (by relative path), the laminar
    model, the sections and the film BC rows."""
    def __init__(self):
        self.model, self.settings, self.sections, self.boundaries = 'off', {}, {}, []

    def collecting(self):
        from contextlib import nullcontext
        return nullcontext(self)

    def setValue(self, xpath, value):
        self.settings[xpath.split('/models/filmModels/', 1)[1]] = value

    def laminar(self, model, coeffs):
        self.settings['laminarModel'], self.settings['laminarCoeffs'] = model, coeffs

    def payload(self):
        return {'model': self.model, 'settings': self.settings, **_filmPlain(self.sections),
                'boundaries': self.boundaries}


def _filmPlain(sections):
    from foamflow.commands.models.film import sections_to_plain
    return sections_to_plain(sections or {})


def _filmCall(op_id, params):
    """session().call; a command error re-raises what the store raised (its
    own type and sentence), as the dialog showed it before."""
    from foamflow.commands import CommandError, session
    try:
        return session().call(op_id, params)
    except CommandError as err:
        raise (err.cause if err.cause is not None else err)



# -- FF-0324 (step 4, stream S2) ----------------------------------------------
# A number edit of the film BC dialog that does not parse raised ValueError out
# of the film dialog's Configure button (get_data's bare float() after exec()).
# The BC dialog now refuses its OK with the fields named and stays open.
_FILM_BC_NUMBERS = ('delta_value', 'delta_fluctuation_scale', 'delta_alpha', 'contact_angle',
                    'advancing_contact_angle', 'receding_contact_angle', 'g_theta', 'u_theta',
                    'uv_x', 'uv_y', 'uv_z', 't_value', 'sv_x', 'sv_y', 'sv_z', 'sv_cs')


def _filmBoundaryNumberProblems(dialog) -> list:
    out = []
    layout = dialog.layout()
    for attr in _FILM_BC_NUMBERS:
        edit = getattr(dialog, attr, None)
        if edit is None:
            continue
        text = edit.text().strip()
        if not text:
            continue                                    # blank: get_data's default
        try:
            float(text)
        except ValueError:
            label = layout.labelForField(edit) if isinstance(layout, QFormLayout) else None
            name = label.text().rstrip(':') if label is not None and label.text() else attr
            out.append(dialog.tr('{0}: "{1}" is not a number.').format(name, text))
    return out


_filmBoundaryAcceptUnchecked = FilmBoundaryDialog.accept


def _filmBoundaryAcceptChecked(self):
    problems = _filmBoundaryNumberProblems(self)
    if problems:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(self, self.tr('Input Error'), '\n'.join(problems))
        return
    return _filmBoundaryAcceptUnchecked(self)


_filmBoundaryAcceptChecked.__wrapped__ = _filmBoundaryAcceptUnchecked
FilmBoundaryDialog.accept = _filmBoundaryAcceptChecked


# -- FF-0323 (step 4, stream S2) ----------------------------------------------
# An unchanged OK rewrote the film model (60 lines; 241 with a stored model):
# _accept sends every leaf, section and BC row, and the save writes the shown
# defaults. The parameters the OK would send are taken once the dialog has
# loaded (a dry run of _accept that stops at the save and shows no box); an OK
# whose parameters equal them writes nothing and closes the dialog.
class _FilmDryRun(BaseException):
    """Stops the dry run of _accept at its models.film.save call."""

    def __init__(self, params):
        super().__init__('film dry run')
        self.params = params


_FILM_DRY_RUN = False
_FILM_UNCHANGED = None
_filmCallAlways = _filmCall


def _filmSame(a, b) -> bool:
    import json
    try:
        return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return False


def _filmCall(op_id, params):
    if op_id == 'models.film.save':
        if _FILM_DRY_RUN:
            raise _FilmDryRun(params)
        if _FILM_UNCHANGED is not None and _filmSame(params, _FILM_UNCHANGED):
            return None                                 # FF-0323: nothing changed, nothing written
    return _filmCallAlways(op_id, params)


_filmCall.__wrapped__ = _filmCallAlways


def _filmShownParams(dialog):
    """What an OK would send now, or None when the OK would refuse first."""
    global _FILM_DRY_RUN
    from PySide6.QtWidgets import QMessageBox
    kinds = ('warning', 'critical', 'information', 'question')
    saved = {kind: QMessageBox.__dict__.get(kind) for kind in kinds}
    for kind in kinds:
        setattr(QMessageBox, kind, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Cancel))
    _FILM_DRY_RUN = True
    try:
        _filmAcceptWritingAlways(dialog)
    except _FilmDryRun as run:
        return run.params
    except Exception:                                   # noqa: BLE001 - no baseline: the OK writes as before
        logger.debug('film dry run', exc_info=True)
        return None
    finally:
        _FILM_DRY_RUN = False
        for kind, value in saved.items():
            if value is None:
                delattr(QMessageBox, kind)
            else:
                setattr(QMessageBox, kind, value)
    return None


_filmInitWithoutBaseline = FilmDialog.__init__


def _filmInitWithBaseline(self, parent=None):
    _filmInitWithoutBaseline(self, parent)
    sections = getattr(self, '_filmSections', None)
    self._filmShown = _filmShownParams(self)
    if sections is not None:
        self._filmSections = sections


_filmInitWithBaseline.__wrapped__ = _filmInitWithoutBaseline
FilmDialog.__init__ = _filmInitWithBaseline

_filmAcceptWritingAlways = FilmDialog._accept


def _filmAcceptWritingChanges(self):
    global _FILM_UNCHANGED
    _FILM_UNCHANGED = getattr(self, '_filmShown', None)
    try:
        return _filmAcceptWritingAlways(self)
    finally:
        _FILM_UNCHANGED = None


_filmAcceptWritingChanges.__wrapped__ = _filmAcceptWritingAlways
FilmDialog._accept = _filmAcceptWritingChanges


# -- AB1.C2-FIX round 3 G4 / NEW-G2-7 (owner decision 2026-12-07 ~09:05) -------------------------------------
# models.film.save refuses an Isothermal film that couples temperature with a solid region (reason in v13 terms and
# the remedy, commands/models/film.py isothermal_film_solid_refusal). The dialog shows that refusal with one optional
# button, "Switch the film to Thermal film": only that click switches the model, by selecting Thermal Film and
# running the same OK (the same models.film.save, with everything else the dialog shows). Close keeps the refused
# input on screen and changes nothing; if the switched save is refused too, the Isothermal choice is put back.
class _FilmRemedyRefusal(BaseException):
    """Carries the remedy refusal past _accept's generic error box (which catches Exception only)."""

    def __init__(self, error):
        super().__init__(str(error))
        self.error = error


_filmCallBeforeRemedy = _filmCall


def _filmCall(op_id, params):  # noqa: F811
    try:
        return _filmCallBeforeRemedy(op_id, params)
    except Exception as err:                            # noqa: BLE001 - only the remedy refusal is diverted
        from foamflow.coredb.region_solver_rule import ISOTHERMAL_FILM_SOLID_REASON
        details = getattr(err, 'details', None) or {}
        if op_id == 'models.film.save' and details.get('reason') == ISOTHERMAL_FILM_SOLID_REASON \
                and details.get('remedy'):
            raise _FilmRemedyRefusal(err) from err
        raise


_filmCall.__wrapped__ = _filmCallBeforeRemedy


def _filmRemedyBox(parent, message, label):
    """The refusal box: the reason and remedy text, the optional switch button, and Close."""
    from PySide6.QtWidgets import QMessageBox
    box = QMessageBox(QMessageBox.Icon.Warning, parent.tr('Film Model'), message, QMessageBox.StandardButton.Close,
                      parent)
    box.setObjectName('filmIsothermalSolidRefusal')
    switch = box.addButton(parent.tr(label), QMessageBox.ButtonRole.ActionRole)
    switch.setObjectName('filmSwitchToThermalButton')
    box.setDefaultButton(QMessageBox.StandardButton.Close)
    return box, switch


def _filmRemedyExec(box):
    return box.exec()


def _askFilmRemedy(dialog, error) -> bool:
    """Show the refusal; True only when the person clicked the switch button."""
    remedy = (getattr(error, 'details', None) or {}).get('remedy') or {}
    box, switch = _filmRemedyBox(dialog, str(error.message if hasattr(error, 'message') else error),
                                 remedy.get('label', 'Switch the film to Thermal film'))
    _filmRemedyExec(box)
    return box.clickedButton() is switch


_filmAcceptBeforeRemedy = FilmDialog._accept


def _filmAcceptWithRemedy(self):
    try:
        return _filmAcceptBeforeRemedy(self)
    except _FilmRemedyRefusal as refused:
        if not _askFilmRemedy(self, refused.error):
            return None                                 # Close: the refused input stays on screen
    shown = self.module_combo.currentIndex()
    self.module_combo.setCurrentIndex(max(0, self.module_combo.findData('film')))
    self._selectModeCardFromState()
    try:
        _filmAcceptBeforeRemedy(self)
    except _FilmRemedyRefusal as again:                 # cannot happen with Thermal; shown, never swallowed
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(self, self.tr('Error'), str(again.error))
    if self.result() != QDialog.DialogCode.Accepted:    # the switched save was refused: keep the refused input
        self.module_combo.setCurrentIndex(shown)
        self._selectModeCardFromState()
    return None


_filmAcceptWithRemedy.__wrapped__ = _filmAcceptBeforeRemedy
FilmDialog._accept = _filmAcceptWithRemedy


# -- AB1.C2-FIX round 3 G6 / G4-1 (owner decision 2026-12-07 ~11:50) -------------------------------------------
# The fluid-coupling refusal (reason isothermal_film_coupled_to_fluid) carries the same remedy, so the dialog shows
# the same box with the same optional switch button; nothing else changes.
_filmCallBeforeFluidRemedy = _filmCall


def _filmCall(op_id, params):  # noqa: F811
    try:
        return _filmCallBeforeFluidRemedy(op_id, params)
    except _FilmRemedyRefusal:
        raise
    except Exception as err:                            # noqa: BLE001 - only the remedy refusal is diverted
        from foamflow.coredb.region_solver_rule import ISOTHERMAL_FILM_FLUID_REASON
        details = getattr(err, 'details', None) or {}
        if op_id == 'models.film.save' and details.get('reason') == ISOTHERMAL_FILM_FLUID_REASON \
                and details.get('remedy'):
            raise _FilmRemedyRefusal(err) from err
        raise


_filmCall.__wrapped__ = _filmCallBeforeFluidRemedy



# ---- GW.6 (widget decisions models/09_film and models/10_film_boundary, owner-approved 2026-12-07) --------------
# Appended so no cited line moves (FF-H712). Every objectName, field, operation and the save path are unchanged;
# only the presentation moves.
#
# models/10_film_boundary: four groups (Film thickness (delta), Contact angle, Velocity and temperature, Surface
# velocity), plain labels with the unit after the field, the contact-angle model first and only the rows that
# model reads (the T:angle table only for temperatureDependent, temperatureDependentContactAngle.C:55), about
# 560 px wide.
def _fbdUnitRow(self, form, label, field, unit=''):
    holder = QWidget()
    h = QHBoxLayout(holder)
    h.setContentsMargins(0, 0, 0, 0)
    h.addWidget(field, 1)
    if unit:
        h.addWidget(QLabel(unit))
    lbl = QLabel(label)
    form.addRow(lbl, holder)
    self._rowLabels[field] = (lbl, holder)
    return holder


def _fbdVectorRow(self, form, label, prefix, values, unit):
    holder = QWidget()
    h = QHBoxLayout(holder)
    h.setContentsMargins(0, 0, 0, 0)
    edits = []
    for axis in ('x', 'y', 'z'):
        e = QLineEdit(str(values.get(axis, 0.0)))
        e.setObjectName(f'{prefix}_{axis}')
        h.addWidget(QLabel(axis.upper() + ':'))
        h.addWidget(e)
        edits.append(e)
    h.addWidget(QLabel(unit))
    lbl = QLabel(label)
    form.addRow(lbl, holder)
    for e in edits:
        self._rowLabels[e] = (lbl, holder)
    return edits


def _fbdFieldLabel(self, edit) -> str:
    """The visible label of ``edit`` (the OK-time number check names the field by it)."""
    pair = getattr(self, '_rowLabels', {}).get(edit)
    return pair[0].text().rstrip(':') if pair else ''


def _fbdInitUI(self, film_bc, has_t):
    film_bc = film_bc or {}
    self._rowLabels = {}
    outer = QVBoxLayout(self)

    thick = QGroupBox(self.tr('Film thickness (delta)'))
    thick.setObjectName('filmBcThicknessGroup')
    tf = QFormLayout(thick)
    self.delta_value = QLineEdit(str(film_bc.get('deltaValue', 1e-4)))
    self.delta_value.setObjectName('delta_value')
    self._unitRow(tf, self.tr('Value:'), self.delta_value, 'm')
    self.delta_fluctuation_scale = QLineEdit(str(film_bc.get('deltaFluctuationScale', 0.05)))
    self.delta_fluctuation_scale.setObjectName('delta_fluctuation_scale')
    self._unitRow(tf, self.tr('Fluctuation scale:'), self.delta_fluctuation_scale)
    self.delta_alpha = QLineEdit(str(film_bc.get('deltaAlpha', 0.1)))
    self.delta_alpha.setObjectName('delta_alpha')
    self._unitRow(tf, self.tr('Alpha:'), self.delta_alpha)
    outer.addWidget(thick)

    angle = QGroupBox(self.tr('Contact angle'))
    angle.setObjectName('filmBcContactAngleGroup')
    af = QFormLayout(angle)
    self.contact_angle_model = QComboBox()
    self.contact_angle_model.setObjectName('contact_angle_model')
    self.contact_angle_model.addItems(['constant', 'gravitational', 'dynamic', 'temperatureDependent'])
    self.contact_angle_model.setCurrentText(str(film_bc.get('contactAngleModel', 'constant')))
    af.addRow(self.tr('Model:'), self.contact_angle_model)
    self.contact_angle = QLineEdit(str(film_bc.get('contactAngle', 90.0)))
    self.contact_angle.setObjectName('contact_angle')
    self._unitRow(af, self.tr('Contact angle (theta0):'), self.contact_angle, 'deg')
    self.advancing_contact_angle = QLineEdit(str(film_bc.get('advancingContactAngle', 90.0)))
    self.advancing_contact_angle.setObjectName('advancing_contact_angle')
    self._unitRow(af, self.tr('Advancing angle:'), self.advancing_contact_angle, 'deg')
    self.receding_contact_angle = QLineEdit(str(film_bc.get('recedingContactAngle', 90.0)))
    self.receding_contact_angle.setObjectName('receding_contact_angle')
    self._unitRow(af, self.tr('Receding angle:'), self.receding_contact_angle, 'deg')
    self.g_theta = QLineEdit(str(film_bc.get('gTheta', 0.0)))
    self.g_theta.setObjectName('g_theta')
    self._unitRow(af, self.tr('gTheta:'), self.g_theta, 'deg')
    # MA-005: dynamicContactAngle.C:46 (uTheta) / temperatureDependentContactAngle.C:54 (T)
    self.u_theta = QLineEdit(str(film_bc.get('uTheta', 1.0)))
    self.u_theta.setObjectName('u_theta')
    self._unitRow(af, self.tr('uTheta:'), self.u_theta, 'm/s')
    self.contact_angle_t_name = QLineEdit(str(film_bc.get('contactAngleTName', 'T')))
    self.contact_angle_t_name.setObjectName('contact_angle_t_name')
    self._unitRow(af, self.tr('Temperature field:'), self.contact_angle_t_name)
    # FA-A74-6: theta0 of temperatureDependent is a table of T (temperatureDependentContactAngle.C:55)
    self.contact_angle_table = QLineEdit(str(film_bc.get('contactAngleTable', '')))
    self.contact_angle_table.setObjectName('contact_angle_table')
    self.contact_angle_table.setToolTip(
        self.tr('T:angle pairs, e.g. 273:80; 373:60 (empty = Contact Angle constant)'))
    self._unitRow(af, self.tr('T:angle table:'), self.contact_angle_table, 'K:deg')
    outer.addWidget(angle)

    vt = QGroupBox(self.tr('Velocity and temperature'))
    vt.setObjectName('filmBcVelocityTemperatureGroup')
    vf = QFormLayout(vt)
    uv = film_bc.get('UValue', {'x': 0.0, 'y': 0.0, 'z': 0.0})
    self.uv_x, self.uv_y, self.uv_z = self._vectorRow(vf, self.tr('U fixed value:'), 'uv', uv, 'm/s')
    self.t_value = QLineEdit(str(film_bc.get('TValue', 300.0)))
    self.t_value.setObjectName('t_value')
    self.t_value.setEnabled(has_t)
    t_holder = self._unitRow(vf, self.tr('T fixed value:'), self.t_value, 'K')
    self.t_value.setVisible(has_t)                       # FA-A28-17: isothermal film writes 'calculated'
    t_holder.setVisible(has_t)
    self._rowLabels[self.t_value][0].setVisible(has_t)
    outer.addWidget(vt)

    svg = QGroupBox(self.tr('Surface velocity'))
    svg.setObjectName('filmBcSurfaceVelocityGroup')
    sf = QFormLayout(svg)
    sv = film_bc.get('surfaceVelocity', {'x': 0.0, 'y': 0.0, 'z': 0.0})
    self.sv_x, self.sv_y, self.sv_z = self._vectorRow(sf, self.tr('Initial value:'), 'sv', sv, 'm/s')
    # MA-031: filmSurfaceVelocity Cs (v13 default 0; the cylinder tutorials use 0.005)
    self.sv_cs = QLineEdit(str(film_bc.get('surfaceVelocityCs', 0.0)))
    self.sv_cs.setObjectName('sv_cs')
    self.sv_cs.setToolTip(self.tr('filmSurfaceVelocity coefficient Cs (0 = off)'))
    self._unitRow(sf, self.tr('Cs:'), self.sv_cs)
    outer.addWidget(svg)

    outer.addStretch(1)
    self.button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    self.button_box.accepted.connect(self.accept)
    self.button_box.rejected.connect(self.reject)
    outer.addWidget(self.button_box)
    self.contact_angle_model.currentTextChanged.connect(self._showContactAngleInputs)
    self._showContactAngleInputs(self.contact_angle_model.currentText())


def _fbdShowContactAngleInputs(self, model: str):
    shown = self._CONTACT_ANGLE_INPUTS.get(model, ())
    for attr in ('g_theta', 'u_theta', 'advancing_contact_angle',
                 'receding_contact_angle', 'contact_angle_t_name', 'contact_angle_table'):
        w = getattr(self, attr)
        w.setVisible(attr in shown)
        lbl, holder = self._rowLabels[w]
        lbl.setVisible(attr in shown)
        holder.setVisible(attr in shown)


_fbdInitBeforeGw6 = FilmBoundaryDialog.__init__


def _fbdInit(self, parent=None, bc_name="", film_bc=None, has_t=False):
    _fbdInitBeforeGw6(self, parent, bc_name, film_bc, has_t)
    self.resize(560, self.sizeHint().height())


_fbdInit.__wrapped__ = _fbdInitBeforeGw6
FilmBoundaryDialog.__init__ = _fbdInit
FilmBoundaryDialog._unitRow = _fbdUnitRow
FilmBoundaryDialog._vectorRow = _fbdVectorRow
FilmBoundaryDialog.fieldLabel = _fbdFieldLabel
FilmBoundaryDialog._initUI = _fbdInitUI
FilmBoundaryDialog._showContactAngleInputs = _fbdShowContactAngleInputs
FilmBoundaryDialog._CONTACT_ANGLE_INPUTS = dict(FilmBoundaryDialog._CONTACT_ANGLE_INPUTS,
                                                temperatureDependent=('contact_angle_t_name',
                                                                      'contact_angle_table'))
_filmBoundaryNumberProblemsBeforeGw6 = _filmBoundaryNumberProblems


def _filmBoundaryNumberProblems(dialog) -> list:  # noqa: F811 - the grouped rows name their own labels
    out = []
    for attr in _FILM_BC_NUMBERS:
        edit = getattr(dialog, attr, None)
        if edit is None:
            continue
        text = edit.text().strip()
        if not text:
            continue                                    # blank: get_data's default
        try:
            float(text)
        except ValueError:
            name = dialog.fieldLabel(edit) if hasattr(dialog, 'fieldLabel') else ''
            out.append(dialog.tr('{0}: "{1}" is not a number.').format(name or attr, text))
    return out


# models/09_film: the settings tabs are hidden (not greyed) while Configuration Mode = Off, with a one-line hint
# in their place; each mode card is one bordered box (the card's QFrame rule reached its QLabels, which are
# QFrames too); the patch pickers read 'Pick...'; a hint under the patch rows says which rows apply to which
# mesh mode; the Solver Preview row folds into the Solver & Files box (one solver line); '&' in the tab and
# group titles is escaped so it is shown, not taken as a mnemonic.
def _filmCardStyle(active):
    return lambda: (
        f'QFrame#filmModeCard {{ border:1px solid '
        f'{status_colors.primary() if active else status_colors.token("border")}; '
        f'border-radius:4px; '
        f'background:{status_colors.token("bg.elevated") if active else status_colors.token("bg.base")}; }}')


def _filmHighlightCard(self, selected: int):
    for i, (card, _) in enumerate(self._mode_cards):
        card.setObjectName('filmModeCard')
        themedStyle(card, _filmCardStyle(i == selected))


_filmUpdateTabStatesBeforeGw6 = FilmDialog._updateTabStates


def _filmUpdateTabStates(self):
    _filmUpdateTabStatesBeforeGw6(self)
    enabled = self.enable_checkbox.isChecked()
    self.tabs.setVisible(enabled)
    hint = getattr(self, '_offHint', None)
    if hint is not None:
        hint.setVisible(not enabled)


_filmInitBeforeGw6 = FilmDialog.__init__


def _filmInit(self, parent=None):
    _filmInitBeforeGw6(self, parent)
    self.tabs.setTabText(0, self.tr('Model && Region'))
    self.tabs.setTabText(1, self.tr('Fields && Material'))
    self._summary_group.setTitle(self.tr('Solver && Files'))
    # one bordered box per mode card
    selected = self._mode_group.checkedId()
    for card, _radio in self._mode_cards:
        card.setObjectName('filmModeCard')
    self._highlightCard(selected)
    # the solver line is shown once, in the Solver & Files box
    for form in self.findChildren(QFormLayout):
        if form.indexOf(self.solver_preview_label) >= 0:
            form.setRowVisible(self.solver_preview_label, False)
    # labelled pickers
    for btn in self.findChildren(QPushButton, 'buildPatchLineWithBrowseBtn'):
        btn.setText(self.tr('Pick...'))
        btn.setMinimumWidth(0)
        btn.setMaximumWidth(16777215)
    # which patch rows apply to which mesh mode, right under the rows
    fs_row = self.film_surface_patches.parentWidget()
    for form in self.findChildren(QFormLayout):
        idx = form.indexOf(fs_row)
        if idx >= 0:
            row, _role = form.getItemPosition(idx)
            hint = QLabel(self.tr(
                'Source Patches: the walls the film covers (both mesh modes; Generate from wall patches '
                'extrudes them). Film Wall / Film Surface Patches: the film region\'s own patches, for an '
                'existing film mesh; Generate sets their type to filmWall / filmSurface (OpenFOAM 13 finds the film by patch type).'))
            hint.setObjectName('filmPatchRowsHint')
            hint.setWordWrap(True)
            themedStyle(hint, lambda: f'color:{status_colors.muted()};')
            form.insertRow(row + 1, hint)
            break
    # the tabs' place while the mode is Off
    right = self.tabs.parentWidget().layout()
    self._offHint = QLabel(self.tr(
        'Surface film is off. Choose a Configuration Mode on the left to set up the film.'))
    self._offHint.setObjectName('filmOffHint')
    self._offHint.setWordWrap(True)
    self._offHint.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
    themedStyle(self._offHint, lambda: f'color:{status_colors.muted()};')
    right.insertWidget(right.indexOf(self.tabs) + 1, self._offHint, 1)
    self._updateTabStates()


_filmInit.__wrapped__ = _filmInitBeforeGw6
FilmDialog.__init__ = _filmInit
FilmDialog._highlightCard = _filmHighlightCard
FilmDialog._updateTabStates = _filmUpdateTabStates


# Item 24 (owner 2026-12-08), at the tail (FF-H712): Film Wall / Film Surface Patches name the film
# region's own patches (Generate types them filmWall / filmSurface, film_patch_types), so their pickers
# list that region's patches; Source Patches keep the primary region's (FA-A40-14). The names are
# checked by models.film.save on OK (one code path with the API).
_browsePatchBeforeItem24 = FilmDialog._browsePatch
FILM_REGION_PATCH_ROWS = ('film_wall_patches', 'film_surface_patches')


def _browseFilmRegionPatch(self, attr: str):
    if attr not in FILM_REGION_PATCH_ROWS:
        return _browsePatchBeforeItem24(self, attr)
    from foamflow.openfoam.polymesh import film_patch_types as fpt
    from foamflow.view.widgets.patch_picker_dialog import STATUS_OBJECT_NAME
    try:
        regions = list(coredb.CoreDB().getRegions())
    except Exception:   # noqa: BLE001 - no project: the picker shows its own read failure
        return _browsePatchBeforeItem24(self, attr)
    name = self._filmRegionName() or 'film'
    rname = fpt.filmRegion({'filmRegionName': name, 'meshMode': self.mesh_mode_combo.currentData()}, regions)
    line = getattr(self, attr)
    dlg = _PatchPickerDialog(self.tr("Select Film Region Patches"), line.text(), self,
                             regions=[rname] if rname is not None else [])
    if rname is None:
        status = dlg.findChild(QLabel, STATUS_OBJECT_NAME)
        if status is not None:
            status.setText(self.tr('The film region "{0}" is not in the mesh, so it has no patches to pick. '
                                   'Load the mesh that holds the film region, or set the Film Region Name '
                                   'to its name.').format(name))
    if dlg.exec() == QDialog.Accepted:
        line.setText(dlg.selected_patches())


_browseFilmRegionPatch.__wrapped__ = _browsePatchBeforeItem24
FilmDialog._browsePatch = _browseFilmRegionPatch
