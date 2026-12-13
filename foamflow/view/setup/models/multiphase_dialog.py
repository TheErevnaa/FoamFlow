#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtCore import Qt, QSize; from foamflow.view.widgets.layout_items import isEmptySlot  # noqa: E702
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialogButtonBox, QFormLayout,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QRadioButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget, QPushButton, QDialog, QSpinBox, QHeaderView,
    QScrollArea, QListWidget, QAbstractItemView, QPlainTextEdit,
)

from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB, MultiphaseModel
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.surface_tension_db import SurfaceTensionDB
from foamflow.base.constants import Function1Type
from foamflow.openfoam.capability_registry import format_solver_command
from foamflow.openfoam.solver import SolverNotFound, previewSolver
from foamflow.openfoam.v13.multiphase_options import MultiphaseOptionsRegistry
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.model_diagnostics_panel import ModelDiagnosticsPanel
from foamflow.view.widgets.layout_sizing import configure_responsive_tabs
import foamflow.coredb.libdb as xml

# Writers and dialogs
from foamflow.openfoam.constant.phase_properties import PhaseProperties
from foamflow.openfoam.constant.phase_properties_euler import PhasePropertiesEuler
from foamflow.openfoam.constant.phase_properties_drift_flux import PhasePropertiesDriftFlux
from foamflow.openfoam.constant.momentum_transfer import MomentumTransfer
from foamflow.openfoam.constant.heat_transfer import HeatTransfer
from foamflow.openfoam.system.fv_solution import FvSolution
from foamflow.openfoam.system.fv_schemes import FvSchemes
from foamflow.view.setup.models.euler_pair_dialog import EulerPairDialog, set_db_value, MultiphaseCoefficientForm
from foamflow.view.setup.models.DPM.function1_widget import Function1ScalarWidget
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle
from foamflow.view.setup.models.literal_tab_widget import LiteralAmpersandTabWidget
from foamflow.view.setup.models.dialog_fit import fitTable, refitTable


logger = logging.getLogger(__name__)


def _wall_boiling_problems(text):
    """Advisory problems in the wall-boiling YAML stack (SMC-030)."""
    import yaml
    from foamflow.base.fv_models.v13_registry import validate_wall_boiling_entry
    if not (text or '').strip():
        return []
    try:
        entries = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return [f'YAML error: {exc}']
    if not isinstance(entries, list):
        return ['The stack must be a YAML list of models.']
    problems = []
    for entry in entries:
        problems.extend(validate_wall_boiling_entry(entry))
    return problems


def get_xml_text(parent, tag, default=''):
    el = xml.getElement(parent, tag)
    return el.text if (el is not None and el.text is not None) else default


# GG-163: v13 incompressibleDriftFlux mixtureViscosityModels and the keywords
# each reads from `<type>Coeffs` (mixtureViscosityModel.H:120-122), none with a
# default except Quemada's q (2): plastic.C coeff/exponent/muMax;
# BinghamPlastic.C adds BinghamCoeff/BinghamExponent/BinghamOffset;
# Quemada.C q/muMax; HerschelBulkley.C n/k/tau0; slurry reads none.
# FA-RC-7: solver families that create no temperature field.
_NO_T_FAMILIES = ('incompressibleVoF', 'incompressibleMultiphaseVoF', 'incompressibleDriftFlux')

_MIXTURE_VISCOSITY_COEFFS = {
    'slurry': (),
    'plastic': ('coeff', 'exponent', 'muMax'),
    'BinghamPlastic': ('coeff', 'exponent', 'BinghamCoeff', 'BinghamExponent',
                       'BinghamOffset', 'muMax'),
    'Quemada': ('q', 'muMax'),
    'HerschelBulkley': ('n', 'k', 'tau0'),
}


class MultiphaseModelDialog(ResizableDialog):
    LAYOUT_VERSION = 3

    def preferredSize(self):
        return QSize(1120, 760)

    def contentSafeMinimumSize(self):
        return QSize(900, 640)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Multiphase Model'))
        self.resize(self.preferredSize())

        self._xpath = RegionDB.multiphaseXPath(mrmp_default_region(coredb.CoreDB()))
        self._db = coredb.CoreDB()
        self._registry = MultiphaseOptionsRegistry.instance()
        self._radioGroup = QButtonGroup(self)
        self._pairRows = []
        self._heatRows = []

        self._setupUi()
        self._connectSignals()
        self._load()
        self._allowCompactTopLevelResize()

    def _setupUi(self):
        layout = QVBoxLayout(self)
        self._tabs = LiteralAmpersandTabWidget(self)
        self._tabs.setObjectName('tabs')
        layout.addWidget(self._tabs)

        self._setupModelsPhasesTab()
        self._setupInteractionsTransferTab()
        # Construct diagnostics before the relocated tabs so their preview
        # aliases can bind to it, but keep Diagnostics last in tab order.
        self._diagnosticsPanel = ModelDiagnosticsPanel(self)
        self._setupRelocatedFvModelsTabs()
        self._setupNumericsCouplingTab()
        self._setupPBETab()

        # Diagnostics Tab using ModelDiagnosticsPanel
        self._tabs.addTab(self._diagnosticsPanel, self.tr("Diagnostics"))
        self._tabs.tabBar().setTabToolTip(
            self._tabs.count() - 1,
            self.tr('Preview generated OpenFOAM dictionaries and validate multiphase configuration'))

        self._consolidateTopLevelTabs()
        for scroll in self._tabs.findChildren(QScrollArea):
            scroll.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        buttonBox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttonBox.accepted.connect(self.accept)
        buttonBox.rejected.connect(self.reject)
        layout.addWidget(buttonBox)

        # Improve tab bar readability: compact labels, generous padding, tooltips
        self._tabs.setDocumentMode(True)
        self._tabs.tabBar().setExpanding(False)
        self._tabs.tabBar().setUsesScrollButtons(False)
        self._tabs.tabBar().setExpanding(False)
        configure_responsive_tabs(
            self._tabs,
            [self.tr('Mdl.'), self.tr('Int.'), self.tr('Xfer'),
             self.tr('Wave'), self.tr('Num.'), self.tr('Diag.')],
        )

    def _consolidateTopLevelTabs(self):
        """Regroup nine implementation tabs into six user-facing categories."""
        roles = ('models', 'interactions', 'transfer', 'waves', 'stabilisation',
                 'sources', 'numerics', 'pbe', 'diagnostics')
        pages = {
            role: (self._tabs.widget(index), self._tabs.tabText(index),
                   self._tabs.tabToolTip(index))
            for index, role in enumerate(roles)
        }
        while self._tabs.count():
            self._tabs.removeTab(0)

        def add_page(caption, role, tooltip=''):
            page, _original_caption, original_tip = pages[role]
            index = self._tabs.addTab(page, self.tr(caption))
            self._tabs.setTabToolTip(index, self.tr(tooltip) if tooltip else original_tip)

        def add_group(caption, source_roles, tooltip):
            host = QWidget(self._tabs)
            host_layout = QVBoxLayout(host)
            host_layout.setContentsMargins(0, 0, 0, 0)
            nested = LiteralAmpersandTabWidget(host)
            nested.setObjectName(f'groupTabs_{caption}')
            nested.tabBar().setUsesScrollButtons(False)
            nested.tabBar().setExpanding(False)
            for role in source_roles:
                page, original_caption, original_tip = pages[role]
                sub_index = nested.addTab(page, original_caption)
                nested.setTabToolTip(sub_index, original_tip)
            host_layout.addWidget(nested)
            index = self._tabs.addTab(host, self.tr(caption))
            self._tabs.setTabToolTip(index, self.tr(tooltip))

        add_page('Models & Phases', 'models', 'Multiphase models and phase definitions')
        add_page('Interactions', 'interactions', 'Surface and phase-pair interactions')
        add_group('Transfer & Sources', ('transfer', 'sources'),
                  'Heat, mass-transfer, and per-phase sources')
        add_group('Waves & Stabilisation', ('waves', 'stabilisation'),
                  'Wave forcing and stabilisation models')
        add_group('Numerics & PBE', ('numerics', 'pbe'),
                  'Coupling numerics and population balance')
        add_page('Diagnostics', 'diagnostics')

    def _setupRelocatedFvModelsTabs(self):
        from .fvmodel_editor import (
            FvModelEditor, RawFvModelsEditor, PerPhaseSourcesEditor, editor_specs, PhaseChangeEditor,
        )
        specs = editor_specs()
        self._relocatedFvEditors = []

        def _tab(title):
            tab = QWidget(self)
            outer = QVBoxLayout(tab)
            scroll = QScrollArea(tab)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            content = QWidget(scroll)
            body = QVBoxLayout(content)
            scroll.setWidget(content)
            outer.addWidget(scroll)
            self._tabs.addTab(tab, self.tr(title))
            return body

        heat = _tab('Heat & Mass Transfer')
        self._phaseChangeEditor = FvModelEditor(
            self.tr('Phase Change (Euler)'), 'phase_change', 'phaseChange',
            specs['phase_change'], self)
        self._phaseChangeEditor.bind(
            self, enable_attr='_pcEnable', fields={
                'mechanism': '_pcMechanism', 'phases': '_pcPhases',
                'saturationTemperature/type': '_pcSatType',
                'saturationTemperature/value': '_pcSatValue',
                'energySemiImplicit': '_pcEnergySemiImplicit',
                'pressureImplicit': '_pcPressureImplicit',
                'interfaceComposition': '_pcInterfaceComposition',
                'diffusiveBlending': '_pcDiffusiveBlending',
                'diffusiveCorrelation': '_pcDiffusiveCorrelation',
                'diffusiveLe': '_pcDiffusiveLe',
            })
        heat.addWidget(PhaseChangeEditor.adopt(self._phaseChangeEditor))
        self._wallBoilingEditor = RawFvModelsEditor(
            self.tr('Wall Boiling Model Stack'), 'wall_boiling',
            'wallBoilingModels', 'Models (YAML)', self,
            validator=_wall_boiling_problems)
        self._wallBoilingModels = self._wallBoilingEditor.edit
        heat.addWidget(self._wallBoilingEditor)
        # GAP-V05-10/12..22: wallBoiling / phaseSurfaceBoiling as controls
        from .fvmodel_editor import WallBoilingEditor
        self._wallBoilingModelEditor = FvModelEditor(
            self.tr('Wall Boiling Model'), 'wall_boiling', 'wallBoiling',
            specs['wall_boiling'], self)
        heat.addWidget(WallBoilingEditor.adopt(self._wallBoilingModelEditor))
        # GAP-V05-5/7/8/11: further multiphaseEuler phase-change fvModels as controls
        from .fvmodel_editor import EulerFvModelEditor
        self._reactionDrivenPhaseChangeEditor = FvModelEditor(
            self.tr('Reaction-Driven Phase Change'), 'phase_change',
            'reactionDrivenPhaseChange', specs['reaction_driven_phase_change'], self)
        heat.addWidget(EulerFvModelEditor.adopt(self._reactionDrivenPhaseChangeEditor))
        self._homogeneousCondensationEditor = FvModelEditor(
            self.tr('Homogeneous Condensation'), 'phase_change',
            'homogeneousCondensation', specs['homogeneous_condensation'], self)
        heat.addWidget(EulerFvModelEditor.adopt(self._homogeneousCondensationEditor))
        self._homogeneousLiquidPhaseSeparationEditor = FvModelEditor(
            self.tr('Homogeneous Liquid Phase Separation'), 'phase_change',
            'homogeneousLiquidPhaseSeparation', specs['homogeneous_liquid_phase_separation'], self)
        heat.addWidget(EulerFvModelEditor.adopt(self._homogeneousLiquidPhaseSeparationEditor))
        self._kochFriedlanderSinteringEditor = FvModelEditor(
            self.tr('Koch-Friedlander Sintering'), 'phase_change',
            'KochFriedlanderSintering', specs['koch_friedlander_sintering'], self)
        heat.addWidget(EulerFvModelEditor.adopt(self._kochFriedlanderSinteringEditor))
        heat.addStretch()

        waves = _tab('Waves')
        self._isotropicDampingEditor = FvModelEditor(
            self.tr('Isotropic Damping'), 'isotropic_damping',
            'isotropicDamping', specs['isotropic_damping'], self)
        self._isotropicDampingEditor.bind(
            self, enable_attr='_isoEnable', fields={
                'origin': '_isoOrigin', 'direction': '_isoDir',
                'scaleStart': '_isoScaleStart', 'scaleDuration': '_isoScaleDuration',
                'lambda': '_isoLambda', 'value': '_isoValue',
                'scaleType': '_isoScaleType', 'UName': '_isoUName'})
        waves.addWidget(self._isotropicDampingEditor)
        # GAP-V04-12: verticalDamping, the forcing-family sibling of isotropicDamping
        self._verticalDampingEditor = FvModelEditor(
            self.tr('Vertical Damping'), 'vertical_damping',
            'verticalDamping', specs['vertical_damping'], self)
        waves.addWidget(self._verticalDampingEditor)
        self._waveForcingEditor = FvModelEditor(
            self.tr('Wave Forcing'), 'wave_forcing', 'waveForcing',
            specs['wave_forcing'], self)
        self._waveForcingEditor.bind(
            self, enable_attr='_waveEnable', fields={
                'liquidPhase': '_waveLiquid', 'origins': '_waveOrigins',
                'directions': '_waveDirections', 'scaleStart': '_waveScaleStart',
                'scaleDuration': '_waveScaleDuration', 'lambdaCoeff': '_waveLambda',
                'lambdaBoundaryCoeff': '_waveLambdaBoundary',
                'lambdaSpecification': '_waveLambdaSpec',
                'lambdaValue': '_waveLambdaValue',
                'writeForceFields': '_waveWriteForceFields',
                'scaleType': '_waveScaleType', 'UName': '_waveUName'})
        waves.addWidget(self._waveForcingEditor)
        open_waves = QPushButton(self.tr('Wave Conditions…'), self)
        open_waves.setObjectName('setupRelocatedFvModelsTabsOpen_waves')
        open_waves.clicked.connect(self._openWaveConditions)
        waves.addWidget(open_waves)
        waves.addStretch()

        stabilisation = _tab('Stabilisation')
        self._vofDampingEditor = FvModelEditor(
            self.tr('VoF Turbulence Damping'), 'vof_turbulence_damping',
            'vofTurbulenceDamping', specs['vof_turbulence'], self)
        self._vofDampingEditor.bind(
            self, enable_attr='_vofTurbulenceDamping',
            fields={'delta': '_vofTurbulenceDampingDelta'})
        stabilisation.addWidget(self._vofDampingEditor)
        self._phaseLimitEditor = FvModelEditor(
            self.tr('Phase Limit Stabilisation'), 'phase_limit_stabilisation',
            'phaseLimitStabilisation', specs['phase_limit'], self)
        self._phaseLimitEditor.bind(
            self, enable_attr='_phaseLimitStabilisation', fields={
                'field': '_phaseLimitField', 'rate': '_phaseLimitRate',
                'residualAlpha': '_phaseLimitResidualAlpha'})
        stabilisation.addWidget(self._phaseLimitEditor)
        self._phaseTurbulenceEditor = FvModelEditor(
            self.tr('Phase Turbulence Stabilisation'),
            'phase_turbulence_stabilisation', 'phaseTurbulenceStabilisation',
            specs['phase_turbulence'], self)
        self._phaseTurbulenceEditor.bind(
            self, enable_attr='_ptsEnable', fields={'alphaInversion': '_ptsAlphaInversion'})
        stabilisation.addWidget(self._phaseTurbulenceEditor)
        # GAP-V05-9: interfaceTurbulenceDamping as controls
        self._interfaceTurbulenceDampingEditor = FvModelEditor(
            self.tr('Interface Turbulence Damping'), 'phase_turbulence_stabilisation',
            'interfaceTurbulenceDamping', specs['interface_turbulence_damping'], self)
        stabilisation.addWidget(EulerFvModelEditor.adopt(self._interfaceTurbulenceDampingEditor))
        stabilisation.addStretch()

        per_phase = _tab('Per-Phase Sources')
        self._perPhaseSourcesEditor = PerPhaseSourcesEditor(self)
        self._phaseCombustionField = self._perPhaseSourcesEditor.phase_combustion
        self._phaseChemistryField = self._perPhaseSourcesEditor.phase_chemistry
        self._fieldSourcesField = self._perPhaseSourcesEditor.field_sources
        per_phase.addWidget(self._perPhaseSourcesEditor)
        per_phase.addStretch()

        self._relocatedFvEditors.extend((
            self._phaseChangeEditor, self._wallBoilingEditor,
            self._isotropicDampingEditor, self._waveForcingEditor,
            self._verticalDampingEditor,
            self._vofDampingEditor, self._phaseLimitEditor,
            self._phaseTurbulenceEditor, self._perPhaseSourcesEditor,
        ))
        self._relocatedFvEditors.append(self._wallBoilingModelEditor)   # GAP-V05-10/12..22
        self._relocatedFvEditors.extend((   # GAP-V05-5/7/8/9/11
            self._reactionDrivenPhaseChangeEditor, self._homogeneousCondensationEditor,
            self._homogeneousLiquidPhaseSeparationEditor, self._kochFriedlanderSinteringEditor,
            self._interfaceTurbulenceDampingEditor))

        # Setup aliases for preview and validation
        self._dictSelector = self._diagnosticsPanel.target_combo
        self._dictSelector.addItem("constant/phaseProperties", "phaseProperties")
        self._dictSelector.addItem("constant/momentumTransfer", "momentumTransfer")
        self._dictSelector.addItem("constant/heatTransfer", "heatTransfer")
        self._dictSelector.addItem("system/fvSolution", "fvSolution")
        self._dictSelector.addItem("system/fvSchemes", "fvSchemes")
        self._dictSelector.currentTextChanged.connect(self._refreshDictionaryPreview)

        self._previewEdit = self._diagnosticsPanel.preview_text

    def _setupModelsPhasesTab(self):
        tab = QWidget(self)
        main_layout = QVBoxLayout(tab)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(tab)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        main_layout.addWidget(scroll)

        content = QWidget()
        layout = QVBoxLayout(content)

        # Solver Family Selection
        modelGroup = QGroupBox(self.tr('Solver Family Selection'), content)
        modelLayout = QVBoxLayout(modelGroup)

        self._offRadio = self._addRadio(modelLayout, self.tr('Off (Single-phase)'), 'off')
        self._incVofRadio = self._addRadio(modelLayout, self.tr('Incompressible VOF (2-Phase)'), 'incompressibleVoF')
        self._incMultiVofRadio = self._addRadio(modelLayout, self.tr('Incompressible Multiphase VOF (3+ Phases)'), 'incompressibleMultiphaseVoF')
        self._compVofRadio = self._addRadio(modelLayout, self.tr('Compressible VOF (2-Phase Non-Isothermal)'), 'compressibleVoF')
        self._compMultiVofRadio = self._addRadio(modelLayout, self.tr('Compressible Multiphase VOF (3+ Phases Non-Isothermal)'), 'compressibleMultiphaseVoF')
        self._driftRadio = self._addRadio(modelLayout, self.tr('Incompressible Drift-Flux'), 'incompressibleDriftFlux')
        self._eulerRadio = self._addRadio(modelLayout, self.tr('Multiphase Euler-Euler'), 'multiphaseEuler')

        # P2-D: Add tooltips to model selections
        self._offRadio.setToolTip(self.tr("Single-phase flow. All multiphase phase and interaction dictionaries are inactive."))
        self._incVofRadio.setToolTip(self.tr("Incompressible Volume of Fluid (VOF) for 2 immiscible fluids. Tracks the interface between phases."))
        self._incMultiVofRadio.setToolTip(self.tr("Incompressible Multiphase VOF for 3 or more immiscible fluids."))
        self._compVofRadio.setToolTip(self.tr("Compressible Volume of Fluid (VOF) for 2 phases, taking into account temperature/density variations."))
        self._compMultiVofRadio.setToolTip(self.tr("Compressible Multiphase VOF for 3 or more phases, taking into account temperature/density variations."))
        self._driftRadio.setToolTip(self.tr("Drift-Flux model. Simplified multi-fluid approach for mixture flows with relative velocity (slippage) between phases."))
        self._eulerRadio.setToolTip(self.tr("Euler-Euler multi-fluid model. Solves separate momentum and continuity equations for each phase."))

        # Grid layout for solver family selection + details
        grid = QGridLayout()
        grid.addWidget(modelGroup, 0, 0)

        self._solverInfo = QLabel(content)
        self._solverInfo.setWordWrap(True)
        self._solverInfo.setTextInteractionFlags(Qt.TextSelectableByMouse)
        themedStyle(self._solverInfo, lambda: (
            f'font-family: monospace; background-color: {status_colors.token("bg.base")}; '
            'padding: 10px; border-radius: 4px;'))

        solverGroup = QGroupBox(self.tr('Solver Details'), content)
        solverLayout = QVBoxLayout(solverGroup)
        solverLayout.addWidget(self._solverInfo)
        grid.addWidget(solverGroup, 0, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        self._modelNotes = QLabel(content)
        self._modelNotes.setWordWrap(True)
        notesGroup = QGroupBox(self.tr('Workflow notes'), content)
        notesLayout = QVBoxLayout(notesGroup)
        notesLayout.addWidget(self._modelNotes)
        layout.addWidget(notesGroup)

        # Phases table (from phases tab)
        phasesGroup = QGroupBox(self.tr('Active Phases'), content)
        phasesLayout = QVBoxLayout(phasesGroup)

        self._phaseTable = QTableWidget(0, 12, phasesGroup)
        self._phaseTable.setHorizontalHeaderLabels([
            self.tr('Role'), self.tr('Material'), self.tr('Phase'),
            self.tr('OpenFOAM Name'), self.tr('Source'),
            self.tr('Diameter Model'), self.tr('Diameter (m)'), self.tr('Residual Alpha'),
            self.tr('Turbulence'), self.tr('Prt'), self.tr('Stationary'), self.tr('alphaMax')
        ])
        fitTable(self._phaseTable)
        phasesLayout.addWidget(self._phaseTable)

        note = QLabel(self.tr('Add/remove materials in Cell Zone Conditions > Materials. Configure Euler-Euler diameters here.'))
        note.setWordWrap(True)
        phasesLayout.addWidget(note)
        layout.addWidget(phasesGroup)

        layout.addStretch()
        scroll.setWidget(content)
        self._tabs.addTab(tab, self.tr('Models'))
        self._tabs.tabBar().setTabToolTip(
            self._tabs.count() - 1,
            self.tr('Solver family selection, active phases, and phase properties'))

    def _setupInteractionsTransferTab(self):
        tab = QWidget(self)
        main_layout = QVBoxLayout(tab)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(tab)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        main_layout.addWidget(scroll)

        content = QWidget()
        layout = QVBoxLayout(content)

        # VOF Surface Tension
        self._vofGroup = QGroupBox(self.tr('VOF Surface Tension'), content)
        vofLayout = QVBoxLayout(self._vofGroup)
        self._surfaceTable = QTableWidget(0, 6, self._vofGroup)
        self._surfaceTable.setHorizontalHeaderLabels([
            self.tr('Phase 1'), self.tr('Phase 2'), self.tr('Model'),
            self.tr('Constant Sigma'), self.tr('Liquid Phase'), self.tr('Sigma(T)')
        ])
        fitTable(self._surfaceTable)
        vofLayout.addWidget(self._surfaceTable)
        layout.addWidget(self._vofGroup)

        # Drift Flux
        self._driftGroup = QGroupBox(self.tr('Drift Flux Relative Velocity & Packing'), content)
        driftLayout = QFormLayout(self._driftGroup)

        self._relativeVelocityModel = QComboBox(self._driftGroup)
        self._relativeVelocityModel.setObjectName('driftFluxRelativeVelocity')
        for key, entry in self._registry.drift_flux_options().get('relativeVelocityModels', {}).items():
            self._relativeVelocityModel.addItem(entry.get('label', key), key)

        self._driftCoeffForm = MultiphaseCoefficientForm(self._driftGroup, object_name='driftRelativeVelocityCoeff')  # noqa: E501
        self._relativeVelocityModel.currentIndexChanged.connect(
            lambda _index: self._onDriftModelChanged(self._relativeVelocityModel.currentData())
        )

        self._packingDispersionModel = QComboBox(self._driftGroup)
        self._packingDispersionModel.setObjectName('driftFluxPackingDispersion')
        for key, entry in self._registry.drift_flux_options().get('packingDispersionModels', {}).items():
            self._packingDispersionModel.addItem(entry.get('label', key), key)

        self._packingCoeffForm = MultiphaseCoefficientForm(self._driftGroup, object_name='driftPackingCoeff')  # noqa: E501
        self._packingDispersionModel.currentIndexChanged.connect(
            lambda _index: self._onPackingModelChanged(self._packingDispersionModel.currentData())
        )

        driftLayout.addRow(self.tr('Relative Velocity Model'), self._relativeVelocityModel)
        driftLayout.addRow(self._driftCoeffForm)
        driftLayout.addRow(self.tr('Packing Dispersion Model'), self._packingDispersionModel)
        driftLayout.addRow(self._packingCoeffForm)
        # GG-163 (t077 dahl, t078, t079: BinghamPlastic + 6 coefficients):
        # physicalProperties.<dispersed> viscosityModel and its Coeffs.
        self._mixtureViscosityModel = QComboBox(self._driftGroup)
        self._mixtureViscosityModel.setObjectName('driftFluxMixtureViscosity')
        for _m in _MIXTURE_VISCOSITY_COEFFS:
            self._mixtureViscosityModel.addItem(_m, _m)
        driftLayout.addRow(self.tr('Mixture Viscosity Model'), self._mixtureViscosityModel)
        # MA-030: incompressibleDriftFluxMixture.C:52, default 1
        self._driftAlphaMax = QLineEdit(self._driftGroup)
        self._driftAlphaMax.setObjectName('driftFluxAlphaMax')
        self._driftAlphaMax.setPlaceholderText('1')
        driftLayout.addRow(self.tr('alphaMax'), self._driftAlphaMax)
        self._mixtureViscosityCoeffs = {}
        for _name in dict.fromkeys(n for ns in _MIXTURE_VISCOSITY_COEFFS.values() for n in ns):
            _edit = QLineEdit(self._driftGroup)
            _edit.setObjectName(f'driftFluxMixtureViscosity_{_name}')
            if _name == 'q':
                _edit.setPlaceholderText('2')
            self._mixtureViscosityCoeffs[_name] = _edit
            driftLayout.addRow(_name, _edit)

        def _syncMixtureViscosity(*_):
            wanted = _MIXTURE_VISCOSITY_COEFFS.get(self._mixtureViscosityModel.currentData(), ())
            for _n, _e in self._mixtureViscosityCoeffs.items():
                _e.setEnabled(_n in wanted)
        self._mixtureViscosityModel.currentIndexChanged.connect(_syncMixtureViscosity)
        _syncMixtureViscosity()
        layout.addWidget(self._driftGroup)

        # Euler Euler Pairs
        self._eulerGroup = QGroupBox(self.tr('Euler-Euler Pair Interactions'), content)
        eulerLayout = QVBoxLayout(self._eulerGroup)

        blendLayout = QHBoxLayout()
        self._blendingModel = QComboBox(self._eulerGroup)
        self._blendingModel.setObjectName('blendingModel')
        for key, entry in self._registry.euler_options().get('blendingModels', {}).items():
            self._blendingModel.addItem(entry.get('label', key), key)
        self._minFull = QLineEdit(self._eulerGroup)
        self._minFull.setObjectName('minFull')
        self._minPartial = QLineEdit(self._eulerGroup)
        self._minPartial.setObjectName('minPartial')
        blendLayout.addWidget(QLabel(self.tr('Blending:'), self._eulerGroup))
        blendLayout.addWidget(self._blendingModel)
        blendLayout.addWidget(QLabel(self.tr('Full Alpha:'), self._eulerGroup))
        blendLayout.addWidget(self._minFull)
        blendLayout.addWidget(QLabel(self.tr('Partial Alpha:'), self._eulerGroup))
        blendLayout.addWidget(self._minPartial)
        # MOD-022: hyperbolic blending (hyperbolic.C:70-76). Full Alpha is its
        # minContinuousAlpha; this is transitionAlphaScale.
        self._hyperbolicScale = QLineEdit(self._eulerGroup)
        self._hyperbolicScale.setObjectName('hyperbolicTransitionScale')
        self._hyperbolicScale.setPlaceholderText(self.tr('0.2'))
        self._hyperbolicScale.setToolTip(self.tr(
            'Hyperbolic blending only: transitionAlphaScale. Full Alpha is '
            'then written as minContinuousAlpha; Partial Alpha is not used.'))
        blendLayout.addWidget(QLabel(self.tr('Transition Scale:'), self._eulerGroup))
        blendLayout.addWidget(self._hyperbolicScale)
        self._hyperbolicScale.setEnabled(False)
        self._blendingModel.currentIndexChanged.connect(
            lambda _i: self._hyperbolicScale.setEnabled(
                self._blendingModel.currentData() == 'hyperbolic'))
        # Drag-blending selector: 'segregated' adds the drag-block
        # `blending segregated` + a <a>_segregatedWith_<b> entry (bubbleColumn
        # family). 'none' leaves per-pair drag unblended.
        self._dragBlending = QComboBox(self._eulerGroup)
        self._dragBlending.setObjectName('dragBlending')
        self._dragBlending.addItem(self.tr('none'), 'none')
        self._dragBlending.addItem(self.tr('segregated'), 'segregated')
        blendLayout.addWidget(QLabel(self.tr('Drag Blending:'), self._eulerGroup))
        blendLayout.addWidget(self._dragBlending)
        # Heat-transfer blending: 'heatAndDiffusiveMassTransfer' emits the per-frame
        # `_inThe_` heat blocks (bubbleColumnEvaporating, steamInjection, wallBoiling).
        self._heatBlending = QComboBox(self._eulerGroup)
        self._heatBlending.setObjectName('heatBlending')
        self._heatBlending.addItem(self.tr('none'), 'none')
        self._heatBlending.addItem(self.tr('default'), 'default')
        self._heatBlending.addItem(self.tr('heatAndDiffusiveMassTransfer'), 'heatAndDiffusiveMassTransfer')
        # 'linear (inline)': heatTransfer carries its own inline
        # `blending { type linear; minPartly/minFullyContinuousAlpha.<phase> }`
        # (t026 bubbleColumnLaminar, t178/t179). v13 accepts an inline dict
        # (generateBlendedInterfacialModels.H:51-60, linear.C readParameters).
        self._heatBlending.addItem(self.tr('linear (inline)'), 'linear')
        blendLayout.addWidget(QLabel(self.tr('Heat Blending:'), self._eulerGroup))
        blendLayout.addWidget(self._heatBlending)
        self._heatBlendFull = QLineEdit(self._eulerGroup)
        self._heatBlendFull.setObjectName('heatBlendingMinFullyContinuousAlpha')
        self._heatBlendFull.setPlaceholderText('1')
        self._heatBlendPartial = QLineEdit(self._eulerGroup)
        self._heatBlendPartial.setObjectName('heatBlendingMinPartlyContinuousAlpha')
        self._heatBlendPartial.setPlaceholderText('0')
        blendLayout.addWidget(QLabel(self.tr('Heat Full Alpha:'), self._eulerGroup))
        blendLayout.addWidget(self._heatBlendFull)
        blendLayout.addWidget(QLabel(self.tr('Heat Partial Alpha:'), self._eulerGroup))
        blendLayout.addWidget(self._heatBlendPartial)

        def _heatLinear(*_):
            on = self._heatBlending.currentData() == 'linear'
            self._heatBlendFull.setEnabled(on)
            self._heatBlendPartial.setEnabled(on)
        self._heatBlending.currentIndexChanged.connect(_heatLinear)
        _heatLinear()
        # Isothermal phases: emit pureIsothermalPhaseModel for every phase (phases
        # do not solve their own energy equation), e.g. Grossetete / bubblePipe.
        self._isothermalPhases = QCheckBox(self.tr('Isothermal phases'), self._eulerGroup)
        self._isothermalPhases.setObjectName('isothermalPhases')
        blendLayout.addWidget(self._isothermalPhases)
        # GG-122: phaseSystem.C:211 referencePhase (lookupOrDefault; blank =
        # not written). The writer already reads eulerEuler/referencePhase.
        blendLayout.addWidget(QLabel(self.tr('Reference Phase:'), self._eulerGroup))
        self._referencePhase = QComboBox(self._eulerGroup)
        self._referencePhase.setObjectName('referencePhase')
        blendLayout.addWidget(self._referencePhase)
        # GG-628..633, GG-736 (t181, t185, t186: 1 on every pair):
        # phaseSystem.C:243-251 interfaceCompression, optional (absent = none).
        # The writer reads eulerEuler/interfaceCompression: a bare number for
        # every pair, or `<a>_<b> <value>` entries.
        blendLayout.addWidget(QLabel(self.tr('Interface Compression:'), self._eulerGroup))
        self._interfaceCompression = QLineEdit(self._eulerGroup)
        self._interfaceCompression.setObjectName('eulerInterfaceCompression')
        self._interfaceCompression.setPlaceholderText(self.tr('(none)'))
        self._interfaceCompression.setToolTip(self.tr(
            'cAlpha for interface compression. A single number applies to every '
            'phase pair; or list "<phaseA>_<phaseB> <value>" entries. Blank = '
            'no compression (not written).'))
        blendLayout.addWidget(self._interfaceCompression)
        # GG-266 (Euler part; t175/t176/t182/t188/t189/t190/t191 list the
        # dispersed phase first): the order of phaseProperties `phases`,
        # stored as eulerEuler/phaseOrder (read by PhasePropertiesEuler.build).
        # Order only -- which phase is continuous stays with the pairs.
        orderLayout = QHBoxLayout()
        orderLayout.addWidget(QLabel(self.tr('Phase order (phaseProperties):'), self._eulerGroup))
        self._phaseOrder = QListWidget(self._eulerGroup)
        self._phaseOrder.setObjectName('eulerPhaseOrder')
        self._phaseOrder.setFlow(QListWidget.LeftToRight)
        self._phaseOrder.setMaximumHeight(32)
        self._phaseOrder.setDragDropMode(QAbstractItemView.InternalMove)
        self._phaseOrder.setToolTip(self.tr(
            'Order of the phases list in constant/phaseProperties. Drag, or '
            'select a phase and use the arrows. The primary-first order is the '
            'default and is not stored.'))
        orderLayout.addWidget(self._phaseOrder, 1)
        for _name, _text, _step in (('eulerPhaseOrderUp', '\u2190', -1),
                                    ('eulerPhaseOrderDown', '\u2192', 1)):
            _btn = QPushButton(_text, self._eulerGroup)
            _btn.setObjectName(_name)
            _btn.setMaximumWidth(32)
            _btn.clicked.connect(lambda _c=False, st=_step: self._movePhaseOrder(st))
            orderLayout.addWidget(_btn)
        eulerLayout.addLayout(orderLayout)
        eulerLayout.addLayout(blendLayout)

        # Segregated blending profile — a second named blending group (its own
        # partly/fully-continuous thresholds) used by the segregated drag blending
        # (bubbleColumn family). Kept in its own labelled row and only enabled when
        # Drag Blending = segregated, so the default-only cases stay uncluttered.
        segLayout = QHBoxLayout()
        self._segBlendingLabel = QLabel(self.tr('Segregated Blending:'), self._eulerGroup)
        self._segFull = QLineEdit(self._eulerGroup)
        self._segFull.setObjectName('segFull')
        self._segFull.setPlaceholderText(self.tr('0.7'))
        self._segPartial = QLineEdit(self._eulerGroup)
        self._segPartial.setObjectName('segPartial')
        self._segPartial.setPlaceholderText(self.tr('0.5'))
        # GG-565..567 (t177 bubbleColumnEvaporatingReacting): the section's
        # name. heatTransfer/fvModels `blending heatAndDiffusiveMassTransfer;`
        # resolve it as phaseProperties blending.<name>
        # (generateBlendedInterfacialModels.H:58-60, fatal when missing).
        # Stored as blending/segregatedName (read by blending_scope).
        self._segName = QComboBox(self._eulerGroup)
        self._segName.setObjectName('segName')
        self._segName.setEditable(True)
        self._segName.addItems(['segregated', 'heatAndDiffusiveMassTransfer'])
        self._segName.setToolTip(self.tr(
            'Name of the second blending section. A heat or mass transfer '
            'model that names a blending (e.g. heatAndDiffusiveMassTransfer) '
            'needs a section of that name.'))
        # Segregated drag coefficients (blending segregated { type segregated; m; n; }).
        self._segM = QLineEdit(self._eulerGroup)
        self._segM.setObjectName('segM')
        self._segM.setPlaceholderText(self.tr('0.5'))
        self._segN = QLineEdit(self._eulerGroup)
        self._segN.setObjectName('segN')
        self._segN.setPlaceholderText(self.tr('8'))
        segLayout.addWidget(self._segBlendingLabel)
        segLayout.addWidget(self._segName)
        segLayout.addWidget(QLabel(self.tr('Full Alpha:'), self._eulerGroup))
        segLayout.addWidget(self._segFull)
        segLayout.addWidget(QLabel(self.tr('Partial Alpha:'), self._eulerGroup))
        segLayout.addWidget(self._segPartial)
        segLayout.addWidget(QLabel(self.tr('Drag m:'), self._eulerGroup))
        segLayout.addWidget(self._segM)
        segLayout.addWidget(QLabel(self.tr('Drag n:'), self._eulerGroup))
        segLayout.addWidget(self._segN)
        segLayout.addStretch()
        eulerLayout.addLayout(segLayout)

        def _syncSegBlending():
            on = self._dragBlending.currentData() == 'segregated'
            # GG-565..567: the section's thresholds are per-phase linear
            # thresholds (blending_scope.effective_blending), so they are
            # authorable whenever the blending model is linear too.
            section = on or self._blendingModel.currentData() == 'linear'
            for w in (self._segBlendingLabel, self._segName, self._segPartial):
                w.setEnabled(section)
            # blending_scope.py:138-141 reads segFull only when segPartial is set
            self._segFull.setEnabled(section and bool(self._segPartial.text().strip()))
            for w in (self._segM, self._segN):
                w.setEnabled(on)
        self._dragBlending.currentIndexChanged.connect(lambda _i: _syncSegBlending())
        self._blendingModel.currentIndexChanged.connect(lambda _i: _syncSegBlending())
        self._segPartial.textChanged.connect(lambda _t: _syncSegBlending())
        _syncSegBlending()

        self._pairTable = QTableWidget(0, 8, self._eulerGroup)
        self._pairTable.setHorizontalHeaderLabels([
            self.tr('Continuous'), self.tr('Dispersed'), self.tr('Drag Model'),
            self.tr('Lift Model'), self.tr('Virtual Mass Model'), self.tr('Wall Lubrication'),
            self.tr('Turbulent Dispersion'), self.tr('Action')
        ])
        fitTable(self._pairTable)
        self._pairTable.itemDoubleClicked.connect(self._onPairDoubleClicked)
        eulerLayout.addWidget(self._pairTable)
        # MA-027 / MA-029: optional transport coefficients of the continuous
        # phase (a dispersed phase sets them in its pair dialog). Blank = v13 default.
        from foamflow.openfoam.constant.phase_transport_options import PHASE_TRANSPORT_OPTIONS
        self._primaryTransportBox = QGroupBox(self.tr('Continuous phase transport options'), self._eulerGroup)
        _ptForm = QFormLayout(self._primaryTransportBox)
        self._primaryTransport = {}
        for _k, (_lbl, _kind, _choices) in PHASE_TRANSPORT_OPTIONS.items():
            if _kind == 'choice':
                _w = QComboBox(self._primaryTransportBox)
                _w.addItem(self.tr('(default)'), '')
                for _c in _choices:
                    _w.addItem(_c, _c)
            else:
                _w = QLineEdit(self._primaryTransportBox)
            _w.setObjectName('primaryTransport_' + _k)
            self._primaryTransport[_k] = _w
            _ptForm.addRow(self.tr(_lbl), _w)
        eulerLayout.addWidget(self._primaryTransportBox)
        # GG-659..661, GG-763..775 (t184 injection, t185 mixerVessel2D): pairs
        # whose continuous phase is not the primary (water_dispersedIn_air,
        # oil_dispersedIn_mercury, ...) could not be authored, so their
        # drag/virtualMass/heat entries were never written and foamRun died
        # with a floating point exception in the first PIMPLE step.
        addPairLayout = QHBoxLayout()
        addPairLayout.addWidget(QLabel(self.tr('Add pair - continuous:'), self._eulerGroup))
        self._pairAddContinuous = QComboBox(self._eulerGroup)
        self._pairAddContinuous.setObjectName('pairAddContinuous')
        addPairLayout.addWidget(self._pairAddContinuous)
        addPairLayout.addWidget(QLabel(self.tr('dispersed:'), self._eulerGroup))
        self._pairAddDispersed = QComboBox(self._eulerGroup)
        self._pairAddDispersed.setObjectName('pairAddDispersed')
        addPairLayout.addWidget(self._pairAddDispersed)
        self._pairAddButton = QPushButton(self.tr('Add Pair'), self._eulerGroup)
        self._pairAddButton.setObjectName('pairAdd')
        self._pairAddButton.clicked.connect(self._onAddPair)
        addPairLayout.addWidget(self._pairAddButton)
        addPairLayout.addStretch()
        eulerLayout.addLayout(addPairLayout)
        layout.addWidget(self._eulerGroup)

        # Heat Transfer Group (Euler-Euler only)
        self._heatGroup = QGroupBox(self.tr('Heat Transfer Pair Models'), content)
        heatLayout = QVBoxLayout(self._heatGroup)
        self._heatTable = QTableWidget(0, 7, self._heatGroup)
        self._heatTable.setHorizontalHeaderLabels([
            self.tr('Continuous'), self.tr('Dispersed'), self.tr('Heat Transfer Model'), self.tr('Residual Alpha'),
            self.tr('Both Ways'), self.tr('Per Side'), self.tr('Coefficients')  # FA-A19-2
        ])
        fitTable(self._heatTable)
        heatLayout.addWidget(self._heatTable)
        lbl_ht = QLabel(self.tr("Written to: constant/heatTransfer"), self._heatGroup)
        themedStyle(lbl_ht, lambda: f"color: {status_colors.muted()}; font-style: italic;")
        heatLayout.addWidget(lbl_ht)
        layout.addWidget(self._heatGroup)

        # Cavitation / Mass Transfer
        cav_group = QGroupBox(self.tr('Mass Transfer / Cavitation'), content)
        cav_layout = QFormLayout(cav_group)
        self._compressibleOnlyCavitation = set()
        self._cavitationModel = QComboBox(cav_group)
        self._cavitationModel.setObjectName('cavitationModel')
        for key, entry in self._registry.vof_options().get('cavitationModels', {}).items():
            self._cavitationModel.addItem(entry.get('label', key), key)
            # requiresCompressible marks a model that only the compressible
            # cavitation library registers (Saito). Offering it under an
            # incompressible VoF solver is "Unknown cavitationModel type" at
            # construction, so the item is disabled rather than hidden -- a
            # missing option looks like the model does not exist, whereas a
            # greyed one says "not for this solver".
            if entry.get('requiresCompressible'):
                self._compressibleOnlyCavitation.add(key)
        self._pSat = QLineEdit(cav_group)
        self._pSat.setObjectName('pSat')
        # Liquid (from) -> vapour (to) phase pairing. Required because the liquid
        # is not always the region's primary phase (e.g. cavitatingBullet assigns
        # vapour as primary); getCavitationFvModel reads <from> as the liquid.
        self._cavitationLiquid = QComboBox(cav_group)
        self._cavitationLiquid.setObjectName('cavitationLiquid')
        self._cavitationVapour = QComboBox(cav_group)
        self._cavitationVapour.setObjectName('cavitationVapour')
        self._cavitationLiquid.setToolTip(self.tr('Liquid phase that vaporizes (massTransfer "from").'))
        self._cavitationVapour.setToolTip(self.tr('Vapour phase produced (massTransfer "to").'))
        cav_layout.addRow(self.tr('Cavitation Model'), self._cavitationModel)
        cav_layout.addRow(self.tr('Liquid Phase (from)'), self._cavitationLiquid)
        cav_layout.addRow(self.tr('Vapour Phase (to)'), self._cavitationVapour)
        cav_layout.addRow(self.tr('Vaporization Pressure'), self._pSat)
        # Per-model coefficient form (registry-built, mirrors the massTransfer
        # cavitation/<model> schema block: Kunz freeStreamVelocity etc.)
        self._cavitationCoeffForm = MultiphaseCoefficientForm(cav_group, object_name='cavitationCoeff')  # noqa: E501
        cav_layout.addRow(self._cavitationCoeffForm)
        self._cavitationModel.currentIndexChanged.connect(
            lambda _index: self._onCavitationModelChanged(self._cavitationModel.currentData()))
        self._cavitationCoeffStyle = QComboBox(cav_group)
        self._cavitationCoeffStyle.setObjectName('cavitationCoeffStyle')
        self._cavitationCoeffStyle.addItem(self.tr('Automatic'), 'auto')
        self._cavitationCoeffStyle.addItem(self.tr('Flat selected model'), 'flatSelected')
        self._cavitationCoeffStyle.addItem(self.tr('All model coefficient blocks'), 'allModelCoeffs')
        cav_layout.addRow(self.tr('fvModels Coefficients'), self._cavitationCoeffStyle)
        lbl_cav = QLabel(self.tr("Written to: constant/phaseProperties or constant/fvModels, depending on solver"), cav_group)
        themedStyle(lbl_cav, lambda: f"color: {status_colors.muted()}; font-style: italic;")
        cav_layout.addWidget(lbl_cav)
        layout.addWidget(cav_group)

        layout.addStretch()
        scroll.setWidget(content)
        self._tabs.addTab(tab, self.tr('Interactions'))
        self._tabs.tabBar().setTabToolTip(
            self._tabs.count() - 1,
            self.tr('VOF surface tension, Euler-Euler pair interactions, heat transfer models, and cavitation/mass transfer'))

    def _setupNumericsCouplingTab(self):
        tab = QWidget(self)
        main_layout = QVBoxLayout(tab)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(tab)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        main_layout.addWidget(scroll)

        content = QWidget()
        layout = QVBoxLayout(content)

        # Numerics Settings Group
        numGroup = QGroupBox(self.tr('Numerics Settings'), content)
        numLayout = QFormLayout(numGroup)

        # FF-0107. The "VOF Formulation" combo stood here. It wrote
        # /models/multiphaseModels/formulation, read it back to repopulate
        # itself, and no writer under foamflow/openfoam/ ever consumed it,
        # while the same physical choice -- semi-implicit versus explicit
        # MULES advection -- was really decided by the mulesSemiImplicit /
        # mullesExplicit radio pair on Solution > Numerical Conditions. A
        # case could be generated with MULESCorr yes while this combo
        # displayed Explicit. Do not re-add a control here: the setting has
        # one home, on the page that owns the numerics, and the leaf this
        # combo wrote is deleted from the schema by migrate._version_57.
        self._populationBalance = QCheckBox(self.tr('Enable population balance (guarded experimental state)'), numGroup)
        self._populationBalance.setObjectName('populationBalance')
        self._perPhaseTransport = QCheckBox(
            self.tr('Per-phase momentum transport (viscoelastic / twoPhaseTransport)'), numGroup)
        self._perPhaseTransport.setObjectName('perPhaseTransport')
        self._perPhaseTransport.setToolTip(self.tr(
            'Write a constant/momentumTransport.<phase> per phase (mixture set to '
            'twoPhaseTransport). Auto-enabled when any phase uses a non-Newtonian '
            'stress model; tick to force it explicitly.'))
        numLayout.addRow(self._populationBalance)
        numLayout.addRow(self._perPhaseTransport)
        layout.addWidget(numGroup)

        # Boundary Coupling Group
        couplingGroup = QGroupBox(self.tr("Boundary Coupling & Contact Angle Checks"), content)
        couplingLayout = QVBoxLayout(couplingGroup)

        self._boundaryTable = QTableWidget(couplingGroup)
        self._boundaryTable.setColumnCount(4)
        self._boundaryTable.setHorizontalHeaderLabels([
            self.tr("Boundary Name"),
            self.tr("Type"),
            self.tr("Phase Fractions Sum / BC Type"),
            self.tr("Validation Status")
        ])
        fitTable(self._boundaryTable)
        couplingLayout.addWidget(self._boundaryTable)
        layout.addWidget(couplingGroup)

        layout.addStretch()
        scroll.setWidget(content)
        self._tabs.addTab(tab, self.tr('Numerics'))
        self._tabs.tabBar().setTabToolTip(
            self._tabs.count() - 1,
            self.tr('VOF formulation, boundary coupling, and contact angle validation'))


    def _addRadio(self, layout, text, family):
        radio = QRadioButton(text, self)
        radio.setObjectName(f'solverFamilyRadio_{family}')
        self._radioGroup.addButton(radio)
        radio.setProperty('solverFamily', family)
        layout.addWidget(radio)
        return radio

    def _connectSignals(self):
        self._radioGroup.buttonToggled.connect(self._onSolverFamilyToggled)
        self._populationBalance.toggled.connect(self._onPbeCheckboxChanged)

    def _onSolverFamilyToggled(self, button, checked):
        if not checked:
            return
        family = button.property('solverFamily')
        if hasattr(self, '_currentFamily') and self._currentFamily != family:
            from PySide6.QtWidgets import QMessageBox
            reply = QMessageBox.question(
                self,
                self.tr("Confirm Solver Family Change"),
                self.tr("Changing the solver family will reset and discard all current "
                        "multiphase phase interactions and solver-specific configurations.\n\n"
                        "Are you sure you want to continue?"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                self._radioGroup.buttonToggled.disconnect(self._onSolverFamilyToggled)
                for btn in self._radioGroup.buttons():
                    if btn.property('solverFamily') == self._currentFamily:
                        btn.setChecked(True)
                        break
                self._radioGroup.buttonToggled.connect(self._onSolverFamilyToggled)
                return
            else:
                self._currentFamily = family
        self._updateCompressibleOnlyCavitation()
        self._updateCavitationVapourVisibility()
        self._refresh()

    def _updateCavitationVapourVisibility(self):
        """FA-RC2-3: only the Euler massTransfer reads the vapour phase (`phases (liquid vapour)`);
        the VoFCavitation fvModel reads `liquid` only."""
        euler = self._selectedModel() == 'eulerEuler'
        self._cavitationVapour.setVisible(euler)
        lbl = self._cavitationVapour.parentWidget().layout().labelForField(self._cavitationVapour)
        if lbl is not None:
            lbl.setVisible(euler)

    def _updateCompressibleOnlyCavitation(self):
        """Enable compressible-only cavitation models for compressible families.

        Saito is registered by libcompressibleCavitationModels.so; under an
        incompressible VoF solver it is "Unknown cavitationModel type Saito" at
        construction. Disabled rather than removed, so the reason is visible.
        """
        if not getattr(self, '_compressibleOnlyCavitation', None):
            return
        button = self._radioGroup.checkedButton()
        family = button.property('solverFamily') if button else ''
        compressible = str(family or '').startswith('compressible')
        model = self._cavitationModel.model()
        for i in range(self._cavitationModel.count()):
            key = self._cavitationModel.itemData(i)
            if key not in self._compressibleOnlyCavitation:
                continue
            item = model.item(i) if hasattr(model, 'item') else None
            if item is not None:
                item.setEnabled(compressible)
            self._cavitationModel.setItemData(
                i,
                self.tr('Requires a compressible VoF solver: this model is only '
                        'registered by the compressible cavitation library.')
                if not compressible else '',
                Qt.ToolTipRole)
        # A family change away from compressible must not leave it selected.
        if not compressible and self._cavitationModel.currentData() in self._compressibleOnlyCavitation:
            self._cavitationModel.setCurrentIndex(
                max(0, self._cavitationModel.findData('none')))

    def _load(self):
        # Read solver family from DB
        family = None
        if self._db.exists(self._xpath + '/solverFamily'):
            family = self._db.getValue(self._xpath + '/solverFamily')
        
        # FA-A02-4: the wizard writes model only; the schema default family
        # 'off' then hides a multiphase model that is on.
        if family == 'off' and RegionDB.getMultiphaseModel(self._activeRegion(), self._db).value != 'off':
            family = None
        if not family:
            current_model = RegionDB.getMultiphaseModel(self._activeRegion(), self._db).value
            if current_model == 'off':
                family = 'off'
            else:
                from foamflow.openfoam.v13.services.family_router import MultiphaseFamilyRouter
                primary, secondaries = self._phaseMids()
                phase_count = len(secondaries) + 1
                compressible = RegionDB.isCompressibleVoFRegion(self._activeRegion(), self._db)
                family = MultiphaseFamilyRouter.resolve(current_model, phase_count, compressible)

        # Temporarily disconnect during load to avoid warning dialogs
        self._radioGroup.buttonToggled.disconnect(self._onSolverFamilyToggled)

        for button in self._radioGroup.buttons():
            if button.property('solverFamily') == family:
                button.setChecked(True)
                break

        self._currentFamily = family
        self._radioGroup.buttonToggled.connect(self._onSolverFamilyToggled)

        self._populationBalance.setChecked(
            self._db.getValue(self._xpath + '/populationBalanceEnabled') == 'true'
            if self._db.exists(self._xpath + '/populationBalanceEnabled') else False)
        self._perPhaseTransport.setChecked(
            self._db.getValue(self._xpath + '/perPhaseMomentumTransport') == 'true'
            if self._db.exists(self._xpath + '/perPhaseMomentumTransport') else False)

        rname = self._activeRegion()
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels'
        
        self._setCombo(self._relativeVelocityModel, self._value(base + '/driftFlux/relativeVelocityModel', 'simple'))
        _mv = self._value(base + '/driftFlux/mixtureViscosityModel', 'slurry')  # GG-163
        self._setCombo(self._mixtureViscosityModel, 'slurry' if _mv == 'constant' else _mv)
        self._driftAlphaMax.setText(self._value(base + '/driftFlux/alphaMax', ''))
        self._setCombo(self._packingDispersionModel,  # FA-A42-1
                       self._value(base + '/driftFlux/packingDispersionModel', 'none'))
        for _n, _e in self._mixtureViscosityCoeffs.items():
            _e.setText(self._value(base + f'/driftFlux/mixtureViscosityCoeffs/{_n}', ''))
        self._setCombo(self._packingDispersionModel,  # FA-A02-6
                       self._value(base + '/driftFlux/packingDispersionModel', 'none'))
        self._onPackingModelChanged(self._packingDispersionModel.currentData())
        
        eulerBase = base + '/eulerEuler/blending'
        self._setCombo(self._blendingModel, self._shownBlendingModel(eulerBase, rname))
        self._minFull.setText(self._value(eulerBase + '/minFullyContinuousAlpha', '0.7'))
        self._minPartial.setText(self._value(eulerBase + '/minPartlyContinuousAlpha', '0.3'))
        self._hyperbolicScale.setText(self._value(eulerBase + '/hyperbolicTransitionScale', ''))
        self._hyperbolicScale.setEnabled(self._blendingModel.currentData() == 'hyperbolic')
        self._segFull.setText(self._value(eulerBase + '/segregatedMinFullyContinuousAlpha', ''))
        self._segPartial.setText(self._value(eulerBase + '/segregatedMinPartlyContinuousAlpha', ''))
        self._segName.setCurrentText(  # GG-565..567
            self._value(eulerBase + '/segregatedName', '') or 'segregated')
        self._segM.setText(self._value(base + '/eulerEuler/segregatedM', ''))
        self._segN.setText(self._value(base + '/eulerEuler/segregatedN', ''))
        self._setCombo(self._dragBlending, self._value(base + '/eulerEuler/dragBlending', 'none'))
        self._setCombo(self._heatBlending, self._value(base + '/eulerEuler/heatBlending', 'none'))
        self._heatBlendFull.setText(
            self._value(base + '/eulerEuler/heatBlendingMinFullyContinuousAlpha', ''))
        self._heatBlendPartial.setText(
            self._value(base + '/eulerEuler/heatBlendingMinPartlyContinuousAlpha', ''))
        self._isothermalPhases.setChecked(
            self._db.exists(base + '/eulerEuler/isothermal')
            and self._db.getBool(base + '/eulerEuler/isothermal'))
        self._referencePhase.clear()
        # GG-122 (t171 LBend): '(automatic)' = no element (a granular system
        # gets its continuous phase, as fluidisedBed); '(not written)' = an
        # empty element, honoured by the writer for granular systems too.
        self._referencePhase.addItem(self.tr('(automatic)'), '')
        self._referencePhase.addItem(self.tr('(not written)'), '-')
        _pm, _sm = self._phaseMids()
        for _mid in [_pm, *_sm]:
            if _mid:
                _n = MaterialDB.getOpenfoamName(_mid)
                self._referencePhase.addItem(_n, _n)
        _ref = self._value(base + '/eulerEuler/referencePhase', '') or ''
        if not _ref and self._db.exists(base + '/eulerEuler/referencePhase'):
            _ref = '-'  # GG-122: stored "not written"
        if _ref and self._referencePhase.findData(_ref) < 0:
            self._referencePhase.addItem(_ref, _ref)
        self._referencePhase.setCurrentIndex(max(0, self._referencePhase.findData(_ref)))
        self._interfaceCompression.setText(  # GG-628..633, GG-736
            self._value(base + '/eulerEuler/interfaceCompression', '') or '')
        self._loadPhaseOrder(rname)  # GG-266

        cavXfer = RegionDB.getXPath(rname) + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]'
        cavBase = cavXfer + '/cavitation'
        self._setCombo(self._cavitationModel, self._value(cavBase + '/model', 'none'))
        self._updateCompressibleOnlyCavitation()
        self._updateCavitationVapourVisibility()
        self._onCavitationModelChanged(self._cavitationModel.currentData())
        self._pSat.setText(self._value(cavBase + '/vaporizationPressure', '2300'))
        self._populatePhaseCombo(self._cavitationLiquid)
        self._populatePhaseCombo(self._cavitationVapour)
        self._setCombo(self._cavitationLiquid, self._value(cavXfer + '/from', ''))
        self._setCombo(self._cavitationVapour, self._value(cavXfer + '/to', ''))
        fv = ModelsDB.getConstantFvModels(self._db)
        self._setCombo(self._cavitationCoeffStyle, fv['cavitation']['coeffStyle'])
        self._vofTurbulenceDamping.setChecked(fv['vofTurbulenceDamping']['enabled'])
        self._vofTurbulenceDampingDelta.setText(fv['vofTurbulenceDamping']['delta'])
        self._phaseLimitStabilisation.setChecked(fv['phaseLimitStabilisation']['enabled'])
        self._phaseLimitField.setText(fv['phaseLimitStabilisation']['field'])
        self._phaseLimitRate.setText(fv['phaseLimitStabilisation']['rate'])
        self._phaseLimitResidualAlpha.setText(fv['phaseLimitStabilisation']['residualAlpha'])

        # Load Population Balance settings
        pbe_xpath = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/populationBalance'
        self._pbeName.setText(self._value(pbe_xpath + '/name', 'bubbles'))
        self._pbeNGroups.setValue(int(float(self._value(pbe_xpath + '/nGroups', '5'))))
        self._setCombo(self._pbeSizingType, self._value(pbe_xpath + '/sizingType', 'uniform'))
        self._pbeMinDiameter.setText(self._value(pbe_xpath + '/minDiameter', '1e-3'))
        self._pbeMaxDiameter.setText(self._value(pbe_xpath + '/maxDiameter', '12e-3'))
        
        # Populate continuous phase dropdown
        self._pbeContinuousPhase.clear()
        primary_mid, secondaries_mids = self._phaseMids()
        all_mids = [primary_mid] + secondaries_mids
        for mid in all_mids:
            if mid:
                name = MaterialDB.getOpenfoamName(mid)
                self._pbeContinuousPhase.addItem(name, name)
        
        self._setCombo(self._pbeContinuousPhase, self._value(pbe_xpath + '/continuousPhase', ''))
        self._setCombo(self._pbeShapeModel, self._value(pbe_xpath + '/shapeModel', 'spherical'))
        self._pbeFractalDf.setText(self._value(pbe_xpath + '/fractalDf', '').strip())
        self._pbeFractalAlphaC.setText(self._value(pbe_xpath + '/fractalAlphaC', '').strip())
        self._setCombo(self._pbeCoalescenceModel, self._value(pbe_xpath + '/coalescenceModel', 'none'))
        self._setCombo(self._pbeBreakupModel, self._value(pbe_xpath + '/breakupModel', 'none'))
        self._loadPbeCoalescenceCoeffs(pbe_xpath)
        self._loadPbeGeneric(pbe_xpath)
        try:
            self._pbeSourceUpdateInterval.setValue(
                int(self._value(pbe_xpath + '/sourceUpdateInterval', '1') or 1))
        except ValueError:
            self._pbeSourceUpdateInterval.setValue(1)
        self._pbeInitDefault.setText(self._value(pbe_xpath + '/initDefaultPhaseDistribution', '0.0')); self._pbeNCorrectors.setValue(int(float(self._value(pbe_xpath + '/nCorrectors', '1') or 1))); self._pbeTolerance.setText(self._value(pbe_xpath + '/tolerance', '1e-4')); self._pbeScale.setChecked(self._value(pbe_xpath + '/scale', 'true') == 'true'); self._pbeSolveOnFinalIterOnly.setChecked(self._value(pbe_xpath + '/solveOnFinalIterOnly', 'false') == 'true')  # noqa: E702
        # GG-789, GG-795
        self._refreshPbeInitDistPhases(useTable=False)
        self._setCombo(self._pbeInitDistPhase, self._value(pbe_xpath + '/initialDistribution/phase', ''))
        self._setCombo(self._pbeInitDistQ, self._value(pbe_xpath + '/initialDistribution/Q', '3'))
        self._pbeInitDistPoints.setPlainText(self._value(pbe_xpath + '/initialDistribution/points', ''))
        
        # FF-0111: the two function-object checkboxes are deleted; nothing
        # could emit what they named (see the note where they were built).

        self._onPbeCheckboxChanged()
        
        self._refresh()

    def _refresh(self):
        rname = self._activeRegion()
        # The single-region default region has the empty-string name (''), which is
        # a VALID region — bail only when there is genuinely no region, not when the
        # name is falsy (the old `if not rname` broke multiphase authoring for the
        # default region: phase table never populated, interactions never saved).
        if not self._db.getRegions():
            self._phaseTable.setRowCount(0)
            self._surfaceTable.setRowCount(0)
            self._pairTable.setRowCount(0)
            self._heatTable.setRowCount(0)
            return

        primary, _ = self._phaseMids()
        if not primary:
            self._phaseTable.setRowCount(0)
            self._surfaceTable.setRowCount(0)
            self._pairTable.setRowCount(0)
            self._heatTable.setRowCount(0)
            return

        selected_model = self._selectedModel()
        
        # Show/Hide groups based on selected model
        self._vofGroup.setVisible(selected_model in ('volumeOfFluid', 'compressibleVoF', 'eulerEuler'))  # Euler: sigma per pair, LWB-139
        self._driftGroup.setVisible(selected_model == 'driftFlux')
        self._eulerGroup.setVisible(selected_model == 'eulerEuler')
        self._heatGroup.setVisible(selected_model == 'eulerEuler')

        # Load values into tables
        self._loadPhaseTable()
        self._loadSurfaceTable()
        self._loadPairTable()
        self._loadHeatTable()
        self._loadBoundaryCouplingTable()
        self._updateModelNotes()
        self._updateValidation()
        self._refreshDictionaryPreview()

    def _activeRegion(self):
        regions = self._db.getRegions()
        return regions[0] if regions else ''

    def _refreshPbeInitDistPhases(self, useTable=True):
        """FA-A34-5 / RV-X3-2: offer only phases whose diameter model is
        velocityGroup; populationBalanceSetSizeDistribution.C:177-184 refCasts
        the named phase's diameter model to velocityGroup (fatal otherwise)."""
        primary, secondaries = self._phaseMids()
        base = RegionDB.getXPath(self._activeRegion()) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
        current = self._pbeInitDistPhase.currentData()
        self._pbeInitDistPhase.clear()
        for mid in secondaries:
            if not mid:
                continue
            combo = _liveCell(self._phaseTable, f'phaseDiameterModel_{mid}') if useTable else None
            if combo is not None:
                d_model = combo.currentText()
            else:
                xp = f'{base}/pair[continuous="{primary}"][dispersed="{mid}"]/diameterModel'
                d_model = self._db.getValue(xp) if self._db.exists(xp) else 'constant'
            if d_model == 'velocityGroup':
                name = MaterialDB.getOpenfoamName(mid)
                self._pbeInitDistPhase.addItem(name, name)
        if current:
            self._setCombo(self._pbeInitDistPhase, current)

    def _phaseMids(self):
        rname = self._activeRegion()
        # '' is the valid single-region default region name; bail only when there is
        # no region at all, so the phase table populates for the default region.
        if not self._db.getRegions():
            return '', []
        try:
            primary = RegionDB.getMaterial(rname)
        except Exception:
            logger.exception('Failed to resolve primary material for region %s', rname)
            primary = ''
        try:
            secondaries = RegionDB.getSecondaryMaterials(rname)
        except Exception:
            logger.exception('Failed to resolve secondary materials for region %s', rname)
            secondaries = []
        return primary, secondaries

    def _phaseName(self, mid):
        if not mid:
            return ''
        return MaterialDB.getOpenfoamName(mid)

    # Per-phase momentumTransport models offered in the phase-table Turbulence
    # column (col 8). 'Region default' (empty data) inherits the region-wide
    # turbulence selection; a concrete model writes momentumTransport.<phase>.
    _PHASE_TURBULENCE_MODELS = (
        'laminar', 'kOmegaSST', 'kOmegaSSTSato', 'mixtureKEpsilon',
        'continuousGasKEpsilon', 'RNGkEpsilon', 'phasePressure',
        # GG-432 (t179): the multiphaseEuler-only LES models, v13
        # multiphaseEuler/momentumTransportModels/momentumTransportModels.C.
        'NicenoKEqn', 'continuousGasKEqn', 'SmagorinskyZhang',
    )

    def _phaseHasGranular(self, pair_xpath):
        """FF-0112: does the Euler pair dialog already govern this phase?

        The Turbulence column and the Euler pair dialog's kinetic-theory
        block write into the same pair and used to be unable to see each
        other, so a user could author two settings only one of which
        survived. This is the subordinate side, and it is the one that
        gets disabled.
        """
        try:
            xpath = pair_xpath + '/granular/enabled'
            return (self._db.exists(xpath)
                    and self._db.getValue(xpath) == 'true')
        except Exception:
            logger.exception('Failed to read the granular flag at %s',
                             pair_xpath)
            return False

    def _buildPhaseTurbulenceCombo(self, current, granular=False):
        """Turbulence-model picker shared by the continuous (row 0) and dispersed
        phase rows, so per-phase turbulence is one coherent column across the whole
        table rather than a continuous/dispersed split."""
        combo = QComboBox(self._phaseTable)
        combo.setObjectName('buildPhaseTurbulenceComboCombo')
        combo.addItem(self.tr('Region default'), '')
        for m in self._PHASE_TURBULENCE_MODELS:
            combo.addItem(m, m)
        idx = combo.findData(current or '')
        if idx >= 0:
            combo.setCurrentIndex(idx)
        if granular:
            # FF-0112. Shown, not hidden: the user has to be able to
            # see that this column is not what governs the phase, and
            # the stored selection is left in the database so that
            # clearing the kinetic-theory checkbox brings it back.
            combo.insertItem(0, self.tr('Kinetic theory (granular)'),
                             '__granular__')
            combo.setCurrentIndex(0)
            combo.setEnabled(False)
            combo.setToolTip(self.tr(
                'Momentum transport for this phase is governed by the '
                'kinetic-theory settings in the Euler pair dialog. '
                'Clear the kinetic theory checkbox there to select a '
                'turbulence model here.'))
        return combo

    def _loadPhaseTable(self):
        primary, secondaries = self._phaseMids()
        rows = [('Primary / continuous', primary)] + [('Secondary / dispersed', mid) for mid in secondaries]
        self._phaseTable.setRowCount(len(rows))
        
        is_euler = (self._selectedModel() == 'eulerEuler')
        if is_euler:
            # GG-306 Stationary, GG-790 alphaMax, GG-345 per-phase blending
            self._phaseTable.setColumnCount(14)
            self._phaseTable.setHorizontalHeaderLabels([
                self.tr('Role'), self.tr('Material'), self.tr('Phase'),
                self.tr('OpenFOAM Name'), self.tr('Source'),
                self.tr('Diameter Model'), self.tr('Diameter (m)'), self.tr('Residual Alpha'),
                self.tr('Turbulence'), self.tr('Prt'), self.tr('Stationary'), self.tr('alphaMax'),
                self.tr('Blend Full'), self.tr('Blend Partial')
            ])
        else:
            self._phaseTable.setColumnCount(5)
            self._phaseTable.setHorizontalHeaderLabels([
                self.tr('Role'), self.tr('Material'), self.tr('Phase'), 
                self.tr('OpenFOAM Name'), self.tr('Source')
            ])

        base = RegionDB.getXPath(self._activeRegion()) + '/phaseInteractions/interactionModels/eulerEuler/pairs'

        for row, (role, mid) in enumerate(rows):
            self._phaseTable.setItem(row, 0, QTableWidgetItem(self.tr(role)))
            self._phaseTable.setItem(row, 1, QTableWidgetItem(MaterialDB.getName(mid)))
            self._phaseTable.item(row, 1).setData(Qt.UserRole, mid)
            self._phaseTable.setItem(row, 2, QTableWidgetItem(MaterialDB.getPhase(mid).value))
            self._phaseTable.setItem(row, 3, QTableWidgetItem(self._phaseName(mid)))
            self._phaseTable.setItem(row, 4, QTableWidgetItem(self.tr('Materials tab')))
            
            if is_euler:
                if row == 0:
                    # Primary (continuous) phase: it has no interaction pair, so
                    # its diameter model is authored on the dedicated
                    # eulerEuler/primaryDiameterModel element (Grossetete liquid=none).
                    euler = base[:-len('/pairs')]
                    p_model = self._db.getValue(euler + '/primaryDiameterModel') if self._db.exists(euler + '/primaryDiameterModel') else 'constant'
                    p_dia = self._db.getValue(euler + '/primaryDiameter') if self._db.exists(euler + '/primaryDiameter') else '1e-4'
                    p_combo = QComboBox(self._phaseTable)
                    p_combo.setObjectName(f'phasePrimaryDiameterModel_{mid}')
                    # GG-309 (t173 bed air: isothermal d0 3e-3 p0 1e5): the
                    # writer builds isothermalCoeffs for the primary with d0
                    # from primaryDiameter (phase_properties_euler.py).
                    p_combo.addItems(['constant', 'isothermal', 'none'])
                    p_combo.setCurrentText(p_model if p_model in ('constant', 'isothermal', 'none') else 'constant')
                    self._phaseTable.setCellWidget(row, 5, p_combo)
                    self._phaseTable.setCellWidget(row, 6, QLineEdit(str(p_dia), self._phaseTable))
                    # GG-815/GG-889, LWB-027 (t181, t186: water 1e-3): the
                    # primary phase's residualAlpha, read by the writer from
                    # eulerEuler/primaryResidualAlpha; blank = writer default.
                    p_res = (self._db.getValue(euler + '/primaryResidualAlpha')
                             if self._db.exists(euler + '/primaryResidualAlpha') else '') or ''
                    p_res_edit = QLineEdit(str(p_res), self._phaseTable)
                    p_res_edit.setObjectName(f'phasePrimaryResidualAlpha_{mid}')
                    p_res_edit.setPlaceholderText('1e-6')
                    self._phaseTable.setCellWidget(row, 7, p_res_edit)

                    # Per-phase turbulence for the continuous phase — same column as
                    # the dispersed rows, stored on dedicated primary elements since
                    # the continuous phase has no interaction pair (mirrors
                    # primaryDiameterModel). Grossetete: liquid = kOmegaSSTSato.
                    p_tmodel = self._db.getValue(euler + '/primaryMomentumTransportModel') if self._db.exists(euler + '/primaryMomentumTransportModel') else ''
                    self._phaseTable.setCellWidget(row, 8, self._buildPhaseTurbulenceCombo(p_tmodel))
                    p_prt = self._db.getValue(euler + '/primaryThermoTransportPrt') if self._db.exists(euler + '/primaryThermoTransportPrt') else ''
                    p_prt_edit = QLineEdit(str(p_prt), self._phaseTable)
                    p_prt_edit.setObjectName(f'phasePrimaryPrt_{mid}')
                    p_prt_edit.setPlaceholderText(self.tr('(none)'))
                    p_prt_edit.setToolTip(self.tr('Turbulent Prandtl number (eddyDiffusivity). Blank = not written.'))
                    self._phaseTable.setCellWidget(row, 9, p_prt_edit)
                    from foamflow.openfoam.constant.phase_transport_options import (
                        primaryKey, phaseIsMulticomponent, refreshChoiceCombo)
                    _multi = phaseIsMulticomponent(self._activeRegion(), mid)   # AUD-020b
                    from foamflow.openfoam.constant.phase_transport_options import phaseRunsLES
                    _les = phaseRunsLES(p_tmodel)  # FA-A20-2
                    for _k, _w in self._primaryTransport.items():
                        _xp = euler + '/' + primaryKey(_k)
                        _sv = (self._db.getValue(_xp) or '').strip() if self._db.exists(_xp) else ''
                        if isinstance(_w, QComboBox):
                            refreshChoiceCombo(_w, _k, _multi, _sv, _les)
                            _w.setCurrentIndex(max(0, _w.findData(_sv)))
                        else:
                            _w.setText(_sv)
                else:
                    # Dispersed phase: read pair values
                    pair_xpath = f'{base}/pair[continuous="{primary}"][dispersed="{mid}"]'
                    d_model = self._db.getValue(pair_xpath + '/diameterModel') if self._db.exists(pair_xpath + '/diameterModel') else 'constant'
                    # For isothermal the Diameter (m) field holds d0 (reference
                    # bubble diameter); p0 defaults to the operating pressure.
                    if d_model == 'isothermal':
                        diameter = self._db.getValue(pair_xpath + '/isothermalD0') if self._db.exists(pair_xpath + '/isothermalD0') else '3e-3'
                    elif d_model == 'velocityGroup':
                        diameter = self._db.getValue(pair_xpath + '/sizeGroups') if self._db.exists(pair_xpath + '/sizeGroups') else '1e-3 2e-3 3e-3'
                    else:
                        diameter = self._db.getValue(pair_xpath + '/diameter') if self._db.exists(pair_xpath + '/diameter') else '1e-3'
                    residual = self._db.getValue(pair_xpath + '/residualAlpha') if self._db.exists(pair_xpath + '/residualAlpha') else '1e-6'

                    combo = QComboBox(self._phaseTable)
                    combo.setObjectName(f'phaseDiameterModel_{mid}')
                    combo.addItems(['constant', 'isothermal', 'IATE', 'velocityGroup', 'residualDiameter', 'none',
                                    'fixedInterfacialArea', 'linearTsub'])  # MOD-023; FA-RC-5: no spherical (not selectable in v13)
                    combo.setCurrentText(d_model)
                    combo.currentTextChanged.connect(lambda _t: self._refreshPbeInitDistPhases())  # RV-X3-2
                    self._phaseTable.setCellWidget(row, 5, combo)

                    d_edit = QLineEdit(str(diameter), self._phaseTable)
                    d_edit.setObjectName(f'phaseDiameter_{mid}')
                    d_edit.setToolTip(self.tr('Bubble/particle diameter (m). For isothermal this is d0.'))
                    self._phaseTable.setCellWidget(row, 6, d_edit)
                    
                    r_edit = QLineEdit(str(residual), self._phaseTable)
                    r_edit.setObjectName(f'phaseResidualAlpha_{mid}')
                    self._phaseTable.setCellWidget(row, 7, r_edit)

                    # Per-phase turbulence (T3.6): a dispersed phase may run a
                    # different momentumTransport model than the region-wide one.
                    t_model = self._db.getValue(pair_xpath + '/momentumTransportModel') if self._db.exists(pair_xpath + '/momentumTransportModel') else ''
                    self._phaseTable.setCellWidget(
                        row, 8, self._buildPhaseTurbulenceCombo(
                            t_model, self._phaseHasGranular(pair_xpath)))

                    # Per-phase turbulent Prandtl number (thermophysicalTransport).
                    prt = self._db.getValue(pair_xpath + '/thermoTransportPrt') if self._db.exists(pair_xpath + '/thermoTransportPrt') else ''
                    prt_edit = QLineEdit(str(prt), self._phaseTable)
                    prt_edit.setObjectName(f'phasePrt_{mid}')
                    prt_edit.setPlaceholderText(self.tr('(none)'))
                    prt_edit.setToolTip(self.tr('Turbulent Prandtl number (eddyDiffusivity). Blank = not written.'))
                    self._phaseTable.setCellWidget(row, 9, prt_edit)

                    # GG-306..308, GG-342..345 (t173 bed, t174 boilingBed): a
                    # packed fixed-bed phase is pureStationaryPhaseModel; the
                    # writers read the pair's stationaryPhase element.
                    st_box = QCheckBox(self._phaseTable)
                    st_box.setObjectName(f'phaseStationary_{mid}')
                    st_box.setToolTip(self.tr(
                        'Stationary (fixed-bed) phase: pureStationaryPhaseModel, '
                        'no velocity, turbulence or momentum transport, and '
                        'blending thresholds of none.'))
                    st_box.setChecked(
                        self._db.exists(pair_xpath + '/stationaryPhase')
                        and (self._db.getValue(pair_xpath + '/stationaryPhase') or '').strip().lower() == 'true')
                    # GG-310 follow-up: a solid material is only ever a
                    # stationary phase (heSolidThermo), so the box is fixed.
                    from foamflow.openfoam.constant.phase_properties_euler import is_solid_material
                    if is_solid_material(mid):
                        st_box.setChecked(True)
                        st_box.setEnabled(False)
                    self._phaseTable.setCellWidget(row, 10, st_box)

                    # GG-790 (t182, t187: particles 0.62): maximum packing,
                    # phaseModel.C:124 (default 1.0). Kinetic theory writes
                    # its own, so the edit is off while that governs.
                    am_edit = QLineEdit(self._phaseTable)
                    am_edit.setObjectName(f'phaseAlphaMax_{mid}')
                    am_edit.setPlaceholderText('1.0')
                    am_edit.setText(self._db.getValue(pair_xpath + '/alphaMax')
                                    if self._db.exists(pair_xpath + '/alphaMax') else '')
                    if self._phaseHasGranular(pair_xpath):
                        am_edit.setEnabled(False)
                        am_edit.setToolTip(self.tr('Set by the kinetic-theory settings in the Euler pair dialog.'))
                    else:
                        am_edit.setToolTip(self.tr('Maximum packing fraction (alphaMax). Blank = not written (1.0).'))
                    self._phaseTable.setCellWidget(row, 11, am_edit)

                # GG-345 (t174 boilingBed: gas 0.7/0.5, liquid 0.5/0.3): this
                # phase's linear-blending thresholds, read by
                # blending_scope.effective_blending from
                # blending/blendingFull.<phase> / blendingPartial.<phase>.
                # Blank = the uniform Blending values.
                bxp = base[:-len('/pairs')] + '/blending'
                pname = self._phaseName(mid)
                for col, tag, oname in ((12, 'blendingFull', 'phaseBlendFull'),
                                        (13, 'blendingPartial', 'phaseBlendPartial')):
                    b_edit = QLineEdit(self._phaseTable)
                    b_edit.setObjectName(f'{oname}_{mid}')
                    _bxp = f'{bxp}/{tag}.{pname}'
                    b_edit.setText((self._db.getValue(_bxp) or '') if self._db.exists(_bxp) else '')
                    b_edit.setPlaceholderText(self.tr('(uniform)'))
                    b_edit.setToolTip(self.tr(
                        'This phase\'s min%sContinuousAlpha for linear blending. '
                        'Blank = the uniform value.') % ('Fully' if col == 12 else 'Partly'))
                    self._phaseTable.setCellWidget(row, col, b_edit)
        refitTable(self._phaseTable)

    def _loadSurfaceTable(self):
        rname = self._activeRegion()
        # LWB-015 (batch58 t048): one row per unordered pair. A legacy project
        # can hold the same pair twice (before LWB-097); both rows bind the
        # one address surfaceTension[mid=a][mid=b], so the untouched duplicate
        # overwrote the typed sigma on save.
        seen = set()
        rows = []
        for st in self._db.getSurfaceTensions(rname):
            key = frozenset(st[:2])
            if key not in seen:
                seen.add(key)
                rows.append(st)
        self._surfaceTable.setRowCount(len(rows))
        for row, (mid1, mid2, value) in enumerate(rows):
            self._surfaceTable.setItem(row, 0, QTableWidgetItem(MaterialDB.getName(mid1)))
            self._surfaceTable.setItem(row, 1, QTableWidgetItem(MaterialDB.getName(mid2)))
            model_combo = QComboBox(self._surfaceTable)
            model_combo.setObjectName(f'surfaceTensionModel_{mid1}_{mid2}')
            model_combo.addItem(self.tr('Constant'), SurfaceTensionDB.MODEL_CONSTANT)
            # FA-RC-7: temperatureDependent sigma looks up T
            # (temperatureDependentSurfaceTension.C:87); the incompressible
            # families create no T, so it is offered only where T exists.
            if self._selectedFamily() not in _NO_T_FAMILIES + ('multiphaseEuler',):  # FF-0776: Euler sigma is constant only
                model_combo.addItem(self.tr('Temperature dependent'), SurfaceTensionDB.MODEL_TEMPERATURE_DEPENDENT)
            model_combo.setProperty('mids', (mid1, mid2))
            model = self._offerLiquidSigma(model_combo, rname, mid1, mid2)
            model_combo.setCurrentIndex(max(0, model_combo.findData(model)))
            self._surfaceTable.setCellWidget(row, 2, model_combo)

            value_edit = QLineEdit(str(value), self._surfaceTable)
            value_edit.setObjectName(f'surfaceTensionValue_{mid1}_{mid2}')
            self._surfaceTable.setCellWidget(row, 3, value_edit)

            liquid_combo = QComboBox(self._surfaceTable)
            liquid_combo.setObjectName(f'surfaceTensionLiquid_{mid1}_{mid2}')
            from foamflow.base.material.material import Phase
            offered = [mid for mid in (mid1, mid2) if MaterialDB.getPhase(mid) is not Phase.GAS]
            for mid in (offered or (mid1, mid2)):
                liquid_combo.addItem(MaterialDB.getName(mid), mid)
            liquid_mid = SurfaceTensionDB.getLiquidPhase(rname, mid1, mid2, self._db)
            liquid_combo.setCurrentIndex(max(0, liquid_combo.findData(liquid_mid)))
            self._surfaceTable.setCellWidget(row, 4, liquid_combo)

            fn_widget = Function1ScalarWidget(self._surfaceTable)
            fn_widget.setup([Function1Type.CONSTANT, Function1Type.TABLE])
            fn_widget.setData(SurfaceTensionDB.getTemperatureDependent(rname, mid1, mid2, self._db))
            self._surfaceTable.setCellWidget(row, 5, fn_widget)

            model_combo.currentIndexChanged.connect(
                lambda _index, mc=model_combo, ve=value_edit, lc=liquid_combo, fw=fn_widget:
                    self._syncSurfaceRowEditors(mc, ve, lc, fw)
            )
            self._gateSurfaceRowOnPhaseCount(model_combo, value_edit, liquid_combo, fn_widget)
        refitTable(self._surfaceTable)

    def _syncSurfaceRowEditors(self, model_combo, value_edit, liquid_combo, fn_widget):
        model = model_combo.currentData()
        value_edit.setEnabled(model == SurfaceTensionDB.MODEL_CONSTANT)
        liquid_combo.setEnabled(model == SurfaceTensionDB.MODEL_LIQUID_PROPERTIES)
        fn_widget.setEnabled(model == SurfaceTensionDB.MODEL_TEMPERATURE_DEPENDENT)

    def _loadPairTable(self):
        rname = self._activeRegion()
        primary, secondaries = self._phaseMids()
        # FA-A56-3: the backfill writes the live tree: models.multiphase.ensure_interactions
        _command('models.multiphase.ensure_interactions', {})
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
        pairElements = self._db.getElements(base + '/pair') if self._db.exists(base) else []
        for _combo in (self._pairAddContinuous, self._pairAddDispersed):
            _keep = _combo.currentData()
            _combo.blockSignals(True)
            _combo.clear()
            for _mid in [primary, *secondaries]:
                if _mid is not None:
                    _combo.addItem(MaterialDB.getName(_mid), str(_mid))
            if _keep is not None and _combo.findData(_keep) >= 0:
                _combo.setCurrentIndex(_combo.findData(_keep))
            _combo.blockSignals(False)
        self._pairTable.setRowCount(len(pairElements))
        for row, pair in enumerate(pairElements):
            c_mid = get_xml_text(pair, 'continuous')
            d_mid = get_xml_text(pair, 'dispersed')
            
            self._pairTable.setItem(row, 0, QTableWidgetItem(MaterialDB.getName(c_mid)))
            self._pairTable.setItem(row, 1, QTableWidgetItem(MaterialDB.getName(d_mid)))
            
            drag_m = get_xml_text(pair, 'dragModel', 'SchillerNaumann')
            lift_m = get_xml_text(pair, 'liftModel', 'none')
            vm_m = get_xml_text(pair, 'virtualMassModel', 'none')
            wl_m = get_xml_text(pair, 'wallLubricationModel', 'none')
            td_m = get_xml_text(pair, 'turbulentDispersionModel', 'none')
            
            self._pairTable.setItem(row, 2, QTableWidgetItem(drag_m))
            self._pairTable.setItem(row, 3, QTableWidgetItem(lift_m))
            self._pairTable.setItem(row, 4, QTableWidgetItem(vm_m))
            self._pairTable.setItem(row, 5, QTableWidgetItem(wl_m))
            self._pairTable.setItem(row, 6, QTableWidgetItem(td_m))
            
            self._pairTable.item(row, 0).setData(Qt.UserRole, (c_mid, d_mid))
            # Action button to configure
            btn = QPushButton(self.tr("Configure..."), self._pairTable)
            btn.setObjectName(f'pairConfigure_{c_mid}_{d_mid}')
            btn.clicked.connect(lambda _, c=c_mid, d=d_mid: self._configurePair(c, d))
            # LWB-093 (t180, t181): a pair whose continuous phase is not the
            # region primary is kept by ensurePhaseInteractionModels (an
            # N-phase matrix authors such pairs), so the pairs of a FORMER
            # primary stayed forever and could not be deleted. Offer removal
            # for exactly those; the derived primary pairs are re-seeded anyway.
            if str(c_mid) != str(primary):
                cell = QWidget(self._pairTable)
                h = QHBoxLayout(cell)
                h.setContentsMargins(0, 0, 0, 0)
                h.addWidget(btn)
                rm = QPushButton(self.tr("Remove"), cell)
                rm.setObjectName(f'pairRemove_{c_mid}_{d_mid}')
                rm.setToolTip(self.tr(
                    'Remove this pair (its continuous phase is not the primary '
                    'phase, e.g. left over from an earlier primary).'))
                rm.clicked.connect(lambda _, c=c_mid, d=d_mid: self._removePair(c, d))
                h.addWidget(rm)
                self._pairTable.setCellWidget(row, 7, cell)
                if (str(c_mid), str(d_mid)) in self._removedPairs:
                    self._pairTable.setRowHidden(row, True)
            else:
                self._pairTable.setCellWidget(row, 7, btn)
        refitTable(self._pairTable)

    def _pbeCoalescenceCoeffs(self, model):
        """Coefficient entries of the coalescence stack (blank = v13 default)."""
        out = {}
        if model == 'PrinceBlanch':
            for key, combo in self._pbePBSwitches.items():
                out[key] = combo.currentData()
            edits = self._pbePBCoeffs
        elif model == 'LehrMilliesMewes':
            edits = self._pbeLMMCoeffs
        else:
            return self._pbeGenericCoeffs('coalescence', model)
        for key, edit in edits.items():
            if edit.text().strip():
                out[key] = edit.text().strip()
        return out

    def _pbeGenericCoeffs(self, kind, model):
        """KPBE: entries of a catalogue model (blank = not written)."""
        out = {}
        w = self._pbeGeneric.get((kind, model))
        if not w:
            return out
        for key, combo in w['switches'].items():
            out[key] = combo.currentData()
        for key, edit in w['edits'].items():
            if edit.text().strip():
                out[key] = edit.text().strip()
        return out

    def _pbeStackEntry(self, tree_key, pbe_xpath):
        """First entry of a stored model stack and the stack length."""
        try:
            import yaml as _yaml
            raw = self._value(pbe_xpath + '/' + tree_key, '')
            stack = _yaml.safe_load(raw) if raw else None
            if isinstance(stack, list) and stack and isinstance(stack[0], dict):
                return stack[0], len(stack)
        except Exception:  # noqa: BLE001
            logger.debug('PBE tree %s unreadable', tree_key, exc_info=True)
        return {}, 0

    def _loadPbeGeneric(self, pbe_xpath):
        """KPBE: fill the catalogue-model widgets from the stored stacks."""
        from foamflow.openfoam.constant import pbe_models as _pm
        for kind, tree_key in (('coalescence', 'coalescenceModelsTree'),
                               ('binaryBreakup', 'binaryBreakupModelsTree'),
                               ('breakup', 'breakupModelsTree'),
                               ('daughter', 'breakupModelsTree')):
            entry, _n = self._pbeStackEntry(tree_key, pbe_xpath)
            for (k, model), w in self._pbeGeneric.items():
                if k != kind:
                    continue
                if kind == 'daughter':
                    hit = entry.get('daughterSizeDistributionModel') == model
                else:
                    hit = entry.get('_model') == model
                for key, combo in w['switches'].items():
                    v = entry.get(key) if hit else None
                    v = {True: 'on', False: 'off'}.get(v, v)
                    if v is not None and combo.findData(str(v)) >= 0:
                        combo.setCurrentIndex(combo.findData(str(v)))
                for key, edit in w['edits'].items():
                    edit.setText(str(entry[key]) if hit and key in entry
                                 else edit.property('ffSample') or '')
        entry, n = self._pbeStackEntry('breakupModelsTree', pbe_xpath)
        dsd = entry.get('daughterSizeDistributionModel')
        if dsd and self._pbeDaughterModel.findData(str(dsd)) >= 0:
            self._pbeDaughterModel.setCurrentIndex(self._pbeDaughterModel.findData(str(dsd)))
        # A stored unary stack the page cannot show (several entries, a model
        # outside the catalogue) is kept untouched on save.
        known = entry.get('_model') in _pm.BREAKUP
        self._pbeUnaryKeep = bool(n) and (n > 1 or not known)
        if n == 1 and known:
            self._setCombo(self._pbeUnaryBreakupModel, entry['_model'])
        elif not n:
            self._setCombo(self._pbeUnaryBreakupModel, 'none')

    def _loadPbeCoalescenceCoeffs(self, pbe_xpath):
        entry = {}
        try:
            import yaml as _yaml
            raw = self._value(pbe_xpath + '/coalescenceModelsTree', '')
            stack = _yaml.safe_load(raw) if raw else None
            if isinstance(stack, list) and stack and isinstance(stack[0], dict):
                entry = stack[0]
        except Exception:  # noqa: BLE001 - a malformed tree loads as defaults
            logger.debug('PBE coalescence tree unreadable', exc_info=True)
        for key, combo in self._pbePBSwitches.items():
            if key in entry:
                v = entry[key]
                v = {True: 'on', False: 'off'}.get(v, str(v))
                if combo.findData(v) >= 0:
                    combo.setCurrentIndex(combo.findData(v))
        model = entry.get('_model')
        for name, edits in (('PrinceBlanch', self._pbePBCoeffs),
                            ('LehrMilliesMewes', self._pbeLMMCoeffs)):
            for key, edit in edits.items():
                edit.setText(str(entry[key]) if model == name and key in entry else '')

    def _onAddPair(self):
        """Author a pair whose continuous phase may be any phase (GG-659).

        Written at once, like the per-pair Configure dialog; region_db
        backfills the structural fields. Interfacial models start as
        SchillerNaumann drag only (lift / virtual mass none) and are set
        with Configure.
        """
        c_mid = self._pairAddContinuous.currentData()
        d_mid = self._pairAddDispersed.currentData()
        if not c_mid or not d_mid or c_mid == d_mid:
            return
        key = (str(c_mid), str(d_mid))
        base = (RegionDB.getXPath(self._activeRegion())
                + '/phaseInteractions/interactionModels/eulerEuler/pairs')
        if key in self._removedPairs:
            self._removedPairs.discard(key)
        elif not self._db.exists(base + f'/pair[continuous="{c_mid}"][dispersed="{d_mid}"]'):
            # models.multiphase.add_pair: the pair, SchillerNaumann drag only,
            # in one transaction; region_db backfills the structural fields
            # when the tables reload below.
            _command('models.multiphase.add_pair', {'continuous': str(c_mid), 'dispersed': str(d_mid)})





        self._loadPairTable()
        self._loadHeatTable()

    @property
    def _removedPairs(self):
        if not hasattr(self, '_removedPairsSet'):
            self._removedPairsSet = set()
        return self._removedPairsSet

    def _removePair(self, continuous_mid, dispersed_mid):
        """Mark a non-primary pair for deletion on OK (LWB-093)."""
        key = (str(continuous_mid), str(dispersed_mid))
        self._removedPairs.add(key)
        for table in (self._pairTable, self._heatTable):
            for row in range(table.rowCount()):
                item = table.item(row, 0)
                if item is not None and item.data(Qt.UserRole) == key:
                    table.setRowHidden(row, True)

    def _onPairDoubleClicked(self, item):
        mids = self._pairTable.item(item.row(), 0).data(Qt.UserRole)
        if mids:
            self._configurePair(*mids)

    def _configurePair(self, continuous_mid, dispersed_mid):
        dlg = EulerPairDialog(self._activeRegion(), continuous_mid, dispersed_mid, self)
        if dlg.exec() == QDialog.Accepted:
            self._loadPairTable()
            self._refreshDictionaryPreview()

    def _loadHeatTable(self):
        rname = self._activeRegion()
        primary, secondaries = self._phaseMids()
        # FA-A56-3: the backfill writes the live tree: models.multiphase.ensure_interactions
        _command('models.multiphase.ensure_interactions', {})
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
        pairElements = self._db.getElements(base + '/pair') if self._db.exists(base) else []
        self._heatTable.setRowCount(len(pairElements))
        self._heatRows = []
        self._heatCoeffEdits = {}  # FA-A19-2: row -> {coefficient: QLineEdit}
        
        for row, pair in enumerate(pairElements):
            c_mid = get_xml_text(pair, 'continuous')
            d_mid = get_xml_text(pair, 'dispersed')
            
            self._heatTable.setItem(row, 0, QTableWidgetItem(MaterialDB.getName(c_mid)))
            self._heatTable.setItem(row, 1, QTableWidgetItem(MaterialDB.getName(d_mid)))
            self._heatTable.item(row, 0).setData(Qt.UserRole, (c_mid, d_mid))
            self._heatTable.setRowHidden(row, (c_mid, d_mid) in self._removedPairs)

            model = get_xml_text(pair, 'heatTransferModel', 'RanzMarshall')
            # A blank residualAlpha is a valid choice (v13 then uses
            # sqrt(alphaR1*alphaR2), heatTransferModel.C:64-77), so an existing
            # empty element loads blank instead of reverting to 1e-4.
            if pair.find('{https://foamflow.org}heatTransferResidualAlpha') is not None:
                res = get_xml_text(pair, 'heatTransferResidualAlpha', '') or ''
            else:
                res = '1e-4'
            both = (get_xml_text(pair, 'heatTransferBothWays', 'false') or '').strip().lower() == 'true'
            
            heat_combo = self._combo(self._registry.euler_options().get('heatTransferModels', {}), model)
            # One combo per phase pair, so the name carries the row. Named at
            # all because these are table CELL widgets: unnamed they harvest as
            # '<unnamed QComboBox #N>', which is positional and silently
            # re-points any axis addressing one when a combo is added anywhere
            # in this dialog.
            heat_combo.setObjectName(f'eulerHeatTransferModel_{row}')
            res_edit = QLineEdit(res, self._heatTable)
            res_edit.setObjectName(f'eulerHeatTransferResidualAlpha_{row}')
            res_edit.setPlaceholderText(self.tr('(v13 default)'))
            # GG-813: the same model also acts the other way round
            # (<continuous>_dispersedIn_<dispersed>), as t026/t178/t179 write.
            both_box = QCheckBox(self._heatTable)
            both_box.setObjectName(f'eulerHeatTransferBothWays_{row}')
            both_box.setChecked(both)
            both_box.setEnabled(c_mid == primary)
            # GG-729 (t173 bed): per-side `_inThe_` entries under the inline
            # linear heat blending (heat_transfer._build_pair_heat).
            side_box = QCheckBox(self._heatTable)
            side_box.setObjectName(f'eulerHeatTransferPerSide_{row}')
            side_box.setChecked(
                (get_xml_text(pair, 'heatPerSide', 'false') or '').strip().lower() == 'true')
            side_box.setToolTip(self.tr(
                'Heat Blending "linear (inline)": write <dispersed>_dispersedIn_<continuous>'
                '_inThe_<phase> entries, spherical in the dispersed phase and this model '
                'in the continuous phase.'))

            self._heatTable.setCellWidget(row, 2, heat_combo)
            self._heatTable.setCellWidget(row, 3, res_edit)
            self._heatTable.setCellWidget(row, 4, both_box)
            self._heatTable.setCellWidget(row, 5, side_box)
            # FA-A19-2: the model's own coefficient(s), heatTransfer_<name>.
            coeff_box = QWidget(self._heatTable)
            coeff_box.setObjectName(f'eulerHeatTransferCoeffs_{row}')
            QHBoxLayout(coeff_box).setContentsMargins(0, 0, 0, 0)
            stored = {child.tag.split('}', 1)[-1]: child.text or '' for child in pair}
            _fillHeatCoefficients(self, row, coeff_box, heat_combo.currentData(), stored)
            heat_combo.currentIndexChanged.connect(
                lambda _i, r=row, w=coeff_box, c=heat_combo, s=stored:
                self._heatTable.cellWidget(r, 6) is w and _fillHeatCoefficients(self, r, w, c.currentData(), s))  # PF-20: the live row only
            self._heatTable.setCellWidget(row, 6, coeff_box)
            self._heatRows.append((c_mid, d_mid, heat_combo, res_edit, both_box))
        refitTable(self._heatTable)

    def _onDriftModelChanged(self, model: str):
        rname = self._activeRegion()
        # '' is the valid single-region default name; bail only with no regions.
        if not self._db.getRegions():
            return
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/driftFlux'
        
        rv_models = self._registry.drift_flux_options().get('relativeVelocityModels', {})
        fields = rv_models.get(model, {}).get('coefficients', {})
        
        values = {}
        for name in fields:
            xpath_coeff = f"{base}/relativeVelocityCoeffs/{name}"
            if self._db.exists(xpath_coeff):
                values[name] = self._db.getValue(xpath_coeff)
            else:
                xpath_legacy = f"{base}/{name}"
                if self._db.exists(xpath_legacy):
                    values[name] = self._db.getValue(xpath_legacy)
        
        self._driftCoeffForm.setFields(fields, values)
        self._refreshDictionaryPreview()

    def _onCavitationModelChanged(self, model: str):
        rname = self._activeRegion()
        # '' is the valid single-region default name; bail only with no regions.
        if not self._db.getRegions():
            return
        base = (RegionDB.getXPath(rname)
                + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]/cavitation')
        fields = self._registry.vof_options().get('cavitationModels', {}).get(
            model, {}).get('coefficients', {})
        values = {}
        for name in fields:
            xpath_coeff = f'{base}/{model}/{name}'
            if self._db.exists(xpath_coeff):
                values[name] = self._db.getValue(xpath_coeff)
        self._cavitationCoeffForm.setFields(fields, values)
        self._refreshDictionaryPreview()

    def _onPackingModelChanged(self, model: str):
        rname = self._activeRegion()
        # '' is the valid single-region default name; bail only with no regions.
        if not self._db.getRegions():
            return
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/driftFlux'
        
        pk_models = self._registry.drift_flux_options().get('packingDispersionModels', {})
        fields = pk_models.get(model, {}).get('coefficients', {})
        
        values = {}
        for name in fields:
            xpath_pk = f"{base}/packingDispersionCoeffs/{name}"
            if self._db.exists(xpath_pk):
                values[name] = self._db.getValue(xpath_pk)
                
        self._packingCoeffForm.setFields(fields, values)
        self._refreshDictionaryPreview()

    def _combo(self, options, current):
        combo = QComboBox(self._pairTable)
        combo.setObjectName('comboCombo')
        for key, entry in options.items():
            combo.addItem(entry.get('label', key), key)
        self._setCombo(combo, current)
        return combo

    def _updateModelNotes(self):
        button = self._radioGroup.checkedButton()
        family = button.property('solverFamily') if button else 'off'
        
        families = self._registry.data().get('solver_families', {})
        family_info = families.get(family, {})
        
        if family == 'off':
            self._modelNotes.setText(self.tr('Single-phase flow. All multiphase phase and interaction dictionaries are inactive.'))
            self._solverInfo.setText(self.tr('No active multiphase solver.'))
        else:
            label = family_info.get('label', family)
            module = family_info.get('solver_module', 'N/A')
            fields = ", ".join(family_info.get('fields', []))
            thermal = family_info.get('thermal_contract', 'N/A')
            
            note_text = f"<b>Selected Family:</b> {label}<br>" \
                        f"<b>Solver Module:</b> {module}<br>" \
                        f"<b>Thermal Contract:</b> {thermal}<br>" \
                        f"<b>Required Fields:</b> {fields}"
            self._solverInfo.setText(note_text)

    def _updateValidation(self):
        primary, secondaries = self._phaseMids()
        num_phases = len(secondaries) + 1
        selected = self._selectedModel()
        messages = []
        try:
            cmd = previewSolver(
                multiphase_model=selected,
                compressible=GeneralDB.isCompressible() or selected == MultiphaseModel.COMPRESSIBLE_VOF.value,
                energy_on=ModelsDB.isEnergyModelOn() or selected in (
                    MultiphaseModel.COMPRESSIBLE_VOF.value, MultiphaseModel.EULER_EULER.value),
                num_phases=num_phases,
            )
            messages.append(format_solver_command(cmd))
        except SolverNotFound as e:
            messages.append(self.tr('No compatible OpenFOAM v13 solver for current settings.'))
            if e.family and e.family.blocking_work:
                messages.append(e.family.blocking_work)

        if selected != MultiphaseModel.OFF.value and not secondaries:
            messages.append(self.tr('Blocked: add at least one secondary phase in Materials.'))
        if selected == MultiphaseModel.DRIFT_FLUX.value and num_phases > 2:
            messages.append(self.tr('Guardrail: Drift Flux v1 is configured for two phases only.'))
        if selected == MultiphaseModel.DRIFT_FLUX.value and GeneralDB.isCompressible():
            messages.append(self.tr('Guardrail: Drift Flux is incompressible in this v13 implementation.'))
        if selected == MultiphaseModel.EULER_EULER.value and self._populationBalance.isChecked():
            messages.append(self.tr('Population balance is guarded until official v13 dictionary comparison is completed.'))
        st_note = self._surfaceTensionGuardrail(selected, num_phases)
        messages.extend([st_note] if st_note else [])
        messages += self._liquidPropertiesSigmaMessages(selected, num_phases)

        from foamflow.openfoam.v13.services.multiphase_validation_service import MultiphaseValidationService
        srv_errors = MultiphaseValidationService.validate(self._activeRegion())
        if srv_errors:  # FF-0881: every line the service returns is an error; its text need not say 'Error'
            messages.append(srv_errors if self.tr("Error") in srv_errors else self.tr("Error: ") + srv_errors)

        self._diagnosticsPanel.clearValidation()
        has_errors = False
        for msg in messages:
            if not msg.strip():
                continue
            if self.tr("Blocked") in msg or self.tr("No compatible") in msg or self.tr("Error") in msg:
                self._diagnosticsPanel.addValidationError(msg)
                has_errors = True
            elif self.tr("Guardrail") in msg or self.tr("Warning") in msg or self.tr("guarded") in msg:
                self._diagnosticsPanel.addValidationWarning(msg)
            else:
                self._diagnosticsPanel.addValidationSuccess(msg)

        if not has_errors and selected != MultiphaseModel.OFF.value:
            self._diagnosticsPanel.addValidationSuccess(self.tr("Success: Multiphase setup is valid."))

    def _surfaceTensionGuardrail(self, selected, num_phases):
        """FF-0072 / FF-0074. Report a stored model this encoding cannot carry.

        A surface-tension model is stored per material PAIR and survives every
        change of multiphase model, but only the two-phase VoF `sigma` block
        can carry one. multiphaseEuler's table registers `constant` alone
        (constantSurfaceTensionCoefficient.C:34-40) and the n-phase VoF
        `sigmas` list is a HashTable<scalar,...> with no selector at all
        (multiphaseVoFMixture.H:137-140).

        Both writers now log it, and nobody reads the log. This is the half
        the user can act on, and it is needed because neither offer is gated:
        the pair table adds `Temperature dependent` to every row regardless of
        phase count, and for eulerEuler the whole table is hidden while the
        value it set is still stored and still read.
        """
        if selected == MultiphaseModel.EULER_EULER.value:
            why = self.tr('multiphaseEuler registers only a constant surface tension')
        elif (selected == MultiphaseModel.VOLUME_OF_FLUID.value
                and num_phases > 2):
            why = self.tr('the n-phase sigmas list holds one number per pair')
        else:
            return ''

        rname = self._activeRegion()
        dropped = []
        for mid1, mid2, _value in self._db.getSurfaceTensions(rname):
            if (SurfaceTensionDB.getModel(rname, mid1, mid2, self._db)
                    != SurfaceTensionDB.MODEL_CONSTANT):
                dropped.append('%s/%s' % (MaterialDB.getName(mid1),
                                          MaterialDB.getName(mid2)))
        if not dropped:
            return ''
        return self.tr('Guardrail: %s, so the surface-tension model stored for %s is not written; a constant is written instead.') % (why, ', '.join(dropped))

    def _selectedModel(self):
        button = self._radioGroup.checkedButton()
        family = button.property('solverFamily') if button else 'off'
        if family == 'off':
            return 'off'
        elif family in ('incompressibleVoF', 'incompressibleMultiphaseVoF', 'compressibleVoF', 'compressibleMultiphaseVoF'):
            return 'volumeOfFluid'
        elif family == 'incompressibleDriftFlux':
            return 'driftFlux'
        elif family == 'multiphaseEuler':
            return 'eulerEuler'
        return 'off'

    def _pbeMissingInputs(self):
        """AUD-011 / AUD-019: the population-balance inputs v13 reads with no
        default and that are still blank, as readable lines. Empty when the
        balance is off or the case is not Euler-Euler."""
        if self._selectedModel() != MultiphaseModel.EULER_EULER.value:
            return []
        out = []
        _pt = getattr(self, '_primaryTransport', {})
        _tm, _sct = _pt.get('thermoTransportTurbulentModel'), _pt.get('thermoTransportSct')
        if _tm is not None and _sct is not None:
            _m = (_tm.currentData() if isinstance(_tm, QComboBox) else _tm.text()) or ''
            if _m in ('FickianEddyDiffusivity', 'nonUnityLewisEddyDiffusivity')                     and not _sct.text().strip():
                out.append('continuous phase transport %s: Sct' % _m)
        if not self._populationBalance.isChecked():
            out += self._fixedAreaMissing()
            out += self._velocityGroupWithoutPbe()
            return out
        from foamflow.openfoam.constant import pbe_models as _pm
        cm = self._pbeCoalescenceModel.currentData()
        if cm and cm != 'none':
            for k in _pm.missing_required('coalescence', cm, self._pbeCoalescenceCoeffs(cm)):
                out.append(f'{cm} (coalescence): {k}')
        bm = self._pbeBreakupModel.currentData()
        if bm and bm != 'none':
            for k in _pm.missing_required('binaryBreakup', bm, self._pbeGenericCoeffs('binaryBreakup', bm)):
                out.append(f'{bm} (binary breakup): {k}')
        um = self._pbeUnaryBreakupModel.currentData()
        if um and um != 'none' and not getattr(self, '_pbeUnaryKeep', False):
            for k in _pm.missing_required('breakup', um, self._pbeGenericCoeffs('breakup', um)):
                out.append(f'{um} (breakup): {k}')
            dm = self._pbeDaughterModel.currentData()
            for k in _pm.missing_required('daughter', dm, self._pbeGenericCoeffs('daughter', dm)):
                out.append(f'{dm} (daughter size distribution): {k}')
        if not self._pbeName.text().strip():
            out.append('Population Balance Name (an empty name writes empty keys)')
        for _lbl, _edit in (('Minimum Diameter', self._pbeMinDiameter),
                            ('Maximum Diameter', self._pbeMaxDiameter)):  # FA-A78-10
            try:
                _ok = 0.0 < float(_edit.text()) < float('inf')
            except ValueError:
                _ok = False
            if not _ok:
                out.append(f'{_lbl}: a positive diameter in m (sizeGroup.C:98-99 cubes it)')
        out += self._typedSizeGroupProblems()
        if self._pbeShapeModel.currentData() == 'fractal':
            for label, edit in (('Df', self._pbeFractalDf), ('alphaC', self._pbeFractalAlphaC)):
                if not edit.text().strip():
                    out.append(f'fractal shape model: {label}')
        return out

    def _velocityGroupWithoutPbe(self):
        """FA-A42-2: a velocityGroup diameter looks its population balance up
        by name (velocityGroup.C:134,184; populationBalanceModel.C:58); with the
        balance off none is written, so the row is refused."""
        out = []
        try:
            for row in range(1, self._phaseTable.rowCount()):
                combo = self._phaseTable.cellWidget(row, 5)
                if combo is None or combo.currentText() != 'velocityGroup':
                    continue
                phase = MaterialDB.getOpenfoamName(self._phaseTable.item(row, 1).data(Qt.UserRole))
                out.append(f'{phase}: diameter model velocityGroup needs Population Balance on '
                           '(or choose another diameter model)')
        except Exception:  # noqa: BLE001
            logger.debug('velocityGroup check skipped', exc_info=True)
        return out

    def _typedSizeGroupProblems(self):
        """AUD-111: diameters typed on the phase table (velocityGroup rows) must
        be numbers and increase strictly across the phases in table order, and
        a fully typed balance needs at least three (populationBalanceModel.H:
        318-332, .C:736); otherwise v13 aborts at construction."""
        out, flat, typed_all = [], [], True
        try:
            for row in range(1, self._phaseTable.rowCount()):
                combo = self._phaseTable.cellWidget(row, 5)
                edit = self._phaseTable.cellWidget(row, 6)
                if combo is None or edit is None or combo.currentText() != 'velocityGroup':
                    continue
                phase = MaterialDB.getOpenfoamName(self._phaseTable.item(row, 1).data(Qt.UserRole))
                tokens = edit.text().replace(',', ' ').split()
                if not tokens:
                    typed_all = False
                    continue
                for t in tokens:
                    try:
                        flat.append((phase, float(t)))
                    except ValueError:
                        out.append(f'{phase}: size group "{t}" is not a number')
        except Exception as exc:  # noqa: BLE001
            logger.debug('size group check could not run', exc_info=True)
            out.append(f'the size group check could not run ({exc}); fix the phase table and retry')
            return out
        for (pa, a), (pb, b) in zip(flat, flat[1:]):
            if a >= b:
                out.append(f'size groups must increase strictly across phases: '
                           f'{a:g} ({pa}) is followed by {b:g} ({pb})')
                break
        if flat and typed_all and len(flat) < 3 and not out:
            out.append('the population balance needs at least three size groups')
        return out

    def _fixedAreaMissing(self):
        """AUD-012: a phase on the fixedInterfacialArea diameter model whose pair
        has no AvbyAlpha (entered on the pair dialog's Diameter tab); v13 would
        look for a 0/AvbyAlpha.<phase> field nothing writes."""
        out = []
        try:
            base = (RegionDB.getXPath(self._activeRegion())
                    + '/phaseInteractions/interactionModels/eulerEuler')
            primary_mid, _secondaries = self._phaseMids()
            for row in range(1, self._phaseTable.rowCount()):
                combo = self._phaseTable.cellWidget(row, 5)
                if combo is None or combo.currentText() != 'fixedInterfacialArea':
                    continue
                mid = self._phaseTable.item(row, 1).data(Qt.UserRole)
                xp = f'{base}/pairs/pair[continuous="{primary_mid}"][dispersed="{mid}"]/avbyAlpha'
                if not (self._db.exists(xp) and (self._db.getValue(xp) or '').strip()):
                    out.append(f'{MaterialDB.getOpenfoamName(mid)}: fixedInterfacialArea needs '
                               'AvbyAlpha (Diameter tab of the phase-pair dialog)')
        except Exception as exc:  # noqa: BLE001
            logger.debug('fixedInterfacialArea check could not run', exc_info=True)
            out.append(f'the fixedInterfacialArea check could not run ({exc})')
        return out

    def accept(self):
        button = self._radioGroup.checkedButton()
        family = button.property('solverFamily') if button else 'off'
        selected = self._selectedModel()

        _missing = self._pbeMissingInputs()
        if _missing:
            QMessageBox.warning(
                self, self.tr('Missing input'),
                self.tr('v13 has no default for these inputs; '
                        'enter them before saving:') + '\n  ' + '\n  '.join(_missing))
            return
        _noLiquid = self._liquidSigmaWithoutLiquidThermo()  # FA-A40-7
        if _noLiquid:
            QMessageBox.warning(
                self, self.tr('Surface tension'),
                self.tr('Liquid properties surface tension reads sigma from a '
                        'liquid thermo. Set the Thermo Properties of these phases '
                        'to "liquid", or choose another model:') + '\n  '
                + '\n  '.join(_noLiquid))
            return
        _pure = self._reactingOnPurePhases()  # FA-A40-3
        if _pure:
            QMessageBox.warning(
                self, self.tr('Per-phase sources'),
                self.tr('Per-phase combustion and chemistry need a multicomponent '
                        '(species mixture) phase. Remove them from these phases:')
                + '\n  ' + '\n  '.join(_pure))
            return

        if (selected == 'eulerEuler' and self._cavitationModel.currentData() not in (None, '', 'none')  # DFX-E5
                and self._cavitationLiquid.currentData() == self._cavitationVapour.currentData() not in (None, '')):
            QMessageBox.warning(    # FA-RC2-3
                self, self.tr('Cavitation phases'),
                self.tr('The liquid and the vapour phase of the cavitation mass transfer must be different phases.'))
            return

        _srcProblems = self._perPhaseSourcesEditor.problems()   # FA-A02-7
        if _srcProblems:
            QMessageBox.warning(self, self.tr('Per-Phase Sources'), '\n'.join(_srcProblems))
            return
        # S1-1: the OK is one command, models.multiphase.save
        # (foamflow/commands/models/multiphase.py): the solver family and the
        # population-balance leaves (a leaf the store refuses is input_error,
        # the Input Error box, and nothing is written), the interaction fields,
        # the relocated fvModel groups and the compressible switch, in one
        # transaction; any other failure is the Save Error box.
        _mpAccept(self, family, selected)
        # The text below holds the lines the register cites in the old body at
        # their numbers; nothing reads it.
        r'''







                              f'<perPhaseMomentumTransport xmlns="https://foamflow.org">'








































        # daughterSizeDistributionModel. A stack the page cannot show is left





























































'''

    def _writeFvModelToggles(self):
        """Compatibility no-op; relocated editors persist their own active groups."""


    # S1-1: `_writeBlendingProfile` and `_writeInteractionFields` (the Euler
    # blending row, the drift-flux and Euler-Euler interaction fields, the
    # surface tension rows and the cavitation transfer) moved to
    # models.multiphase.save; the OK reads the controls in `_mpValues` at the
    # module tail. The text below holds the lines the register cites in the
    # old bodies at their numbers; nothing reads it.
    r'''




































































































































































                self._db.removeElement(_amx)















































            # 8/9), stored on dedicated elements like the primary diameter above.

























































































                xpath = base + f'/eulerEuler/pairs/pair[continuous="{c_mid}"][dispersed="{d_mid}"]'


















































'''

    def _refreshDictionaryPreview(self):
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
        
        if not hasattr(self, '_previewEdit'):
            return

        dict_name = self._dictSelector.currentData()
        rname = self._activeRegion()
        if not self._db.getRegions():  # FA-RC2-18: '' is the single-region name
            self._previewEdit.setPlainText("No active region found.")
            return

        writer = None
        try:
            if dict_name == "phaseProperties":
                selected = self._selectedModel()
                if selected == MultiphaseModel.EULER_EULER.value:
                    writer = PhasePropertiesEuler(rname)
                elif selected == MultiphaseModel.DRIFT_FLUX.value:
                    writer = PhasePropertiesDriftFlux(rname)
                else:
                    writer = PhaseProperties(rname)
            elif dict_name == "momentumTransfer":
                writer = MomentumTransfer(rname)
            elif dict_name == "heatTransfer":
                writer = HeatTransfer(rname)
            elif dict_name == "fvSolution":
                writer = FvSolution(rname)
            elif dict_name == "fvSchemes":
                writer = FvSchemes(rname)

            if writer:
                writer.build()
                if writer._data:
                    content = str(FoamFileGenerator(writer._data, header=writer._header))
                else:
                    content = "// No data to write for this solver configuration."
                self._previewEdit.setPlainText(content)
            else:
                self._previewEdit.setPlainText("Selected dictionary writer not available.")
        except Exception as e:
            self._previewEdit.setPlainText(f"Error generating preview: {str(e)}")

    def _loadPhaseOrder(self, rname):
        """GG-266: the phases in the order the Euler writer lists them."""
        from foamflow.openfoam.constant.phase_properties_euler import eulerPhaseOrder
        self._phaseOrder.clear()
        try:
            mids = eulerPhaseOrder(rname, self._db)
        except (LookupError, ValueError, TypeError):
            mids = []
        for mid in mids:
            self._phaseOrder.addItem(MaterialDB.getOpenfoamName(mid))

    def _movePhaseOrder(self, step):
        row = self._phaseOrder.currentRow()
        target = row + step
        if row < 0 or not 0 <= target < self._phaseOrder.count():
            return
        item = self._phaseOrder.takeItem(row)
        self._phaseOrder.insertItem(target, item)
        self._phaseOrder.setCurrentRow(target)

    def _value(self, xpath, default):
        return self._db.getValue(xpath) if self._db.exists(xpath) else default

    def _setCombo(self, combo, value):
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _populatePhaseCombo(self, combo):
        """Fill a combo with the region's phases (primary + secondaries); item
        data is the material mid stored under massTransfer/from|to."""
        combo.clear()
        primary, secondaries = self._phaseMids()
        for mid in [primary] + list(secondaries):
            if mid:
                combo.addItem(MaterialDB.getName(mid), mid)

    def _openWaveConditions(self):
        from foamflow.view.setup.models.wave_conditions_dialog import WaveConditionsDialog
        WaveConditionsDialog(self).exec()

    def _setupPBETab(self):
        tab = QWidget(self)
        layout = QFormLayout(tab)
        
        banner = QLabel(self.tr("Warning: Population Balance modeling is in a guarded experimental state (L3). Setup below is dynamically routed to constant/phaseProperties."))
        themedStyle(banner, lambda: (
            f"color: {status_colors.warning()}; "
            f"background-color: {status_colors.token('bg.hover')}; "
            f"border: 1px solid {status_colors.token('border')}; "
            "padding: 8px; border-radius: 4px; font-weight: bold;"))
        layout.addRow(banner)
        
        # PBE Name
        self._pbeName = QLineEdit(tab)
        self._pbeName.setObjectName('pbeName')
        layout.addRow(self.tr("Population Balance Name"), self._pbeName)
        
        # Number of groups
        self._pbeNGroups = QSpinBox(tab)
        self._pbeNGroups.setObjectName('pbeNGroups')
        # OpenFOAM v13 populationBalanceModel.C aborts with fewer than three
        # sizeGroups, and the writer emits exactly nGroups of them. b15-diag.
        self._pbeNGroups.setRange(3, 100)
        self._pbeNGroups.setValue(5)
        layout.addRow(self.tr("Number of Groups (nGroups)"), self._pbeNGroups)
        
        # Sizing Type
        self._pbeSizingType = QComboBox(tab)
        self._pbeSizingType.setObjectName('pbeSizingType')
        self._pbeSizingType.addItem(self.tr("Uniform"), "uniform")
        self._pbeSizingType.addItem(self.tr("Exponential"), "exponential")
        # FF-0125: no "Manual" -- an explicit list is the phase's sizeGroups.
        layout.addRow(self.tr("Group Sizing Type"), self._pbeSizingType)
        
        # Min / Max Diameter
        self._pbeMinDiameter = QLineEdit("1e-3", tab)
        self._pbeMinDiameter.setObjectName('pbeMinDiameter')
        self._pbeMaxDiameter = QLineEdit("12e-3", tab)
        self._pbeMaxDiameter.setObjectName('pbeMaxDiameter')
        layout.addRow(self.tr("Minimum Diameter (m)"), self._pbeMinDiameter)
        layout.addRow(self.tr("Maximum Diameter (m)"), self._pbeMaxDiameter)
        
        # Continuous Phase
        self._pbeContinuousPhase = QComboBox(tab)
        self._pbeContinuousPhase.setObjectName('pbeContinuousPhase')
        layout.addRow(self.tr("Continuous Phase"), self._pbeContinuousPhase)
        
        # Submodels
        self._pbeShapeModel = QComboBox(tab)
        self._pbeShapeModel.setObjectName('pbeShapeModel')
        self._pbeShapeModel.addItem(self.tr("Spherical"), "spherical")
        # KPBE (MOD-025): fractal (titaniaSynthesis); Df and alphaC are read
        # per size group (fractal.C:90-91), set in the pair's size-group list.
        self._pbeShapeModel.addItem(self.tr("Fractal"), "fractal")
        layout.addRow(self.tr("Shape Model"), self._pbeShapeModel)
        # AUD-011: fractal.C:90-91 reads Df and alphaC for EVERY size group with no
        # default, so a fractal balance cannot run without them. They are
        # authored once here and written into each size group.
        self._pbeFractalDf = QLineEdit(tab)
        self._pbeFractalDf.setObjectName('pbeFractalDf')
        self._pbeFractalDf.setPlaceholderText(self.tr('required, e.g. 1.8'))
        self._pbeFractalDf.setToolTip(self.tr(
            'Fractal dimension Df of the aggregates (titaniaSynthesis: 1.8). '
            'v13 has no default; it is written into every size group.'))
        self._pbeFractalAlphaC = QLineEdit(tab)
        self._pbeFractalAlphaC.setObjectName('pbeFractalAlphaC')
        self._pbeFractalAlphaC.setPlaceholderText(self.tr('required, e.g. 1'))
        self._pbeFractalAlphaC.setToolTip(self.tr(
            'Collision-diameter prefactor alphaC (titaniaSynthesis: 1). '
            'v13 has no default; it is written into every size group.'))
        layout.addRow(self.tr("Fractal Df"), self._pbeFractalDf)
        layout.addRow(self.tr("Fractal alphaC"), self._pbeFractalAlphaC)

        def _syncFractal(*_):
            on = self._pbeShapeModel.currentData() == 'fractal'
            layout.setRowVisible(self._pbeFractalDf, on)
            layout.setRowVisible(self._pbeFractalAlphaC, on)
        self._pbeShapeModel.currentIndexChanged.connect(_syncFractal)
        _syncFractal()
        
        self._pbeCoalescenceModel = QComboBox(tab)
        self._pbeCoalescenceModel.setObjectName('pbeCoalescenceModel')
        # GG-487, GG-791/792, GG-847/848, GG-887/888: the v13 models the
        # tutorials use (wallBoilingPolydisperse: coalescence PrinceBlanch,
        # binaryBreakup LehrMilliesMewes). The old "Guarded" item wrote
        # `guarded {}`, which is no v13 model.
        self._pbeCoalescenceModel.addItem(self.tr("None"), "none")
        self._pbeCoalescenceModel.addItem("PrinceBlanch", "PrinceBlanch")
        self._pbeCoalescenceModel.addItem("LehrMilliesMewes", "LehrMilliesMewes")
        # KPBE (MOD-024/025/026): the remaining v13 coalescence models.
        from foamflow.openfoam.constant import pbe_models as _pm
        self._pbeGeneric = {}
        for _m in _pm.COALESCENCE:
            self._pbeCoalescenceModel.addItem(_m, _m)
        layout.addRow(self.tr("Coalescence Model"), self._pbeCoalescenceModel)

        # PrinceBlanch.C:64-69: turbulence / buoyancy / laminarShear are
        # required switches; C1 (0.356), h0 (1e-4), hf (1e-8) default.
        self._pbePBGroup = QGroupBox(self.tr("PrinceBlanch coefficients"), tab)
        pbForm = QFormLayout(self._pbePBGroup)
        self._pbePBSwitches = {}
        for key, default in (('turbulence', 'on'), ('buoyancy', 'on'), ('laminarShear', 'off')):
            c = QComboBox(self._pbePBGroup)
            c.setObjectName(f'pbePrinceBlanch_{key}')
            c.addItem('on', 'on')
            c.addItem('off', 'off')
            c.setCurrentIndex(c.findData(default))
            pbForm.addRow(key, c)
            self._pbePBSwitches[key] = c
        self._pbePBCoeffs = {}
        for key, ph in (('C1', '0.356'), ('h0', '1e-4'), ('hf', '1e-8')):
            e = QLineEdit(self._pbePBGroup)
            e.setObjectName(f'pbePrinceBlanch_{key}')
            e.setPlaceholderText(ph)
            pbForm.addRow(key, e)
            self._pbePBCoeffs[key] = e
        layout.addRow(self._pbePBGroup)
        # LehrMilliesMewesCoalescence.C:61-62: uCrit 0.08, alphaMax 0.6.
        self._pbeLMMGroup = QGroupBox(self.tr("LehrMilliesMewes coefficients"), tab)
        lmmForm = QFormLayout(self._pbeLMMGroup)
        self._pbeLMMCoeffs = {}
        for key, ph in (('uCrit', '0.08'), ('alphaMax', '0.6')):
            e = QLineEdit(self._pbeLMMGroup)
            e.setObjectName(f'pbeLehrMilliesMewes_{key}')
            e.setPlaceholderText(ph)
            lmmForm.addRow(key, e)
            self._pbeLMMCoeffs[key] = e
        layout.addRow(self._pbeLMMGroup)

        def _group(kind, prefix, model, parent_layout):
            """One coefficient group for a catalogue model (KPBE)."""
            spec = _pm.STACKS[kind][model] if kind in _pm.STACKS else _pm.DAUGHTER[model]
            if not spec['switches'] and not spec['coeffs']:
                return
            g = QGroupBox(model + self.tr(" coefficients"), tab)
            gf = QFormLayout(g)
            w = {'group': g, 'switches': {}, 'edits': {}}
            for key in spec['switches']:
                c = QComboBox(g)
                c.setObjectName(f'{prefix}_{model}_{key}')
                c.addItem('on', 'on')
                c.addItem('off', 'off')
                gf.addRow(key, c)
                w['switches'][key] = c
            for key, default, required, sample in spec['coeffs']:
                e = QLineEdit(g)
                e.setObjectName(f'{prefix}_{model}_{key}')
                e.setPlaceholderText(default or self.tr('required'))
                if sample:
                    e.setText(sample)
                    e.setProperty('ffSample', sample)
                gf.addRow(key, e)
                w['edits'][key] = e
            parent_layout.addRow(g)
            self._pbeGeneric[(kind, model)] = w

        for _m in _pm.COALESCENCE:
            if _m not in _pm.LEGACY_COALESCENCE:
                _group('coalescence', 'pbeCoalescence', _m, layout)

        def _pbeCoalescenceChanged(*_):
            m = self._pbeCoalescenceModel.currentData()
            self._pbePBGroup.setVisible(m == 'PrinceBlanch')
            self._pbeLMMGroup.setVisible(m == 'LehrMilliesMewes')
            for (k, mm), w in self._pbeGeneric.items():
                if k == 'coalescence':
                    w['group'].setVisible(mm == m)
        self._pbeCoalescenceModel.currentIndexChanged.connect(_pbeCoalescenceChanged)

        self._pbeBreakupModel = QComboBox(tab)
        self._pbeBreakupModel.setObjectName('pbeBreakupModel')
        self._pbeBreakupModel.addItem(self.tr("None"), "none")
        # binaryBreakup LehrMilliesMewes reads no coefficients.
        self._pbeBreakupModel.addItem("LehrMilliesMewes", "LehrMilliesMewes")
        for _m in _pm.BINARY_BREAKUP:
            self._pbeBreakupModel.addItem(_m, _m)
        layout.addRow(self.tr("Binary Breakup Model"), self._pbeBreakupModel)
        for _m in _pm.BINARY_BREAKUP:
            _group('binaryBreakup', 'pbeBinaryBreakup', _m, layout)

        def _pbeBinaryChanged(*_):
            m = self._pbeBreakupModel.currentData()
            for (k, mm), w in self._pbeGeneric.items():
                if k == 'binaryBreakup':
                    w['group'].setVisible(mm == m)
        self._pbeBreakupModel.currentIndexChanged.connect(_pbeBinaryChanged)

        # KPBE (MOD-024, MA-014): breakupModels (non-binary) with the
        # daughterSizeDistributionModel every one of them requires
        # (breakupModel.C:80; pipeBend: Kusters + Laakkonen).
        self._pbeUnaryBreakupModel = QComboBox(tab)
        self._pbeUnaryBreakupModel.setObjectName('pbeUnaryBreakupModel')
        self._pbeUnaryBreakupModel.addItem(self.tr("None"), "none")
        for _m in _pm.BREAKUP:
            self._pbeUnaryBreakupModel.addItem(_m, _m)
        layout.addRow(self.tr("Breakup Model"), self._pbeUnaryBreakupModel)
        for _m in _pm.BREAKUP:
            _group('breakup', 'pbeBreakup', _m, layout)
        self._pbeDaughterModel = QComboBox(tab)
        self._pbeDaughterModel.setObjectName('pbeDaughterSizeDistributionModel')
        for _m in _pm.DAUGHTER:
            self._pbeDaughterModel.addItem(_m, _m)
        layout.addRow(self.tr("Daughter Size Distribution Model"), self._pbeDaughterModel)
        for _m in _pm.DAUGHTER:
            _group('daughter', 'pbeDaughter', _m, layout)
        self._pbeUnaryKeep = False

        def _pbeUnaryChanged(*_):
            m = self._pbeUnaryBreakupModel.currentData()
            d = self._pbeDaughterModel.currentData()
            self._pbeDaughterModel.setEnabled(m != 'none')
            for (k, mm), w in self._pbeGeneric.items():
                if k == 'breakup':
                    w['group'].setVisible(mm == m)
                elif k == 'daughter':
                    w['group'].setVisible(m != 'none' and mm == d)
        self._pbeUnaryBreakupModel.currentIndexChanged.connect(_pbeUnaryChanged)
        self._pbeDaughterModel.currentIndexChanged.connect(_pbeUnaryChanged)
        _pbeCoalescenceChanged()
        _pbeBinaryChanged()
        _pbeUnaryChanged()

        # LWB-122: populationBalanceModelI.H:35 reads sourceUpdateInterval
        # from the balance's fvSolution block (default 1); wallBoilingPolydisperse
        # uses 20, titaniaSynthesis 10.
        self._pbeSourceUpdateInterval = QSpinBox(tab)
        self._pbeSourceUpdateInterval.setObjectName('pbeSourceUpdateInterval')
        self._pbeSourceUpdateInterval.setRange(1, 1000000)
        self._pbeSourceUpdateInterval.setValue(1)
        layout.addRow(self.tr("Source Update Interval"), self._pbeSourceUpdateInterval); self._buildPbeSolverControls(tab, layout)  # noqa: E702
        
        # Field Initialization
        self._pbeInitDefault = QLineEdit("0.0", tab)
        self._pbeInitDefault.setObjectName('pbeInitDefault')
        layout.addRow(self.tr("Default Phase Distribution Field Value"), self._pbeInitDefault)
        # GG-789, GG-795 (t187 pipeBend): an initial size distribution, set
        # before the solver by foamPostProcess -func
        # populationBalanceSetPhaseSizeDistribution (multiFixedValue; Q is
        # required, distribution.C:85). Blank = nothing written.
        self._pbeInitDistPhase = QComboBox(tab)
        self._pbeInitDistPhase.setObjectName('pbeInitDistPhase')
        layout.addRow(self.tr("Initial Distribution Phase"), self._pbeInitDistPhase)
        self._pbeInitDistQ = QComboBox(tab)
        self._pbeInitDistQ.setObjectName('pbeInitDistQ')
        for _q, _label in (('0', '0 (number)'), ('1', '1 (length)'),
                           ('2', '2 (surface)'), ('3', '3 (volume)')):
            self._pbeInitDistQ.addItem(_label, _q)
        self._pbeInitDistQ.setCurrentIndex(3)
        layout.addRow(self.tr("Initial Distribution Q"), self._pbeInitDistQ)
        self._pbeInitDistPoints = QPlainTextEdit(tab)
        self._pbeInitDistPoints.setObjectName('pbeInitDistribution')
        self._pbeInitDistPoints.setPlaceholderText(self.tr('one "diameter value" pair per line, e.g. 1e-6 0'))
        self._pbeInitDistPoints.setMaximumHeight(120)
        layout.addRow(self.tr("Initial Size Distribution"), self._pbeInitDistPoints)
        
        # Post-Processing Toggles
        # FF-0111 DELETED two checkboxes here that each named a v13 function
        # object (the population-balance size distribution and moments).
        # One bit cannot author them: their readers look up functionType or
        # momentType, coordinateType and setFormat with no default, and no
        # emitter ever wrote a `functions` entry for either.  An editor that
        # authors those keys is the way back; a checkbox is not.
        
        self._tabs.addTab(tab, self.tr('Pop. Balance'))
        self._tabs.tabBar().setTabToolTip(
            self._tabs.count() - 1,
            self.tr('Population Balance Equation (PBE) settings — experimental feature for bubble/droplet size distribution'))

    def _onPbeCheckboxChanged(self):
        enabled = self._populationBalance.isChecked()
        for i in range(self._tabs.count()):
            if self._tabs.tabText(i) == self.tr('Pop. Balance'):
                self._tabs.setTabEnabled(i, enabled)
                break

    def _loadBoundaryCouplingTable(self):
        rname = self._activeRegion()
        if not self._db.getRegions():  # FA-RC2-18: '' is the single-region name
            self._boundaryTable.setRowCount(0)
            return

        try:
            boundaries = self._db.getBoundaryConditions(rname)
        except Exception:
            logger.exception('Failed to load boundary conditions for region %s', rname)
            boundaries = []
            
        self._boundaryTable.setRowCount(len(boundaries))
        
        try:
            primary_mid, secondaries_mids = self._phaseMids()
        except Exception:
            logger.exception('Failed to resolve phase materials for boundary coupling table')
            primary_mid, secondaries_mids = '', []
        
        inlet_types = ['velocityInlet', 'flowRateInlet', 'pressureInlet', 'intakeFan']

        for row, (bcid, name, bctype) in enumerate(boundaries):
            try:
                xpath = BoundaryDB.getXPath(bcid)
            except Exception:
                logger.exception('Failed to resolve boundary XPath for %s', bcid)
                xpath = ""

            # Col 0: Name
            self._boundaryTable.setItem(row, 0, QTableWidgetItem(name or ""))
            # Col 1: Type
            self._boundaryTable.setItem(row, 1, QTableWidgetItem(bctype or ""))
            
            status_item = QTableWidgetItem()
            info_item = QTableWidgetItem()
            
            if not xpath:
                info_item.setText(self.tr("Missing boundary path"))
                status_item.setText(self.tr("Error"))
                status_item.setForeground(QColor(status_colors.danger()))
                self._boundaryTable.setItem(row, 2, info_item)
                self._boundaryTable.setItem(row, 3, status_item)
                continue

            try:
                if bctype in inlet_types:
                    if not primary_mid and not secondaries_mids:
                        info_item.setText(self.tr("No phases configured"))
                        status_item.setText(self.tr("Error"))
                        status_item.setForeground(QColor(status_colors.danger()))
                    else:
                        # Sum volume fractions
                        sum_secondaries = 0.0
                        for mid in secondaries_mids:
                            if mid:
                                frac_path = f"{xpath}/volumeFractions/volumeFraction[material='{mid}']/fraction"
                                if self._db.exists(frac_path):
                                    try:
                                        sum_secondaries += float(self._db.getValue(frac_path) or 0.0)
                                    except ValueError:
                                        pass
                        
                        sum_all = sum_secondaries
                        if primary_mid:
                            primary_path = f"{xpath}/volumeFractions/volumeFraction[material='{primary_mid}']/fraction"
                            if self._db.exists(primary_path):
                                try:
                                    sum_all += float(self._db.getValue(primary_path) or 0.0)
                                except ValueError:
                                    pass
                                
                                info_item.setText(f"Total Sum: {sum_all:.4f}")
                                if abs(sum_all - 1.0) > 1e-5:
                                    status_item.setText(self.tr("Error: Must sum to exactly 1.0"))
                                    status_item.setForeground(QColor(status_colors.danger()))
                                else:
                                    status_item.setText(self.tr("Valid"))
                                    status_item.setForeground(QColor(status_colors.success()))
                            else:
                                info_item.setText(f"Secondaries Sum: {sum_secondaries:.4f}")
                                if sum_secondaries > 1.0 + 1e-5:
                                    status_item.setText(self.tr("Error: Exceeds 1.0"))
                                    status_item.setForeground(QColor(status_colors.danger()))
                                else:
                                    status_item.setText(self.tr("Valid"))
                                    status_item.setForeground(QColor(status_colors.success()))
                        else:
                            info_item.setText(f"Secondaries Sum: {sum_secondaries:.4f}")
                            if sum_secondaries > 1.0 + 1e-5:
                                status_item.setText(self.tr("Error: Exceeds 1.0"))
                                status_item.setForeground(QColor(status_colors.danger()))
                            else:
                                status_item.setText(self.tr("Valid"))
                                status_item.setForeground(QColor(status_colors.success()))
                elif bctype == 'wall':
                    # Check wall contact angle model
                    ca_model = self._db.getValue(xpath + '/wall/wallAdhesions/model') if self._db.exists(xpath + '/wall/wallAdhesions/model') else 'disabled'
                    info_item.setText(f"Wall Adhesion: {ca_model}")
                    if ca_model in ('constantContactAngle', 'dynamicContactAngle', 'constantAlphaContactAngle', 'dynamicAlphaContactAngle'):
                        status_item.setText(self.tr("Contact Angle Enabled"))
                        status_item.setForeground(QColor(status_colors.accent()))
                    else:
                        status_item.setText(self.tr("zeroGradient (Default)"))
                        status_item.setForeground(QColor(status_colors.muted()))
                else:
                    info_item.setText("-")
                    status_item.setText(self.tr("N/A"))
                    status_item.setForeground(QColor(status_colors.muted()))
            except Exception as e:
                info_item.setText(f"Error: {str(e)}")
                status_item.setText(self.tr("Error"))
                status_item.setForeground(QColor(status_colors.danger()))
                
            self._boundaryTable.setItem(row, 2, info_item)
            self._boundaryTable.setItem(row, 3, status_item)

    # ------------------------------------------------------------ FF-0073
    # Appended after every line the defect register cites in this file, so
    # the fix moves none of those addresses.

    def _offerLiquidSigma(self, model_combo, rname, mid1, mid2):
        """FF-0073. Offer `liquidProperties` on one surface-tension row.

        Offered on every row and enabled only where v13 links it, the way
        _updateCompressibleOnlyCavitation treats the compressible-only
        cavitation models. Returns the stored model to select; a stored
        `liquidProperties` is shown as Constant where the item is disabled,
        because a disabled item can still be selected programmatically,
        which would save the model back into a case that cannot build it.
        """
        model_combo.addItem(self.tr('Liquid properties'),
                            SurfaceTensionDB.MODEL_LIQUID_PROPERTIES)
        offered = self._liquidPropertiesSigmaOffered()
        if not offered:
            item = model_combo.model().item(model_combo.count() - 1)
            item.setEnabled(False)
            item.setToolTip(self.tr(
                'Requires the Compressible VOF (2-phase) solver: this '
                'model is only registered by '
                'libcompressibleInterfaceProperties.'))
        model = SurfaceTensionDB.getModel(rname, mid1, mid2, self._db)
        if model == SurfaceTensionDB.MODEL_LIQUID_PROPERTIES and not offered:
            return SurfaceTensionDB.MODEL_CONSTANT
        return model

    def _selectedFamily(self):
        button = self._radioGroup.checkedButton()
        return (button.property('solverFamily') if button else None) or 'off'

    def _liquidPropertiesSigmaOffered(self):
        """FF-0073. Whether this family's v13 solver has `liquidProperties`.

        v13 compiles surfaceTensionModels::liquidProperties into
        libcompressibleInterfaceProperties alone, which compressibleVoF links
        and incompressibleVoF does not; the n-phase VoF `sigmas` list takes a
        number per pair, never a model.
        """
        return self._selectedFamily() == 'compressibleVoF'

    def _liquidPropertiesSigmaMessages(self, selected, num_phases):
        """FF-0073. What stops a stored `liquidProperties` sigma from running.

        Its sigma() is lookupObject<liquidThermo>(physicalProperties.<phase>)
        (liquidPropertiesSurfaceTension.C), and a liquidThermo exists only for
        a phase written `properties liquid;` -- a rhoConst liquid aborts there.
        Outside compressibleVoF the library is not linked at all, and the row
        reloads as Constant (see _offerLiquidSigma). n-phase VoF is left to
        _surfaceTensionGuardrail, which already names every non-constant pair.
        """
        from foamflow.openfoam.constant.thermophysical_properties import (
            writesLiquidThermo)
        if selected != MultiphaseModel.VOLUME_OF_FLUID.value or num_phases > 2:
            return []
        rname = self._activeRegion()
        offered = self._liquidPropertiesSigmaOffered()
        messages = []
        for mid1, mid2, _value in self._db.getSurfaceTensions(rname):
            if (SurfaceTensionDB.getModel(rname, mid1, mid2, self._db)
                    != SurfaceTensionDB.MODEL_LIQUID_PROPERTIES):
                continue
            pair = '%s/%s' % (MaterialDB.getName(mid1),
                              MaterialDB.getName(mid2))
            if not offered:
                messages.append(self.tr(
                    'Guardrail: the liquidProperties surface tension stored '
                    'for %s is only linked by compressibleVoF; it is shown '
                    'and saved as Constant.') % pair)
                continue
            liquid = SurfaceTensionDB.getLiquidPhase(
                rname, mid1, mid2, self._db)
            if not writesLiquidThermo(liquid, self._db):
                messages.append(self.tr(
                    'Blocked: liquidProperties surface tension for %s reads '
                    'sigma from the liquidThermo of %s, which is not written '
                    'as one: set its Thermo Properties to "liquid" with a '
                    'built-in chemical formula (e.g. H2O).')
                    % (pair, MaterialDB.getName(liquid)))
        return messages

    def _reactingOnPurePhases(self):
        """FA-A40-3: phases named in Phase Combustion / Phase Chemistry that
        are not multicomponent. v13 reactingPhaseModel is built on
        rhoFluidMulticomponentThermo (phaseModels.C:231-247)."""
        if self._selectedModel() != MultiphaseModel.EULER_EULER.value:
            return []
        from foamflow.openfoam.constant.phase_properties_euler import phaseIsMulticomponent
        editor = self._perPhaseSourcesEditor
        if not editor.isEnabled():
            return []
        named = {str(spec.get('phase', '')) for widget in (editor.phase_combustion, editor.phase_chemistry)
                 for spec in editor._parse(widget) if isinstance(spec, dict)}
        rname = self._activeRegion()
        primary, secondaries = self._phaseMids()
        return sorted(MaterialDB.getOpenfoamName(mid) for mid in [primary] + list(secondaries)
                      if MaterialDB.getOpenfoamName(mid) in named
                      and not phaseIsMulticomponent(self._db, rname, mid))

    def _liquidSigmaWithoutLiquidThermo(self):
        """FA-A40-7: the liquid phases of surface-tension rows set to
        liquidProperties that are not written as a liquidThermo. v13
        liquidPropertiesSurfaceTension.C:73-75 is lookupObject<liquidThermo>
        (fatal otherwise)."""
        from foamflow.openfoam.constant.thermophysical_properties import (
            writesLiquidThermo)
        names = []
        for row in range(self._surfaceTable.rowCount()):
            model_combo = self._surfaceTable.cellWidget(row, 2)
            liquid_combo = self._surfaceTable.cellWidget(row, 4)
            if model_combo is None or liquid_combo is None:
                continue
            if (model_combo.currentData() == SurfaceTensionDB.MODEL_LIQUID_PROPERTIES
                    and not writesLiquidThermo(liquid_combo.currentData(), self._db)):
                names.append(MaterialDB.getName(liquid_combo.currentData()))
        return names

    def _shownBlendingModel(self, eulerBase, rname):
        """FF-0086: the blending model the case will get, for the combo.

        Every region is seeded with `linear`, and the writer turns an
        UNCHOSEN `linear` into `continuous` over a kinetic-theory system
        (the fluidisedBed default). Show that, so the combo never reads
        one model while the case gets another. A chosen model is shown
        as stored, and the writer emits it as stored.
        """
        model = self._value(eulerBase + '/model', 'linear')
        chosen = self._value(eulerBase + '/modelChosen', '') == 'true'
        if model == 'linear' and not chosen:
            from foamflow.openfoam.constant.granular_phase import (
                GranularPhaseConfig)
            try:
                if GranularPhaseConfig.hasGranularPhase(rname):
                    model = 'continuous'
            except Exception:
                logger.exception('Failed to read the granular phases of %s',
                                 rname)
        self._blendingModelShown = (model, chosen)
        return model

    def _blendingModelChosen(self):
        """FF-0086: whether the blending model is a CHOICE (the user changed it,
        or had chosen it before). models.multiphase.save then records
        modelChosen and stores the model, so the writer's granular default
        cannot replace it; an untouched default is left as stored, so it keeps
        following the phases the case actually has."""
        model = self._blendingModel.currentData()
        shown, chosen = getattr(self, '_blendingModelShown', (None, False))
        return bool(chosen or model != shown)

    # ------------------------------------------------------------ FF-0135
    # Appended after every line the defect register cites in this file, so
    # the fix moves none of those addresses.

    def _gateSurfaceRowOnPhaseCount(self, model_combo, value_edit,
                                    liquid_combo, fn_widget):
        """FF-0135. Do not offer a model the phase count cannot carry.

        Above two phases the case is n-phase VoF, whose `sigmas` list holds
        one number per pair, so only the Value column reaches the case. The
        model combo is DISABLED rather than stripped: it keeps showing the
        stored model, and the save still reads it back from currentData(),
        because a combo that does not list the stored model falls back to
        index 0 and would rewrite it to Constant in the project (the
        round-trip loss FF-0074 measured). _surfaceTensionGuardrail still
        names every pair whose stored model is not written.
        """
        self._syncSurfaceRowEditors(model_combo, value_edit, liquid_combo,
                                    fn_widget)
        _primary, secondaries = self._phaseMids()
        if len(secondaries) + 1 <= 2:
            return
        model_combo.setEnabled(False)
        model_combo.setToolTip(self.tr(
            'With more than two phases the n-phase sigmas list holds one '
            'number per pair, so only the Value column is written; a '
            'surface-tension model cannot be selected.'))
        value_edit.setEnabled(True)
        liquid_combo.setEnabled(False)
        fn_widget.setEnabled(False)


# ------------------------------------------------------------ FA-RL7-7
# Controls for the heat-transfer values constant/heatTransfer and the phase
# thermophysicalTransport already read (heat_transfer.py: heatOwnFrameModel,
# heatOwnFrameFactor, heatCorrelationModel, heatAlsoDispersedIn, heatTree per
# pair; heatTransferFrames, heatFramesResidualAlpha per region;
# thermophysical_transport_phase.py: thermoTransportSingleFrame). Appended at
# the module tail so no register-cited line in this file moves. OpenFOAM 13:
# multiphaseEuler heatTransferModels sphericalHeatTransfer / nonSpherical-
# HeatTransfer (factor has no default, nonSphericalHeatTransfer.C:56) and
# timeScaleFilteredHeatTransfer.C:56-76 (nested heatTransferModel).

_RL7_7_COLS = ('Own Frame Model', 'Own Frame Factor', 'Frame Correlation',
               'Also Dispersed In', 'Nested Model')
_RL7_7_REGION = (  # tag, label, default checked
    ('heatTransferFrames', 'Phase-frame heat entries', True),
    ('heatFramesResidualAlpha', 'Residual alpha in frame entries', True),
    ('thermoTransportSingleFrame', 'Single-frame thermophysical transport', False),
)


def _rl7_7_layoutOf(layout, widget):
    if layout is None:
        return None
    if layout.indexOf(widget) >= 0:
        return layout
    from foamflow.view.widgets.layout_items import childLayouts
    for sub in childLayouts(layout):
        found = _rl7_7_layoutOf(sub, widget)
        if found is not None:
            return found
    return None


def _rl7_7_eulerBase(self):
    return (RegionDB.getXPath(self._activeRegion())
            + '/phaseInteractions/interactionModels/eulerEuler')


def _rl7_7_buildRegion(self):
    outer = self._eulerGroup.layout()
    blend = _rl7_7_layoutOf(outer, self._heatBlending)
    row = QHBoxLayout()
    row.addWidget(QLabel(self.tr('Heat Frames:'), self._eulerGroup))
    self._rl7_7_region = {}
    for tag, label, _default in _RL7_7_REGION:
        box = QCheckBox(self.tr(label), self._eulerGroup)
        box.setObjectName(tag)
        row.addWidget(box)
        self._rl7_7_region[tag] = box
    row.addStretch()
    from foamflow.view.widgets.layout_items import layoutEntries
    index = next((i for i, (_w, sub) in enumerate(layoutEntries(outer)) if sub is blend),
                 outer.count() - 1)
    outer.insertLayout(index + 1, row)

    def _framesApply(*_):
        named = self._heatBlending.currentData() in ('default', 'heatAndDiffusiveMassTransfer')
        self._rl7_7_region['heatTransferFrames'].setEnabled(named)
        self._rl7_7_region['heatFramesResidualAlpha'].setEnabled(named)
    self._heatBlending.currentIndexChanged.connect(_framesApply)
    _framesApply()


def _rl7_7_loadRegion(self):
    boxes = getattr(self, '_rl7_7_region', None)
    if not boxes or not self._db.getRegions():
        return
    base = _rl7_7_eulerBase(self)
    for tag, _label, default in _RL7_7_REGION:
        xp = base + '/' + tag
        text = (self._db.getValue(xp) or '').strip().lower() if self._db.exists(xp) else ''
        boxes[tag].setChecked(default if not text else text == 'true')


def _rl7_7_extendHeatTable(self):
    table = self._heatTable
    first = 7  # PF-12: column 6 is the Coefficients box; a frame widget put there deleted it
    table.setColumnCount(first + len(_RL7_7_COLS))
    for i, label in enumerate(_RL7_7_COLS):
        table.setHorizontalHeaderItem(first + i, QTableWidgetItem(self.tr(label)))
    base = _rl7_7_eulerBase(self) + '/pairs'
    options = self._registry.euler_options().get('heatTransferModels', {})
    self._rl7_7_rows = []
    for row, (c_mid, d_mid, *_rest) in enumerate(getattr(self, '_heatRows', [])):
        xp = base + f'/pair[continuous="{c_mid}"][dispersed="{d_mid}"]'

        def _get(tag, xp=xp):
            return (self._db.getValue(xp + '/' + tag) or '') if self._db.exists(xp + '/' + tag) else ''
        own = QComboBox(table)
        own.setObjectName(f'eulerHeatOwnFrameModel_{row}')
        own.addItem(self.tr('spherical'), 'spherical')
        own.addItem(self.tr('nonSpherical'), 'nonSpherical')
        self._setCombo(own, _get('heatOwnFrameModel') or 'spherical')
        factor = QLineEdit(_get('heatOwnFrameFactor'), table)
        factor.setObjectName(f'eulerHeatOwnFrameFactor_{row}')
        factor.setPlaceholderText(self.tr('required for nonSpherical'))
        factor.setEnabled(own.currentData() == 'nonSpherical')
        own.currentIndexChanged.connect(
            lambda *_a, o=own, f=factor: f.setEnabled(o.currentData() == 'nonSpherical'))
        corr = QComboBox(table)
        corr.setObjectName(f'eulerHeatCorrelationModel_{row}')
        corr.addItem(self.tr('(Heat Transfer Model)'), '')
        for key, entry in options.items():
            if key != 'none':
                corr.addItem(entry.get('label', key), key)
        stored = _get('heatCorrelationModel')
        if stored and corr.findData(stored) < 0:
            corr.addItem(stored, stored)
        corr.setCurrentIndex(max(corr.findData(stored), 0))
        corr.setToolTip(self.tr('Correlation in the continuous frame under a named Heat '
                                'Blending; blank uses the Heat Transfer Model.'))
        also = QLineEdit(_get('heatAlsoDispersedIn'), table)
        also.setObjectName(f'eulerHeatAlsoDispersedIn_{row}')
        also.setPlaceholderText(self.tr('other continuous phases'))
        tree = QLineEdit(_get('heatTree'), table)
        tree.setObjectName(f'eulerHeatTree_{row}')
        tree.setPlaceholderText('{_model: timeScaleFiltered, ...}')
        for i, w in enumerate((own, factor, corr, also, tree)):
            table.setCellWidget(row, first + i, w)
        self._rl7_7_rows.append((c_mid, d_mid, own, factor, corr, also, tree))
    refitTable(table)


def _rl7_7_problems(self):
    import yaml
    problems = []
    for c_mid, d_mid, own, factor, _corr, _also, tree in getattr(self, '_rl7_7_rows', []):
        if (c_mid, d_mid) in self._removedPairs:
            continue
        pair = f'{MaterialDB.getName(c_mid)} / {MaterialDB.getName(d_mid)}'
        if own.currentData() == 'nonSpherical':
            try:
                float(factor.text().strip())
            except ValueError:
                problems.append(self.tr('{0}: nonSpherical needs a numeric Own Frame Factor.').format(pair))
        text = tree.text().strip()
        if text:
            try:
                node = yaml.safe_load(text)
            except yaml.YAMLError:
                node = None
            if not isinstance(node, dict) or '_model' not in node:
                problems.append(self.tr('{0}: Nested Model must be a mapping with _model.').format(pair))
    return problems


def _rl7_7_values(self):
    """The heat-frame models per pair and the region switches, for the OK
    (models.multiphase.save writes them after the interaction fields)."""
    rows = [{'continuous': str(c_mid), 'dispersed': str(d_mid), 'ownModel': own.currentData(),
             'factor': factor.text(), 'correlation': corr.currentData() or '', 'also': also.text(),
             'tree': tree.text()}
            for c_mid, d_mid, own, factor, corr, also, tree in getattr(self, '_rl7_7_rows', [])]
    region = {tag: box.isChecked() for tag, box in getattr(self, '_rl7_7_region', {}).items()}
    return {'rows': rows, 'region': region}


def _rl7_7_wrap(name, after):
    original = getattr(MultiphaseModelDialog, name)

    def wrapper(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        after(self, *args, **kwargs)
        return result
    wrapper.__wrapped__ = original
    wrapper.__name__ = name
    setattr(MultiphaseModelDialog, name, wrapper)


def _rl7_7_afterInit(self, *_a, **_k):
    _rl7_7_buildRegion(self)
    _rl7_7_loadRegion(self)



_rl7_7_accept_original = MultiphaseModelDialog.accept


def _rl7_7_accept(self):
    problems = _rl7_7_problems(self) if self._selectedModel() == 'eulerEuler' else []
    if problems:
        QMessageBox.warning(self, self.tr('Heat Transfer Pair Models'), '\n'.join(problems))
        return
    return _rl7_7_accept_original(self)


_rl7_7_accept.__wrapped__ = _rl7_7_accept_original
MultiphaseModelDialog.accept = _rl7_7_accept
MultiphaseModelDialog._rl7_7_problems = _rl7_7_problems
_rl7_7_wrap('__init__', _rl7_7_afterInit)
_rl7_7_wrap('_load', lambda self, *a, **k: _rl7_7_loadRegion(self))
_rl7_7_wrap('_loadHeatTable', lambda self, *a, **k: _rl7_7_extendHeatTable(self))



# FA-A19-2. The pair heat transfer model's own coefficients, one box each,
# from the same registry the writer reads (heat_transfer.py: pair key
# heatTransfer_<name>). OpenFOAM 13 heatTransferModels: constantNuHeatTransfer.C:60
# (Nu), nonSphericalHeatTransfer.C:56 (factor), Prandtl.C:59 (Pr),
# timeScaleFilteredHeatTransfer.C:75 (minRelaxTime). residualAlpha has its own
# column. Blank writes the registry default.
def _heatCoefficientNames(model):
    from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
    info = OpenFoamRuntimeModelRegistry.instance().get_models('heat_transfer').get(model or '', {})
    return [(n, (d.get('default', '') if isinstance(d, dict) else d))
            for n, d in (info.get('coefficients') or {}).items() if n != 'residualAlpha']


def _fillHeatCoefficients(dialog, row, box, model, stored):
    edits = dialog._heatCoeffEdits.setdefault(row, {})
    for name, e in edits.items():
        stored['heatTransfer_' + name] = e.text()
    layout = box.layout()
    while layout.count():
        w = layout.takeAt(0).widget()
        if w is not None:
            w.setParent(None)
    edits.clear()
    for name, default in _heatCoefficientNames(model):
        layout.addWidget(QLabel(name, box))
        e = QLineEdit(stored.get('heatTransfer_' + name, ''), box)
        e.setObjectName(f'eulerHeatTransferCoeff_{name}_{row}')
        e.setPlaceholderText(str(default))
        layout.addWidget(e)
        edits[name] = e



# ------------------------------------------------------------ S1-1
# The OK, Add Pair and the interaction backfill run the commands of
# foamflow/commands/models/multiphase.py; the dialog reads its controls into
# the OK's values here and writes nothing itself.

def _command(op_id, params):
    from foamflow.commands import session
    return session().call(op_id, params)


def _text(widget):
    return widget.text() if isinstance(widget, QLineEdit) else None


def _mpPbeValues(self):
    coal = self._pbeCoalescenceModel.currentData()
    breakup = self._pbeBreakupModel.currentData()
    unary = self._pbeUnaryBreakupModel.currentData()
    keep = bool(getattr(self, '_pbeUnaryKeep', False))
    pbe = {
        'name': self._pbeName.text(), 'nGroups': self._pbeNGroups.value(),
        'sizingType': self._pbeSizingType.currentData(),
        'minDiameter': self._pbeMinDiameter.text(), 'maxDiameter': self._pbeMaxDiameter.text(),
        'continuousPhase': self._pbeContinuousPhase.currentData() or '',
        'shapeModel': self._pbeShapeModel.currentData(),
        'fractalDf': self._pbeFractalDf.text(), 'fractalAlphaC': self._pbeFractalAlphaC.text(),
        'coalescenceModel': coal, 'coalescenceCoeffs': self._pbeCoalescenceCoeffs(coal),
        'breakupModel': breakup, 'binaryCoeffs': self._pbeGenericCoeffs('binaryBreakup', breakup),
        'unaryKeep': keep, 'unaryModel': unary,
        'sourceUpdateInterval': self._pbeSourceUpdateInterval.value(), **_pbeSolverValues(self),
        'initDefault': self._pbeInitDefault.text(),
        'initialDistribution': {'phase': self._pbeInitDistPhase.currentData() or '',
                                'Q': self._pbeInitDistQ.currentData() or '3',
                                'points': self._pbeInitDistPoints.toPlainText()},
    }
    if not keep and unary and unary != 'none':
        daughter = self._pbeDaughterModel.currentData()
        pbe['daughterModel'] = daughter
        pbe['unaryCoeffs'] = self._pbeGenericCoeffs('breakup', unary)
        pbe['daughterCoeffs'] = self._pbeGenericCoeffs('daughter', daughter)
    return pbe


def _mpDriftValues(self):
    mv = self._mixtureViscosityModel.currentData() or 'slurry'
    return {
        'relativeVelocityModel': self._relativeVelocityModel.currentData(),
        'relativeVelocityCoeffs': list(self._driftCoeffForm.getValues().items()),
        'mixtureViscosityModel': mv,
        'mixtureViscosityCoeffs': [[n, self._mixtureViscosityCoeffs[n].text()]
                                   for n in _MIXTURE_VISCOSITY_COEFFS.get(mv, ())],
        'alphaMax': self._driftAlphaMax.text(),
        'packingDispersionModel': self._packingDispersionModel.currentData(),
        'packingCoeffs': list(self._packingCoeffForm.getValues().items()),
    }


def _mpBlendingValues(self):
    per_phase = []
    if self._phaseTable.columnCount() >= 14:   # GG-345: cols 12/13
        for row in range(self._phaseTable.rowCount()):
            item = self._phaseTable.item(row, 1)
            if item is None:
                continue
            per_phase.append([self._phaseName(item.data(Qt.UserRole)),
                              _text(self._phaseTable.cellWidget(row, 12)),
                              _text(self._phaseTable.cellWidget(row, 13))])
    return {
        'chosen': self._blendingModelChosen(), 'model': self._blendingModel.currentData(),
        'minFull': self._minFull.text(), 'minPartial': self._minPartial.text(),
        'hyperbolicScale': self._hyperbolicScale.text(),
        'segFull': self._segFull.text(), 'segPartial': self._segPartial.text(),
        'perPhase': per_phase, 'segName': self._segName.currentText(),
        'referencePhase': self._referencePhase.currentData() or '',
        'interfaceCompression': self._interfaceCompression.text(),
        'phaseOrder': [self._phaseOrder.item(i).text() for i in range(self._phaseOrder.count())],
        'isothermal': self._isothermalPhases.isChecked(),
        'dragBlending': self._dragBlending.currentData(),
        'segM': self._segM.text(), 'segN': self._segN.text(),
        'heatBlending': self._heatBlending.currentData(),
        'heatFull': self._heatBlendFull.text(), 'heatPartial': self._heatBlendPartial.text(),
    }


def _mpEulerValues(self):
    table = self._phaseTable
    combo = table.cellWidget(0, 5)
    tcombo = table.cellWidget(0, 8)
    primary = {
        'diameterModel': combo.currentText() if isinstance(combo, QComboBox) else None,
        'diameter': _text(table.cellWidget(0, 6)),
        'residualAlpha': _text(table.cellWidget(0, 7)),
        'momentumTransportModel': (tcombo.currentData() or '') if isinstance(tcombo, QComboBox) else None,
        'prt': _text(table.cellWidget(0, 9)),
        'transport': [[k, (w.currentData() if isinstance(w, QComboBox) else w.text().strip()) or '']
                      for k, w in self._primaryTransport.items()],
    }
    phases = []
    for row in range(1, table.rowCount()):
        model = table.cellWidget(row, 5)
        dia = table.cellWidget(row, 6)
        res = table.cellWidget(row, 7)
        turb = table.cellWidget(row, 8)   # FF-0112: disabled = kinetic theory, kept as stored
        prt = table.cellWidget(row, 9)
        stationary = table.cellWidget(row, 10)
        alpha_max = table.cellWidget(row, 11)
        phases.append({
            'mid': table.item(row, 1).data(Qt.UserRole),
            'diameterModel': model.currentText() if model else None,
            'diameter': dia.text() if dia else None,
            'residualAlpha': res.text() if res else None,
            'momentumTransportModel': (turb.currentData() or '') if turb is not None and turb.isEnabled() else None,
            'prt': prt.text() if prt is not None else None,
            'stationary': stationary.isChecked() if isinstance(stationary, QCheckBox) else None,
            'alphaMax': alpha_max.text() if isinstance(alpha_max, QLineEdit) and alpha_max.isEnabled() else None,
        })
    heat = []
    for index, (c_mid, d_mid, model, edit, both) in enumerate(getattr(self, '_heatRows', [])):
        side = self._heatTable.cellWidget(index, 5)
        heat.append({
            'continuous': c_mid, 'dispersed': d_mid, 'model': model.currentData(),
            'residualAlpha': edit.text(), 'bothWays': both.isChecked(),
            'perSide': isinstance(side, QCheckBox) and side.isChecked(),   # GG-729
            'coeffs': [[n, e.text()] for n, e in
                       getattr(self, '_heatCoeffEdits', {}).get(index, {}).items()],   # FA-A19-2
        })
    return {'blending': _mpBlendingValues(self),
            'removedPairs': [list(key) for key in sorted(self._removedPairs)],
            'primary': primary, 'phases': phases, 'heat': heat, 'frames': _rl7_7_values(self)}


def _mpSurfaceValues(self):
    from foamflow.base.base import Function1Scalar
    rows = []
    for row in range(self._surfaceTable.rowCount()):
        model_combo = self._surfaceTable.cellWidget(row, 2)
        mid1, mid2 = model_combo.property('mids')
        fn = Function1Scalar()
        self._surfaceTable.cellWidget(row, 5).updateData(fn)   # the widget's choice, no store read
        function = {'type': fn.type.value if fn.type is not None else None}
        if fn.type == Function1Type.CONSTANT:
            function.update(constant=fn.constant.text, default=fn.constant.number())
        elif fn.type in (Function1Type.ANTOINE, Function1Type.ANTOINE_EXTENDED):
            function['coefficients'] = getattr(fn, 'coefficients', None) or {}
        else:
            function['table'] = [[r.t, r.v] for r in fn.table or []]
        rows.append({'mid1': mid1, 'mid2': mid2, 'model': model_combo.currentData(),
                     'constant': self._surfaceTable.cellWidget(row, 3).text(),
                     'liquid': self._surfaceTable.cellWidget(row, 4).currentData(),
                     'function': function})
    return rows


def _mpValues(self, family, selected):
    """The OK's settings as models.multiphase.save takes them."""
    values = {
        'model': selected, 'family': family,
        'populationBalance': self._populationBalance.isChecked(),
        'perPhaseTransport': self._perPhaseTransport.isChecked(),
        'pbe': _mpPbeValues(self),
        'cavitationCoeffStyle': self._cavitationCoeffStyle.currentData(),
        'surfaces': _mpSurfaceValues(self),
        'cavitation': {'model': self._cavitationModel.currentData(), 'pSat': self._pSat.text(),
                       'liquid': self._cavitationLiquid.currentData(),
                       'vapour': self._cavitationVapour.currentData(),
                       'coeffs': list(self._cavitationCoeffForm.getValues().items())},
    }
    if selected == 'driftFlux':
        values['drift'] = _mpDriftValues(self)
    elif selected == 'eulerEuler':
        values['euler'] = _mpEulerValues(self)
    return values


def _mpAccept(self, family, selected):
    """The OK through models.multiphase.save: the relocated fvModel editors'
    calls run inside it, in order."""
    from foamflow.commands import CommandError
    from foamflow.view.setup.models.fvmodel_editor import editor_call, editor_failed, editor_saved
    calls, own = [], []
    for editor in self._relocatedFvEditors:
        call = editor_call(editor)
        if call is None:
            own.append(editor)   # outside the command catalogue: its own save, after the OK's
        else:
            calls.append((editor, call))
    try:
        values = _mpValues(self, family, selected)
        values['editors'] = [call for _editor, call in calls]
        result = _command('models.multiphase.save', {'values': values})
        for (editor, call), saved in zip(calls, result['editors']):
            editor_saved(editor, call, saved)
        for editor in own:
            editor.save()
    except CommandError as err:
        errors = getattr(err, 'errors', None) or []
        if any(e.get('code') == 'input_error' for e in errors):   # FA-A56-5
            QMessageBox.critical(self, self.tr("Input Error"), errors[0]['message'])
            return
        if err.details.get('reason') in ('save_rule', 'multicomponent_transport'):   # T9-O2, NEW-L9-3: reason text
            for editor, call in calls:
                editor_failed(editor, call, err)
            QMessageBox.warning(self, self.tr("Multiphase"), err.message)
            return
        ex = err.cause if err.cause is not None else err
        for editor, call in calls:
            editor_failed(editor, call, ex)
        QMessageBox.critical(self, self.tr("Save Error"), self.tr("Failed to persist multiphase settings: {0}").format(ex))
        return
    except Exception as ex:  # noqa: BLE001 - the dialog's Save Error box
        QMessageBox.critical(self, self.tr("Save Error"), self.tr("Failed to persist multiphase settings: {0}").format(ex))
        return
    super(MultiphaseModelDialog, self).accept()


# T8-S4 M1: the cavitation models are offered only where OpenFOAM 13 has a cavitation
# fvModel (two-phase VoF, Euler-Euler; not drift flux, not VoF with 3+ phases). The items
# are greyed with the reason rather than hidden, and a stored model reloads as none there;
# models.multiphase.save refuses the same combination by the same rule (multiphase_rules).
_refresh_before_cavitation_offer = MultiphaseModelDialog._refresh


def _offerCavitation(self):
    from foamflow.commands.models.multiphase_rules import cavitation_refusal
    combo = getattr(self, '_cavitationModel', None)
    if combo is None:
        return
    _primary, secondaries = self._phaseMids()
    reason = cavitation_refusal(self._selectedModel(), len(secondaries), 'schnerrSauer')
    model = combo.model()
    for i in range(combo.count()):
        if combo.itemData(i) == 'none':
            continue
        item = model.item(i) if hasattr(model, 'item') else None
        if item is not None:
            item.setEnabled(not reason)
        # T9-W1: each item's own table reason (the v13 support table names the model)
        own = reason and (cavitation_refusal(self._selectedModel(), len(secondaries), combo.itemData(i)) or reason)
        combo.setItemData(i, own, Qt.ToolTipRole)
    combo.setToolTip(reason)
    if reason:
        if combo.currentData() not in (None, 'none'):
            combo.setCurrentIndex(max(0, combo.findData('none')))
    else:
        self._updateCompressibleOnlyCavitation()   # it owns the compressible-only items where offered


def _refreshOfferingCavitation(self):
    _refresh_before_cavitation_offer(self)
    _offerCavitation(self)


MultiphaseModelDialog._refresh = _refreshOfferingCavitation
MultiphaseModelDialog._offerCavitation = _offerCavitation


# ---- T9-P2b (owner, 2026-11-24): Phase Type column of the Euler-Euler phase table -------------------------
# Per phase: Automatic (the writer's rule before this control: energy, Stationary box, mixture material, the
# Per-Phase Sources and Species & Combustion reacting phase) or one of the seven OpenFOAM 13 phase model types
# (phaseModels.C:51-247; the legacy alias multiComponentPhaseModel is not offered). The OK sends it as
# euler.primary.phaseType / euler.phases[].phaseType to models.multiphase.save, which stores it and refuses a
# choice v13 cannot build with the reason. A chosen type also sets the Stationary box (a stationary type ticks
# it). Appended so no cited line moves.
PHASE_TYPE_COLUMN = 14
_loadPhaseTable_before_t9_p2b = MultiphaseModelDialog._loadPhaseTable


def _phaseTypeSyncStationary(self, mid, combo):
    from foamflow.openfoam.constant.euler_phase_type import STATIONARY
    from foamflow.openfoam.constant.phase_properties_euler import is_solid_material
    box = _liveCell(self._phaseTable, f'phaseStationary_{mid}')
    if box is None or _liveCell(self._phaseTable, combo.objectName()) is not combo:  # PF-31: a replaced row's combo
        return
    chosen = combo.currentData() or ''
    if chosen:
        box.setChecked(chosen in STATIONARY)
        box.setEnabled(False)
    else:
        box.setEnabled(not is_solid_material(mid))


def _loadPhaseTable_t9_p2b(self):
    _loadPhaseTable_before_t9_p2b(self)
    if self._phaseTable.columnCount() != PHASE_TYPE_COLUMN:     # Euler-Euler only (14 columns)
        return
    from foamflow.openfoam.constant.euler_phase_type import PHASE_TYPES, TYPE_ORDER, chosen_type_by_mid, cite
    table = self._phaseTable
    table.setColumnCount(PHASE_TYPE_COLUMN + 1)
    table.setHorizontalHeaderItem(PHASE_TYPE_COLUMN, QTableWidgetItem(self.tr('Phase Type')))
    rname = self._activeRegion()
    for row in range(table.rowCount()):
        item = table.item(row, 1)
        if item is None:
            continue
        mid = item.data(Qt.UserRole)
        combo = QComboBox(table)
        combo.setObjectName(f'phaseType_{mid}')
        combo.addItem(self.tr('Automatic'), '')
        combo.setItemData(0, self.tr('The type FoamFlow derives: energy (isothermal or not), the Stationary box, '
                                     'a mixture material, a Per-Phase Sources or Species & Combustion reaction.'),
                          Qt.ToolTipRole)
        for name in TYPE_ORDER:
            combo.addItem(name, name)
            combo.setItemData(combo.count() - 1, f'{name}: built on {PHASE_TYPES[name][0]} '
                                                 f'(OpenFOAM 13 {cite(name)})', Qt.ToolTipRole)
        chosen = chosen_type_by_mid(rname, mid, self._db)
        combo.setCurrentIndex(max(0, combo.findData(chosen)))
        combo.setToolTip(self.tr('OpenFOAM 13 phase model type of this phase (phaseProperties type). '
                                 'Automatic keeps the derived type.'))
        table.setCellWidget(row, PHASE_TYPE_COLUMN, combo)
        if row > 0:
            combo.currentIndexChanged.connect(lambda _i, m=mid, c=combo: _phaseTypeSyncStationary(self, m, c))
            _phaseTypeSyncStationary(self, mid, combo)
    refitTable(table)


MultiphaseModelDialog._loadPhaseTable = _loadPhaseTable_t9_p2b
_mpEulerValues_before_t9_p2b = _mpEulerValues


def _mpEulerValues(self):  # noqa: F811
    values = _mpEulerValues_before_t9_p2b(self)
    table = self._phaseTable
    if table.columnCount() <= PHASE_TYPE_COLUMN:
        return values

    from foamflow.openfoam.constant.euler_phase_type import chosen_type_by_mid
    rname = self._activeRegion()

    def _put(row, part):   # only a choice, or a stored choice put back to Automatic, is sent
        combo = table.cellWidget(row, PHASE_TYPE_COLUMN)
        item = table.item(row, 1)
        if not isinstance(combo, QComboBox) or item is None:
            return
        chosen = combo.currentData() or ''
        if chosen or chosen_type_by_mid(rname, item.data(Qt.UserRole), self._db):
            part['phaseType'] = chosen

    _put(0, values['primary'])
    for row, phase in zip(range(1, table.rowCount()), values['phases']):
        _put(row, phase)
    return values


# ------------------------------------------------------------ FF-0768
# Appended so no cited line moves (FF-H712). v13 multiphaseEuler builds its cavitation
# through multiphaseEulerCavitation, which constructs compressible::cavitationModel
# (applications/modules/multiphaseEuler/fvModels/multiphaseEulerCavitation/
# multiphaseEulerCavitation.C:53) and links libcompressibleCavitationModels
# (fvModels/Make/options:30), so Saito is registered there as under compressibleVoF.
# Only the incompressible VoF families lack it.

def _compressibleCavitationRegistered(family) -> bool:
    family = str(family or '')
    return family.startswith('compressible') or family == 'multiphaseEuler'


def _updateCompressibleOnlyCavitation_ff0768(self):
    """Enable the compressible-cavitation-library models (Saito) where v13 links that
    library: the compressible VoF families and multiphaseEuler."""
    if not getattr(self, '_compressibleOnlyCavitation', None):
        return
    button = self._radioGroup.checkedButton()
    family = button.property('solverFamily') if button else ''
    registered = _compressibleCavitationRegistered(family)
    model = self._cavitationModel.model()
    for i in range(self._cavitationModel.count()):
        key = self._cavitationModel.itemData(i)
        if key not in self._compressibleOnlyCavitation:
            continue
        item = model.item(i) if hasattr(model, 'item') else None
        if item is not None:
            item.setEnabled(registered)
        self._cavitationModel.setItemData(
            i,
            self.tr('Requires a compressible VoF solver or Multiphase Euler-Euler: this model is '
                    'only registered by the compressible cavitation library, which the '
                    'incompressible VoF solvers do not link.')
            if not registered else '',
            Qt.ToolTipRole)
    # A family change to an incompressible VoF solver must not leave it selected.
    if not registered and self._cavitationModel.currentData() in self._compressibleOnlyCavitation:
        self._cavitationModel.setCurrentIndex(max(0, self._cavitationModel.findData('none')))


MultiphaseModelDialog._updateCompressibleOnlyCavitation = _updateCompressibleOnlyCavitation_ff0768


# ------------------------------------------------------------ FF-0791
# Appended so no cited line moves (FF-H712). Owner decision 2026-11-30 (option B): a
# stored linear blending with authored content (a second section, thresholds other than
# the 0.7 / 0.3 seed, or Drag blending segregated) counts as chosen, as the writer's
# blending_scope.effective_blending now does, so the combo shows `linear` and the OK
# records modelChosen; only an untouched linear seed is shown as the granular default.
_shownBlendingModel_before_ff0791 = MultiphaseModelDialog._shownBlendingModel


def _shownBlendingModel_ff0791(self, eulerBase, rname):
    model = _shownBlendingModel_before_ff0791(self, eulerBase, rname)
    shown, chosen = getattr(self, '_blendingModelShown', (model, False))
    if not chosen and self._value(eulerBase + '/model', 'linear') == 'linear':
        from foamflow.openfoam.constant.blending_scope import blending_authored
        try:
            authored = blending_authored(self._db, rname)
        except Exception:  # noqa: BLE001 - an unreadable blending is the seed
            logger.exception('Failed to read the blending of %s', rname)
            authored = False
        if authored:
            model = 'linear'
            self._blendingModelShown = (model, True)
    return model


MultiphaseModelDialog._shownBlendingModel = _shownBlendingModel_ff0791


# ---- MRMP / FF-0841 (lane C): the region picker ----------------------------------------------------------
# The multiphase model is stored per region (regions/region/multiphase): foamMultiRun builds every region from
# the module regionSolvers names for it (OpenFOAM-13 regionSolvers.C:122-158). In a multi-region case the
# dialog shows a Region combo at the top (fluid regions only; hidden in a single-region case). The region it
# opens on is found by its solver module -- the first fluid region that runs a multiphase module
# (region_solver_rule.multiphase_region_module), else the first fluid region -- never by its position in the
# region list. Switching the combo reloads every control from that region; OK sends ``region`` to
# models.multiphase.save (one code path). A family whose module FoamFlow does not write as a region yet, or
# whose module cannot sit on a thermally coupled interface the region has (region_solver_rule a3), is shown
# disabled with the refusal text; the save refuses the same by the same rules. Appended (FF-H712).
from PySide6.QtWidgets import QComboBox as _MrmpComboBox, QFormLayout as _MrmpFormLayout  # noqa: E402

#: the region the open Multiphase dialog edits (ensure_interactions / add_pair read it); None = none open
_MRMP_DIALOG_REGION = [None]


def mrmp_fluid_regions(db) -> list:
    """The regions a multiphase model may be stored on: the fluid regions (role fluid), in region order."""
    from foamflow.coredb.region_solver_rule import ROLE_FLUID, region_role
    out = []
    for rname in db.getRegions():
        try:
            if region_role(rname, db) == ROLE_FLUID:
                out.append(rname)
        except Exception:  # noqa: BLE001 - a region without a material is not offered
            logger.debug('region role of %r unreadable', rname, exc_info=True)
    return out


def mrmp_default_region(db) -> str:
    """The region the dialog opens on: the first fluid region whose solver module is a multiphase module,
    else the first fluid region, else the first region ('' in a single-region case)."""
    from foamflow.coredb.region_solver_rule import multiphase_region_module
    regions = db.getRegions()
    if len(regions) < 2:
        return regions[0] if regions else ''
    fluids = mrmp_fluid_regions(db)
    for rname in fluids:
        try:
            if multiphase_region_module(rname, db) is not None:
                return rname
        except Exception:  # noqa: BLE001
            logger.debug('multiphase module of %r unreadable', rname, exc_info=True)
    return fluids[0] if fluids else regions[0]


def mrmp_family_refusal(db, rname, family) -> str:
    """'' or why ``family`` (a solver-family radio) cannot be stored on ``rname`` of a multi-region case:
    FoamFlow does not write that module as a region yet (WRITTEN_REGION_MODULES), or the module registers no
    thermal coupling object and the region has a thermally coupled boundary (FF-H1475)."""
    if not family or family == 'off' or len(db.getRegions()) < 2:
        return ''
    from foamflow.coredb import region_solver_rule as rule
    label = f'"{rname}"' if rname else 'the default region'
    if family not in rule.WRITTEN_REGION_MODULES:
        return (f'FoamFlow does not write a {family} region in a multi-region case yet; accepted with '
                f'{", ".join(sorted(rule.WRITTEN_REGION_MODULES))} or in a single-region case.')
    facts = rule.MODULE_FACTS.get(family)
    if facts is not None and not facts.couples_thermally:
        coupled = rule.thermally_coupled_boundaries(rname, db)
        if coupled:
            names = ', '.join(f'"{b}"' for b in coupled)
            return (f'The OpenFOAM-13 module {family} registers no thermal coupling object ({facts.citation}), '
                    f'but boundary {names} of region {label} couples temperature with a neighbour region. '
                    f'Accepted when no boundary of region {label} couples temperature with a neighbour region, '
                    f'or with Compressible VoF (two phases) or Euler-Euler.')
    return ''


def _mrmpBuildRegionCombo(self):
    fluids = mrmp_fluid_regions(self._db) if len(self._db.getRegions()) > 1 else []
    host = QWidget(self)
    form = _MrmpFormLayout(host)
    form.setContentsMargins(0, 0, 0, 0)
    self._regionCombo = _MrmpComboBox(host)
    self._regionCombo.setObjectName('regionCombo')
    self._regionCombo.setToolTip(self.tr(
        'The region whose multiphase model is edited. Every region of a multi-region case runs its own '
        'OpenFOAM module (system/controlDict regionSolvers). Switching reloads the stored settings of that '
        'region; unsaved edits of the previous region are discarded.'))
    for rname in fluids:
        self._regionCombo.addItem(rname, rname)
    default = mrmp_default_region(self._db)
    self._regionCombo.setCurrentIndex(max(0, self._regionCombo.findData(default)))
    form.addRow(self.tr('Region'), self._regionCombo)
    host.setVisible(bool(fluids))
    self._regionHost = host
    self.layout().insertWidget(0, host)
    self._regionCombo.currentIndexChanged.connect(lambda _i: _mrmpRegionChanged(self))


def _mrmpActiveRegion(self):
    combo = getattr(self, '_regionCombo', None)
    if combo is not None and combo.count():
        return combo.currentData()
    return mrmp_default_region(self._db)


def _mrmpGateFamilies(self):
    rname = self._activeRegion()
    for button in self._radioGroup.buttons():
        family = button.property('solverFamily')
        if button.property('mrmpTip') is None:
            button.setProperty('mrmpTip', button.toolTip() or '')
        why = mrmp_family_refusal(self._db, rname, family)
        button.setEnabled(not why or button.isChecked())
        button.setToolTip(button.property('mrmpTip') + (('\n\n' + self.tr('Not available: ') + why) if why else ''))


def _mrmpRegionChanged(self):
    _MRMP_DIALOG_REGION[0] = self._activeRegion()
    self._load()


_mrmp_setupUi_before = MultiphaseModelDialog._setupUi
_mrmp_load_before = MultiphaseModelDialog._load


def _mrmpSetupUi(self):
    _mrmp_setupUi_before(self)
    _mrmpBuildRegionCombo(self)
    _MRMP_DIALOG_REGION[0] = self._activeRegion()


def _mrmpLoad(self, *args, **kwargs):
    self._xpath = RegionDB.multiphaseXPath(self._activeRegion())
    _MRMP_DIALOG_REGION[0] = self._activeRegion()
    result = _mrmp_load_before(self, *args, **kwargs)
    _mrmpGateFamilies(self)
    return result


_mrmpSetupUi.__wrapped__ = _mrmp_setupUi_before
_mrmpLoad.__wrapped__ = _mrmp_load_before
MultiphaseModelDialog._setupUi = _mrmpSetupUi
MultiphaseModelDialog._load = _mrmpLoad
MultiphaseModelDialog._activeRegion = _mrmpActiveRegion

_mrmp_values_before = _mpValues
_mrmp_command_before = _command


def _mrmp_save_values(values):
    """models.multiphase.save of a multi-region case carries the dialog's region. Added in `_command`, so the
    OK's own `_mpValues` dict literal stays the one the address harness reads (derive_verify_xpath payload map)."""
    from foamflow.coredb import coredb as _cdb
    return dict(values, region=_MRMP_DIALOG_REGION[0]) if len(_cdb.CoreDB().getRegions()) > 1 and _MRMP_DIALOG_REGION[0] is not None else values


def _command(op_id, params):  # noqa: F811
    """The region of the open dialog goes with the region-scoped multiphase ops of a multi-region case."""
    if (op_id in ('models.multiphase.ensure_interactions', 'models.multiphase.add_pair')
            and 'region' not in params and _MRMP_DIALOG_REGION[0] is not None):
        from foamflow.coredb import coredb as _cdb
        if len(_cdb.CoreDB().getRegions()) > 1:
            params = dict(params, region=_MRMP_DIALOG_REGION[0])
    return _mrmp_command_before(op_id, dict(params, values=_mrmp_save_values(params['values'])) if op_id == 'models.multiphase.save' and 'region' not in (params.get('values') or {}) else params)


# ---- OWNERQ/A.md Q5 (owner yes 2026-12-02): no "Liquid properties" item under multiphaseEuler -------------
# OpenFOAM-13 multiphaseEuler builds its interface sigma from applications/modules/multiphaseEuler/phaseSystem/
# surfaceTensionCoefficientModels, which holds constantSurfaceTensionCoefficient alone; liquidProperties lives
# only in libcompressibleInterfaceProperties. The item is not listed in the Euler combo (FF-0776 dropped
# "Temperature dependent" the same way); the VoF and drift-flux combos keep their disabled item. A stored
# liquidProperties sigma on an Euler region shows as Constant (multiphase_rules.euler_sigma_refusals refuses
# the stored one at save).
_offerLiquidSigma_before_q5 = MultiphaseModelDialog._offerLiquidSigma


def _offerLiquidSigma_q5(self, model_combo, rname, mid1, mid2):
    if self._selectedFamily() != 'multiphaseEuler':
        return _offerLiquidSigma_before_q5(self, model_combo, rname, mid1, mid2)
    model = SurfaceTensionDB.getModel(rname, mid1, mid2, self._db)
    return SurfaceTensionDB.MODEL_CONSTANT if model == SurfaceTensionDB.MODEL_LIQUID_PROPERTIES else model


_offerLiquidSigma_q5.__wrapped__ = _offerLiquidSigma_before_q5
MultiphaseModelDialog._offerLiquidSigma = _offerLiquidSigma_q5


# MRMP / FF-0841 (lane C): Wave Conditions opens on the region the Region picker shows (the waves are stored
# per region, RegionDB.waveConditionsXPath).
def _mrmpOpenWaveConditions(self):
    from foamflow.view.setup.models.wave_conditions_dialog import WaveConditionsDialog
    WaveConditionsDialog(self, region=self._activeRegion()).exec()


_mrmpOpenWaveConditions.__wrapped__ = MultiphaseModelDialog._openWaveConditions
MultiphaseModelDialog._openWaveConditions = _mrmpOpenWaveConditions


# ---- MRMP / FF-0841 (lane C): a region that is not a fluid region has no phases ------------------------------
# A solid region runs the solid module and a film region the film module (OpenFOAM-13 regionSolvers); neither
# builds phases, so no multiphase family can be stored on it (models.multiphase.save refuses it with
# region / not_applicable). The Region combo lists fluid regions only; a case with no fluid region (a film +
# solid case such as rivuletPanel) opens on its first region, and every family is shown disabled with this
# reason instead of being offered. Appended (FF-H712).
_mrmp_family_refusal_before_nonfluid = mrmp_family_refusal


def mrmp_family_refusal(db, rname, family) -> str:  # noqa: F811
    if family and family != 'off' and len(db.getRegions()) > 1 and rname not in mrmp_fluid_regions(db):
        from foamflow.coredb.region_solver_rule import region_role
        try:
            role = region_role(rname, db)
        except Exception:  # noqa: BLE001 - a region without a material: no role
            role = 'unknown'
        return (f'Region "{rname}" is a {role} region: it runs the {role} module, which has no phases. Accepted '
                f'on a fluid region (add a fluid region, or choose one in the Region box).')
    return _mrmp_family_refusal_before_nonfluid(db, rname, family)


mrmp_family_refusal.__wrapped__ = _mrmp_family_refusal_before_nonfluid


# AB1.C2-FIX L13 / NEW-L13-3 (owner yes 2026-12-06): the continuous phase's Sct line states its reason and remedy,
# with the text the euler_pair command uses (phase_transport_options.sctRefusal). Rebound so no cited line moves.
_mp_missing_before_sct_remedy = MultiphaseModelDialog._pbeMissingInputs


def _mp_missing_with_sct_remedy(self):
    from foamflow.openfoam.constant.phase_transport_options import sctRefusal
    out = _mp_missing_before_sct_remedy(self)
    pt = getattr(self, '_primaryTransport', {})
    tm, sct = pt.get('thermoTransportTurbulentModel'), pt.get('thermoTransportSct')
    if tm is None or sct is None:
        return out
    model = (tm.currentData() if isinstance(tm, QComboBox) else tm.text()) or ''
    line = sctRefusal(model, sct.text(), 'continuous phase')
    return [line if (line and item == 'continuous phase transport %s: Sct' % model) else item for item in out]


_mp_missing_with_sct_remedy.__wrapped__ = _mp_missing_before_sct_remedy
MultiphaseModelDialog._pbeMissingInputs = _mp_missing_with_sct_remedy


# ---- AB1.C2-FIX round 2 F2, item 2 / C040 (owner 2026-12-06): the reacting-phase notice ------------------------------
# A Phase type reactingPhaseModel with no combustion model for that phase is accepted (OpenFOAM 13 selects
# noCombustion, combustionModelNew.C:50-61). While such a choice stands, a line under the phase table says so, with
# the text models.multiphase.save returns in notices.no_combustion (euler_phase_type.no_combustion_notice). It
# follows the Phase Type combos as they change; hidden when no phase is concerned. Appended so no cited line moves.
_loadPhaseTable_before_c2f2_f2 = MultiphaseModelDialog._loadPhaseTable


def _refreshNoCombustionNotice(self):
    from foamflow.commands.models.euler_phase_type import no_combustion_notice
    label = getattr(self, '_noCombustionNotice', None)
    if label is None:
        return
    table = self._phaseTable
    lines = []
    if table.columnCount() > PHASE_TYPE_COLUMN:
        rname = self._activeRegion()
        for row in range(table.rowCount()):
            combo, item = table.cellWidget(row, PHASE_TYPE_COLUMN), table.item(row, 1)
            if not isinstance(combo, QComboBox) or item is None:
                continue
            try:
                line = no_combustion_notice(self._db, rname, MaterialDB.getOpenfoamName(item.data(Qt.UserRole)),
                                            combo.currentData() or '')
            except (LookupError, ValueError, TypeError, AttributeError):
                line = ''
            if line:
                lines.append(line)
    label.setText('\n'.join(lines))
    label.setVisible(bool(lines))


def _loadPhaseTable_c2f2_f2(self):
    _loadPhaseTable_before_c2f2_f2(self)
    table = self._phaseTable
    if getattr(self, '_noCombustionNotice', None) is None:
        layout = table.parentWidget().layout() if table.parentWidget() is not None else None
        if layout is None:
            return
        label = QLabel('', table.parentWidget())
        label.setObjectName('phaseTypeNoCombustionNotice')
        label.setWordWrap(True)
        label.setVisible(False)
        layout.insertWidget(layout.indexOf(table) + 1, label)
        self._noCombustionNotice = label
    for row in range(table.rowCount()):
        combo = table.cellWidget(row, PHASE_TYPE_COLUMN) if table.columnCount() > PHASE_TYPE_COLUMN else None
        if isinstance(combo, QComboBox):
            combo.currentIndexChanged.connect(lambda _i: _refreshNoCombustionNotice(self))
    _refreshNoCombustionNotice(self)


MultiphaseModelDialog._loadPhaseTable = _loadPhaseTable_c2f2_f2
MultiphaseModelDialog._refreshNoCombustionNotice = _refreshNoCombustionNotice


# ---------------------------------------------------------------------------------------------
# GW.6 models/04_multiphase (owner-approved widget decision, 2026-12-07; hybrid, base fable):
# - the one-line "Workflow notes" box is folded into "Solver Details" (one read-only area; the
#   label object self._modelNotes is kept, only re-parented);
# - the phase-combination notice under the phase table is styled as a warning, and the standing
#   hint is split into one line per instruction;
# - a tab or nested page whose groups are all hidden for the chosen solver family is hidden, not
#   shown empty (codex); the Pop. Balance page is hidden (was greyed) until Population balance is
#   ticked. Visibility follows the same state the save reads (the family radios and the
#   populationBalance checkbox); nothing is removed or reset.
_GW6_PHASE_HINT = ('Add or remove materials in Cell Zone Conditions > Materials.\n'
                   'Configure Euler-Euler diameters in this table.')
_setupUi_before_gw6 = MultiphaseModelDialog._setupUi
_refresh_before_gw6 = MultiphaseModelDialog._refresh
_updateModelNotes_before_gw6 = MultiphaseModelDialog._updateModelNotes


def _setupUi_gw6(self):
    _setupUi_before_gw6(self)
    notes_group = self._modelNotes.parentWidget()
    solver_group = self._solverInfo.parentWidget()
    if isinstance(notes_group, QGroupBox) and isinstance(solver_group, QGroupBox) \
            and notes_group is not solver_group and solver_group.layout() is not None:
        notes_group.layout().removeWidget(self._modelNotes)
        solver_group.layout().addWidget(self._modelNotes)
        notes_group.setVisible(False)
        notes_group.setObjectName('workflowNotesFolded')
    phases_group = self._phaseTable.parentWidget()
    for label in phases_group.findChildren(QLabel):
        if label.text().startswith('Add/remove materials'):
            label.setObjectName('phaseTableHint')
            label.setText(self.tr(_GW6_PHASE_HINT))
    # The freed height goes to the Active Phases table (not to a trailing stretch).
    content_layout = phases_group.parentWidget().layout()
    at = content_layout.indexOf(phases_group)
    if at >= 0:
        content_layout.setStretch(at, 1)
        for later in range(at + 1, content_layout.count()):
            content_layout.setStretch(later, 0)
            if isEmptySlot(content_layout, later):  # layout_items, no bare itemAt
                content_layout.takeAt(later)
                break
    # Solver Details is the one read-only area now: its text colour follows the same token
    # theme as its background (it inherited the palette text, unreadable on bg.base).
    themedStyle(self._solverInfo, lambda: (
        f'font-family: monospace; background-color: {status_colors.token("bg.base")}; '
        f'color: {status_colors.token("text.primary")}; padding: 10px; border-radius: 4px;'))


def _updateModelNotes_gw6(self):
    _updateModelNotes_before_gw6(self)
    button = self._radioGroup.checkedButton()
    family = button.property('solverFamily') if button else 'off'
    # The note line only carries text for Off; for a family Solver Details says it all.
    self._modelNotes.setVisible(family == 'off')


def _styleNoCombustionNoticeGW6(self):
    label = getattr(self, '_noCombustionNotice', None)
    if label is None or label.property('gw6Styled'):
        return
    label.setProperty('gw6Styled', True)
    from foamflow.view.setup.models.themed_style import warningBoxStyle
    themedStyle(label, lambda: warningBoxStyle() + ' font-weight: bold;')


def _gw6PageHasContent(page) -> bool:
    boxes = [box for box in page.findChildren(QGroupBox)
             if not isinstance(box.parentWidget(), QGroupBox)]
    if not boxes:
        return True
    return any(box.isVisibleTo(page) for box in boxes)


def _applyFamilyTabVisibilityGW6(self):
    tabs = getattr(self, '_tabs', None)
    if tabs is None:
        return
    pbe = self._populationBalance.isChecked()
    for index in range(tabs.count()):
        page = tabs.widget(index)
        nested = page.findChild(QTabWidget)
        if nested is not None and nested.objectName().startswith('groupTabs_'):
            any_shown = False
            for sub in range(nested.count()):
                shown = _gw6PageHasContent(nested.widget(sub))
                if nested.tabText(sub) == self.tr('Pop. Balance'):
                    shown = pbe
                    nested.setTabEnabled(sub, pbe)
                nested.setTabVisible(sub, shown)
                any_shown = any_shown or shown
            tabs.setTabVisible(index, any_shown)
        elif index not in (0, tabs.count() - 1):     # Models & Phases and Diagnostics always show
            tabs.setTabVisible(index, _gw6PageHasContent(page))


def _refresh_gw6(self):
    _refresh_before_gw6(self)
    _styleNoCombustionNoticeGW6(self)
    _applyFamilyTabVisibilityGW6(self)


def _onPbeCheckboxChanged_gw6(self):
    """Pop. Balance sits in the nested 'Numerics & PBE' page since the tab consolidation; the
    old top-level search never found it. Hidden (and disabled) until ticked."""
    _applyFamilyTabVisibilityGW6(self)


MultiphaseModelDialog._setupUi = _setupUi_gw6
MultiphaseModelDialog._refresh = _refresh_gw6
MultiphaseModelDialog._updateModelNotes = _updateModelNotes_gw6
MultiphaseModelDialog._onPbeCheckboxChanged = _onPbeCheckboxChanged_gw6
MultiphaseModelDialog._styleNoCombustionNoticeGW6 = _styleNoCombustionNoticeGW6
MultiphaseModelDialog._applyFamilyTabVisibilityGW6 = _applyFamilyTabVisibilityGW6


# ---- GW.7 PF-31 (2026-12-11): a replaced row neither reads nor writes the live one. setCellWidget and setRowCount
# delete a row's widgets only when events run, so findChild by name can return the replaced row's widget. The heat
# table's own fault (a widget placed over the Coefficients box) and its stale slot are PF-12 and PF-20, above.
def _liveCell(table, name):
    """The widget named `name` that stands in a cell of the table now, else None."""
    for row in range(table.rowCount()):
        for column in range(table.columnCount()):
            widget = table.cellWidget(row, column)
            if widget is not None and widget.objectName() == name:
                return widget
    return None


# ---- GW.7 PF-34 (2026-12-11): the population balance's solver controls, beside Source Update Interval --------------
# v13 reads them from the fvSolution block named like the balance: nCorrectors and tolerance have no default
# (populationBalanceModel.C:1362-1368), scale is true (velocityGroup.C:232) and solveOnFinalIterOnly is false
# (populationBalanceModelI.H:86) when absent.
def _buildPbeSolverControls(self, tab, layout):
    from foamflow.openfoam.system.fv_solution import PBE_SOLVER_DEFAULTS as start
    self._pbeNCorrectors = QSpinBox(tab)
    self._pbeNCorrectors.setObjectName('pbeNCorrectors')
    self._pbeNCorrectors.setRange(0, 1000000)
    self._pbeNCorrectors.setValue(int(start['nCorrectors']))
    self._pbeNCorrectors.setToolTip(self.tr('nCorrectors: solutions of the size group equations per solve'))
    layout.addRow(self.tr('Correctors'), self._pbeNCorrectors)
    self._pbeTolerance = QLineEdit(start['tolerance'], tab)
    self._pbeTolerance.setObjectName('pbeTolerance')
    self._pbeTolerance.setToolTip(self.tr('tolerance: the correctors stop when the largest initial residual is below it'))
    layout.addRow(self.tr('Tolerance'), self._pbeTolerance)
    self._pbeScale = QCheckBox(self.tr('Scale the size group fractions to a sum of one'), tab)
    self._pbeScale.setObjectName('pbeScale')
    self._pbeScale.setChecked(start['scale'] == 'true')
    layout.addRow(self._pbeScale)
    self._pbeSolveOnFinalIterOnly = QCheckBox(self.tr('Solve on the final outer iteration only'), tab)
    self._pbeSolveOnFinalIterOnly.setObjectName('pbeSolveOnFinalIterOnly')
    self._pbeSolveOnFinalIterOnly.setChecked(start['solveOnFinalIterOnly'] == 'true')
    layout.addRow(self._pbeSolveOnFinalIterOnly)


def _pbeSolverValues(self) -> dict:
    return {'nCorrectors': self._pbeNCorrectors.value(), 'tolerance': self._pbeTolerance.text(),
            'scale': self._pbeScale.isChecked(),
            'solveOnFinalIterOnly': self._pbeSolveOnFinalIterOnly.isChecked()}


_pbeMissing_before_solver_controls = MultiphaseModelDialog._pbeMissingInputs


def _pbeMissing_with_solver_controls(self):
    out = _pbeMissing_before_solver_controls(self)
    if (self._selectedModel() == MultiphaseModel.EULER_EULER.value and self._populationBalance.isChecked()
            and not self._pbeTolerance.text().strip()):
        out = [*out, 'population balance solver: Tolerance']
    return out


_pbeMissing_with_solver_controls.__wrapped__ = _pbeMissing_before_solver_controls
MultiphaseModelDialog._pbeMissingInputs = _pbeMissing_with_solver_controls
MultiphaseModelDialog._buildPbeSolverControls = _buildPbeSolverControls
