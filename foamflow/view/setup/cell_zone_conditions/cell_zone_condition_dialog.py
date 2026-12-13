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
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
import foamflow.coredb.libdb as xml
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import DEFAULT_REGION_NAME, RegionDB
from foamflow.openfoam.constant.MRF_properties import MRFProperties
from foamflow.openfoam.constant.fv_models_constant import FvModelsConstant
from foamflow.openfoam.system.fv_constraints import FvConstraints
from foamflow.openfoam.validation.cell_zone_conditions_validator import CellZoneConditionsValidator
from foamflow.view.setup.input_refused import InputRefused
from foamflow.view.setup.models.optional_leaf import write_optional_leaf
from foamflow.view.widgets.narrow_widgets import WrapCheckBox
from .actuator_disk_widget import ActuatorDiskWidget
from .cell_zone_selection_widget import CellZoneSelectionWidget
from .mass_flow_rate_widget import MassFlowRateWidget
from .mass_source_field_values_widget import MassSourceFieldValuesWidget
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

        # Fixed Value Widgets
        self._turbulenceFixedValues = {}
        self._temperature = None
        self._scalarFixedValues = {}

        isMultiPhaseOn = ModelsDB.anyMultiphaseRegion()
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
            # MOD-013: solid thermophysicalTransport (isotropic / anisotropic).
            self._solidTransport = None
            try:
                from foamflow.coredb.material_db import MaterialDB
                from foamflow.base.material.material import Phase
                if MaterialDB.getPhase(RegionDB.getMaterial(self._rname)) == Phase.SOLID:
                    from .solid_transport_widget import SolidTransportWidget
                    self._solidTransport = SolidTransportWidget(RegionDB.getXPath(self._rname))
                    layout.addWidget(self._solidTransport)
            except Exception:
                self._solidTransport = None
            self._ui.porousZone.setVisible(False)
            self._ui.actuatorDisk.setVisible(False); _hideRegionMrfForSolid(self, db)  # FA-A04-5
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

        # AUD-121: an incompressible single-phase solver never solves rho, so a
        # mass source on rho is only a v13 "never used" warning; not offered.
        from foamflow.coredb.general_db import GeneralDB
        try:
            _compressible = GeneralDB.isCompressible()
        except Exception:
            _compressible = None            # unreadable: keep the historical offer
        _rhoSolved = _compressible is not False
        if not isMultiPhaseOn and not isSpeciesOn and _rhoSolved:
            self._massSourceTerm = VariableSourceWidget(
                self.tr("Mass"), self._xpath + '/sourceTerms/mass', {
                    SpecificationMethod.VALUE_PER_UNIT_VOLUME: 'kg/m<sup>3</sup>s',
                    SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE: 'kg/s'
                })
            layout.addWidget(self._massSourceTerm)

        # Momentum (U) source — the vector member of the same Source Terms group
        # (planarPoiseuille drives the flow with a constant momentum source).
        # AUD-139: semiImplicitSource takes its units from the U equation: kinematic
        # (m/s^2) for incompressible single-phase, N/m^3 once rho multiplies it.
        if _compressible or isMultiPhaseOn:
            _momUnits = {
                SpecificationMethod.VALUE_PER_UNIT_VOLUME.value: 'N/m<sup>3</sup>',
                SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE.value: 'N'}
        else:
            _momUnits = {
                SpecificationMethod.VALUE_PER_UNIT_VOLUME.value: 'm/s<sup>2</sup>',
                SpecificationMethod.VALUE_FOR_ENTIRE_CELL_ZONE.value: 'm<sup>4</sup>/s<sup>2</sup>'}
        self._momentumSourceTerm = VectorSourceWidget(
            self.tr("Momentum"), self._xpath + '/sourceTerms/momentum', _momUnits)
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
        self._load(); _hideFluidOnlyForSolid(self)  # FA-A04-6
        self._fitDialogContent()

        # --- Tab order fix ---
        # QStackedWidget reparenting of zone-type panels disrupts the
        # Designer-generated tab chain. Re-establish the radio-button
        # spine so keyboard navigation across zone types works correctly.
        if not CellZoneDB.isRegion(self._name):
            self.setTabOrder(self._ui.none, self._ui.MRF)
            self.setTabOrder(self._ui.MRF, self._ui.porousZone)
            self.setTabOrder(self._ui.porousZone, self._ui.actuatorDisk)
            self.setTabOrder(self._ui.actuatorDisk, self._ui.ok)

    def _fitDialogContent(self):
        """UI-A-005/007: nothing is cut at the default dialog size.

        A form row too long for the width puts its field under its label, and a
        closed combo box is as wide as its longest item (its text is not cut).
        """
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        for lay in self.findChildren(QFormLayout):
            lay.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for combo in self.findChildren(QComboBox):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
            QApplication.sendEvent(combo, QEvent(QEvent.Type.StyleChange))
            combo.updateGeometry()

    def _connectSignalsSlots(self):
        if CellZoneDB.isRegion(self._name):
            self._materialsWidget.materialsChanged.connect(self._setMaterials)
        self._ui.ok.clicked.connect(self._accept)
        self._previewButton.clicked.connect(self._previewDictionaries)

    @qasync.asyncSlot()
    async def _accept(self):
        """One OK: ``cell_zones.condition.set`` writes everything the dialog
        shows in one transaction (the region's materials, the zone type and
        its widget, every source and fixed value, the advanced fvModels), then
        runs the zone validator; a refused value rolls all of it back."""
        from foamflow.commands import session
        from foamflow.commands.errors import PersistenceFailed, ValidationFailed
        try:
            session().call('cell_zones.condition.set', {'czid': int(self._czid), 'settings': self.settings()})
        except ValidationFailed as refusal:
            if refusal.details.get('reason') != 'refused':
                raise
            # A2-02 / FF-0245: the transaction has rolled back; the message
            # names the refused value, as the widgets worded it.
            await AsyncMessageBox().information(self, self.tr("Input Error"), refusal.message)
            return
        except PersistenceFailed as failed:
            # An unexpected error leaves the slot as it did before the command.
            if failed.details.get('reason') != 'exception' or failed.cause is None:
                raise
            raise failed.cause
        self.accept()

    def settings(self) -> dict:
        """What the dialog shows, as the settings of cell_zones.condition.set
        (the keys of cell_zones.condition.get but zone)."""
        multiphase = ModelsDB.anyMultiphaseRegion()
        # The zone type and its widget; the region zone (named All) also holds
        # the region's materials and, for a solid, its thermal transport.
        out = {'zone_type': self._getZoneTypeRadioValue(), 'mrf': self._MRFZone.values()}
        if CellZoneDB.isRegion(self._name):
            region = {'material': self._material}
            if multiphase:
                region['secondary_materials'] = list(self._secondaryMaterials)
                region['surface_tensions'] = self._materialsWidget.values()
            if getattr(self, '_solidTransport', None) is not None and not self._solidTransport.isHidden():  # FF-0844
                region['solid_transport'] = self._solidTransport.values()
            out['region'] = region
        else:
            out['porous'] = self._porousZone.values()
            out['actuator_disk'] = self._actuatorDiskZone.values()

        # Sources: the material rows shown are the secondary materials
        # (multiphase) and the species of a mixture.
        sources = {}
        if self._massSourceTerm:
            sources['mass'] = self._massSourceTerm.values()
        sources['momentum'] = self._momentumSourceTerm.values()
        if self._energySourceTerm:
            sources['energy'] = self._energySourceTerm.values()
        shown = (list(self._secondaryMaterials) if multiphase else []) + list(self._species)
        sources['materials'] = {mid: self._materialSourceTerms[mid].values() for mid in shown}
        sources['turbulence'] = {field.xpathName: widget.values()
                                 for field, widget in self._turbulenceSourceTerms.items()}
        sources['scalars'] = {str(scalarID): widget.values()
                              for scalarID, widget in self._scalarSourceTerms.items()}

        # Fixed values (fvConstraints)
        ui = self._ui
        fixed = {'velocity': {'enabled': ui.velocityGroup.isChecked(), 'x': ui.xVelocity.text(),
                              'y': ui.yVelocity.text(), 'z': ui.zVelocity.text(),
                              'relaxation': ui.relaxation.text()}}
        if self._temperature:
            fixed['temperature'] = self._temperature.values()
        fixed['turbulence'] = {field.xpathName: widget.values()
                               for field, widget in self._turbulenceFixedValues.items()}
        fixed['scalars'] = {str(scalarID): widget.values()
                            for scalarID, widget in self._scalarFixedValues.items()}
        species = self._species if ModelsDB.isSpeciesModelOn() else []
        fixed['species'] = {mid: self._specieFixedValueWidgets[mid].values() for mid in species}

        out['sources'], out['fixed_values'] = sources, fixed
        out['fv_models'] = self._fvModelsValues()
        return out

    def _fvModelsValues(self) -> dict:
        """The fv_models settings of cell_zones.condition.set: the advanced
        OpenFOAM models rows (GG-235/262 fractions, GAP-V04-1 acceleration)."""
        return {
            'volume_blockage': {'enabled': self._volumeBlockage.isChecked(),
                                'phase': self._volumeBlockagePhase.currentText(),
                                'fraction': self._volumeBlockageFraction.text()},
            'solid_blockage': {'enabled': self._solidBlockage.isChecked(),
                               'phase': self._solidBlockagePhase.currentText(),
                               'fraction': self._solidBlockageFraction.text()},
            'solid_thermal_equilibrium': {'enabled': self._solidThermalEquilibrium.isChecked(),
                                          'phase': self._solidThermalEquilibriumPhase.currentText()},
            'volume_source': {'enabled': self._volumeSource.isChecked(),
                              'cell_zone': self._volumeSourceCellZone.currentText(),
                              'flow_rate': self._volumeSourceFlowRate.text(),
                              'field_values': self._volumeSourceFieldValues.values(),
                              'field_names': self._volumeSourceNames.text()},
            'mass_source': {'enabled': self._massSource.isChecked(),
                            'phase': self._massSourcePhase.currentText(),
                            'rate': self._massSourceRate.values(),
                            'selection': self._massSourceZone.values(),
                            'field_names': self._massSourceNames.text(),
                            'field_values': self._massSourceFieldValues.values()},
            # GAP-V04-1: the v13 acceleration fvModel (acceleration.C:52-66)
            'acceleration': _accelerationValues(self),
        }

    def _load(self):
        db = coredb.CoreDB()
        self._getZoneTypeRadio(db.getValue(self._xpath + '/zoneType')).setChecked(True)

        if CellZoneDB.isRegion(self._name):
            if self._materialsWidget:
                self._materialsWidget.load()
            if getattr(self, '_solidTransport', None) is not None:
                self._solidTransport.load()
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

    def _editableCombo(self, suggestions, name):
        """An editable combo seeded with valid suggestions: users get a dropdown
        of valid names but can still type a custom value (no regression vs the
        old free-text field)."""
        combo = QComboBox(self._fvModelsGroup)
        combo.setObjectName(name)  # FF-H1020: one name per combo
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
        self._showAllModels = WrapCheckBox(self.tr('Show all OpenFOAM models'))
        self._showAllModels.setObjectName('showAllModels')
        self._showAllModels.toggled.connect(self._applyAdvancedModelGating)
        self._showAllModels.setToolTip(self.tr(
            'Also show models not offered by default here; models OpenFOAM-13 cannot run with this solver are never listed.'))
        layout.addRow(self._showAllModels)

        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback

        phaseNames = self._availablePhaseNames()
        cellZoneNames = self._availableCellZoneNames()

        self._volumeBlockage = QCheckBox(self._fvModelsGroup)
        self._volumeBlockage.setObjectName('volumeBlockage')
        self._volumeBlockagePhase = self._editableCombo(phaseNames, 'volumeBlockagePhase')
        # GG-235/262: the blocked volume fraction in this zone, written to
        # constant/alpha.<phase> (v13 volumeBlockage reads it MUST_READ).
        self._volumeBlockageFraction = QLineEdit(self._fvModelsGroup)
        self._volumeBlockageFraction.setObjectName('volumeBlockageFraction')
        self._solidBlockage = QCheckBox(self._fvModelsGroup)
        self._solidBlockage.setObjectName('solidBlockage')
        self._solidBlockagePhase = self._editableCombo(phaseNames, 'solidBlockagePhase')
        self._solidBlockageFraction = QLineEdit(self._fvModelsGroup)
        self._solidBlockageFraction.setObjectName('solidBlockageFraction')
        self._solidThermalEquilibrium = QCheckBox(self._fvModelsGroup)
        self._solidThermalEquilibrium.setObjectName('solidThermalEquilibrium')
        self._solidThermalEquilibriumPhase = self._editableCombo(phaseNames, 'solidThermalEquilibriumPhase')
        self._volumeSource = QCheckBox(self._fvModelsGroup)
        self._volumeSource.setObjectName('volumeSource')
        self._volumeSourceCellZone = self._editableCombo(cellZoneNames, 'volumeSourceCellZone')
        self._volumeSourceFlowRate = QLineEdit(self._fvModelsGroup)
        self._volumeSourceFlowRate.setObjectName('volumeSourceFlowRate')
        layout.addRow(self.tr('Volume Blockage'), self._volumeBlockage)
        layout.addRow(self.tr('Volume Phase'), self._volumeBlockagePhase)
        layout.addRow(self.tr('Blocked Volume Fraction'), self._volumeBlockageFraction)
        layout.addRow(self.tr('Solid Blockage'), self._solidBlockage)
        layout.addRow(self.tr('Solid Blockage Phase'), self._solidBlockagePhase)
        layout.addRow(self.tr('Solid Volume Fraction'), self._solidBlockageFraction)
        for _edit, _label in ((self._volumeBlockageFraction, self.tr('Blocked Volume Fraction')),
                              (self._solidBlockageFraction, self.tr('Solid Volume Fraction'))):
            _edit.setToolTip(self.tr('Fraction (0-1) of each cell in this zone occupied by the '
                                     'phase; written to constant/alpha.<phase>.'))
            apply_numeric_validator_with_feedback(_edit, 'generic', _label)
        layout.addRow(self.tr('Solid Thermal Equilibrium'), self._solidThermalEquilibrium)
        layout.addRow(self.tr('Solid Phase'), self._solidThermalEquilibriumPhase)
        layout.addRow(self.tr('Volume Source'), self._volumeSource)
        layout.addRow(self.tr('Source Cell Zone'), self._volumeSourceCellZone)
        layout.addRow(self.tr('Volumetric Flow Rate'), self._volumeSourceFlowRate)
        apply_numeric_validator_with_feedback(
            self._volumeSourceFlowRate, 'generic', self.tr('Volumetric Flow Rate'))
        self._volumeSourceFieldValues = MassSourceFieldValuesWidget(self._fvModelsGroup, 'volumeSource')  # BFS-014/015
        layout.addRow(self.tr('Injected Field Values'), self._volumeSourceFieldValues)
        # MA-070: optional name keys (volumeSource.C:50 alpha / phase)
        self._volumeSourceNames = QLineEdit(self._fvModelsGroup)
        self._volumeSourceNames.setObjectName('volumeSourceFieldNames')
        self._volumeSourceNames.setPlaceholderText('phase=water; alpha=alpha.water')
        layout.addRow(self.tr('Volume Source Field Names'), self._volumeSourceNames)

        # massSource (v13) runs with every density-based solver (FF-0802):
        # single-phase compressible, multicomponent and multiphase. Availability
        # does not list it for incompressibleFluid / incompressibleDenseParticleFluid
        # (no rho; massSourceBase.C:65-69). The phase row is shown only for
        # multiphase since the single-phase form omits it. The Mass source term
        # (semiImplicitSource on rho) remains a separate control.
        self._massSource = QCheckBox(self._fvModelsGroup)
        self._massSource.setObjectName('massSource')
        self._massSourcePhase = self._editableCombo(phaseNames, 'massSourcePhase')
        self._massSourceRate = MassFlowRateWidget(self._fvModelsGroup)
        self._massSourceZone = CellZoneSelectionWidget(self._fvModelsGroup)
        self._massSourceFieldValues = MassSourceFieldValuesWidget(self._fvModelsGroup)  # GG-427
        layout.addRow(self.tr('Mass Source'), self._massSource)
        layout.addRow(self.tr('Mass Source Phase'), self._massSourcePhase)
        layout.addRow(self.tr('Mass Flow Rate'), self._massSourceRate)
        layout.addRow(self.tr('Cell Zone'), self._massSourceZone)
        # MA-070: optional name key (massSourceBase.C:46 rho)
        self._massSourceNames = QLineEdit(self._fvModelsGroup)
        self._massSourceNames.setObjectName('massSourceFieldNames')
        self._massSourceNames.setPlaceholderText('rho=rhoL')
        layout.addRow(self.tr('Mass Source Field Names'), self._massSourceNames)
        layout.addRow(self.tr('Injected Field Values'), self._massSourceFieldValues)
        if not ModelsDB.anyMultiphaseRegion():
            self._setRowVisible(layout, self._massSourcePhase, False)

        # Registry: model key -> (enable checkbox, [row field widgets]).
        self._advancedModelRows = {
            'volumeBlockage': (self._volumeBlockage,
                               [self._volumeBlockage, self._volumeBlockagePhase,
                                self._volumeBlockageFraction]),
            'solidBlockage': (self._solidBlockage,
                              [self._solidBlockage, self._solidBlockagePhase,
                               self._solidBlockageFraction]),
            'solidThermalEquilibrium': (self._solidThermalEquilibrium,
                                        [self._solidThermalEquilibrium, self._solidThermalEquilibriumPhase]),
            'volumeSource': (self._volumeSource,
                             [self._volumeSource, self._volumeSourceCellZone, self._volumeSourceFlowRate,
                              self._volumeSourceFieldValues, self._volumeSourceNames]),
            'massSource': (self._massSource,
                           [self._massSource, self._massSourcePhase, self._massSourceRate,
                            self._massSourceZone, self._massSourceFieldValues, self._massSourceNames]),
        }

        _setupAccelerationRows(self, layout)  # GAP-V04-1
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
        fractions = {b['entryName']: b.get('volumeFraction', '0') for b in settings['volumeBlockages']}
        self._volumeBlockage.setChecked('volumeBlockage' in blockages)
        self._volumeBlockagePhase.setCurrentText(blockages.get('volumeBlockage', 'volume'))
        self._volumeBlockageFraction.setText(fractions.get('volumeBlockage', '0'))
        self._solidBlockage.setChecked('solidBlockage' in blockages)
        self._solidBlockagePhase.setCurrentText(blockages.get('solidBlockage', 'solid'))
        self._solidBlockageFraction.setText(fractions.get('solidBlockage', '0'))
        equilibrium = settings['solidThermalEquilibrium']
        self._solidThermalEquilibrium.setChecked(equilibrium['enabled'])
        self._solidThermalEquilibriumPhase.setCurrentText(equilibrium['solidPhase'])
        volume_source = settings['volumeSource']
        self._volumeSource.setChecked(volume_source['enabled'])
        self._applyCellZoneSelector(
            self._volumeSourceCellZone, self._availableCellZoneNames(), volume_source['cellZone'])
        self._volumeSourceFlowRate.setText(volume_source['volumetricFlowRate'])
        self._volumeSourceFieldValues.load(volume_source['fieldSources'])
        self._volumeSourceNames.setText(volume_source.get('fieldNames', ''))
        mass_source = settings['massSource']
        self._massSource.setChecked(mass_source['enabled'])
        self._massSourcePhase.setCurrentText(mass_source['phase'])
        self._massSourceNames.setText(mass_source.get('fieldNames', ''))
        self._massSourceRate.load(mass_source['massFlowRate'])
        self._massSourceZone.load(mass_source)
        self._massSourceFieldValues.load(mass_source['fieldSources'])
        _loadAccelerationRows(self, settings.get('acceleration') or {})  # GAP-V04-1

        # Re-apply gating now that enabled-state is known (keeps a stored model
        # visible even if the solver/region policy would otherwise hide it).
        self._applyAdvancedModelGating()


    def _setMaterials(self, primary, secondaries):
        # Clear Source Terms and Fixed Values
        for mid, widget in self._materialSourceTerms.items():
            widget.hide()

        for mid, widget in self._specieFixedValueWidgets.items():
            widget.hide()

        # Setup Material Source Terms for multiphase model
        for mid in (secondaries if ModelsDB.anyMultiphaseRegion() else ()):  # the save gate (_accept)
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
        _gateByMaterialPhase(self, primary)  # FF-0844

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
            visible = (not getattr(avail, 'never', False) and (show_all or avail.visible)) or checkbox.isChecked()  # FF-0802
            for w in widgets:
                self._setRowVisible(self._fvModelsLayout, w, visible)
            if visible and key == 'massSource' and not ModelsDB.anyMultiphaseRegion():
                self._setRowVisible(self._fvModelsLayout, self._massSourcePhase, False)
            if not avail.visible:  # FF-0802: a stored never-model shows why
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


def _fractionXml(text: str) -> str:
    """GG-235/262: the optional <volumeFraction> of a volumeBlockage element;
    blank stores nothing (absent = 0, no blockage)."""
    text = (text or '').strip()
    if not text:
        return ''
    return f'<volumeFraction>{float(text)!r}</volumeFraction>'


def _hideRegionMrfForSolid(dialog, db):
    """FA-A04-5: a solid region reads no MRFProperties (only the fluid modules
    hold an MRF), so its All zone does not offer MRF, unless MRF is the stored
    zone type (the user can then switch it off)."""
    try:
        stored = db.getValue(dialog._xpath + '/zoneType')
    except (LookupError, ValueError, TypeError):
        stored = None
    if not dialog._availability.zone_types['mrf'].visible and stored != ZoneType.MRF.value:
        dialog._ui.MRF.setVisible(False)


def _hideFluidOnlyForSolid(dialog):
    """FA-A04-6: the solid module solves only energy (applications/modules/solid);
    momentum, velocity and turbulence sources / fixed values have no equation
    there, and the writers skip them. Hidden only on a confident solid signal."""
    from .model_availability import _region_is_solid
    if _region_is_solid(dialog._rname) is not True:
        return
    widgets = [dialog._momentumSourceTerm, dialog._ui.velocityGroup,
               *dialog._turbulenceSourceTerms.values(), *dialog._turbulenceFixedValues.values()]
    for w in widgets:
        if w is not None:
            w.setVisible(False)
    dialog._solidHidden = [w for w in widgets if w is not None]  # FF-0844: shown again for a fluid


def _gateByMaterialPhase(dialog, primary):
    """FF-0844: a material picked in the dialog (not yet saved) re-runs the solid / fluid gating
    of FA-A04-6 and MOD-013: a solid hides the fluid-only rows and shows its thermal transport,
    a fluid shows the rows a solid hid and hides the transport group."""
    if not CellZoneDB.isRegion(dialog._name) or not hasattr(dialog, '_turbulenceFixedValues'):
        return
    try:
        from foamflow.base.material.material import Phase
        solid = MaterialDB.getPhase(primary) == Phase.SOLID
    except Exception:
        return  # unknown -> leave the gating as it is
    fluidOnly = [w for w in (getattr(dialog, '_momentumSourceTerm', None), dialog._ui.velocityGroup,
                             *dialog._turbulenceSourceTerms.values(), *dialog._turbulenceFixedValues.values())
                 if w is not None]
    if solid:
        hidden = [w for w in fluidOnly if not w.isHidden()]  # GW.6: in a hidden tab too
        for w in hidden:
            w.setVisible(False)
        dialog._solidHidden = list(getattr(dialog, '_solidHidden', [])) + hidden
        if getattr(dialog, '_solidTransport', None) is None:
            from .solid_transport_widget import SolidTransportWidget
            dialog._solidTransport = SolidTransportWidget(RegionDB.getXPath(dialog._rname))
            dialog._ui.setting.layout().addWidget(dialog._solidTransport)
            dialog._solidTransport.load()
        dialog._solidTransport.setVisible(True)
    else:
        for w in getattr(dialog, '_solidHidden', []):
            w.setVisible(True)
        dialog._solidHidden = []
        if getattr(dialog, '_solidTransport', None) is not None:
            dialog._solidTransport.setVisible(False)


# GAP-V04-1: the v13 acceleration fvModel (src/fvModels/general/acceleration/
# acceleration.C:52-66) on this zone: target velocity (Function1<vector>, constant
# or scale with a ramp, acceleration.H:36-48) and the velocity field name U.
_ACCELERATION_RAMPS = ('constant', 'halfCosineRamp', 'linearRamp', 'quadraticRamp',
                       'quarterCosineRamp', 'quarterSineRamp')


def _setupAccelerationRows(dialog, layout):
    from PySide6.QtWidgets import QComboBox, QHBoxLayout, QWidget
    group = dialog._fvModelsGroup
    dialog._acceleration = QCheckBox(group)
    dialog._acceleration.setObjectName('acceleration')
    dialog._accelerationVelocity = QWidget(group)
    row = QHBoxLayout(dialog._accelerationVelocity)
    row.setContentsMargins(0, 0, 0, 0)
    dialog._accelerationVelocity.edits = tuple(QLineEdit(dialog._accelerationVelocity)
                                               for _ in range(3))
    for edit, axis in zip(dialog._accelerationVelocity.edits, 'XYZ'):
        edit.setObjectName(f'accelerationVelocity{axis}')
        row.addWidget(edit)
    dialog._accelerationRamp = QComboBox(group)
    dialog._accelerationRamp.setObjectName('accelerationRampType')
    dialog._accelerationRamp.addItem(dialog.tr('None (constant velocity)'), 'constant')
    for ramp in _ACCELERATION_RAMPS[1:]:
        dialog._accelerationRamp.addItem(ramp, ramp)
    dialog._accelerationRampStart = QLineEdit(group)
    dialog._accelerationRampStart.setObjectName('accelerationRampStart')
    dialog._accelerationRampDuration = QLineEdit(group)
    dialog._accelerationRampDuration.setObjectName('accelerationRampDuration')
    dialog._accelerationUName = QLineEdit(group)
    dialog._accelerationUName.setObjectName('accelerationUName')
    dialog._accelerationUName.setPlaceholderText('U')
    layout.addRow(dialog.tr('Acceleration'), dialog._acceleration)
    layout.addRow(dialog.tr('Target Velocity [m/s]'), dialog._accelerationVelocity)
    layout.addRow(dialog.tr('Velocity Ramp'), dialog._accelerationRamp)
    layout.addRow(dialog.tr('Ramp Start [s]'), dialog._accelerationRampStart)
    layout.addRow(dialog.tr('Ramp Duration [s]'), dialog._accelerationRampDuration)
    layout.addRow(dialog.tr('Acceleration Velocity Field (blank = U)'), dialog._accelerationUName)
    dialog._advancedModelRows['acceleration'] = (dialog._acceleration, [
        dialog._acceleration, dialog._accelerationVelocity, dialog._accelerationRamp,
        dialog._accelerationRampStart, dialog._accelerationRampDuration, dialog._accelerationUName])


def _loadAccelerationRows(dialog, settings):
    dialog._acceleration.setChecked(bool(settings.get('enabled')))
    components = (str(settings.get('velocity') or '0 0 0').split() + ['0', '0', '0'])[:3]
    for edit, value in zip(dialog._accelerationVelocity.edits, components):
        edit.setText(value)
    ramp = settings.get('rampType') or 'constant'
    dialog._accelerationRamp.setCurrentIndex(max(0, dialog._accelerationRamp.findData(ramp)))
    dialog._accelerationRampStart.setText(settings.get('rampStart') or '0')
    dialog._accelerationRampDuration.setText(settings.get('rampDuration') or '0')
    dialog._accelerationUName.setText(settings.get('UName') or '')


def _accelerationValues(dialog):
    """The fv_models.acceleration settings of cell_zones.condition.set."""
    return {'enabled': dialog._acceleration.isChecked(),
            'velocity': [e.text() for e in dialog._accelerationVelocity.edits],
            'ramp': dialog._accelerationRamp.currentData() or 'constant',
            'ramp_start': dialog._accelerationRampStart.text(),
            'ramp_duration': dialog._accelerationRampDuration.text(),
            'u_name': dialog._accelerationUName.text()}


# ----------------------------------------------------------------------------- FF-0347
# OK as above, and a warning cell_zones.condition.set answers (a polynomial source whose
# every coefficient is 0: kept, it adds nothing) is shown before the dialog closes.
_accept_without_warnings = CellZoneConditionDialog._accept


@qasync.asyncSlot()
async def _acceptShowingWarnings(self):
    from foamflow.commands import session
    from foamflow.commands.errors import PersistenceFailed, ValidationFailed
    try:
        result = session().call('cell_zones.condition.set', {'czid': int(self._czid), 'settings': self.settings()})
    except ValidationFailed as refusal:
        if refusal.details.get('reason') not in ('refused', 'save_rule'):  # Q2-A: a save rule's text is shown too
            raise
        await AsyncMessageBox().information(self, self.tr("Input Error"), refusal.message)
        return
    except PersistenceFailed as failed:
        if failed.details.get('reason') != 'exception' or failed.cause is None:
            raise
        raise failed.cause
    warnings = (result or {}).get('warnings') if isinstance(result, dict) else None
    if warnings:
        await AsyncMessageBox().warning(self, self.tr("Warning"), '\n'.join(w['message'] for w in warnings))
    # FF-0769: the region type (models.structural_region.save) after the material is stored; a refusal is
    # shown by the AB1-A1 wrapper below and the dialog stays open, a notice is shown before it closes.
    notices = self._materialsWidget.structuralSave() if self._materialsWidget is not None else []
    if notices:
        await AsyncMessageBox().information(self, self.tr("Structural Region"), '\n'.join(notices))
    self.accept()


# (not __wrapped__: qasync's slot already names the coroutine there, and inspect.unwrap, which the
# tests use to run a slot, would walk on to the old OK; the old one stays as _accept_without_warnings)
CellZoneConditionDialog._accept = _acceptShowingWarnings


# ----------------------------------------------------------------------------- AB1-A1
# Every refusal of cell_zones.condition.set is shown in the Input Error box with its message: a shape or choice
# refusal (reason not 'refused' / 'save_rule', nothing written) left the slot above as a traceback.
_accept_raising_shape_refusals = _acceptShowingWarnings.__wrapped__


@qasync.asyncSlot()
async def _acceptShowingEveryRefusal(self):
    from foamflow.commands.errors import ValidationFailed
    try:
        await _accept_raising_shape_refusals(self)
    except ValidationFailed as refusal:
        await AsyncMessageBox().information(self, self.tr("Input Error"), refusal.message)


CellZoneConditionDialog._accept = _acceptShowingEveryRefusal


# ------------------------------------------------- HO3 wave 3 lane W3A (plan part 3, G5; module tail)
# A cell zone that is a rotating part of the .foammesh (setup.rotatingParts) shows the part above the
# MRF fields. Nothing is switched on by the import: when the person makes the zone an MRF zone, the
# axis origin and direction are filled from the part (while the record says the person has not changed
# them); the speed is the person's. A reset arrow beside each group restores the file's value. OK stores
# through cell_zones.condition.set as always; the record is noted after a successful OK.
import logging as _w3aLogging  # noqa: E402 - module tail

_w3aLogger = _w3aLogging.getLogger(__name__)
_CellZoneConditionDialog_init_noPart = CellZoneConditionDialog.__init__
_accept_noPartNote = CellZoneConditionDialog._accept.__wrapped__


def _CellZoneConditionDialog_init(self, parent, czid, rname=None):
    _CellZoneConditionDialog_init_noPart(self, parent, czid, rname)
    self._rotatingPart = None
    try:
        _addRotatingPart(self)
    except Exception:  # noqa: BLE001 - the part is optional; the dialog works without it
        _w3aLogger.warning('rotating part of the FoamMesh file not shown', exc_info=True)


def _mrfEdits(self):
    ui = self._MRFZone._ui
    return ((ui.rotationAxisOriginX, ui.rotationAxisOriginY, ui.rotationAxisOriginZ),
            (ui.rotationAxisDirectionX, ui.rotationAxisDirectionY, ui.rotationAxisDirectionZ))


def _addRotatingPart(self):
    from PySide6.QtWidgets import QLabel
    from foamflow.base.boundary import handoff_setup, handoff_values
    from foamflow.view.widgets.reset_arrow import ResetArrowButton
    if self._MRFZone is None or CellZoneDB.isRegion(self._name):
        return
    part = handoff_setup.partForZone(self._rname or '', self._name)
    if part is None:
        return
    self._rotatingPart = part
    record = handoff_values.for_case()
    self._partFile = {f: record.file_value(part['sid'], f) if record is not None else None
                      for f in (handoff_setup.FIELD_ORIGIN, handoff_setup.FIELD_AXIS)}
    self._partChanged = {f: bool(record is not None and record.is_changed(part['sid'], f))
                         for f in self._partFile}
    self._mrfAtOpen = coredb.CoreDB().getValue(self._xpath + '/zoneType') == ZoneType.MRF.value
    ui = self._MRFZone._ui
    info = QLabel(handoff_setup.describePart(part) + ' ' + self.tr(
        'Choose MRF here (or a sliding mesh on the Dynamic Mesh page) and enter the speed: the sign of the '
        'speed about the axis gives the direction.'), self._MRFZone)
    info.setObjectName('rotatingPartInfo')
    info.setWordWrap(True)
    ui.verticalLayout_2.insertWidget(0, info)
    self._ui.rotatingPartInfo = info
    self._partArrows = {}
    for field, form, edits, name in ((handoff_setup.FIELD_ORIGIN, ui.formLayout_2, _mrfEdits(self)[0],
                                      'mrfOriginResetArrow'),
                                     (handoff_setup.FIELD_AXIS, ui.formLayout_3, _mrfEdits(self)[1],
                                      'mrfAxisResetArrow')):
        arrow = ResetArrowButton(self._MRFZone, name)
        form.addRow('', arrow)
        arrow.clicked.connect(lambda _c=False, f=field: _resetPartField(self, f))
        for e in edits:
            e.textChanged.connect(lambda _t, f=field: _showPartArrow(self, f))
        self._partArrows[field] = arrow
        setattr(self._ui, name, arrow)
        _showPartArrow(self, field)
    self._ui.zoneTypeRadioGroup.idToggled.connect(lambda _id, checked: checked and _fillPartOnMRF(self))


def _partFieldEdits(self, field):
    from foamflow.base.boundary import handoff_setup
    origin, axis = _mrfEdits(self)
    return origin if field == handoff_setup.FIELD_ORIGIN else axis


def _showPartArrow(self, field):
    from foamflow.base.boundary import handoff_setup
    arrow = (getattr(self, '_partArrows', None) or {}).get(field)
    value = (getattr(self, '_partFile', None) or {}).get(field)
    if arrow is None:
        return
    current = handoff_setup.normalTexts(e.text() for e in _partFieldEdits(self, field))
    arrow.setChanged(value is not None and current != list(value), ' '.join(value or []))


def _resetPartField(self, field):
    value = (getattr(self, '_partFile', None) or {}).get(field)
    if value is None:
        return
    for e, v in zip(_partFieldEdits(self, field), value):
        e.setText(v)


def _fillPartOnMRF(self):
    """The person chose MRF for a zone that was not MRF: the part's origin and axis fill the fields,
    unless the person changed them from the file's values before."""
    if self._rotatingPart is None or self._mrfAtOpen or not self._ui.MRF.isChecked():
        return
    for field, value in self._partFile.items():
        if value is not None and not self._partChanged.get(field):
            _resetPartField(self, field)


@qasync.asyncSlot()
async def _acceptNotingPart(self):
    await _accept_noPartNote(self)
    part = getattr(self, '_rotatingPart', None)
    if part is None or self.result() != QDialog.DialogCode.Accepted or not self._ui.MRF.isChecked():
        return
    try:
        from foamflow.base.boundary import handoff_setup, handoff_values
        for field in (handoff_setup.FIELD_ORIGIN, handoff_setup.FIELD_AXIS):
            handoff_values.note_field(part['sid'], field,
                                      handoff_setup.normalTexts(e.text() for e in _partFieldEdits(self, field)))
    except Exception:  # noqa: BLE001 - the zone is saved; only its record note failed
        _w3aLogger.warning('rotating part not noted in the hand-off record', exc_info=True)


_CellZoneConditionDialog_init.__wrapped__ = _CellZoneConditionDialog_init_noPart
CellZoneConditionDialog.__init__ = _CellZoneConditionDialog_init
# (not __wrapped__, as above: qasync's slot names the coroutine there)
CellZoneConditionDialog._accept = CellZoneConditionDialog._acceptNotingPart = _acceptNotingPart


# ---- GW.6 lane A (cellzones/01_cell_zone_condition, owner-approved widget decision 2026-12-07) -----------------
# A ~720 px tabbed dialog instead of three side-by-side columns: Materials & Region (whole-region rows only),
# Zone Type (the MRF / porous / actuator page under the radios), Sources, Constraints, Advanced Models. Each
# advanced model is one titled block whose fields show only while its box is ticked; a source / constraint block
# shows its fields only while it is ticked; a tab title carries a dot / count when something on it is active.
# Only widgets move: every objectName, field and the settings()/save path stay as they were, and visibility is
# driven by the same check boxes / radios the save path reads. Appended so no cited line moves.
from PySide6.QtWidgets import QFrame as _gw6QFrame, QScrollArea as _gw6QScrollArea, QTabWidget as _gw6QTabWidget  # noqa: E402,E501
from PySide6.QtCore import Qt as _gw6Qt  # noqa: E402

_gw6_init_before_tabs = CellZoneConditionDialog.__init__
_gw6_gating_before_blocks = CellZoneConditionDialog._applyAdvancedModelGating
_gw6_setMaterials_before_collapse = CellZoneConditionDialog._setMaterials

_GW6_MODEL_TITLES = {
    'volumeBlockage': 'Volume Blockage', 'solidBlockage': 'Solid Blockage',
    'solidThermalEquilibrium': 'Solid Thermal Equilibrium', 'volumeSource': 'Volume Source',
    'massSource': 'Mass Source', 'acceleration': 'Acceleration'}


def _gw6ScrollPage(widget, name):
    scroll = _gw6QScrollArea()
    scroll.setObjectName(name)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(_gw6QFrame.Shape.NoFrame)
    scroll.setWidget(widget)
    return scroll


def _gw6ModelBlocks(self):
    """One titled block per advanced model; the model's rows move out of the flat form into it."""
    form = self._fvModelsLayout
    self._gw6Blocks = {}
    for key, (checkbox, widgets) in self._advancedModelRows.items():
        block = QGroupBox(self.tr(_GW6_MODEL_TITLES.get(key, key)), self._fvModelsGroup)
        block.setObjectName(f'{key}Block')
        blockForm = QFormLayout(block)
        blockForm.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for w in widgets:
            label = form.labelForField(w)
            if form.indexOf(w) < 0:
                continue
            taken = form.takeRow(w)
            labelWidget = taken.labelItem.widget() if taken.labelItem is not None else None
            if w is checkbox and labelWidget is not None:
                labelWidget.setText(self.tr('Enabled'))
            if labelWidget is None and label is not None:
                labelWidget = label
            if labelWidget is not None:
                blockForm.addRow(labelWidget, w)
            else:
                blockForm.addRow(w)
        form.addRow(block)
        self._gw6Blocks[key] = (block, blockForm)
        checkbox.toggled.connect(self._applyAdvancedModelGating)


def _gw6ApplyAdvancedModelGating(self):
    _gw6_gating_before_blocks(self)
    blocks = getattr(self, '_gw6Blocks', None)
    if not blocks:
        return
    for key, (checkbox, widgets) in self._advancedModelRows.items():
        block, blockForm = blocks[key]
        offered = not checkbox.isHidden()
        block.setVisible(offered)
        label = blockForm.labelForField(checkbox)
        if label is not None:
            label.setVisible(offered)
        for w in widgets:
            if w is checkbox:
                continue
            visible = offered and checkbox.isChecked() and not w.isHidden()
            w.setVisible(visible)
            label = blockForm.labelForField(w)
            if label is not None:
                label.setVisible(visible)
    _gw6UpdateTabMarks(self)


def _gw6CheckableGroups(container):
    return [g for g in container.findChildren(QGroupBox) if g.isCheckable()]


def _gw6CollapseGroup(group, checked):
    """A ticked source / constraint block shows its fields; unticked, only its header. The fields hidden by
    the block's own rules stay hidden (only what was shown is hidden and given back)."""
    if checked:
        for w in getattr(group, '_gw6Collapsed', []):
            w.setVisible(True)
        group._gw6Collapsed = []
        return
    hidden = [w for w in group.findChildren(QWidget, options=_gw6Qt.FindChildOption.FindDirectChildrenOnly)
              if not w.isHidden()]
    for w in hidden:
        w.setVisible(False)
    group._gw6Collapsed = list(getattr(group, '_gw6Collapsed', [])) + hidden


def _gw6HookGroups(self):
    for container in (self._ui.sourceTerms, self._ui.fixedValues):
        for group in _gw6CheckableGroups(container):
            if getattr(group, '_gw6Hooked', False):
                continue
            group._gw6Hooked = True
            group.toggled.connect(lambda checked, g=group: (_gw6CollapseGroup(g, checked), _gw6UpdateTabMarks(self)))
            _gw6CollapseGroup(group, group.isChecked())


def _gw6SetMaterials(self, primary, secondaries):
    _gw6_setMaterials_before_collapse(self, primary, secondaries)
    if getattr(self, '_gw6Tabs', None) is not None:
        _gw6HookGroups(self)
        _gw6UpdateTabMarks(self)


def _gw6UpdateTabMarks(self):
    tabs = getattr(self, '_gw6Tabs', None)
    if tabs is None:
        return
    counts = {
        'czTabSources': sum(g.isChecked() for g in _gw6CheckableGroups(self._ui.sourceTerms)),
        'czTabConstraints': sum(g.isChecked() for g in _gw6CheckableGroups(self._ui.fixedValues)),
        'czTabAdvancedModels': sum(cb.isChecked() for cb, _w in self._advancedModelRows.values()),
    }
    for index in range(tabs.count()):
        page = tabs.widget(index)
        base = page.property('gw6TabTitle')
        if page.objectName() == 'czTabZoneType':
            active = not self._ui.none.isChecked()
            tabs.setTabText(index, f'{base} \u2022' if active else base)
        elif page.objectName() in counts:
            n = counts[page.objectName()]
            tabs.setTabText(index, f'{base} ({n})' if n else base)


def _gw6BuildTabs(self):
    isRegion = CellZoneDB.isRegion(self._name)
    settingLayout = self._ui.setting.layout()
    columns = self._ui.horizontalLayout_5
    for w in (self._ui.widget, self._ui.sourceTerms, self._ui.fixedValues):
        columns.removeWidget(w)
    while columns.count():                                  # the spacers between the old columns
        columns.takeAt(0)
    settingLayout.removeWidget(self._fvModelsGroup)
    tabs = _gw6QTabWidget(self._ui.scrollAreaWidgetContents)
    tabs.setObjectName('cellZoneTabs')
    pages = []
    if isRegion:
        # The setting column becomes the Materials & Region page (a solid's thermal transport, added later to
        # the setting layout, lands there too); the zone-type radios and their page move to their own tab.
        zonePage = QWidget()
        zoneLayout = QVBoxLayout(zonePage)
        for w in (self._ui.zoneType, self._zoneTypeStack):
            settingLayout.removeWidget(w)
            zoneLayout.addWidget(w)
        zoneLayout.addStretch()
        pages.append((self._ui.widget, 'czTabMaterials', self.tr('Materials && Region')))
        pages.append((zonePage, 'czTabZoneType', self.tr('Zone Type')))
    else:
        pages.append((self._ui.widget, 'czTabZoneType', self.tr('Zone Type')))
    advancedPage = QWidget()
    advancedLayout = QVBoxLayout(advancedPage)
    advancedLayout.addWidget(self._fvModelsGroup)
    advancedLayout.addStretch()
    pages += [(self._ui.sourceTerms, 'czTabSources', self.tr('Sources')),
              (self._ui.fixedValues, 'czTabConstraints', self.tr('Constraints')),
              (advancedPage, 'czTabAdvancedModels', self.tr('Advanced Models'))]
    for widget, name, title in pages:
        page = _gw6ScrollPage(widget, name)
        page.setProperty('gw6TabTitle', title.replace('&&', '&'))
        tabs.addTab(page, title)
    columns.addWidget(tabs)
    self._gw6Tabs = tabs
    self._ui.cellZoneTabs = tabs
    tabs.setCurrentIndex(0)


def _gw6InitWithTabs(self, parent, czid, rname=None):
    _gw6_init_before_tabs(self, parent, czid, rname)
    self.setWindowTitle(self.tr('Region Condition') if CellZoneDB.isRegion(self._name)
                        else self.tr('Cell Zone Condition'))
    _gw6BuildTabs(self)
    _gw6ModelBlocks(self)
    _gw6HookGroups(self)
    self._applyAdvancedModelGating()
    self._ui.zoneTypeRadioGroup.idToggled.connect(lambda _id, _checked: _gw6UpdateTabMarks(self))
    _gw6UpdateTabMarks(self)
    self.resize(720, 640)


_gw6InitWithTabs.__wrapped__ = _gw6_init_before_tabs
CellZoneConditionDialog.__init__ = _gw6InitWithTabs
CellZoneConditionDialog._applyAdvancedModelGating = _gw6ApplyAdvancedModelGating
CellZoneConditionDialog._setMaterials = _gw6SetMaterials
_gw6SetMaterials.__wrapped__ = _gw6_setMaterials_before_collapse  # FF-0844 guard follows the chain
