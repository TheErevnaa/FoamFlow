#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit

from widgets.async_message_box import AsyncMessageBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter, boolToDBText
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.coredb.numerical_db import NumericalDB
from .advanced_dialog_ui import Ui_AdvancedDialog


class AdvancedDialog(QDialog):
    RELATIVE_XPATH = '/advanced'

    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_AdvancedDialog()
        self._ui.setupUi(self)

        self._xpath = NumericalDB.NUMERICAL_CONDITIONS_XPATH + self.RELATIVE_XPATH
        self._setupPressureLimitControls()

        isEnergeOn = ModelsDB.isEnergyModelOn()

        if not isEnergeOn:
            self._ui.equationEnergy.setEnabled(False)
            self._ui.includeViscousDissipationTerms.setEnabled(False)
            self._ui.includeKineticEnergyTerms.setEnabled(False)
            self._ui.includePressureWorkTerms.setEnabled(False)

        self._ui.equationUDS.setEnabled(UserDefinedScalarsDB.hasDefined())

        self._ui.collateralAge.setEnabled(not GeneralDB.isTimeTransient())
        self._ui.collateralHeatTransferCoefficient.setEnabled(isEnergeOn)
        self._ui.collateralMachNumber.setEnabled(isEnergeOn)

        if WorkflowAPIFacade.instance().is_batch_running():
            self._ui.dialogContents.setEnabled(False)
            self._ui.ok.setEnabled(False)

        self._connectSignalsSlots()
        self._load()

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)
        self._ui.equationEnergy.toggled.connect(self._equationEnergyToggled)
        self._ui.includeViscousDissipationTerms.toggled.connect(self._includeViscousDissipationTermsToggled)

    @qasync.asyncSlot()
    async def _accept(self):
        writer = CoreDBWriter()
        writer.append(self._xpath + '/limits/minimumStaticTemperature', self._ui.minimumStaticTemperature.text(),
                      self.tr("Minimum Static Temperature"))
        writer.append(self._xpath + '/limits/maximumStaticTemperature', self._ui.maximumStaticTemperature.text(),
                      self.tr("Maximum Static Temperature"))
        writer.append(self._xpath + '/limits/minimumPressureFactor', self._minimumPressureFactor.text(),
                      self.tr("Minimum Pressure Factor"))
        writer.append(self._xpath + '/limits/maximumPressureFactor', self._maximumPressureFactor.text(),
                      self.tr("Maximum Pressure Factor"))
        writer.append(self._xpath + '/limits/maximumViscosityRatio', self._ui.maximumViscosityRatio.text(),
                      self.tr("Maximum Viscosity Ratio"))

        writer.append(self._xpath + '/equations/flow', boolToDBText(self._ui.equationFlow.isChecked()),
                      self.tr("Flow Equation"))
        if ModelsDB.isEnergyModelOn():
            writer.setAttribute(self._xpath + '/equations/energy', 'disabled',
                                boolToDBText(not self._ui.equationEnergy.isChecked()))
            writer.append(self._xpath + '/equations/energy/includeViscousDissipationTerms',
                          boolToDBText(self._ui.includeViscousDissipationTerms.isChecked()),
                          self.tr("Viscous Dissipation Terms"))
            writer.append(self._xpath + '/equations/energy/includeKineticEnergyTerms',
                          boolToDBText(self._ui.includeKineticEnergyTerms                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               .isChecked()),
                          self.tr("Kinetic Energy Terms"))
            writer.append(self._xpath + '/equations/energy/includePressureWorkTerms',
                          boolToDBText(self._ui.includePressureWorkTerms.isChecked()),
                          self.tr("Pressure Work Terms"))

        if UserDefinedScalarsDB.hasDefined():
            writer.append(self._xpath + '/equations/UDS', boolToDBText(self._ui.equationUDS.isChecked()),
                          self.tr("User-defined Scalars Equation"))

        writer.append(self._xpath + '/collateralFields/age', boolToDBText(self._ui.collateralAge.isChecked()),
                      self.tr("Age Collateral Field"))
        writer.append(self._xpath + '/collateralFields/heatTransferCoefficient',
                      boolToDBText(self._ui.collateralHeatTransferCoefficient.isChecked()),
                      self.tr("Heat Transfer Coefficient Collateral Field"))
        writer.append(self._xpath + '/collateralFields/machNumber',
                      boolToDBText(self._ui.collateralMachNumber.isChecked()),
                      self.tr("Mach Number Collateral Field"))
        writer.append(self._xpath + '/collateralFields/q', boolToDBText(self._ui.collateralQ.isChecked()),
                      self.tr("Dynamic Pressure Collateral Field"))
        writer.append(self._xpath + '/collateralFields/totalPressure',
                      boolToDBText(self._ui.collateralTotalPressure.isChecked()),
                      self.tr("Total Pressure Collateral Field"))
        writer.append(self._xpath + '/collateralFields/vorticity',
                      boolToDBText(self._ui.collateralVorticity.isChecked()),
                      self.tr("Vorticity Collateral Field"))
        writer.append(self._xpath + '/collateralFields/wallHeatFlux',
                      boolToDBText(self._ui.collateralWallHeatFlux.isChecked()),
                      self.tr("Wall Heat Flux Collateral Field"))
        writer.append(self._xpath + '/collateralFields/wallShearStress',
                      boolToDBText(self._ui.collateralWallShearStress.isChecked()),
                      self.tr("Wall Shear Stress Collateral Field"))
        writer.append(self._xpath + '/collateralFields/wallYPlus',
                      boolToDBText(self._ui.collateralWallYPlus.isChecked()),
                      self.tr("Wall Y Plus Collateral Field"))
        errorCount = writer.write()
        if errorCount > 0:
            await AsyncMessageBox().information(self, self.tr("Input Error"), writer.firstError().toMessage())
        else:
            with coredb.CoreDB() as db:
                base = '/models/fvModels'
                for tag, edit in (
                        ('limitPressureMin', self._limitPressureMin),
                        ('limitTemperaturePhases', self._limitTemperaturePhases),
                        ('boundFields', self._boundFields)):
                    path = f'{base}/{tag}'
                    if edit.text().strip() or db.exists(path):
                        if not db.exists(path):
                            # Create at the element's SCHEMA POSITION, not by
                            # appending. These three are declared in a fixed
                            # order at the end of the fvModels sequence, so a
                            # document that already carries a LATER one rejects
                            # an appended earlier one — five wallBoiling cases
                            # generated no configuration at all because
                            # limitPressureMin was appended after boundFields.
                            self._insertFvModelsLeaf(db, base, tag)
                        db.setValue(path, edit.text())
            self.accept()

    def _load(self):
        db = coredb.CoreDB()
        self._ui.minimumStaticTemperature.setText(db.getValue(self._xpath + '/limits/minimumStaticTemperature'))
        self._ui.maximumStaticTemperature.setText(db.getValue(self._xpath + '/limits/maximumStaticTemperature'))
        self._minimumPressureFactor.setText(db.getValue(self._xpath + '/limits/minimumPressureFactor'))
        try:
            self._boundFields.setText(
                db.getValue('/models/fvModels/boundFields') or '')
        except LookupError:
            self._boundFields.setText('')
        self._maximumPressureFactor.setText(db.getValue(self._xpath + '/limits/maximumPressureFactor'))
        self._ui.maximumViscosityRatio.setText(db.getValue(self._xpath + '/limits/maximumViscosityRatio'))
        try:
            self._limitPressureMin.setText(db.getValue('/models/fvModels/limitPressureMin'))
        except LookupError:
            self._limitPressureMin.clear()
        try:
            self._limitTemperaturePhases.setText(
                db.getValue('/models/fvModels/limitTemperaturePhases'))
        except LookupError:
            self._limitTemperaturePhases.clear()

        equationEnergyOn = db.getAttribute(self._xpath + '/equations/energy', 'disabled') == 'false'
        self._ui.equationFlow.setChecked(db.getBool(self._xpath + '/equations/flow'))
        self._ui.equationEnergy.setChecked(equationEnergyOn)
        self._ui.equationUDS.setChecked(db.getBool(self._xpath + '/equations/UDS'))

        includeViscousDissipationTerms = db.getBool(
            self._xpath + '/equations/energy/includeViscousDissipationTerms')
        self._ui.includeViscousDissipationTerms.setChecked(includeViscousDissipationTerms)
        self._ui.includeKineticEnergyTerms.setChecked(
            db.getBool(self._xpath + '/equations/energy/includeKineticEnergyTerms'))
        self._ui.includePressureWorkTerms.setChecked(
            db.getBool(self._xpath + '/equations/energy/includePressureWorkTerms'))

        self._ui.energyTerms.setEnabled(equationEnergyOn)

        if includeViscousDissipationTerms:
            self._ui.includeKineticEnergyTerms.setEnabled(False)
            self._ui.includePressureWorkTerms.setEnabled(False)

        self._ui.collateralAge.setChecked(db.getBool(self._xpath + '/collateralFields/age'))
        self._ui.collateralHeatTransferCoefficient.setChecked(
            db.getBool(self._xpath + '/collateralFields/heatTransferCoefficient'))
        self._ui.collateralMachNumber.setChecked(db.getBool(self._xpath + '/collateralFields/machNumber'))
        self._ui.collateralQ.setChecked(db.getBool(self._xpath + '/collateralFields/q'))
        self._ui.collateralTotalPressure.setChecked(db.getBool(self._xpath + '/collateralFields/totalPressure'))
        self._ui.collateralVorticity.setChecked(db.getBool(self._xpath + '/collateralFields/vorticity'))
        self._ui.collateralWallHeatFlux.setChecked(db.getBool(self._xpath + '/collateralFields/wallHeatFlux'))
        self._ui.collateralWallShearStress.setChecked(db.getBool(self._xpath + '/collateralFields/wallShearStress'))
        self._ui.collateralWallYPlus.setChecked(db.getBool(self._xpath + '/collateralFields/wallYPlus'))

    def _equationEnergyToggled(self, checked):
        self._ui.energyTerms.setEnabled(checked)

        if not checked:
            self._ui.includeViscousDissipationTerms.setChecked(False)
            self._ui.includeKineticEnergyTerms.setChecked(False)
            self._ui.includePressureWorkTerms.setChecked(False)

    def _includeViscousDissipationTermsToggled(self, checked):
        if checked:
            self._ui.includeKineticEnergyTerms.setChecked(True)
            self._ui.includePressureWorkTerms.setChecked(True)
            self._ui.includeKineticEnergyTerms.setEnabled(False)
            self._ui.includePressureWorkTerms.setEnabled(False)
        elif self._ui.equationEnergy.isChecked():
            self._ui.includeKineticEnergyTerms.setEnabled(True)
            self._ui.includePressureWorkTerms.setEnabled(True)


    # Declared order of the trailing fvModels leaves. A created element must be
    # placed here, not appended.
    _FVMODELS_TAIL_ORDER = ('limitPressureMin', 'limitTemperaturePhases',
                            'wallBoilingModels', 'boundFields')

    def _insertFvModelsLeaf(self, db, base, tag):
        """Create <tag> under <base> at its declared schema position."""
        from lxml import etree
        ns = 'https://foamflow.org'
        try:
            parent = db.getElement(base)
        except Exception:
            db.addElementFromString(base, f'<{tag} xmlns="{ns}"/>')
            return
        element = etree.SubElement(etree.Element('tmp'), f'{{{ns}}}{tag}')
        element.text = ''
        order = self._FVMODELS_TAIL_ORDER
        try:
            after = order.index(tag)
        except ValueError:
            parent.append(element)
            return
        for child in parent:
            name = etree.QName(child).localname
            if name in order and order.index(name) > after:
                child.addprevious(element)
                return
        parent.append(element)

    def _setupPressureLimitControls(self):
        self._minimumPressureFactor = QLineEdit(self._ui.groupBox)
        self._minimumPressureFactor.setObjectName('minimumPressureFactor')
        self._maximumPressureFactor = QLineEdit(self._ui.groupBox)
        self._maximumPressureFactor.setObjectName('maximumPressureFactor')
        self._minimumPressureFactor.setToolTip(
            self.tr('OpenFOAM v13 limitPressure minFactor.'))
        self._maximumPressureFactor.setToolTip(
            self.tr('OpenFOAM v13 limitPressure maxFactor.'))

        self._ui.formLayout.insertRow(
            2, QLabel(self.tr('Minimum Pressure Factor'), self._ui.groupBox), self._minimumPressureFactor)
        self._ui.formLayout.insertRow(
            3, QLabel(self.tr('Maximum Pressure Factor'), self._ui.groupBox), self._maximumPressureFactor)

        self._limitPressureMin = QLineEdit(self._ui.groupBox)
        self._limitPressureMin.setObjectName('limitPressureMin')
        self._limitPressureMin.setToolTip(self.tr(
            'Expert absolute minimum for the OpenFOAM limitPressure fvConstraint.'))
        self._limitTemperaturePhases = QLineEdit(self._ui.groupBox)
        self._limitTemperaturePhases.setObjectName('limitTemperaturePhases')
        self._limitTemperaturePhases.setToolTip(self.tr(
            'Expert YAML list of per-phase limitTemperature constraints.'))
        self._ui.formLayout.insertRow(
            4, QLabel(self.tr('Absolute Pressure Minimum [Pa]'), self._ui.groupBox),
            self._limitPressureMin)
        # fv::bound — verified registered in OpenFOAM 13 as TypeName("bound").
        # Clips a scalar field at a minimum; ballValve and throttle both bound p
        # so the pressure solve cannot go negative in the first steps. Sits with
        # the other expert constraints it belongs to.
        self._boundFields = QLineEdit(self._ui.groupBox)
        self._boundFields.setObjectName('boundFields')
        self._boundFields.setToolTip(self.tr(
            'Expert YAML/JSON list of fv::bound constraints, e.g. '
            '[{"field": "p", "min": 100}].'))
        self._ui.formLayout.insertRow(
            5, QLabel(self.tr('Per-Phase Temperature Limits (YAML)'), self._ui.groupBox),
            self._limitTemperaturePhases)
        self._ui.formLayout.insertRow(
            6, QLabel(self.tr('Field Bounds (YAML)'), self._ui.groupBox),
            self._boundFields)
