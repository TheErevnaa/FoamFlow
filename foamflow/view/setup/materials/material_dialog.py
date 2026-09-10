#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
from typing import cast
from PySide6.QtWidgets import QFormLayout, QFrame, QLabel
from PySide6.QtGui import QDoubleValidator
import qasync

from foamflow.base.base import Function1Scalar
from foamflow.base.constants import Function1Type
from foamflow.base.material.database import materialsBase
from foamflow.base.material.material import Phase, MaterialType, SpecificHeatSpecification, DensitySpecification, TransportSpecification
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.configurations import ConfigurationException
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.view.setup.materials.thermos_dialog import ThermosDialog
from foamflow.view.widgets.number_input_dialog import PolynomialDialog
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow_core.qt_utils import allDirectChildrenAreHidden
from widgets.async_message_box import AsyncMessageBox


from .material_dialog_ui import Ui_MaterialDialog
from .janaf_dialog import JanafDialog
from .viscosity_carreau_dialog import ViscosityCarreauDialog
from .viscosity_cross_dialog import ViscosityCrossDialog
from .viscosity_herschel_bulkley_dialog import ViscosityHerschelBulkleyDialog
from .viscosity_non_newtonian_power_law_dialog import ViscosityNonNewtonianPowerLawDialog
from .viscosity_casson_dialog import ViscosityCassonDialog
from .viscosity_strain_rate_function_dialog import ViscosityStrainRateFunctionDialog
from foamflow.view.theming import status_colors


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
            lbl.setStyleSheet(f'color: {status_colors.muted()}; padding-top: 6px; padding-bottom: 2px;')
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
        is_multiphase = ModelsDB.isMultiphaseModelOn()
        name_form.setRowVisible(self._openfoamNameEdit, is_multiphase)
        db = coredb.CoreDB()
        self._phase = Phase(db.getValue(self._xpath + '/phase'))
        self._polynomialDensity = None
        self._specificHeats = {
            SpecificHeatSpecification.POLYNOMIAL: None,
            SpecificHeatSpecification.JANAF: None
        }
        self._polynomialThermalConductivity = None
        self._polynomialDialog = None
        self._viscosities = {
            TransportSpecification.POLYNOMIAL: None,
            TransportSpecification.CROSS_POWER_LAW: None,
            TransportSpecification.HERSCHEL_BULKLEY: None,
            TransportSpecification.BIRD_CARREAU: None,
            TransportSpecification.POWER_LAW: None,
            TransportSpecification.CASSON: None,
            TransportSpecification.STRAIN_RATE_FUNCTION: None,
        }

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

        layout.setRowVisible(self._ui.saturationPressure, self._phase  == Phase.LIQUID and energyOn)
        layout.setRowVisible(self._ui.enthalpyOfVaporization, self._phase == Phase.LIQUID and energyOn)
        layout.setRowVisible(self._ui.boilingTemperature, self._phase  == Phase.LIQUID and energyOn)
        layout.setRowVisible(self._ui.dropletSurfaceTension, self._phase  == Phase.LIQUID)

        layout.setRowVisible(self._ui.absorptionCoefficient, False)  # hide until Radiation is implemented
        layout.setRowVisible(self._ui.emissivity, False)  # hide until Radiation is implemented

        # Expose thermoType header and energy form selectors
        from PySide6.QtWidgets import QComboBox
        self._thermoTypeCombo = QComboBox(self)
        self._thermoTypeCombo.setObjectName('thermoTypeCombo')
        self._thermoTypeCombo.addItems(['heRhoThermo', 'hePsiThermo'])
        self._energyCombo = QComboBox(self)
        self._energyCombo.setObjectName('energyCombo')
        self._energyCombo.addItems(['sensibleEnthalpy', 'sensibleInternalEnergy', 'enthalpy', 'internalEnergy'])

        self._chemicalFormulaEdit = QLineEdit(self)
        self._chemicalFormulaEdit.setObjectName('chemicalFormulaEdit')
        self._chemicalFormulaEdit.setToolTip(self.tr(
            'Chemical formula (e.g. C7H16) used for species naming in '
            'multicomponent mixtures.'))
        layout.addRow(self.tr('Chemical Formula'), self._chemicalFormulaEdit)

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
        layout.addRow(self.tr('Stress Model'), self._stressModelCombo)
        layout.addRow(self.tr('Polymer ν (nuM) [m²/s]'), self._nuMEdit)
        layout.addRow(self.tr('Relaxation time λ [s]'), self._lambdaEdit)
        layout.addRow(self.tr('Giesekus αG [-]'), self._alphaGEdit)
        # Stress model is a laminar / fluid-phase concept.
        self._showStressModel = self._phase != Phase.SOLID
        layout.setRowVisible(self._stressModelCombo, self._showStressModel)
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

        self._ui.specificHeatGroup.setVisible(energyOn)

        self._ui.viscositySutherlandGroup.setVisible(self._phase == Phase.GAS)

        self._ui.viscosityGroup.setVisible(self._phase != Phase.SOLID)
        self._ui.thermalConductivityGroup.setVisible(energyOn)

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

            self._ui.saturationPressure.setup(types)
            self._ui.enthalpyOfVaporization.setup(types)
            self._ui.dropletSurfaceTension.setup(types)

        # --- Step 2: Add stretch to push content to top when sections are hidden ---
        self._ui.dialogContents.layout().addStretch()

        # --- Tab order fix ---
        # _thermoTypeCombo and _energyCombo were appended programmatically
        # after the Designer-generated otherProperties form. Re-link them
        # so that keyboard Tab from the last static row reaches these combos
        # and then the OK button.
        self.setTabOrder(self._thermoTypeCombo, self._energyCombo)
        self.setTabOrder(self._energyCombo, self._ui.ok)

        # P3-B: Add Reset button to button bar
        from PySide6.QtWidgets import QPushButton
        self._resetButton = QPushButton(self.tr("Reset to Defaults"), self)
        self._resetButton.setObjectName('resetButton')
        self._resetButton.setToolTip(self.tr(
            "Discard changes and reload material properties from saved project data."))
        button_layout = self._ui.ok.parentWidget().layout()
        ok_index = button_layout.indexOf(self._ui.ok)
        button_layout.insertWidget(ok_index, self._resetButton)

        self._connectSignalsSlots()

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
        layout.setRowVisible(self._nuMEdit, self._showStressModel and viscoelastic)
        layout.setRowVisible(self._lambdaEdit, self._showStressModel and viscoelastic)
        layout.setRowVisible(self._alphaGEdit, self._showStressModel and giesekus)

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

        if self._phase == Phase.GAS:
            self._ui.sutherlandCoefficient.setText(_optional(self._xpath + '/transport/sutherland/coefficient'))
            self._ui.sutherlandTemperature.setText(_optional(self._xpath + '/transport/sutherland/temperature'))
            self._ui.sutherlandPrandtlNumber.setText(
                _optional(self._xpath + '/transport/sutherland/prandtlNumber') or '0.7')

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

            self._ui.acentricFactor.setText(_optional(self._xpath + '/acentricFactor'))

            # Load thermoType and energy selectors
            if db.exists(self._xpath + '/thermoType/type'):
                self._thermoTypeCombo.setCurrentText(db.getValue(self._xpath + '/thermoType/type'))
            else:
                from foamflow.coredb.general_db import GeneralDB
                if GeneralDB.isCompressible() and not ModelsDB.isMultiphaseModelOn():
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
                        data = Function1Scalar.fromElement(db.getElement(self._xpath + '/' + leaf))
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

        if self._showMechanical:
            if db.exists(self._xpath + '/mechanical/youngsModulus'):
                self._youngsModulusEdit.setText(db.getValue(self._xpath + '/mechanical/youngsModulus'))
            if db.exists(self._xpath + '/mechanical/poissonsRatio'):
                self._poissonsRatioEdit.setText(db.getValue(self._xpath + '/mechanical/poissonsRatio'))
        self._updateStressModelVisibility()


    @qasync.asyncSlot()
    async def _accept(self):
        name = self._ui.name.text().strip()
        if name != self._name and MaterialDB.isMaterialExists(name):
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr(f'Material name "{name}" is already exists.'))
            return

        densitySpec = self._ui.densitySpec.currentData()

        if ModelsDB.isEnergyModelOn():  # specific heat is hidden if energer is turned off
            specificHeatSpec = self._ui.specificHeatSpec.currentData()
        else:
            specificHeatSpec = SpecificHeatSpecification.CONSTANT

        transportSpec = self._ui.transportSpec.currentData()

        if  self._type != MaterialType.SPECIE and not materialsBase.validateThermos(self._type, self._phase, densitySpec, specificHeatSpec, transportSpec):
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

        try:
            with coredb.CoreDB() as db:
                db.setValue(self._xpath + '/name', name, self.tr('Name'))

                ofname = self._openfoamNameEdit.text().strip()
                if not db.exists(self._xpath + '/openfoamName'):
                    db.addElementFromString(self._xpath, '<openfoamName xmlns="https://foamflow.org"/>')
                db.setValue(self._xpath + '/openfoamName', ofname)

                db.setValue(self._xpath + '/density/specification', densitySpec.value,
                            self.tr('Density Specification'))

                if densitySpec == DensitySpecification.CONSTANT:
                    db.setValue(self._xpath + '/density/constant', self._ui.constantDensity.text(),
                                self.tr('Density Value'))

                elif densitySpec == DensitySpecification.POLYNOMIAL:
                    if self._polynomialDensity:
                        db.setValue(self._xpath + '/density/polynomial',
                                      self._polynomialDensity, self.tr('Density Polynomial'))
                    elif db.getValue(self._xpath + '/density/polynomial') == '':
                        await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                            self.tr('Edit Density Polynomial.'))
                        return

                elif densitySpec == DensitySpecification.R_POLYNOMIAL:
                    if self._rPolynomialCEdit.text().strip():
                        if not db.exists(self._xpath + '/density/rPolynomial'):
                            db.addElementFromString(
                                self._xpath + '/density',
                                '<rPolynomial xmlns="https://foamflow.org"><C/></rPolynomial>')
                        db.setValue(self._xpath + '/density/rPolynomial/C',
                                    self._rPolynomialCEdit.text(),
                                    self.tr('rPolynomial Density Coefficients'))

                elif densitySpec == DensitySpecification.REAL_GAS_PENG_ROBINSON:
                    db.setValue(self._xpath + '/density/constant', self._ui.constantDensity.text(),
                                self.tr('Density Value'))

                elif densitySpec == DensitySpecification.BOUSSINESQ:
                    db.setValue(self._xpath + '/density/boussinesq/rho0', self._ui.boussinesqRho0.text(),
                                self.tr('Reference Density'))
                    db.setValue(self._xpath + '/density/boussinesq/T0', self._ui.boussinesqT0.text(),
                                self.tr('Reference Temperature'))
                    db.setValue(self._xpath + '/density/boussinesq/beta', self._ui.boussinesqBeta.text(),
                                self.tr('Thermal Expansion Coefficient'))

                elif densitySpec == DensitySpecification.PERFECT_FLUID:
                    db.setValue(self._xpath + '/density/perfectFluid/rho0', self._ui.perfectFluidRho0.text(),
                                self.tr('Reference Density'))
                    db.setValue(self._xpath + '/density/perfectFluid/T', self._ui.perfectFluidT.text(),
                                self.tr('Reference Temperature'))
                    db.setValue(self._xpath + '/density/perfectFluid/beta', self._ui.perfectFluidBeta.text(),
                                self.tr('Compressibility'))

                if ModelsDB.isEnergyModelOn():  # specific heat is hidden if energer is turned off
                    db.setValue(self._xpath + '/specificHeat/specification', specificHeatSpec.value,
                                self.tr('Specific Heat Specification'))

                    if specificHeatSpec == SpecificHeatSpecification.CONSTANT:
                        db.setValue(self._xpath + '/specificHeat/constant',
                                      self._ui.constantSpecificHeat.text(), self.tr('Specific Heat Value'))

                    else:
                        specificHeat = self._specificHeats[specificHeatSpec]
                        if specificHeatSpec == SpecificHeatSpecification.POLYNOMIAL:
                            if specificHeat:
                                db.setValue(self._xpath + '/specificHeat/polynomial', specificHeat,
                                            self.tr('Specific Heat Polynomial'))
                            elif db.getValue(self._xpath + '/specificHeat/polynomial') == '':
                                await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                                    self.tr('Edit Specific Heat Polynomial.'))
                                return

                        elif specificHeatSpec == SpecificHeatSpecification.JANAF:
                            if specificHeat:
                                db.setValue(self._xpath + '/specificHeat/janaf/lowTemperature',
                                            specificHeat.lowTemperature)
                                db.setValue(self._xpath + '/specificHeat/janaf/commonTemperature',
                                            specificHeat.commonTemperature)
                                db.setValue(self._xpath + '/specificHeat/janaf/highTemperature',
                                            specificHeat.highTemperature)
                                db.setValue(self._xpath + '/specificHeat/janaf/lowCoefficients',
                                            specificHeat.lowCoefficients)
                                db.setValue(self._xpath + '/specificHeat/janaf/highCoefficients',
                                            specificHeat.highCoefficients)

                else:  # Energy Off
                    specificHeatSpec = SpecificHeatSpecification.CONSTANT

                db.setValue(self._xpath + '/transport/specification', transportSpec.value,
                            self.tr('Transport Specification'))

                if self._phase != Phase.SOLID:
                    if transportSpec == TransportSpecification.CONSTANT:
                        db.setValue(self._xpath + '/transport/viscosity',
                                      self._ui.viscosityConstant.text(), self.tr('Viscosity Value'))

                    elif transportSpec == TransportSpecification.SUTHERLAND:
                        db.setValue(self._xpath + '/transport/sutherland/coefficient',
                                      self._ui.sutherlandCoefficient.text(), self.tr('Sutherland Coefficient'))
                        db.setValue(self._xpath + '/transport/sutherland/temperature',
                                      self._ui.sutherlandTemperature.text(), self.tr('Sutherland Temperature'))
                        db.setValue(self._xpath + '/transport/sutherland/prandtlNumber',
                                      self._ui.sutherlandPrandtlNumber.text(),
                                      self.tr('Sutherland Prandtl Number'))

                    elif transportSpec == TransportSpecification.POLYNOMIAL:
                            viscosity = self._viscosities[transportSpec]
                            if viscosity:
                                db.setValue(self._xpath + '/transport/polynomial/viscosity', viscosity,
                                            self.tr('Viscosity Polynomial'))
                            elif db.getValue(self._xpath + '/transport/polynomial/viscosity') == '':
                                await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                                    self.tr('Edit Viscosity Polynomial.'))
                                return

                    elif viscosity := self._viscosities[transportSpec]:  # Non-Newtonian Fluid models
                        properties = []
                        if transportSpec == TransportSpecification.CROSS_POWER_LAW:
                            properties.append(('/transport/cross/zeroShearViscosity', viscosity.zeroShearViscosity))
                            properties.append(
                                ('/transport/cross/infiniteShearViscosity', viscosity.infiniteShearViscosity))
                            properties.append(('/transport/cross/naturalTime', viscosity.naturalTime))
                            properties.append(('/transport/cross/powerLawIndex', viscosity.powerLawIndex))
                        elif transportSpec == TransportSpecification.HERSCHEL_BULKLEY:
                            properties.append(
                                ('/transport/herschelBulkley/zeroShearViscosity', viscosity.zeroShearViscosity))
                            properties.append(
                                ('/transport/herschelBulkley/yieldStressThreshold', viscosity.yieldStressThreshold))
                            properties.append(
                                ('/transport/herschelBulkley/consistencyIndex', viscosity.consistencyIndex))
                            properties.append(('/transport/herschelBulkley/powerLawIndex', viscosity.powerLawIndex))
                        elif transportSpec == TransportSpecification.BIRD_CARREAU:
                            properties.append(
                                ('/transport/carreau/zeroShearViscosity', viscosity.zeroShearViscosity))
                            properties.append(
                                ('/transport/carreau/infiniteShearViscosity', viscosity.infiniteShearViscosity))
                            properties.append(('/transport/carreau/relaxationTime', viscosity.relaxationTime))
                            properties.append(('/transport/carreau/powerLawIndex', viscosity.powerLawIndex))
                            properties.append(('/transport/carreau/linearityDeviation',
                                                viscosity.linearityDeviation))
                        elif transportSpec == TransportSpecification.POWER_LAW:
                            properties.append(
                                ('/transport/nonNewtonianPowerLaw/maximumViscosity', viscosity.maximumViscosity))
                            properties.append(
                                ('/transport/nonNewtonianPowerLaw/minimumViscosity', viscosity.minimumViscosity))
                            properties.append(
                                ('/transport/nonNewtonianPowerLaw/consistencyIndex', viscosity.consistencyIndex))
                            properties.append(
                                ('/transport/nonNewtonianPowerLaw/powerLawIndex', viscosity.powerLawIndex))
                        elif transportSpec == TransportSpecification.CASSON:
                            properties.append(('/transport/casson/m', viscosity.m))
                            properties.append(('/transport/casson/tau0', viscosity.tau0))
                            properties.append(
                                ('/transport/casson/minimumViscosity', viscosity.minimumViscosity))
                            properties.append(
                                ('/transport/casson/maximumViscosity', viscosity.maximumViscosity))
                        elif transportSpec == TransportSpecification.STRAIN_RATE_FUNCTION:
                            # A Function1 is an element subtree, not a scalar, so it
                            # cannot go through the (xpath, value) list the others
                            # use. Written directly, and mirrored across a mixture's
                            # species below by the same rule: the whole mixture shares
                            # one momentumTransport laminar block.
                            targets = [self._xpath]
                            if self._type == MaterialType.SPECIE:
                                mixture = MaterialDB.getMixture(self._mid)
                                targets = [MaterialDB.getXPath(mixture)]
                                targets += [MaterialDB.getXPath(mid)
                                            for mid in MaterialDB.getSpecies(mixture)]
                            for target in targets:
                                db.replaceElement(
                                    target + '/transport/strainRateFunction/function',
                                    viscosity.toElement('function'))

                        # All the species in a mixture should have same configuration for Non-Newtonian fluid
                        # because it's configured in "momentumTransport" dict file in "OpenFOAM"
                        if self._type == MaterialType.SPECIE:
                            mixture = MaterialDB.getMixture(self._mid)
                            xpath = MaterialDB.getXPath(mixture)
                            for subXPath, value in properties:
                                db.setValue(xpath + subXPath, value)

                            for mid in MaterialDB.getSpecies(mixture):
                                xpath = MaterialDB.getXPath(mid)
                                for subXPath, value in properties:
                                    db.setValue(xpath + subXPath, value)
                        else:
                            for subXPath, value in properties:
                                db.setValue(self._xpath + subXPath, value)

                if ModelsDB.isEnergyModelOn():
                    if transportSpec == TransportSpecification.CONSTANT:
                        db.setValue(
                            self._xpath + '/transport/thermalConductivity',
                            self._ui.thermalConductivityConstant.text(), self.tr('Thermal Conductivity Value'))

                    elif transportSpec == TransportSpecification.POLYNOMIAL:
                        if self._polynomialThermalConductivity:
                            db.setValue(self._xpath + '/transport/polynomial/thermalConductivity',
                                        self._polynomialThermalConductivity,
                                        self.tr('Thermal Conductivity Polynomial'))
                        elif db.getValue(self._xpath + '/transport/polynomial/thermalConductivity') == '':
                            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                                self.tr('Edit Thermal Conductivity Polynomial.'))
                            return


                db.setValue(self._xpath + '/molecularWeight',
                                self._ui.molecularWeight.text(), self.tr('Molecular Weight'))

                if self._chemicalFormulaEdit.text().strip():
                    if not db.exists(self._xpath + '/chemicalFormula'):
                        db.addElementFromString(
                            self._xpath, '<chemicalFormula xmlns="https://foamflow.org"/>')
                    db.setValue(self._xpath + '/chemicalFormula',
                                self._chemicalFormulaEdit.text(), self.tr('Chemical Formula'))

                if self._phase != Phase.SOLID:
                    db.setValue(self._xpath + '/criticalTemperature',
                                  self._ui.criticalTemperature.text(), self.tr('Critical Temperature'))
                    db.setValue(self._xpath + '/criticalPressure',
                                  self._ui.criticalPressure.text(), self.tr('Critical Pressure'))
                    db.setValue(self._xpath + '/criticalSpecificVolume',
                                  self._ui.criticalSpecificVolume.text(), self.tr('Critical Specific Volume'))
                    db.setValue(self._xpath + '/tripleTemperature',
                                  self._ui.tripleTemperature.text(), self.tr('Triple Point Temperature'))
                    db.setValue(self._xpath + '/triplePressure',
                                  self._ui.triplePressure.text(), self.tr('Triple Point Pressure'))
                    db.setValue(self._xpath + '/standardStateEnthalpy',
                                  self._ui.standardStateEnthalpy.text(), self.tr('Standard State Enthalpy'))
                    db.setValue(self._xpath + '/referenceTemperature',
                                  self._ui.referenceTemperature.text(), self.tr('Reference Temperature'))
                    db.setValue(self._xpath + '/acentricFactor',
                                  self._ui.acentricFactor.text(), self.tr('Acentric Factor'))

                    # Save thermoType and energy selectors
                    if not db.exists(self._xpath + '/thermoType'):
                        db.addElementFromString(self._xpath, '<thermoType xmlns="https://foamflow.org"/>')
                    if not db.exists(self._xpath + '/thermoType/type'):
                        db.addElementFromString(self._xpath + '/thermoType', '<type xmlns="https://foamflow.org"/>')
                    if not db.exists(self._xpath + '/thermoType/energy'):
                        db.addElementFromString(self._xpath + '/thermoType', '<energy xmlns="https://foamflow.org"/>')
                    db.setValue(self._xpath + '/thermoType/type', self._thermoTypeCombo.currentText())
                    db.setValue(self._xpath + '/thermoType/energy', self._energyCombo.currentText())

                    if self._phase == Phase.LIQUID:
                        db.setValue(self._xpath + '/normalBoilingTemperature',
                                    self._ui.boilingTemperature.text(), self.tr('Boiling Temperature'))

                        self._ui.saturationPressure.updateData(self._saturationPressure)
                        db.replaceElement(self._xpath + '/saturationPressure', self._saturationPressure.toElement('saturationPressure'))

                        self._ui.enthalpyOfVaporization.updateData(self._enthalpyOfVaporization)
                        db.replaceElement(self._xpath + '/enthalpyOfVaporization', self._enthalpyOfVaporization.toElement('enthalpyOfVaporization'))

                        self._ui.dropletSurfaceTension.updateData(self._dropletSurfaceTension)
                        db.replaceElement(self._xpath + '/dropletSurfaceTension', self._dropletSurfaceTension.toElement('dropletSurfaceTension'))

                # Per-phase laminar stress model (viscoelastic / generalised Newtonian)
                if self._showStressModel:
                    from foamflow.coredb.stress_model_db import StressModelDB
                    key = self._stressModelCombo.currentData()
                    StressModelDB.setModel(db, self._mid, key)
                    if self._stressRegistry.is_viscoelastic(key):
                        StressModelDB.setViscoelasticCoeffs(
                            db, self._mid,
                            nuM=self._nuMEdit.text() or '0',
                            lam=self._lambdaEdit.text() or '0',
                            alphaG=self._alphaGEdit.text() or '0.1')

                # Mechanical (solid structural) properties: E, nu.
                if self._showMechanical:
                    mx = self._xpath + '/mechanical'
                    if not db.exists(mx):
                        db.addElementFromString(
                            self._xpath,
                            '<mechanical xmlns="https://foamflow.org">'
                            '<youngsModulus>0</youngsModulus>'
                            '<poissonsRatio>0</poissonsRatio></mechanical>')
                    db.setValue(mx + '/youngsModulus', self._youngsModulusEdit.text() or '0')
                    db.setValue(mx + '/poissonsRatio', self._poissonsRatioEdit.text() or '0')

                # Emissivity and absorptionCoefficient are hidden/removed from material-level DB data-flow

            self.accept()
        except ConfigurationException as ex:
            await AsyncMessageBox().information(self, self.tr('Model Change Failed'), str(ex))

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

        if self._type == MaterialType.SPECIE:
            specificHeatSpecs = [spec]
        else:
            specificHeatSpecs = MaterialDB.availableSpecificHeatSpecs(self._type, self._phase)

        texts = [MaterialDB.specificHeatSpecToText(s) for s in specificHeatSpecs]
        self._ui.specificHeatSpec.setup(texts, specificHeatSpecs, spec)

    def _setupTransportSpecification(self, spec):
        self._ui.transportSpec.clear()

        if self._type == MaterialType.SPECIE:
            transportSpecs = [spec]
        else:
            transportSpecs = MaterialDB.availableTransportSpecs(self._type, self._phase)

        texts = [MaterialDB.transportSpecToText(s) for s in transportSpecs]
        self._ui.transportSpec.setup(texts, transportSpecs, spec)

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

    def _specificHeatSpecChanged(self, index):
        specification = self._ui.specificHeatSpec.currentData()

        self._ui.specificHeatEdit.setEnabled(specification != SpecificHeatSpecification.CONSTANT)
        self._ui.constantSpecificHeat.setEnabled(specification == SpecificHeatSpecification.CONSTANT)

    def _transportSpecChanged(self, index):
        specification = self._ui.transportSpec.currentData()

        self._ui.viscosityConstantGroup.setVisible(specification == TransportSpecification.CONSTANT)
        self._ui.viscositySutherlandGroup.setVisible(specification == TransportSpecification.SUTHERLAND)
        self._ui.viscosityEditGroup.setVisible(specification == TransportSpecification.POLYNOMIAL or MaterialDB.isNonNewtonianSpecification(specification))

        if specification == TransportSpecification.SUTHERLAND:
            self._ui.thermalConductivityConstantGroup.hide()
            self._ui.thermalConductivityEditGroup.hide()
        elif specification == TransportSpecification.POLYNOMIAL:
            self._ui.thermalConductivityConstantGroup.hide()
            self._ui.thermalConductivityEditGroup.show()
        else:
            self._ui.thermalConductivityConstantGroup.show()
            self._ui.thermalConductivityEditGroup.hide()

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

        # Clear cached polynomial/viscosity data
        self._polynomialDensity = None
        self._specificHeats = {
            SpecificHeatSpecification.POLYNOMIAL: None,
            SpecificHeatSpecification.JANAF: None
        }
        self._polynomialThermalConductivity = None
        self._viscosities = {
            TransportSpecification.POLYNOMIAL: None,
            TransportSpecification.CROSS_POWER_LAW: None,
            TransportSpecification.HERSCHEL_BULKLEY: None,
            TransportSpecification.BIRD_CARREAU: None,
            TransportSpecification.POWER_LAW: None
        }

        # Reload all fields from DB
        self._load()
