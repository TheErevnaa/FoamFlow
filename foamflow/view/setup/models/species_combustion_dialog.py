# -*- coding: utf-8 -*-
import math

from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (QVBoxLayout, QHBoxLayout, QGroupBox,
                               QLabel, QRadioButton, QButtonGroup, QDialogButtonBox,
                               QFormLayout, QLineEdit, QComboBox, QTabWidget,
                               QWidget, QTableWidget, QTableWidgetItem, QCheckBox,
                               QPushButton, QListWidget, QHeaderView, QMessageBox, QScrollArea,
                               QFileDialog, QSizePolicy, QPlainTextEdit)

from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.model_diagnostics_panel import ModelDiagnosticsPanel
from foamflow.view.widgets.notice import showNotice
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle
from foamflow.view.widgets.layout_sizing import (
    configure_form_layout, configure_responsive_tabs,
)

class SpeciesCombustionDialog(ResizableDialog):
    """Unified setup workspace for Species Transport, Combustion, and Chemistry."""

    LAYOUT_VERSION = 2

    def preferredSize(self):
        return QSize(1100, 760)

    def contentSafeMinimumSize(self):
        return QSize(940, 640)

    def __init__(self, parent=None, rname=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Species & Combustion Workspace'))
        self.resize(950, 750)

        self._db = CoreDBReader()
        self._setupUi()

        # P2-D: Add tooltips to workflow mode selectors
        self._offRadio.setToolTip(self.tr("Disable species transport, combustion models, and chemistry solver."))
        self._speciesRadio.setToolTip(self.tr("Solve non-reacting species transport equations. Useful for tracer diffusion or multicomponent mixtures without reactions."))
        self._reactingRadio.setToolTip(self.tr("Solve reacting species transport. Integrates species equations with chemistry reactions and energy equation."))
        self._premixedRadio.setToolTip(self.tr("Xi model for premixed and partially-premixed combustion. Solves progress variable and wrinkling factor equations."))
        self._zoneRadio.setToolTip(self.tr("Apply combustion models and chemistry integration only within designated cell zones."))

        self._reactionsFileEdit.setToolTip(self.tr(
            "Path to an OpenFOAM-format reactions file (e.g. constant/reactions from a tutorial case). "
            "This file will be copied into the generated case and referenced via #include in chemistryProperties."))

        self._rname = self._resolveActiveRegion(rname)
        self._connectSignals()
        self._load(); self._loadedRegionChoice = _regionChoice(self)  # P1-09

        # P1-C: Live validators and tooltips application
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        # FF-0141: the Schmidt box this validated is deleted; Sct is the live one.
        apply_numeric_validator_with_feedback(self._prtEdit, 'generic_positive', self.tr('Prt (Turbulent Prandtl)'), xpath='/Prt')
        apply_numeric_validator_with_feedback(self._sctEdit, 'generic_positive', self.tr('Sct (Turbulent Schmidt)'), xpath='/Sct')
        apply_numeric_validator_with_feedback(self._cmixEdit, 'generic_positive', self.tr('PaSR Cmix'))
        apply_numeric_validator_with_feedback(self._c1Edit, 'generic_positive', self.tr('EDC C1'))
        apply_numeric_validator_with_feedback(self._c2Edit, 'generic_positive', self.tr('EDC C2'))
        apply_numeric_validator_with_feedback(self._infFastCEdit, 'generic_positive', self.tr('Infinitely Fast C'))
        apply_numeric_validator_with_feedback(self._chemInitialStepEdit, 'generic_positive', self.tr('Initial Chemical Time Step'))
        apply_numeric_validator_with_feedback(self._chemMaxStepEdit, 'generic_positive', self.tr('Max Chemical Time Step'))
        apply_numeric_validator_with_feedback(self._premixedEqRatioEdit, 'generic_positive', self.tr('Equivalence Ratio'))
        # FF-0016: removed the Yi relaxation validator (its box was unread).
        # FF-0016: removed the Yi tolerance validator (FF-0132's box).

    def _resolveActiveRegion(self, rname=None) -> str:
        # P1-09: an eligible fluid region, never simply the first region.
        return _resolveSpeciesRegion(rname)

    def _setupUi(self):
        main_layout = QHBoxLayout(self)

        # Left panel: Workflow Mode Selector
        self._workflowGroup = QGroupBox(self.tr("Workflow Mode"))
        self._workflowGroup.setMinimumWidth(200)
        self._workflowGroup.setMaximumWidth(240)
        self._workflowGroup.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        workflow_layout = QVBoxLayout(self._workflowGroup)
        
        self._radioGroup = QButtonGroup(self)
        self._offRadio = QRadioButton(self.tr("Off"))
        self._offRadio.setObjectName('offRadio')
        self._speciesRadio = QRadioButton(self.tr("Species Transport"))
        self._speciesRadio.setObjectName('speciesRadio')
        self._reactingRadio = QRadioButton(self.tr("Reacting Species Transport"))
        self._reactingRadio.setObjectName('reactingRadio')
        self._premixedRadio = QRadioButton(self.tr("Premixed Combustion (Xi)"))
        self._premixedRadio.setObjectName('premixedRadio')
        self._zoneRadio = QRadioButton(self.tr("Zone Combustion (Guarded)"))
        self._zoneRadio.setObjectName('zoneRadio')
        
        self._radioGroup.addButton(self._offRadio, 0)
        self._radioGroup.addButton(self._speciesRadio, 1)
        self._radioGroup.addButton(self._reactingRadio, 2)
        self._radioGroup.addButton(self._premixedRadio, 3)
        self._radioGroup.addButton(self._zoneRadio, 4)

        for btn in [self._offRadio, self._speciesRadio, self._reactingRadio, self._premixedRadio, self._zoneRadio]:
            workflow_layout.addWidget(btn)
        workflow_layout.addStretch()
        main_layout.addWidget(self._workflowGroup, 0)

        # Right panel: 5 Consolidated Setup Tabs
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName('tabs')
        
        # 1. Overview & Mixture Tab
        self._overviewMixtureTab = QWidget()
        om_layout = QVBoxLayout(self._overviewMixtureTab)
        
        self._activeWorkflowLabel = QLabel()
        active_font = self._activeWorkflowLabel.font()
        active_font.setBold(True)
        self._activeWorkflowLabel.setFont(active_font)
        themedStyle(self._activeWorkflowLabel, lambda: f"color: {status_colors.accent()};")
        om_layout.addWidget(self._activeWorkflowLabel)
        
        self._mixGroup = QGroupBox(self.tr("Mixture Properties"))
        mix_layout = QFormLayout(self._mixGroup)
        configure_form_layout(mix_layout, wrap=True)
        self._mixtureCombo = QComboBox()
        self._mixtureCombo.setObjectName('mixtureCombo')
        self._defaultSpeciesCombo = QComboBox()
        self._defaultSpeciesCombo.setObjectName('defaultSpeciesCombo'); self._showBalancingSpecieReadout()  # FF-0098
        self._inputModeCombo = QComboBox()
        self._inputModeCombo.setObjectName('inputModeCombo')
        self._inputModeCombo.addItem(self.tr("Mass Fraction"), "massFraction")
        self._inputModeCombo.addItem(self.tr("Mole Fraction"), "moleFraction")
        # SP-013: normalizeFractions removed (owner-approved 2026-11-23)
        # SP-013: normalizeFractions removed (owner-approved 2026-11-23)
        # Sits with the balancing-species combo it qualifies. The balancing
        # species is always derived as 1 - sum(others); this says whether its
        # FIELD is written as `calculated` (no prescribed boundary condition
        # anywhere) or carries real conditions like every other specie. Both
        # occur in practice — smallPoolFire writes 0/N2 calculated on every
        # patch, counterFlowFlame and verticalChannel prescribe theirs — and
        # nothing else in the setup distinguishes the two.
        self._defaultSpeciesCalculatedCb = QCheckBox(
            self.tr("Write the balancing species as a calculated field"))
        self._defaultSpeciesCalculatedCb.setObjectName("defaultSpeciesCalculated")
        self._defaultSpeciesCalculatedCb.setToolTip(self.tr(
            "The balancing species is never solved for — it is 1 minus the sum of "
            "the others. Tick this to write its field with `calculated` on every "
            "patch, leaving the value entirely to the solver. Leave it clear to "
            "give the species the same boundary conditions as any other."))

        mixture_row = QHBoxLayout()
        mixture_row.addWidget(self._mixtureCombo, 1)
        self._btnImportThermo = QPushButton(self.tr("Import Thermo File..."))
        self._btnImportThermo.setObjectName('btnImportThermo')
        self._btnImportThermo.setToolTip(self.tr(
            "Import an OpenFOAM species thermo dictionary (e.g. constant/thermo.compressibleGas) "
            "as a new mixture. JANAF/Sutherland coefficients per species are parsed into the material "
            "database; physicalProperties is written from these stored species. A thermo file "
            "is only imported, never copied into the case."))
        mixture_row.addWidget(self._btnImportThermo)
        mix_layout.addRow(self.tr("Active Mixture:"), mixture_row)
        mix_layout.addRow(self.tr("Default Balancing Species:"), self._defaultSpeciesCombo)
        mix_layout.addRow(self._defaultSpeciesCalculatedCb)
        mix_layout.addRow(self.tr("Composition Input Mode:"), self._inputModeCombo)
        # SP-013: normalizeFractions removed (owner-approved 2026-11-23)
        # SP-013: normalizeFractions removed (owner-approved 2026-11-23)
        
        self._mixtureSpeciesTable = QTableWidget()
        self._mixtureSpeciesTable.setColumnCount(2)
        self._mixtureSpeciesTable.setHorizontalHeaderLabels([self.tr("Species Name"), self.tr("Initial Fraction Value")])
        self._mixtureSpeciesTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self._mixtureSpeciesTable.setMinimumHeight(150)
        mix_layout.addRow(self._mixtureSpeciesTable)
        om_layout.addWidget(self._mixGroup)
        
        self._specGroup = QGroupBox(self.tr("Active Species in Selected Mixture"))
        spec_layout = QVBoxLayout(self._specGroup)
        self._speciesListWidget = QListWidget()
        self._speciesListWidget.setObjectName('speciesListWidget')
        self._speciesListWidget.setMinimumHeight(130)
        spec_layout.addWidget(self._speciesListWidget)
        om_layout.addWidget(self._specGroup)
        
        self.tabs.addTab(self._overviewMixtureTab, self.tr("Overview"))
        self.tabs.setTabToolTip(0, self.tr("Overview and mixture"))

        # 2. Transport & Boundaries Tab
        self._transportBoundariesTab = QWidget()
        tb_layout = QVBoxLayout(self._transportBoundariesTab)
        
        # Thermophysical Transport group (V1)
        self._thermTransGroup = QGroupBox(self.tr("Thermophysical Transport"))
        therm_layout = QFormLayout(self._thermTransGroup)
        configure_form_layout(therm_layout, wrap=True)
        
        self._transportModeCombo = QComboBox()
        self._transportModeCombo.setObjectName('transportModeCombo')
        self._transportModeCombo.addItem(self.tr("Use OpenFOAM Default"), "openfoamDefault")
        self._transportModeCombo.addItem(self.tr("Write Explicit Dictionary"), "explicit")
        self._transportModeCombo.setToolTip(self.tr(
            "'Use OpenFOAM Default' omits constant/thermophysicalTransport and lets OpenFOAM "
            "fall back to its built-in unityLewisEddyDiffusivity default.\n"
            "'Write Explicit Dictionary' generates the file with the selected model and coefficients."))
        therm_layout.addRow(self.tr("Transport File Mode:"), self._transportModeCombo)
        
        self._transportModelCombo = QComboBox()
        self._transportModelCombo.setObjectName('transportModelCombo')
        # FF-0087. Filled by `_repopulateTransportModelCombo`, which is a
        # function of the current turbulence model: v13 resolves this name in
        # the table for one regime only. The list used to be five names in a
        # flat literal with no reference to turbulence, and eight of the
        # fifteen model x regime pairings it allowed stop the run. The call
        # takes the literal's ten lines so that no line below it moves (the
        # register cites this file by line); the method is appended at the end
        # of the class with the rest of the e9044cce re-landing (b25-salvage).
        # The tooltip is set there, because it names the regime.
        self._repopulateTransportModelCombo()
        therm_layout.addRow(self.tr("Explicit Model:"), self._transportModelCombo)
        
        self._prtEdit = QLineEdit("1")
        self._prtEdit.setObjectName('prtEdit')
        self._prtEdit.setToolTip(self.tr("Turbulent Prandtl number (Prt). Used by turbulent transport models."))
        therm_layout.addRow(self.tr("Prt (Turbulent Prandtl):"), self._prtEdit)
        
        self._sctEdit = QLineEdit("0.7")
        self._sctEdit.setObjectName('sctEdit')
        self._sctEdit.setToolTip(self.tr("Turbulent Schmidt number (Sct). Used by turbulent transport models."))
        therm_layout.addRow(self.tr("Sct (Turbulent Schmidt):"), self._sctEdit)
        
        tb_layout.addWidget(self._thermTransGroup)
        
        self._diffGroup = QGroupBox(self.tr("Diffusion & Schmidt Number"))
        diff_layout = QFormLayout(self._diffGroup)
        configure_form_layout(diff_layout, wrap=True)
        self._diffusionModelCombo = QComboBox()
        self._diffusionModelCombo.setObjectName('diffusionModelCombo')
        self._diffusionModelCombo.addItem("Fickian Fourier", "FickianFourier")
        self._diffusionModelCombo.addItem("Maxwell-Stefan Fourier", "MaxwellStefanFourier")
        self._mixtureDiffCb = QCheckBox(self.tr("Use Mixture-Averaged Diffusion Coefficients"))
        self._mixtureDiffCb.setObjectName('mixtureDiffCb')
        self._thermalDiffCb = QCheckBox(self.tr("Enable Thermal Diffusion (Soret Effect)"))
        self._thermalDiffCb.setObjectName('thermalDiffCb')
        # FF-0141. A second Schmidt-number box stood here. Nothing writes the
        # leaf it saved; the value that reaches the case is the Sct box above.
        diff_layout.addRow(self.tr("Diffusion Model:"), self._diffusionModelCombo)
        diff_layout.addRow(self._mixtureDiffCb)
        diff_layout.addRow(self._thermalDiffCb)
        # FF-0141: its row is gone with it.
        
        self._diffTable = QTableWidget()
        diff_layout.addRow(self._diffTable)
        tb_layout.addWidget(self._diffGroup)
        
        self._boundGroup = QGroupBox(self.tr("Boundary Conditions"))
        bound_layout = QVBoxLayout(self._boundGroup)
        self._boundariesTable = QTableWidget()
        bound_layout.addWidget(self._boundariesTable)
        
        presets_layout = QHBoxLayout()
        self._btnCopyMixture = QPushButton(self.tr("Copy from Mixture Default"))
        self._btnCopyMixture.setObjectName('btnCopyMixture')
        self._btnCopyFuel = QPushButton(self.tr("Copy from Fuel Stream Preset"))
        self._btnCopyFuel.setObjectName('btnCopyFuel')
        self._btnCopyOxidizer = QPushButton(self.tr("Copy from Oxidizer Stream Preset"))
        self._btnCopyOxidizer.setObjectName('btnCopyOxidizer')
        presets_layout.addWidget(self._btnCopyMixture)
        presets_layout.addWidget(self._btnCopyFuel)
        presets_layout.addWidget(self._btnCopyOxidizer)
        bound_layout.addLayout(presets_layout)
        
        self._boundaryStatusLabel = QLabel()
        themedStyle(self._boundaryStatusLabel, lambda: f"font-weight: bold; color: {status_colors.danger()};")
        bound_layout.addWidget(self._boundaryStatusLabel)
        tb_layout.addWidget(self._boundGroup)
        
        self.tabs.addTab(self._transportBoundariesTab, self.tr("Transport"))
        self.tabs.setTabToolTip(self.tabs.count() - 1,
                                self.tr("Transport and boundaries"))

        # 3. Combustion & Chemistry Tab
        self._combustionChemistryTab = QWidget()
        cc_layout = QVBoxLayout(self._combustionChemistryTab)
        
        scroll = QScrollArea(self._combustionChemistryTab)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        cc_layout.addWidget(scroll)
        
        cc_content = QWidget()
        cc_scroll_layout = QVBoxLayout(cc_content)
        
        self._combustionGroup = QGroupBox(self.tr("Combustion Submodel"))
        comb_layout = QFormLayout(self._combustionGroup)
        configure_form_layout(comb_layout, wrap=True)
        self._combCombo = QComboBox()
        self._combCombo.setObjectName('combCombo')
        for label, val in [
            (self.tr("Laminar"), "laminar"),
            (self.tr("PaSR"), "pasr"),
            (self.tr("EDC"), "edc"),
            (self.tr("Diffusion"), "diffusion"),
            (self.tr("Infinitely Fast Chemistry"), "infinitelyFastChemistry"),
            (self.tr("FSD"), "fsd"),
            (self.tr("Zone Combustion"), "zoneCombustion"),
            (self.tr("Premixed (Xi)"), "premixed")
        ]:
            self._combCombo.addItem(label, val)
        comb_layout.addRow(self.tr("Combustion Submodel:"), self._combCombo)
        
        self._cmixEdit = QLineEdit(); self._cmixEdit.setPlaceholderText(self.tr("e.g. 1.0, PaSR tutorials"))  # DF-05 PaSR.C:52
        self._cmixEdit.setObjectName('cmixEdit')
        self._c1Edit = QLineEdit("0.05774")
        self._c1Edit.setObjectName('c1Edit')
        self._c2Edit = QLineEdit("0.5")
        self._c2Edit.setObjectName('c2Edit')
        self._infFastCEdit = QLineEdit("1.0")
        self._infFastCEdit.setObjectName('infFastCEdit')
        self._edcVersionCombo = QComboBox()
        self._edcVersionCombo.setObjectName('edcVersionCombo')
        for v in ['v2005', 'v2016', 'v1996', 'v1981']:  # DF-04: v13 default v2005 first (EDC.C:34-36)
            self._edcVersionCombo.addItem(v, v)
        comb_layout.addRow(self.tr("PaSR Cmix:"), self._cmixEdit)
        comb_layout.addRow(self.tr("EDC Version:"), self._edcVersionCombo)
        comb_layout.addRow(self.tr("EDC C1:"), self._c1Edit)
        comb_layout.addRow(self.tr("EDC C2:"), self._c2Edit)
        self._buildCombustionCoeffRows(comb_layout)  # MOD-027
        comb_layout.addRow(self.tr("Infinitely Fast C:"), self._infFastCEdit)
        # FF-0119. Every FSDCoeffs keyword is a bare lookup in v13 (FSD.C,
        # relaxation.C, consumptionSpeed.C), so the values are exposed here.
        self._buildFsdGroup(comb_layout)
        cc_scroll_layout.addWidget(self._combustionGroup); self._buildSalvagedCombustionControls(comb_layout, cc_scroll_layout)  # FF-0042
        
        self._chemistryGroup = QGroupBox(self.tr("Chemistry Integration"))
        chem_layout = QFormLayout(self._chemistryGroup)
        configure_form_layout(chem_layout, wrap=True)
        self._chemEnabledCb = QCheckBox(self.tr("Enable Chemistry Equations Integration"))
        self._chemEnabledCb.setObjectName('chemEnabledCb')
        # FA-RD-24: the values v13 accepts (basicChemistryModelNew.C:66-74; EulerImplicit, noChemistrySolver = 'none')
        self._chemSolverEdit = QComboBox()
        self._chemSolverEdit.addItems(["ode", "EulerImplicit", "none"])
        self._chemSolverEdit.setObjectName('chemSolverEdit')
        self._chemMethodEdit = QComboBox()
        self._chemMethodEdit.addItems(["chemistryModel"])
        self._chemMethodEdit.setObjectName('chemMethodEdit')
        self._chemInitialStepEdit = QLineEdit("1e-7")
        self._chemInitialStepEdit.setObjectName('chemInitialStepEdit')
        self._chemMaxStepEdit = QLineEdit()  # DF-06: blank = unlimited, v13 great
        self._chemMaxStepEdit.setObjectName('chemMaxStepEdit')
        # GG-134: blank = not written (v13 default great).
        self._chemMaxStepEdit.setPlaceholderText(self.tr('(unlimited)'))
        self._chemLogCb = QCheckBox(self.tr("Enable Chemistry Logs"))
        self._chemLogCb.setObjectName('chemLogCb')
        self._chemCpuLoadCb = QCheckBox(self.tr("Optimize CPU Load Balancing"))
        self._chemCpuLoadCb.setObjectName('chemCpuLoadCb')
        self._chemJacobianCombo = QComboBox()
        self._chemJacobianCombo.setObjectName('chemJacobianCombo')
        self._chemJacobianCombo.addItem("Fast / Analytical", "fast")
        self._chemJacobianCombo.addItem("Exact / Numerical", "exact")
        # ODE integrator controls (odeCoeffs in chemistryProperties). Large
        # mechanisms (GRI, nc7h16) need a stiff solver (seulex) and a looser
        # relTol; blank = not written (DF-07: v13 relTol 1e-4, absTol small ~2.22e-16; ODESolver.C:65-66).
        # FA-A18-3: the v13 ODESolver table (ODESolverNew.C:36-50 stops on
        # any other word); blank keeps the v13 default.
        self._chemOdeSolverEdit = QComboBox()
        self._chemOdeSolverEdit.setObjectName('chemOdeSolverEdit')
        self._chemOdeSolverEdit.addItem(self.tr("(default)"), '')
        for _ode in V13_ODE_SOLVERS:
            self._chemOdeSolverEdit.addItem(_ode, _ode)
        self._chemOdeRelTolEdit = QLineEdit()
        self._chemOdeRelTolEdit.setObjectName('chemOdeRelTolEdit')
        self._chemOdeRelTolEdit.setPlaceholderText("1e-4 (v13 default)")
        self._chemOdeAbsTolEdit = QLineEdit()
        self._chemOdeAbsTolEdit.setObjectName('chemOdeAbsTolEdit')
        self._chemOdeAbsTolEdit.setPlaceholderText("2.22e-16 (v13 small)")
        chem_layout.addRow(self._chemEnabledCb)
        chem_layout.addRow(self.tr("Chemistry Solver:"), self._chemSolverEdit)
        chem_layout.addRow(self.tr("Chemistry Method:"), self._chemMethodEdit)
        chem_layout.addRow(self.tr("Initial Time Step:"), self._chemInitialStepEdit)
        chem_layout.addRow(self.tr("Max Time Step:"), self._chemMaxStepEdit)
        chem_layout.addRow(self._chemLogCb)
        chem_layout.addRow(self._chemCpuLoadCb)
        chem_layout.addRow(self.tr("Jacobian:"), self._chemJacobianCombo)
        chem_layout.addRow(self.tr("ODE Solver:"), self._chemOdeSolverEdit)
        chem_layout.addRow(self.tr("ODE Rel Tol:"), self._chemOdeRelTolEdit)
        chem_layout.addRow(self.tr("ODE Abs Tol:"), self._chemOdeAbsTolEdit)
        # GG-172/341: TDAC = reduction (DAC) + tabulation (ISAT); unticked
        # writes neither block (v13 runs plain chemistry).
        self._chemTdacGroup = QGroupBox(self.tr("TDAC (reduction + tabulation)"))
        self._chemTdacGroup.setObjectName('chemTdacGroup')
        self._chemTdacGroup.setCheckable(True)
        self._chemTdacGroup.setChecked(False)
        tdac_layout = QFormLayout(self._chemTdacGroup)
        configure_form_layout(tdac_layout, wrap=True)
        self._chemTdacInitialSetEdit = QLineEdit()
        self._chemTdacInitialSetEdit.setObjectName('chemTdacInitialSetEdit')
        self._chemTdacInitialSetEdit.setPlaceholderText("CO CH4 HO2")
        self._chemTdacInitialSetEdit.setToolTip(self.tr(
            "DAC initial species set (space separated, mechanism species)"))
        self._chemTdacReductionTolEdit = QLineEdit("1e-4")
        self._chemTdacReductionTolEdit.setObjectName('chemTdacReductionTolEdit')
        self._chemTdacTabulationTolEdit = QLineEdit("3e-3")
        self._chemTdacTabulationTolEdit.setObjectName('chemTdacTabulationTolEdit')
        # MOD-029: reduction method and the keys each v13 method reads.
        self._chemTdacMethodCombo = QComboBox()
        self._chemTdacMethodCombo.setObjectName('chemTdacMethodCombo')
        for m in ('DAC', 'DRG', 'DRGEP', 'EFA', 'PFA'):
            self._chemTdacMethodCombo.addItem(m, m)
        self._chemTdacExtra = {}
        tdac_layout.addRow(self.tr("Reduction Method:"), self._chemTdacMethodCombo)
        tdac_layout.addRow(self.tr("Initial Set:"), self._chemTdacInitialSetEdit)
        tdac_layout.addRow(self.tr("Reduction Tol:"), self._chemTdacReductionTolEdit)
        self._chemTdacIsat = {}  # GW.7 PF-35: the Tabulation Tol row stands in ISAT Controls
        for _k, _lbl, _tip, _meths in (
                ('automaticSIS', "DAC Automatic SIS:", "DAC: on|off (default off); on needs Fuel Species", ('DAC',)),
                ('fuelSpecies', "DAC Fuel Species:", "DAC with automaticSIS on: pairs 'CH4 1 C2H6 0.5'", ('DAC',)),
                ('forceFuelInclusion', "DAC Force Fuel Inclusion:", "DAC: on|off (v13 default off)", ('DAC',)),
                ('phiTol', "DAC phiTol:", "DAC: v13 default = reduction tolerance", ('DAC',)),
                ('NOxThreshold', "DAC NOx Threshold:", "DAC: v13 default 1800", ('DAC',)),
                ('NGroupBased', "DRGEP NGroupBased:", "DRGEP: v13 default 50", ('DRGEP',)),
                ('sortPart', "EFA sortPart:", "EFA: v13 default 0.05", ('EFA',))):
            _e = QLineEdit()
            _e.setObjectName('chemTdac_' + _k)
            _e.setToolTip(self.tr(_tip))
            self._chemTdacExtra[_k] = _e
            tdac_layout.addRow(self.tr(_lbl), _e)
        self._buildIsatControls(tdac_layout); self._buildCTauChem(chem_layout); chem_layout.addRow(self._chemTdacGroup)  # noqa: E702
        cc_scroll_layout.addWidget(self._chemistryGroup)
        
        self._premixedGroup = QGroupBox(self.tr("Premixed Xi Combustion"))
        pre_layout = QFormLayout(self._premixedGroup)
        configure_form_layout(pre_layout, wrap=True)
        self._premixedFuelEdit = QLineEdit("CH4")
        self._premixedFuelEdit.setObjectName('premixedFuelEdit')
        self._premixedOxidizerEdit = QLineEdit("O2")
        self._premixedOxidizerEdit.setObjectName('premixedOxidizerEdit')
        self._premixedEqRatioEdit = QLineEdit("1.0")
        self._premixedEqRatioEdit.setObjectName('premixedEqRatioEdit')
        # Each combo below is exactly one OpenFOAM v13 runtime-selection table,
        # and the selected item is written into combustionProperties unchanged.
        # They used to carry OpenFOAM v8 names (XiModel algebraic/fixed) and
        # names v13 never had (laminarFlameSpeed GuldersEGR), which the solver
        # could not construct -- or which the writer quietly turned into
        # 'constant', running different physics than was asked for.
        self._premixedXiModel = QComboBox()          # XiModel
        self._premixedXiModel.addItem("equilibrium", "equilibrium")
        self._premixedXiModel.addItem("transport", "transport")
        self._premixedXiModel.addItem("uniformConstant", "uniformConstant")
        self._premixedSuModel = QComboBox()          # SuModel
        for m in ('unstrained', 'linearEquilibrium', 'transport', 'uniformConstant'):
            self._premixedSuModel.addItem(m, m)
        self._premixedXiEqModel = QComboBox()        # XiEqModel
        self._premixedXiEqModel.addItem("constant", "constant")
        self._premixedXiEqModel.addItem("Gulder", "Gulder")
        # A wrapper: CombustionPropertiesXi emits its XiEqIn/lambdaIn plus a
        # NESTED equilibrium block, because XiEqModel::New resolves the inner
        # correlation through subDict("equilibrium"). Written flat it is
        # "keyword equilibrium is undefined".
        self._premixedXiEqModel.addItem("instability", "instability")
        self._premixedCorrelation = QComboBox()      # laminarFlameSpeed
        for c in ('Gulder', 'RaviPetersen', 'constant'):
            self._premixedCorrelation.addItem(c, c)
        # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
        #
        #
        #
        # GG-213: flameWrinkling profile { model } (v13 XiProfileNew.C:36-38).
        self._premixedXiProfileModel = QComboBox()
        self._premixedXiProfileModel.setObjectName('premixedXiProfileModel')
        for p in ('', 'linear', 'cubic', 'uniform'):   # T9-R2 B: blank until chosen (v13 has no default)
            self._premixedXiProfileModel.addItem(p or self.tr('(choose linear, cubic or uniform)'), p)
        # MOD-028: flameWrinkling generationRate (XiGModelNew.C:38) and Gulder
        # XiEqCoeff (Gulder.C:64). Defaults write nothing new.
        self._premixedXiGModel = QComboBox()
        self._premixedXiGModel.setObjectName('premixedXiGModel')
        for g in ('KTS', 'instability'):
            self._premixedXiGModel.addItem(g, g)
        self._premixedGeta = QLineEdit("0.28")
        self._premixedGeta.setObjectName('premixedGeta')
        self._premixedGin = QLineEdit("1")
        self._premixedGin.setObjectName('premixedGin')
        self._premixedXiEqCoeff = QLineEdit("0.62")
        self._premixedXiEqCoeff.setObjectName('premixedXiEqCoeff')
        # FA-A09-2: instability XiEq needs XiEqIn and lambdaIn (a length),
        # both required (instability.C:65-66).
        self._premixedXiEqIn = QLineEdit("2.5")
        self._premixedXiEqIn.setObjectName('premixedXiEqIn')
        self._premixedLambdaIn = QLineEdit("0.05")
        self._premixedLambdaIn.setObjectName('premixedLambdaIn')
        self._premixedConstantSu = QLineEdit("0.4")
        self._premixedConstantSu.setObjectName('premixedConstantSu')
        self._premixedXiCoeff = QLineEdit("0.62")
        self._premixedXiCoeff.setObjectName('premixedXiCoeff')
        self._premixedXiShapeCoeff = QLineEdit("1.0")
        self._premixedXiShapeCoeff.setObjectName('premixedXiShapeCoeff')
        self._premixedUPrimeCoeff = QLineEdit("1.0")
        self._premixedUPrimeCoeff.setObjectName('premixedUPrimeCoeff')
        # Mandatory extinction strain rate for the strained Su models
        # (linearEquilibrium_SuModel.C:41, transport_SuModel.C:45).
        self._premixedSigmaExt = QLineEdit("100")
        self._premixedRaviPetersenCoeffs = QPlainTextEdit()
        self._premixedRaviPetersenCoeffs.setMinimumHeight(80)
        self._premixedRaviPetersenCoeffs.setPlaceholderText(
            'TRef        300;\n'
            'pPoints     ( 1e5 2e5 );\n'
            'EqRPoints   ( 0.6 1.0 1.4 );\n'
            'alpha       ( ( (..) (..) ) ( (..) (..) ) );\n'
            'beta        ( ( (..) (..) ) ( (..) (..) ) );')

        # Stable handles for these four, one per v13 selection table. Without an
        # objectName a combo can only be addressed by its position in the widget
        # tree, which shifts the moment a control is added next to it -- adding
        # the Xi-equilibrium combo above would have re-pointed every index-based
        # reference to the ones after it.
        self._premixedXiModel.setObjectName('premixedXiModel')
        self._premixedSuModel.setObjectName('premixedSuModel')
        self._premixedXiEqModel.setObjectName('premixedXiEqModel')
        self._premixedCorrelation.setObjectName('premixedFlameSpeedCorrelation')
        self._premixedSigmaExt.setObjectName('premixedSigmaExt')
        self._premixedRaviPetersenCoeffs.setObjectName('premixedRaviPetersenCoeffs')
        pre_layout.addRow(self.tr("Fuel Species:"), self._premixedFuelEdit)
        pre_layout.addRow(self.tr("Oxidizer Species:"), self._premixedOxidizerEdit)
        pre_layout.addRow(self.tr("Equivalence Ratio:"), self._premixedEqRatioEdit)
        # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
        pre_layout.addRow(self.tr("Xi Wrinkling Model:"), self._premixedXiModel)
        pre_layout.addRow(self.tr("Flame Wrinkling Profile:"), self._premixedXiProfileModel)
        pre_layout.addRow(self.tr("Xi Equilibrium Correlation:"), self._premixedXiEqModel)
        pre_layout.addRow(self.tr("Laminar Flame Speed Model:"), self._premixedSuModel)
        pre_layout.addRow(self.tr("Flame Speed Correlation:"), self._premixedCorrelation)
        pre_layout.addRow(self.tr("Extinction Strain Rate (1/s):"), self._premixedSigmaExt)
        pre_layout.addRow(self.tr("Constant Su (m/s):"), self._premixedConstantSu)
        pre_layout.addRow(self.tr("Xi Coefficient (XiEq):"), self._premixedXiCoeff)
        pre_layout.addRow(self.tr("Xi Shape Coefficient:"), self._premixedXiShapeCoeff)
        pre_layout.addRow(self.tr("Gulder XiEq Coefficient:"), self._premixedXiEqCoeff)
        pre_layout.addRow(self.tr("Instability XiEqIn:"), self._premixedXiEqIn)
        pre_layout.addRow(self.tr("Instability lambdaIn (m):"), self._premixedLambdaIn)
        pre_layout.addRow(self.tr("Generation Rate Model:"), self._premixedXiGModel)
        pre_layout.addRow(self.tr("KTS Geta:"), self._premixedGeta)
        pre_layout.addRow(self.tr("Instability Gin (1/s):"), self._premixedGin)
        pre_layout.addRow(self.tr("u' Coefficient:"), self._premixedUPrimeCoeff)
        pre_layout.addRow(self.tr("Ravi-Petersen Coefficients:"), self._premixedRaviPetersenCoeffs)
        # FA-RD-11 / FA-RD-12: XiFluid reads no oxidizer and no uPrimeCoeff.
        # XiShapeCoeff is read only by the linear and cubic profiles
        # (linear.C:47, cubic.C:47).
        for _w in (self._premixedOxidizerEdit, self._premixedUPrimeCoeff):
            pre_layout.setRowVisible(_w, False)
        # T9-R2 B: the profile row only for the Xi models that read one (transport.C:70,
        # equilibrium.C:63); uniformConstant reads none, so it is neither asked for nor written.
        from foamflow.openfoam.constant.combustion_properties_xi import XI_MODELS_WITH_PROFILE
        def _syncXiShapeRow(_=None, _lay=pre_layout):
            reads = self._premixedXiModel.currentData() in XI_MODELS_WITH_PROFILE
            _lay.setRowVisible(self._premixedXiProfileModel, reads)
            _lay.setRowVisible(self._premixedXiShapeCoeff, reads and self._premixedXiProfileModel.currentData() in ('linear', 'cubic'))
        self._premixedXiProfileModel.currentIndexChanged.connect(_syncXiShapeRow); self._premixedXiModel.currentIndexChanged.connect(_syncXiShapeRow)
        _syncXiShapeRow()

        # v44: category-based mixture composition. The mixture type selects the
        # heheuPsiThermo mixture and the set of roles (reactants/products or
        # fuel/oxidant/burntProducts); each role binds to a material.
        self._premixedMixGroup = QGroupBox(self.tr("Mixture Composition"))
        mixcomp_layout = QFormLayout(self._premixedMixGroup)
        configure_form_layout(mixcomp_layout, wrap=True)
        self._premixedMixtureType = QComboBox()
        self._premixedMixtureType.setObjectName('premixedMixtureType')
        for mt in ('homogeneous', 'inhomogeneous', 'leanInhomogeneous', 'inhomogeneousEGR'):
            self._premixedMixtureType.addItem(mt, mt)
        self._premixedAFR = QLineEdit("0")
        self._premixedAFR.setObjectName('premixedAFR')
        self._premixedRolesTable = QTableWidget(0, 2)
        self._premixedRolesTable.setHorizontalHeaderLabels([self.tr("Role"), self.tr("Material")])
        self._premixedRolesTable.horizontalHeader().setStretchLastSection(True)
        self._premixedRolesTable.verticalHeader().setVisible(False)
        mixcomp_layout.addRow(self.tr("Mixture Type:"), self._premixedMixtureType)
        mixcomp_layout.addRow(self.tr("Stoichiometric AFR:"), self._premixedAFR)
        mixcomp_layout.addRow(QLabel(self.tr("Mixture roles (leave material empty to use the region material):")))
        mixcomp_layout.addRow(self._premixedRolesTable)
        pre_layout.addRow(self._premixedMixGroup)
        self._premixedMixtureType.currentIndexChanged.connect(
            lambda _: self._rebuildPremixedRolesTable())

        # Gulders laminar-flame-speed correlation coefficients
        self._premixedGuldersGroup = QGroupBox(self.tr("Gulders Correlation Coefficients"))
        gulders_layout = QFormLayout(self._premixedGuldersGroup)
        configure_form_layout(gulders_layout, wrap=True)
        self._premixedGulders = {}
        _gulders_defaults = {'W': '0.446', 'eta': '0.12', 'xi': '4.95', 'alpha': '1.77', 'beta': '-0.2'}
        for k in ('W', 'eta', 'xi', 'alpha', 'beta'):
            edit = QLineEdit(_gulders_defaults[k])
            edit.setObjectName(f'premixedGulders_{k}')
            self._premixedGulders[k] = edit
            gulders_layout.addRow(f"{k}:", edit)
        pre_layout.addRow(self._premixedGuldersGroup)

        # Preset buttons (U1)
        from foamflow.view.setup.models.premixed_xi_presets import PREMIXED_XI_PRESETS
        presetRow = QHBoxLayout()
        presetRow.addWidget(QLabel(self.tr("Presets:")))
        for key, preset in PREMIXED_XI_PRESETS.items():
            btn = QPushButton(preset['label'])
            btn.setObjectName(f'premixedXiPreset_{key}')
            btn.clicked.connect(lambda _=False, k=key: self._applyPremixedPreset(k))
            presetRow.addWidget(btn)
        presetRow.addStretch()
        pre_layout.addRow(presetRow)

        # Ignition sites (structured editor)
        self._ignitionGroup = QGroupBox(self.tr("Ignition Sites"))
        ign_layout = QVBoxLayout(self._ignitionGroup)
        self._ignitionTable = QTableWidget(0, 7)
        self._ignitionTable.setHorizontalHeaderLabels(
            [self.tr("x"), self.tr("y"), self.tr("z"), self.tr("diameter"),
             self.tr("startTime"), self.tr("duration"), self.tr("strength")])
        self._ignitionTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        ign_layout.addWidget(self._ignitionTable)
        ign_btn_row = QHBoxLayout()
        self._btnAddIgnition = QPushButton(self.tr("Add Site"))
        self._btnAddIgnition.setObjectName('btnAddIgnition')
        self._btnRemoveIgnition = QPushButton(self.tr("Remove Selected"))
        self._btnRemoveIgnition.setObjectName('btnRemoveIgnition')
        self._btnAddIgnition.clicked.connect(self._addIgnitionRow)
        self._btnRemoveIgnition.clicked.connect(self._removeIgnitionRow)
        ign_btn_row.addWidget(self._btnAddIgnition)
        ign_btn_row.addWidget(self._btnRemoveIgnition)
        ign_btn_row.addStretch()
        ign_layout.addLayout(ign_btn_row)
        pre_layout.addRow(self._ignitionGroup)
        # FA-RD-9: v13 XiFluid ignites through the bXiIgnition fvModel (the
        # Ignition editor); ignitionSites is read by legacy PDRFoam only.
        self._ignitionGroup.setVisible(False)

        cc_scroll_layout.addWidget(self._premixedGroup)
        
        self._zoneGroup = QGroupBox(self.tr("Zone Combustion Settings"))
        zone_layout = QFormLayout(self._zoneGroup)
        configure_form_layout(zone_layout, wrap=True)
        self._zoneCellZoneEdit = QLineEdit()
        self._zoneCellZoneEdit.setObjectName('zoneCellZoneEdit')
        self._zoneChildModelCombo = QComboBox()
        self._zoneChildModelCombo.setObjectName('zoneChildModelCombo')
        self._zoneChildModelCombo.addItem("laminar", "laminar")
        self._zoneChildModelCombo.addItem("PaSR", "PaSR")
        self._zoneChildModelCombo.addItem("EDC", "EDC")
        self._zoneChildModelCombo.addItem("diffusion", "diffusion")
        self._zoneChildModelCombo.addItem("infinitelyFastChemistry", "infinitelyFastChemistry")
        zone_layout.addRow(self.tr("Target Cell Zone:"), self._zoneCellZoneEdit)
        zone_layout.addRow(self.tr("Zone Combustion Submodel:"), self._zoneChildModelCombo)
        cc_scroll_layout.addWidget(self._zoneGroup)

        # Reaction-mechanism source selector — determines reactionMechanism/mode.
        # Without it the writer defaults to mode='none' and NO reactions are
        # emitted even though rows/files were authored (the ReactionMechanism
        # writer is only registered for mode in {singleReaction, reactionList}).
        self._mechSourceGroup = QGroupBox(self.tr("Reaction Mechanism Source"))
        ms_layout = QFormLayout(self._mechSourceGroup)
        configure_form_layout(ms_layout, wrap=True)
        self._mechanismSourceCombo = QComboBox()
        self._mechanismSourceCombo.setObjectName('mechanismSourceCombo')
        self._mechanismSourceCombo.addItem(self.tr("Inline Arrhenius reactions (table below)"), "reactionList")
        self._mechanismSourceCombo.addItem(self.tr("Single-step reaction equation"), "singleReaction")
        # "External reactions file" persists the schema enum value externalOpenFOAM
        # (an OpenFOAM-native reactions file included verbatim + copied via
        # externalDataFiles). "file" was not a valid reactionMechanism/mode enum.
        self._mechanismSourceCombo.addItem(self.tr("External reactions file"), "externalOpenFOAM")
        self._mechanismSourceCombo.addItem(self.tr("CHEMKIN (convert on generation)"), "chemkin")
        self._mechanismSourceCombo.setToolTip(self.tr(
            "Selects which reaction definition FoamFlow emits at case generation.\n"
            "'Inline' and 'Single-step' are authored in this dialog; 'External file' and "
            "'CHEMKIN' import/convert files into the case. This drives reactionMechanism/mode "
            "— required, or no reactions are written."))
        ms_layout.addRow(self.tr("Mechanism Source:"), self._mechanismSourceCombo)
        self._singleReactionEdit = QLineEdit()
        self._singleReactionEdit.setObjectName('singleReactionEdit')
        self._singleReactionEdit.setPlaceholderText(self.tr('e.g. CH4 + 2O2 = CO2 + 2H2O'))
        self._singleReactionEdit.setToolTip(self.tr(
            "Stoichiometric reaction for single-step models (e.g. infinitelyFastChemistry). "
            "Emitted to constant/reaction."))
        ms_layout.addRow(self.tr("Single Reaction:"), self._singleReactionEdit)
        # FF-0129. The Arrhenius rate a chemistry model reads for it.
        self._buildSingleReactionRateGroup(ms_layout)
        cc_scroll_layout.addWidget(self._mechSourceGroup)
        self._mechanismSourceCombo.currentIndexChanged.connect(
            lambda _=None: self._onMechanismSourceChanged())

        self._extDataGroup = QGroupBox(self.tr("External Data Files"))
        ext_layout = QFormLayout(self._extDataGroup)
        configure_form_layout(ext_layout, wrap=True)

        self._reactionsFileEdit = QLineEdit()
        self._reactionsFileEdit.setObjectName('reactionsFileEdit')
        self._reactionsFileEdit.setPlaceholderText(self.tr('(no file selected)'))
        self._reactionsFileEdit.setReadOnly(True)
        self._btnBrowseReactions = QPushButton(self.tr("Browse..."))
        self._btnBrowseReactions.setObjectName('btnBrowseReactions')
        self._btnClearReactions = QPushButton(self.tr("Clear"))
        self._btnClearReactions.setObjectName('btnClearReactions')
        reactions_row = QHBoxLayout()
        reactions_row.addWidget(self._reactionsFileEdit, 1)
        reactions_row.addWidget(self._btnBrowseReactions)
        reactions_row.addWidget(self._btnClearReactions)
        ext_layout.addRow(self.tr("Reaction Mechanism:"), reactions_row)

        # FA-RD-6: no thermo data file row: a thermo file is import-only
        # ("Import Thermo File..." beside the mixture); the stored species win.
        ext_layout.addRow(QLabel(self.tr(
            "An OpenFOAM-format reactions file (e.g. from a tutorial case) is copied "
            "into the generated case's constant/ directory. Species thermo is written "
            "from the stored species; import a thermo file with Import Thermo File...")))
        cc_scroll_layout.addWidget(self._extDataGroup)

        # ── CHEMKIN import (C3) ──────────────────────────────────────────────
        self._chemkinGroup = QGroupBox(self.tr("CHEMKIN Import"))
        chemkin_layout = QFormLayout(self._chemkinGroup)
        configure_form_layout(chemkin_layout, wrap=True)

        def _fileRow(edit, browse_slot):
            edit.setReadOnly(True)
            edit.setPlaceholderText(self.tr('(no file selected)'))
            btn = QPushButton(self.tr("Browse..."))
            btn.setObjectName(f'browse_{edit.objectName()}')
            btn.clicked.connect(browse_slot)
            row = QHBoxLayout()
            row.addWidget(edit, 1)
            row.addWidget(btn)
            return row

        self._chemkinChemEdit = QLineEdit()
        self._chemkinChemEdit.setObjectName('chemkinChemEdit')
        self._chemkinThermoEdit = QLineEdit()
        self._chemkinThermoEdit.setObjectName('chemkinThermoEdit')
        self._chemkinTransportEdit = QLineEdit()
        self._chemkinTransportEdit.setObjectName('chemkinTransportEdit')
        chemkin_layout.addRow(self.tr("Chemistry File:"),
                              _fileRow(self._chemkinChemEdit, self._browseChemkinChem))
        chemkin_layout.addRow(self.tr("Thermo File:"),
                              _fileRow(self._chemkinThermoEdit, self._browseChemkinThermo))
        chemkin_layout.addRow(self.tr("Transport File (optional):"),
                              _fileRow(self._chemkinTransportEdit, self._browseChemkinTransport))

        self._chemkinConvertCb = QCheckBox(self.tr("Convert on case generation"))
        self._chemkinConvertCb.setObjectName('chemkinConvertCb')
        self._chemkinConvertCb.setChecked(True)
        chemkin_layout.addRow(self._chemkinConvertCb)

        self._chemkinReactionsTarget = QLineEdit("reactions")
        self._chemkinReactionsTarget.setObjectName('chemkinReactionsTarget')
        chemkin_layout.addRow(self.tr("Generated Reactions Target:"), self._chemkinReactionsTarget)

        self._chemkinPreviewLabel = QLabel()
        self._chemkinPreviewLabel.setWordWrap(True)
        self._chemkinPreviewLabel.setTextFormat(Qt.RichText)
        chemkin_layout.addRow(self._chemkinPreviewLabel)
        cc_scroll_layout.addWidget(self._chemkinGroup)

        # ── Inline reactions (C4) ────────────────────────────────────────────
        self._reactionsGroup = QGroupBox(self.tr("Inline Reactions (Arrhenius)"))
        reactions_v = QVBoxLayout(self._reactionsGroup)
        self._reactionsTable = QTableWidget(0, 10)
        # LWB-135: Phase = the surface phase of an
        # irreversiblePhaseSurfaceArrhenius rate (multiphaseEuler); blank
        # for every other type.
        self._reactionsTable.setHorizontalHeaderLabels(
            [self.tr("Enabled"), self.tr("Name"), self.tr("Type"), self.tr("Equation"),
             self.tr("A"), self.tr("beta"), self.tr("Ta"), self.tr("Phase"),
             self.tr("Tlow"), self.tr("Thigh")])  # GG-512..535: blank = not written
        self._reactionsTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        reactions_v.addWidget(self._reactionsTable)
        rxn_btn_row = QHBoxLayout()
        self._btnAddReaction = QPushButton(self.tr("Add Reaction"))
        self._btnAddReaction.setObjectName('btnAddReaction')
        self._btnRemoveReaction = QPushButton(self.tr("Remove Selected"))
        self._btnRemoveReaction.setObjectName('btnRemoveReaction')
        self._btnAddReaction.clicked.connect(self._addReactionRow)
        self._btnRemoveReaction.clicked.connect(self._removeReactionRow)
        rxn_btn_row.addWidget(self._btnAddReaction)
        rxn_btn_row.addWidget(self._btnRemoveReaction)
        rxn_btn_row.addStretch()
        reactions_v.addLayout(rxn_btn_row)
        self._buildRateRows(reactions_v)  # GAP-V02-22/25/26/27, GAP-V10-3
        cc_scroll_layout.addWidget(self._reactionsGroup)
        self._makeCollapsible(self._reactionsGroup, collapsed=True)

        for w in (self._chemkinChemEdit, self._chemkinThermoEdit, self._chemkinTransportEdit,
                  self._chemkinReactionsTarget):
            w.textChanged.connect(lambda _=None: self._updateChemkinPreview())
        self._chemkinConvertCb.toggled.connect(lambda _=None: self._updateChemkinPreview())

        # Make combustion/chemistry groupboxes collapsible
        self._makeCollapsible(self._combustionGroup)
        self._makeCollapsible(self._chemistryGroup)
        # Xi's primary selectors must be reachable when the workflow opens.
        # Collapsing a checkable QGroupBox disables its children, and the
        # selectors had no independent expansion control/address for authoring.
        self._makeCollapsible(self._premixedGroup, collapsed=False)
        self._makeCollapsible(self._zoneGroup, collapsed=True)
        self._makeCollapsible(self._extDataGroup, collapsed=True)
        self._makeCollapsible(self._chemkinGroup, collapsed=True)

        cc_scroll_layout.addStretch()
        scroll.setWidget(cc_content)
        self.tabs.addTab(self._combustionChemistryTab, self.tr("Combustion"))
        self.tabs.setTabToolTip(self.tabs.count() - 1,
                                self.tr("Combustion and chemistry"))

        # FF-0016: removed the "Numerics & Reports" tab. It held six controls
        # -- a Yi relaxation factor, a Yi tolerance (FF-0132's box),
        # a Yi div scheme and three "monitor" checkboxes -- that nothing
        # persisted, no writer emitted and no reader read. The three numbers
        # have live, persisted, EMITTED twins on the Numerical Conditions
        # page; the three checkboxes matched no functionObject any writer
        # emits. The tab also shifted every later tab's index by one, so
        # `_updateTabStates` and the compact captions below move with it.
        # FF-0016: removed the tab page widget and its layout.
        # FF-0016: removed the "Yi Solver Numerics" group and its form layout.
        # FF-0016: removed the "Yi Equations Relaxation Factor" line edit.
        # FF-0016: removed the "Yi Solvers Convergence Tolerance" line edit.
        # FF-0016: removed the "Yi Discretization Scheme (div)" combo and
        # its three items, upwind / linearUpwind / vanLeer.
        # FF-0016: removed the "Equations Reports Monitoring" group.
        # FF-0016: removed the species-residuals monitor checkbox.
        # FF-0016: removed the heat-release-rate monitor checkbox.
        # FF-0016: removed the mass-fraction probes monitor checkbox.
        # FF-0016: removed the addTab(..., "Numerics") call and its tooltip.
        #
        # FF-0063 / FF-0140. The rows below belong to the Transport tab's
        # diffusion group, built above; `diff_layout` is still in scope here
        # and the helper appends them to it. They sit on these lines rather
        # than in the group's own block so that no line the register cites
        # between the two moves.
        self._buildDiffusionReadouts(diff_layout)
        # What it adds, in order:
        #   - `_diffusionModelCombo` is DISABLED: it is the readout of the
        #     family the Explicit Model belongs to (FF-0140), not a setting;
        #   - `_dtTable` (dtTable): the DT a binary-pair model emits under
        #     Soret, which the per-species table was the only place to type;
        #   - `_diffTableNote` (diffTableNote): shown for a model that reads
        #     no diffusivity table at all;
        #   - `_diffModeNote` (diffModeNote): says why the group is greyed
        #     when Transport File Mode is not "Write Explicit Dictionary"
        #     (FF-0063), because the file these values reach is not written.
        # The group's enablement is `_applyDiffusionModeGate`; the table's
        # shape is `_diffusionInputsChanged`.

        # 5. Diagnostics Tab
        self._diagnosticsPanel = ModelDiagnosticsPanel(self)
        self._diagnosticsPanel.setObjectName("diagnosticsPanel")
        
        self._previewTargetCombo = self._diagnosticsPanel.target_combo
        self._previewTargetCombo.addItem("constant/physicalProperties", "constant/physicalProperties")
        self._previewTargetCombo.addItem("constant/thermophysicalTransport", "constant/thermophysicalTransport")
        self._previewTargetCombo.addItem("constant/chemistryProperties", "constant/chemistryProperties")
        
        self._previewText = self._diagnosticsPanel.preview_text
        self._validationList = self._diagnosticsPanel.validation_list
        
        self._setupRelocatedCombustionFvModels()
        self.tabs.addTab(self._diagnosticsPanel, self.tr("Diagnostics"))

        # The compact captions fit without deriving a screen-breaking minimum
        # from the full tab-bar size hint.
        self.tabs.tabBar().setUsesScrollButtons(False)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.setElideMode(Qt.ElideNone)
        for scroll in self.tabs.findChildren(QScrollArea):
            scroll.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        configure_responsive_tabs(
            self.tabs,
            [self.tr('O'), self.tr('Tr.'), self.tr('Comb.'),
             self.tr('Ign.'), self.tr('D')],  # FF-0016: no 'Num.' now
        )

        # Tab mapping dict for backward compat checks
        self._tabWidgets = {
            'Model': self._overviewMixtureTab,
            'Mixture': self._overviewMixtureTab,
            'Species': self._overviewMixtureTab,
            'Diffusion': self._transportBoundariesTab,
            'Boundary': self._transportBoundariesTab,
            'Combustion': self._combustionChemistryTab,
            'Chemistry': self._combustionChemistryTab,
            'Premixed': self._combustionChemistryTab,
            'Zone': self._combustionChemistryTab,
            # FF-0016: removed 'Numerics' (its tab page was deleted).
            # FF-0016: removed 'Reports' (its tab page was deleted).
            'Generated': self._diagnosticsPanel,
            'Validation': self._diagnosticsPanel
        }

        right_container = QWidget()
        right_layout = QVBoxLayout(right_container)
        right_layout.addWidget(self.tabs)
        
        # OK / Cancel Buttons
        self._buttonBox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._buttonBox.accepted.connect(self.accept)
        self._buttonBox.rejected.connect(self.reject)
        right_layout.addWidget(self._buttonBox)
        main_layout.addWidget(right_container, 1)

    def _setupRelocatedCombustionFvModels(self):
        from .fvmodel_editor import FvModelEditor, editor_specs
        specs = editor_specs()
        tab = QWidget(self)
        outer = QVBoxLayout(tab)
        scroll = QScrollArea(tab)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget(scroll)
        body = QVBoxLayout(content)
        scroll.setWidget(content)
        outer.addWidget(scroll)

        self._xiIgnitionEditor = FvModelEditor(
            self.tr('Premixed Xi — Ignition'), 'xi_ignition', 'xiIgnition',
            specs['xi_ignition'], self)
        self._xiIgnitionEditor.bind(
            self, enable_attr='_xiIgnition', fields={
                'type': '_xiIgnitionType', 'cellZone': '_xiIgnitionCellZone',
                'start': '_xiIgnitionStart', 'duration': '_xiIgnitionDuration',
                'strength': '_xiIgnitionStrength', 'period': '_xiIgnitionPeriod',
                'combustionDuration': '_xiIgnitionCombustionDuration',
                'xiCorr/type': '_xiCorrType', 'xiCorr/cellZone': '_xiCorrCellZone',
                'xiCorr/thickness': '_xiCorrThickness',
                'xiCorr/cylinderFraction': '_xiCorrCylinderFraction',
                'xiCorr/bMin': '_xiCorrBMin', 'xiCorr/sphereFraction': '_xiCorrSphereFraction'})
        body.addWidget(self._xiIgnitionEditor)

        self._zeroDReactorEditor = FvModelEditor(
            self.tr('0-D Reactor'), 'zero_d_reactor',
            'zeroDimensionalFixedPressure', specs['zero_d'], self)
        self._zeroDReactorEditor.bind(
            self, enable_attr='_zeroDEnable', fields={'pressure': '_zeroDPressure'})
        body.addWidget(self._zeroDReactorEditor)
        # GAP-V04-14: the 0-D mass source, sibling of the 0-D reactor
        self._zeroDMassSourceEditor = FvModelEditor(
            self.tr('0-D Mass Source'), 'zero_d_mass_source',
            'zeroDimensionalMassSource', specs['zero_d_mass_source'], self)
        body.addWidget(self._zeroDMassSourceEditor)
        # RV-WR-1: offered only with the 0-D reactor (zeroDimensionalMassSourceBase.C:183-189)
        self._zeroDReactorEditor.enable.toggled.connect(self._refreshZeroDMassSource)
        self._refreshZeroDMassSource()
        body.addStretch()
        self.tabs.addTab(tab, self.tr('Ignition / 0-D'))
        self.tabs.setTabToolTip(self.tabs.count() - 1,
                                self.tr('Ignition and 0-D reactor'))

    def _refreshZeroDMassSource(self, *_):
        """RV-WR-1: the 0-D mass source follows the (unsaved) 0-D reactor checkbox."""
        from foamflow.openfoam.feature_availability import ApplicabilityState
        reactor = self._zeroDReactorEditor
        self._zeroDMassSourceEditor.refresh_state(
            active=reactor.state is ApplicabilityState.ACTIVE and reactor.enable.isChecked())

    def _connectSignals(self):
        self._radioGroup.buttonToggled.connect(self._workflowChanged)
        self._mixtureCombo.currentIndexChanged.connect(self._mixtureChanged)
        self._connectDiffusionInputs()  # FF-0140: keyed off the model
        self._combCombo.currentIndexChanged.connect(self._combChanged)
        # FF-0129. A zoneCombustion child decides whether the rate is read.
        self._zoneChildModelCombo.currentIndexChanged.connect(
            lambda _=None: self._updateSingleReactionRateVisibility())
        self._zoneChildModelCombo.currentIndexChanged.connect(  # FA-A02-1
            lambda _=None: self._combChanged(self._combCombo.currentIndex()))
        self._previewTargetCombo.currentTextChanged.connect(self._updatePreview)
        self.tabs.currentChanged.connect(self._tabChanged)
        self._transportModeCombo.currentIndexChanged.connect(self._transportModeChanged)

        self._btnCopyMixture.clicked.connect(self._presetCopyMixture)
        self._btnCopyFuel.clicked.connect(self._presetCopyFuel)
        self._btnCopyOxidizer.clicked.connect(self._presetCopyOxidizer)

        self._btnImportThermo.clicked.connect(self._importThermoFile)
        self._btnBrowseReactions.clicked.connect(self._browseReactionsFile)
        self._btnClearReactions.clicked.connect(lambda: self._reactionsFileEdit.setText(''))

        # Trigger boundary validation on value edits
        self._boundariesTable.cellChanged.connect(self._validateBoundariesSum)

    def _makeCollapsible(self, groupbox, collapsed=False):
        """Make a QGroupBox collapsible by clicking its title."""
        groupbox.setCheckable(True)
        groupbox.setChecked(not collapsed)
        def _toggle(checked, gb=groupbox):
            from foamflow.view.widgets.layout_items import layoutWidgets  # no itemAt() wrappers
            for w in layoutWidgets(gb.layout()):
                if w:
                    w.setVisible(checked)
        groupbox.toggled.connect(_toggle)
        if collapsed:
            _toggle(False)

    def _workflowChanged(self, button, checked):
        if not checked:
            return
        workflow = self._getActiveWorkflowType()
        if hasattr(self, '_currentWorkflow') and self._currentWorkflow != 'off' and workflow == 'off':
            from PySide6.QtWidgets import QMessageBox
            reply = QMessageBox.question(
                self,
                self.tr("Confirm Disabling Model"),
                self.tr("Disabling the species/combustion model turns species transport off and clears the "
                        "combustion submodel on save. Mixture, reaction, chemistry and species boundary values are kept.\n\n"
                        "Are you sure you want to continue?"),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                self._radioGroup.buttonToggled.disconnect(self._workflowChanged)
                mapping = {
                    'off': self._offRadio,
                    'nonReactingMulticomponent': self._speciesRadio,
                    'reactingMulticomponent': self._reactingRadio,
                    'premixedXi': self._premixedRadio,
                    'zoneCombustion': self._zoneRadio
                }
                btn = mapping.get(self._currentWorkflow, self._offRadio)
                btn.setChecked(True)
                self._radioGroup.buttonToggled.connect(self._workflowChanged)
                return

        self._currentWorkflow = workflow
        self._updateTabStates(workflow)
        self._syncCombComboToWorkflow(workflow)  # FA-A02-1/2/3: the workflow owns its combustion model
        self._updateBCsTableHeaders()

    def _getActiveWorkflowType(self) -> str:
        idx = self._radioGroup.checkedId()
        mapping = {
            0: 'off',
            1: 'nonReactingMulticomponent',
            2: 'reactingMulticomponent',
            3: 'premixedXi',
            4: 'zoneCombustion'
        }
        return mapping.get(idx, 'off')

    def _updateTabStates(self, workflow: str):
        # 5 consolidated tabs enablement
        self.tabs.setTabEnabled(0, True)
        self.tabs.setTabEnabled(4, True)
        
        self.tabs.setTabEnabled(1, workflow != 'off')
        
        has_comb = workflow in ['reactingMulticomponent', 'premixedXi', 'zoneCombustion']
        # GG-560..564/568 (t177): an Euler case reacts per phase (reactions.<phase>
        # written from the inline table, LWB-135), under Species Transport --
        # T9-P2: a Reacting workflow runs in the mixture's phase. Open the tab for
        # the mechanism source and the inline table; the combustion and
        # chemistry groups below stay hidden (has_comb is False).
        try:
            euler_reactions = (workflow == 'nonReactingMulticomponent'
                               and ModelsDB.anyEulerEulerRegion())
        except Exception:  # noqa: BLE001 - no models subtree yet
            import logging
            logging.getLogger(__name__).debug('multiphase model unreadable', exc_info=True)
            euler_reactions = False
        self.tabs.setTabEnabled(2, has_comb or euler_reactions)

        self.tabs.setTabEnabled(3, True)  # FF-0016: Ignition / 0-D

        # Inner groupboxes visibility within Combustion & Chemistry
        self._combustionGroup.setVisible(has_comb)
        self._chemistryGroup.setVisible(workflow == 'reactingMulticomponent')
        self._premixedGroup.setVisible(workflow == 'premixedXi')
        self._zoneGroup.setVisible(workflow == 'zoneCombustion')
        self._extDataGroup.setVisible(workflow in ['reactingMulticomponent', 'premixedXi', 'zoneCombustion'])

        # FF-0079. XiFluid holds its thermophysical transport model as a
        # concrete `unityLewisEddyDiffusivity` member and calls no `::New`, so
        # the model this group selects is never looked up for a premixed case
        # while `Prt` IS consumed -- the run silently used a different model
        # from the one shown here. The writer no longer emits the dictionary
        # for XiFluid; the selection is disabled here so the GUI stops offering
        # a choice the solver cannot take.
        self._thermTransGroup.setEnabled(workflow != 'premixedXi')

        self._activeWorkflowLabel.setText(self.tr("Active Workflow: {0}").format(self._radioGroup.checkedButton().text()))

    def _mixtureChanged(self, index):
        mixture_mid = self._mixtureCombo.currentData()
        if not mixture_mid:
            return

        self._speciesListWidget.clear()
        species = MaterialDB.getSpecies(mixture_mid)
        for smid, name in species.items():
            self._speciesListWidget.addItem(f"{name} -> Y.{name} (backed by mid: {smid})")

        self._defaultSpeciesCombo.blockSignals(True)
        self._defaultSpeciesCombo.clear()
        for smid, name in species.items():
            self._defaultSpeciesCombo.addItem(name, smid)
        self._selectPrimarySpecie(mixture_mid); self._defaultSpeciesCombo.blockSignals(False)  # FF-0098

        self._mixtureSpeciesTable.blockSignals(True)
        self._mixtureSpeciesTable.setRowCount(0)
        row = 0
        for smid, name in species.items():
            self._mixtureSpeciesTable.insertRow(row)
            self._mixtureSpeciesTable.setItem(row, 0, QTableWidgetItem(name))
            
            try:
                val = self._db.getValue(
                    f'/regions/region[name="{self._rname}"]/initialization/initialValues/species/mixture[mid="{mixture_mid}"]/specie[mid="{smid}"]/value'
                ) or "0.0"
            except LookupError:
                val = "0.0"
            self._mixtureSpeciesTable.setItem(row, 1, QTableWidgetItem(str(val)))
            row += 1
        self._mixtureSpeciesTable.blockSignals(False)

        self._updateBCsTableHeaders()

    def _updateBCsTableHeaders(self):
        mixture_mid = self._mixtureCombo.currentData()
        if not mixture_mid:
            return

        self._boundariesTable.blockSignals(True)
        self._boundariesTable.setRowCount(0)
        self._boundariesTable.setColumnCount(0)

        species = MaterialDB.getSpecies(mixture_mid)
        species_names = list(species.values())
        species_mids = list(species.keys())

        headers = [self.tr("Boundary Patch"), self.tr("Type")] + species_names
        self._boundariesTable.setColumnCount(len(headers))
        self._boundariesTable.setHorizontalHeaderLabels(headers)
        self._boundariesTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

        row = 0
        for rname in self._db.getRegions():
            for bcid, name, ptype in self._db.getBoundaryConditions(rname):
                if ptype in [BoundaryType.EMPTY.value, BoundaryType.SYMMETRY.value, BoundaryType.WEDGE.value, BoundaryType.INTERFACE.value]:
                    continue

                self._boundariesTable.insertRow(row)
                
                name_item = QTableWidgetItem(name)
                name_item.setData(Qt.UserRole, str(bcid))
                name_item.setFlags(name_item.flags() & ~Qt.ItemIsEditable)
                self._boundariesTable.setItem(row, 0, name_item)

                type_item = QTableWidgetItem(ptype)
                type_item.setFlags(type_item.flags() & ~Qt.ItemIsEditable)
                self._boundariesTable.setItem(row, 1, type_item)

                xpath = BoundaryDB.getXPath(bcid)
                col = 2
                for smid in species_mids:
                    try:
                        val = self._db.getValue(
                            f'{xpath}/species/mixture[mid="{mixture_mid}"]/specie[mid="{smid}"]/value'
                        ) or "0.0"
                    except LookupError:
                        val = "0.0"
                    self._boundariesTable.setItem(row, col, QTableWidgetItem(str(val)))
                    col += 1
                row += 1

        self._boundariesTable.blockSignals(False)
        self._validateBoundariesSum()

    def _validateBoundariesSum(self):
        warning_msg = ""
        mixture_mid = self._mixtureCombo.currentData()
        if not mixture_mid:
            return

        species = MaterialDB.getSpecies(mixture_mid)
        num_species = len(species)
        
        for row in range(self._boundariesTable.rowCount()):
            patch_name = self._boundariesTable.item(row, 0).text()
            total = 0.0
            for col in range(2, 2 + num_species):
                item = self._boundariesTable.item(row, col)
                if item:
                    try:
                        total += float(item.text())
                    except ValueError:
                        pass
            if abs(total - 1.0) > 1e-4:
                warning_msg += self.tr("Warning: Patch '{0}' species sum is {1:.4f} (must equal 1.0).\n").format(patch_name, total)

        self._boundaryStatusLabel.setText(warning_msg)

    def _transportModeChanged(self, index):
        """Update UI state when thermophysical transport mode changes."""
        mode = self._transportModeCombo.currentData()
        # FF-0079. `premixedXi` has no runtime-selected transport model,
        # so 'explicit' must not re-enable the three fields the group
        # above disabled -- this slot runs after `_updateTabStates`.
        is_explicit = (mode == 'explicit') and self._getActiveWorkflowType() != 'premixedXi'
        self._transportModelCombo.setEnabled(is_explicit)
        self._prtEdit.setEnabled(is_explicit)
        self._sctEdit.setEnabled(is_explicit)
        self._applyDiffusionModeGate(is_explicit)  # FF-0063

    def _fillDiffusivityTable(self, kind):
        # FF-0140: was _diffusionModelChanged, keyed off the second combo; the
        # visibility it set is _diffusionInputsChanged's, keyed off the model.
        model = {'Dm': "FickianFourier", 'D': "MaxwellStefanFourier"}.get(kind)
        self._diffTable.blockSignals(True)
        self._diffTable.setRowCount(0)
        self._diffTable.setColumnCount(0)

        mixture_mid = self._mixtureCombo.currentData()
        if not mixture_mid:
            self._diffTable.blockSignals(False)
            return

        species = MaterialDB.getSpecies(mixture_mid)

        if model == "FickianFourier":
            self._diffTable.setColumnCount(3)
            self._diffTable.setHorizontalHeaderLabels([self.tr("Species"), self.tr("Diffusivity (Dm)"), self.tr("Thermal Diffusivity (DT)")])
            self._diffTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

            diffs = SpeciesCombustionModelDB.getSpeciesDiffusivities()
            thermal = SpeciesCombustionModelDB.getThermalDiffusivities()

            row = 0
            for smid, name in species.items():
                self._diffTable.insertRow(row)
                self._diffTable.setItem(row, 0, QTableWidgetItem(name))
                
                dm = diffs.get(name); dm = '' if dm is None else dm  # noqa: E702 audit 25: no invented 1.2e-5
                dt = thermal.get(name, 0.0)
                self._diffTable.setItem(row, 1, QTableWidgetItem(str(dm)))
                self._diffTable.setItem(row, 2, QTableWidgetItem(str(dt)))
                row += 1

        elif model == "MaxwellStefanFourier":
            self._diffTable.setColumnCount(2)
            self._diffTable.setHorizontalHeaderLabels([self.tr("Binary Species Pair"), self.tr("Diffusion Coefficient (D)")])
            self._diffTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)

            pairs = SpeciesCombustionModelDB.getBinaryPairDiffusivities()
            species_names = list(species.values())

            row = 0
            for i in range(len(species_names)):
                for j in range(i, len(species_names)):  # FA-RD-14: self pairs too (MaxwellStefan.C:413-447)
                    pair_str = f"{species_names[i]}-{species_names[j]}"
                    self._diffTable.insertRow(row)
                    self._diffTable.setItem(row, 0, QTableWidgetItem(pair_str))
                    
                    d = pairs.get(pair_str, 1.1e-5)
                    self._diffTable.setItem(row, 1, QTableWidgetItem(str(d)))
                    row += 1

        self._diffTable.blockSignals(False)

    def _combChanged(self, index):
        model = self._combCombo.currentData()
        if model == 'zoneCombustion':  # FA-A02-1: the child's coefficients
            child = self._zoneChildModelCombo.currentData()
            model = {'PaSR': 'pasr', 'EDC': 'edc'}.get(child, child)
        # The workflow owns visibility of this outer selector container.
        # Model changes only toggle their coefficient rows below; hiding the
        # container here makes the selector remove itself from the UI.
        
        self._cmixEdit.setVisible(model == "pasr")
        self._edcVersionCombo.setVisible(model == "edc")
        self._c1Edit.setVisible(model == "edc")
        self._c2Edit.setVisible(model == "edc")
        self._combCoeffVisibility(model)  # MOD-027
        self._infFastCEdit.setVisible(model == "infinitelyFastChemistry")
        self._fsdGroup.setVisible(model == "fsd"); self._salvagedCombVisibility(model)  # FF-0119; FF-0042
        self._updateSingleReactionRateVisibility()  # FF-0129

    # -- FF-0119: FSD coefficients ------------------------------------------
    #: schema leaf under /models/combustionModels/fsd -> (label, default).
    #: The defaults are migrate.py `_version_56`'s, which is what a project
    #: that never saved the element reads back through the writer.
    FSD_XPATH = '/models/combustionModels/fsd'
    FSD_NUMBERS = (
        ('Cv', 'Cv', '0.5'),
        ('ftVarMin', 'ftVarMin', '1e-8'),
        ('relaxation/C', 'C', '1.0'),
        ('relaxation/alpha', 'alpha', '1.0'),
        ('omega0', 'omega0', '1.0'),
        ('eta', 'eta', '-1.0'),
        ('sigmaExt', 'sigmaExt', '1e6'),
        ('omegaMin', 'omegaMin', '1e-4'),
    )

    def _buildFsdGroup(self, parent_layout):
        self._fsdGroup = QGroupBox(self.tr("FSD Coefficients"))
        self._fsdGroup.setObjectName('fsdCoeffsGroup')
        fsd_layout = QFormLayout(self._fsdGroup)
        configure_form_layout(fsd_layout, wrap=True)
        self._fsdEdits = {}
        for leaf, _label, default in self.FSD_NUMBERS:
            edit = QLineEdit(default)
            name = leaf.split('/')[-1]
            prefix = ('fsdRelaxation' if leaf.startswith('relaxation/')
                      else 'fsd')
            edit.setObjectName(prefix + name[0].upper() + name[1:] + 'Edit')
            self._fsdEdits[leaf] = edit
        self._fsdFuelEdit = QLineEdit('CH4')
        self._fsdFuelEdit.setObjectName('fsdFuelEdit')
        self._fsdFuelEdit.setToolTip(self.tr(
            "Names the sub-dictionary of relaxationCoeffs that holds the "
            "consumption-speed coefficients below (relaxation.C reads "
            "subDict(fuel))."))
        self._fsdSemiImplicitCheck = QCheckBox(self.tr("Semi-implicit"))
        self._fsdSemiImplicitCheck.setObjectName('fsdSemiImplicitCheck')

        fsd_layout.addRow(self.tr("Cv:"), self._fsdEdits['Cv'])
        fsd_layout.addRow(self.tr("ftVarMin:"), self._fsdEdits['ftVarMin'])
        fsd_layout.addRow(self.tr("Fuel:"), self._fsdFuelEdit)
        fsd_layout.addRow(self._fsdSemiImplicitCheck)

        relax = QGroupBox(self.tr("Relaxation Flame-Area Model"))
        relax.setObjectName('fsdRelaxationGroup')
        relax_layout = QFormLayout(relax)
        configure_form_layout(relax_layout, wrap=True)
        relax_layout.addRow(self.tr("C:"), self._fsdEdits['relaxation/C'])
        relax_layout.addRow(self.tr("alpha:"),
                            self._fsdEdits['relaxation/alpha'])
        fsd_layout.addRow(relax)

        speed = QGroupBox(self.tr("Consumption Speed (per fuel)"))
        speed.setObjectName('fsdConsumptionSpeedGroup')
        speed_layout = QFormLayout(speed)
        configure_form_layout(speed_layout, wrap=True)
        for leaf in ('omega0', 'eta', 'sigmaExt', 'omegaMin'):
            speed_layout.addRow(self.tr(leaf + ":"), self._fsdEdits[leaf])
        fsd_layout.addRow(speed)

        parent_layout.addRow(self._fsdGroup)

    def _loadFsdCoefficients(self, db):
        def read(leaf, default):
            try:
                value = db.getValue(f'{self.FSD_XPATH}/{leaf}')
            except LookupError:
                return default
            return default if value in (None, '') else value
        for leaf, _label, default in self.FSD_NUMBERS:
            self._fsdEdits[leaf].setText(read(leaf, default))
        self._fsdFuelEdit.setText(read('fuel', 'CH4'))
        self._fsdSemiImplicitCheck.setChecked(
            str(read('semiImplicit', 'false')).lower() in ('true', '1', 'yes'))

    def _fsdCoefficientsError(self):
        """The first FSD field that is not a number, or None."""
        for leaf, label, _default in self.FSD_NUMBERS:
            try:
                float(self._fsdEdits[leaf].text())
            except ValueError:
                return label
        if not self._fsdFuelEdit.text().strip():
            return 'fuel'
        return None

    def _fsdValues(self):
        """FF-0119. Every leaf the FSD writer reads, as typed: the numbers by
        leaf, `fuel` and `semiImplicit`. The OK sends them to
        models.species_combustion.save, which creates the optional `fsd`
        element when the project has none and writes them only when FSD is the
        selected model and every number reads as one."""
        values = {leaf: self._fsdEdits[leaf].text().strip()
                  for leaf, _label, _default in self.FSD_NUMBERS}
        values['fuel'] = self._fsdFuelEdit.text().strip()
        values['semiImplicit'] = (
            'true' if self._fsdSemiImplicitCheck.isChecked() else 'false')
        return values







    # -- FF-0129: single-reaction Arrhenius rate ----------------------------
    SINGLE_RATE_XPATH = (SpeciesCombustionModelDB.REACTION_MECHANISM_XPATH
                         + '/singleReactionRate')

    def _buildSingleReactionRateGroup(self, parent_layout):
        self._singleRateGroup = QGroupBox(
            self.tr("Single-Reaction Arrhenius Rate"))
        self._singleRateGroup.setObjectName('singleReactionRateGroup')
        self._singleRateGroup.setToolTip(self.tr(
            "Read by chemistry models (laminar, PaSR, EDC), which construct "
            "the reaction with an Arrhenius rate: k = A T^beta exp(-Ta/T)."))
        rate_layout = QFormLayout(self._singleRateGroup)
        configure_form_layout(rate_layout, wrap=True)
        self._singleRateEdits = {}
        for key, label in (('A', self.tr("A:")), ('beta', self.tr("beta:")),
                           ('Ta', self.tr("Ta [K]:"))):
            edit = QLineEdit()
            edit.setObjectName(
                'singleReaction' + key[0].upper() + key[1:] + 'Edit')
            self._singleRateEdits[key] = edit
            rate_layout.addRow(label, edit)
        self._singleRateEdits['A'].setPlaceholderText('e.g. 5.2e16')
        self._singleRateEdits['beta'].setPlaceholderText('e.g. 0')
        self._singleRateEdits['Ta'].setPlaceholderText('e.g. 14906')
        parent_layout.addRow(self._singleRateGroup)

    def _singleReactionUsesChemistry(self) -> bool:
        """The writer's predicate (reaction_mechanism.py
        `_consumerUsesChemistry`), asked about the UNSAVED selection."""
        from foamflow.openfoam.v13.combustion_registry import (
            CombustionRegistry, effective_combustion_model)
        model = self._combCombo.currentData()
        if model in (None, 'none', 'off', 'premixed'):
            return False
        child = self._zoneChildModelCombo.currentData()

        class _Unsaved:
            def getValue(self, _xpath):
                return child

        return CombustionRegistry.instance().uses_chemistry(
            effective_combustion_model(model, db=_Unsaved()))

    def _singleReactionRateApplies(self) -> bool:
        return (self._mechanismSourceCombo.currentData() == 'singleReaction'
                and self._singleReactionUsesChemistry())

    def _updateSingleReactionRateVisibility(self):
        if hasattr(self, '_singleRateGroup'):
            self._singleRateGroup.setVisible(self._singleReactionRateApplies())

    def _singleReactionRateAcceptable(self) -> bool:
        try:
            a, beta, ta = (float(self._singleRateEdits[k].text())
                           for k in ('A', 'beta', 'Ta'))
        except ValueError:
            return False
        return a > 0 and all(math.isfinite(v) for v in (a, beta, ta))

    def _loadSingleReactionRate(self, db, equation):
        values = {}
        for key in self._singleRateEdits:
            try:
                values[key] = db.getValue(f'{self.SINGLE_RATE_XPATH}/{key}')
            except LookupError:
                values = {}
                break
        if not values:
            # A project saved before these fields existed: offer the rate of
            # an enabled reactionList row for the same equation, which is what
            # the writer falls back to.
            wanted = (equation or '').strip()
            for r in SpeciesCombustionModelDB.getReactionList():
                if (wanted and r.get('enabled') is not False
                        and (r.get('equation') or '').strip() == wanted):
                    values = {k: str(r.get(k, ''))
                              for k in self._singleRateEdits}
                    break
        for key, edit in self._singleRateEdits.items():
            edit.setText(values.get(key, '') or '')

    def _saveSingleReactionRate(self, db):
        """FF-0129. The typed Arrhenius rate into the OK's values. The command
        rebuilds the element from it (plain xs:double leaves, which
        `CoreDB.setValue` cannot write one by one) where the rate applies."""
        rate = {key: edit.text().strip() for key, edit in self._singleRateEdits.items()}
        values = ''.join(
            edit.text().strip()
            for key, edit in self._singleRateEdits.items())
        db['singleReactionRate'] = rate if values else None




    def _tabChanged(self, index):
        if index == self.tabs.indexOf(self._diagnosticsPanel):
            self._updatePreview()
            self._updateValidation()

    def _presetCopyMixture(self):
        mixture_mid = self._mixtureCombo.currentData()
        if not mixture_mid:
            return

        species = MaterialDB.getSpecies(mixture_mid)
        default_vals = []
        for row in range(self._mixtureSpeciesTable.rowCount()):
            default_vals.append(self._mixtureSpeciesTable.item(row, 1).text())

        self._boundariesTable.blockSignals(True)
        for row in range(self._boundariesTable.rowCount()):
            for idx, val in enumerate(default_vals):
                self._boundariesTable.setItem(row, 2 + idx, QTableWidgetItem(val))
        self._boundariesTable.blockSignals(False)
        self._validateBoundariesSum()

    def _presetCopyFuel(self):
        mixture_mid = self._mixtureCombo.currentData()
        if not mixture_mid:
            return

        species = MaterialDB.getSpecies(mixture_mid)
        fuel = self._premixedFuelEdit.text().strip()
        cols = range(2, 2 + len(species))
        names = {c: self._boundariesTable.horizontalHeaderItem(c).text() for c in cols}
        fuel_col = next((c for c in cols if names[c] == fuel), None)
        if fuel_col is None:
            fuel_col = next((c for c in cols if names[c] not in ("O2", "N2")), 2)
        self._boundariesTable.blockSignals(True)
        for row in range(self._boundariesTable.rowCount()):
            for col in cols:
                self._boundariesTable.setItem(
                    row, col, QTableWidgetItem("1.0" if col == fuel_col else "0.0"))
        self._boundariesTable.blockSignals(False)
        self._validateBoundariesSum()

    def _presetCopyOxidizer(self):
        mixture_mid = self._mixtureCombo.currentData()
        if not mixture_mid:
            return

        species = MaterialDB.getSpecies(mixture_mid)
        self._boundariesTable.blockSignals(True)
        for row in range(self._boundariesTable.rowCount()):
            for col in range(2, 2 + len(species)):
                sp_name = self._boundariesTable.horizontalHeaderItem(col).text()
                if sp_name == "O2":
                    self._boundariesTable.setItem(row, col, QTableWidgetItem("0.23"))
                elif sp_name == "N2":
                    self._boundariesTable.setItem(row, col, QTableWidgetItem("0.77"))
                else:
                    self._boundariesTable.setItem(row, col, QTableWidgetItem("0.0"))
        self._boundariesTable.blockSignals(False)
        self._validateBoundariesSum()

    def _importThermoFile(self):
        from foamflow.commands import CommandError

        path, _ = QFileDialog.getOpenFileName(
            self, self.tr('Import Species Thermo File'), '',
            self.tr('All Files (*)'))
        if not path:
            return

        from pathlib import Path
        default_name = Path(path).stem or 'importedMixture'

        try:
            # The plan first, so we can report and confirm before the import.
            plan = _command('models.species_combustion.import_thermo',
                            {'path': path, 'name': default_name})
        except CommandError as e:
            QMessageBox.warning(self, self.tr("Import Failed"),
                                self.tr("Could not import thermo file:\n{0}").format(e.cause or e.message))
            return
        species, skipped = plan['species'], plan['skipped']

        names = ', '.join(species)
        if skipped:  # FA-A56-15: name the entries the file held but could not be read
            names += '\n\n' + self.tr('Not imported (could not be read): ') + ', '.join(skipped)
        reply = QMessageBox.question(
            self, self.tr("Confirm Thermo Import"),
            self.tr("Create a new mixture '{0}' with {1} species?\n\n{2}").format(default_name, len(species), names),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if reply != QMessageBox.Yes:
            return

        try:
            new_mid = _command('models.species_combustion.import_thermo',
                               {'path': path, 'name': default_name, 'create': True})['mid']
        except CommandError as e:
            QMessageBox.warning(self, self.tr("Import Failed"),
                                self.tr("Failed to create mixture from thermo file:\n{0}").format(e.cause or e.message))
            return

        # Refresh the mixture combo and select the freshly imported mixture.
        self._mixtureCombo.blockSignals(True)
        self._mixtureCombo.clear()
        for mid, name, _, _ in MaterialDB.getMaterials('mixture'):
            self._mixtureCombo.addItem(name, mid)
        self._mixtureCombo.blockSignals(False)
        idx = self._mixtureCombo.findData(new_mid)
        if idx >= 0:
            self._mixtureCombo.setCurrentIndex(idx)
        self._mixtureChanged(self._mixtureCombo.currentIndex())

        showNotice(
            self, self.tr("Import complete"),
            self.tr("Imported {0} species into mixture '{1}'.\n\n"
                    "physicalProperties will now be written from these stored species.").format(len(species), default_name))

    def _browseReactionsFile(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr('Select Reaction Mechanism File'), '',
            self.tr('All Files (*)'))
        if path:
            self._reactionsFileEdit.setText(path)

    def _browseChemkinChem(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr('Select CHEMKIN Chemistry File'), '', self.tr('All Files (*)'))
        if path:
            self._chemkinChemEdit.setText(path)

    def _browseChemkinThermo(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr('Select CHEMKIN Thermo File'), '', self.tr('All Files (*)'))
        if path:
            self._chemkinThermoEdit.setText(path)

    def _browseChemkinTransport(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr('Select CHEMKIN Transport File'), '', self.tr('All Files (*)'))
        if path:
            self._chemkinTransportEdit.setText(path)

    def _chemkinParams(self) -> dict:
        return {
            'chemFile': self._chemkinChemEdit.text().strip(),
            'thermoFile': self._chemkinThermoEdit.text().strip(),
            'transportFile': self._chemkinTransportEdit.text().strip(),
            'generatedReactionsTarget': self._chemkinReactionsTarget.text().strip() or 'reactions',
            'convertOnGenerate': self._chemkinConvertCb.isChecked(),
        }

    def _updateChemkinPreview(self):
        from foamflow.openfoam.chemkin_workflow import render_chemkin_preview_html
        if self._chemkinPreviewLabel is not None:
            self._chemkinPreviewLabel.setText(render_chemkin_preview_html(self._chemkinParams()))

    # ── Inline reaction table helpers (C4) ────────────────────────────────────
    def _addReactionRow(self, values=None):
        from PySide6.QtCore import Qt as _Qt
        row = self._reactionsTable.rowCount()
        self._reactionsTable.insertRow(row)
        # Columns: Enabled(0), Name(1), Type(2), Equation(3), A(4), beta(5), Ta(6), Phase(7),
        # Tlow(8), Thigh(9)
        name_default = f'reaction{row + 1}'
        defaults = ['irreversibleArrhenius', self._defaultReactionEquation(), '1e10', '0', '15000', '', '', '']  # FA-A34-6
        enabled = True
        if values:
            enabled = values.get('enabled', True)
            name_default = str(values.get('id') or name_default)
            defaults = [str(values.get(k) if values.get(k) is not None else d) for k, d in
                        zip(('type', 'equation', 'A', 'beta', 'Ta', 'phase', 'Tlow', 'Thigh'), defaults)]
        chk = QTableWidgetItem()
        chk.setFlags(_Qt.ItemIsUserCheckable | _Qt.ItemIsEnabled)
        chk.setCheckState(_Qt.Checked if enabled else _Qt.Unchecked)
        self._reactionsTable.setItem(row, 0, chk)
        self._reactionsTable.setItem(row, 1, QTableWidgetItem(name_default))
        for col, val in enumerate(defaults, start=2):
            self._reactionsTable.setItem(row, col, QTableWidgetItem(val))
        # FA-RD-16: the types an A/beta/Ta row can carry (makeReactions.C:66,
        # :70; multiphaseEuler phaseSurfaceArrhenius), not free text.
        typeCombo = QComboBox()
        for t in ('irreversibleArrhenius', 'reversibleArrhenius',
                  'irreversibleThirdBodyArrhenius', 'reversibleThirdBodyArrhenius',
                  'irreversiblePhaseSurfaceArrhenius'):
            typeCombo.addItem(t, t)
        self._rateStoredType = defaults[0]  # GAP-V02-31/33: a stored gated type stays selectable
        self._addRateTypes(typeCombo, (values or {}).get('rate'))  # GAP-V02-22/25/26/27
        typeCombo.setCurrentIndex(max(typeCombo.findData(defaults[0]), 0))
        self._reactionsTable.setCellWidget(row, 2, typeCombo)

    # -- GAP-V02-22/25/26/27, GAP-V10-3: rate coefficients of the selected row --
    # makeReactions.C:66-118; FallOffReactionRateI.H:59-62 (k0 kInf F
    # thirdBodyEfficiencies); Troe/SRI FallOffFunctionI.H; thirdBodyEfficienciesI.H:59-78;
    # NonEquilibriumReversibleReaction.C:55-56. The row's A/beta/Ta are the forward
    # rate (kInf for a fall-off rate); see foamflow/openfoam/v13/reaction_rates.py.
    _RATE_LABELS = {
        'k0A': 'Low-pressure limit k0: A', 'k0beta': 'k0: beta', 'k0Ta': 'k0: Ta [K]',
        'reverseA': 'Reverse rate: A', 'reverseBeta': 'Reverse rate: beta',
        'reverseTa': 'Reverse rate: Ta [K]',
        'Falpha': 'Troe alpha', 'FTsss': 'Troe T*** [K]', 'FTs': 'Troe T* [K]', 'FTss': 'Troe T** [K]',
        'Fa': 'SRI a', 'Fb': 'SRI b [K]', 'Fc': 'SRI c [K]', 'Fd': 'SRI d', 'Fe': 'SRI e',
        'defaultEfficiency': 'Default third-body efficiency (blank = 1)',
        'efficiencies': 'Third-body efficiencies (specie value, ...; others take the default)',
        # GAP-V02-21/23/24/28-33
        'LTB': 'Landau-Teller B [K^1/3]', 'LTC': 'Landau-Teller C [K^2/3]',
        'reverseLTB': 'Reverse rate: B [K^1/3]', 'reverseLTC': 'Reverse rate: C [K^2/3]',
        'Janevb': 'Janev b (9 numbers, b0 ... b8)',
        'PScoeffs': 'Power series coeffs (4 numbers)',
        'MMVmax': 'Maximum rate Vmax', 'MMKm': 'Michaelis constant Km [mol/m3]',
        'MMS': 'Substrate specie S',
        'LHreactants': 'Reactants (two species)', 'LHa': 'a (blank = 1)',
        'LHA': 'A coefficients (list)', 'LHTa': 'Ta coefficients [K] (list)',
        'LHbeta': 'beta coefficients (list; blank = zeros)',
        'LHm': 'm exponents (list; blank = source default)',
        'FLadditional': 'Additional adsorbable species (blank = none)',
        'FLs': 'Sticking coefficients s (one per reactant; blank = unlimited)',
        'FLAv': 'Av: specific surface area (number or field name)',
        'FLW': 'Molecular weights W (one per reactant)',
    }

    def _addRateTypes(self, combo, rate):
        from foamflow.openfoam.v13.reaction_rates import (
            NEW_TYPES, LIQUID_ONLY_TYPES, GAS_ONLY_TYPES)
        for t in NEW_TYPES:
            combo.addItem(t, t)
        # GAP-V02-31/33: makeReactions.C:168 registers MichaelisMenten for liquid
        # thermo only, :175 the flux-limited form for gas thermo only.
        phase = self._rateMixturePhase()
        for t, ok in (tuple((x, phase == 'liquid') for x in LIQUID_ONLY_TYPES)
                      + tuple((x, phase != 'liquid') for x in GAS_ONLY_TYPES)):
            if ok or t == str((self._rateStoredType or '')):
                combo.addItem(t, t)
        combo.setProperty('rate', dict(rate or {}))
        combo.currentIndexChanged.connect(lambda *_: self._rateFromRow())

    _rateStoredType = ''

    def _rateMixturePhase(self):
        try:
            from foamflow.base.material.material import Phase
            mid = self._mixtureCombo.currentData()
            return 'liquid' if mid and MaterialDB.getPhase(mid) == Phase.LIQUID else 'gas'
        except Exception:
            return 'gas'

    def _buildRateRows(self, layout):
        from foamflow.openfoam.v13.reaction_rates import RATE_KEYS
        box = QGroupBox(self.tr("Selected Reaction: Rate Coefficients"))
        box.setObjectName('reactionRateGroup')
        f = QFormLayout(box)
        self._rateForm = f
        self._rateEdits = {}
        self._rateHint = QLabel(self.tr("A, beta and Ta in the table are the forward rate "
                                        "(the high-pressure limit kInf for a fall-off rate); the Michaelis-Menten and "
                                        "Langmuir-Hinshelwood types do not read them."))
        self._rateHint.setWordWrap(True)
        f.addRow(self._rateHint)
        for k in RATE_KEYS:
            e = QLineEdit()
            e.setObjectName(f'reactionRate_{k}')
            f.addRow(self.tr(self._RATE_LABELS[k]), e)
            e.textEdited.connect(self._rateToRow)
            self._rateEdits[k] = e
        layout.addWidget(box)
        self._rateBox = box
        self._rateLoading = False
        self._reactionsTable.currentCellChanged.connect(lambda *_: self._rateFromRow())
        self._rateFromRow()

    def _rateCombo(self):
        row = self._reactionsTable.currentRow()
        return self._reactionsTable.cellWidget(row, 2) if row >= 0 else None

    def _rateFromRow(self):
        from foamflow.openfoam.v13.reaction_rates import needs
        combo = self._rateCombo()
        rtype = combo.currentData() if combo is not None else ''
        n = needs(str(rtype or ''))
        shown = set()
        if n['k0']:
            shown |= {'k0A', 'k0beta', 'k0Ta'}
        if n['reverse']:
            shown |= {'reverseA', 'reverseBeta', 'reverseTa'}
        shown |= {'F' + k for k in n['F']}
        shown |= set(n['extra']) | set(n['reverse_extra'])
        if n['efficiencies']:
            shown |= {'defaultEfficiency', 'efficiencies'}
        self._rateBox.setVisible(bool(shown))
        rate = (combo.property('rate') or {}) if combo is not None else {}
        self._rateLoading = True
        for k, e in self._rateEdits.items():
            self._rateForm.setRowVisible(e, k in shown)
            e.setText(str(rate.get(k, '')))
        self._rateLoading = False

    def _rateToRow(self, *_):
        if self._rateLoading:
            return
        combo = self._rateCombo()
        if combo is None:
            return
        combo.setProperty('rate', {k: e.text().strip() for k, e in self._rateEdits.items()
                                   if e.text().strip() and self._rateEdits[k].isVisibleTo(self._rateBox)})

    def _rowRate(self, r) -> dict:
        """{'rate': {...}} for a row whose type reads extra coefficients; raises ValueError
        on a bad one (the row is then dropped and counted, as a bad A/beta/Ta is)."""
        from foamflow.openfoam.v13.reaction_rates import needs, problems
        combo = self._reactionsTable.cellWidget(r, 2)
        rtype = str(combo.currentData() if combo is not None else '')
        n = needs(rtype)
        if not (n['k0'] or n['reverse'] or n['efficiencies'] or n['extra']):
            return {}
        rate = dict(combo.property('rate') or {})
        eq = self._reactionsTable.item(r, 3)
        eq = eq.text() if eq else ''
        if problems(rtype, rate, eq):
            raise ValueError(problems(rtype, rate, eq))
        return {'rate': rate}

    _SEED_EQUATION = 'CH4 + 2O2 = CO2 + 2H2O'

    def _mixtureSpecieNames(self) -> set:
        mixture = self._mixtureCombo.currentData()
        return set(MaterialDB.getSpecies(mixture).values()) if mixture else set()

    def _defaultReactionEquation(self) -> str:
        """FA-A34-6: seed the methane equation only when the mixture holds its species."""
        names = self._mixtureSpecieNames()
        if not names or self._equationSpecies(self._SEED_EQUATION) <= names:  # no mixture: no table to match
            return self._SEED_EQUATION
        return ''

    @staticmethod
    def _equationSpecies(equation: str) -> set:
        """Specie names of 'a + 2B^1.5 = C': specieCoeffs.C:39-67 reads an optional
        coefficient, then the name, cut at '^'."""
        import re
        names = set()
        for side in equation.split('='):
            for term in side.split('+'):
                toks = term.split()
                if not toks:
                    continue
                name = toks[-1].split('^', 1)[0]
                if len(toks) == 1:
                    name = re.sub(r'^\d*\.?\d+(?:[eE][-+]?\d+)?(?=[A-Za-z])', '', name)
                if name:
                    names.add(name)
        return names

    def _unknownReactionSpecies(self) -> list:
        """FA-A34-6: species of the emitted reactions that the mixture lacks;
        v13 stops on each with FatalIOError (specieCoeffs.C:69-78)."""
        src = self._mechanismSourceCombo.currentData()
        if src == 'singleReaction':
            equations = [self._singleReactionEdit.text()]
        elif src == 'reactionList':
            equations = [r['equation'] for r in self._collectReactionList() if r['enabled']]
        else:
            return []
        names = self._mixtureSpecieNames()
        if not names:  # no mixture selected: no species table to match
            return []
        used = set().union(*(self._equationSpecies(e) for e in equations)) if equations else set()
        return sorted(used - names)

    def _removeReactionRow(self):
        rows = sorted({i.row() for i in self._reactionsTable.selectedIndexes()}, reverse=True)
        for r in rows:
            self._reactionsTable.removeRow(r)

    def _loadReactionList(self, reactions):
        self._reactionsTable.setRowCount(0)
        for r in reactions:
            self._addReactionRow(r)

    def _collectReactionList(self):
        """Collect reaction rows. Rows with a non-numeric A/beta/Ta are dropped;
        the count of dropped rows is returned via self._droppedReactionRows so the
        save path can warn instead of silently emitting an incomplete mechanism."""
        from PySide6.QtCore import Qt as _Qt
        out = []
        dropped = 0
        for r in range(self._reactionsTable.rowCount()):
            def cell(c, default=''):
                item = self._reactionsTable.item(r, c)
                return item.text() if item and item.text() else default
            chk = self._reactionsTable.item(r, 0)
            try:
                out.append({
                    'id': cell(1, f'reaction{r + 1}'),
                    'enabled': bool(chk and chk.checkState() == _Qt.Checked),
                    'type': (self._reactionsTable.cellWidget(r, 2).currentData()
                             if self._reactionsTable.cellWidget(r, 2) is not None
                             else cell(2, 'irreversibleArrhenius')),  # FA-RD-16
                    'equation': cell(3),
                    'A': float(cell(4, '0')),
                    'beta': float(cell(5, '0')),
                    'Ta': float(cell(6, '0')),
                    'phase': cell(7).strip(),  # LWB-135
                    # GG-512..535: blank = not written.
                    'Tlow': float(cell(8)) if cell(8).strip() else None,
                    'Thigh': float(cell(9)) if cell(9).strip() else None,
                    **self._rowRate(r),  # GAP-V10-3 (a bad coefficient drops the row like a bad A)
                })
            except ValueError:
                dropped += 1
                continue
        self._droppedReactionRows = dropped
        return out

    def _reactionMechanismParamsForSave(self) -> dict:
        """Map the mechanism-source selector to reactionMechanism params.
        'chemkin' → mode='chemkin' with the chemkinToFoam reactions target, so
        chemistryProperties #includes the converted file (WB-129); the
        ReactionMechanism writer stays disabled (it fires only for
        singleReaction/reactionList)."""
        src = self._mechanismSourceCombo.currentData()
        if src == 'chemkin':
            # WB-129: mode 'none' made validator check 5 refuse every
            # chemistry-on case and dropped the #include.
            edit = getattr(self, '_chemkinReactionsTarget', None)
            return {'mode': 'chemkin',
                    'targetFile': (edit.text().strip() if edit else '') or 'reactions'}
        if src == 'reactionList':
            return {'mode': 'reactionList', 'targetFile': 'reactions'}
        if src == 'singleReaction':
            return {'mode': 'singleReaction', 'targetFile': 'reaction',
                    'singleReactionEquation': self._singleReactionEdit.text().strip()}
        if (src == 'externalOpenFOAM'
                and getattr(self, '_mechanismLoadedAsNone', None) == src
                and not (getattr(self, '_reactionsFileEdit', None) is not None
                         and self._reactionsFileEdit.text().strip())):
            return {'mode': 'none'}
        if src == 'externalOpenFOAM':
            # An OpenFOAM-native reactions file (e.g. reactionsGRI): the
            # ReactionMechanism writer stays disabled (it only fires for
            # singleReaction/reactionList), but mode must be non-none so
            # chemistryProperties emits the #include; the file itself is copied
            # via externalDataFiles. targetFile = the copied file's basename.
            import os
            edit = getattr(self, '_reactionsFileEdit', None)
            target = os.path.basename((edit.text().strip() if edit else '') or '') or 'reactions'
            return {'mode': 'externalOpenFOAM', 'targetFile': target}
        return {'mode': 'none'}

    def _onMechanismSourceChanged(self):
        """Enable only the widgets relevant to the selected mechanism source so
        the choice is unambiguous (the selection drives reactionMechanism/mode)."""
        src = self._mechanismSourceCombo.currentData()
        self._singleReactionEdit.setEnabled(src == 'singleReaction')
        if hasattr(self, '_reactionsGroup'):
            self._reactionsGroup.setEnabled(src == 'reactionList')
        if hasattr(self, '_chemkinGroup'):
            self._chemkinGroup.setEnabled(src == 'chemkin')
        self._updateSingleReactionRateVisibility()  # FF-0129

    def _load(self):
        workflow = SpeciesCombustionModelDB.getWorkflowType()
        mapping = {
            'off': self._offRadio,
            'nonReactingMulticomponent': self._speciesRadio,
            'reactingMulticomponent': self._reactingRadio,
            'premixedXi': self._premixedRadio,
            'zoneCombustion': self._zoneRadio
        }
        btn = mapping.get(workflow, self._offRadio)
        
        # Temporarily disconnect during load to avoid warning dialogs
        self._radioGroup.buttonToggled.disconnect(self._workflowChanged)
        btn.setChecked(True)
        self._radioGroup.buttonToggled.connect(self._workflowChanged)
        
        self._currentWorkflow = workflow

        self._mixtureCombo.blockSignals(True)
        self._mixtureCombo.clear()
        mixtures = MaterialDB.getMaterials('mixture')
        for mid, name, _, _ in mixtures:
            self._mixtureCombo.addItem(name, mid)
        self._mixtureCombo.blockSignals(False)

        params = SpeciesCombustionModelDB.getSpeciesTransportParams()
        idx = self._mixtureCombo.findData(params.get('mixtureMaterial', ''))
        if idx >= 0:
            self._mixtureCombo.setCurrentIndex(idx)
        else:
            self._mixtureCombo.setCurrentIndex(max(0, self._mixtureCombo.findData(_regionMixture(getattr(self, '_rname', '')))))

        idx = self._inputModeCombo.findData(params.get('compositionInputMode', 'massFraction'))
        if idx >= 0:
            self._inputModeCombo.setCurrentIndex(idx)
        # SP-013: normalizeFractions removed (owner-approved 2026-11-23)

        # FF-0140: the stored diffusionModel is no longer loaded into it;
        # it is a readout of the explicit model below, set by
        # `_diffusionInputsChanged` at the end of this method.
        self._mixtureDiffCb.setChecked(params.get('mixtureDiffusionCoefficients', True))
        self._thermalDiffCb.setChecked(params.get('thermalDiffusion', False))
        # FF-0141: turbulentSchmidtNumber is no longer loaded into a box.

        # Load thermophysical transport V1 fields
        transport_mode = params.get('thermophysicalTransportMode', 'openfoamDefault')
        idx = self._transportModeCombo.findData(transport_mode)
        if idx >= 0:
            self._transportModeCombo.setCurrentIndex(idx)
        self._repopulateTransportModelCombo(); transport_model = params.get('thermophysicalTransportModel', 'unityLewisEddyDiffusivity')  # FF-0087: regime first
        idx = self._transportModelCombo.findData(transport_model)
        if idx >= 0:
            self._transportModelCombo.setCurrentIndex(idx)
        self._prtEdit.setText(str(params.get('Prt', 1)).removesuffix('.0'))
        self._sctEdit.setText(str(params.get('Sct', 0.7)))
        self._transportModeChanged(self._transportModeCombo.currentIndex())

        self._mixtureChanged(self._mixtureCombo.currentIndex())
        self._diffusionInputsChanged()  # FF-0140

        db = coredb.CoreDB()
        model_val = db.getValue('/models/combustionModels/model') or 'off'
        self._setComboByData(self._combCombo, model_val)
        self._syncCombComboToWorkflow(workflow)  # FA-A02-1/2/3
        
        self._cmixEdit.setText((db.getValue('/models/combustionModels/pasr/Cmix') if db.exists('/models/combustionModels/pasr/Cmix') else '') or '')  # DF-05: absent = blank
        self._setComboByData(self._edcVersionCombo, db.getValue('/models/combustionModels/edc/version') or 'v2005')  # DF-04
        self._c1Edit.setText(db.getValue('/models/combustionModels/edc/C1') or '0.05774')
        self._c2Edit.setText(db.getValue('/models/combustionModels/edc/C2') or '0.5')
        self._loadCombustionCoeffs(db)  # MOD-027
        self._infFastCEdit.setText(db.getValue('/models/combustionModels/infinitelyFastChemistry/C') or '1.0')
        self._loadFsdCoefficients(db); self._loadSalvagedCombCoefficients()  # FF-0119; FF-0042
        self._combChanged(self._combCombo.currentIndex())

        chem = SpeciesCombustionModelDB.getChemistryParams()
        self._chemEnabledCb.setChecked(chem.get('enabled', False))
        for _combo, _val in ((self._chemSolverEdit, chem.get('solver', 'ode')),
                             (self._chemMethodEdit, chem.get('method', 'chemistryModel'))):
            if _combo.findText(_val) < 0:       # a stored value is never rewritten silently
                _combo.addItem(_val)
            _combo.setCurrentText(_val)
        self._chemInitialStepEdit.setText(str(chem.get('initialChemicalTimeStep', 1e-7)))
        _mx = chem.get('maxChemicalTimeStep')  # DF-06: absent = unlimited
        self._chemMaxStepEdit.setText('' if _mx is None else str(_mx))  # GG-134
        self._chemLogCb.setChecked(chem.get('log', False))
        self._chemCpuLoadCb.setChecked(chem.get('cpuLoad', False))
        idx = self._chemJacobianCombo.findData(chem.get('jacobian', 'fast'))
        if idx >= 0:
            self._chemJacobianCombo.setCurrentIndex(idx)
        # ODE overrides: show only when explicitly stored (blank = default).
        self._chemOdeSolverEdit.setCurrentIndex(  # FA-A18-3
            max(0, self._chemOdeSolverEdit.findData(str(chem.get('odeSolver') or ''))))
        self._chemOdeRelTolEdit.setText(str(chem.get('odeRelTol') or ''))
        self._chemOdeAbsTolEdit.setText(str(chem.get('odeAbsTol') or '')); self._chemCTauChemEdit.setText(str(chem.get('cTauChem') or '1'))  # noqa: E702
        _tdac = chem.get('tdac')  # GG-172/341
        self._chemTdacGroup.setChecked(bool(_tdac))
        if _tdac:
            self._chemTdacInitialSetEdit.setText(_tdac.get('initialSet', ''))
            self._chemTdacReductionTolEdit.setText(_tdac.get('reductionTolerance', '1e-4'))
            self._chemTdacTabulationTolEdit.setText(_tdac.get('tabulationTolerance', '3e-3'))
            _i = self._chemTdacMethodCombo.findData(_tdac.get('reductionMethod', 'DAC'))
            self._chemTdacMethodCombo.setCurrentIndex(max(_i, 0)); self._loadIsatControls(_tdac)  # noqa: E702
            for _k, _e in self._chemTdacExtra.items():
                _e.setText(str(_tdac.get(_k, '')))

        ck = SpeciesCombustionModelDB.getChemkinParams()
        self._chemkinChemEdit.setText(ck.get('chemFile', ''))
        self._chemkinThermoEdit.setText(ck.get('thermoFile', ''))
        self._chemkinTransportEdit.setText(ck.get('transportFile', ''))
        self._chemkinReactionsTarget.setText(ck.get('generatedReactionsTarget', 'reactions'))
        self._chemkinConvertCb.setChecked(ck.get('convertOnGenerate', True))
        self._updateChemkinPreview()

        self._loadReactionList(SpeciesCombustionModelDB.getReactionList())

        # Restore the reaction-mechanism source selector from the stored mode.
        # mode='none' means the mechanism comes from a file: pick CHEMKIN if
        # chemkin files are configured, otherwise the external reactions file.
        mech = SpeciesCombustionModelDB.getReactionMechanismParams()
        self._singleReactionEdit.setText(mech.get('singleReactionEquation', ''))
        self._loadSingleReactionRate(  # FF-0129
            db, mech.get('singleReactionEquation', ''))
        mode = mech.get('mode', 'none')
        if mode in ('reactionList', 'singleReaction', 'externalOpenFOAM', 'chemkin'):
            source = mode  # WB-129: chemkin is stored as itself
        elif ck.get('chemFile'):
            source = 'chemkin'
        else:
            source = 'externalOpenFOAM'
        # FA-A34-1: a stored mode none is kept by an unchanged OK; mapping it to
        # externalOpenFOAM wrote #include "reactions" with no file
        # (includeEntry.C:255-264: a missing include is fatal).
        self._mechanismLoadedAsNone = source if mode == 'none' else None
        idx = self._mechanismSourceCombo.findData(source)
        if idx >= 0:
            self._mechanismSourceCombo.setCurrentIndex(idx)
        self._onMechanismSourceChanged()

        pre = SpeciesCombustionModelDB.getPremixedXiParams()
        self._premixedFuelEdit.setText(pre.get('fuel', 'CH4'))
        self._premixedOxidizerEdit.setText(pre.get('oxidizer', 'O2'))
        self._premixedEqRatioEdit.setText(str(pre.get('equivalenceRatio', 1.0)))
        idx = self._premixedXiModel.findData(pre.get('xiModel', 'equilibrium'))
        if idx >= 0:
            self._premixedXiModel.setCurrentIndex(idx)
        idx = self._premixedSuModel.findData(pre.get('suModel', 'unstrained'))
        if idx >= 0:
            self._premixedSuModel.setCurrentIndex(idx)
        self._setComboByData(self._premixedXiEqModel, pre.get('xiEqModel', 'constant'))
        # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
        self._setComboByData(self._premixedXiProfileModel, pre.get('xiProfileModel', ''))  # T9-R2 B: blank = not chosen
        self._setComboByData(self._premixedXiGModel, pre.get('xiGModel', 'KTS'))
        self._premixedGeta.setText(str(pre.get('geta', 0.28)))
        self._premixedGin.setText(str(pre.get('gin', 1.0)))
        self._premixedXiEqCoeff.setText(str(pre.get('xiEqCoeff', 0.62)))
        self._premixedXiEqIn.setText(str(pre.get('xiEqIn', 2.5)))
        self._premixedLambdaIn.setText(str(pre.get('lambdaIn', 0.05)))
        self._setComboByData(self._premixedCorrelation, pre.get('flameSpeedCorrelation', 'constant'))
        self._premixedSigmaExt.setText(str(pre.get('sigmaExt', 100.0)))
        self._premixedRaviPetersenCoeffs.setPlainText(pre.get('raviPetersenCoeffs', ''))
        self._premixedConstantSu.setText(str(pre.get('constantSu', 0.4)))
        self._premixedXiCoeff.setText(str(pre.get('xiCoeff', 0.62)))
        self._premixedXiShapeCoeff.setText(str(pre.get('xiShapeCoeff', 1.0)))
        self._premixedUPrimeCoeff.setText(str(pre.get('uPrimeCoeff', 1.0)))
        gulders = pre.get('gulders', {})
        for k, edit in self._premixedGulders.items():
            if k in gulders:
                edit.setText(str(gulders[k]))
        # v44: mixture type / stoichiometric AFR / roles
        self._setComboByData(self._premixedMixtureType, SpeciesCombustionModelDB.getMixtureType())
        self._premixedAFR.setText(str(SpeciesCombustionModelDB.getStoichiometricAFR()))
        self._rebuildPremixedRolesTable(SpeciesCombustionModelDB.getMixtureRoles())
        self._loadIgnitionSites(SpeciesCombustionModelDB.getIgnitionSites())

        self._zoneCellZoneEdit.setText(db.getValue('/models/combustionModels/zoneCombustion/cellZone') or '')
        self._setComboByData(self._zoneChildModelCombo, db.getValue('/models/combustionModels/zoneCombustion/model') or 'PaSR')

        ext_files = SpeciesCombustionModelDB.getExternalDataFiles()
        self._reactionsFileEdit.setText(ext_files.get('reactions', {}).get('src', ''))

        def_sp = params.get('defaultSpecies', '')
        idx = self._defaultSpeciesCombo.findText(def_sp)
        if idx >= 0:
            self._defaultSpeciesCombo.setCurrentIndex(idx)
        self._defaultSpeciesCalculatedCb.setChecked(
            bool(params.get('defaultSpeciesCalculated', False)))

        self._updateTabStates(workflow)

    def _setComboByData(self, combo: QComboBox, value: str):
        idx = combo.findData(value)
        if idx < 0:
            idx = combo.findText(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _rebuildPremixedRolesTable(self, roles_values=None):
        """Rebuild the mixture-roles table for the selected mixture type.

        Rows are the roles required by the mixture category; each row's material
        combo is populated from the material database (plus a "(region material)"
        fallback entry). ``roles_values`` optionally pre-selects {role: mid}.
        """
        mt = self._premixedMixtureType.currentData() or 'homogeneous'
        roles = SpeciesCombustionModelDB.REQUIRED_ROLES.get(mt, ('reactants', 'products'))
        try:
            materials = MaterialDB.getMaterials()
        except Exception:
            materials = []
        self._premixedRolesTable.setRowCount(len(roles))
        for i, role in enumerate(roles):
            item = QTableWidgetItem(role)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self._premixedRolesTable.setItem(i, 0, item)
            combo = QComboBox()
            combo.setObjectName(f'premixedRoleMaterial_{role}')
            combo.addItem(self.tr("(region material)"), "")
            for m in materials:
                # FA-A40-6: a premixed role is a gas specie (homogeneousMixture.C:36-37); a stored
                # non-gas value stays listed so loading never rewrites it silently.
                if str(m[3]).lower() == 'gas' or (roles_values and str(roles_values.get(role)) == str(m[0])):
                    combo.addItem(str(m[1]), str(m[0]))
            if roles_values and role in roles_values:
                idx = combo.findData(str(roles_values[role]))
                if idx >= 0:
                    combo.setCurrentIndex(idx)
            self._premixedRolesTable.setCellWidget(i, 1, combo)

    def _applyPremixedPreset(self, key):
        """U1: fill the Premixed Xi controls from a named preset."""
        from foamflow.view.setup.models.premixed_xi_presets import get_preset_params
        p = get_preset_params(key)
        if not p:
            return
        if 'flameSpeedCorrelation' in p:
            self._setComboByData(self._premixedCorrelation, p['flameSpeedCorrelation'])
        if 'xiModel' in p:
            self._setComboByData(self._premixedXiModel, p['xiModel'])
        if 'suModel' in p:
            self._setComboByData(self._premixedSuModel, p['suModel'])
        if 'xiEqModel' in p:
            self._setComboByData(self._premixedXiEqModel, p['xiEqModel'])
        if 'constantSu' in p:
            self._premixedConstantSu.setText(str(p['constantSu']))
        if 'xiCoeff' in p:
            self._premixedXiCoeff.setText(str(p['xiCoeff']))
        if 'xiShapeCoeff' in p:
            self._premixedXiShapeCoeff.setText(str(p['xiShapeCoeff']))
        if 'uPrimeCoeff' in p:
            self._premixedUPrimeCoeff.setText(str(p['uPrimeCoeff']))
        for k, v in p.get('gulders', {}).items():
            if k in self._premixedGulders:
                self._premixedGulders[k].setText(str(v))

    # ── Ignition site table helpers ───────────────────────────────────────────
    def _addIgnitionRow(self, values=None):
        row = self._ignitionTable.rowCount()
        self._ignitionTable.insertRow(row)
        defaults = ['0', '0', '0', '0.005', '0', '0.001', '1.0']
        if values:
            defaults = [str(v) for v in values]
        for col, val in enumerate(defaults):
            self._ignitionTable.setItem(row, col, QTableWidgetItem(val))

    def _removeIgnitionRow(self):
        rows = sorted({i.row() for i in self._ignitionTable.selectedIndexes()}, reverse=True)
        for r in rows:
            self._ignitionTable.removeRow(r)

    def _loadIgnitionSites(self, sites):
        self._ignitionTable.setRowCount(0)
        for s in sites:
            loc = s.get('location', (0, 0, 0))
            self._addIgnitionRow([loc[0], loc[1], loc[2], s.get('diameter', 0),
                                  s.get('startTime', 0), s.get('duration', 0), s.get('strength', 0)])

    def _collectIgnitionSites(self):
        sites = []
        for r in range(self._ignitionTable.rowCount()):
            def cell(c, default='0'):
                item = self._ignitionTable.item(r, c)
                return item.text() if item and item.text() else default
            try:
                sites.append({
                    'location': (float(cell(0)), float(cell(1)), float(cell(2))),
                    'diameter': float(cell(3)),
                    'startTime': float(cell(4)),
                    'duration': float(cell(5)),
                    'strength': float(cell(6)),
                })
            except ValueError:
                continue
        return sites

    def _persistCurrentSettings(self):
        # Preview-only staging (runs inside coredb.temp_snapshot(), whose
        # transaction models.species_combustion.save_transport joins and the
        # preview rolls back): workflow, reactions file, transport, diffusivities.
        values = {'region': self._rname}
        workflow = values['workflow'] = self._getActiveWorkflowType()
        values['reactionsFile'] = self._reactionsFileEdit.text().strip()







        mixture_mid = values['mixture'] = self._mixtureCombo.currentData()
        values['transport'] = {
            'enabled': workflow != 'off',
            'mixtureMaterial': mixture_mid,
            'fieldNaming': 'Y.<species>',
            # FF-0098: defaultSpecies is derived by the command, not the display
            'defaultSpeciesCalculated': self._defaultSpeciesCalculatedCb.isChecked(),
            'compositionInputMode': self._inputModeCombo.currentData(),
            # SP-013: normalizeFractions removed (owner-approved 2026-11-23)
            'diffusionModel': self._diffusionModelCombo.currentData(),
            'mixtureDiffusionCoefficients': self._mixtureDiffCb.isChecked(),
            'thermalDiffusion': self._thermalDiffCb.isChecked(),
            # FF-0141: turbulentSchmidtNumber is not saved; the setter skips it.
            'thermophysicalTransportMode': self._transportModeCombo.currentData(),
            'thermophysicalTransportModel': self._transportModelCombo.currentData(),
            'Prt': float(self._prtEdit.text() or "1"),
            'Sct': float(self._sctEdit.text() or "0.7"),
        }
        diffusivities = values['diffusivities'] = {}

        kind = diffusivities['kind'] = self._diffusivityTableKind()  # FF-0140: the writer's table
        if kind == 'Dm':
            diffs, thermal = {}, {}
            for row in range(self._diffTable.rowCount()):
                name = self._diffTable.item(row, 0).text()
                diffs[name] = float(_t) if (_t := self._diffTable.item(row, 1).text().strip()) else None  # audit 25: empty stays empty (refused at Generate)
                thermal[name] = float(self._diffTable.item(row, 2).text() or "0.0")
            diffusivities['D'] = diffs
            diffusivities['thermal'] = thermal
        elif kind == 'D':
            diffusivities['DT'] = self._dtValues()  # FF-0140: DT under a binary-pair model
            pairs = {}
            for row in range(self._diffTable.rowCount()):
                pair_str = self._diffTable.item(row, 0).text()
                pairs[pair_str] = float(self._diffTable.item(row, 1).text() or "1.1e-5")
            diffusivities['pairs'] = pairs
        _command('models.species_combustion.save_transport', {'values': values})
    def _updatePreview(self):
        target = self._previewTargetCombo.currentData()
        self._previewText.clear()

        from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
        try:
            content = ""
            with coredb.temp_snapshot():
                self._persistCurrentSettings()
                if target == "constant/physicalProperties":
                    from foamflow.openfoam.constant.physical_properties import PhysicalProperties
                    writer = PhysicalProperties(self._rname, energy_on=True)
                    writer.build()
                    content = str(FoamFileGenerator(writer._data, header=writer._header))
                elif target == "constant/thermophysicalTransport":
                    # Check transport mode for preview
                    mode = self._transportModeCombo.currentData()
                    if mode == 'openfoamDefault':
                        content = ("# thermophysicalTransport will NOT be written.\n"
                                   "# OpenFOAM will use its built-in default\n"
                                   "# (unityLewisEddyDiffusivity).\n\n"
                                   "# To generate an explicit dictionary, change\n"
                                   "# 'Transport File Mode' to 'Write Explicit Dictionary'.")
                    else:
                        from foamflow.openfoam.constant.thermophysical_transport import ThermophysicalTransport
                        writer = ThermophysicalTransport(self._rname)
                        writer.build()
                        content = str(FoamFileGenerator(writer._data, header=writer._header))
                elif target == "constant/chemistryProperties":
                    from foamflow.openfoam.constant.chemistry_properties import ChemistryProperties
                    writer = ChemistryProperties(self._rname)
                    writer.build()
                    content = str(FoamFileGenerator(writer._data, header=writer._header))
            self._previewText.setPlainText(content)
        except Exception as e:
            self._previewText.setPlainText(f"<Preview Generation Error: {e}>")

    def _updateValidation(self):
        self._diagnosticsPanel.clearValidation()
        
        workflow = self._getActiveWorkflowType()
        if workflow == 'off':
            self._diagnosticsPanel.addValidationSuccess(
                self.tr("Success: Setup passes all validation checks (Workflow is off).")
            )
            return

        errors = []
        warnings = self._chemistryWarnings(workflow)  # RX2-016: first, as check() lists it

        mixture = self._mixtureCombo.currentData()
        if not mixture:
            errors += [] if workflow == 'premixedXi' else [self.tr("Error: Workflow is active but no mixture material is selected.")]  # premixedXi: none, as in the validator
        else:
            species = MaterialDB.getSpecies(mixture)
            if len(species) < 1:  # SP-014: v13 runs a one-specie mixture
                errors.append(self.tr("Error: Mixture contains no species. Add at least one specie to the mixture on Setup > Materials."))

        default_sp = self._defaultSpeciesCombo.currentText()
        if not default_sp and workflow != 'premixedXi':
            errors.append(self.tr("Error: No valid default balancing species selected."))

        # Thermophysical transport checks
        transport_mode = self._transportModeCombo.currentData()
        if transport_mode == 'explicit':
            model = self._transportModelCombo.currentData()
            regime_err = self._transportModelRegimeError(model)  # FF-0087: the flat
            # five-name set that stood here passed all eight broken model x regime
            if regime_err:  # pairings; the partition is now the writer's own.
                errors.append(regime_err)
            try:
                prt = float(self._prtEdit.text() or "0")
                if prt <= 0:
                    errors.append(self.tr("Error: Prt must be a positive value."))
            except ValueError:
                errors.append(self.tr("Error: Prt must be a valid number."))
            try:
                sct = float(self._sctEdit.text() or "0")
                if sct <= 0:
                    errors.append(self.tr("Error: Sct must be a positive value."))
            except ValueError:
                errors.append(self.tr("Error: Sct must be a valid number."))

        # FF-0063/FF-0140: demand pairs only where the written file reads them.
        if transport_mode == 'explicit' and self._diffusivityTableKind() == 'D':
            if self._diffTable.rowCount() < 1:
                errors.append(self.tr("Error: transport model '%s' requires binary pair diffusivities for all species pairs.") % self._transportModelCombo.currentData())

        if workflow in ('reactingMulticomponent', 'zoneCombustion'):
            reactions_path = self._reactionsFileEdit.text().strip()
            if reactions_path:
                from pathlib import Path
                if not Path(reactions_path).is_file():
                    errors.append(self.tr("Error: Reactions file not found: {0}").format(reactions_path))
            else:
                warnings.append(self.tr(
                    "Warning: No reaction mechanism file specified. "
                    "chemistryProperties will contain an empty reactions block."))

        boundary_warning = self._boundaryStatusLabel.text().strip()
        if boundary_warning:
            for line in boundary_warning.split('\n'):
                if line:
                    warnings.append(line)

        for err in errors:
            self._diagnosticsPanel.addValidationError(err)
        for warn in warnings:
            self._diagnosticsPanel.addValidationWarning(warn)

        if not errors and not warnings:
            self._diagnosticsPanel.addValidationSuccess(
                self.tr("Success: Setup passes all validation checks.")
            )

    def accept(self):
        workflow = self._getActiveWorkflowType()
        mixture_mid = self._mixtureCombo.currentData()

        # RaviPetersen is a tabulated fit with no defaults to fall back on. The
        # writer emits whatever is here verbatim, so an empty block would reach
        # the solver as "keyword pPoints is undefined" mid-run. Refuse now,
        # while the user is still in front of the field.
        if (workflow == 'premixedXi'
                and self._premixedCorrelation.currentData() == 'RaviPetersen'
                and not self._premixedRaviPetersenCoeffs.toPlainText().strip()):
            QMessageBox.warning(
                self, self.tr('Premixed Xi Combustion'),
                self.tr('The Ravi-Petersen flame speed correlation needs its '
                        'coefficient table (TRef, pPoints, EqRPoints, alpha, '
                        'beta). Enter it, or choose another correlation.'))
            return

        # Three of the four premixed mixture types need
        # `stoichiometricAirFuelMassRatio`, and this field's default is the
        # one value that makes the writer omit it (`if afr:` in
        # thermophysical_properties.py). The generated dictionary is
        # well-formed without the keyword -- only v13 refuses it, at
        # thermophysical construction -- so refuse the save here instead of
        # letting the case die on the solver. Do not make the writer emit a
        # zero: v13 would then start and burn nothing.
        if workflow == 'premixedXi':
            mixtureType = (self._premixedMixtureType.currentData()
                           or 'homogeneous')
            try:
                afr = float(self._premixedAFR.text() or '0')
            except ValueError:
                afr = 0.0
            if mixtureType != 'homogeneous' and afr <= 0:
                QMessageBox.warning(
                    self, self.tr('Premixed Xi Combustion'),
                    self.tr('The {0} mixture needs a positive '
                            'Stoichiometric AFR. v13 reads '
                            'stoichiometricAirFuelMassRatio for every '
                            'mixture that is not homogeneous, and the case '
                            'aborts at thermophysical construction without '
                            'it. Enter the ratio, or choose the '
                            'homogeneous mixture type.').format(mixtureType))
                return

        # FA-A02-3: v13 zoneCombustion.C:139 reads a non-empty zones list.
        if workflow == 'zoneCombustion' and not self._zoneCellZoneEdit.text().strip():
            QMessageBox.warning(
                self, self.tr('Zone Combustion'),
                self.tr('Zone combustion needs a target cell zone. Enter it, '
                        'or choose the Reacting workflow.'))
            return

        reacting = workflow in ('reactingMulticomponent', 'zoneCombustion')
        # FF-0119. The FSD writer emits every one of these; refuse text it
        # could not emit as a number rather than let it fall to a default.
        if reacting and self._combCombo.currentData() == 'fsd':
            bad = self._fsdCoefficientsError()
            if bad:
                QMessageBox.warning(
                    self, self.tr('FSD Coefficients'),
                    self.tr('The FSD coefficient {0} must be a number '
                            '(the fuel must be named). v13 reads every '
                            'FSDCoeffs keyword with no default.').format(bad))
                return

        # FF-0129. A chemistry model constructs this reaction with an Arrhenius
        # rate (A, beta, Ta); a zero or missing A gives a case that runs and
        # never reacts, so refuse it here.
        if reacting and self._singleReactionRateApplies():
            if not self._singleReactionRateAcceptable():
                QMessageBox.warning(
                    self, self.tr('Single-Reaction Arrhenius Rate'),
                    self.tr('The selected combustion model integrates '
                            'chemistry, so the single reaction needs an '
                            'Arrhenius rate: a positive A and numeric beta '
                            'and Ta. Enter them, or choose a single-step '
                            'model or the inline reaction list.'))
                return

        # FA-A73-12. v13 planarXiCorr cannot be built (area_ is default-constructed, planarXiCorr.C:46 looks up the
        # name NaN), so a planar XiCorr is refused rather than written.
        if (self._xiIgnitionEditor.enable.isChecked()
                and self._xiIgnitionEditor.controls['xiCorr/type'].currentData() == 'planar'):
            QMessageBox.warning(
                self, self.tr('XiCorr Type'),
                self.tr('The planar XiCorr cannot be built by OpenFOAM 13. Choose spherical or cylindrical.'))
            return

        # FA-A34-6. specieCoeffs.C:69-78 stops on a reaction specie the mixture lacks.
        if reacting and (unknown := self._unknownReactionSpecies()):
            QMessageBox.warning(
                self, self.tr('Reaction Species'),
                self.tr('These reaction species are not in the mixture: %s. '
                        'Add them to the mixture or correct the reactions.') % ', '.join(unknown))
            return

        if self._cTauChemRefused(): return  # noqa: E701  GW.7 PF-36. AUD-036: DAC.C:177-197 looks fuelSpecies up with no default when automaticSIS is on.
        if self._chemTdacGroup.isChecked():
            from foamflow.openfoam.constant.chemistry_properties import tdacRefusal
            from foamflow.openfoam.constant.specie_extras import speciesWithoutElements  # FA-RL6-1
            if refusal := tdacRefusal({
                    'reductionMethod': (self._chemTdacMethodCombo.currentData()
                                        if self._chemTdacMethodCombo.currentData() != 'DAC' else ''),
                    **self._isatValues(), **{_k: _e.text().strip() for _k, _e in self._chemTdacExtra.items()}},
                    missing_elements=speciesWithoutElements(coredb.CoreDB())):
                QMessageBox.warning(self, self.tr('Chemistry Tabulation (ISAT)' if refusal.startswith('ISAT') else 'Chemistry Reduction (DAC)'), self.tr(refusal))
                return

        try:
            with _commandValues('models.species_combustion.save') as db:
                db['region'] = self._rname
                db['workflow'] = workflow
                db['mixture'] = mixture_mid
                # The command writes the workflow, then the speciesModels
                # switch it implies (on unless the workflow is 'off').
                # Every part below is one key of the command's `values`.

                db['transport'] = {
                    'enabled': workflow != 'off',
                    'mixtureMaterial': mixture_mid,
                    'fieldNaming': 'Y.<species>',
                    # FF-0098: defaultSpecies is derived by the command, not the display
                    'defaultSpeciesCalculated': self._defaultSpeciesCalculatedCb.isChecked(),
                    'compositionInputMode': self._inputModeCombo.currentData(),
                    # SP-013: normalizeFractions removed (owner-approved 2026-11-23)
                    'diffusionModel': self._diffusionModelCombo.currentData(),
                    'mixtureDiffusionCoefficients': self._mixtureDiffCb.isChecked(),
                    'thermalDiffusion': self._thermalDiffCb.isChecked(),
                    # FF-0141: turbulentSchmidtNumber is not saved (see above).
                    'thermophysicalTransportMode': self._transportModeCombo.currentData(),
                    'thermophysicalTransportModel': self._transportModelCombo.currentData(),
                    'Prt': float(self._prtEdit.text() or "1"),
                    'Sct': float(self._sctEdit.text() or "0.7"),
                }

                diffusivities = db['diffusivities'] = {}
                kind = diffusivities['kind'] = self._diffusivityTableKind()  # FF-0140
                if kind == 'Dm':
                    diffs, thermal = {}, {}
                    for row in range(self._diffTable.rowCount()):
                        name = self._diffTable.item(row, 0).text()
                        diffs[name] = float(_t) if (_t := self._diffTable.item(row, 1).text().strip()) else None  # audit 25: empty stays empty (refused at Generate)
                        thermal[name] = float(self._diffTable.item(row, 2).text() or "0.0")
                    diffusivities['D'] = diffs
                    diffusivities['thermal'] = thermal
                elif kind == 'D':
                    diffusivities['DT'] = self._dtValues()  # FF-0140: DT, binary pairs
                    pairs = {}
                    for row in range(self._diffTable.rowCount()):
                        pair_str = self._diffTable.item(row, 0).text()
                        pairs[pair_str] = float(self._diffTable.item(row, 1).text() or "1.1e-5")
                    diffusivities['pairs'] = pairs

                species = MaterialDB.getSpecies(mixture_mid)
                species_mids = list(species.keys())
                boundaries = db['boundaries'] = {}
                for row in range(self._boundariesTable.rowCount()):
                    bcid = self._boundariesTable.item(row, 0).data(Qt.UserRole)
                    cells = boundaries[str(bcid)] = {}  # FF-0004: the command creates what is missing
                    col = 2
                    for smid in species_mids:
                        cells[str(smid)] = self._boundariesTable.item(row, col).text()
                        col += 1
                self._ensureSpecieComposition(db, f'/regions/region[name="{self._rname}"]/initialization/initialValues', mixture_mid, species_mids)  # FF-0004
                for row in range(self._mixtureSpeciesTable.rowCount()):
                    sname = self._mixtureSpeciesTable.item(row, 0).text()
                    smid = [k for k, v in species.items() if v == sname][0]
                    db['initial'][str(smid)] = self._mixtureSpeciesTable.item(row, 1).text()

                comb_val = self._combCombo.currentData()
                db['combustion'] = {
                    'model': comb_val,
                    'Cmix': self._cmixEdit.text(),
                    'edcVersion': self._edcVersionCombo.currentText(),
                    'C1': self._c1Edit.text(),
                    'C2': self._c2Edit.text(),
                    'coefficients': self._combustionCoeffValues(),  # MOD-027
                    'infinitelyFastChemistryC': self._infFastCEdit.text(),
                    # FF-0038: the command resets the model when the workflow
                    # owns none (off, nonReactingMulticomponent).
                    # FF-0119. Written when FSD is the selected model and every
                    # coefficient reads as a number.
                    'fsd': self._fsdValues() if comb_val == 'fsd' else None,
                    'salvaged': self._salvagedCombValues(),  # FF-0042
                }

                chem_params = {
                    'enabled': self._chemEnabledCb.isChecked(),
                    'solver': self._chemSolverEdit.currentText(),
                    'method': self._chemMethodEdit.currentText(),
                    'initialChemicalTimeStep': float(self._chemInitialStepEdit.text() or "1e-7"),
                    'maxChemicalTimeStep': float(self._chemMaxStepEdit.text())  # GG-134: blank = None
                    if self._chemMaxStepEdit.text().strip() else None,
                    'log': self._chemLogCb.isChecked(),
                    'cpuLoad': self._chemCpuLoadCb.isChecked(),
                    'jacobian': self._chemJacobianCombo.currentData()
                }
                # ODE integrator overrides. Blank keeps the OpenFOAM defaults
                # and removes a stored value (FA-A18-3).
                chem_params['odeSolver'] = self._chemOdeSolverEdit.currentData() or ''
                for key, edit in (('odeRelTol', self._chemOdeRelTolEdit),
                                  ('odeAbsTol', self._chemOdeAbsTolEdit)):
                    chem_params[key] = edit.text().strip()
                chem_params.update(self._cTauChemValues())  # GG-172/341: unticked = no reduction/tabulation blocks.
                chem_params['tdac'] = {
                    'initialSet': self._chemTdacInitialSetEdit.text().strip(),
                    'reductionTolerance': self._chemTdacReductionTolEdit.text().strip(),
                    'tabulationTolerance': self._chemTdacTabulationTolEdit.text().strip(),
                    'reductionMethod': (self._chemTdacMethodCombo.currentData()
                                        if self._chemTdacMethodCombo.currentData() != 'DAC' else ''),
                    **self._isatValues(), **{_k: _e.text().strip() for _k, _e in self._chemTdacExtra.items()},
                } if self._chemTdacGroup.isChecked() else None
                db['chemistry'] = chem_params
                db['chemkin'] = self._chemkinParams()
                db['reactionList'] = self._collectReactionList()

                # Drive reactionMechanism/mode from the source selector. Without
                # this the writer stays at mode='none' and the ReactionMechanism
                # writer is never registered, so authored reactions never reach
                # the case (the core bug this fixes).
                db['reactionMechanism'] = (
                    self._reactionMechanismParamsForSave())
                # FF-0129. The command writes the rate only where a chemistry
                # model reads it and the refusal above has accepted it.

                self._saveSingleReactionRate(db)

                def _f(edit, default):
                    try:
                        return float(edit.text())
                    except (ValueError, TypeError):
                        return default

                pre_params = {
                    'enabled': workflow == 'premixedXi',
                    # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
                    'fuel': self._premixedFuelEdit.text(),
                    'oxidizer': self._premixedOxidizerEdit.text(),
                    'equivalenceRatio': float(self._premixedEqRatioEdit.text() or "1.0"),
                    'xiModel': self._premixedXiModel.currentData(),
                    'suModel': self._premixedSuModel.currentData(),
                    'xiEqModel': self._premixedXiEqModel.currentData(),
                    'flameSpeedCorrelation': self._premixedCorrelation.currentData(),
                    'sigmaExt': _f(self._premixedSigmaExt, 100.0),
                    'xiProfileModel': self._premixedXiProfileModel.currentData(),  # GG-213
                    'xiGModel': self._premixedXiGModel.currentData(),  # MOD-028
                    'geta': _f(self._premixedGeta, 0.28),
                    'gin': _f(self._premixedGin, 1.0),
                    'xiEqCoeff': _f(self._premixedXiEqCoeff, 0.62),
                    'xiEqIn': _f(self._premixedXiEqIn, 2.5),
                    'lambdaIn': _f(self._premixedLambdaIn, 0.05),
                    'raviPetersenCoeffs': self._premixedRaviPetersenCoeffs.toPlainText().strip(),
                    'constantSu': _f(self._premixedConstantSu, 0.4),
                    'xiCoeff': _f(self._premixedXiCoeff, 0.62),
                    'xiShapeCoeff': _f(self._premixedXiShapeCoeff, 1.0),
                    'uPrimeCoeff': _f(self._premixedUPrimeCoeff, 1.0),
                    'gulders': {k: _f(e, 0.0) for k, e in self._premixedGulders.items()},
                }
                db['premixed'] = pre_params
                db['ignitionSites'] = self._collectIgnitionSites()

                # v44: category-based mixture composition
                _put('mixtureType',
                    self._premixedMixtureType.currentData() or 'homogeneous', db)
                try:
                    db['stoichiometricAFR'] = float(self._premixedAFR.text() or "0")
                except ValueError:
                    db['stoichiometricAFR'] = None
                roles_map = {}
                for i in range(self._premixedRolesTable.rowCount()):
                    role_item = self._premixedRolesTable.item(i, 0)
                    combo = self._premixedRolesTable.cellWidget(i, 1)
                    if role_item is not None and combo is not None and combo.currentData():
                        roles_map[role_item.text()] = combo.currentData()
                db['mixtureRoles'] = roles_map

                db['zone'] = {'cellZone': self._zoneCellZoneEdit.text(),
                              'model': self._zoneChildModelCombo.currentText()}

                # Solver-family predicates are recomputed by the command after
                # the workflow selections above are written into its transaction.
                db['fvmodels'] = {
                    editor.model_key: editor_values(editor)
                    for editor in (self._xiIgnitionEditor, self._zeroDReactorEditor,
                                   self._zeroDMassSourceEditor)}  # GAP-V04-14

                db['reactionsFile'] = self._reactionsFileEdit.text().strip()

                # P1-09; bucket-0 integration: no primary -> no assignment
                db['assignRegion'] = bool(mixture_mid and _regionAssignmentWanted(self, mixture_mid))

            # Warn (don't block) if inline reaction rows had non-numeric
            # A/beta/Ta and were dropped from the saved mechanism.
            dropped = getattr(self, '_droppedReactionRows', 0)
            if dropped and self._mechanismSourceCombo.currentData() == 'reactionList':
                QMessageBox.warning(
                    self, self.tr("Reactions Skipped"),
                    self.tr("{0} reaction row(s) had non-numeric A/beta/Ta "
                            "and were not saved. Check those cells.").format(dropped))
            from foamflow.commands.models.species_combustion import chemistry_warning  # RX2-016: the operation's rule
            if chem_warning := chemistry_warning(db, coredb.CoreDB()):
                QMessageBox.warning(self, self.tr("Chemistry"), self.tr(chem_warning))

            super().accept()
        except Exception as e:
            from foamflow.commands import CommandError
            if isinstance(e, CommandError):  # a refusal names its reason; a store failure its cause
                e = e.cause or e.message
            QMessageBox.warning(self, self.tr("Save Error"), self.tr("Failed to persist species & combustion settings: {0}").format(e))

    # MOD-027. EDC.C:72-75 and laminar.C:60-70 lookupOrDefault coefficients.
    # Blank = leaf absent = v13 default applies (nothing is written).
    _COMB_COEFFS = (
        ('edc', 'Cgamma', 'edcCgammaEdit', 'EDC Cgamma:', '2.1377'),
        ('edc', 'Ctau', 'edcCtauEdit', 'EDC Ctau:', '0.4083'),
        ('edc', 'exp1', 'edcExp1Edit', 'EDC exp1:', ''),
        ('edc', 'exp2', 'edcExp2Edit', 'EDC exp2:', ''),
        ('edc', 'outerCorrect', 'edcOuterCorrectCombo', 'EDC outerCorrect:', 'bool'),
        ('laminar', 'integrateReactionRate', 'laminarIntegrateCombo',
         'Laminar integrateReactionRate:', 'bool'),
        ('laminar', 'maxIntegrationTime', 'laminarMaxIntegrationTimeEdit',
         'Laminar maxIntegrationTime:', ''),
        ('laminar', 'outerCorrect', 'laminarOuterCorrectCombo',
         'Laminar outerCorrect:', 'bool'),
    )

    def _buildCombustionCoeffRows(self, comb_layout):
        self._combCoeffWidgets = {}
        for model, tag, oname, label, hint in self._COMB_COEFFS:
            if hint == 'bool':
                w = QComboBox()
                w.addItem(self.tr('(default)'), '')
                w.addItem('true', 'true')
                w.addItem('false', 'false')
            else:
                w = QLineEdit()
                w.setPlaceholderText(hint)
            w.setObjectName(oname)
            self._combCoeffWidgets[(model, tag)] = w
            comb_layout.addRow(self.tr(label), w)

    def _combCoeffVisibility(self, model):
        for (m, _t), w in self._combCoeffWidgets.items():
            w.setVisible(model == m or (m == 'laminar' and model == 'pasr'))   # FA-A02-5: PaSR derives from laminar

    def _loadCombustionCoeffs(self, db):
        for (m, t), w in self._combCoeffWidgets.items():
            try:
                v = db.getValue(f'/models/combustionModels/{m}/{t}') or ''
            except Exception:
                v = ''
            if isinstance(w, QComboBox):
                w.setCurrentIndex(max(0, w.findData(v)))
            else:
                w.setText(v)

    def _combustionCoeffValues(self):
        """MOD-027. {'edc/Cgamma': text, ...} for the OK; blank = leaf absent
        (the command removes a stored one, and v13's default applies)."""
        return {f'{m}/{t}': (w.currentData() if isinstance(w, QComboBox) else w.text().strip()) or ''
                for (m, t), w in self._combCoeffWidgets.items()}

    # FF-0038 (`_clearUnownedCombustionModel`) moved to the command
    # (foamflow/commands/models/species_combustion.py `_write_combustion`):
    # only the workflows that show the combustion group own a model, and for
    # `off` and `nonReactingMulticomponent` the stored model is reset to the
    # factory default `off` (emitted as `combustionModel none;`).

    # S1-2: blank lines held so that every line the register cites below keeps its
    # number (the OK moved its writes to models.species_combustion.save).



















    # ------------------------------------------------------------------
    # FF-0063 / FF-0140. Appended after the last line the register cites so
    # that no cited line moves; `_setupUi`, `_connectSignals`,
    # `_transportModeChanged`, `_load` and both persist blocks call in here.
    # ------------------------------------------------------------------

    def _buildDiffusionReadouts(self, diff_layout):
        """Add the rows the diffusion group gained with FF-0063 and FF-0140."""
        # FF-0140. Derived from "Explicit Model:" above, not set beside it.
        # These two combos used to be independent controls over one quantity:
        # this one decided which table the DIALOG asked the user to fill, that
        # one decided which table the WRITER emitted, and nothing made them
        # agree. It is kept, disabled, as the readout of the family the chosen
        # model belongs to -- the leaf behind it is still read by the writer's
        # non-explicit branch, so deleting it would have moved the defect
        # rather than removed it.
        self._diffusionModelCombo.setEnabled(False)
        self._diffusionModelCombo.setToolTip(self.tr(
            "Derived from the Explicit Model above. FickianFourier and "
            "FickianEddyDiffusivity read a per-species table; "
            "MaxwellStefanFourier reads binary pairs; "
            "nonUnityLewisEddyDiffusivity reads neither."))

        # FF-0140. v13 emits DT for BOTH families when Soret is on, but the
        # only place the GUI had to type it was column 3 of the per-species
        # table -- so under a binary-pair model the writer emitted a DT block
        # the dialog gave no way to fill. This is that way.
        self._dtTable = QTableWidget()
        self._dtTable.setObjectName('dtTable')
        diff_layout.addRow(self._dtTable)

        # FF-0140. `unityLewisEddyDiffusivity` reads no diffusivities at all.
        # The dialog offered a full table for it anyway, which is FF-0063's
        # shape one level down: input with no route to the case.
        self._diffTableNote = QLabel()
        self._diffTableNote.setObjectName('diffTableNote')
        self._diffTableNote.setWordWrap(True)
        diff_layout.addRow(self._diffTableNote)

        # FF-0063. Everything in this group reaches a case through exactly one
        # file, constant/thermophysicalTransport, and that file is written only
        # when Transport File Mode is "Write Explicit Dictionary". Under the
        # default mode the model, both checkboxes and every diffusivity typed
        # into the table were accepted, stored, reloaded on reopen -- and
        # discarded at generate without a word.
        self._diffModeNote = QLabel()
        self._diffModeNote.setObjectName('diffModeNote')
        self._diffModeNote.setWordWrap(True)
        diff_layout.addRow(self._diffModeNote)

    def _connectDiffusionInputs(self):
        """FF-0140. The table follows the model the writer reads, not a
        second combo. The Soret box is connected with `keep_soret` so that
        `_load` ticking it before the stored model is selected does not clear
        it against the constructor's default model."""
        self._transportModelCombo.currentIndexChanged.connect(
            self._diffusionInputsChanged)
        self._mixtureDiffCb.toggled.connect(self._diffusionInputsChanged)
        self._thermalDiffCb.toggled.connect(
            lambda _=None: self._diffusionInputsChanged(keep_soret=True))

    def _applyDiffusionModeGate(self, is_explicit):
        """FF-0063. The diffusion group rides on the transport-mode signal.

        It has no other way out of the GUI. Disabling the QGroupBox takes its
        labels, its checkboxes and the diffusivity tables with it, which is
        why the group and not each widget is what is gated.
        """
        self._diffGroup.setEnabled(is_explicit)
        if is_explicit:
            self._diffModeNote.setText('')
            self._diffModeNote.setVisible(False)
            return
        self._diffModeNote.setVisible(True)
        if self._getActiveWorkflowType() == 'premixedXi':
            # FF-0079: XiFluid never writes the file in any mode.
            self._diffModeNote.setText(self.tr(
                'Not used by this workflow. XiFluid does not write '
                'constant/thermophysicalTransport at all, so no diffusion '
                'model or diffusivity here would reach the run.'))
        else:
            self._diffModeNote.setText(self.tr(
                'Not used in "Use OpenFOAM Default" mode. These values are '
                'written only to constant/thermophysicalTransport, which '
                'this mode deliberately omits so OpenFOAM falls back to '
                'unityLewisEddyDiffusivity. Switch Transport File Mode to '
                '"Write Explicit Dictionary" to make them reach the run.'))

    def _diffusivityTableKind(self) -> str:
        """Which table the case will be given, as the writer decides it.

        FF-0140. One function, shared with `pre_launch_lint`'s validator and
        written against `ThermophysicalTransport.build`'s explicit branch, so
        that the table the dialog asks the user to fill and the table the
        generator emits cannot be two different tables.
        """
        model = self._transportModelCombo.currentData()
        return SpeciesCombustionModelDB.diffusivityTableKind({
            'thermophysicalTransportModel': model,
            'mixtureDiffusionCoefficients': self._mixtureDiffCb.isChecked(),
        })

    def _diffusionInputsChanged(self, *_, keep_soret=False):
        """Rebuild the diffusivity inputs from the model the WRITER reads.

        FF-0140. This was `_diffusionModelChanged`, driven by a second model
        combo that the explicit branch of `constant/thermophysicalTransport`
        assigned and never read. With Explicit Model = MaxwellStefanFourier
        and Diffusion Model left at its FickianFourier default, the dialog
        built the per-species Dm table, the user filled it, no validator
        objected -- and the case received an empty binary-pair `D` and no
        `Dm` at all.
        """
        from foamflow.coredb.species_combustion_model_db import (
            MIXTURE_AVERAGED_TRANSPORT_MODELS)
        model = self._transportModelCombo.currentData()
        kind = self._diffusivityTableKind()

        # The two-valued family is derived, never set. Keeping the combo in
        # step here is what makes `'diffusionModel': ...currentData()` in the
        # two params bags a projection rather than a second opinion.
        idx = self._diffusionModelCombo.findData(
            SpeciesCombustionModelDB.diffusionModelFor(model))
        if idx >= 0:
            self._diffusionModelCombo.setCurrentIndex(idx)

        # `mixtureDiffusionCoefficients` is a keyword of the Fickian block
        # only; the other models emit no such line whatever the box says, so
        # the box is hidden for them -- and NOT cleared, or every open (whose
        # default model is unityLewisEddyDiffusivity) would lose the setting.
        mixture_averaged = model in MIXTURE_AVERAGED_TRANSPORT_MODELS
        self._mixtureDiffCb.setVisible(mixture_averaged)

        # Soret is the one that does need clearing. DT is emitted by BOTH
        # families, and the save reads `isChecked()` whether the box is
        # visible or not, so a tick left behind a hidden control would go on
        # writing DT into cases with nowhere to type it.
        soret_possible = kind != 'none'
        self._thermalDiffCb.setVisible(soret_possible)
        if (not soret_possible and not keep_soret
                and self._thermalDiffCb.isChecked()):
            self._thermalDiffCb.blockSignals(True)
            self._thermalDiffCb.setChecked(False)
            self._thermalDiffCb.blockSignals(False)
        soret = self._thermalDiffCb.isChecked()

        self._diffTable.setVisible(kind != 'none')
        self._dtTable.setVisible(kind == 'D' and soret)
        self._diffTableNote.setVisible(kind == 'none')
        if kind == 'none':
            self._diffTableNote.setText(self.tr(
                'This transport model reads no diffusivity table. '
                'The explicit dictionary will carry the model name alone '
                '(with Prt and Sct when the flow is turbulent), so there is '
                'nothing to enter here. Choose a Fickian or Maxwell-Stefan '
                'model above to give species diffusivities.'))

        self._fillDiffusivityTable(kind)

        self._dtTable.blockSignals(True)
        self._dtTable.setRowCount(0)
        self._dtTable.setColumnCount(0)
        mixture_mid = self._mixtureCombo.currentData()
        if kind == 'D' and soret and mixture_mid:
            self._dtTable.setColumnCount(2)
            self._dtTable.setHorizontalHeaderLabels(
                [self.tr("Species"), self.tr("Thermal Diffusivity (DT)")])
            header = self._dtTable.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.Stretch)
            thermal = SpeciesCombustionModelDB.getThermalDiffusivities()
            names = MaterialDB.getSpecies(mixture_mid).values()
            for row, name in enumerate(names):
                self._dtTable.insertRow(row)
                self._dtTable.setItem(row, 0, QTableWidgetItem(name))
                value = str(thermal.get(name, 0.0))
                self._dtTable.setItem(row, 1, QTableWidgetItem(value))
        self._dtTable.blockSignals(False)

    def _dtValues(self):
        """FF-0140. The DT a binary-pair model emits under Soret, or None when
        thermal diffusion is off (nothing is written)."""
        if not self._thermalDiffCb.isChecked():
            return None
        thermal = {}
        for row in range(self._dtTable.rowCount()):
            name = self._dtTable.item(row, 0).text()
            thermal[name] = float(self._dtTable.item(row, 1).text() or "0.0")
        return thermal

    # -- b25-salvage: the e9044cce re-landing -------------------------------
    # FF-0004, FF-0042, FF-0087 and FF-0098 were fixed on the unmerged salvage
    # commit e9044cce and never reached this branch. They are appended here,
    # below every line the register cites, and reached from their original
    # sites by same-line calls, so that no cited line number moves.

    def _showBalancingSpecieReadout(self):
        """FF-0098. Shows the answer, does not set it.

        Which specie is obtained by subtraction is `mixture/primarySpecie`,
        the same leaf that becomes `defaultSpecie` in
        constant/physicalProperties; two writable controls for one quantity is
        how the keyword and the boundary conditions came to disagree. The
        checkbox beside it is still a real choice -- it says whether that
        specie's field is written `calculated`.
        """
        self._defaultSpeciesCombo.setEnabled(False)
        self._defaultSpeciesCombo.setToolTip(self.tr(
            "The balancing species is the one OpenFOAM obtains by subtraction "
            "(its `defaultSpecie`). It is the mixture's primary species, set in "
            "Materials > the mixture material, and is shown here so the two "
            "cannot disagree."))

    def _selectPrimarySpecie(self, mixture_mid):
        """FF-0098. Select the mixture's primary specie, which is what
        `defaultSpecie` will name. By mid rather than by text, so a renamed
        specie still lands on the right row."""
        try:
            primary = MaterialDB.getPrimarySpecie(mixture_mid)
            idx = self._defaultSpeciesCombo.findData(primary)
            if idx >= 0:
                self._defaultSpeciesCombo.setCurrentIndex(idx)
        except (LookupError, ValueError, TypeError, AttributeError):
            pass

    def _thermophysicalRegime(self) -> str:
        """Which of v13's three transport tables this case will consult.

        FF-0087. Read through the shared mapping rather than restated here,
        so the page cannot offer a model the writer will refuse.
        """
        from foamflow.coredb.species_combustion_model_db import (
            thermophysicalSimulationType)
        from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
        return thermophysicalSimulationType(TurbulenceModelsDB.getModel())

    def _repopulateTransportModelCombo(self):
        """Rebuild the Explicit Model list for the current regime.

        FF-0087. Every multicomponent model is listed, and the ones the
        current regime does not register are DISABLED rather than removed.
        Removing them would make a stored out-of-regime choice vanish and be
        replaced in silence by whatever sat at index 0 -- which is how the
        defect stayed invisible. Left in place and greyed, the stale choice is
        still what the combo shows, `_updateValidation` names it, and the
        writer refuses it.
        """
        from foamflow.coredb.species_combustion_model_db import (
            MULTICOMPONENT_TRANSPORT_MODELS, ALL_MULTICOMPONENT_TRANSPORT_MODELS)
        try:
            regime = self._thermophysicalRegime()
        except Exception:
            # No project open yet (the combo is built in the constructor).
            # Offer the turbulent table, whose first item is the stored
            # default, and let the first `_load` correct it.
            regime = 'RAS'
        offered = MULTICOMPONENT_TRANSPORT_MODELS[regime]

        keep = self._transportModelCombo.currentData()
        self._transportModelCombo.blockSignals(True)
        self._transportModelCombo.clear()
        for name in ALL_MULTICOMPONENT_TRANSPORT_MODELS:
            if name in offered:
                self._transportModelCombo.addItem(name, name)
            else:
                self._transportModelCombo.addItem(
                    self.tr("%s (not registered for %s)") % (name, regime),
                    name)
                # Qt.UserRole - 1 is the item's flags; clearing them leaves
                # the entry visible and unselectable.
                self._transportModelCombo.setItemData(
                    self._transportModelCombo.count() - 1, 0, Qt.UserRole - 1)
        if keep is not None:
            idx = self._transportModelCombo.findData(keep)
            if idx >= 0:
                self._transportModelCombo.setCurrentIndex(idx)
        self._transportModelCombo.blockSignals(False)
        self._transportModelCombo.setToolTip(self.tr(
            "The OpenFOAM thermophysical transport model to write in the "
            "explicit dictionary. v13 holds a separate table per simulation "
            "type; this case is '%s', and the models it does not register are "
            "shown greyed.") % regime)

    def _transportModelRegimeError(self, model):
        """FF-0087. The explicit model must be registered for the regime the
        turbulence model selects; v13 resolves the name in that table only,
        and a miss stops the run. Returns the error text, or None."""
        from foamflow.coredb.species_combustion_model_db import (
            MULTICOMPONENT_TRANSPORT_MODELS)
        regime = self._thermophysicalRegime()
        valid_models = MULTICOMPONENT_TRANSPORT_MODELS[regime]
        if model in valid_models:
            return None
        return self.tr(
            "Error: transport model '%s' is not registered for "
            "simulationType '%s'. OpenFOAM v13 resolves the model name "
            "in the table for the current turbulence setting only, and "
            "a miss stops the run. Choose one of: %s.") % (
                model, regime, ', '.join(valid_models))

    def _ensureSpecieComposition(self, values, xpath, mixture_mid, species_mids):
        """FF-0004. The boundary and initial-value tables read these addresses
        under `except LookupError: val = "0.0"`; the command creates what is
        missing before it writes, so an absent element no longer takes the
        save down. Here the OK's initial-value table is opened."""
        values['initial'] = values.get('initial') or {}

    def _buildSalvagedCombustionControls(self, comb_layout, cc_scroll_layout):
        """FF-0042. The controls behind the leaves singleStepCombustion reads.

        `semiImplicit` is read by singleStepCombustion.C:155 for all three of
        its derivations, and this page offered it for none of them. It is a
        label-less row: a QFormLayout row toggled by `setVisible` on the
        WIDGET leaves its label behind, which is why `diffusion`'s set is a
        group instead. `diffusion` had its coefficients written into the case
        as literals by `combustion_properties.py` with no schema leaf behind
        them and no control in front of them, so every case carried the same
        numbers whatever the physics was.
        """
        self._infFastSemiCb = QCheckBox(
            self.tr("Infinitely Fast Chemistry: semi-implicit source"))
        self._infFastSemiCb.setObjectName('infFastSemiCb')
        comb_layout.addRow(self._infFastSemiCb)

        self._diffusionGroup = QGroupBox(self.tr("Diffusion Coefficients"))
        diff_layout = QFormLayout(self._diffusionGroup)
        configure_form_layout(diff_layout, wrap=True)
        self._diffSemiCb = QCheckBox(self.tr("Semi-implicit source"))
        self._diffSemiCb.setObjectName('diffSemiCb')
        self._diffCEdit = QLineEdit(self._combCoeffDefault('diffusion', 'C'))
        self._diffCEdit.setObjectName('diffCEdit')
        self._diffOxidantEdit = QLineEdit(
            self._combCoeffDefault('diffusion', 'oxidant'))
        self._diffOxidantEdit.setObjectName('diffOxidantEdit')
        # diffusion.C:61 reads this with lookupOrDefault and guards its use
        # with containsSpecie (:84), so an unknown name is not fatal HERE --
        # but it does not lift the "O2" the shared base class hardcodes, which
        # is why the generator refuses a mixture without one.
        self._diffOxidantEdit.setToolTip(self.tr(
            "Name of the oxidant specie for this model's own term. The mixture "
            "must still contain a specie named O2, which OpenFOAM v13 looks up "
            "by name in the shared singleStepCombustion base."))
        diff_layout.addRow(self.tr("C:"), self._diffCEdit)
        diff_layout.addRow(self.tr("Oxidant:"), self._diffOxidantEdit)
        diff_layout.addRow(self._diffSemiCb)
        cc_scroll_layout.addWidget(self._diffusionGroup)

    def _salvagedCombVisibility(self, model):
        """FF-0042. Each model's own controls, and no other model's."""
        self._infFastSemiCb.setVisible(model == "infinitelyFastChemistry")
        self._diffusionGroup.setVisible(model == "diffusion")

    def _combCoeffDefault(self, model_key: str, name: str, fallback: str = '') -> str:
        """The default `openfoam_v13_combustion_models.yaml` declares, as text.

        FF-0042. The placeholder a control starts life with, the fallback the
        writer emits and the `default` on the schema leaf are three statements
        of one fact. Two of them are already read out of the registry, so the
        third is too -- FF-0043 is the entry about what a second copy of a
        default costs.
        """
        from foamflow.openfoam.v13.combustion_registry import CombustionRegistry
        try:
            entry = CombustionRegistry.instance().get(model_key)
        except Exception:                                   # pragma: no cover
            entry = None
        declared = (entry.coefficients or {}).get(name) if entry else None
        if not isinstance(declared, dict) or 'default' not in declared:
            return fallback
        value = declared['default']
        return fallback if value is None else str(value)

    def _combCoeff(self, model_key: str, name: str) -> str:
        """The stored value of a combustion coefficient, else its declared default.

        A project saved before schema v57 has no element at this path and
        `getValue` raises; `migrate._version_56` inserts them on load, so the
        fallback covers a document read by some path that does not migrate
        rather than the ordinary case.
        """
        try:
            value = coredb.CoreDB().getValue(
                '/models/combustionModels/%s/%s' % (model_key, name))
        except Exception:
            value = None
        if value is None or value == '':
            return self._combCoeffDefault(model_key, name)
        return str(value)

    @staticmethod
    def _isTrue(value) -> bool:
        return str(value).strip().lower() in ('true', 'yes', '1', 'on')

    def _loadSalvagedCombCoefficients(self):
        """FF-0042. Read through `_combCoeff` rather than `getValue(...) or
        '<literal>'`: these leaves are younger than the projects that will be
        opened with them, and the default belongs to the registry."""
        self._infFastSemiCb.setChecked(
            self._isTrue(self._combCoeff('infinitelyFastChemistry', 'semiImplicit')))
        self._diffSemiCb.setChecked(
            self._isTrue(self._combCoeff('diffusion', 'semiImplicit')))
        self._diffCEdit.setText(self._combCoeff('diffusion', 'C'))
        self._diffOxidantEdit.setText(self._combCoeff('diffusion', 'oxidant'))

    def _salvagedCombValues(self):
        """FF-0042. The leaves singleStepCombustion reads, for the OK: a
        checkbox as true / false, a field as typed. The command creates the
        optional element first (`loadDefault` does not migrate, so a new
        project may carry none) and then sets the leaf."""
        return {
            'infinitelyFastChemistry/semiImplicit': self._infFastSemiCb.isChecked(),
            'diffusion/semiImplicit': self._diffSemiCb.isChecked(),
            'diffusion/C': self._diffCEdit.text(),
            'diffusion/oxidant': self._diffOxidantEdit.text(),
        }


def _regionMixture(rname: str = '') -> str:
    """The mixture an empty speciesTransport leaf stands for: the region's.

    A fresh multi-species region has no `/models/speciesTransport/
    mixtureMaterial` (the v17->v18 migration and every authoring route that
    sets the workflow through the facade leave it ''). Every writer and the
    species validator read that empty leaf as the region's own mixture
    material, but this dialog showed -- and on OK saved -- the FIRST mixture
    in the material list instead, so with two mixtures defined the dialog
    could silently re-point the case at a mixture no region uses.
    """
    try:
        from foamflow.openfoam.validation.species_combustion_validator import (
            _region_mixture)
        return _region_mixture(rname or '') or ''
    except (ImportError, LookupError, ValueError, TypeError, AttributeError):
        return ''


# AJ SC, P1-09: region scoping and the untouched-OK guard.
from foamflow.view.setup.models.species_combustion_region import (  # noqa: E402
    regionAssignmentWanted as _regionAssignmentWanted,
    regionChoice as _regionChoice,
    resolveSpeciesRegion as _resolveSpeciesRegion,
)


def _syncCombComboToWorkflow(self, workflow):
    """FA-A02-1/2/3: the zone and premixed workflows own their model.

    zoneCombustion (v13 zoneCombustion.C:43-60, :139) is written only from the
    zone workflow, with its child and zones; premixed is XiFluid
    (XiFluid.C:49, psiuMulticomponentThermo), written only from the premixed
    workflow, which writes that thermo. Neither is offered in the Reacting
    workflow."""
    from foamflow.commands.models.species_combustion import FORCED_MODEL; forced = FORCED_MODEL.get(workflow)  # RX2-003: the operation owns the mapping
    view = self._combCombo.view()
    for value in ('zoneCombustion', 'premixed'):
        row = self._combCombo.findData(value)
        if row >= 0:
            view.setRowHidden(row, value != forced)
    if forced:
        self._setComboByData(self._combCombo, forced)
    elif self._combCombo.currentData() in ('zoneCombustion', 'premixed'):
        self._setComboByData(self._combCombo, 'laminar')
    self._combCombo.setEnabled(forced is None)


SpeciesCombustionDialog._syncCombComboToWorkflow = _syncCombComboToWorkflow


#: FA-A18-3. The v13 ODESolver run-time table, one type per
#: addToRunTimeSelectionTable in src/ODE/ODESolvers/*/*.C.
V13_ODE_SOLVERS = (
    'Euler', 'EulerSI', 'RKCK45', 'RKDP45', 'RKF45', 'Rosenbrock12',
    'Rosenbrock23', 'Rosenbrock34', 'SIBS', 'Trapezoid', 'rodas23', 'rodas34',
    'seulex')


import contextlib  # noqa: E402


@contextlib.contextmanager
def _commandValues(op_id):
    """S1-2: the OK gathers its settings into a dict inside this block; on a
    clean exit they go to ``op_id`` as ``values`` (one transaction there)."""
    values = {}
    yield values
    _command(op_id, {'values': values})


def _command(op_id, params):
    from foamflow.commands import session
    return session().call(op_id, params)


def _put(key, value, values):
    values[key] = value


from foamflow.view.setup.models.fvmodel_editor import editor_values  # noqa: E402


# T8-M2 (2026-11-23): the RX2-016 chemistry warning in the Diagnostics list comes from the operation's own
# rule (commands.models.species_combustion.chemistry_warning, which check() lists first), fed the keys of
# the OK's `values` it reads, so the window and the API show the same lines.
def _chemistryWarnings(self, workflow) -> list:
    from foamflow.commands.models.species_combustion import chemistry_warning
    from foamflow.coredb import coredb as _coredb
    values = {'region': self._rname, 'workflow': workflow,
              'combustion': {'model': self._combCombo.currentData()},
              'chemistry': {'enabled': self._chemEnabledCb.isChecked()},
              'zone': {'cellZone': self._zoneCellZoneEdit.text(), 'model': self._zoneChildModelCombo.currentText()}}
    warning = chemistry_warning(values, _coredb.CoreDB())
    return [warning] if warning else []


SpeciesCombustionDialog._chemistryWarnings = _chemistryWarnings


# T9-P (W4): the dialog shows the offer of models.species_combustion.offered (the v13 support table,
# kind model: species, combustion, chemistry_solver, species_transport;
# commands/models/v13_species_support.offered). A workflow the table refuses is greyed with the table's
# reason; a refused combustion model, zone submodel or chemistry solver is hidden; a refused transport
# model is greyed. The stored choice stays shown (an unchanged OK never changes it silently) and the OK
# refuses it with the same reason. Appended: no cited line moves.
def _v13SpeciesOffer() -> dict:
    from foamflow.commands.models import v13_species_support
    try:
        return v13_species_support.offered()
    except Exception:                                   # noqa: BLE001 - no case open: nothing refused
        return {}


def _v13HideRefusedItems(combo, refused: dict):
    view = combo.view()
    for row in range(combo.count()):
        value = combo.itemData(row)
        if value is None:
            value = combo.itemText(row)
        if value in refused and row != combo.currentIndex():
            view.setRowHidden(row, True)
            combo.setItemData(row, refused[value], Qt.ToolTipRole)


def _applyV13SpeciesOffer(self, offer=None):
    offer = _v13SpeciesOffer() if offer is None else offer
    if not offer:
        return
    radios = {'nonReactingMulticomponent': self._speciesRadio, 'reactingMulticomponent': self._reactingRadio,
              'premixedXi': self._premixedRadio, 'zoneCombustion': self._zoneRadio}
    refused = offer.get('refused_workflows') or {}
    for workflow, radio in radios.items():
        base = radio.property('v13BaseToolTip')
        if base is None:
            base = radio.toolTip()
            radio.setProperty('v13BaseToolTip', base)
        why = refused.get(workflow)
        radio.setEnabled(not why or radio.isChecked())
        radio.setToolTip(f'{base}\n\n{why}' if why else base)
    _v13HideRefusedItems(self._combCombo, offer.get('refused_combustion_models') or {})
    _v13HideRefusedItems(self._zoneChildModelCombo, offer.get('refused_zone_models') or {})
    _v13HideRefusedItems(self._chemSolverEdit, offer.get('refused_chemistry_solvers') or {})
    for name, why in (offer.get('refused_transport_models') or {}).items():
        row = self._transportModelCombo.findData(name)
        if row >= 0 and row != self._transportModelCombo.currentIndex():
            self._transportModelCombo.setItemData(row, 0, Qt.UserRole - 1)
            self._transportModelCombo.setItemData(row, why, Qt.ToolTipRole)


SpeciesCombustionDialog._applyV13SpeciesOffer = _applyV13SpeciesOffer
_load_before_t9_p = SpeciesCombustionDialog._load


def _load_t9_p(self):
    _load_before_t9_p(self)
    self._applyV13SpeciesOffer()


SpeciesCombustionDialog._load = _load_t9_p


def _syncCombComboToWorkflow_t9_p(self, workflow):
    _syncCombComboToWorkflow(self, workflow)
    offer = _v13SpeciesOffer()
    _v13HideRefusedItems(self._combCombo, offer.get('refused_combustion_models') or {})


SpeciesCombustionDialog._syncCombComboToWorkflow = _syncCombComboToWorkflow_t9_p
_repopulateTransportModelCombo_before_t9_p = SpeciesCombustionDialog._repopulateTransportModelCombo


def _repopulateTransportModelCombo_t9_p(self):
    _repopulateTransportModelCombo_before_t9_p(self)
    for name, why in (_v13SpeciesOffer().get('refused_transport_models') or {}).items():
        row = self._transportModelCombo.findData(name)
        if row >= 0 and row != self._transportModelCombo.currentIndex():
            self._transportModelCombo.setItemData(row, 0, Qt.UserRole - 1)
            self._transportModelCombo.setItemData(row, why, Qt.ToolTipRole)


SpeciesCombustionDialog._repopulateTransportModelCombo = _repopulateTransportModelCombo_t9_p


# O1 U-PHYSICS-COMBINATION follow-up (FF-H1313): choosing a mixture the region has no initial
# composition for filled the Initial table with 0.0 for every specie, and OK then wrote that all-zero
# block, which the save refuses (v13 multicomponentThermo.C:59-62). The store seeds a newly assigned
# mixture with its primary specie (or its first) at 1 (coredb/region_db.py, FA-A40-5); the table now
# shows that same seed instead of zeros. An authored block is shown as stored. End-of-file wrapper so
# no cited line moves (FF-H712).
_mixtureChanged_before_o1 = SpeciesCombustionDialog._mixtureChanged


def _mixtureChanged_o1(self, index):
    _mixtureChanged_before_o1(self, index)
    mixture_mid = self._mixtureCombo.currentData()
    table = self._mixtureSpeciesTable
    if not mixture_mid or table.rowCount() == 0:
        return
    try:
        self._db.getElement(f'/regions/region[name="{self._rname}"]/initialization/initialValues'
                            f'/species/mixture[mid="{mixture_mid}"]')
        return
    except LookupError:
        pass
    species = list(MaterialDB.getSpecies(mixture_mid))
    primary = MaterialDB.getPrimarySpecie(mixture_mid)
    row = species.index(primary) if primary in species else 0
    table.blockSignals(True)
    table.setItem(row, 1, QTableWidgetItem('1'))
    table.blockSignals(False)


SpeciesCombustionDialog._mixtureChanged = _mixtureChanged_o1


# ---------------------------------------------------------------------------------------------
# GW.6 models/06_species_combustion (owner-approved widget decision, 2026-12-07; hybrid, base
# gemini): Workflow Mode is a compact radio row above the tabs (was an 800 px left rail); the
# 'Active Workflow' label becomes a one-line hint shown only while Off; Import Thermo File has
# its own row under Active Mixture; the read-only 'Active Species in Selected Mixture' list is
# hidden because the species table above it lists the same names (the list widget is kept and
# still filled: readouts, tests and the app_api read it); while Off the mixture group and the
# Transport tab are hidden, and the Combustion tab is hidden unless it applies (hide, not grey;
# codex). The tabs keep their enabled state exactly as _updateTabStates computes it, so the
# visibility follows the same radio the save reads. Nothing is removed.
_GW6_OFF_HINT = 'Choose a workflow to set up the mixture, transport and combustion.'
_setupUi_before_gw6 = SpeciesCombustionDialog._setupUi
_updateTabStates_before_gw6 = SpeciesCombustionDialog._updateTabStates


def _setupUi_gw6(self):
    _setupUi_before_gw6(self)
    group = self._workflowGroup
    radios = [self._offRadio, self._speciesRadio, self._reactingRadio, self._premixedRadio, self._zoneRadio]
    self.layout().removeWidget(group)
    old = group.layout()
    for radio in radios:
        old.removeWidget(radio)
    QWidget().setLayout(old)                       # drop the vertical rail layout
    row = QHBoxLayout(group)
    row.setContentsMargins(8, 4, 8, 4)
    for radio in radios:
        row.addWidget(radio)
    row.addStretch(1)
    group.setMinimumWidth(0)
    group.setMaximumWidth(16777215)
    group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    group.setObjectName('workflowModeRow')
    right = self.tabs.parentWidget().layout()
    right.insertWidget(0, group)
    # Import Thermo File on its own row, so the mixture combo keeps its width.
    form = self._mixGroup.layout()
    for index in range(form.rowCount()):
        item = form.itemAt(index, QFormLayout.ItemRole.FieldRole)
        if item is not None and item.layout() is not None \
                and item.layout().indexOf(self._btnImportThermo) >= 0:
            item.layout().removeWidget(self._btnImportThermo)
            import_row = QHBoxLayout()
            import_row.addWidget(self._btnImportThermo)
            import_row.addStretch(1)
            form.insertRow(index + 1, '', import_row)
            break
    self._specGroup.setVisible(False)
    overview = self._overviewMixtureTab.layout()     # the Off hint sits at the top, the table takes the height
    overview.setStretch(overview.indexOf(self._mixGroup), 1)
    overview.addStretch(0)
    self._specGroup.setObjectName('activeSpeciesListFolded')
    self._buttonBox.button(QDialogButtonBox.Ok).setDefault(True)


def _updateTabStates_gw6(self, workflow: str):
    _updateTabStates_before_gw6(self, workflow)
    if not isinstance(self, SpeciesCombustionDialog):   # stubs in the gate tests
        return
    off = workflow == 'off'
    self._activeWorkflowLabel.setText(self.tr(_GW6_OFF_HINT))
    self._activeWorkflowLabel.setVisible(off)
    self._mixGroup.setVisible(not off)
    self.tabs.setTabVisible(1, self.tabs.isTabEnabled(1))
    self.tabs.setTabVisible(2, self.tabs.isTabEnabled(2))


SpeciesCombustionDialog._setupUi = _setupUi_gw6
SpeciesCombustionDialog._updateTabStates = _updateTabStates_gw6


# ---------------------------------------------------------------------------- DF-05 zoneCombustion child (fx8)
# The PaSR Cmix field is shown for a plain PaSR and for a Zone Combustion whose submodel is PaSR (FA-A02-1,
# _combChanged); v13 reads it with no default in both (PaSR.C:52; for the submodel from PaSRCoeffs in
# zoneCombustionProperties, zoneCombustion.C:130-137). The tooltip says so; the OK's refusal is the operation's
# (commands/models/species_combustion.py _pasr_cmix_refusal). Appended so no cited line above moves.
_CMIX_TOOLTIP = ('PaSR mixing constant Cmix. OpenFOAM 13 reads it with no default (PaSR.C:52), so it is required '
                 'when the combustion model is PaSR, or Zone Combustion with the PaSR submodel (written to '
                 'PaSRCoeffs in zoneCombustionProperties). The v13 PaSR tutorials use 1.0.')
_setupUi_before_fx8 = SpeciesCombustionDialog._setupUi


def _setupUi_fx8(self, *args, **kwargs):
    result = _setupUi_before_fx8(self, *args, **kwargs)
    if isinstance(getattr(self, '_cmixEdit', None), QLineEdit):
        self._cmixEdit.setToolTip(self.tr(_CMIX_TOOLTIP))
    return result


_setupUi_fx8.__wrapped__ = _setupUi_before_fx8
SpeciesCombustionDialog._setupUi = _setupUi_fx8


# ---------------------------------------------------------------------------- fx10: coefficient row labels
# _combChanged hides a coefficient's FIELD only (setVisible on the widget), and a QFormLayout row whose field is
# hidden keeps its label: "PaSR Cmix:", "EDC Version:", "EDC C1:", "EDC C2:", the MOD-027 rows and "Infinitely
# Fast C:" stayed on screen for every model. After the model decides which fields it reads, each label now follows
# its field. The group's collapse toggle (_makeCollapsible) shows every widget of the group again on expand, so the
# expand re-runs _combChanged, and while the group is folded the rows stay folded. Appended so no cited line above
# moves.
def _combustionCoeffFields(self) -> list:
    fields = [getattr(self, name, None) for name in
              ('_cmixEdit', '_edcVersionCombo', '_c1Edit', '_c2Edit', '_infFastCEdit')]
    fields.extend((getattr(self, '_combCoeffWidgets', None) or {}).values())
    return [f for f in fields if isinstance(f, QWidget)]


def _syncCombustionCoeffLabels(self):
    group = getattr(self, '_combustionGroup', None)
    form = group.layout() if isinstance(group, QGroupBox) else None
    if not isinstance(form, QFormLayout):
        return
    folded = group.isCheckable() and not group.isChecked()
    for field in _combustionCoeffFields(self):
        if folded:
            field.setVisible(False)
        label = form.labelForField(field)
        if isinstance(label, QWidget):
            label.setVisible(not folded and not field.isHidden())


_combChanged_before_fx10 = SpeciesCombustionDialog._combChanged


def _combChanged_fx10(self, index):
    result = _combChanged_before_fx10(self, index)
    _syncCombustionCoeffLabels(self)
    return result


_combChanged_fx10.__wrapped__ = _combChanged_before_fx10
SpeciesCombustionDialog._combChanged = _combChanged_fx10
_setupUi_before_fx10 = SpeciesCombustionDialog._setupUi


def _setupUi_fx10(self, *args, **kwargs):
    result = _setupUi_before_fx10(self, *args, **kwargs)
    group = getattr(self, '_combustionGroup', None)
    if isinstance(group, QGroupBox) and isinstance(getattr(self, '_combCombo', None), QComboBox):
        # connected after _makeCollapsible's own toggle slot, so it runs once that slot has shown every row
        group.toggled.connect(lambda _checked=None: self._combChanged(self._combCombo.currentIndex()))
    return result


_setupUi_fx10.__wrapped__ = _setupUi_before_fx10
SpeciesCombustionDialog._setupUi = _setupUi_fx10


# ---- GW.7 PF-35 / PF-36 (2026-12-11): the ISAT controls and cTauChem --------------------------------------------
# v13 ISAT.C:59-134 and binaryTree.C:145-150. Blank = not written, so v13 applies its default, named in the box. The
# scale factors and maxNLeafs have none and start at the values of etc/caseDicts/solvers/chemistry/TDAC.
_ISAT_FORM = (
    ('Binary tree', (
        ('maxNLeafs', 'Max Leaves', 'maxNLeafs: most points stored in the tree. Required by OpenFOAM', ''),
        ('max2ndSearch', 'Max Secondary Searches', 'max2ndSearch', '0'),
        ('maxDepthFactor', 'Max Depth Factor',
         'maxDepthFactor: the tree is balanced when deeper than this times log2 of its size',
         '(maxNLeafs - 1)/log2(maxNLeafs)'),
        ('minBalanceThreshold', 'Min Balance Size', 'minBalanceThreshold: smallest tree that is balanced',
         '0.1 maxNLeafs'),
        ('checkEntireTreeInterval', 'Tree Check Interval', 'checkEntireTreeInterval, in time steps', 'never'))),
    ('Stored points', (
        ('chPMaxLifeTime', 'Max Life Time', 'chPMaxLifeTime: time steps a point is kept', 'unlimited'),
        ('growPoints', 'Grow the stored points', 'growPoints', 'true'),
        ('maxGrowth', 'Max Growth', 'maxGrowth: times a point may grow', 'unlimited'),
        ('maxNumNewDim', 'Max New Dimensions', 'maxNumNewDim: species a growth may add (with reduction)', '0'),
        ('MRURetrieve', 'Search the most recently used points', 'MRURetrieve', 'false'),
        ('maxMRUSize', 'Most Recently Used List Size', 'maxMRUSize', '0'))),
    ('Scale factors', (
        ('scaleFactorOtherSpecies', 'Other Species', 'scaleFactor otherSpecies. Required by OpenFOAM', ''),
        ('scaleFactorTemperature', 'Temperature', 'scaleFactor Temperature. Required by OpenFOAM', ''),
        ('scaleFactorPressure', 'Pressure', 'scaleFactor Pressure. Required by OpenFOAM', ''),
        ('scaleFactorDeltaT', 'Time Step', 'scaleFactor deltaT. Required by OpenFOAM', ''),
        ('scaleFactorSpecies', 'Named Species',
         "scaleFactor of single species: pairs 'CH4 1 O2 0.5'. The others use Other Species", 'none'))),
    ('Output', (
        ('tabulationLog', 'Log the tabulation statistics', 'log', 'false'),
        ('printProportion', 'Print the share of each dimension', 'printProportion', 'false'))),
)


def _buildIsatControls(self, tdac_layout):
    from foamflow.coredb.isat_controls import ISAT_REQUIRED
    self._chemIsatGroup = QGroupBox(self.tr('ISAT Controls'))
    self._chemIsatGroup.setObjectName('chemIsatGroup')
    box = QVBoxLayout(self._chemIsatGroup)
    tolerance = QFormLayout()
    configure_form_layout(tolerance, wrap=True)
    box.addLayout(tolerance)
    tolerance.addRow(self.tr('Tabulation Tol:'), self._chemTdacTabulationTolEdit)
    for title, rows in _ISAT_FORM:
        part = QGroupBox(self.tr(title))
        form = QFormLayout(part)
        configure_form_layout(form, wrap=True)
        box.addWidget(part)
        for key, label, tip, default in rows:
            if default in ('true', 'false'):
                field = QCheckBox(self.tr(label))
                field.setChecked(default == 'true')
                form.addRow(field)
            else:
                field = QLineEdit(ISAT_REQUIRED.get(key, ''))
                field.setPlaceholderText(default)
                form.addRow(self.tr(label + ':'), field)
            field.setObjectName('chemIsat_' + key)
            field.setToolTip(self.tr(tip))
            self._chemTdacIsat[key] = field
    tdac_layout.addRow(self._chemIsatGroup)


def _isatCheckDefault(key) -> str:
    return next(row[3] for _title, rows in _ISAT_FORM for row in rows if row[0] == key)


def _loadIsatControls(self, tdac):
    from foamflow.coredb.isat_controls import ISAT_REQUIRED
    for key, field in self._chemTdacIsat.items():
        if isinstance(field, QCheckBox):
            field.setChecked(str(tdac.get(key) or _isatCheckDefault(key)) == 'true')
        else:
            field.setText(str(tdac.get(key) or ISAT_REQUIRED.get(key, '')))


def _isatValues(self) -> dict:
    """{leaf: text}; '' where the value is the v13 default, or the start value of a key v13 requires."""
    from foamflow.coredb.isat_controls import ISAT_REQUIRED
    out = {}
    for key, field in self._chemTdacIsat.items():
        if isinstance(field, QCheckBox):
            text, start = 'true' if field.isChecked() else 'false', _isatCheckDefault(key)
        else:
            text, start = field.text().strip(), ISAT_REQUIRED.get(key, '')
        out[key] = '' if text == start else text
    return out


def _buildCTauChem(self, chem_layout):
    """cTauChem: the EulerImplicit time step over the smallest chemical time (EulerImplicit.C:39-42, :103)."""
    self._chemCTauChemEdit = QLineEdit('1')
    self._chemCTauChemEdit.setObjectName('chemCTauChemEdit')
    self._chemCTauChemEdit.setToolTip(self.tr(
        'cTauChem: the EulerImplicit time step as a multiple of the smallest chemical time. Required by OpenFOAM'))
    chem_layout.insertRow(chem_layout.getWidgetPosition(self._chemSolverEdit)[0] + 1,
                          self.tr('cTauChem:'), self._chemCTauChemEdit)
    self._chemSolverEdit.currentTextChanged.connect(self._syncCTauChem)
    self._syncCTauChem()


def _syncCTauChem(self, *_):
    group = self._chemistryGroup
    group.layout().setRowVisible(self._chemCTauChemEdit, self._chemSolverEdit.currentText() == 'EulerImplicit'
                                 and (group.isChecked() or not group.isCheckable()))


def _cTauChemValues(self) -> dict:
    """The key only for the solver that reads it; another solver leaves the stored value as it is."""
    if self._chemSolverEdit.currentText() != 'EulerImplicit':
        return {}
    return {'cTauChem': self._chemCTauChemEdit.text().strip()}


def _cTauChemRefused(self) -> bool:
    from foamflow.openfoam.constant.chemistry_properties import cTauChemRefusal
    text = cTauChemRefusal({'solver': self._chemSolverEdit.currentText(), **self._cTauChemValues()})
    if text:
        QMessageBox.warning(self, self.tr('Chemistry Solver (EulerImplicit)'), self.tr(text))
    return bool(text)


for _function in (_buildIsatControls, _loadIsatControls, _isatValues, _buildCTauChem, _syncCTauChem,
                  _cTauChemValues, _cTauChemRefused):
    setattr(SpeciesCombustionDialog, _function.__name__, _function)
_setupUi_before_ctau = SpeciesCombustionDialog._setupUi


def _setupUi_ctau(self, *args, **kwargs):
    result = _setupUi_before_ctau(self, *args, **kwargs)
    # connected after _makeCollapsible's own toggle slot, which shows every row
    self._chemistryGroup.toggled.connect(self._syncCTauChem)
    return result


_setupUi_ctau.__wrapped__ = _setupUi_before_ctau
SpeciesCombustionDialog._setupUi = _setupUi_ctau
