#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
from typing import cast
from PySide6.QtWidgets import QFormLayout, QFrame, QLabel
from PySide6.QtGui import QDoubleValidator
import qasync

from foamflow.base.base import Function1Scalar
from foamflow.base.constants import Function1Type
from foamflow.view.setup.materials.thermos_dialog import thermosAdmitted
from foamflow.base.material.material import Phase, MaterialType, SpecificHeatSpecification, DensitySpecification, TransportSpecification
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb, libdb
from foamflow.coredb.configurations import ConfigurationException
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.view.setup.materials.thermos_dialog import ThermosDialog
from foamflow.view.setup.input_refused import InputRefused
from foamflow.view.widgets.number_input_dialog import PolynomialDialog
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow_core.qt_utils import allDirectChildrenAreHidden
from widgets.async_message_box import AsyncMessageBox
from .tabulated_properties_widget import TabulatedPropertiesWidget

from .material_dialog_ui import Ui_MaterialDialog
from .janaf_dialog import JanafDialog
from .viscosity_carreau_dialog import ViscosityCarreauDialog
from .viscosity_cross_dialog import ViscosityCrossDialog
from .viscosity_herschel_bulkley_dialog import ViscosityHerschelBulkleyDialog
from .viscosity_non_newtonian_power_law_dialog import ViscosityNonNewtonianPowerLawDialog
from .viscosity_casson_dialog import ViscosityCassonDialog
from .viscosity_strain_rate_function_dialog import ViscosityStrainRateFunctionDialog
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle


def _freshSpecificHeatCache():
    """FF-0019. See `_freshViscosityCache`; this pair diverges the same way."""
    return {spec: None for spec in SpecificHeatSpecification}


def _freshViscosityCache():
    """An empty editor cache, derived from the enum rather than restated.

    FF-0019. `__init__` and `_resetToDefaults` each wrote this dict out by
    hand, and when CASSON and STRAIN_RATE_FUNCTION were added only the first
    literal was extended. `_resetToDefaults` reassigns the whole dict, so after
    a *Reset to Saved Values* those two keys were GONE, not stale -- and the
    three consumers index the dict without `.get`, one of them inside an
    `@qasync.asyncSlot` whose only handlers are `ConfigurationException` and
    `CancelledError`. The KeyError matched neither and escaped the coroutine:
    the user pressed Edit or OK on a Casson liquid and nothing happened at all.
    Building from the enum cannot fall out of step, and it also closes the
    latent hole at TABLE, which reached the same unguarded lookup.
    """
    return {spec: None for spec in TransportSpecification}


def stressModelApplies() -> bool:
    """FA-RL1-17: a single-phase RAS / LES case never reads the laminar
    sub-dictionary the stress model is written to (momentumTransportModel
    selects one simulationType); multiphase phases carry their own."""
    try:
        if ModelsDB.anyMultiphaseRegion():
            return True
        return TurbulenceModelsDB.getModel() in (TurbulenceModel.LAMINAR, TurbulenceModel.INVISCID)
    except Exception:  # noqa: BLE001 - no case loaded: keep the row
        return True


class MaterialDialog(ResizableDialog):
    def __init__(self, parent, mid: str):
        super().__init__(parent)
        self._ui = Ui_MaterialDialog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(650, 550)

        # P2-G: Validators and tooltips for material property fields
        _pos_validator = QDoubleValidator(0.0, 1e30, 10, self)
        _any_validator = QDoubleValidator(-1e30, 1e30, 10, self)
        for field, tip, validator in [
            (self._ui.constantDensity, self.tr('Constant density (kg/m³)'), _pos_validator),
            (self._ui.constantSpecificHeat, self.tr('Constant specific heat capacity Cp (J/(kg·K))'), _pos_validator),
            (self._ui.viscosityConstant, self.tr('Dynamic viscosity μ (Pa·s)'), _pos_validator),
            (self._ui.thermalConductivityConstant, self.tr('Thermal conductivity κ (W/(m·K))'), _pos_validator),
            (self._ui.molecularWeight, self.tr('Molecular weight M (kg/kmol)'), _pos_validator),
            (self._ui.criticalTemperature, self.tr('Critical temperature Tc (K)'), _pos_validator),
            (self._ui.criticalPressure, self.tr('Critical pressure Pc (Pa)'), _pos_validator),
            (self._ui.criticalSpecificVolume, self.tr('Critical specific volume Vc (m³/kg)'), _pos_validator),
            (self._ui.acentricFactor, self.tr('Acentric factor ω (dimensionless)'), _any_validator),
            (self._ui.tripleTemperature, self.tr('Triple point temperature (K)'), _pos_validator),
            (self._ui.triplePressure, self.tr('Triple point pressure (Pa)'), _pos_validator),
            (self._ui.standardStateEnthalpy, self.tr('Standard state enthalpy Hf (J/kg)'), _any_validator),
            (self._ui.referenceTemperature, self.tr('Reference temperature Tref (K)'), _pos_validator),
        ]:
            field.setToolTip(tip)
            field.setValidator(QDoubleValidator(validator.bottom(), validator.top(), validator.decimals(), self))

        # --- Step 1: Add section headers to visually group property sections ---
        def _addSectionHeader(layout, text, insert_index):
            """Add a bold section header label at the given layout index."""
            lbl = QLabel(f'<b>{text}</b>')
            themedStyle(lbl, lambda: f'color: {status_colors.muted()}; padding-top: 6px; padding-bottom: 2px;')
            sep = QFrame()
            sep.setFrameShape(QFrame.Shape.HLine)
            sep.setFrameShadow(QFrame.Shadow.Sunken)
            layout.insertWidget(insert_index, sep)
            layout.insertWidget(insert_index, lbl)

        # Headers inside dialogContents (verticalLayout_3)
        # Original order: widget(0), groupBox(1), specificHeatGroup(2), transportGroup(3)
        # Insert from bottom to top to avoid index shifting
        contents_layout = self._ui.dialogContents.layout()
        _addSectionHeader(contents_layout, self.tr('Transport'), 3)
        _addSectionHeader(contents_layout, self.tr('Thermodynamics'), 2)
        _addSectionHeader(contents_layout, self.tr('Equation of State / Density'), 1)

        # P1-E: Programmatic QScrollArea wrapping for MaterialDialog
        from PySide6.QtWidgets import QScrollArea, QWidget, QVBoxLayout
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        
        scrollContent = QWidget()
        scrollLayout = QVBoxLayout(scrollContent)
        scrollLayout.setContentsMargins(0, 0, 0, 0)
        
        # Remove from outer layout
        outer_layout = self.layout()
        outer_layout.removeWidget(self._ui.dialogContents)
        outer_layout.removeWidget(self._ui.otherPropertiesContainer)
        
        # Add to scroll layout
        scrollLayout.addWidget(self._ui.dialogContents)
        _addSectionHeader(scrollLayout, self.tr('Other Properties'), scrollLayout.count())
        scrollLayout.addWidget(self._ui.otherPropertiesContainer)
        
        scroll.setWidget(scrollContent)
        outer_layout.insertWidget(0, scroll)

        self._mid: str = mid
        self._xpath = MaterialDB.getXPath(mid)
        self._name = None
        self._type = MaterialDB.getType(self._mid)

        from PySide6.QtWidgets import QLineEdit
        self._openfoamNameEdit = QLineEdit(self)
        self._openfoamNameEdit.setObjectName('openfoamNameEdit')
        self._openfoamNameEdit.setPlaceholderText(self.tr('(derived from material name)'))
        self._openfoamNameEdit.setToolTip(self.tr(
            'Override the OpenFOAM phase/field token used in file names like '
            'alpha.<phase>, U.<phase>, physicalProperties.<phase>.\n'
            'Leave blank to auto-derive from the material display name.'))
        name_form = cast(QFormLayout, self._ui.widget.layout())
        name_form.addRow(self.tr('OpenFOAM Name'), self._openfoamNameEdit)
        is_multiphase = ModelsDB.anyMultiphaseRegion()
        name_form.setRowVisible(self._openfoamNameEdit, is_multiphase)
        db = coredb.CoreDB()
        self._phase = Phase(db.getValue(self._xpath + '/phase'))
        self._polynomialDensity = None
        self._specificHeats = _freshSpecificHeatCache()
        self._polynomialThermalConductivity = None
        self._polynomialDialog = None
        self._viscosities = _freshViscosityCache()

        from foamflow.coredb.general_db import GeneralDB
        energyOn = ModelsDB.isEnergyModelOn()
        isCompressible = GeneralDB.isCompressible()

        layout = cast(QFormLayout, self._ui.otherProperties.layout())

        layout.setRowVisible(self._ui.molecularWeight, energyOn or isCompressible)
        layout.setRowVisible(self._ui.criticalTemperature, self._phase != Phase.SOLID)
        layout.setRowVisible(self._ui.criticalPressure, self._phase    != Phase.SOLID)
        layout.setRowVisible(self._ui.criticalSpecificVolume, self._phase != Phase.SOLID)
        layout.setRowVisible(self._ui.acentricFactor, self._phase      != Phase.SOLID)
        layout.setRowVisible(self._ui.tripleTemperature, self._phase   != Phase.SOLID)
        layout.setRowVisible(self._ui.triplePressure, self._phase      != Phase.SOLID)

        layout.setRowVisible(self._ui.standardStateEnthalpy, self._phase != Phase.SOLID and energyOn)
        layout.setRowVisible(self._ui.referenceTemperature, self._phase  != Phase.SOLID and energyOn)

        # LWB-118 (t188 steamInjection): v13 hConstThermo / eConstThermo read
        # hsRef / esRef (default 0) at Tref; they carry the latent heat of a
        # phase-change pair. Blank = absent = v13's 0.
        from PySide6.QtWidgets import QLineEdit as _QLineEdit
        self._hsRefEdit = _QLineEdit(self)
        self._hsRefEdit.setObjectName('hsRefEdit')
        self._hsRefEdit.setToolTip(self.tr(
            'Reference sensible enthalpy hsRef at Tref (J/kg), written for hConst '
            '(enthalpy energy form). Blank = 0.'))
        self._esRefEdit = _QLineEdit(self)
        self._esRefEdit.setObjectName('esRefEdit')
        self._esRefEdit.setToolTip(self.tr(
            'Reference sensible internal energy esRef at Tref (J/kg), written for '
            'eConst (internal-energy form). Blank = 0.'))
        for _edit in (self._hsRefEdit, self._esRefEdit):
            _edit.setValidator(QDoubleValidator(-1e30, 1e30, 10, self))
        _row = layout.getWidgetPosition(self._ui.referenceTemperature)[0]
        layout.insertRow(_row + 1, self.tr('Reference Enthalpy hsRef [J/kg]'), self._hsRefEdit)
        layout.insertRow(_row + 2, self.tr('Reference Internal Energy esRef [J/kg]'), self._esRefEdit)
        layout.setRowVisible(self._hsRefEdit, self._phase != Phase.SOLID and energyOn)
        layout.setRowVisible(self._esRefEdit, self._phase != Phase.SOLID and energyOn)

        layout.setRowVisible(self._ui.saturationPressure, self._phase  == Phase.LIQUID and energyOn)
        layout.setRowVisible(self._ui.enthalpyOfVaporization, self._phase == Phase.LIQUID and energyOn)
        layout.setRowVisible(self._ui.boilingTemperature, self._phase  == Phase.LIQUID and energyOn)
        layout.setRowVisible(self._ui.dropletSurfaceTension, self._phase  == Phase.LIQUID)

        layout.setRowVisible(self._ui.emissivity, False)  # hide until Radiation is implemented

        # Expose thermoType header and energy form selectors
        from PySide6.QtWidgets import QComboBox
        self._thermoTypeCombo = QComboBox(self)
        self._thermoTypeCombo.setObjectName('thermoTypeCombo')
        self._thermoTypeCombo.addItems(['heRhoThermo', 'hePsiThermo'])
        self._energyCombo = QComboBox(self)
        self._energyCombo.setObjectName('energyCombo')
        self._energyCombo.addItems(list(V13_ENERGY_FORMS))  # FA-RG2-1
        # GAP-V02-10/11/16: fluidThermo / psiuMulticomponentThermo codeTemplate energies (fluidThermo:28-34)
        self._energyCombo.addItems(['absoluteEnthalpy', 'absoluteInternalEnergy'])

        self._chemicalFormulaEdit = QLineEdit(self)
        self._chemicalFormulaEdit.setObjectName('chemicalFormulaEdit')
        self._chemicalFormulaEdit.setToolTip(self.tr(
            'Chemical formula (e.g. C7H16) used for species naming in '
            'multicomponent mixtures.'))
        layout.addRow(self.tr('Chemical Formula'), self._chemicalFormulaEdit)

        # GG-173/GG-329: per-specie element counts ("C 1 H 4"), written as the
        # `elements {}` block TDAC reads (v13 multicomponentMixture.C:79-94).
        self._elementsEdit = QLineEdit(self)
        self._elementsEdit.setObjectName('elementsEdit')
        self._elementsEdit.setToolTip(self.tr(
            'Element counts of this specie as "element count" pairs, e.g. C 1 H 4. '
            'Written as the elements {} block (used by TDAC reduction). Blank = not written.'))
        layout.addRow(self.tr('Elements'), self._elementsEdit)
        layout.setRowVisible(self._elementsEdit, self._type == MaterialType.SPECIE)

        # GG-177: explicit Prandtl number for constant transport (as Sutherland has).
        self._constantPrandtlEdit = QLineEdit(self)
        self._constantPrandtlEdit.setObjectName('constantPrandtlEdit')
        self._constantPrandtlEdit.setValidator(QDoubleValidator(0.0, 1e30, 10, self))
        self._constantPrandtlEdit.setToolTip(self.tr(
            'Prandtl number written for constant transport. Blank = derived as '
            'Cp*mu/kappa from the specific heat and conductivity.'))
        layout.addRow(self.tr('Prandtl Number (constant transport)'), self._constantPrandtlEdit)

        self._thermoPropertiesCombo = QComboBox(self)
        self._thermoPropertiesCombo.setObjectName('thermoPropertiesCombo')
        self._thermoPropertiesCombo.addItem(self.tr('(default)'), '')
        self._thermoPropertiesCombo.addItem('liquid', 'liquid')
        self._thermoPropertiesCombo.setToolTip(self.tr(
            'thermoType properties entry (liquid-package opt-in).'))
        layout.addRow(self.tr('Thermo Package'), self._thermoTypeCombo)
        layout.addRow(self.tr('Energy Form'), self._energyCombo)
        layout.addRow(self.tr('Thermo Properties'), self._thermoPropertiesCombo)

        layout.setRowVisible(self._thermoTypeCombo, self._phase != Phase.SOLID and energyOn)
        layout.setRowVisible(self._energyCombo, self._phase != Phase.SOLID and energyOn)
        layout.setRowVisible(self._thermoPropertiesCombo, self._phase != Phase.SOLID and energyOn)

        # rPolynomial density coefficients C (5 values, reciprocal polynomial)
        self._rPolynomialCEdit = QLineEdit(self)
        self._rPolynomialCEdit.setObjectName('rPolynomialCEdit')
        self._rPolynomialCEdit.setToolTip(self.tr(
            'rPolynomial density coefficients C (5 space-separated values): '
            '1/rho = C0 + C1*T + C2*T^2 + C3*p + C4*p*T'))
        layout.addRow(self.tr('rPolynomial Density C'), self._rPolynomialCEdit)
        layout.setRowVisible(self._rPolynomialCEdit, self._phase != Phase.SOLID)

        # --- Per-phase laminar stress model (viscoelastic / generalised Newtonian) ---
        # Lets a (phase) material use Maxwell/Giesekus or a generalised-Newtonian
        # stress model. Drives constant/momentumTransport[.<phase>] and, for
        # viscoelastic models, the sigma.<phase> extra-stress field.
        from foamflow.openfoam.v13.stress_model_registry import StressModelRegistry
        self._stressRegistry = StressModelRegistry.instance()
        self._stressModelCombo = QComboBox(self)
        self._stressModelCombo.setObjectName('stressModelCombo')
        for entry in self._stressRegistry.all():
            self._stressModelCombo.addItem(entry.label, entry.key)
        self._nuMEdit = QLineEdit(self)
        self._nuMEdit.setObjectName('nuMEdit')
        self._nuMEdit.setValidator(QDoubleValidator(0.0, 1e30, 10, self))
        self._nuMEdit.setToolTip(self.tr('Polymer kinematic viscosity nuM (m²/s)'))
        self._lambdaEdit = QLineEdit(self)
        self._lambdaEdit.setObjectName('lambdaEdit')
        self._lambdaEdit.setValidator(QDoubleValidator(0.0, 1e30, 10, self))
        self._lambdaEdit.setToolTip(self.tr('Relaxation time lambda (s)'))
        self._alphaGEdit = QLineEdit(self)
        self._alphaGEdit.setObjectName('alphaGEdit')
        self._alphaGEdit.setValidator(QDoubleValidator(0.0, 1.0, 10, self))
        self._alphaGEdit.setToolTip(self.tr('Giesekus mobility coefficient alphaG (-)'))
        # MOD-001 / MOD-002 / MOD-012 / MA-025: PTT epsilon, multi-mode list,
        # lambdaThixotropic residualAlpha and sigmay (empty = not written).
        self._epsilonPTTEdit = QLineEdit(self)
        self._epsilonPTTEdit.setObjectName('epsilonPTTEdit')
        self._epsilonPTTEdit.setValidator(QDoubleValidator(0.0, 1e30, 10, self))
        self._epsilonPTTEdit.setToolTip(self.tr('PTT extensibility parameter epsilon (-)'))
        self._modesEdit = QLineEdit(self)
        self._modesEdit.setObjectName('viscoelasticModesEdit')
        self._modesEdit.setPlaceholderText(self.tr('single mode'))
        self._modesEdit.setToolTip(self.tr(
            'Multi-mode list, one mode per entry separated by ";": '
            'lambda[:alphaG|epsilon], e.g. 0.01:0.05; 0.04:0.2. '
            'Empty = the single mode above (v13 "modes" list).'))
        self._residualAlphaEdit = QLineEdit(self)
        self._residualAlphaEdit.setObjectName('thixotropicResidualAlphaEdit')
        self._residualAlphaEdit.setPlaceholderText(self.tr('1e-6 (v13 default)'))
        self._residualAlphaEdit.setValidator(QDoubleValidator(0.0, 1e30, 10, self))
        self._sigmayEdit = QLineEdit(self)
        self._sigmayEdit.setObjectName('thixotropicSigmayEdit')
        self._sigmayEdit.setPlaceholderText(self.tr('off (not Bingham)'))
        self._sigmayEdit.setValidator(QDoubleValidator(0.0, 1e30, 10, self))
        self._sigmayEdit.setToolTip(self.tr('Yield stress sigmay (m²/s²); setting it switches the Bingham-plastic branch on.'))
        layout.addRow(self.tr('Stress Model'), self._stressModelCombo)
        # MA-016: the phase's own RAS/LES model under incompressibleVoF
        # twoPhaseTransport (phaseIncompressible: kEpsilon, kOmegaSST, Smagorinsky,
        # kEqn). Only a Newtonian (Stokes) phase carries one. AUD-013: the same four
        # under compressibleVoF (phaseCompressible), run-proven.
        self._phaseTurbulenceCombo = QComboBox(self)
        self._phaseTurbulenceCombo.setObjectName('phaseTurbulenceCombo')
        self._phaseTurbulenceCombo.setToolTip(self.tr(
            'Turbulence model of this phase for a VoF case (incompressible or compressible) with '
            'per-phase momentum transport (twoPhaseTransport). Leave on Laminar for the default. The k/epsilon/omega '
            'equations are weighted by the phase fraction, so initialise it with a small floor '
            '(for example 1e-6) rather than exactly 0, or the solve divides by zero.'))
        for label, key in ((self.tr('Laminar'), ''), (self.tr('RAS: k-Epsilon'), 'kEpsilon'),
                           (self.tr('RAS: k-Omega SST'), 'kOmegaSST'),
                           (self.tr('LES: Smagorinsky'), 'Smagorinsky'), (self.tr('LES: k-Equation'), 'kEqn')):
            self._phaseTurbulenceCombo.addItem(label, key)
        layout.addRow(self.tr('Phase Turbulence'), self._phaseTurbulenceCombo)
        layout.addRow(self.tr('Polymer ν (nuM) [m²/s]'), self._nuMEdit)
        layout.addRow(self.tr('Relaxation time λ [s]'), self._lambdaEdit)
        layout.addRow(self.tr('Giesekus αG [-]'), self._alphaGEdit)
        layout.addRow(self.tr('PTT ε [-]'), self._epsilonPTTEdit)
        layout.addRow(self.tr('Modes (λ[:coef]; ...)'), self._modesEdit)
        layout.addRow(self.tr('Thixotropic residualAlpha [-]'), self._residualAlphaEdit)
        layout.addRow(self.tr('Thixotropic σy [m²/s²]'), self._sigmayEdit)
        # FA-RL1-18: the Generalised Newtonian sub-form. Its viscosity model IS the
        # Transport specification (one stored law, written as laminar
        # generalisedNewtonian by both the single-phase and the VoF phase writer);
        # the coefficients are the Viscosity Edit... dialog of that law.
        from widgets.python_combo_box import PythonComboBox
        self._gnViscosityModelCombo = PythonComboBox(self)
        self._gnViscosityModelCombo.setObjectName('gnViscosityModelCombo')
        self._gnViscosityModelCombo.currentIndexChanged.connect(self._gnViscosityModelChanged)
        self._gnNote = QLabel(self.tr(
            'The viscosity model is the Transport specification of this material (one stored '
            'value): choosing it here sets the Transport row, and its coefficients are '
            'edited with the Viscosity Edit... button.'), self)
        self._gnNote.setObjectName('gnViscosityModelNote')
        self._gnNote.setWordWrap(True)
        layout.addRow(self.tr('Viscosity Model'), self._gnViscosityModelCombo)
        layout.addRow('', self._gnNote)
        # Stress model is a laminar / fluid-phase concept.
        self._showStressModel = self._phase != Phase.SOLID and stressModelApplies()  # FA-RL1-17
        layout.setRowVisible(self._stressModelCombo, self._showStressModel)
        layout.setRowVisible(self._phaseTurbulenceCombo, self._showStressModel and _rg2_18_phase_turbulence_offered())
        self._stressModelCombo.currentIndexChanged.connect(self._updateStressModelVisibility)

        # Mechanical (solid structural) properties — E and nu, shown for solids.
        # Density (rho) is the existing constantDensity row. Writes <material>/mechanical.
        self._youngsModulusEdit = QLineEdit(self)
        self._youngsModulusEdit.setObjectName('youngsModulusEdit')
        self._youngsModulusEdit.setValidator(QDoubleValidator(0.0, 1e30, 10, self))
        self._youngsModulusEdit.setToolTip(self.tr("Young's modulus E (Pa)."))
        self._poissonsRatioEdit = QLineEdit(self)
        self._poissonsRatioEdit.setObjectName('poissonsRatioEdit')
        self._poissonsRatioEdit.setValidator(QDoubleValidator(-1.0, 0.5, 10, self))
        self._poissonsRatioEdit.setToolTip(self.tr("Poisson's ratio nu (dimensionless)."))
        layout.addRow(self.tr("Young's Modulus E [Pa]"), self._youngsModulusEdit)
        layout.addRow(self.tr("Poisson's Ratio nu [-]"), self._poissonsRatioEdit)
        self._showMechanical = self._phase == Phase.SOLID
        layout.setRowVisible(self._youngsModulusEdit, self._showMechanical)
        layout.setRowVisible(self._poissonsRatioEdit, self._showMechanical)
        # GG-053 (t020 beamEndLoad, t021 plateHole): solidDisplacementThermo
        # reads alphav; it came from <material>/thermal/thermalExpansionCoeff
        # with no widget (writer fallback 1.1e-05).
        self._thermalExpansionEdit = QLineEdit(self)
        self._thermalExpansionEdit.setObjectName('thermalExpansionEdit')
        self._thermalExpansionEdit.setValidator(QDoubleValidator(-1e30, 1e30, 10, self))
        self._thermalExpansionEdit.setToolTip(self.tr(
            'Volumetric thermal expansion coefficient alphav (1/K).'))
        layout.addRow(self.tr('Thermal Expansion alphav [1/K]'), self._thermalExpansionEdit)
        layout.setRowVisible(self._thermalExpansionEdit, self._showMechanical)

        # GG-052 / GG-088: the writers emit Cp/Cv (constant) and kappa even with
        # Energy off (physical_properties.py eConst block, solid_physical_properties,
        # thermophysical_properties); hiding them left values nobody could set.
        # With Energy off only the constant form is offered (_setupSpecificHeatSpec).
        self._ui.specificHeatGroup.setVisible(True)

        self._ui.viscositySutherlandGroup.setVisible(self._phase == Phase.GAS)

        self._ui.viscosityGroup.setVisible(self._phase != Phase.SOLID)
        self._ui.thermalConductivityGroup.setVisible(True)

        if TurbulenceModelsDB.getModel() == TurbulenceModel.INVISCID \
            or (self._ui.viscosityGroup.isHidden() and self._ui.thermalConductivityGroup.isHidden()):
            self._ui.transportGroup.hide()

        if allDirectChildrenAreHidden(self._ui.otherProperties):
            self._ui.otherPropertiesContainer.hide()

        if self._phase == Phase.LIQUID:
            if energyOn:
                types = [Function1Type.CONSTANT, Function1Type.TABLE]
            else:
                types = [Function1Type.CONSTANT]

            self._ui.saturationPressure.setup(types + _saturationModelTypes(energyOn))
            self._ui.enthalpyOfVaporization.setup(types)
            self._ui.dropletSurfaceTension.setup(types)
        self._tabulated = TabulatedPropertiesWidget.attach(self, self._ui.dialogContents.layout(), self._type == MaterialType.NONMIXTURE and self._phase != Phase.SOLID and energyOn)  # GG-849
        # --- Step 2: Add stretch to push content to top when sections are hidden ---
        from .thermo_extras_widget import ThermoExtrasWidget; self._thermoExtras = ThermoExtrasWidget.attach(self, self._ui.dialogContents.layout(), self._phase, self._type, energyOn); from .solid_tables_widget import SolidTablesWidget; self._solidTables = SolidTablesWidget.attach(self, self._ui.dialogContents.layout(), self._phase, energyOn); from .phase_change_widget import PhaseChangeWidget; self._phaseChange = PhaseChangeWidget.attach(self, self._ui.dialogContents.layout(), self._phase, self._type, self._mid); self._ui.dialogContents.layout().addStretch()  # MA-002, MOD-014/015/016, MA-007; ml-wsolid 6.3/6.4; PCM 5.3 solid-liquid group

        # --- Tab order fix ---
        # _thermoTypeCombo and _energyCombo were appended programmatically
        # after the Designer-generated otherProperties form. Re-link them
        # so that keyboard Tab from the last static row reaches these combos
        # and then the OK button.
        self.setTabOrder(self._thermoTypeCombo, self._energyCombo)
        self.setTabOrder(self._energyCombo, self._ui.ok)

        # P3-B: Add Reset button to button bar
        from PySide6.QtWidgets import QPushButton
        self._resetButton = QPushButton(self.tr("Revert to Saved"), self)
        self._resetButton.setObjectName('resetButton')
        self._resetButton.setToolTip(self.tr(
            "Discard changes and reload material properties from saved project data."))
        button_layout = self._ui.ok.parentWidget().layout()
        ok_index = button_layout.indexOf(self._ui.ok)
        button_layout.insertWidget(ok_index, self._resetButton)

        self._connectSignalsSlots(); from .material_library_actions import installLibraryActions; installLibraryActions(self); _installRunHostHint(self)  # 06 sections 4/5: Save to my library, Fit...; T9-R2 C: incompressiblePerfectGas needs a compiler

        if WorkflowAPIFacade.instance().is_solver_active():
            self._ui.dialogContents.setEnabled(False)
            self._ui.ok.setEnabled(False)

        self._load()

    def _updateStressModelVisibility(self):
        """Show only the coefficient rows relevant to the selected stress model:
        nuM/lambda for viscoelastic, alphaG only for Giesekus, none otherwise."""
        layout = cast(QFormLayout, self._ui.otherProperties.layout())
        key = self._stressModelCombo.currentData() if self._showStressModel else 'Stokes'
        entry = self._stressRegistry.get(key)
        viscoelastic = bool(entry and entry.family == 'viscoelastic')
        giesekus = bool(entry and entry.openfoam_type == 'Giesekus')
        layout.setRowVisible(self._phaseTurbulenceCombo, self._showStressModel and key == 'Stokes' and _rg2_18_phase_turbulence_offered())
        layout.setRowVisible(self._nuMEdit, self._showStressModel and viscoelastic)
        layout.setRowVisible(self._lambdaEdit, self._showStressModel and viscoelastic)
        layout.setRowVisible(self._alphaGEdit, self._showStressModel and giesekus)
        ptt = bool(entry and entry.openfoam_type == 'PTT')
        thix = bool(entry and entry.openfoam_type == 'lambdaThixotropic')
        layout.setRowVisible(self._epsilonPTTEdit, self._showStressModel and ptt)
        layout.setRowVisible(self._modesEdit, self._showStressModel and viscoelastic)
        layout.setRowVisible(self._residualAlphaEdit, self._showStressModel and thix)
        layout.setRowVisible(self._sigmayEdit, self._showStressModel and thix)
        gn = bool(self._showStressModel and key == 'generalisedNewtonian')  # FA-RL1-18
        layout.setRowVisible(self._gnViscosityModelCombo, gn)
        layout.setRowVisible(self._gnNote, gn)

    def _gnViscosityModelChanged(self, index):
        """FA-RL1-18: the sub-form drives the Transport specification."""
        spec = self._gnViscosityModelCombo.currentData()
        ts = self._ui.transportSpec
        if spec is not None and ts.currentData() != spec and (i := ts.findData(spec)) >= 0:
            ts.setCurrentIndex(i)

    def _syncGnFromTransport(self):
        """FA-RL1-18: the Transport specification moves the sub-form; a
        non-Newtonian law is a Generalised Newtonian stress model."""
        combo = getattr(self, '_gnViscosityModelCombo', None)
        if combo is None:
            return
        spec = self._ui.transportSpec.currentData()
        if (i := combo.findData(spec)) >= 0 and combo.currentIndex() != i:
            combo.blockSignals(True)
            combo.setCurrentIndex(i)
            combo.blockSignals(False)
        if (self._showStressModel and MaterialDB.isNonNewtonianSpecification(spec)
                and self._stressModelCombo.currentData() == 'Stokes'):
            self._stressModelCombo.setCurrentIndex(self._stressModelCombo.findData('generalisedNewtonian'))

    def _load(self):
        self._name = MaterialDB.getName(self._mid)
        self._ui.name.setText(self._name)

        db = coredb.CoreDB()

        def _optional(path, default=''):
            # boussinesq/perfectFluid subtrees are optional (created when the
            # specification is first saved); loading the dialog must show
            # defaults instead of raising LookupError.
            try:
                return db.getValue(path)
            except LookupError:
                return default

        if db.exists(self._xpath + '/openfoamName'):
            self._openfoamNameEdit.setText(db.getValue(self._xpath + '/openfoamName'))
        else:
            self._openfoamNameEdit.setText('')

        # Density

        if ModelsDB.isEnergyModelOn():
            densitySpec = DensitySpecification(_optional(self._xpath + '/density/specification', 'constant') or 'constant')
        else:
            densitySpec = DensitySpecification.CONSTANT

        self._setupDensitySpec(densitySpec)

        self._ui.constantDensity.setText(_optional(self._xpath + '/density/constant'))
        self._rPolynomialCEdit.setText(_optional(self._xpath + '/density/rPolynomial/C'))
        try:
            idx = self._thermoPropertiesCombo.findData(
                db.getValue(self._xpath + '/thermoType/properties'))
            if idx >= 0:
                self._thermoPropertiesCombo.setCurrentIndex(idx)
        except LookupError:
            pass

        if self._phase == Phase.GAS:
            self._ui.boussinesqRho0.setText(_optional(self._xpath + '/density/boussinesq/rho0', '1'))
            self._ui.boussinesqT0.setText(_optional(self._xpath + '/density/boussinesq/T0', '300'))
            self._ui.boussinesqBeta.setText(_optional(self._xpath + '/density/boussinesq/beta', '3e-3'))
        elif self._phase == Phase.LIQUID:
            self._ui.perfectFluidRho0.setText(_optional(self._xpath + '/density/perfectFluid/rho0', '0'))
            self._ui.perfectFluidT.setText(_optional(self._xpath + '/density/perfectFluid/T', '300'))
            self._ui.perfectFluidBeta.setText(_optional(self._xpath + '/density/perfectFluid/beta', '0'))

        # Specific Heat

        if ModelsDB.isEnergyModelOn():
            specificHeatSpec = SpecificHeatSpecification(_optional(self._xpath + '/specificHeat/specification', 'constant') or 'constant')
        else:
            specificHeatSpec = SpecificHeatSpecification.CONSTANT

        self._setupSpecificHeatSpec(specificHeatSpec)

        self._ui.constantSpecificHeat.setText(_optional(self._xpath + '/specificHeat/constant'))

        # Transport

        if ModelsDB.isEnergyModelOn() or (TurbulenceModelsDB.getModel() == TurbulenceModel.LAMINAR and self._phase != Phase.SOLID):
            transportSpecification = TransportSpecification(_optional(self._xpath + '/transport/specification', 'constant') or 'constant')
        else:
            transportSpecification = TransportSpecification.CONSTANT

        self._setupTransportSpecification(transportSpecification)

        if self._phase != Phase.SOLID:
            self._ui.viscosityConstant.setText(_optional(self._xpath + '/transport/viscosity'))

        self._ui.thermalConductivityConstant.setText(_optional(self._xpath + '/transport/thermalConductivity'))
        self._constantPrandtlEdit.setText(_optional(self._xpath + '/transport/prandtlNumber'))
        self._elementsEdit.setText(_optional(self._xpath + '/elements'))

        if self._phase == Phase.GAS:
            self._ui.sutherlandCoefficient.setText(_optional(self._xpath + '/transport/sutherland/coefficient'))
            self._ui.sutherlandTemperature.setText(_optional(self._xpath + '/transport/sutherland/temperature'))
            self._ui.sutherlandPrandtlNumber.setText(_optional(  # FF-0989: shown again (FA-RG2-5 hid it); blank =
                self._xpath + '/transport/sutherland/prandtlNumber'))  # not set; smoluchowskiJumpT is its one reader

        self._ui.molecularWeight.setText(_optional(self._xpath + '/molecularWeight'))
        self._chemicalFormulaEdit.setText(_optional(self._xpath + '/chemicalFormula'))

        if self._phase != Phase.SOLID:
            self._ui.criticalTemperature.setText(   _optional(self._xpath + '/criticalTemperature'))
            self._ui.criticalPressure.setText(      _optional(self._xpath + '/criticalPressure'))
            self._ui.criticalSpecificVolume.setText(_optional(self._xpath + '/criticalSpecificVolume'))

            self._ui.tripleTemperature.setText(     _optional(self._xpath + '/tripleTemperature'))
            self._ui.triplePressure.setText(        _optional(self._xpath + '/triplePressure'))

            self._ui.standardStateEnthalpy.setText( _optional(self._xpath + '/standardStateEnthalpy'))
            self._ui.referenceTemperature.setText(  _optional(self._xpath + '/referenceTemperature'))
            self._hsRefEdit.setText(_optional(self._xpath + '/hsRef'))
            self._esRefEdit.setText(_optional(self._xpath + '/esRef'))

            self._ui.acentricFactor.setText(_optional(self._xpath + '/acentricFactor'))

            # Load thermoType and energy selectors
            if db.exists(self._xpath + '/thermoType/type'):
                self._thermoTypeCombo.setCurrentText(db.getValue(self._xpath + '/thermoType/type'))
            else:
                from foamflow.coredb.general_db import GeneralDB
                if GeneralDB.isCompressible() and not ModelsDB.anyMultiphaseRegion():
                    self._thermoTypeCombo.setCurrentText('hePsiThermo')
                else:
                    self._thermoTypeCombo.setCurrentText('heRhoThermo')

            if db.exists(self._xpath + '/thermoType/energy'):
                self._energyCombo.setCurrentText(db.getValue(self._xpath + '/thermoType/energy'))
            else:
                from foamflow.coredb.general_db import GeneralDB
                if db.getValue(GeneralDB.GENERAL_XPATH + '/solverAlgorithm') == 'density_based':
                    self._energyCombo.setCurrentText('sensibleInternalEnergy')
                else:
                    self._energyCombo.setCurrentText('sensibleEnthalpy')

            if self._phase == Phase.LIQUID:
                self._ui.boilingTemperature.setText(   _optional(self._xpath + '/normalBoilingTemperature'))

                # print(etree.tostring(db.getElement(self._xpath), xml_declaration=True, encoding='UTF-8'))
                for leaf, widget in (('saturationPressure', self._ui.saturationPressure),
                                     ('enthalpyOfVaporization', self._ui.enthalpyOfVaporization),
                                     ('dropletSurfaceTension', self._ui.dropletSurfaceTension)):
                    try:
                        data = _function1ClassFor(leaf).fromElement(db.getElement(self._xpath + '/' + leaf))
                    except LookupError:
                        continue  # optional element; keep the widget's defaults
                    setattr(self, '_' + leaf, data)
                    widget.setData(data)

        # Stress model (per-phase laminar viscoelastic / generalised Newtonian)
        if self._showStressModel:
            from foamflow.coredb.stress_model_db import StressModelDB
            modelKey = StressModelDB.getModel(self._mid)
            idx = self._stressModelCombo.findData(modelKey)
            if idx >= 0:
                self._stressModelCombo.setCurrentIndex(idx)
            coeffs = StressModelDB.getViscoelasticCoeffs(self._mid)
            self._nuMEdit.setText(str(coeffs.get('nuM', '0')))
            self._lambdaEdit.setText(str(coeffs.get('lambda', '0')))
            self._alphaGEdit.setText(str(coeffs.get('alphaG', '0.1')))
            extra = StressModelDB.getExtraViscoelastic(self._mid)
            self._epsilonPTTEdit.setText(extra['epsilon'])
            self._modesEdit.setText(extra['modes'])
            thix = StressModelDB.getThixotropicExtras(self._mid)
            self._residualAlphaEdit.setText(thix.get('residualAlpha', ''))
            self._sigmayEdit.setText(thix.get('sigmay', ''))
            _pt = self._phaseTurbulenceCombo.findData(StressModelDB.getPhaseTurbulence(self._mid))
            self._phaseTurbulenceCombo.setCurrentIndex(max(_pt, 0))
            self._syncGnFromTransport()  # FA-RL1-18

        if self._showMechanical:
            if db.exists(self._xpath + '/mechanical/youngsModulus'):
                self._youngsModulusEdit.setText(db.getValue(self._xpath + '/mechanical/youngsModulus'))
            if db.exists(self._xpath + '/mechanical/poissonsRatio'):
                self._poissonsRatioEdit.setText(db.getValue(self._xpath + '/mechanical/poissonsRatio'))
            if db.exists(self._xpath + '/thermal/thermalExpansionCoeff'):
                self._thermalExpansionEdit.setText(
                    db.getValue(self._xpath + '/thermal/thermalExpansionCoeff'))
            else:  # the writers' fallback, the v13 tutorial value (plateHole physicalProperties; FF-0853)
                self._thermalExpansionEdit.setText('1.1e-05')
        self._tabulated.load(db, self._xpath); self._thermoExtras.load(db, self._xpath); self._solidTables.load(db, self._xpath); self._phaseChange.load(db, self._xpath); _showLibraryOrigin(self, db)  # GG-849; MA-002, MOD-014; ml-wsolid; v71 libraryOrigin, read-only
        self._updateStressModelVisibility()
        _syncTableSelectors(self)  # v70: Table specifications lock the Tabulated switch

    @qasync.asyncSlot()
    async def _accept(self):
        name = self._ui.name.text().strip()
        if name != self._name and MaterialDB.isMaterialExists(name):
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('Material name "{0}" is already exists.').format(name))
            return

        densitySpec = self._ui.densitySpec.currentData()

        if ModelsDB.isEnergyModelOn():  # specific heat is hidden if energer is turned off
            specificHeatSpec = self._ui.specificHeatSpec.currentData()
        else:
            specificHeatSpec = SpecificHeatSpecification.CONSTANT

        transportSpec = self._ui.transportSpec.currentData()

        if  self._type != MaterialType.SPECIE and not await thermosAdmitted(self, self._type, self._phase, densitySpec, specificHeatSpec, transportSpec):
            highlights = (densitySpec, specificHeatSpec, transportSpec)
            dialog = ThermosDialog(self._type, self._phase, highlights, self)

            try:
                densitySpec, specificHeatSpec, transportSpec = await dialog.show()
            except asyncio.exceptions.CancelledError:
                return

            self._ui.densitySpec.setCurrentIndex(self._ui.densitySpec.findData(densitySpec))
            self._ui.specificHeatSpec.setCurrentIndex(self._ui.specificHeatSpec.findData(specificHeatSpec))
            self._ui.transportSpec.setCurrentIndex(self._ui.transportSpec.findData(transportSpec))

            return

        if (tableProblem := _tableSetProblem(self)) is not None:  # v70: all-Table specs need the whole table set
            await AsyncMessageBox().information(self, self.tr('Input Error'), tableProblem)
            return

        # S3-1 part b (wave 3): the write block that stood here is the command
        # materials.material.set (foamflow/commands/materials/properties.py): the
        # same writes in the same order, in one transaction, with the hosted
        # groups (Tabulated Properties, Additional Thermo Options, Temperature
        # Tables, Solid-liquid phase change) and the library-origin mark. The
        # window passes what it shows (`settings`, at the end of this file).
        from foamflow.commands import session
        from foamflow.commands.errors import Conflict, ValidationFailed
        try:
            session().call('materials.material.set', {
                'mid': self._mid, 'settings': self.settings(),
                'origin_baseline': getattr(self, '_libraryOriginSnapshot', None),
                'labels': _labels(self)})
        except (ValidationFailed, Conflict) as refusal:   # a taken name is conflict (API_CONVENTIONS.md 4.1)
            # A2-02: refused inside the transaction, so nothing was written.
            if refusal.details.get('reason') not in ('refused', 'thermos_not_admitted', 'duplicate_name', 'save_rule'):  # FF-0767
                raise
            await AsyncMessageBox().information(self, *_refusalTitle(self, refusal))
            return
        self.accept()
        await _warnTableWindow(self); await _warnCompiler(self)  # v70: a case state outside the tables' range; ml-forms: on-demand compiler choices

































































        # FF-H712: the defect register cites lines of the former write block.
        # Their text stays at its line numbers in the string below; it is not
        # run. The rule itself is materials.material.set.

        r"""
                                            specificHeat.highTemperature)


                                db.setValue(self._xpath + '/specificHeat/janaf/highCoefficients',
                                            specificHeat.highCoefficients)

                else:  # Energy Off
                    specificHeatSpec = SpecificHeatSpecification.CONSTANT
                    # GG-052 / GG-088: Cp/Cv is still written; store the shown value.
                    db.setValue(self._xpath + '/specificHeat/constant',
                                self._ui.constantSpecificHeat.text(), self.tr('Specific Heat Value'))

                db.setValue(self._xpath + '/transport/specification', transportSpec.value,


                if self._phase != Phase.SOLID:



























                            properties.append(('/transport/cross/naturalTime', viscosity.naturalTime))

                        elif transportSpec == TransportSpecification.HERSCHEL_BULKLEY:










































                                targets += [MaterialDB.getXPath(mid)






                        # All the species in a mixture should have same configuration for Non-Newtonian fluid
















                if ModelsDB.isEnergyModelOn() or transportSpec == TransportSpecification.CONSTANT:










                            db.setValue(self._xpath + '/transport/polynomial/thermalConductivity',





















                                self._chemicalFormulaEdit.text(), self.tr('Chemical Formula'))












                    db.setValue(self._xpath + '/triplePressure',
                                  self._ui.triplePressure.text(), self.tr('Triple Point Pressure'))
                    db.setValue(self._xpath + '/standardStateEnthalpy',
                                  self._ui.standardStateEnthalpy.text(), self.tr('Standard State Enthalpy'))
                    db.setValue(self._xpath + '/referenceTemperature',
                                  self._ui.referenceTemperature.text(), self.tr('Reference Temperature'))
                    # LWB-118: optional; blank removes the element (v13 default 0).


















                        db.addElementFromString(self._xpath + '/thermoType', '<type xmlns="https://foamflow.org"/>')




















                        # FF-0244: the three leaves are optional; a liquid that lacks one
                        # has no loaded data, so leave the element absent.
                        if getattr(self, '_saturationPressure', None) is not None:
                            self._ui.saturationPressure.updateData(self._saturationPressure)
                            db.replaceElement(self._xpath + '/saturationPressure', self._saturationPressure.toElement('saturationPressure'))
                        if getattr(self, '_enthalpyOfVaporization', None) is not None:
                            self._ui.enthalpyOfVaporization.updateData(self._enthalpyOfVaporization)
                            db.replaceElement(self._xpath + '/enthalpyOfVaporization', self._enthalpyOfVaporization.toElement('enthalpyOfVaporization'))
                        if getattr(self, '_dropletSurfaceTension', None) is not None:
                            self._ui.dropletSurfaceTension.updateData(self._dropletSurfaceTension)
                            db.replaceElement(self._xpath + '/dropletSurfaceTension', self._dropletSurfaceTension.toElement('dropletSurfaceTension'))
        """





























































    def _setupDensitySpec(self, spec):
        self._ui.densitySpec.clear()

        if self._type == MaterialType.SPECIE:
            densitySpecs = [spec]
        else:
            densitySpecs = MaterialDB.availableDensitySpec(self._type, self._phase)

        texts = [MaterialDB.densitySpecToText(s) for s in densitySpecs]
        self._ui.densitySpec.setup(texts, densitySpecs, spec)

    def _setupSpecificHeatSpec(self, spec):
        self._ui.specificHeatSpec.clear()

        if self._type == MaterialType.SPECIE or not ModelsDB.isEnergyModelOn():
            specificHeatSpecs = [spec]
        else:
            specificHeatSpecs = MaterialDB.availableSpecificHeatSpecs(self._type, self._phase)

        texts = [MaterialDB.specificHeatSpecToText(s) for s in specificHeatSpecs]
        self._ui.specificHeatSpec.setup(texts, specificHeatSpecs, spec)

    # S3-1 part b: `_saveOptional` (an optional leaf: blank removes it, so the
    # writer's default applies) moved with the write block into
    # materials.material.set (foamflow/commands/materials/properties.py,
    # `_save_optional`).










    def _setupTransportSpecification(self, spec):
        self._ui.transportSpec.clear()

        if self._type == MaterialType.SPECIE:
            transportSpecs = [spec]
        else:
            transportSpecs = MaterialDB.availableTransportSpecs(self._type, self._phase)

        texts = [MaterialDB.transportSpecToText(s) for s in transportSpecs]
        combo = getattr(self, '_gnViscosityModelCombo', None)
        if combo is not None:  # FA-RL1-18: the laws the Transport row offers
            combo.blockSignals(True)
            combo.clear()
            for s in transportSpecs:
                if s == TransportSpecification.CONSTANT:
                    combo.addItem(self.tr('Newtonian'), s)
                elif MaterialDB.isNonNewtonianSpecification(s):
                    combo.addItem(MaterialDB.transportSpecToText(s), s)
            combo.blockSignals(False)
        self._ui.transportSpec.setup(texts, transportSpecs, spec)
        self._syncGnFromTransport()

    def _connectSignalsSlots(self):
        self._ui.densitySpec.currentIndexChanged.connect(self._densitySpecChanged)
        self._ui.specificHeatSpec.currentIndexChanged.connect(self._specificHeatSpecChanged)
        self._ui.transportSpec.currentIndexChanged.connect(self._transportSpecChanged)
        self._ui.densityEdit.clicked.connect(self._editDensity)
        self._ui.specificHeatEdit.clicked.connect(self._editSpecificHeat)
        self._ui.viscosityEdit.clicked.connect(self._editViscosity)
        self._ui.thermalConductivityEdit.clicked.connect(self._editThermalConductivity)
        self._ui.ok.clicked.connect(self._accept)
        self._resetButton.clicked.connect(self._resetToDefaults)

    def _densitySpecChanged(self, index):
        specification = self._ui.densitySpec.currentData()

        self._ui.densityEdit.setEnabled(specification == DensitySpecification.POLYNOMIAL)
        self._ui.constantDensity.setEnabled(specification == DensitySpecification.CONSTANT)
        self._ui.boussinesq.setVisible(specification == DensitySpecification.BOUSSINESQ)
        self._ui.perfectFluid.setVisible(specification == DensitySpecification.PERFECT_FLUID)
        _syncTableSelectors(self, 'densitySpec')  # v70: the three Table selectors move together

    def _specificHeatSpecChanged(self, index):
        specification = self._ui.specificHeatSpec.currentData()

        self._ui.specificHeatEdit.setEnabled(specification not in (SpecificHeatSpecification.CONSTANT, SpecificHeatSpecification.TABLE))  # v70: Table reads the Cp table
        self._ui.constantSpecificHeat.setEnabled(specification == SpecificHeatSpecification.CONSTANT)
        _syncTableSelectors(self, 'specificHeatSpec')  # v70

    def _transportSpecChanged(self, index):
        specification = self._ui.transportSpec.currentData()

        self._ui.viscosityConstantGroup.setVisible(specification == TransportSpecification.CONSTANT)
        self._ui.viscositySutherlandGroup.setVisible(specification == TransportSpecification.SUTHERLAND)
        self._ui.viscosityEditGroup.setVisible(specification == TransportSpecification.POLYNOMIAL or MaterialDB.isNonNewtonianSpecification(specification))

        _prow = getattr(self, '_constantPrandtlEdit', None)
        if _prow is not None:  # GG-177
            cast(QFormLayout, self._ui.otherProperties.layout()).setRowVisible(
                _prow, specification == TransportSpecification.CONSTANT and self._phase != Phase.SOLID)

        if specification in (TransportSpecification.SUTHERLAND, TransportSpecification.TABLE):  # v70: Table reads the kappa table
            self._ui.thermalConductivityConstantGroup.hide()
            self._ui.thermalConductivityEditGroup.hide()
        elif specification == TransportSpecification.POLYNOMIAL:
            self._ui.thermalConductivityConstantGroup.hide()
            self._ui.thermalConductivityEditGroup.show()
        else:
            self._ui.thermalConductivityConstantGroup.show()
            self._ui.thermalConductivityEditGroup.hide()
        _syncTableSelectors(self, 'transportSpec')  # v70
        self._syncGnFromTransport()  # FA-RL1-18

    def _editDensity(self):
        db = coredb.CoreDB()
        if self._polynomialDensity is None:
            self._polynomialDensity = db.getValue(self._xpath + '/density/polynomial')

        self._dialog = PolynomialDialog(self, self.tr('Polynomial Density'), self._polynomialDensity)
        self._dialog.accepted.connect(self._polynomialDensityAccepted)
        self._dialog.open()

    def _editSpecificHeat(self):
        db = coredb.CoreDB()
        specification = self._ui.specificHeatSpec.currentData()
        if specification == SpecificHeatSpecification.POLYNOMIAL:
            if self._specificHeats[specification] is None:
                self._specificHeats[specification] = db.getValue(self._xpath + '/specificHeat/polynomial')

            self._dialog = PolynomialDialog(self, self.tr('Polynomial Specific Heat'),
                                            self._specificHeats[specification])
        elif specification == SpecificHeatSpecification.JANAF:
            self._dialog = JanafDialog(self, self.tr('JANAF Specific Heat'),
                                                     self._xpath, self._specificHeats[specification])
        self._dialog.accepted.connect(lambda: self._speicificHeatEditAccepted(specification))
        self._dialog.open()

    @qasync.asyncSlot()
    async def _editViscosity(self):
        db = coredb.CoreDB()
        specification = self._ui.transportSpec.currentData()
        if specification == TransportSpecification.POLYNOMIAL:
            if self._viscosities[specification] is None:
                self._viscosities[specification] = db.getValue(self._xpath + '/transport/polynomial/viscosity')

            self._dialog = PolynomialDialog(self, self.tr('Polynomial Viscosity'), self._viscosities[specification])
        elif specification == TransportSpecification.CROSS_POWER_LAW:
            self._dialog = ViscosityCrossDialog(self, self._xpath, self._viscosities[specification])
        elif specification == TransportSpecification.HERSCHEL_BULKLEY:
            self._dialog = ViscosityHerschelBulkleyDialog(self, self._xpath, self._viscosities[specification])
        elif specification == TransportSpecification.BIRD_CARREAU:
            self._dialog = ViscosityCarreauDialog(self, self._xpath, self._viscosities[specification])
        elif specification == TransportSpecification.POWER_LAW:
            self._dialog = ViscosityNonNewtonianPowerLawDialog(self, self._xpath, self._viscosities[specification])
        elif specification == TransportSpecification.CASSON:
            self._dialog = ViscosityCassonDialog(self, self._xpath, self._viscosities[specification])
        elif specification == TransportSpecification.STRAIN_RATE_FUNCTION:
            self._dialog = ViscosityStrainRateFunctionDialog(
                self, self._xpath, self._viscosities[specification])

        self._dialog.accepted.connect(lambda: self._viscosityEditAccepted(specification))
        self._dialog.open()

    def _editThermalConductivity(self):
        db = coredb.CoreDB()
        if self._polynomialThermalConductivity is None:
            self._polynomialThermalConductivity = db.getValue(self._xpath + '/transport/polynomial/thermalConductivity')

        self._dialog = PolynomialDialog(self, self.tr('Polynomial Thermal Conductivity'),
                                        self._polynomialThermalConductivity)
        self._dialog.accepted.connect(self._polynomialThermalConductivityAccepted)
        self._dialog.open()

    def _polynomialDensityAccepted(self):
        self._polynomialDensity = self._dialog.getValues()

    def _speicificHeatEditAccepted(self, specification):
        self._specificHeats[specification] = self._dialog.getValues()

    def _viscosityEditAccepted(self, specification):
        self._viscosities[specification] = self._dialog.getValues()

    def _polynomialThermalConductivityAccepted(self):
        self._polynomialThermalConductivity = self._dialog.getValues()

    def _resetToDefaults(self):
        """P3-B: Reset material dialog fields to saved DB values."""
        from PySide6.QtWidgets import QMessageBox
        reply = QMessageBox.question(
            self,
            self.tr("Reset to Saved Values?"),
            self.tr("This will discard all unsaved changes in this dialog "
                     "and reload values from the last saved state.\n\n"
                     "Continue?"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No)
        if reply != QMessageBox.Yes:
            return

        # Clear cached polynomial/viscosity data. FF-0019: these were two more
        # hand-written literals, and the viscosity one was five keys short of
        # the seven `__init__` built.
        self._polynomialDensity = None
        self._specificHeats = _freshSpecificHeatCache()
        self._polynomialThermalConductivity = None
        self._viscosities = _freshViscosityCache()

        # Reload all fields from DB
        self._load()

    def _renamedOverride(self, name, oldName):
        # Line-neutral helper: the save path's lines are cited by
        # gui_option_sources.yaml / declare_schema_paths.py.
        ofname = self._openfoamNameEdit.text().strip()
        if (ofname and name != oldName and self._openfoamNameEdit.isHidden()
                and ofname == MaterialDB.deriveOpenfoamName(oldName)):
            # The row is hidden outside multiphase, so a library override that
            # merely mirrored the OLD display name survived a rename invisibly
            # (card "air" kept "Air"; LWB-069 / WB-270). Follow the rename.
            return ''
        return ofname


def _refusal(dialog, ex):
    """FF-0012. A value outside its declared range is refused by CoreDB
    with a ValueException; it used to escape this slot unreported and the
    whole save was rolled back in silence."""
    if isinstance(ex, (coredb.ValueException, libdb.DocumentInvalid)):
        # FF-H1045: a schema refusal (DocumentInvalid) is reported the same way.
        return dialog.tr('Input Error'), libdb.validationErrorToMessage(ex)
    return dialog.tr('Model Change Failed'), str(ex)


# triage17 round 3 (2026-10-17). rPolynomial with an all-zero C makes the
# density infinite (the thermo constructor stops on SIGFPE), and generation
# now refuses it (thermophysical_properties._r_polynomial_c). Refuse it here,
# at save, where the coefficients can be entered. Appended so no cited line
# moves (FF-H712); `_accept.__wrapped__` is the undecorated coroutine.
def _rPolynomialCIsZero(text) -> bool:
    try:
        coeffs = [float(n) for n in str(text or '').split()]
    except ValueError:
        return False        # the schema refuses a malformed C with its own message
    return not any(coeffs)


_acceptBeforeRPolynomial = MaterialDialog._accept.__wrapped__


@qasync.asyncSlot()
async def _acceptRefusingZeroRPolynomial(self):
    if self._ui.densitySpec.currentData() == DensitySpecification.R_POLYNOMIAL:
        text = self._rPolynomialCEdit.text().strip()
        # RV-X6-3 (FA-A03-5): a blank box is refused too, never filled from
        # the stored C: the save removes the stored C when the box is blank,
        # and the writer then has no C to write (LookupError at generation).
        # An all-zero C is refused for the reason above.
        if not text or _rPolynomialCIsZero(text):
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(
                'rPolynomial density needs its five coefficients C; all zero '
                'makes the density infinite. Enter C.'))
            return
    await _acceptBeforeRPolynomial(self)


MaterialDialog._accept = _acceptRefusingZeroRPolynomial


# W3-P1 (2026-10-24). Density `polynomial` is written as v13 icoPolynomial
# rhoCoeffs<8> (thermophysical_properties._mixtureEquationOfState). The schema
# default is `0`, and `_accept` refuses only an EMPTY polynomial, so selecting
# polynomial without editing it saved rho = 0 everywhere: the thermo then
# stops on SIGFPE in hConstThermo<icoPolynomial>::he. Refuse an all-zero
# polynomial here, where it can be entered. Appended (FF-H712).
_acceptBeforeZeroPolynomial = MaterialDialog._accept.__wrapped__


@qasync.asyncSlot()
async def _acceptRefusingZeroPolynomial(self):
    if self._ui.densitySpec.currentData() == DensitySpecification.POLYNOMIAL:
        text = self._polynomialDensity
        if not text:
            xpath = self._xpath + '/density/polynomial'
            db = coredb.CoreDB()
            text = db.getValue(xpath) if db.exists(xpath) else ''
        if text and _rPolynomialCIsZero(text):
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(
                'Polynomial density needs its coefficients; all zero makes the '
                'density zero. Edit Density Polynomial.'))
            return
    await _acceptBeforeZeroPolynomial(self)


MaterialDialog._accept = _acceptRefusingZeroPolynomial


# W4 SETUP (P-SET-5). `thermoType/type` and `thermoType/energy` are optional
# (foamflow.cfg.xsd); absent, the writer DERIVES them from the case
# (thermophysical_properties._constructFluid: heRhoThermo, or hePsiThermo only
# for a non-buoyant compressible perfectGas; sensibleInternalEnergy for a
# density-based solver; the liquid package's own heRhoThermo /
# sensibleInternalEnergy). When they were absent the dialog showed its own
# guess -- hePsiThermo for ANY compressible single-phase case, sensibleEnthalpy
# for a liquid package -- and OK stored that guess, so a no-op OK changed the
# generated thermoType (e.g. a buoyant compressible case went from heRhoThermo
# to hePsiThermo) and froze it against later model changes. v13 semantics
# decide what is legitimate to store: a value the user CHOSE (the selector was
# changed from what was loaded) or a leaf that was already stored (the user
# owns it and may change it). A guess the user left alone is not stored.
# End-of-file override so no cited line moves (FF-H712); the store side is
# setup_api.materials (thermo_type_stored / drop_unchosen_thermo_type).
THERMO_TYPE_SELECTORS = (('type', '_thermoTypeCombo'), ('energy', '_energyCombo'))

_loadBeforeThermoTypeSnapshot = MaterialDialog._load


def _loadRecordingThermoTypeSelectors(self):
    from foamflow.services.setup_api import materials as setup_materials
    _loadBeforeThermoTypeSnapshot(self)
    stored = setup_materials.thermo_type_stored(self._xpath)
    _showDerivedThermoType(self, stored, setup_materials.derived_thermo_type(self._mid))
    self._thermoTypeLoaded = {
        'stored': stored,
        'texts': {leaf: getattr(self, combo).currentText() for leaf, combo in THERMO_TYPE_SELECTORS}}


# P-SET-5 (display). An unset leaf shows what the writer will emit -- not the
# dialog's own guess -- and its row label says so ("(derived)"). Choosing a
# value turns the label back; only a chosen value is stored (accept below).
DERIVED_SUFFIX = ' (derived)'


def _showDerivedThermoType(self, stored, derived):
    from PySide6.QtWidgets import QFormLayout
    layout = self._ui.otherProperties.layout()
    self._thermoTypeDerived = {}
    for leaf, name in THERMO_TYPE_SELECTORS:
        combo = getattr(self, name)
        if stored[leaf] or leaf not in derived or combo.findText(derived[leaf]) < 0:
            continue
        combo.setCurrentText(derived[leaf])
        self._thermoTypeDerived[leaf] = derived[leaf]
        label = layout.labelForField(combo) if isinstance(layout, QFormLayout) else None
        base = label.text() if label is not None else ''
        if label is not None and not base.endswith(DERIVED_SUFFIX):
            label.setText(base + DERIVED_SUFFIX)
        combo.setToolTip(self.tr('Not set: the case writer derives {0} from the case. '
                                 'Choose a value to store one.').format(derived[leaf]))

        def _chosen(_text, combo=combo, label=label, base=base):
            if label is not None:
                label.setText(base)
            combo.setToolTip('')
        combo.currentTextChanged.connect(_chosen)


MaterialDialog._load = _loadRecordingThermoTypeSelectors

_acceptBeforeThermoTypeUnpin = MaterialDialog._accept.__wrapped__


def _unchosenThermoTypeLeaves(self) -> list:
    """Selector leaves absent at load whose selector the user left as loaded."""
    snap = getattr(self, '_thermoTypeLoaded', None)
    if snap is None:
        return []
    return [leaf for leaf, combo in THERMO_TYPE_SELECTORS
            if not snap['stored'][leaf] and getattr(self, combo).currentText() == snap['texts'][leaf]]


@qasync.asyncSlot()
async def _acceptNotStoringThermoTypeGuesses(self):
    # S3-1 part b: a selector left as loaded is sent as '' (`settings`), and
    # materials.material.set stores no leaf for it and drops a thermoType it
    # created empty, inside the OK's own transaction.
    await _acceptBeforeThermoTypeUnpin(self)


MaterialDialog._accept = _acceptNotStoringThermoTypeGuesses


# v70 (material library integration, 06_INTEGRATION_PLAN.md section 6 item 7).
# Density, specific heat and transport offer `Table` (MaterialDB.available*
# for a fluid non-mixture with energy on). v13 builds tables only as one set
# (forTabulated.H:47-65), so choosing Table in one selector moves the other two
# to Table, and leaving it moves the other Table selectors back to Constant
# (the *SpecChanged handlers call _syncTableSelectors). With all three on Table
# the Tabulated Properties group is written without its switch
# (TabulatedPropertiesWidget.setSpecTable), `_accept` refuses an incomplete
# table set, and an accepted save warns when a case state already set lies
# outside the tables' window (v13 stops at or over a table's upper bound).
_TABLE_SELECTORS = (('densitySpec', DensitySpecification.TABLE),
                    ('specificHeatSpec', SpecificHeatSpecification.TABLE),
                    ('transportSpec', TransportSpecification.TABLE))


def _tableSelectorsUsed(self) -> list:
    """The selectors that offer Table (specific heat only with energy on)."""
    return [(getattr(self._ui, name), table) for name, table in _TABLE_SELECTORS
            if getattr(self._ui, name).findData(table) >= 0]


def _allTable(self) -> bool:
    used = _tableSelectorsUsed(self)
    return len(used) == len(_TABLE_SELECTORS) and all(c.currentData() == t for c, t in used)


def _syncTableSelectors(self, changed=None):
    if getattr(self, '_syncingTable', False):
        return
    self._syncingTable = True
    try:
        used = _tableSelectorsUsed(self)
        if changed is not None and len(used) == len(_TABLE_SELECTORS):
            combo, table = next((c, t) for c, t in used if c is getattr(self._ui, changed))
            if combo.currentData() == table:
                for other, otherTable in used:
                    if other.currentData() != otherTable:
                        other.setCurrentIndex(other.findData(otherTable))
            else:
                for other, otherTable in used:
                    if other is not combo and other.currentData() == otherTable:
                        other.setCurrentIndex(0)     # CONSTANT, the first entry everywhere
    finally:
        self._syncingTable = False
    if getattr(self, '_tabulated', None) is not None:
        self._tabulated.setSpecTable(_allTable(self))


def tableWindowWarning(mid, data) -> str | None:
    """The window problem of tables `data` for material `mid` in the current
    case, or None (also when the case cannot be read)."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.openfoam.constant.tabulated_thermo import windowProblem
    try:
        return windowProblem(CoreDBReader(), mid, data)
    except Exception:  # noqa: BLE001 -- a warning only; the writer and the validator refuse
        return None


def _tableSetProblem(self) -> str | None:
    """Why OK must refuse: all specifications on Table and the table set
    incomplete or invalid; else None."""
    tables = getattr(self, '_tabulated', None)
    if tables is None or not _allTable(self):
        return None
    data = tables.data()
    data.enabled = True
    if (problem := data.problem()) is None:
        return None
    return self.tr('Density, specific heat and transport are set to Table. ') + problem


async def _warnTableWindow(self):
    tables = getattr(self, '_tabulated', None)
    if tables is None or not tables.isSpecTable():
        return
    if (warning := tableWindowWarning(self._mid, tables.data())) is not None:
        await AsyncMessageBox().information(self, self.tr('Table Range'), warning)


def _saturationModelTypes(energyOn):
    """ml-wsat (06_INTEGRATION_PLAN 6.5): the material saturation pressure may
    also be a v13 Antoine / AntoineExtended model (written as the liquid pv
    Function1 by saturation_models.liquid_pv_function1)."""
    return [Function1Type.ANTOINE, Function1Type.ANTOINE_EXTENDED] if energyOn else []


def _function1ClassFor(leaf):
    """saturationPressure carries Antoine coefficients; the others are plain."""
    if leaf == 'saturationPressure':
        from foamflow.base.saturation_function1 import SaturationPressureFunction1
        return SaturationPressureFunction1
    return Function1Scalar


# ---------------------------------------------------------------- v71: libraryOrigin (Add to case)

def _originSnapshot(db, xpath):
    """The material's values with numbers normalised and libraryOrigin left out: equal before and
    after the dialog stores means the user changed nothing (the rule is the command's)."""
    from foamflow.commands.materials.properties import origin_snapshot
    return origin_snapshot(db, xpath)


def _showLibraryOrigin(self, db):
    from PySide6.QtCore import Qt
    """Show where a library material came from (read-only) and remember its state for `modified`."""
    from foamflow.base.material.case_library import readLibraryOrigin
    origin = readLibraryOrigin(db, self._xpath)
    self._libraryOriginSnapshot = _originSnapshot(db, self._xpath) if origin else None
    label = getattr(self, '_libraryOriginLabel', None)
    form = cast(QFormLayout, self._ui.widget.layout())
    if label is None:
        label = QLabel(self)
        label.setObjectName('libraryOriginLabel')
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._libraryOriginLabel = label
        form.addRow(self.tr('Library origin'), label)
    if not origin:
        label.setText('')
        form.setRowVisible(label, False)
        return
    parts = [f"{origin.get('id', '?')} ({origin.get('source', '?')})"]
    if origin.get('version'):
        parts.append(self.tr('library {0}').format(origin['version']))
    if origin.get('grade'):
        parts.append(self.tr('grade {0}').format(origin['grade']))
    if origin.get('fraction'):  # FA-A45-2: stored at Add to case, now shown
        parts.append(self.tr('fraction {0}').format(origin['fraction']))
    if origin.get('window'):
        parts.append(self.tr('window {0}').format(origin['window']))
    if origin.get('models'):
        parts.append(self.tr('models: {0}').format(origin['models']))
    if origin.get('references'):
        parts.append(self.tr('references: {0}').format(origin['references']))
    if (origin.get('modified') or '').lower() == 'true':
        parts.append(self.tr('modified after adding'))
    label.setText('; '.join(parts))
    form.setRowVisible(label, True)


# S3-1 part b: `_markLibraryOriginModified` (an OK that changed a material added
# from the library marks its origin 'modified'; PCM 5.3: a new phase-change
# block is an edit too) is materials.material.set's last write; the window
# passes its load snapshot as `origin_baseline`.


def compilerNotice(phase, density, specificHeat, transport) -> str | None:
    """ml-forms (06 section 6.9): the choices that are not in the shipped v13 libraries, so the solver
    compiles the thermophysical combination at start-up (dynamicCode), or None."""
    used = []
    if phase != Phase.SOLID and density == DensitySpecification.POLYNOMIAL:
        used.append('icoPolynomial density')
    if specificHeat == SpecificHeatSpecification.POLYNOMIAL:
        used.append('hPolynomial / ePolynomial specific heat')
    if phase != Phase.SOLID and transport == TransportSpecification.POLYNOMIAL:
        used.append('polynomial transport')
    if not used:
        return None
    return ('Needs the OpenFOAM run-time compiler: ' + ', '.join(used) + ' is not in the shipped v13 libraries, '
            'so the solver compiles this thermophysical combination when it starts (foamCompile / dynamicCode).')


async def _warnCompiler(self):
    notice = compilerNotice(self._phase, self._ui.densitySpec.currentData(),
                            self._ui.specificHeatSpec.currentData(), self._ui.transportSpec.currentData())
    if notice is not None:
        await AsyncMessageBox().information(self, self.tr('Run-time compiler'), notice)


# FA-RG2-1: the OpenFOAM 13 energy types a material's thermoType can name
# (src/thermophysicalModels/specie/thermo/{sensibleEnthalpy,sensibleInternalEnergy});
# absoluteEnthalpy exists only in the XiFluid psiu tables (forAbsoluteGases.H:51-52), whose
# thermoType the writer sets itself.  `enthalpy` / `internalEnergy` are not OpenFOAM 13 words.
V13_ENERGY_FORMS = ('sensibleEnthalpy', 'sensibleInternalEnergy')


# FA-RG2-18: per-phase momentum transport exists only in the VoF modules
# (incompressibleVoF incompressibleInterPhaseTransportModel.C:61-84, compressibleVoF
# compressibleInterPhaseTransportModel.C); elsewhere a Phase Turbulence choice writes nothing.
def _rg2_18_phase_turbulence_offered() -> bool:
    try:
        from foamflow.openfoam.solver import findSolver
        return getattr(findSolver(), 'solver_module', '') in ('incompressibleVoF', 'compressibleVoF')
    except Exception:
        return False


# FA-RG2-4: the writer forms R = 1/(rho0*T*beta) for perfectFluid (rho = rho0 + p/(R*T),
# src/thermophysicalModels/specie/equationOfState/perfectFluid/perfectFluidI.H:77), so
# psi = rho0*beta and beta is the isothermal compressibility (1/rho)(drho/dp) in 1/Pa.
_MaterialDialog_init_before_rg2_4 = MaterialDialog.__init__


def _rg2_4_init(self, *args, **kwargs):
    _MaterialDialog_init_before_rg2_4(self, *args, **kwargs)
    self._ui.label_20.setText(self.tr('Compressibility, β (1/Pa)'))
    self._ui.perfectFluidBeta.setToolTip(self.tr(
        'Isothermal compressibility (1/ρ)(∂ρ/∂p) in 1/Pa; OpenFOAM perfectFluid is written '
        'with R = 1/(ρ0·T·β).'))


import functools; functools.update_wrapper(_rg2_4_init, _MaterialDialog_init_before_rg2_4)  # DFX-B2: keeps `mid: str` and the signature for type-hint readers; sets __wrapped__
MaterialDialog.__init__ = _rg2_4_init


# FA-A03-3: under `properties liquid` with a built-in liquidProperties class the writer
# emits only the class name and the readIfPresent overrides (thermophysical_properties.py
# _constructFluid; v13 src/thermophysicalModels/thermophysicalProperties/liquidProperties/
# liquidProperties/liquidProperties.C:145-157 reads Tc..delta with readIfPresent only), so the
# per-property critical, triple, boiling and acentric rows are hidden there. A generic liquid
# (stored liquidProperties element) still reads them. Stored values are kept.
_MaterialDialog_init_before_a03_3 = MaterialDialog.__init__


def _a03_3_builtinLiquidClass(self) -> bool:
    try:
        from foamflow.openfoam.constant.thermophysical_properties import BUILTIN_LIQUID_CLASSES
        from foamflow.openfoam.constant.liquid_properties import hasGenericLiquid
        return (self._thermoPropertiesCombo.currentData() == 'liquid'
                and self._chemicalFormulaEdit.text().strip() in BUILTIN_LIQUID_CLASSES
                and not hasGenericLiquid(coredb.CoreDB(), self._xpath))
    except Exception:
        return False


def _a03_3_updateLiquidClassRows(self, *_):
    layout = cast(QFormLayout, self._ui.otherProperties.layout())
    shown = not _a03_3_builtinLiquidClass(self)
    for widget in (self._ui.criticalTemperature, self._ui.criticalPressure,
                   self._ui.criticalSpecificVolume, self._ui.acentricFactor,
                   self._ui.tripleTemperature, self._ui.triplePressure):
        layout.setRowVisible(widget, self._phase != Phase.SOLID and shown)
    layout.setRowVisible(self._ui.boilingTemperature,
                         self._phase == Phase.LIQUID and ModelsDB.isEnergyModelOn() and shown)


def _a03_3_init(self, *args, **kwargs):
    _MaterialDialog_init_before_a03_3(self, *args, **kwargs)
    self._thermoPropertiesCombo.currentIndexChanged.connect(lambda *_: _a03_3_updateLiquidClassRows(self))
    self._chemicalFormulaEdit.textChanged.connect(lambda *_: _a03_3_updateLiquidClassRows(self))
    _a03_3_updateLiquidClassRows(self)


functools.update_wrapper(_a03_3_init, _MaterialDialog_init_before_a03_3)  # DFX-B2: as above
MaterialDialog.__init__ = _a03_3_init


# RV-X6-3 (FA-A03-6). A blank Young's modulus / Poisson's ratio stays absent, which
# is right for a heat-conduction solid. solidDisplacement reads both E and nu
# (solidDisplacementThermo), so on a structural case a blank box is refused here,
# where the value is entered. Appended (FF-H712).
_acceptBeforeMechanicalRequired = MaterialDialog._accept.__wrapped__


@qasync.asyncSlot()
async def _acceptRequiringMechanicalOnStructural(self):
    if getattr(self, '_showMechanical', False):
        from foamflow.openfoam import solver
        try:
            structural = solver.is_structural_solid()
        except Exception:
            structural = False
        if structural:
            for label, edit in ((self.tr("Young's Modulus E"), self._youngsModulusEdit),
                                (self.tr("Poisson's Ratio nu"), self._poissonsRatioEdit)):
                if not edit.text().strip():
                    await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(
                        'The structural solver needs %s. Enter it.') % label)
                    return
    await _acceptBeforeMechanicalRequired(self)


MaterialDialog._accept = _acceptRequiringMechanicalOnStructural


# FA-A26-2: Maxwell / Giesekus / PTT divide by the relaxation time lambda
# (OpenFOAM 13 Maxwell.C:98, :367), so a blank, zero or negative lambda is
# refused here, where it is entered, instead of being saved as 0.
_acceptBeforeLambdaCheck = MaterialDialog._accept.__wrapped__


@qasync.asyncSlot()
async def _acceptRefusingNonPositiveLambda(self):
    if getattr(self, '_showStressModel', False) and self._stressRegistry.is_viscoelastic(
            self._stressModelCombo.currentData()) and not self._modesEdit.text().strip():
        try:
            ok = float(self._lambdaEdit.text().strip()) > 0
        except ValueError:
            ok = False
        if not ok:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr(
                'The relaxation time lambda must be greater than 0: the viscoelastic '
                'stress model divides by it. Enter lambda.'))
            return
    await _acceptBeforeLambdaCheck(self)


MaterialDialog._accept = MaterialDialog._acceptRefusingNonPositiveLambda = _acceptRefusingNonPositiveLambda


# ---------------------------------------------------------------- S3-1 part b: what OK sends
def _labels(self) -> dict:
    """The field names and messages of materials.material.set, as this window shows them."""
    from foamflow.commands.materials.properties import LABELS
    return {text: self.tr(text) for text in LABELS}


def _refusalTitle(self, refusal):
    """The title and text of a refused OK: a hosted group's ConfigurationException
    is "Model Change Failed" (as `_refusal`), every other refusal "Input Error"."""
    code = ((getattr(refusal, 'errors', None) or [{}])[0]).get('reason')   # the dialog's kind (field code mapped)
    title = self.tr('Model Change Failed') if code == 'configuration' else self.tr('Input Error')
    return title, refusal.message


def _settings(self) -> dict:
    """What the window shows, as the settings of materials.material.set (only
    the keys materials.material.get gives for this material)."""
    from lxml import etree
    from foamflow.commands import session
    from foamflow.commands.materials.properties import JANAF_FIELDS, READ_ONLY, VISCOSITY_FIELDS
    energyOn = ModelsDB.isEnergyModelOn()
    transport = self._ui.transportSpec.currentData()
    specificHeat = self._ui.specificHeatSpec.currentData() if energyOn else SpecificHeatSpecification.CONSTANT
    unchosen = _unchosenThermoTypeLeaves(self)
    ui = self._ui
    s = {'name': ui.name.text(), 'openfoam_name': self._openfoamNameEdit.text(),
         'density': ui.densitySpec.currentData().value, 'density_constant': ui.constantDensity.text(),
         'rpolynomial_c': self._rPolynomialCEdit.text(),
         'boussinesq_rho0': ui.boussinesqRho0.text(), 'boussinesq_T0': ui.boussinesqT0.text(),
         'boussinesq_beta': ui.boussinesqBeta.text(), 'perfect_fluid_rho0': ui.perfectFluidRho0.text(),
         'perfect_fluid_T': ui.perfectFluidT.text(), 'perfect_fluid_beta': ui.perfectFluidBeta.text(),
         'specific_heat': specificHeat.value, 'specific_heat_constant': ui.constantSpecificHeat.text(),
         'transport': transport.value, 'viscosity': ui.viscosityConstant.text(),
         'sutherland_coefficient': ui.sutherlandCoefficient.text(),
         'sutherland_temperature': ui.sutherlandTemperature.text(),
         'thermal_conductivity': ui.thermalConductivityConstant.text(),
         'prandtl_number': self._constantPrandtlEdit.text(), 'molecular_weight': ui.molecularWeight.text(),
         'elements': self._elementsEdit.text(), 'chemical_formula': self._chemicalFormulaEdit.text(),
         'critical_temperature': ui.criticalTemperature.text(), 'critical_pressure': ui.criticalPressure.text(),
         'critical_specific_volume': ui.criticalSpecificVolume.text(),
         'triple_temperature': ui.tripleTemperature.text(), 'triple_pressure': ui.triplePressure.text(),
         'standard_state_enthalpy': ui.standardStateEnthalpy.text(),
         'reference_temperature': ui.referenceTemperature.text(), 'hs_ref': self._hsRefEdit.text(),
         'es_ref': self._esRefEdit.text(), 'acentric_factor': ui.acentricFactor.text(),
         'thermo_type': '' if 'type' in unchosen else self._thermoTypeCombo.currentText(),
         'energy': '' if 'energy' in unchosen else self._energyCombo.currentText(),
         'thermo_properties': self._thermoPropertiesCombo.currentData() or '',
         'normal_boiling_temperature': ui.boilingTemperature.text(),
         'stress_model': self._stressModelCombo.currentData(), 'nuM': self._nuMEdit.text(),
         'lambda': self._lambdaEdit.text(), 'alphaG': self._alphaGEdit.text(),
         'epsilon': self._epsilonPTTEdit.text(), 'modes': self._modesEdit.text(),
         'residual_alpha': self._residualAlphaEdit.text(), 'sigmay': self._sigmayEdit.text(),
         'phase_turbulence': self._phaseTurbulenceCombo.currentData() or '',
         'youngs_modulus': self._youngsModulusEdit.text(), 'poissons_ratio': self._poissonsRatioEdit.text(),
         'thermal_expansion': self._thermalExpansionEdit.text()}
    # the Edit dialogs' values (None: the stored value stands)
    janaf = self._specificHeats[SpecificHeatSpecification.JANAF]
    law = self._viscosities[transport]
    s.update(density_polynomial=self._polynomialDensity or None,
             specific_heat_polynomial=self._specificHeats[SpecificHeatSpecification.POLYNOMIAL] or None,
             janaf={f: getattr(janaf, f) for f in JANAF_FIELDS} if janaf else None,
             viscosity_polynomial=self._viscosities[TransportSpecification.POLYNOMIAL] or None,
             viscosity_model=None, thermal_conductivity_polynomial=self._polynomialThermalConductivity or None)
    if law and transport.value in VISCOSITY_FIELDS:
        s['viscosity_model'] = (
            {'function': etree.tostring(law.toElement('function'), encoding='unicode')}
            if transport == TransportSpecification.STRAIN_RATE_FUNCTION
            else {f: getattr(law, f) for f in VISCOSITY_FIELDS[transport.value]})
    for leaf, widget in (('saturationPressure', ui.saturationPressure),
                         ('enthalpyOfVaporization', ui.enthalpyOfVaporization),
                         ('dropletSurfaceTension', ui.dropletSurfaceTension)):
        key = {'saturationPressure': 'saturation_pressure', 'enthalpyOfVaporization': 'enthalpy_of_vaporization',
               'dropletSurfaceTension': 'droplet_surface_tension'}[leaf]
        data = getattr(self, '_' + leaf, None)          # FF-0244: an absent leaf stays absent
        if data is not None:
            widget.updateData(data)
            s[key] = etree.tostring(data.toElement(leaf), encoding='unicode')
        else:
            s[key] = None
    # the hosted groups
    tables = self._tabulated.data()
    s['tabulated'] = {'enabled': tables.enabled, 'hf': tables.hf, 'sf': tables.sf,
                      'tables': {k: {'pLow': t.pLow, 'pHigh': t.pHigh, 'TLow': t.TLow, 'THigh': t.THigh,
                                     'values': [list(r) for r in t.values]} for k, t in tables.tables.items()}}
    s['thermo_extras'] = {key: self._thermoExtras._value(row, editor)
                          for key, (row, editor) in self._thermoExtras._editors.items()}
    s['solid_tables'] = {'cv': self._solidTables._cv.toPlainText(), 'kappa': self._solidTables._kappa.toPlainText()}
    s['phase_change'] = {key: edit.text() for key, edit in self._phaseChange._editors.items()}
    shown = session().call('materials.material.get', {'mid': self._mid})
    if getattr(self, '_showMechanical', False):      # the Mechanical rows, when the window shows them
        from foamflow.commands.materials.properties import MECHANICAL_KEYS
        shown = {**shown, **{k: None for k in MECHANICAL_KEYS}}
    return {k: v for k, v in s.items() if k in shown and k not in READ_ONLY}


MaterialDialog.settings = _settings


# T9-R2 job C (appended so no cited line moves, FF-H712): incompressiblePerfectGas stays offered;
# OpenFOAM 13 ships no pre-built combination with it, so the run host needs a C++ compiler. The
# selector shows the note under it while that option is selected (and as the item's tooltip), and
# the after-OK run-time compiler notice names it. One text: foamflow/base/material/run_host_compiler.py.
def _installRunHostHint(self):
    from foamflow.base.material.run_host_compiler import installDensityRunHostHint, placeUnder
    self._densityRunHostHint = installDensityRunHostHint(self._ui.densitySpec, placeUnder(self._ui.widget_90))


_compilerNoticeBeforeIpg = compilerNotice


def compilerNotice(phase, density, specificHeat, transport) -> str | None:  # noqa: F811 - extends the one above
    from foamflow.base.material.run_host_compiler import densityRunHostNote
    notice = _compilerNoticeBeforeIpg(phase, density, specificHeat, transport)
    ipg = densityRunHostNote(density) if phase != Phase.SOLID else ''
    return '\n\n'.join(t for t in (notice, ipg) if t) or None


# FF-0770 (2026-11-30): the polymer relaxation time lambda divides (its rule refuses 0), so its box is strictly
# positive; the box built in __init__ keeps its line.
_init_before_ff0770 = MaterialDialog.__init__


def _init_ff0770(self, *args, **kwargs):
    _init_before_ff0770(self, *args, **kwargs)
    from foamflow.view.widgets.numeric_validators import StrictlyPositiveDoubleValidator
    self._lambdaEdit.setValidator(StrictlyPositiveDoubleValidator(0.0, 1e30, 10, self._lambdaEdit))


import functools  # noqa: E402  AB1.U3 2026-12-05: update_wrapper keeps __init__'s annotations for the fixture census
functools.update_wrapper(_init_ff0770, _init_before_ff0770)
MaterialDialog.__init__ = _init_ff0770


# ---------------------------------------------------------------------- GW.6 (materials/01_material_edit)
# Widget decision out_D1 materials/01_material_edit (adopt, Gemini; owner approved 2026-12-07): the
# 2,100 px scroll becomes the Name rows over five tabs.
#   Properties   Density (equation of state), Specific heat, Transport (with the constant-transport
#                Prandtl number), the Temperature Tables, and "Thermophysical package (derived)"
#                (Thermo package, Energy form, Thermo properties, Include dp/dt term) collapsed.
#   Constants    Identity, Reference state (Hf, Tref, hsRef, esRef, Sf), Critical and triple point,
#                Liquid (saturation pressure, latent heat, boiling T, surface tension), Solid-liquid.
#   Tabulated (p, T)  the switch; hf, sf and the six tables are hidden while it is off.
#   Advanced     Equation of state / Thermo / Transport overrides, icoTabulated tables, solid options.
#   Rheology / Solid  stress model rows, viscosity model, Young's modulus, Poisson's ratio, alphav.
# Every row is moved with its label (takeRow / addRow), never rebuilt; object names, load, save and
# settings() are unchanged. The visibility rules the dialog already has keep working: the forms the
# rows came from (otherProperties, the thermo-extras form) route setRowVisible / isRowVisible /
# labelForField of a moved row to the form that now holds it, and a group, section or tab shows
# while one of its rows does. A tab, section or group that is hidden still loads and saves.
# DF-10 / DF-11 (defaults audit 2026-12-07, owner approved): triple point T/p, normal boiling T and
# the thermal expansion alphav may be empty; an empty one shows "no default" and the dialog stores ''
# (alphav no longer loads the invented 1.1e-05 when nothing is stored). v13 reads them with no
# default: liquidProperties.C:78-80, solidDisplacementThermo.C:47-48.
# Appended after the last cited line of this file (FF-H712).
NO_DEFAULT = 'no default'
_GW6_TAB_PAGES = (('materialPropertiesTab', 'Properties'), ('materialConstantsTab', 'Constants'),
                  ('materialTabulatedTab', 'Tabulated (p, T)'), ('materialAdvancedTab', 'Advanced'),
                  ('materialRheologySolidTab', 'Rheology / Solid'))


class _FormRoutes:
    """The rows moved out of one QFormLayout: field -> (form now holding it, refresh callback)."""

    def __init__(self, source):
        self.source = source
        self.moved = {}
        self._setRowVisible = source.setRowVisible
        self._isRowVisible = source.isRowVisible
        self._labelForField = source.labelForField
        source.setRowVisible = self.setRowVisible
        source.isRowVisible = self.isRowVisible
        source.labelForField = self.labelForField

    def setRowVisible(self, row, on):
        target = self.moved.get(row) if not isinstance(row, int) else None
        if target is None:
            return self._setRowVisible(row, on)
        form, refresh = target
        form.setRowVisible(row, on)
        refresh()

    def isRowVisible(self, row):
        target = self.moved.get(row) if not isinstance(row, int) else None
        return self._isRowVisible(row) if target is None else target[0].isRowVisible(row)

    def labelForField(self, field):
        target = self.moved.get(field)
        return self._labelForField(field) if target is None else target[0].labelForField(field)


def _gw6NewForm(parent):
    form = QFormLayout(parent)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return form


def _gw6MoveRow(routes, field, form, refresh):
    """Move one row (label and field) from routes.source to form, keeping its visibility."""
    source = routes.source
    visible = routes._isRowVisible(field)
    taken = source.takeRow(field)
    label = taken.labelItem.widget() if taken.labelItem is not None else None
    if label is not None:
        form.addRow(label, field)
    else:
        form.addRow(field)
    form.setRowVisible(field, visible)
    routes.moved[field] = (form, refresh)


def _gw6AnyRowShown(form) -> bool:
    for r in range(form.rowCount()):
        if form.isRowVisible(r):
            return True
    return False


def _regroupMaterialDialog(self):
    from PySide6.QtWidgets import QGroupBox, QScrollArea, QTabWidget, QWidget, QVBoxLayout
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup

    ui = self._ui
    contents = ui.dialogContents.layout()
    other = _FormRoutes(cast(QFormLayout, ui.otherProperties.layout()))
    extras = _FormRoutes(self._thermoExtras._form)
    self._gw6Routes = (other, extras)

    # the name rows stay on top; the old section headers (repeated by the group titles) are hidden
    from foamflow.view.widgets.layout_items import isEmptySlot, layoutWidgets  # no bare itemAt wrappers
    for w in layoutWidgets(contents):
        if w is not None and not w.objectName() and type(w) in (QLabel, QFrame):
            w.setVisible(False)
    ui.groupBox.setTitle(self.tr('Density (equation of state)'))

    tabs = QTabWidget(ui.dialogContents)
    tabs.setObjectName('materialTabs')
    self._materialTabs = tabs
    pages = {}
    for name, title in _GW6_TAB_PAGES:
        scroll = QScrollArea()
        scroll.setObjectName(name)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        page.setObjectName(name + 'Page')
        box = QVBoxLayout(page)
        scroll.setWidget(page)
        tabs.addTab(scroll, self.tr(title))
        pages[name] = (scroll, box)
    groups = {name: [] for name in pages}     # tab -> the widgets whose visibility makes the tab shown

    def refreshTabs():
        for index, (name, _title) in enumerate(_GW6_TAB_PAGES):
            if name in ('materialPropertiesTab', 'materialConstantsTab'):
                continue
            shown = any(not w.isHidden() for w in groups[name])
            tabs.setTabVisible(index, shown)

    def group(tab, objectName, title):
        box = QGroupBox(self.tr(title))
        box.setObjectName(objectName)
        form = _gw6NewForm(box)
        pages[tab][1].addWidget(box)
        groups[tab].append(box)

        def refresh():
            box.setVisible(_gw6AnyRowShown(form))
            refreshTabs()
        return form, refresh

    def move(routes, fields, form, refresh):
        for field in fields:
            if field is not None:
                _gw6MoveRow(routes, field, form, refresh)
        refresh()

    def extra(key):
        entry = self._thermoExtras._editors.get(key)
        return entry[1] if entry is not None else None

    # ---- Properties
    props = pages['materialPropertiesTab'][1]
    for w in (ui.groupBox, ui.specificHeatGroup, ui.transportGroup, self._solidTables):
        contents.removeWidget(w)
        props.addWidget(w)
    prandtl = QWidget(ui.transportGroup)
    prandtl.setObjectName('constantPrandtlRow')
    prandtlForm = _gw6NewForm(prandtl)
    prandtlForm.setContentsMargins(0, 0, 0, 0)
    ui.transportGroup.layout().addWidget(prandtl)
    move(other, [self._constantPrandtlEdit], prandtlForm,
         lambda: prandtl.setVisible(_gw6AnyRowShown(prandtlForm)))
    package = CollapsibleGroup(self.tr('Thermophysical package (derived)'), 'thermoPackageSection')
    packageBody = QWidget()
    packageForm = _gw6NewForm(packageBody)
    packageForm.setContentsMargins(0, 0, 0, 0)
    package.setBodyWidget(packageBody)
    props.addWidget(package)

    def refreshPackage():
        package.setVisible(_gw6AnyRowShown(packageForm))
    move(other, [self._thermoTypeCombo, self._energyCombo, self._thermoPropertiesCombo], packageForm, refreshPackage)
    move(extras, [extra('dpdt'), extra('pressureWorkAlphaLimit')], packageForm, refreshPackage)
    props.addStretch(1)

    # ---- Constants
    form, refresh = group('materialConstantsTab', 'materialIdentityGroup', 'Identity')
    move(other, [self._chemicalFormulaEdit, ui.molecularWeight, self._elementsEdit, ui.emissivity], form, refresh)
    form, refresh = group('materialConstantsTab', 'materialReferenceStateGroup', 'Reference state')
    move(other, [ui.standardStateEnthalpy, ui.referenceTemperature, self._hsRefEdit, self._esRefEdit], form, refresh)
    move(extras, [extra('standardStateEntropy')], form, refresh)
    form, refresh = group('materialConstantsTab', 'materialCriticalPointGroup', 'Critical and triple point')
    move(other, [ui.criticalTemperature, ui.criticalPressure, ui.criticalSpecificVolume, ui.acentricFactor,
                 ui.tripleTemperature, ui.triplePressure], form, refresh)
    form, refresh = group('materialConstantsTab', 'materialLiquidGroup', 'Liquid')
    move(other, [ui.saturationPressure, ui.enthalpyOfVaporization, ui.boilingTemperature,
                 ui.dropletSurfaceTension], form, refresh)
    contents.removeWidget(self._phaseChange)
    pages['materialConstantsTab'][1].addWidget(self._phaseChange)
    pages['materialConstantsTab'][1].addStretch(1)

    # ---- Tabulated (p, T)
    contents.removeWidget(self._tabulated)
    pages['materialTabulatedTab'][1].addWidget(self._tabulated)
    pages['materialTabulatedTab'][1].addStretch(1)
    groups['materialTabulatedTab'].append(self._tabulated)
    _gw6HideTablesWhileOff(self._tabulated)

    # ---- Advanced
    form, refresh = group('materialAdvancedTab', 'materialEosOverridesGroup', 'Equation of state overrides')
    move(extras, [extra('eosVariant'), extra('eosCoeffs')], form, refresh)
    move(other, [self._rPolynomialCEdit], form, refresh)
    form, refresh = group('materialAdvancedTab', 'materialThermoOverridesGroup', 'Thermo overrides')
    move(extras, [extra('fluidThermoModel'), extra('fluidThermoCoeffs'), extra('liquidOverrides')], form, refresh)
    form, refresh = group('materialAdvancedTab', 'materialTransportOverridesGroup', 'Transport overrides')
    move(extras, [extra('transportModel'), extra('transportCoeffs'), extra('constKappa')], form, refresh)
    form, refresh = group('materialAdvancedTab', 'materialIcoTabulatedGroup', 'icoTabulated tables')
    move(extras, [extra(k) for k in ('tabRho', 'tabCp', 'tabMu', 'tabKappa')], form, refresh)
    form, refresh = group('materialAdvancedTab', 'materialSolidOptionsGroup', 'Solid thermo options')
    move(extras, [extra(k) for k in ('solidModel', 'Kappa', 'rhoType', 'rhoZones', 'CvType', 'CvZones',
                                     'kappaType', 'kappaZones', 'solidPropertiesClass', 'solidTransport',
                                     'solidTransportCoeffs', 'solidThermoModel', 'solidThermoCoeffs')], form, refresh)
    rest = [extras.source.itemAt(r, QFormLayout.ItemRole.FieldRole).widget()
            for r in range(extras.source.rowCount())
            if extras.source.itemAt(r, QFormLayout.ItemRole.FieldRole) is not None]
    if rest:                                  # a row added to ROWS later still has a home
        form, refresh = group('materialAdvancedTab', 'materialOtherOptionsGroup', 'Other options')
        move(extras, rest, form, refresh)
    contents.removeWidget(self._thermoExtras)
    pages['materialAdvancedTab'][1].addWidget(self._thermoExtras)
    self._thermoExtras.setVisible(False)      # its rows live in the groups above
    pages['materialAdvancedTab'][1].addStretch(1)

    # ---- Rheology / Solid
    form, refresh = group('materialRheologySolidTab', 'materialStressModelGroup', 'Stress model')
    move(other, [self._stressModelCombo, self._phaseTurbulenceCombo, self._nuMEdit, self._lambdaEdit,
                 self._alphaGEdit, self._epsilonPTTEdit, self._modesEdit, self._residualAlphaEdit,
                 self._sigmayEdit, self._gnViscosityModelCombo, self._gnNote], form, refresh)
    form, refresh = group('materialRheologySolidTab', 'materialSolidMechanicsGroup', 'Solid mechanics')
    move(other, [self._youngsModulusEdit, self._poissonsRatioEdit, self._thermalExpansionEdit], form, refresh)
    pages['materialRheologySolidTab'][1].addStretch(1)

    # the old scroll held dialogContents and the (now empty) Other Properties box: dialogContents
    # (which the solver-active lock disables) goes back into the dialog, the scroll is hidden
    oldScroll = ui.dialogContents.parentWidget()
    while oldScroll is not None and not isinstance(oldScroll, QScrollArea):
        oldScroll = oldScroll.parentWidget()
    outer = self.layout()
    for i in reversed(range(contents.count())):          # the trailing stretch: the tabs take the height
        # isEmptySlot reads the slot without wrapping the item
        if isEmptySlot(contents, i):
            contents.takeAt(i)          # a spacer only: takeAt of an empty slot frees nothing still held
    contents.addWidget(tabs, 1)
    ui.otherPropertiesContainer.setVisible(False)
    if oldScroll is not None:
        outer.removeWidget(oldScroll)
        oldScroll.setVisible(False)
        outer.insertWidget(0, ui.dialogContents, 1)

    for edit in (ui.tripleTemperature, ui.triplePressure, ui.boilingTemperature, self._thermalExpansionEdit):
        edit.setPlaceholderText(self.tr(NO_DEFAULT))      # DF-10 / DF-11
    refreshTabs()
    tabs.setCurrentIndex(0)
    self.resize(max(self.width(), 720), max(self.height(), 760))


def _gw6HideTablesWhileOff(widget):
    """Tabulated (p, T): hf, sf and the tables are hidden, not greyed, while the switch is off. The
    body's own enabled state (set by the switch and by setSpecTable) decides, so load / save and the
    Table-specification lock are untouched."""
    from PySide6.QtCore import QEvent, QObject
    body = widget._body

    class _Follow(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.EnabledChange:
                body.setVisible(body.isEnabledTo(widget))
            return False

    widget._gw6Follow = _Follow(body)
    body.installEventFilter(widget._gw6Follow)
    body.setVisible(body.isEnabledTo(widget))


_init_before_gw6 = MaterialDialog.__init__


def _init_gw6(self, *args, **kwargs):
    _init_before_gw6(self, *args, **kwargs)
    _regroupMaterialDialog(self)


functools.update_wrapper(_init_gw6, _init_before_gw6)
MaterialDialog.__init__ = _init_gw6

_load_before_df11 = MaterialDialog._load


def _load_df11(self):
    """DF-11: alphav shows what is stored, or nothing (the old load put the writer's 1.1e-05 in)."""
    _load_before_df11(self)
    if getattr(self, '_showMechanical', False):
        db = coredb.CoreDB()
        if not db.exists(self._xpath + '/thermal/thermalExpansionCoeff'):
            self._thermalExpansionEdit.setText('')


functools.update_wrapper(_load_df11, _load_before_df11)
MaterialDialog._load = _load_df11


# FF-0989 (R11.14 lane B): the Sutherland Prandtl number is a setting of materials.material.set again. FA-RG2-5
# (4080e1f0) hid the field because OpenFOAM 13 sutherlandTransport reads only As and Ts; its one v13 reader is the
# smoluchowskiJumpT wall condition (shockFluid, smoluchowskiJumpTFvPatchScalarField.C:157-166, lookup with no
# default). Blank means not set (nothing is written); the set refuses a blank one when such a wall needs it.
# Appended so no cited line moves (FF-H712).
_settings_before_ff0989 = MaterialDialog.settings


def _settingsWithSutherlandPr(self) -> dict:
    s = _settings_before_ff0989(self)
    if 'sutherland_coefficient' in s:            # the keys materials.material.get gives a gas material
        s['sutherland_prandtl_number'] = self._ui.sutherlandPrandtlNumber.text()
    return s


MaterialDialog.settings = _settingsWithSutherlandPr
