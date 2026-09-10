#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialogButtonBox, QFormLayout,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QRadioButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget, QPushButton, QDialog, QSpinBox, QHeaderView,
    QScrollArea,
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


logger = logging.getLogger(__name__)


def get_xml_text(parent, tag, default=''):
    el = xml.getElement(parent, tag)
    return el.text if (el is not None and el.text is not None) else default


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

        self._xpath = ModelsDB.MULTIPHASE_MODELS_XPATH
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
        self._tabs = QTabWidget(self)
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
            nested = QTabWidget(host)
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
            FvModelEditor, RawFvModelsEditor, PerPhaseSourcesEditor, editor_specs,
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
        heat.addWidget(self._phaseChangeEditor)
        self._wallBoilingEditor = RawFvModelsEditor(
            self.tr('Wall Boiling Model Stack'), 'wall_boiling',
            'wallBoilingModels', 'Models (YAML)', self)
        self._wallBoilingModels = self._wallBoilingEditor.edit
        heat.addWidget(self._wallBoilingEditor)
        heat.addStretch()

        waves = _tab('Waves')
        self._isotropicDampingEditor = FvModelEditor(
            self.tr('Isotropic Damping'), 'isotropic_damping',
            'isotropicDamping', specs['isotropic_damping'], self)
        self._isotropicDampingEditor.bind(
            self, enable_attr='_isoEnable', fields={
                'origin': '_isoOrigin', 'direction': '_isoDir',
                'scaleStart': '_isoScaleStart', 'scaleDuration': '_isoScaleDuration',
                'lambda': '_isoLambda', 'value': '_isoValue'})
        waves.addWidget(self._isotropicDampingEditor)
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
                'writeForceFields': '_waveWriteForceFields'})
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
            self._vofDampingEditor, self._phaseLimitEditor,
            self._phaseTurbulenceEditor, self._perPhaseSourcesEditor,
        ))

        # The wave editor now owns its entry point on the Waves tab.
        self._waveConditionsButton.hide()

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
        self._compMultiVofRadio = self._addRadio(modelLayout, self.tr('Compressible Multiphase VOF (3+ Phases Isothermal)'), 'compressibleMultiphaseVoF')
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
        self._solverInfo.setStyleSheet(
            f'font-family: monospace; background-color: {status_colors.token("bg.base")}; '
            'padding: 10px; border-radius: 4px;')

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

        self._phaseTable = QTableWidget(0, 10, phasesGroup)
        self._phaseTable.setHorizontalHeaderLabels([
            self.tr('Role'), self.tr('Material'), self.tr('Phase'),
            self.tr('OpenFOAM Name'), self.tr('Source'),
            self.tr('Diameter Model'), self.tr('Diameter (m)'), self.tr('Residual Alpha'),
            self.tr('Turbulence'), self.tr('Prt')
        ])
        self._phaseTable.horizontalHeader().setStretchLastSection(True)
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
        self._surfaceTable.horizontalHeader().setStretchLastSection(True)
        vofLayout.addWidget(self._surfaceTable)
        layout.addWidget(self._vofGroup)

        # Drift Flux
        self._driftGroup = QGroupBox(self.tr('Drift Flux Relative Velocity & Packing'), content)
        driftLayout = QFormLayout(self._driftGroup)

        self._relativeVelocityModel = QComboBox(self._driftGroup)
        self._relativeVelocityModel.setObjectName('driftFluxRelativeVelocity')
        for key, entry in self._registry.drift_flux_options().get('relativeVelocityModels', {}).items():
            self._relativeVelocityModel.addItem(entry.get('label', key), key)

        self._driftCoeffForm = MultiphaseCoefficientForm(self._driftGroup)
        self._relativeVelocityModel.currentIndexChanged.connect(
            lambda _index: self._onDriftModelChanged(self._relativeVelocityModel.currentData())
        )

        self._packingDispersionModel = QComboBox(self._driftGroup)
        self._packingDispersionModel.setObjectName('driftFluxPackingDispersion')
        for key, entry in self._registry.drift_flux_options().get('packingDispersionModels', {}).items():
            self._packingDispersionModel.addItem(entry.get('label', key), key)

        self._packingCoeffForm = MultiphaseCoefficientForm(self._driftGroup)
        self._packingDispersionModel.currentIndexChanged.connect(
            lambda _index: self._onPackingModelChanged(self._packingDispersionModel.currentData())
        )

        driftLayout.addRow(self.tr('Relative Velocity Model'), self._relativeVelocityModel)
        driftLayout.addRow(self._driftCoeffForm)
        driftLayout.addRow(self.tr('Packing Dispersion Model'), self._packingDispersionModel)
        driftLayout.addRow(self._packingCoeffForm)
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
        blendLayout.addWidget(QLabel(self.tr('Heat Blending:'), self._eulerGroup))
        blendLayout.addWidget(self._heatBlending)
        # Isothermal phases: emit pureIsothermalPhaseModel for every phase (phases
        # do not solve their own energy equation), e.g. Grossetete / bubblePipe.
        self._isothermalPhases = QCheckBox(self.tr('Isothermal phases'), self._eulerGroup)
        self._isothermalPhases.setObjectName('isothermalPhases')
        blendLayout.addWidget(self._isothermalPhases)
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
        # Segregated drag coefficients (blending segregated { type segregated; m; n; }).
        self._segM = QLineEdit(self._eulerGroup)
        self._segM.setObjectName('segM')
        self._segM.setPlaceholderText(self.tr('0.5'))
        self._segN = QLineEdit(self._eulerGroup)
        self._segN.setObjectName('segN')
        self._segN.setPlaceholderText(self.tr('8'))
        segLayout.addWidget(self._segBlendingLabel)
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
            for w in (self._segBlendingLabel, self._segFull, self._segPartial,
                      self._segM, self._segN):
                w.setEnabled(on)
        self._dragBlending.currentIndexChanged.connect(lambda _i: _syncSegBlending())
        _syncSegBlending()

        self._pairTable = QTableWidget(0, 8, self._eulerGroup)
        self._pairTable.setHorizontalHeaderLabels([
            self.tr('Continuous'), self.tr('Dispersed'), self.tr('Drag Model'),
            self.tr('Lift Model'), self.tr('Virtual Mass Model'), self.tr('Wall Lubrication'),
            self.tr('Turbulent Dispersion'), self.tr('Action')
        ])
        self._pairTable.horizontalHeader().setStretchLastSection(True)
        pair_header = self._pairTable.horizontalHeader()
        pair_header.setMaximumSectionSize(220)
        pair_header.setSectionResizeMode(QHeaderView.Stretch)
        pair_header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        pair_header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self._pairTable.itemDoubleClicked.connect(self._onPairDoubleClicked)
        eulerLayout.addWidget(self._pairTable)
        layout.addWidget(self._eulerGroup)

        # Heat Transfer Group (Euler-Euler only)
        self._heatGroup = QGroupBox(self.tr('Heat Transfer Pair Models'), content)
        heatLayout = QVBoxLayout(self._heatGroup)
        self._heatTable = QTableWidget(0, 4, self._heatGroup)
        self._heatTable.setHorizontalHeaderLabels([
            self.tr('Continuous'), self.tr('Dispersed'), self.tr('Heat Transfer Model'), self.tr('Residual Alpha')
        ])
        self._heatTable.horizontalHeader().setStretchLastSection(True)
        heat_header = self._heatTable.horizontalHeader()
        heat_header.setMaximumSectionSize(220)
        heat_header.setSectionResizeMode(QHeaderView.Stretch)
        heat_header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        heat_header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        heatLayout.addWidget(self._heatTable)
        lbl_ht = QLabel(self.tr("Written to: constant/heatTransfer"), self._heatGroup)
        lbl_ht.setStyleSheet(
            f"color: {status_colors.muted()}; font-style: italic;")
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
        self._cavitationCoeffForm = MultiphaseCoefficientForm(cav_group)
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
        lbl_cav.setStyleSheet(
            f"color: {status_colors.muted()}; font-style: italic;")
        cav_layout.addWidget(lbl_cav)
        layout.addWidget(cav_group)

        # Wave conditions (constant/waveProperties) — marine VoF incident waves.
        self._waveConditionsButton = QPushButton(self.tr('Wave Conditions…'), content)
        self._waveConditionsButton.setObjectName('waveConditionsButton')
        self._waveConditionsButton.setToolTip(self.tr('Author constant/waveProperties (origin, direction, wave models, UMean).'))
        self._waveConditionsButton.clicked.connect(self._openWaveConditions)
        layout.addWidget(self._waveConditionsButton)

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

        self._formulation = QComboBox(numGroup)
        self._formulation.setObjectName('formulation')
        for key, entry in self._registry.vof_options().get('formulation', {}).get('options', {}).items():
            self._formulation.addItem(entry.get('label', key), key)
        self._populationBalance = QCheckBox(self.tr('Enable population balance (guarded experimental state)'), numGroup)
        self._populationBalance.setObjectName('populationBalance')
        self._perPhaseTransport = QCheckBox(
            self.tr('Per-phase momentum transport (viscoelastic / twoPhaseTransport)'), numGroup)
        self._perPhaseTransport.setObjectName('perPhaseTransport')
        self._perPhaseTransport.setToolTip(self.tr(
            'Write a constant/momentumTransport.<phase> per phase (mixture set to '
            'twoPhaseTransport). Auto-enabled when any phase uses a non-Newtonian '
            'stress model; tick to force it explicitly.'))
        numLayout.addRow(self.tr('VOF Formulation'), self._formulation)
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
        self._boundaryTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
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
        self._refresh()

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
        
        if not family:
            current_model = ModelsDB.getMultiphaseModel().value
            if current_model == 'off':
                family = 'off'
            else:
                from foamflow.openfoam.v13.services.family_router import MultiphaseFamilyRouter
                primary, secondaries = self._phaseMids()
                phase_count = len(secondaries) + 1
                compressible = GeneralDB.isCompressible()
                family = MultiphaseFamilyRouter.resolve(current_model, phase_count, compressible)

        # Temporarily disconnect during load to avoid warning dialogs
        self._radioGroup.buttonToggled.disconnect(self._onSolverFamilyToggled)

        for button in self._radioGroup.buttons():
            if button.property('solverFamily') == family:
                button.setChecked(True)
                break

        self._currentFamily = family
        self._radioGroup.buttonToggled.connect(self._onSolverFamilyToggled)

        self._setCombo(self._formulation, self._db.getValue(self._xpath + '/formulation')
                       if self._db.exists(self._xpath + '/formulation') else 'implicit')
        self._populationBalance.setChecked(
            self._db.getValue(self._xpath + '/populationBalanceEnabled') == 'true'
            if self._db.exists(self._xpath + '/populationBalanceEnabled') else False)
        self._perPhaseTransport.setChecked(
            self._db.getValue(self._xpath + '/perPhaseMomentumTransport') == 'true'
            if self._db.exists(self._xpath + '/perPhaseMomentumTransport') else False)

        rname = self._activeRegion()
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels'
        
        self._setCombo(self._relativeVelocityModel, self._value(base + '/driftFlux/relativeVelocityModel', 'simple'))
        
        eulerBase = base + '/eulerEuler/blending'
        self._setCombo(self._blendingModel, self._value(eulerBase + '/model', 'linear'))
        self._minFull.setText(self._value(eulerBase + '/minFullyContinuousAlpha', '0.7'))
        self._minPartial.setText(self._value(eulerBase + '/minPartlyContinuousAlpha', '0.3'))
        self._segFull.setText(self._value(eulerBase + '/segregatedMinFullyContinuousAlpha', ''))
        self._segPartial.setText(self._value(eulerBase + '/segregatedMinPartlyContinuousAlpha', ''))
        self._segM.setText(self._value(base + '/eulerEuler/segregatedM', ''))
        self._segN.setText(self._value(base + '/eulerEuler/segregatedN', ''))
        self._setCombo(self._dragBlending, self._value(base + '/eulerEuler/dragBlending', 'none'))
        self._setCombo(self._heatBlending, self._value(base + '/eulerEuler/heatBlending', 'none'))
        self._isothermalPhases.setChecked(
            self._db.exists(base + '/eulerEuler/isothermal')
            and self._db.getBool(base + '/eulerEuler/isothermal'))

        cavXfer = RegionDB.getXPath(rname) + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]'
        cavBase = cavXfer + '/cavitation'
        self._setCombo(self._cavitationModel, self._value(cavBase + '/model', 'none'))
        self._updateCompressibleOnlyCavitation()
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
        self._setCombo(self._pbeCoalescenceModel, self._value(pbe_xpath + '/coalescenceModel', 'none'))
        self._setCombo(self._pbeBreakupModel, self._value(pbe_xpath + '/breakupModel', 'none'))
        self._pbeInitDefault.setText(self._value(pbe_xpath + '/initDefaultPhaseDistribution', '0.0'))
        
        self._pbeAddSizeDist.setChecked(self._value(pbe_xpath + '/addSizeDistribution', 'false') == 'true')
        self._pbeAddMoments.setChecked(self._value(pbe_xpath + '/addMoments', 'false') == 'true')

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
        self._vofGroup.setVisible(selected_model in ('volumeOfFluid', 'compressibleVoF'))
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
    )

    def _buildPhaseTurbulenceCombo(self, current):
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
        return combo

    def _loadPhaseTable(self):
        primary, secondaries = self._phaseMids()
        rows = [('Primary / continuous', primary)] + [('Secondary / dispersed', mid) for mid in secondaries]
        self._phaseTable.setRowCount(len(rows))
        
        is_euler = (self._selectedModel() == 'eulerEuler')
        if is_euler:
            self._phaseTable.setColumnCount(10)
            self._phaseTable.setHorizontalHeaderLabels([
                self.tr('Role'), self.tr('Material'), self.tr('Phase'),
                self.tr('OpenFOAM Name'), self.tr('Source'),
                self.tr('Diameter Model'), self.tr('Diameter (m)'), self.tr('Residual Alpha'),
                self.tr('Turbulence'), self.tr('Prt')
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
                    p_combo.addItems(['constant', 'none'])
                    p_combo.setCurrentText(p_model if p_model in ('constant', 'none') else 'constant')
                    self._phaseTable.setCellWidget(row, 5, p_combo)
                    self._phaseTable.setCellWidget(row, 6, QLineEdit(str(p_dia), self._phaseTable))
                    self._phaseTable.setItem(row, 7, QTableWidgetItem("1e-6"))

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
                    combo.addItems(['constant', 'isothermal', 'IATE', 'velocityGroup', 'residualDiameter', 'none'])
                    combo.setCurrentText(d_model)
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
                    self._phaseTable.setCellWidget(row, 8, self._buildPhaseTurbulenceCombo(t_model))

                    # Per-phase turbulent Prandtl number (thermophysicalTransport).
                    prt = self._db.getValue(pair_xpath + '/thermoTransportPrt') if self._db.exists(pair_xpath + '/thermoTransportPrt') else ''
                    prt_edit = QLineEdit(str(prt), self._phaseTable)
                    prt_edit.setObjectName(f'phasePrt_{mid}')
                    prt_edit.setPlaceholderText(self.tr('(none)'))
                    prt_edit.setToolTip(self.tr('Turbulent Prandtl number (eddyDiffusivity). Blank = not written.'))
                    self._phaseTable.setCellWidget(row, 9, prt_edit)

    def _loadSurfaceTable(self):
        rname = self._activeRegion()
        rows = self._db.getSurfaceTensions(rname)
        self._surfaceTable.setRowCount(len(rows))
        for row, (mid1, mid2, value) in enumerate(rows):
            self._surfaceTable.setItem(row, 0, QTableWidgetItem(MaterialDB.getName(mid1)))
            self._surfaceTable.setItem(row, 1, QTableWidgetItem(MaterialDB.getName(mid2)))
            model_combo = QComboBox(self._surfaceTable)
            model_combo.setObjectName(f'surfaceTensionModel_{mid1}_{mid2}')
            model_combo.addItem(self.tr('Constant'), SurfaceTensionDB.MODEL_CONSTANT)
            model_combo.addItem(self.tr('Temperature dependent'), SurfaceTensionDB.MODEL_TEMPERATURE_DEPENDENT)
            model_combo.setProperty('mids', (mid1, mid2))
            model = SurfaceTensionDB.getModel(rname, mid1, mid2, self._db)
            model_combo.setCurrentIndex(max(0, model_combo.findData(model)))
            self._surfaceTable.setCellWidget(row, 2, model_combo)

            value_edit = QLineEdit(str(value), self._surfaceTable)
            value_edit.setObjectName(f'surfaceTensionValue_{mid1}_{mid2}')
            self._surfaceTable.setCellWidget(row, 3, value_edit)

            liquid_combo = QComboBox(self._surfaceTable)
            liquid_combo.setObjectName(f'surfaceTensionLiquid_{mid1}_{mid2}')
            for mid in (mid1, mid2):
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
            self._syncSurfaceRowEditors(model_combo, value_edit, liquid_combo, fn_widget)

    def _syncSurfaceRowEditors(self, model_combo, value_edit, liquid_combo, fn_widget):
        model = model_combo.currentData()
        value_edit.setEnabled(model == SurfaceTensionDB.MODEL_CONSTANT)
        liquid_combo.setEnabled(model == SurfaceTensionDB.MODEL_LIQUID_PROPERTIES)
        fn_widget.setEnabled(model == SurfaceTensionDB.MODEL_TEMPERATURE_DEPENDENT)

    def _loadPairTable(self):
        rname = self._activeRegion()
        primary, secondaries = self._phaseMids()
        RegionDB.ensurePhaseInteractionModels(self._db, rname, primary, secondaries)
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
        pairElements = self._db.getElements(base + '/pair') if self._db.exists(base) else []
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
            
            # Action button to configure
            btn = QPushButton(self.tr("Configure..."), self._pairTable)
            btn.setObjectName(f'pairConfigure_{c_mid}_{d_mid}')
            btn.clicked.connect(lambda _, c=c_mid, d=d_mid: self._configurePair(c, d))
            self._pairTable.setCellWidget(row, 7, btn)

    def _onPairDoubleClicked(self, item):
        row = item.row()
        primary, secondaries = self._phaseMids()
        if row < len(secondaries):
            self._configurePair(primary, secondaries[row])

    def _configurePair(self, continuous_mid, dispersed_mid):
        dlg = EulerPairDialog(self._activeRegion(), continuous_mid, dispersed_mid, self)
        if dlg.exec() == QDialog.Accepted:
            self._loadPairTable()
            self._refreshDictionaryPreview()

    def _loadHeatTable(self):
        rname = self._activeRegion()
        primary, secondaries = self._phaseMids()
        RegionDB.ensurePhaseInteractionModels(self._db, rname, primary, secondaries)
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
        pairElements = self._db.getElements(base + '/pair') if self._db.exists(base) else []
        self._heatTable.setRowCount(len(pairElements))
        self._heatRows = []
        
        for row, pair in enumerate(pairElements):
            c_mid = get_xml_text(pair, 'continuous')
            d_mid = get_xml_text(pair, 'dispersed')
            
            self._heatTable.setItem(row, 0, QTableWidgetItem(MaterialDB.getName(c_mid)))
            self._heatTable.setItem(row, 1, QTableWidgetItem(MaterialDB.getName(d_mid)))
            
            model = get_xml_text(pair, 'heatTransferModel', 'RanzMarshall')
            res = get_xml_text(pair, 'heatTransferResidualAlpha', '1e-4')
            
            heat_combo = self._combo(self._registry.euler_options().get('heatTransferModels', {}), model)
            # One combo per phase pair, so the name carries the row. Named at
            # all because these are table CELL widgets: unnamed they harvest as
            # '<unnamed QComboBox #N>', which is positional and silently
            # re-points any axis addressing one when a combo is added anywhere
            # in this dialog.
            heat_combo.setObjectName(f'eulerHeatTransferModel_{row}')
            res_edit = QLineEdit(res, self._heatTable)
            res_edit.setObjectName(f'eulerHeatTransferResidualAlpha_{row}')
            
            self._heatTable.setCellWidget(row, 2, heat_combo)
            self._heatTable.setCellWidget(row, 3, res_edit)
            self._heatRows.append((c_mid, d_mid, heat_combo, res_edit))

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
            if name == "V0" and self._db.exists(f"{base}/V0/x"):
                values[name] = f"({self._value(base + '/V0/x', '0')} {self._value(base + '/V0/y', '0')} {self._value(base + '/V0/z', '0')})"
            else:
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

        from foamflow.openfoam.v13.services.multiphase_validation_service import MultiphaseValidationService
        srv_errors = MultiphaseValidationService.validate(self._activeRegion())
        if srv_errors:
            messages.append(srv_errors)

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

    def accept(self):
        button = self._radioGroup.checkedButton()
        family = button.property('solverFamily') if button else 'off'
        selected = self._selectedModel()
        
        writer = CoreDBWriter()
        writer.append(self._xpath + '/model', selected, self.tr('Multiphase Model'))
        writer.append(self._xpath + '/solverFamily', family, self.tr('Solver Family'))
        
        families_info = self._registry.data().get('solver_families', {})
        family_info = families_info.get(family, {})
        module = family_info.get('solver_module', '')
        if module:
            writer.append(self._xpath + '/solverModule', module, self.tr('Solver Module'))

        writer.append(self._xpath + '/formulation', self._formulation.currentData(), self.tr('VOF Formulation'))
        writer.append(self._xpath + '/populationBalanceEnabled',
                      'true' if self._populationBalance.isChecked() else 'false',
                      self.tr('Population Balance'))
        # minOccurs=0 and in no template: append it blind and the LookupError
        # inside updateInDB rolls the entire multiphase save back in silence.
        _ppmt = self._xpath + '/perPhaseMomentumTransport'
        _ppmtv = 'true' if self._perPhaseTransport.isChecked() else 'false'
        if coredb.CoreDB().exists(_ppmt):
            writer.append(_ppmt, _ppmtv, self.tr('Per-phase Momentum Transport'))
        elif _ppmtv != 'false':
            writer.addElement(self._xpath,
                              f'<perPhaseMomentumTransport xmlns="https://foamflow.org">'
                              f'{_ppmtv}</perPhaseMomentumTransport>')

        # Write PBE settings
        rname = self._activeRegion()
        pbe_xpath = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler/populationBalance'
        writer.append(pbe_xpath + '/name', self._pbeName.text(), self.tr('Population Balance Name'))
        writer.append(pbe_xpath + '/nGroups', str(self._pbeNGroups.value()), self.tr('Number of Groups'))
        writer.append(pbe_xpath + '/sizingType', self._pbeSizingType.currentData(), self.tr('Sizing Type'))
        writer.append(pbe_xpath + '/minDiameter', self._pbeMinDiameter.text(), self.tr('Minimum Diameter'))
        writer.append(pbe_xpath + '/maxDiameter', self._pbeMaxDiameter.text(), self.tr('Maximum Diameter'))
        writer.append(pbe_xpath + '/continuousPhase', self._pbeContinuousPhase.currentData() or '', self.tr('Continuous Phase'))
        writer.append(pbe_xpath + '/shapeModel', self._pbeShapeModel.currentData(), self.tr('Shape Model'))
        writer.append(pbe_xpath + '/coalescenceModel', self._pbeCoalescenceModel.currentData(), self.tr('Coalescence Model'))
        writer.append(pbe_xpath + '/breakupModel', self._pbeBreakupModel.currentData(), self.tr('Breakup Model'))
        # Serialize the selected coalescence / binary-breakup models as single-entry
        # model stacks so the writer emits a populationBalanceCoeffs block
        # (coalescenceModels ( <model> {} )). 'none' clears the stack.
        import yaml as _yaml
        for _tree_key, _combo in (('coalescenceModelsTree', self._pbeCoalescenceModel),
                                  ('binaryBreakupModelsTree', self._pbeBreakupModel)):
            _model = _combo.currentData()
            _body = _yaml.safe_dump([{'_model': _model}]) if _model and _model != 'none' else ''
            writer.removeElement(pbe_xpath + '/' + _tree_key)
            writer.addElement(pbe_xpath, f'<{_tree_key} xmlns="https://foamflow.org">{_body}</{_tree_key}>')
        writer.append(pbe_xpath + '/initDefaultPhaseDistribution', self._pbeInitDefault.text(), self.tr('Initial Default Phase Distribution'))
        writer.append(pbe_xpath + '/addSizeDistribution', 'true' if self._pbeAddSizeDist.isChecked() else 'false', self.tr('Add Size Distribution'))
        writer.append(pbe_xpath + '/addMoments', 'true' if self._pbeAddMoments.isChecked() else 'false', self.tr('Add Moments'))

        fv_xp = '/models/fvModels'
        writer.append(fv_xp + '/cavitation/coeffStyle', self._cavitationCoeffStyle.currentData(),
                      self.tr('Cavitation fvModels Coefficients'))

        try:
            with self._db:
                errorCount = writer.write()
                if errorCount > 0:
                    QMessageBox.critical(self, self.tr("Input Error"), writer.firstError().toMessage())
                    raise coredb.Cancel()

                self._writeInteractionFields(selected)
                for editor in self._relocatedFvEditors:
                    editor.save(self._db)

                if selected in (MultiphaseModel.COMPRESSIBLE_VOF.value, MultiphaseModel.EULER_EULER.value) or family in ('compressibleVoF', 'compressibleMultiphaseVoF'):
                    self._db.setValue('/general/flowType', 'compressible')
                    self._db.setValue('/models/energyModels', 'on')
            super().accept()
        except coredb.Cancel:
            pass
        except Exception as ex:
            QMessageBox.critical(self, self.tr("Save Error"), self.tr(f"Failed to persist multiphase settings: {ex}"))

    def _writeFvModelToggles(self):
        """Compatibility no-op; relocated editors persist their own active groups."""


    def _writeBlendingProfile(self, base):
        """Persist ONLY the Euler-Euler blending row (model, default + segregated
        thresholds, drag/heat blending, isothermal). Split out from
        _writeInteractionFields so the blending can be authored on its own without
        rewriting the phase/pair tables (which would clobber a phase's diameter/
        IATE d0 that the dialog does not round-trip)."""
        self._db.setValue(base + '/eulerEuler/blending/model', self._blendingModel.currentData())
        self._db.setValue(base + '/eulerEuler/blending/minFullyContinuousAlpha', self._minFull.text())
        self._db.setValue(base + '/eulerEuler/blending/minPartlyContinuousAlpha', self._minPartial.text())
        # Segregated blending profile (second named blending group) — written only
        # when authored, so default-only cases stay single-section.
        for _tag, _w in (('segregatedMinFullyContinuousAlpha', self._segFull),
                         ('segregatedMinPartlyContinuousAlpha', self._segPartial)):
            _txt = _w.text().strip()
            _xp = base + '/eulerEuler/blending/' + _tag
            if _txt:
                if not self._db.exists(_xp):
                    self._db.addElementFromString(base + '/eulerEuler/blending',
                                                  f'<{_tag} xmlns="https://foamflow.org"/>')
                self._db.setValue(_xp, _txt)
            elif self._db.exists(_xp):
                self._db.removeElement(_xp)
        if not self._db.exists(base + '/eulerEuler/isothermal'):
            self._db.addElementFromString(base + '/eulerEuler', '<isothermal xmlns="https://foamflow.org"/>')
        self._db.setValue(base + '/eulerEuler/isothermal',
                          'true' if self._isothermalPhases.isChecked() else 'false')
        if not self._db.exists(base + '/eulerEuler/dragBlending'):
            self._db.addElementFromString(base + '/eulerEuler', '<dragBlending xmlns="https://foamflow.org"/>')
        self._db.setValue(base + '/eulerEuler/dragBlending', self._dragBlending.currentData())
        # Segregated drag coefficients (region-level m/n) — written only when set.
        for _tag, _w in (('segregatedM', self._segM), ('segregatedN', self._segN)):
            _txt = _w.text().strip()
            _xp = base + '/eulerEuler/' + _tag
            if _txt:
                if not self._db.exists(_xp):
                    self._db.addElementFromString(base + '/eulerEuler',
                                                  f'<{_tag} xmlns="https://foamflow.org"/>')
                self._db.setValue(_xp, _txt)
            elif self._db.exists(_xp):
                self._db.removeElement(_xp)
        if not self._db.exists(base + '/eulerEuler/heatBlending'):
            self._db.addElementFromString(base + '/eulerEuler', '<heatBlending xmlns="https://foamflow.org"/>')
        self._db.setValue(base + '/eulerEuler/heatBlending', self._heatBlending.currentData())

    def _writeInteractionFields(self, selected):
        rname = self._activeRegion()
        # '' is the valid single-region default region name; bail only when there is
        # no region at all (see _refresh) so its interactions are still saved.
        if not self._db.getRegions():
            return
        primary, secondaries = self._phaseMids()
        RegionDB.ensurePhaseInteractionModels(self._db, rname, primary, secondaries)
        base = RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels'

        if selected == 'driftFlux':
            self._db.setValue(base + '/driftFlux/relativeVelocityModel', self._relativeVelocityModel.currentData())
            
            # Save Drift flux relative velocity coefficients
            rv_coeffs = self._driftCoeffForm.getValues()
            if rv_coeffs and not self._db.exists(base + '/driftFlux/relativeVelocityCoeffs'):
                self._db.addElementFromString(
                    base + '/driftFlux', '<relativeVelocityCoeffs xmlns="https://foamflow.org"/>')
            for name, val in rv_coeffs.items():
                if name == "V0":
                    # Parse vector (x y z)
                    cleaned = val.replace("(", "").replace(")", "").split()
                    if len(cleaned) == 3:
                        self._db.setValue(base + '/driftFlux/V0/x', cleaned[0])
                        self._db.setValue(base + '/driftFlux/V0/y', cleaned[1])
                        self._db.setValue(base + '/driftFlux/V0/z', cleaned[2])
                else:
                    set_db_value(self._db, base + '/driftFlux', name, val)
                    set_db_value(self._db, base + '/driftFlux/relativeVelocityCoeffs', name, val)

            # Save Packing dispersion
            packing_model = self._packingDispersionModel.currentData()
            set_db_value(self._db, base + '/driftFlux', 'packingDispersionModel', packing_model)
            
            pk_coeffs = self._packingCoeffForm.getValues()
            if pk_coeffs:
                # Ensure packingDispersionCoeffs element exists
                if not self._db.exists(base + '/driftFlux/packingDispersionCoeffs'):
                    self._db.addElementFromString(base + '/driftFlux', '<packingDispersionCoeffs xmlns="https://foamflow.org"/>')
                for name, val in pk_coeffs.items():
                    set_db_value(self._db, base + '/driftFlux/packingDispersionCoeffs', name, val)

        elif selected == 'eulerEuler':
            self._writeBlendingProfile(base)

            # Primary (continuous) phase diameter model (phase table row 0), stored
            # on dedicated elements since the primary has no interaction pair.
            euler = base + '/eulerEuler'
            p_combo = self._phaseTable.cellWidget(0, 5)
            if isinstance(p_combo, QComboBox):
                if not self._db.exists(euler + '/primaryDiameterModel'):
                    self._db.addElementFromString(euler, '<primaryDiameterModel xmlns="https://foamflow.org"/>')
                self._db.setValue(euler + '/primaryDiameterModel', p_combo.currentText())
            p_dia = self._phaseTable.cellWidget(0, 6)
            if isinstance(p_dia, QLineEdit):
                if not self._db.exists(euler + '/primaryDiameter'):
                    self._db.addElementFromString(euler, '<primaryDiameter xmlns="https://foamflow.org"/>')
                self._db.setValue(euler + '/primaryDiameter', p_dia.text())
            # Primary (continuous) phase turbulence + Prt (phase table row 0, cols
            # 8/9), stored on dedicated elements like the primary diameter above.
            p_tcombo = self._phaseTable.cellWidget(0, 8)
            if isinstance(p_tcombo, QComboBox):
                if not self._db.exists(euler + '/primaryMomentumTransportModel'):
                    self._db.addElementFromString(euler, '<primaryMomentumTransportModel xmlns="https://foamflow.org"/>')
                self._db.setValue(euler + '/primaryMomentumTransportModel', p_tcombo.currentData() or '')
            p_prt = self._phaseTable.cellWidget(0, 9)
            if isinstance(p_prt, QLineEdit):
                if not self._db.exists(euler + '/primaryThermoTransportPrt'):
                    self._db.addElementFromString(euler, '<primaryThermoTransportPrt xmlns="https://foamflow.org"/>')
                self._db.setValue(euler + '/primaryThermoTransportPrt', p_prt.text().strip())

            # Save diameters from phaseTable
            for row in range(1, self._phaseTable.rowCount()):
                mid = self._phaseTable.item(row, 1).data(Qt.UserRole)
                dia_model_combo = self._phaseTable.cellWidget(row, 5)
                dia_edit = self._phaseTable.cellWidget(row, 6)
                res_edit = self._phaseTable.cellWidget(row, 7)
                
                xpath = base + f'/eulerEuler/pairs/pair[continuous="{primary}"][dispersed="{mid}"]'
                d_model = dia_model_combo.currentText() if dia_model_combo else 'constant'
                if dia_model_combo:
                    self._db.setValue(xpath + '/diameterModel', d_model)
                if dia_edit:
                    if d_model == 'isothermal':
                        # Diameter field carries d0; p0 is defaulted by the writer.
                        if not self._db.exists(xpath + '/isothermalD0'):
                            self._db.addElementFromString(xpath, '<isothermalD0 xmlns="https://foamflow.org"/>')
                        self._db.setValue(xpath + '/isothermalD0', dia_edit.text())
                    elif d_model == 'velocityGroup':
                        # Diameter field carries the sizeGroups dSph list.
                        if not self._db.exists(xpath + '/sizeGroups'):
                            self._db.addElementFromString(xpath, '<sizeGroups xmlns="https://foamflow.org"/>')
                        self._db.setValue(xpath + '/sizeGroups', dia_edit.text())
                    else:
                        self._db.setValue(xpath + '/diameter', dia_edit.text())
                if res_edit:
                    self._db.setValue(xpath + '/residualAlpha', res_edit.text())
                t_combo = self._phaseTable.cellWidget(row, 8)
                if t_combo is not None:
                    t_model = t_combo.currentData()
                    if not self._db.exists(xpath + '/momentumTransportModel'):
                        self._db.addElementFromString(xpath, '<momentumTransportModel xmlns="https://foamflow.org"/>')
                    self._db.setValue(xpath + '/momentumTransportModel', t_model or '')
                prt_edit = self._phaseTable.cellWidget(row, 9)
                if prt_edit is not None:
                    if not self._db.exists(xpath + '/thermoTransportPrt'):
                        self._db.addElementFromString(xpath, '<thermoTransportPrt xmlns="https://foamflow.org"/>')
                    self._db.setValue(xpath + '/thermoTransportPrt', prt_edit.text().strip())

            # Save Heat Transfer from Transfer Tab. A pair authored outside the
            # derived dispersed-in-primary set (N-phase all-pairs matrix) is
            # seeded without the heat elements, so add them before writing.
            for c_mid, d_mid, combo, edit in getattr(self, '_heatRows', []):
                xpath = base + f'/eulerEuler/pairs/pair[continuous="{c_mid}"][dispersed="{d_mid}"]'
                for tag in ('heatTransferModel', 'heatTransferResidualAlpha'):
                    if not self._db.exists(xpath + '/' + tag):
                        self._db.addElementFromString(xpath, f'<{tag} xmlns="https://foamflow.org"/>')
                self._db.setValue(xpath + '/heatTransferModel', combo.currentData())
                self._db.setValue(xpath + '/heatTransferResidualAlpha', edit.text())

        # VOF Surface tensions
        for row in range(self._surfaceTable.rowCount()):
            model_combo = self._surfaceTable.cellWidget(row, 2)
            value_edit = self._surfaceTable.cellWidget(row, 3)
            liquid_combo = self._surfaceTable.cellWidget(row, 4)
            fn_widget = self._surfaceTable.cellWidget(row, 5)
            mid1, mid2 = model_combo.property('mids')
            SurfaceTensionDB.setModel(self._db, rname, mid1, mid2, model_combo.currentData())
            SurfaceTensionDB.setConstant(self._db, rname, mid1, mid2, value_edit.text())
            SurfaceTensionDB.setLiquidPhase(self._db, rname, mid1, mid2, liquid_combo.currentData())
            fn = SurfaceTensionDB.getTemperatureDependent(rname, mid1, mid2, self._db)
            fn_widget.updateData(fn)
            SurfaceTensionDB.setTemperatureDependent(self._db, rname, mid1, mid2, fn)

        cavXfer = RegionDB.getXPath(rname) + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]'
        cavBase = cavXfer + '/cavitation'
        if self._db.exists(cavBase + '/model'):
            cav_model = self._cavitationModel.currentData()
            self._db.setValue(cavBase + '/model', cav_model)
            self._db.setValue(cavBase + '/vaporizationPressure', self._pSat.text())
            if self._cavitationLiquid.currentData():
                self._db.setValue(cavXfer + '/from', self._cavitationLiquid.currentData())
            if self._cavitationVapour.currentData():
                self._db.setValue(cavXfer + '/to', self._cavitationVapour.currentData())
            # Per-model coefficient block (schema children exist with defaults).
            for name, val in self._cavitationCoeffForm.getValues().items():
                if self._db.exists(f'{cavBase}/{cav_model}/{name}'):
                    self._db.setValue(f'{cavBase}/{cav_model}/{name}', val)

    def _refreshDictionaryPreview(self):
        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
        
        if not hasattr(self, '_previewEdit'):
            return

        dict_name = self._dictSelector.currentData()
        rname = self._activeRegion()
        if not rname:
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
        banner.setStyleSheet(
            f"color: {status_colors.warning()}; "
            f"background-color: {status_colors.token('bg.hover')}; "
            f"border: 1px solid {status_colors.token('border')}; "
            "padding: 8px; border-radius: 4px; font-weight: bold;")
        layout.addRow(banner)
        
        # PBE Name
        self._pbeName = QLineEdit(tab)
        self._pbeName.setObjectName('pbeName')
        layout.addRow(self.tr("Population Balance Name"), self._pbeName)
        
        # Number of groups
        self._pbeNGroups = QSpinBox(tab)
        self._pbeNGroups.setObjectName('pbeNGroups')
        self._pbeNGroups.setRange(2, 100)
        self._pbeNGroups.setValue(5)
        layout.addRow(self.tr("Number of Groups (nGroups)"), self._pbeNGroups)
        
        # Sizing Type
        self._pbeSizingType = QComboBox(tab)
        self._pbeSizingType.setObjectName('pbeSizingType')
        self._pbeSizingType.addItem(self.tr("Uniform"), "uniform")
        self._pbeSizingType.addItem(self.tr("Exponential"), "exponential")
        self._pbeSizingType.addItem(self.tr("Manual"), "manual")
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
        layout.addRow(self.tr("Shape Model"), self._pbeShapeModel)
        
        self._pbeCoalescenceModel = QComboBox(tab)
        self._pbeCoalescenceModel.setObjectName('pbeCoalescenceModel')
        self._pbeCoalescenceModel.addItem(self.tr("None"), "none")
        self._pbeCoalescenceModel.addItem(self.tr("Guarded"), "guarded")
        layout.addRow(self.tr("Coalescence Model"), self._pbeCoalescenceModel)
        
        self._pbeBreakupModel = QComboBox(tab)
        self._pbeBreakupModel.setObjectName('pbeBreakupModel')
        self._pbeBreakupModel.addItem(self.tr("None"), "none")
        self._pbeBreakupModel.addItem(self.tr("Guarded"), "guarded")
        layout.addRow(self.tr("Breakup Model"), self._pbeBreakupModel)
        
        # Field Initialization
        self._pbeInitDefault = QLineEdit("0.0", tab)
        self._pbeInitDefault.setObjectName('pbeInitDefault')
        layout.addRow(self.tr("Default Phase Distribution Field Value"), self._pbeInitDefault)
        
        # Post-Processing Toggles
        self._pbeAddSizeDist = QCheckBox(self.tr("Add size distribution post-processing function object"), tab)
        self._pbeAddSizeDist.setObjectName('pbeAddSizeDist')
        self._pbeAddMoments = QCheckBox(self.tr("Add moments post-processing function object"), tab)
        self._pbeAddMoments.setObjectName('pbeAddMoments')
        layout.addRow(self._pbeAddSizeDist)
        layout.addRow(self._pbeAddMoments)
        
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
        if not rname:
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
                status_item.setForeground(QColor("red"))
                self._boundaryTable.setItem(row, 2, info_item)
                self._boundaryTable.setItem(row, 3, status_item)
                continue

            try:
                if bctype in inlet_types:
                    if not primary_mid and not secondaries_mids:
                        info_item.setText(self.tr("No phases configured"))
                        status_item.setText(self.tr("Error"))
                        status_item.setForeground(QColor("red"))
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
                                    status_item.setForeground(QColor("red"))
                                else:
                                    status_item.setText(self.tr("Valid"))
                                    status_item.setForeground(QColor("green"))
                            else:
                                info_item.setText(f"Secondaries Sum: {sum_secondaries:.4f}")
                                if sum_secondaries > 1.0 + 1e-5:
                                    status_item.setText(self.tr("Error: Exceeds 1.0"))
                                    status_item.setForeground(QColor("red"))
                                else:
                                    status_item.setText(self.tr("Valid"))
                                    status_item.setForeground(QColor("green"))
                        else:
                            info_item.setText(f"Secondaries Sum: {sum_secondaries:.4f}")
                            if sum_secondaries > 1.0 + 1e-5:
                                status_item.setText(self.tr("Error: Exceeds 1.0"))
                                status_item.setForeground(QColor("red"))
                            else:
                                status_item.setText(self.tr("Valid"))
                                status_item.setForeground(QColor("green"))
                elif bctype == 'wall':
                    # Check wall contact angle model
                    ca_model = self._db.getValue(xpath + '/wall/wallAdhesions/model') if self._db.exists(xpath + '/wall/wallAdhesions/model') else 'disabled'
                    info_item.setText(f"Wall Adhesion: {ca_model}")
                    if ca_model in ('constantContactAngle', 'dynamicContactAngle', 'constantAlphaContactAngle', 'dynamicAlphaContactAngle'):
                        status_item.setText(self.tr("Contact Angle Enabled"))
                        status_item.setForeground(QColor("blue"))
                    else:
                        status_item.setText(self.tr("zeroGradient (Default)"))
                        status_item.setForeground(QColor("gray"))
                else:
                    info_item.setText("-")
                    status_item.setText(self.tr("N/A"))
                    status_item.setForeground(QColor("gray"))
            except Exception as e:
                info_item.setText(f"Error: {str(e)}")
                status_item.setText(self.tr("Error"))
                status_item.setForeground(QColor("red"))
                
            self._boundaryTable.setItem(row, 2, info_item)
            self._boundaryTable.setItem(row, 3, status_item)
