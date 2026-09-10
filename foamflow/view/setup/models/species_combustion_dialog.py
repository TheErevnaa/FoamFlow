# -*- coding: utf-8 -*-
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
from foamflow.view.theming import status_colors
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

    def __init__(self, parent=None):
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
        self._thermoFileEdit.setToolTip(self.tr(
            "Path to an OpenFOAM-format thermodynamic data file (e.g. constant/thermo.compressibleGas). "
            "This file will be copied into the generated case's constant/ directory."))

        self._rname = self._resolveActiveRegion()
        self._connectSignals()
        self._load()

        # P1-C: Live validators and tooltips application
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._schmidtEdit, 'generic_positive', self.tr('Turbulent Schmidt Number'), xpath='/turbulentSchmidtNumber')
        apply_numeric_validator_with_feedback(self._prtEdit, 'generic_positive', self.tr('Prt (Turbulent Prandtl)'), xpath='/Prt')
        apply_numeric_validator_with_feedback(self._sctEdit, 'generic_positive', self.tr('Sct (Turbulent Schmidt)'), xpath='/Sct')
        apply_numeric_validator_with_feedback(self._cmixEdit, 'generic_positive', self.tr('PaSR Cmix'))
        apply_numeric_validator_with_feedback(self._c1Edit, 'generic_positive', self.tr('EDC C1'))
        apply_numeric_validator_with_feedback(self._c2Edit, 'generic_positive', self.tr('EDC C2'))
        apply_numeric_validator_with_feedback(self._infFastCEdit, 'generic_positive', self.tr('Infinitely Fast C'))
        apply_numeric_validator_with_feedback(self._chemInitialStepEdit, 'generic_positive', self.tr('Initial Chemical Time Step'))
        apply_numeric_validator_with_feedback(self._chemMaxStepEdit, 'generic_positive', self.tr('Max Chemical Time Step'))
        apply_numeric_validator_with_feedback(self._premixedEqRatioEdit, 'generic_positive', self.tr('Equivalence Ratio'))
        apply_numeric_validator_with_feedback(self._relaxationEdit, 'relaxation', self.tr('Yi Equations Relaxation Factor'))
        apply_numeric_validator_with_feedback(self._toleranceEdit, 'tolerance', self.tr('Yi Solvers Convergence Tolerance'), xpath='/tolerance')

    def _resolveActiveRegion(self) -> str:
        regions = coredb.CoreDB().getRegions()
        return regions[0] if regions else ''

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
        self._activeWorkflowLabel.setStyleSheet(
            f"color: {status_colors.accent()};")
        om_layout.addWidget(self._activeWorkflowLabel)
        
        self._mixGroup = QGroupBox(self.tr("Mixture Properties"))
        mix_layout = QFormLayout(self._mixGroup)
        configure_form_layout(mix_layout, wrap=True)
        self._mixtureCombo = QComboBox()
        self._mixtureCombo.setObjectName('mixtureCombo')
        self._defaultSpeciesCombo = QComboBox()
        self._defaultSpeciesCombo.setObjectName('defaultSpeciesCombo')
        self._inputModeCombo = QComboBox()
        self._inputModeCombo.setObjectName('inputModeCombo')
        self._inputModeCombo.addItem(self.tr("Mass Fraction"), "massFraction")
        self._inputModeCombo.addItem(self.tr("Mole Fraction"), "moleFraction")
        self._normalizeCb = QCheckBox(self.tr("Normalize composition fractions automatically to 1.0"))
        self._normalizeCb.setObjectName('normalizeCb')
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
            "database so speciesThermo and physicalProperties are regenerated by FoamFlow — "
            "no raw-file substitution needed."))
        mixture_row.addWidget(self._btnImportThermo)
        mix_layout.addRow(self.tr("Active Mixture:"), mixture_row)
        mix_layout.addRow(self.tr("Default Balancing Species:"), self._defaultSpeciesCombo)
        mix_layout.addRow(self._defaultSpeciesCalculatedCb)
        mix_layout.addRow(self.tr("Composition Input Mode:"), self._inputModeCombo)
        mix_layout.addRow(self._normalizeCb)
        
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
        for label, val in [
            ("unityLewisEddyDiffusivity", "unityLewisEddyDiffusivity"),
            ("nonUnityLewisEddyDiffusivity", "nonUnityLewisEddyDiffusivity"),
            ("FickianFourier", "FickianFourier"),
            ("FickianEddyDiffusivity", "FickianEddyDiffusivity"),
            ("MaxwellStefanFourier", "MaxwellStefanFourier"),
        ]:
            self._transportModelCombo.addItem(label, val)
        self._transportModelCombo.setToolTip(self.tr(
            "Select the OpenFOAM thermophysical transport model to write in the explicit dictionary."))
        therm_layout.addRow(self.tr("Explicit Model:"), self._transportModelCombo)
        
        self._prtEdit = QLineEdit("0.85")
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
        self._schmidtEdit = QLineEdit("0.7")
        self._schmidtEdit.setObjectName('schmidtEdit')
        diff_layout.addRow(self.tr("Diffusion Model:"), self._diffusionModelCombo)
        diff_layout.addRow(self._mixtureDiffCb)
        diff_layout.addRow(self._thermalDiffCb)
        diff_layout.addRow(self.tr("Turbulent Schmidt Number:"), self._schmidtEdit)
        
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
        self._boundaryStatusLabel.setStyleSheet(f"font-weight: bold; color: {status_colors.danger()};")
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
        
        self._cmixEdit = QLineEdit("0.01")
        self._cmixEdit.setObjectName('cmixEdit')
        self._c1Edit = QLineEdit("0.05774")
        self._c1Edit.setObjectName('c1Edit')
        self._c2Edit = QLineEdit("0.5")
        self._c2Edit.setObjectName('c2Edit')
        self._infFastCEdit = QLineEdit("1.0")
        self._infFastCEdit.setObjectName('infFastCEdit')
        self._edcVersionCombo = QComboBox()
        self._edcVersionCombo.setObjectName('edcVersionCombo')
        for v in ['v2016', 'v2005', 'v1996', 'v1981']:
            self._edcVersionCombo.addItem(v, v)
        comb_layout.addRow(self.tr("PaSR Cmix:"), self._cmixEdit)
        comb_layout.addRow(self.tr("EDC Version:"), self._edcVersionCombo)
        comb_layout.addRow(self.tr("EDC C1:"), self._c1Edit)
        comb_layout.addRow(self.tr("EDC C2:"), self._c2Edit)
        comb_layout.addRow(self.tr("Infinitely Fast C:"), self._infFastCEdit)
        cc_scroll_layout.addWidget(self._combustionGroup)
        
        self._chemistryGroup = QGroupBox(self.tr("Chemistry Integration"))
        chem_layout = QFormLayout(self._chemistryGroup)
        configure_form_layout(chem_layout, wrap=True)
        self._chemEnabledCb = QCheckBox(self.tr("Enable Chemistry Equations Integration"))
        self._chemEnabledCb.setObjectName('chemEnabledCb')
        self._chemSolverEdit = QLineEdit("ode")
        self._chemSolverEdit.setObjectName('chemSolverEdit')
        self._chemMethodEdit = QLineEdit("chemistryModel")
        self._chemMethodEdit.setObjectName('chemMethodEdit')
        self._chemInitialStepEdit = QLineEdit("1e-7")
        self._chemInitialStepEdit.setObjectName('chemInitialStepEdit')
        self._chemMaxStepEdit = QLineEdit("1e-4")
        self._chemMaxStepEdit.setObjectName('chemMaxStepEdit')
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
        # relTol; blank = OpenFOAM defaults (Rosenbrock34 / 1e-7 / 1e-12).
        self._chemOdeSolverEdit = QLineEdit()
        self._chemOdeSolverEdit.setObjectName('chemOdeSolverEdit')
        self._chemOdeSolverEdit.setPlaceholderText("Rosenbrock34")
        self._chemOdeRelTolEdit = QLineEdit()
        self._chemOdeRelTolEdit.setObjectName('chemOdeRelTolEdit')
        self._chemOdeRelTolEdit.setPlaceholderText("1e-7")
        self._chemOdeAbsTolEdit = QLineEdit()
        self._chemOdeAbsTolEdit.setObjectName('chemOdeAbsTolEdit')
        self._chemOdeAbsTolEdit.setPlaceholderText("1e-12")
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
        self._premixedXiProfile = QComboBox()
        self._premixedXiProfile.setObjectName('premixedXiProfile')
        for p in ['standard', 'engine', 'stratified']:
            self._premixedXiProfile.addItem(p, p)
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
        pre_layout.addRow(self.tr("Xi Profile:"), self._premixedXiProfile)
        pre_layout.addRow(self.tr("Xi Wrinkling Model:"), self._premixedXiModel)
        pre_layout.addRow(self.tr("Xi Equilibrium Correlation:"), self._premixedXiEqModel)
        pre_layout.addRow(self.tr("Laminar Flame Speed Model:"), self._premixedSuModel)
        pre_layout.addRow(self.tr("Flame Speed Correlation:"), self._premixedCorrelation)
        pre_layout.addRow(self.tr("Extinction Strain Rate (1/s):"), self._premixedSigmaExt)
        pre_layout.addRow(self.tr("Constant Su (m/s):"), self._premixedConstantSu)
        pre_layout.addRow(self.tr("Xi Coefficient (XiEq):"), self._premixedXiCoeff)
        pre_layout.addRow(self.tr("Xi Shape Coefficient:"), self._premixedXiShapeCoeff)
        pre_layout.addRow(self.tr("u' Coefficient:"), self._premixedUPrimeCoeff)
        pre_layout.addRow(self.tr("Ravi-Petersen Coefficients:"), self._premixedRaviPetersenCoeffs)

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

        self._premixedFieldsGroup = QGroupBox(self.tr("Premixed Variables Equations to Solve"))
        fields_layout = QVBoxLayout(self._premixedFieldsGroup)
        self._premixedFields = {
            'b': QCheckBox(self.tr("Solve Progress Variable (b)")),
            'ft': QCheckBox(self.tr("Solve Mixture Fraction (ft)")),
            'fu': QCheckBox(self.tr("Solve Unburnt Fuel (fu)")),
            'egr': QCheckBox(self.tr("Solve EGR fraction")),
            'Xi': QCheckBox(self.tr("Solve Wrinkling Factor (Xi)")),
            'Su': QCheckBox(self.tr("Solve Laminar Flame Speed (Su)"))
        }
        for k, cb in self._premixedFields.items():
            fields_layout.addWidget(cb)
        pre_layout.addRow(self._premixedFieldsGroup)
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

        self._thermoFileEdit = QLineEdit()
        self._thermoFileEdit.setObjectName('thermoFileEdit')
        self._thermoFileEdit.setPlaceholderText(self.tr('(no file selected)'))
        self._thermoFileEdit.setReadOnly(True)
        self._btnBrowseThermo = QPushButton(self.tr("Browse..."))
        self._btnBrowseThermo.setObjectName('btnBrowseThermo')
        self._btnClearThermo = QPushButton(self.tr("Clear"))
        self._btnClearThermo.setObjectName('btnClearThermo')
        thermo_row = QHBoxLayout()
        thermo_row.addWidget(self._thermoFileEdit, 1)
        thermo_row.addWidget(self._btnBrowseThermo)
        thermo_row.addWidget(self._btnClearThermo)
        ext_layout.addRow(self.tr("Thermo Data File:"), thermo_row)

        ext_layout.addRow(QLabel(self.tr(
            "Import OpenFOAM-format data files (e.g. from tutorial cases) "
            "to be copied into the generated case's constant/ directory.")))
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
        self._chemkinThermoTarget = QLineEdit("speciesThermo")
        self._chemkinThermoTarget.setObjectName('chemkinThermoTarget')
        chemkin_layout.addRow(self.tr("Generated Reactions Target:"), self._chemkinReactionsTarget)
        chemkin_layout.addRow(self.tr("Generated Thermo Target:"), self._chemkinThermoTarget)

        self._chemkinPreviewLabel = QLabel()
        self._chemkinPreviewLabel.setWordWrap(True)
        self._chemkinPreviewLabel.setTextFormat(Qt.RichText)
        chemkin_layout.addRow(self._chemkinPreviewLabel)
        cc_scroll_layout.addWidget(self._chemkinGroup)

        # ── Inline reactions (C4) ────────────────────────────────────────────
        self._reactionsGroup = QGroupBox(self.tr("Inline Reactions (Arrhenius)"))
        reactions_v = QVBoxLayout(self._reactionsGroup)
        self._reactionsTable = QTableWidget(0, 7)
        self._reactionsTable.setHorizontalHeaderLabels(
            [self.tr("Enabled"), self.tr("Name"), self.tr("Type"), self.tr("Equation"),
             self.tr("A"), self.tr("beta"), self.tr("Ta")])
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
        cc_scroll_layout.addWidget(self._reactionsGroup)
        self._makeCollapsible(self._reactionsGroup, collapsed=True)

        for w in (self._chemkinChemEdit, self._chemkinThermoEdit, self._chemkinTransportEdit,
                  self._chemkinReactionsTarget, self._chemkinThermoTarget):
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

        # 4. Numerics & Reports Tab
        self._numericsReportsTab = QWidget()
        nr_layout = QVBoxLayout(self._numericsReportsTab)
        
        self._numGroup = QGroupBox(self.tr("Yi Solver Numerics"))
        num_layout = QFormLayout(self._numGroup)
        configure_form_layout(num_layout, wrap=True)
        self._relaxationEdit = QLineEdit("0.7")
        self._relaxationEdit.setObjectName('relaxationEdit')
        self._toleranceEdit = QLineEdit("1e-5")
        self._toleranceEdit.setObjectName('toleranceEdit')
        self._divSchemeCombo = QComboBox()
        self._divSchemeCombo.setObjectName('divSchemeCombo')
        self._divSchemeCombo.addItem("upwind", "upwind")
        self._divSchemeCombo.addItem("linearUpwind", "linearUpwind")
        self._divSchemeCombo.addItem("vanLeer", "vanLeer")
        num_layout.addRow(self.tr("Yi Equations Relaxation Factor:"), self._relaxationEdit)
        num_layout.addRow(self.tr("Yi Solvers Convergence Tolerance:"), self._toleranceEdit)
        num_layout.addRow(self.tr("Yi Discretization Scheme (div):"), self._divSchemeCombo)
        nr_layout.addWidget(self._numGroup)
        
        self._repGroup = QGroupBox(self.tr("Equations Reports Monitoring"))
        rep_layout = QVBoxLayout(self._repGroup)
        self._monResidualsCb = QCheckBox(self.tr("Monitor Species Equations Residuals (Yi)"))
        self._monResidualsCb.setObjectName('monResidualsCb')
        self._monHeatReleaseCb = QCheckBox(self.tr("Monitor Heat Release Rate (Qdot)"))
        self._monHeatReleaseCb.setObjectName('monHeatReleaseCb')
        self._monProbesCb = QCheckBox(self.tr("Monitor Local Probes of Mass Fractions"))
        self._monProbesCb.setObjectName('monProbesCb')
        rep_layout.addWidget(self._monResidualsCb)
        rep_layout.addWidget(self._monHeatReleaseCb)
        rep_layout.addWidget(self._monProbesCb)
        nr_layout.addWidget(self._repGroup)
        nr_layout.addStretch()
        
        self.tabs.addTab(self._numericsReportsTab, self.tr("Numerics"))
        self.tabs.setTabToolTip(self.tabs.count() - 1,
                                self.tr("Numerics and reports"))

        # 5. Diagnostics Tab
        self._diagnosticsPanel = ModelDiagnosticsPanel(self)
        self._diagnosticsPanel.setObjectName("diagnosticsPanel")
        
        self._previewTargetCombo = self._diagnosticsPanel.target_combo
        self._previewTargetCombo.addItem("constant/physicalProperties", "constant/physicalProperties")
        self._previewTargetCombo.addItem("constant/thermophysicalTransport", "constant/thermophysicalTransport")
        self._previewTargetCombo.addItem("constant/chemistryProperties", "constant/chemistryProperties")
        self._previewTargetCombo.addItem("constant/speciesThermo", "constant/speciesThermo")
        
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
             self.tr('Num.'), self.tr('Ign.'), self.tr('D')],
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
            'Numerics': self._numericsReportsTab,
            'Reports': self._numericsReportsTab,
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
                'xiCorr/cylinderFraction': '_xiCorrCylinderFraction'})
        body.addWidget(self._xiIgnitionEditor)

        self._zeroDReactorEditor = FvModelEditor(
            self.tr('0-D Reactor'), 'zero_d_reactor',
            'zeroDimensionalFixedPressure', specs['zero_d'], self)
        self._zeroDReactorEditor.bind(
            self, enable_attr='_zeroDEnable', fields={'pressure': '_zeroDPressure'})
        body.addWidget(self._zeroDReactorEditor)
        body.addStretch()
        self.tabs.addTab(tab, self.tr('Ignition / 0-D'))
        self.tabs.setTabToolTip(self.tabs.count() - 1,
                                self.tr('Ignition and 0-D reactor'))

    def _connectSignals(self):
        self._radioGroup.buttonToggled.connect(self._workflowChanged)
        self._mixtureCombo.currentIndexChanged.connect(self._mixtureChanged)
        self._diffusionModelCombo.currentIndexChanged.connect(self._diffusionModelChanged)
        self._combCombo.currentIndexChanged.connect(self._combChanged)
        self._previewTargetCombo.currentTextChanged.connect(self._updatePreview)
        self.tabs.currentChanged.connect(self._tabChanged)
        self._transportModeCombo.currentIndexChanged.connect(self._transportModeChanged)

        self._btnCopyMixture.clicked.connect(self._presetCopyMixture)
        self._btnCopyFuel.clicked.connect(self._presetCopyFuel)
        self._btnCopyOxidizer.clicked.connect(self._presetCopyOxidizer)

        self._btnImportThermo.clicked.connect(self._importThermoFile)
        self._btnBrowseReactions.clicked.connect(self._browseReactionsFile)
        self._btnClearReactions.clicked.connect(lambda: self._reactionsFileEdit.setText(''))
        self._btnBrowseThermo.clicked.connect(self._browseThermoFile)
        self._btnClearThermo.clicked.connect(lambda: self._thermoFileEdit.setText(''))

        # Trigger boundary validation on value edits
        self._boundariesTable.cellChanged.connect(self._validateBoundariesSum)

    def _makeCollapsible(self, groupbox, collapsed=False):
        """Make a QGroupBox collapsible by clicking its title."""
        groupbox.setCheckable(True)
        groupbox.setChecked(not collapsed)
        def _toggle(checked, gb=groupbox):
            for i in range(gb.layout().count()):
                item = gb.layout().itemAt(i)
                if item.widget():
                    item.widget().setVisible(checked)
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
                self.tr("Disabling the species/combustion model will reset all species transport, "
                        "mixture properties, reaction settings, chemistry settings, and species boundary conditions.\n\n"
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
        self.tabs.setTabEnabled(2, has_comb)
        
        self.tabs.setTabEnabled(3, workflow != 'off')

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

        self._activeWorkflowLabel.setText(self.tr(f"Active Workflow: {self._radioGroup.checkedButton().text()}"))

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
        self._defaultSpeciesCombo.blockSignals(False)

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
                warning_msg += self.tr(f"Warning: Patch '{patch_name}' species sum is {total:.4f} (must equal 1.0).\n")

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

    def _diffusionModelChanged(self, index):
        model = self._diffusionModelCombo.currentData()
        self._mixtureDiffCb.setVisible(model == "FickianFourier")
        self._thermalDiffCb.setVisible(model == "FickianFourier")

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
                
                dm = diffs.get(name, 1.2e-5)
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
                for j in range(i + 1, len(species_names)):
                    pair_str = f"{species_names[i]}-{species_names[j]}"
                    self._diffTable.insertRow(row)
                    self._diffTable.setItem(row, 0, QTableWidgetItem(pair_str))
                    
                    d = pairs.get(pair_str, 1.1e-5)
                    self._diffTable.setItem(row, 1, QTableWidgetItem(str(d)))
                    row += 1

        self._diffTable.blockSignals(False)

    def _combChanged(self, index):
        model = self._combCombo.currentData()
        # The workflow owns visibility of this outer selector container.
        # Model changes only toggle their coefficient rows below; hiding the
        # container here makes the selector remove itself from the UI.
        
        self._cmixEdit.setVisible(model == "pasr")
        self._edcVersionCombo.setVisible(model == "edc")
        self._c1Edit.setVisible(model == "edc")
        self._c2Edit.setVisible(model == "edc")
        self._infFastCEdit.setVisible(model == "infinitelyFastChemistry")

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
        self._boundariesTable.blockSignals(True)
        for row in range(self._boundariesTable.rowCount()):
            self._boundariesTable.setItem(row, 2, QTableWidgetItem("1.0"))
            for col in range(3, 2 + len(species)):
                self._boundariesTable.setItem(row, col, QTableWidgetItem("0.0"))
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
        from foamflow.coredb.species_thermo_importer import (
            SpeciesThermoImporter, SpeciesThermoImportError)

        path, _ = QFileDialog.getOpenFileName(
            self, self.tr('Import Species Thermo File'), '',
            self.tr('All Files (*)'))
        if not path:
            return

        from pathlib import Path
        default_name = Path(path).stem or 'importedMixture'

        try:
            # Parse first so we can report and confirm before mutating the DB.
            species = SpeciesThermoImporter.parse(path)
        except SpeciesThermoImportError as e:
            QMessageBox.warning(self, self.tr("Import Failed"),
                                self.tr(f"Could not import thermo file:\n{e}"))
            return

        names = ', '.join(s.name for s in species)
        reply = QMessageBox.question(
            self, self.tr("Confirm Thermo Import"),
            self.tr(f"Create a new mixture '{default_name}' with {len(species)} species?\n\n{names}"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if reply != QMessageBox.Yes:
            return

        try:
            with coredb.CoreDB() as db:
                new_mid = SpeciesThermoImporter.importIntoNewMixture(db, path, default_name)
        except Exception as e:
            QMessageBox.warning(self, self.tr("Import Failed"),
                                self.tr(f"Failed to create mixture from thermo file:\n{e}"))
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

        QMessageBox.information(
            self, self.tr("Import Complete"),
            self.tr(f"Imported {len(species)} species into mixture '{default_name}'.\n\n"
                    "speciesThermo and physicalProperties will now be generated from "
                    "these values; the thermo data file no longer needs to be substituted."))

    def _browseReactionsFile(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr('Select Reaction Mechanism File'), '',
            self.tr('All Files (*)'))
        if path:
            self._reactionsFileEdit.setText(path)

    def _browseThermoFile(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr('Select Thermodynamic Data File'), '',
            self.tr('All Files (*)'))
        if path:
            self._thermoFileEdit.setText(path)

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
            'generatedThermoTarget': self._chemkinThermoTarget.text().strip() or 'speciesThermo',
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
        # Columns: Enabled(0), Name(1), Type(2), Equation(3), A(4), beta(5), Ta(6)
        name_default = f'reaction{row + 1}'
        defaults = ['irreversibleArrhenius', 'CH4 + 2O2 = CO2 + 2H2O', '1e10', '0', '15000']
        enabled = True
        if values:
            enabled = values.get('enabled', True)
            name_default = str(values.get('id') or name_default)
            defaults = [str(values.get(k, d)) for k, d in
                        zip(('type', 'equation', 'A', 'beta', 'Ta'), defaults)]
        chk = QTableWidgetItem()
        chk.setFlags(_Qt.ItemIsUserCheckable | _Qt.ItemIsEnabled)
        chk.setCheckState(_Qt.Checked if enabled else _Qt.Unchecked)
        self._reactionsTable.setItem(row, 0, chk)
        self._reactionsTable.setItem(row, 1, QTableWidgetItem(name_default))
        for col, val in enumerate(defaults, start=2):
            self._reactionsTable.setItem(row, col, QTableWidgetItem(val))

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
                    'type': cell(2, 'irreversibleArrhenius'),
                    'equation': cell(3),
                    'A': float(cell(4, '0')),
                    'beta': float(cell(5, '0')),
                    'Ta': float(cell(6, '0')),
                })
            except ValueError:
                dropped += 1
                continue
        self._droppedReactionRows = dropped
        return out

    def _reactionMechanismParamsForSave(self) -> dict:
        """Map the mechanism-source selector to reactionMechanism params.
        'file'/'chemkin' → mode='none' (the reactions come from a copied or
        converted file, so the ReactionMechanism writer must stay disabled)."""
        src = self._mechanismSourceCombo.currentData()
        if src == 'reactionList':
            return {'mode': 'reactionList', 'targetFile': 'reactions'}
        if src == 'singleReaction':
            return {'mode': 'singleReaction', 'targetFile': 'reaction',
                    'singleReactionEquation': self._singleReactionEdit.text().strip()}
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
            self._mixtureCombo.setCurrentIndex(0)

        idx = self._inputModeCombo.findData(params.get('compositionInputMode', 'massFraction'))
        if idx >= 0:
            self._inputModeCombo.setCurrentIndex(idx)
        self._normalizeCb.setChecked(params.get('normalizeFractions', True))

        idx = self._diffusionModelCombo.findData(params.get('diffusionModel', 'FickianFourier'))
        if idx >= 0:
            self._diffusionModelCombo.setCurrentIndex(idx)
        self._mixtureDiffCb.setChecked(params.get('mixtureDiffusionCoefficients', True))
        self._thermalDiffCb.setChecked(params.get('thermalDiffusion', False))
        self._schmidtEdit.setText(str(params.get('turbulentSchmidtNumber', 0.7)))

        # Load thermophysical transport V1 fields
        transport_mode = params.get('thermophysicalTransportMode', 'openfoamDefault')
        idx = self._transportModeCombo.findData(transport_mode)
        if idx >= 0:
            self._transportModeCombo.setCurrentIndex(idx)
        transport_model = params.get('thermophysicalTransportModel', 'unityLewisEddyDiffusivity')
        idx = self._transportModelCombo.findData(transport_model)
        if idx >= 0:
            self._transportModelCombo.setCurrentIndex(idx)
        self._prtEdit.setText(str(params.get('Prt', 0.85)))
        self._sctEdit.setText(str(params.get('Sct', 0.7)))
        self._transportModeChanged(self._transportModeCombo.currentIndex())

        self._mixtureChanged(self._mixtureCombo.currentIndex())
        self._diffusionModelChanged(self._diffusionModelCombo.currentIndex())

        db = coredb.CoreDB()
        model_val = db.getValue('/models/combustionModels/model') or 'off'
        self._setComboByData(self._combCombo, model_val)
        
        self._cmixEdit.setText(db.getValue('/models/combustionModels/pasr/Cmix') or '0.01')
        self._setComboByData(self._edcVersionCombo, db.getValue('/models/combustionModels/edc/version') or 'v2016')
        self._c1Edit.setText(db.getValue('/models/combustionModels/edc/C1') or '0.05774')
        self._c2Edit.setText(db.getValue('/models/combustionModels/edc/C2') or '0.5')
        self._infFastCEdit.setText(db.getValue('/models/combustionModels/infinitelyFastChemistry/C') or '1.0')
        self._combChanged(self._combCombo.currentIndex())

        chem = SpeciesCombustionModelDB.getChemistryParams()
        self._chemEnabledCb.setChecked(chem.get('enabled', False))
        self._chemSolverEdit.setText(chem.get('solver', 'ode'))
        self._chemMethodEdit.setText(chem.get('method', 'chemistryModel'))
        self._chemInitialStepEdit.setText(str(chem.get('initialChemicalTimeStep', 1e-7)))
        self._chemMaxStepEdit.setText(str(chem.get('maxChemicalTimeStep', 1e-4)))
        self._chemLogCb.setChecked(chem.get('log', False))
        self._chemCpuLoadCb.setChecked(chem.get('cpuLoad', False))
        idx = self._chemJacobianCombo.findData(chem.get('jacobian', 'fast'))
        if idx >= 0:
            self._chemJacobianCombo.setCurrentIndex(idx)
        # ODE overrides: show only when explicitly stored (blank = default).
        self._chemOdeSolverEdit.setText(str(chem.get('odeSolver') or ''))
        self._chemOdeRelTolEdit.setText(str(chem.get('odeRelTol') or ''))
        self._chemOdeAbsTolEdit.setText(str(chem.get('odeAbsTol') or ''))

        ck = SpeciesCombustionModelDB.getChemkinParams()
        self._chemkinChemEdit.setText(ck.get('chemFile', ''))
        self._chemkinThermoEdit.setText(ck.get('thermoFile', ''))
        self._chemkinTransportEdit.setText(ck.get('transportFile', ''))
        self._chemkinReactionsTarget.setText(ck.get('generatedReactionsTarget', 'reactions'))
        self._chemkinThermoTarget.setText(ck.get('generatedThermoTarget', 'speciesThermo'))
        self._chemkinConvertCb.setChecked(ck.get('convertOnGenerate', True))
        self._updateChemkinPreview()

        self._loadReactionList(SpeciesCombustionModelDB.getReactionList())

        # Restore the reaction-mechanism source selector from the stored mode.
        # mode='none' means the mechanism comes from a file: pick CHEMKIN if
        # chemkin files are configured, otherwise the external reactions file.
        mech = SpeciesCombustionModelDB.getReactionMechanismParams()
        self._singleReactionEdit.setText(mech.get('singleReactionEquation', ''))
        mode = mech.get('mode', 'none')
        if mode in ('reactionList', 'singleReaction', 'externalOpenFOAM'):
            source = mode
        elif ck.get('chemFile'):
            source = 'chemkin'
        else:
            source = 'externalOpenFOAM'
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
        self._setComboByData(self._premixedXiProfile, pre.get('xiProfile', 'standard'))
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
        self._thermoFileEdit.setText(ext_files.get('thermoData', {}).get('src', ''))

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
        # Preview-only persist (runs inside coredb.temp_snapshot()). Pass an
        # explicit db to every setter so we don't hit the deprecated db=None
        # branch (which warns and re-opens CoreDB) and writes stay consistent.
        db = coredb.CoreDB()
        workflow = self._getActiveWorkflowType()
        SpeciesCombustionModelDB.setWorkflowType(workflow, db=db)

        reactions_path = self._reactionsFileEdit.text().strip()
        if reactions_path:
            SpeciesCombustionModelDB.setExternalDataFile('reactions', reactions_path, db=db)
        else:
            SpeciesCombustionModelDB.removeExternalDataFile('reactions', db=db)
        thermo_path = self._thermoFileEdit.text().strip()
        if thermo_path:
            SpeciesCombustionModelDB.setExternalDataFile('thermoData', thermo_path, db=db)
        else:
            SpeciesCombustionModelDB.removeExternalDataFile('thermoData', db=db)

        mixture_mid = self._mixtureCombo.currentData()
        transport_params = {
            'enabled': workflow != 'off',
            'mixtureMaterial': mixture_mid,
            'fieldNaming': 'Y.<species>',
            'defaultSpecies': self._defaultSpeciesCombo.currentText(),
            'defaultSpeciesCalculated': self._defaultSpeciesCalculatedCb.isChecked(),
            'compositionInputMode': self._inputModeCombo.currentData(),
            'normalizeFractions': self._normalizeCb.isChecked(),
            'diffusionModel': self._diffusionModelCombo.currentData(),
            'mixtureDiffusionCoefficients': self._mixtureDiffCb.isChecked(),
            'thermalDiffusion': self._thermalDiffCb.isChecked(),
            'turbulentSchmidtNumber': float(self._schmidtEdit.text() or "0.7"),
            'thermophysicalTransportMode': self._transportModeCombo.currentData(),
            'thermophysicalTransportModel': self._transportModelCombo.currentData(),
            'Prt': float(self._prtEdit.text() or "0.85"),
            'Sct': float(self._sctEdit.text() or "0.7"),
        }
        SpeciesCombustionModelDB.setSpeciesTransportParams(transport_params, db=db)

        diff_model = self._diffusionModelCombo.currentData()
        if diff_model == "FickianFourier":
            diffs = {}
            thermal = {}
            for row in range(self._diffTable.rowCount()):
                name = self._diffTable.item(row, 0).text()
                diffs[name] = float(self._diffTable.item(row, 1).text() or "1.2e-5")
                thermal[name] = float(self._diffTable.item(row, 2).text() or "0.0")
            SpeciesCombustionModelDB.setSpeciesDiffusivities(diffs, db=db)
            SpeciesCombustionModelDB.setThermalDiffusivities(thermal, db=db)
        elif diff_model == "MaxwellStefanFourier":
            pairs = {}
            for row in range(self._diffTable.rowCount()):
                pair_str = self._diffTable.item(row, 0).text()
                pairs[pair_str] = float(self._diffTable.item(row, 1).text() or "1.1e-5")
            SpeciesCombustionModelDB.setBinaryPairDiffusivities(pairs, db=db)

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
                elif target == "constant/speciesThermo":
                    from foamflow.openfoam.constant.species_thermo import SpeciesThermo
                    writer = SpeciesThermo(self._rname)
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
        warnings = []

        mixture = self._mixtureCombo.currentData()
        if not mixture:
            errors.append(self.tr("Error: Workflow is active but no mixture material is selected."))
        else:
            species = MaterialDB.getSpecies(mixture)
            if len(species) < 2:
                errors.append(self.tr("Error: Mixture must contain at least 2 species for transport calculations."))

        default_sp = self._defaultSpeciesCombo.currentText()
        if not default_sp:
            errors.append(self.tr("Error: No valid default balancing species selected."))

        # Thermophysical transport checks
        transport_mode = self._transportModeCombo.currentData()
        if transport_mode == 'explicit':
            model = self._transportModelCombo.currentData()
            valid_models = {'unityLewisEddyDiffusivity', 'nonUnityLewisEddyDiffusivity',
                           'FickianFourier', 'FickianEddyDiffusivity', 'MaxwellStefanFourier'}
            if model not in valid_models:
                errors.append(self.tr(f"Error: Invalid explicit transport model '{model}'."))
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

        diff_model = self._diffusionModelCombo.currentData()
        if diff_model == 'MaxwellStefanFourier':
            if self._diffTable.rowCount() < 1:
                errors.append(self.tr("Error: Maxwell-Stefan requires binary pair diffusivities for all species pairs."))

        if workflow in ('reactingMulticomponent', 'zoneCombustion'):
            reactions_path = self._reactionsFileEdit.text().strip()
            if reactions_path:
                from pathlib import Path
                if not Path(reactions_path).is_file():
                    errors.append(self.tr(f"Error: Reactions file not found: {reactions_path}"))
            else:
                warnings.append(self.tr(
                    "Warning: No reaction mechanism file specified. "
                    "chemistryProperties will contain an empty reactions block."))

        thermo_path = self._thermoFileEdit.text().strip()
        if thermo_path:
            from pathlib import Path
            if not Path(thermo_path).is_file():
                errors.append(self.tr(f"Error: Thermo data file not found: {thermo_path}"))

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
                    self.tr(f'The {mixtureType} mixture needs a positive '
                            f'Stoichiometric AFR. v13 reads '
                            f'stoichiometricAirFuelMassRatio for every '
                            f'mixture that is not homogeneous, and the case '
                            f'aborts at thermophysical construction without '
                            f'it. Enter the ratio, or choose the '
                            f'homogeneous mixture type.'))
                return

        try:
            with coredb.CoreDB() as db:
                SpeciesCombustionModelDB.setWorkflowType(workflow, db=db)

                if workflow != 'off':
                    db.setValue(ModelsDB.SPECIES_MODELS_XPATH, 'on')
                else:
                    db.setValue(ModelsDB.SPECIES_MODELS_XPATH, 'off')

                transport_params = {
                    'enabled': workflow != 'off',
                    'mixtureMaterial': mixture_mid,
                    'fieldNaming': 'Y.<species>',
                    'defaultSpecies': self._defaultSpeciesCombo.currentText(),
                    'defaultSpeciesCalculated': self._defaultSpeciesCalculatedCb.isChecked(),
                    'compositionInputMode': self._inputModeCombo.currentData(),
                    'normalizeFractions': self._normalizeCb.isChecked(),
                    'diffusionModel': self._diffusionModelCombo.currentData(),
                    'mixtureDiffusionCoefficients': self._mixtureDiffCb.isChecked(),
                    'thermalDiffusion': self._thermalDiffCb.isChecked(),
                    'turbulentSchmidtNumber': float(self._schmidtEdit.text() or "0.7"),
                    'thermophysicalTransportMode': self._transportModeCombo.currentData(),
                    'thermophysicalTransportModel': self._transportModelCombo.currentData(),
                    'Prt': float(self._prtEdit.text() or "0.85"),
                    'Sct': float(self._sctEdit.text() or "0.7"),
                }
                SpeciesCombustionModelDB.setSpeciesTransportParams(transport_params, db=db)

                diff_model = self._diffusionModelCombo.currentData()
                if diff_model == "FickianFourier":
                    diffs = {}
                    thermal = {}
                    for row in range(self._diffTable.rowCount()):
                        name = self._diffTable.item(row, 0).text()
                        diffs[name] = float(self._diffTable.item(row, 1).text() or "1.2e-5")
                        thermal[name] = float(self._diffTable.item(row, 2).text() or "0.0")
                    SpeciesCombustionModelDB.setSpeciesDiffusivities(diffs, db=db)
                    SpeciesCombustionModelDB.setThermalDiffusivities(thermal, db=db)
                elif diff_model == "MaxwellStefanFourier":
                    pairs = {}
                    for row in range(self._diffTable.rowCount()):
                        pair_str = self._diffTable.item(row, 0).text()
                        pairs[pair_str] = float(self._diffTable.item(row, 1).text() or "1.1e-5")
                    SpeciesCombustionModelDB.setBinaryPairDiffusivities(pairs, db=db)

                species = MaterialDB.getSpecies(mixture_mid)
                species_mids = list(species.keys())
                for row in range(self._boundariesTable.rowCount()):
                    bcid = self._boundariesTable.item(row, 0).data(Qt.UserRole)
                    xpath = BoundaryDB.getXPath(bcid)
                    col = 2
                    for smid in species_mids:
                        val = self._boundariesTable.item(row, col).text()
                        db.setValue(f'{xpath}/species/mixture[mid="{mixture_mid}"]/specie[mid="{smid}"]/value', val)
                        col += 1

                for row in range(self._mixtureSpeciesTable.rowCount()):
                    sname = self._mixtureSpeciesTable.item(row, 0).text()
                    smid = [k for k, v in species.items() if v == sname][0]
                    val = self._mixtureSpeciesTable.item(row, 1).text()
                    db.setValue(
                        f'/regions/region[name="{self._rname}"]/initialization/initialValues/species/mixture[mid="{mixture_mid}"]/specie[mid="{smid}"]/value',
                        val
                    )

                comb_val = self._combCombo.currentData()
                db.setValue('/models/combustionModels/model', comb_val)
                db.setValue('/models/combustionModels/pasr/Cmix', self._cmixEdit.text())
                db.setValue('/models/combustionModels/edc/version', self._edcVersionCombo.currentText())
                db.setValue('/models/combustionModels/edc/C1', self._c1Edit.text())
                db.setValue('/models/combustionModels/edc/C2', self._c2Edit.text())
                db.setValue('/models/combustionModels/infinitelyFastChemistry/C', self._infFastCEdit.text())

                chem_params = {
                    'enabled': self._chemEnabledCb.isChecked(),
                    'solver': self._chemSolverEdit.text(),
                    'method': self._chemMethodEdit.text(),
                    'initialChemicalTimeStep': float(self._chemInitialStepEdit.text() or "1e-7"),
                    'maxChemicalTimeStep': float(self._chemMaxStepEdit.text() or "1e-4"),
                    'log': self._chemLogCb.isChecked(),
                    'cpuLoad': self._chemCpuLoadCb.isChecked(),
                    'jacobian': self._chemJacobianCombo.currentData()
                }
                # ODE integrator overrides — only persisted when set (blank keeps
                # the OpenFOAM defaults Rosenbrock34 / 1e-7 / 1e-12).
                for key, edit in (('odeSolver', self._chemOdeSolverEdit),
                                  ('odeRelTol', self._chemOdeRelTolEdit),
                                  ('odeAbsTol', self._chemOdeAbsTolEdit)):
                    txt = edit.text().strip()
                    if txt:
                        chem_params[key] = txt
                SpeciesCombustionModelDB.setChemistryParams(chem_params, db=db)
                SpeciesCombustionModelDB.setChemkinParams(self._chemkinParams(), db=db)
                SpeciesCombustionModelDB.setReactionList(self._collectReactionList(), db=db)

                # Drive reactionMechanism/mode from the source selector. Without
                # this the writer stays at mode='none' and the ReactionMechanism
                # writer is never registered, so authored reactions never reach
                # the case (the core bug this fixes).
                SpeciesCombustionModelDB.setReactionMechanismParams(
                    self._reactionMechanismParamsForSave(), db=db)

                def _f(edit, default):
                    try:
                        return float(edit.text())
                    except (ValueError, TypeError):
                        return default

                pre_params = {
                    'enabled': workflow == 'premixedXi',
                    'xiProfile': self._premixedXiProfile.currentData(),
                    'fuel': self._premixedFuelEdit.text(),
                    'oxidizer': self._premixedOxidizerEdit.text(),
                    'equivalenceRatio': float(self._premixedEqRatioEdit.text() or "1.0"),
                    'xiModel': self._premixedXiModel.currentData(),
                    'suModel': self._premixedSuModel.currentData(),
                    'xiEqModel': self._premixedXiEqModel.currentData(),
                    'flameSpeedCorrelation': self._premixedCorrelation.currentData(),
                    'sigmaExt': _f(self._premixedSigmaExt, 100.0),
                    'raviPetersenCoeffs': self._premixedRaviPetersenCoeffs.toPlainText().strip(),
                    'constantSu': _f(self._premixedConstantSu, 0.4),
                    'xiCoeff': _f(self._premixedXiCoeff, 0.62),
                    'xiShapeCoeff': _f(self._premixedXiShapeCoeff, 1.0),
                    'uPrimeCoeff': _f(self._premixedUPrimeCoeff, 1.0),
                    'gulders': {k: _f(e, 0.0) for k, e in self._premixedGulders.items()},
                    'fields': {k: cb.isChecked() for k, cb in self._premixedFields.items()}
                }
                SpeciesCombustionModelDB.setPremixedXiParams(pre_params, db=db)
                SpeciesCombustionModelDB.setIgnitionSites(self._collectIgnitionSites(), db=db)

                # v44: category-based mixture composition
                SpeciesCombustionModelDB.setMixtureType(
                    self._premixedMixtureType.currentData() or 'homogeneous', db)
                try:
                    SpeciesCombustionModelDB.setStoichiometricAFR(
                        float(self._premixedAFR.text() or "0"), db)
                except ValueError:
                    pass
                roles_map = {}
                for i in range(self._premixedRolesTable.rowCount()):
                    role_item = self._premixedRolesTable.item(i, 0)
                    combo = self._premixedRolesTable.cellWidget(i, 1)
                    if role_item is not None and combo is not None and combo.currentData():
                        roles_map[role_item.text()] = combo.currentData()
                SpeciesCombustionModelDB.setMixtureRoles(roles_map, db)

                db.setValue('/models/combustionModels/zoneCombustion/cellZone', self._zoneCellZoneEdit.text())
                db.setValue('/models/combustionModels/zoneCombustion/model', self._zoneChildModelCombo.currentText())

                # Solver-family predicates are recomputed after the workflow
                # selections above have been written into this transaction.
                self._xiIgnitionEditor.save(db)
                self._zeroDReactorEditor.save(db)

                reactions_path = self._reactionsFileEdit.text().strip()
                if reactions_path:
                    SpeciesCombustionModelDB.setExternalDataFile('reactions', reactions_path, db=db)
                else:
                    SpeciesCombustionModelDB.removeExternalDataFile('reactions', db=db)

                thermo_path = self._thermoFileEdit.text().strip()
                if thermo_path:
                    SpeciesCombustionModelDB.setExternalDataFile('thermoData', thermo_path, db=db)
                else:
                    SpeciesCombustionModelDB.removeExternalDataFile('thermoData', db=db)

                secondaries = []
                RegionDB.updateMaterials(self._rname, mixture_mid, secondaries)

            # Warn (don't block) if inline reaction rows had non-numeric
            # A/beta/Ta and were dropped from the saved mechanism.
            dropped = getattr(self, '_droppedReactionRows', 0)
            if dropped and self._mechanismSourceCombo.currentData() == 'reactionList':
                QMessageBox.warning(
                    self, self.tr("Reactions Skipped"),
                    self.tr(f"{dropped} reaction row(s) had non-numeric A/beta/Ta "
                            f"and were not saved. Check those cells."))

            super().accept()
        except Exception as e:
            QMessageBox.warning(self, self.tr("Save Error"), self.tr(f"Failed to persist species & combustion settings: {e}"))
