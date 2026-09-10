#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PyFoam.Basics.FoamFileGenerator import FoamFileGenerator
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QLineEdit, QPushButton,
    QStackedWidget, QTextEdit, QVBoxLayout, QWidget
)

from foamflow.coredb.configurations import ConfigurationException
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.material.material import MaterialType
from foamflow.coredb import coredb
from foamflow.coredb.cell_zone_db import CellZoneDB, ZoneType, SpecificationMethod
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
import foamflow.coredb.libdb as xml
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import DEFAULT_REGION_NAME, RegionDB
from foamflow.openfoam.constant.MRF_properties import MRFProperties
from foamflow.openfoam.constant.fv_models_constant import FvModelsConstant
from foamflow.openfoam.system.fv_constraints import FvConstraints
from foamflow.openfoam.validation.cell_zone_conditions_validator import CellZoneConditionsValidator
from .actuator_disk_widget import ActuatorDiskWidget
from .cell_zone_selection_widget import CellZoneSelectionWidget
from .mass_flow_rate_widget import MassFlowRateWidget
from .model_availability import availability_for
from .cell_zone_condition_dialog_ui import Ui_CellZoneConditionDialog
from .constant_source_widget import ConstantSourceWidget
from .fixed_value_widget import FixedValueWidget
from .materials_widget import MaterialsWidget
from .MRF_widget import MRFWidget
from .porous_zone_widget import PorousZoneWidget
from .turbulence_fields import getTurbulenceFields
from .variable_source_widget import VariableSourceWidget
from .vector_source_widget import VectorSourceWidget


class CellZoneConditionDialog(QDialog):
    def __init__(self, parent, czid, rname=None):
        super().__init__(parent)
        self._ui = Ui_CellZoneConditionDialog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(600, 500)

        self._zoneTypeRadios = {
            self._ui.zoneTypeRadioGroup.id(self._ui.none): ZoneType.NONE.value,
            self._ui.zoneTypeRadioGroup.id(self._ui.MRF): ZoneType.MRF.value,
            self._ui.zoneTypeRadioGroup.id(self._ui.porousZone): ZoneType.POROUS.value,
            self._ui.zoneTypeRadioGroup.id(self._ui.actuatorDisk): ZoneType.ACTUATOR_DISK.value,
        }

        self._czid = czid
        self._rname = rname
        self._xpath = CellZoneDB.getXPath(self._czid)
        db = coredb.CoreDB()
        self._name = db.getValue(self._xpath + '/name')

        # Conservative solver/region availability policy (fail-open). Used to gate
        # zone-type radios and advanced fvModels controls.
        self._availability = availability_for(self._rname)

        self._material = None
        self._secondaryMaterials = []
        self._species = None

        self._materialsWidget = None

        # Zone Type Widgets
        self._MRFZone = None
        self._porousZone = None
        self._actuatorDiskZone = None

        # Source Terms Widgets
        self._massSourceTerm = None
        self._momentumSourceTerm = None
        self._materialSourceTerms = {}
        self._energySourceTerm = None
        self._turbulenceSourceTerms = {}
        self._scalarSourceTerms = {}
        self._specieFixedValueWidgets = {}

        self._materialSourceTermsLayout = QVBoxLayout()
        self._specieFixedValuesLayout = QVBoxLayout()

        self._addedMaterialSourceTerms = []

        # Fixed Value Widgets
        self._turbulenceFixedValues = {}
        self._temperature = None
        self._scalarFixedValues = {}

        isMultiPhaseOn = ModelsDB.isMultiphaseModelOn()
        isSpeciesOn = ModelsDB.isSpeciesModelOn()

        layout = self._ui.setting.layout()
        if CellZoneDB.isRegion(self._name):
            self.setWindowTitle(self.tr('Region Condition'))

            self._materialsWidget = MaterialsWidget(self._rname)
            layout.addWidget(self._materialsWidget)

            self._ui.zoneName.setText(self._rname if self._rname else DEFAULT_REGION_NAME)

            # Whole-region rotating reference frame (Single Rotating Frame): the
            # 'All' region pseudo-zone can itself be an MRF zone — OpenFOAM's
            # built-in `cellZone all;` selector — for cases with no mesh sub-zone
            # (mixerSRF). Offer only None/MRF here; porousZone and actuatorDisk
            # are sub-zone concepts and are hidden for the whole-region zone.
            self._MRFZone = MRFWidget(self._xpath)
            self._zoneTypeBlank = QWidget()
            self._zoneTypeStack = QStackedWidget()
            self._zoneTypeStack.addWidget(self._zoneTypeBlank)
            self._zoneTypeStack.addWidget(self._MRFZone)
            layout.addWidget(self._zoneTypeStack)
            self._ui.porousZone.setVisible(False)
            self._ui.actuatorDisk.setVisible(False)
            self._ui.zoneTypeRadioGroup.idToggled.connect(self._zoneTypeChanged)
        else:
            self._ui.zoneName.setText(self._name)

            self._MRFZone = MRFWidget(self._xpath)
            self._porousZone = PorousZoneWidget(self._xpath)
            self._actuatorDiskZone = ActuatorDiskWidget(self._xpath)

            self._zoneTypeBlank = QWidget()
            self._zoneTypeStack = QStackedWidget()
            self._zoneTypeStack.addWidget(self._zoneTypeBlank)
            self._zoneTypeStack.addWidget(self._MRFZone)
            self._zoneTypeStack.addWidget(self._porousZone)
            self._zoneTypeStack.addWidget(self._actuatorDiskZone)
            layout.addWidget(self._zoneTypeStack)

            self._ui.zoneTypeRadioGroup.idToggled.connect(self._zoneTypeChanged)
            self._applyZoneTypeGating(db)

        layout = self._ui.sourceTerms.layout()
        layout.addLayout(self._materialSourceTermsLayout)

        self._specieFixedValuesLayout.setContentsMargins(0, 0, 0, 0)
        widget = QWidget()
        widget.setLayout(self._specieFixedValuesLayout)
        self._ui.fixedValues.layout().addWidget(widget)

        if not isMultiPhaseOn and not isSpeciesOn:
            self._massSourceTerm = VariableSourceWidget(
                self.tr("Mass"), self._xpath + '/sourceTerms/mass', {
                    SpecificationMethod.VALUE_PER_UNIT_VOLUME: 'kg/m<sup>3</sup>s',
                    SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE: 'kg/s'
                })
            layout.addWidget(self._massSourceTerm)

        # Momentum (U) source — the vector member of the same Source Terms group
        # (planarPoiseuille drives the flow with a constant momentum source).
        self._momentumSourceTerm = VectorSourceWidget(
            self.tr("Momentum"), self._xpath + '/sourceTerms/momentum', {
                SpecificationMethod.VALUE_PER_UNIT_VOLUME.value: 'm/s<sup>2</sup>',
                SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE.value: 'm<sup>4</sup>/s<sup>2</sup>'
            })
        layout.addWidget(self._momentumSourceTerm)

        if ModelsDB.isEnergyModelOn():
            self._energySourceTerm = VariableSourceWidget(
                self.tr("Energy"), self._xpath + '/sourceTerms/energy', {
                    SpecificationMethod.VALUE_PER_UNIT_VOLUME: 'W/m<sup>3</sup>',
                    SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE: 'W'
                })
            self._ui.sourceTerms.layout().addWidget(self._energySourceTerm)

            self._temperature = FixedValueWidget(
                self.tr("Temperature"), self.tr("Value (K)"), self._xpath + '/fixedValues/temperature')
            self._ui.fixedValues.layout().addWidget(self._temperature)

        self._setupConstantFvModels()
        self._setupTurbulenceWidgets()
        self._setupScalarWidgets()
        self._setupPreviewButton()
        self._applyFluentGrouping()

        self._ui.sourceTerms.layout().addStretch()
        self._ui.fixedValues.layout().addStretch()

        self._connectSignalsSlots()
        self._load()

        # --- Tab order fix ---
        # QStackedWidget reparenting of zone-type panels disrupts the
        # Designer-generated tab chain. Re-establish the radio-button
        # spine so keyboard navigation across zone types works correctly.
        if not CellZoneDB.isRegion(self._name):
            self.setTabOrder(self._ui.none, self._ui.MRF)
            self.setTabOrder(self._ui.MRF, self._ui.porousZone)
            self.setTabOrder(self._ui.porousZone, self._ui.actuatorDisk)
            self.setTabOrder(self._ui.actuatorDisk, self._ui.ok)

    def _connectSignalsSlots(self):
        if CellZoneDB.isRegion(self._name):
            self._materialsWidget.materialsChanged.connect(self._setMaterials)
        self._ui.ok.clicked.connect(self._accept)
        self._previewButton.clicked.connect(self._previewDictionaries)

    def reject(self):
        if self._addedMaterialSourceTerms:
            db = coredb.CoreDB()
            with db:
                for mid in self._addedMaterialSourceTerms:
                    db.removeElement(f'{self._xpath}/sourceTerms/materials/materialSource[material="{mid}"]')

        super().reject()

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            with coredb.CoreDB() as db:
                if CellZoneDB.isRegion(self._name):
                    RegionDB.updateMaterials(self._rname, self._material, self._secondaryMaterials)
                    if not self._materialsWidget.updateDB(db):
                        return
                    # Whole-region rotating frame (SRF): persist the None/MRF
                    # zone type and, when MRF, its rotation parameters.
                    zoneType = self._getZoneTypeRadioValue()
                    db.setValue(self._xpath + '/zoneType', zoneType, self.tr('Cell Zone Type'))
                    if zoneType == ZoneType.MRF.value and not self._MRFZone.updateDB(db):
                        return
                else:
                    zoneType = self._getZoneTypeRadioValue()
                    db.setValue(self._xpath + '/zoneType', zoneType, self.tr('Cell Zone Type'))

                    result = True
                    if zoneType == ZoneType.MRF.value:
                        result = self._MRFZone.updateDB(db)
                    elif zoneType == ZoneType.POROUS.value:
                        result = self._porousZone.updateDB(db)
                    elif zoneType == ZoneType.ACTUATOR_DISK.value:
                        result = self._actuatorDiskZone.updateDB(db)

                    if not result:
                        return

                if self._massSourceTerm and not await self._massSourceTerm.updateDB(db):
                    return

                if ModelsDB.isMultiphaseModelOn():
                    for mid, widget in self._materialSourceTerms.items():
                        if mid in self._secondaryMaterials and not await self._materialSourceTerms[mid].updateDB(db):
                            return
                for mid, widget in self._materialSourceTerms.items():
                    if mid in self._species and not await self._materialSourceTerms[mid].updateDB(db):
                        return

                if self._momentumSourceTerm and not await self._momentumSourceTerm.updateDB(db):
                    return
                if self._energySourceTerm and not await self._energySourceTerm.updateDB(db):
                    return

                for field, widget in self._turbulenceSourceTerms.items():
                    if not widget.updateDB(db):
                        return

                for field, widget in self._scalarSourceTerms.items():
                    if not await widget.updateDB(db):
                        return

                if self._ui.velocityGroup.isChecked():
                    db.setAttribute(self._xpath + '/fixedValues/velocity', 'disabled', 'false')
                    db.setValue(self._xpath + '/fixedValues/velocity/velocity/x',
                                self._ui.xVelocity.text(), self.tr("X-Velocity"))
                    db.setValue(self._xpath + '/fixedValues/velocity/velocity/y',
                                self._ui.yVelocity.text(), self.tr("Y-Velocity"))
                    db.setValue(self._xpath + '/fixedValues/velocity/velocity/z',
                                self._ui.zVelocity.text(), self.tr("Z-Velocity"))
                    db.setValue(self._xpath + '/fixedValues/velocity/relaxation',
                                self._ui.relaxation.text(), self.tr("relaxation"))
                else:
                    db.setAttribute(self._xpath + '/fixedValues/velocity', 'disabled', 'true')

                if self._temperature and not self._temperature.updateDB(db):
                    return

                for field, widget in self._turbulenceFixedValues.items():
                    if not widget.updateDB(db):
                        return

                for field, widget in self._scalarFixedValues.items():
                    if not widget.updateDB(db):
                        return

                if ModelsDB.isSpeciesModelOn() and MaterialDB.getType(self._material) == MaterialType.MIXTURE:
                    for mid in MaterialDB.getSpecies(self._material):
                        if not self._specieFixedValueWidgets[mid].updateDB(db):
                            return

                self._writeCellZoneFvModels(db)

                errors = CellZoneConditionsValidator.validate_zone(self._czid, db)
                if errors:
                    db.markRollbackOnly()
                    await AsyncMessageBox().information(self, self.tr("Input Error"), "\n".join(errors))
                    return

            self.accept()
        except ConfigurationException as c:
            await AsyncMessageBox().information(self, self.tr("Input Error"), str(c))
        except ValueException as v:
            await AsyncMessageBox().information(self, self.tr("Input Error"), dbErrorToMessage(v))

    def _load(self):
        db = coredb.CoreDB()
        self._getZoneTypeRadio(db.getValue(self._xpath + '/zoneType')).setChecked(True)

        if CellZoneDB.isRegion(self._name):
            if self._materialsWidget:
                self._materialsWidget.load()
            # Restore the whole-region MRF (SRF) parameters, if any.
            if self._MRFZone is not None:
                self._MRFZone.load()
        else:
            self._MRFZone.load()
            self._porousZone.load()
            self._actuatorDiskZone.load()

        self._setMaterials(RegionDB.getMaterial(self._rname), RegionDB.getSecondaryMaterials(self._rname))

        if self._massSourceTerm:
            self._massSourceTerm.load()
        if self._momentumSourceTerm:
            self._momentumSourceTerm.load()

        for field, widget in self._turbulenceSourceTerms.items():
            widget.load()

        for field, widget in self._scalarSourceTerms.items():
            widget.load()

        self._ui.velocityGroup.setChecked(
            db.getAttribute(self._xpath + '/fixedValues/velocity', 'disabled') == 'false')
        self._ui.xVelocity.setText(db.getValue(self._xpath + '/fixedValues/velocity/velocity/x'))
        self._ui.yVelocity.setText(db.getValue(self._xpath + '/fixedValues/velocity/velocity/y'))
        self._ui.zVelocity.setText(db.getValue(self._xpath + '/fixedValues/velocity/velocity/z'))
        self._ui.relaxation.setText(db.getValue(self._xpath + '/fixedValues/velocity/relaxation'))

        if ModelsDB.isEnergyModelOn():
            self._energySourceTerm.load()
            self._temperature.load()

        self._loadCellZoneFvModels()

        for field, widget in self._turbulenceFixedValues.items():
            widget.load()

        for field, widget in self._scalarFixedValues.items():
            widget.load()

    def _availablePhaseNames(self):
        """OpenFOAM phase names available in this region (primary + secondary
        materials), offered as suggestions for phase fields. Failures fall back
        to an empty list so the editable combo still accepts free text."""
        names = []
        try:
            primary = RegionDB.getMaterial(self._rname)
            if primary:
                names.append(MaterialDB.getOpenfoamName(primary))
            for mid in RegionDB.getSecondaryMaterials(self._rname):
                names.append(MaterialDB.getOpenfoamName(mid))
        except (LookupError, ValueError, TypeError):
            pass
        # De-dupe while preserving order, drop blanks.
        return list(dict.fromkeys(n for n in names if n))

    def _availableCellZoneNames(self):
        """Mesh cell-zone names in this region, offered as suggestions for the
        volume-source cell zone. 'All' is excluded (not a real sub-zone)."""
        names = []
        try:
            for _czid, czname in coredb.CoreDB().getCellZones(self._rname):
                if czname and czname != 'All':
                    names.append(czname)
        except (LookupError, ValueError, TypeError):
            pass
        return names

    def _editableCombo(self, suggestions):
        """An editable combo seeded with valid suggestions: users get a dropdown
        of valid names but can still type a custom value (no regression vs the
        old free-text field)."""
        combo = QComboBox(self._fvModelsGroup)
        combo.setObjectName('editableComboCombo')
        combo.setEditable(True)
        combo.addItems(suggestions)
        return combo

    def _applyCellZoneSelector(self, combo, suggestions, current_value):
        """Lock a cellZone combo to a hard selector only when the mesh cell-zone
        set is closed/non-empty AND the stored value is in it; otherwise keep it
        editable so a legacy/out-of-mesh value is never dropped (Phase 5 track C).
        Non-editable mode adds a 'Custom...' escape that re-enables free text."""
        from .selector_helpers import selector_mode
        mode = selector_mode(suggestions, current_value, closed_set=True)
        if mode == 'editable':
            combo.setEditable(True)
            combo.setCurrentText(current_value)
            return
        combo.setEditable(False)
        combo.clear()
        combo.addItems(suggestions)
        self._customSelectorLabel = self.tr('Custom...')
        combo.addItem(self._customSelectorLabel)
        combo.setCurrentText(current_value if current_value in suggestions else suggestions[0])
        combo.activated.connect(lambda _i, c=combo: self._onSelectorCustom(c))

    def _onSelectorCustom(self, combo):
        if combo.currentText() == self._customSelectorLabel:
            combo.setEditable(True)
            combo.setCurrentText('')
            combo.setFocus()

    def _setRowVisible(self, layout, widget, visible):
        """Hide a QFormLayout row (field + its label) in a Qt-version-robust way."""
        widget.setVisible(visible)
        label = layout.labelForField(widget)
        if label is not None:
            label.setVisible(visible)

    def _setupConstantFvModels(self):
        self._fvModelsGroup = QGroupBox(self.tr('Advanced OpenFOAM Models'), self)
        layout = QFormLayout(self._fvModelsGroup)
        self._fvModelsLayout = layout

        # Escape hatch: reveal every model regardless of solver/region gating.
        self._showAllModels = QCheckBox(self.tr('Show all OpenFOAM models'))
        self._showAllModels.setObjectName('showAllModels')
        self._showAllModels.toggled.connect(self._applyAdvancedModelGating)
        layout.addRow('', self._showAllModels)

        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback

        phaseNames = self._availablePhaseNames()
        cellZoneNames = self._availableCellZoneNames()

        self._volumeBlockage = QCheckBox(self._fvModelsGroup)
        self._volumeBlockage.setObjectName('volumeBlockage')
        self._volumeBlockagePhase = self._editableCombo(phaseNames)
        self._solidBlockage = QCheckBox(self._fvModelsGroup)
        self._solidBlockage.setObjectName('solidBlockage')
        self._solidBlockagePhase = self._editableCombo(phaseNames)
        self._solidThermalEquilibrium = QCheckBox(self._fvModelsGroup)
        self._solidThermalEquilibrium.setObjectName('solidThermalEquilibrium')
        self._solidThermalEquilibriumPhase = self._editableCombo(phaseNames)
        self._volumeSource = QCheckBox(self._fvModelsGroup)
        self._volumeSource.setObjectName('volumeSource')
        self._volumeSourceCellZone = self._editableCombo(cellZoneNames)
        self._volumeSourceFlowRate = QLineEdit(self._fvModelsGroup)
        self._volumeSourceFlowRate.setObjectName('volumeSourceFlowRate')
        layout.addRow(self.tr('Volume Blockage'), self._volumeBlockage)
        layout.addRow(self.tr('Volume Phase'), self._volumeBlockagePhase)
        layout.addRow(self.tr('Solid Blockage'), self._solidBlockage)
        layout.addRow(self.tr('Solid Blockage Phase'), self._solidBlockagePhase)
        layout.addRow(self.tr('Solid Thermal Equilibrium'), self._solidThermalEquilibrium)
        layout.addRow(self.tr('Solid Phase'), self._solidThermalEquilibriumPhase)
        layout.addRow(self.tr('Volume Source'), self._volumeSource)
        layout.addRow(self.tr('Source Cell Zone'), self._volumeSourceCellZone)
        layout.addRow(self.tr('Volumetric Flow Rate'), self._volumeSourceFlowRate)
        apply_numeric_validator_with_feedback(
            self._volumeSourceFlowRate, 'generic', self.tr('Volumetric Flow Rate'))

        # massSource (v13) is valid for multiphase (multiphaseEuler) AND
        # multicomponent/species cases (e.g. multicomponentFluid/filter, no phase
        # key). The control is gated via availability (multiphase OR species,
        # fail-open); the phase row is shown only for multiphase since the
        # multicomponent form omits it. For single-phase non-species the existing
        # Mass source term (semiImplicitSource on rho) remains the right control.
        self._massSource = QCheckBox(self._fvModelsGroup)
        self._massSource.setObjectName('massSource')
        self._massSourcePhase = self._editableCombo(phaseNames)
        self._massSourceRate = MassFlowRateWidget(self._fvModelsGroup)
        self._massSourceZone = CellZoneSelectionWidget(self._fvModelsGroup)
        layout.addRow(self.tr('Mass Source'), self._massSource)
        layout.addRow(self.tr('Mass Source Phase'), self._massSourcePhase)
        layout.addRow(self.tr('Mass Flow Rate'), self._massSourceRate)
        layout.addRow(self.tr('Cell Zone'), self._massSourceZone)
        if not ModelsDB.isMultiphaseModelOn():
            self._setRowVisible(layout, self._massSourcePhase, False)

        # Registry: model key -> (enable checkbox, [row field widgets]).
        self._advancedModelRows = {
            'volumeBlockage': (self._volumeBlockage,
                               [self._volumeBlockage, self._volumeBlockagePhase]),
            'solidBlockage': (self._solidBlockage,
                              [self._solidBlockage, self._solidBlockagePhase]),
            'solidThermalEquilibrium': (self._solidThermalEquilibrium,
                                        [self._solidThermalEquilibrium, self._solidThermalEquilibriumPhase]),
            'volumeSource': (self._volumeSource,
                             [self._volumeSource, self._volumeSourceCellZone, self._volumeSourceFlowRate]),
            'massSource': (self._massSource,
                           [self._massSource, self._massSourcePhase, self._massSourceRate,
                            self._massSourceZone]),
        }

        # Lift the advanced models into their own top-level section (Fluent-style
        # grouping, track B) rather than nesting them inside Sources.
        self._ui.setting.layout().addWidget(self._fvModelsGroup)
        self._applyAdvancedModelGating()
        self._fvModelsGroup.setToolTip(
            self.tr('These controls write to constant/<region>/fvModels in OpenFOAM Foundation v13.'))
        self._ui.fixedValues.setToolTip(
            self.tr('Fixed values write to system/<region>/fvConstraints in OpenFOAM Foundation v13.'))
        self._ui.sourceTerms.setToolTip(
            self.tr('Source terms write to constant/<region>/fvModels in OpenFOAM Foundation v13.'))

    def _loadCellZoneFvModels(self):
        settings = CellZoneDB.getConstantFvModels(self._czid, coredb.CoreDB())
        blockages = {b['entryName']: b['volumePhase'] for b in settings['volumeBlockages']}
        self._volumeBlockage.setChecked('volumeBlockage' in blockages)
        self._volumeBlockagePhase.setCurrentText(blockages.get('volumeBlockage', 'volume'))
        self._solidBlockage.setChecked('solidBlockage' in blockages)
        self._solidBlockagePhase.setCurrentText(blockages.get('solidBlockage', 'solid'))
        equilibrium = settings['solidThermalEquilibrium']
        self._solidThermalEquilibrium.setChecked(equilibrium['enabled'])
        self._solidThermalEquilibriumPhase.setCurrentText(equilibrium['solidPhase'])
        volume_source = settings['volumeSource']
        self._volumeSource.setChecked(volume_source['enabled'])
        self._applyCellZoneSelector(
            self._volumeSourceCellZone, self._availableCellZoneNames(), volume_source['cellZone'])
        self._volumeSourceFlowRate.setText(volume_source['volumetricFlowRate'])
        mass_source = settings['massSource']
        self._massSource.setChecked(mass_source['enabled'])
        self._massSourcePhase.setCurrentText(mass_source['phase'])
        self._massSourceRate.load(mass_source['massFlowRate'])
        self._massSourceZone.load(mass_source)

        # Re-apply gating now that enabled-state is known (keeps a stored model
        # visible even if the solver/region policy would otherwise hide it).
        self._applyAdvancedModelGating()

    def _writeCellZoneFvModels(self, db):
        parent = db.getElement(self._xpath + '/fvModels/volumeBlockages')
        parent.clear()
        if self._volumeBlockage.isChecked():
            parent.append(xml.createElement(
                '<volumeBlockage xmlns="https://foamflow.org" disabled="false">'
                f'<entryName>volumeBlockage</entryName><volumePhase>{self._volumeBlockagePhase.currentText()}</volumePhase>'
                '</volumeBlockage>'))
        if self._solidBlockage.isChecked():
            parent.append(xml.createElement(
                '<volumeBlockage xmlns="https://foamflow.org" disabled="false">'
                f'<entryName>solidBlockage</entryName><volumePhase>{self._solidBlockagePhase.currentText()}</volumePhase>'
                '</volumeBlockage>'))

        db.setAttribute(self._xpath + '/fvModels/solidThermalEquilibrium',
                        'disabled', 'false' if self._solidThermalEquilibrium.isChecked() else 'true')
        db.setValue(self._xpath + '/fvModels/solidThermalEquilibrium/solidPhase',
                    self._solidThermalEquilibriumPhase.currentText(), self.tr('Solid Phase'))
        db.setAttribute(self._xpath + '/fvModels/volumeSource',
                        'disabled', 'false' if self._volumeSource.isChecked() else 'true')
        db.setValue(self._xpath + '/fvModels/volumeSource/cellZone',
                    self._volumeSourceCellZone.currentText(), self.tr('Source Cell Zone'))
        db.setValue(self._xpath + '/fvModels/volumeSource/volumetricFlowRate',
                    self._volumeSourceFlowRate.text(), self.tr('Volumetric Flow Rate'))
        db.setAttribute(self._xpath + '/fvModels/massSource',
                        'disabled', 'false' if self._massSource.isChecked() else 'true')
        db.setValue(self._xpath + '/fvModels/massSource/phase',
                    self._massSourcePhase.currentText(), self.tr('Mass Source Phase'))
        self._massSourceRate.writeTo(db, self._xpath + '/fvModels/massSource')
        self._massSourceZone.writeTo(db, self._xpath + '/fvModels/massSource')

    def _setMaterials(self, primary, secondaries):
        # Clear Source Terms and Fixed Values
        for mid, widget in self._materialSourceTerms.items():
            widget.hide()

        for mid, widget in self._specieFixedValueWidgets.items():
            widget.hide()

        # Setup Material Source Terms for multiphase model
        for mid in secondaries:
            if mid in self._materialSourceTerms:
                self._materialSourceTerms[mid].show()
            else:
                widget = VariableSourceWidget(MaterialDB.getName(mid),
                                              f'{self._xpath}/sourceTerms/materials/materialSource[material="{mid}"]')
                self._materialSourceTerms[mid] = widget
                self._materialSourceTermsLayout.addWidget(widget)
                widget.load()

        # Setup Material Source Terms and Fixed Values for species
        self._species = []
        if MaterialDB.getType(primary) == MaterialType.MIXTURE:
            mixture = MaterialDB.getName(primary)
            species = MaterialDB.getSpecies(primary)

            for mid, name in species.items():
                self._species.append(mid)

                if mid in self._materialSourceTerms:
                    self._materialSourceTerms[mid].show()
                else:
                    widget = VariableSourceWidget(
                        name, f'{self._xpath}/sourceTerms/materials/materialSource[material="{mid}"]', {
                              SpecificationMethod.VALUE_PER_UNIT_VOLUME: 'kg/m<sup>3</sup>s',
                              SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE: 'kg/s'})
                    self._materialSourceTerms[mid] = widget
                    self._materialSourceTermsLayout.addWidget(widget)
                    widget.load()

                if mid in self._specieFixedValueWidgets:
                    self._specieFixedValueWidgets[mid].show()
                else:
                    widget = FixedValueWidget(
                        f'{mixture}.{name}', name,
                        f'{self._xpath}/fixedValues/species/mixture[mid="{primary}"]/specie[mid="{mid}"]/value')
                    self._specieFixedValueWidgets[mid] = widget
                    self._specieFixedValuesLayout.addWidget(widget)
                    widget.load()

        self._material = primary
        self._secondaryMaterials = secondaries

    def _setupTurbulenceWidgets(self):
        sourceTermsLayout = self._ui.sourceTerms.layout()
        fixedValuesLayout = self._ui.fixedValues.layout()

        for field in getTurbulenceFields():
            self._turbulenceSourceTerms[field] = ConstantSourceWidget(
                f'{field.name()}, {field.symbol}', field.symbol, field.sourceUnits,
                self._xpath + '/sourceTerms/' + field.xpathName)
            sourceTermsLayout.addWidget(self._turbulenceSourceTerms[field])

            self._turbulenceFixedValues[field] = FixedValueWidget(
                f'{field.name()}, {field.symbol}', f'{field.symbol} ({field.unit})',
                self._xpath + '/fixedValues/' + field.xpathName)
            fixedValuesLayout.addWidget(self._turbulenceFixedValues[field])

    def _setupScalarWidgets(self):
        db = coredb.CoreDB()
        sourceTermsLayout = self._ui.sourceTerms.layout()
        fixedValuesLayout = self._ui.fixedValues.layout()

        for scalarID, fieldName in db.getUserDefinedScalarsInRegion(self._rname):
            xpath = self._xpath + f'/sourceTerms/userDefinedScalars/scalarSource[scalarID="{scalarID}"]'
            self._scalarSourceTerms[scalarID] = VariableSourceWidget(fieldName, xpath)
            sourceTermsLayout.addWidget(self._scalarSourceTerms[scalarID])

            xpath = self._xpath + f'/fixedValues/userDefinedScalars/scalar[scalarID="{scalarID}"]/value'
            self._scalarFixedValues[scalarID] = FixedValueWidget(fieldName, fieldName, xpath)
            fixedValuesLayout.addWidget(self._scalarFixedValues[scalarID])

    def _applyFluentGrouping(self):
        """Fluent-style section grouping (track B): rename the dialog's sections to
        Zone Type / Sources / Constraints / Advanced OpenFOAM Models and record
        their v13 dictionary ownership in the section tooltips. Leaf object names
        are unchanged, so the objectName snapshot is unaffected."""
        self._ui.zoneType.setTitle(self.tr('Zone Type'))
        self._ui.sourceTerms.setTitle(self.tr('Sources'))
        self._ui.fixedValues.setTitle(self.tr('Constraints'))
        self._ui.sourceTerms.setToolTip(
            self.tr('Sources write to constant/<region>/fvModels in OpenFOAM Foundation v13.'))
        self._ui.fixedValues.setToolTip(
            self.tr('Constraints write to system/<region>/fvConstraints in OpenFOAM Foundation v13.'))
        self._fvModelsGroup.setToolTip(
            self.tr('Advanced models write to constant/<region>/fvModels in OpenFOAM Foundation v13.'))

    def _applyZoneTypeGating(self, db):
        """Disable zone-type radios that are invalid for this region/solver.

        Conservative: only disables on a confident negative signal, never
        disables the zone type already stored on this cell zone (so existing
        cases stay editable), and 'none' is always enabled.
        """
        try:
            stored = db.getValue(self._xpath + '/zoneType')
        except (LookupError, ValueError, TypeError):
            stored = None
        radios = {
            ZoneType.MRF.value: (self._ui.MRF, self._availability.zone_types['mrf']),
            ZoneType.POROUS.value: (self._ui.porousZone, self._availability.zone_types['porous']),
            ZoneType.ACTUATOR_DISK.value: (self._ui.actuatorDisk, self._availability.zone_types['actuatorDisk']),
        }
        for value, (radio, avail) in radios.items():
            if not avail.visible and value != stored:
                radio.setEnabled(False)
                radio.setToolTip(avail.reason)

    def _applyAdvancedModelGating(self):
        """Hide advanced fvModels rows that are invalid for this region/solver.

        A row is shown when ANY of: the escape hatch is on, the model is
        available per the conservative policy, or the model is already enabled on
        this cell zone (so a stored model is never hidden). massSource's phase row
        is additionally hidden for non-multiphase (multicomponent) cases.
        """
        if not hasattr(self, '_advancedModelRows'):
            return
        show_all = self._showAllModels.isChecked()
        for key, (checkbox, widgets) in self._advancedModelRows.items():
            avail = self._availability.advanced_models[key]
            visible = show_all or avail.visible or checkbox.isChecked()
            for w in widgets:
                self._setRowVisible(self._fvModelsLayout, w, visible)
            if visible and key == 'massSource' and not ModelsDB.isMultiphaseModelOn():
                self._setRowVisible(self._fvModelsLayout, self._massSourcePhase, False)
            if not avail.visible and not show_all:
                checkbox.setToolTip(avail.reason)

    def _zoneTypeChanged(self, id_, checked):
        if checked:
            if self._ui.MRF.isChecked():
                self._zoneTypeStack.setCurrentWidget(self._MRFZone)
            elif self._ui.porousZone.isChecked():
                self._zoneTypeStack.setCurrentWidget(self._porousZone)
            elif self._ui.actuatorDisk.isChecked():
                self._zoneTypeStack.setCurrentWidget(self._actuatorDiskZone)
            else:
                self._zoneTypeStack.setCurrentWidget(self._zoneTypeBlank)

    def _getZoneTypeRadio(self, value):
        return self._ui.zoneTypeRadioGroup.button(
            list(self._zoneTypeRadios.keys())[list(self._zoneTypeRadios.values()).index(value)])

    def _getZoneTypeRadioValue(self):
        return self._zoneTypeRadios[self._ui.zoneTypeRadioGroup.id(self._ui.zoneTypeRadioGroup.checkedButton())]

    def _setupPreviewButton(self):
        self._previewButton = QPushButton(self.tr('Preview v13 Dictionaries'), self)
        self._previewButton.setObjectName('previewButton')
        self._ui.horizontalLayout_3.insertWidget(1, self._previewButton)

    def _previewDictionaries(self):
        text = []
        for writer in (FvModelsConstant(self._rname), FvConstraints(self._rname), MRFProperties(self._rname)):
            writer.build()
            data = writer.asDict()
            if not data:
                continue
            header = getattr(writer, '_header', {})
            relpath = '/'.join(str(p) for p in (header.get('location'), header.get('object')) if p)
            text.append(f'// {relpath}\n{FoamFileGenerator(data, header=header)}')

        if not text:
            text = [self.tr('// No fvModels, fvConstraints, or MRFProperties entries are active for this region.')]

        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('Cell Zone OpenFOAM v13 Preview'))
        dialog.resize(900, 650)
        layout = QVBoxLayout(dialog)
        editor = QTextEdit(dialog)
        editor.setReadOnly(True)
        editor.setPlainText('\n\n'.join(str(item) for item in text))
        layout.addWidget(editor)
        close = QPushButton(self.tr('Close'), dialog)
        close.setObjectName('previewDictionariesClose')
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.open()
