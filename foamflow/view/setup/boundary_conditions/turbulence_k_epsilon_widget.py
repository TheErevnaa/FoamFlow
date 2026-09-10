#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget, QGroupBox, QFormLayout, QLineEdit, QLabel

from foamflow_core.pfloat import PFloat

from foamflow.base.boundary.turbulence import KEpsilonSpecification
from foamflow.coredb import coredb
from .turbulence_k_epsilon_widget_ui import Ui_turbulenceKEpsilonWidget


class TurbulenceKEpsilonWidget(QWidget):
    RELATIVE_XPATH = '/turbulence/k-epsilon'

    def __init__(self, xpath):
        super().__init__()
        self._ui = Ui_turbulenceKEpsilonWidget()
        self._ui.setupUi(self)
        # Qualified because this widget is EMBEDDED in boundary-condition
        # dialogs that have a `specificationMethod` of their own -- FreeStream's
        # is the flow-direction one. Two controls under a single objectName mean
        # an untyped `findChild(QWidget, ...)` reaches only the first, so ten
        # combinations were enumerated from this combo and driven on that one.
        self._ui.specificationMethod.setObjectName('turbulenceSpecificationMethod')

        self._specificationMethods = {
            KEpsilonSpecification.K_AND_EPSILON.value: self.tr("K and Epsilon"),
            KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO.value: self.tr("Intensity and Viscosity Ratio"),
            KEpsilonSpecification.INTENSITY_AND_LENGTH_SCALE.value: self.tr("Intensity and Length Scale"),
            KEpsilonSpecification.SPATIAL_DISTRIBUTION.value: self.tr("External Mapped Data (boundaryData)"),
            KEpsilonSpecification.EXTRAPOLATED.value: self.tr("Extrapolated (zero gradient)"),
        }
        self._setupSpecificationMethodCombo()
        self._buildLengthScaleGroup()

        # Eddy-viscosity boundary form for this patch. Most v13 inlets leave
        # nut solver-calculated; some PRESCRIBE it from the internal field, and
        # a prescribed value is held for the whole run. Sits with the other
        # turbulence inputs for this patch.
        from PySide6.QtWidgets import QComboBox as _QComboBox
        self._nutBoundaryCombo = _QComboBox()
        self._nutBoundaryCombo.setObjectName('nutBoundary')
        self._nutBoundaryCombo.addItem(self.tr('Solver-calculated'), 'calculated')
        self._nutBoundaryCombo.addItem(self.tr('Prescribed (fixedValue)'), 'fixedValue')
        self._nutBoundaryCombo.setToolTip(self.tr(
            'Eddy viscosity (nut) on this patch. Prescribed holds the initial '
            'value for the whole run.'))
        _nb = QGroupBox(self.tr('Eddy Viscosity Boundary'))
        _nbf = QFormLayout(_nb)
        _nbf.addRow(QLabel(self.tr('nut')), self._nutBoundaryCombo)
        self._ui.verticalLayout.addWidget(_nb)

        self._xpath = xpath

        self._connectSignalsSlots()

        self._specificationMethodChanged()

    def _buildLengthScaleGroup(self):
        # Intensity & Length Scale maps to the native Foundation-v13
        # turbulentMixingLength{...}Inlet — exact and portable. Built in code so
        # no .ui change is required.
        self._lengthScaleGroup = QGroupBox(self.tr("Intensity and Length Scale"))
        form = QFormLayout(self._lengthScaleGroup)
        self._lsIntensity = QLineEdit()
        self._lsIntensity.setObjectName('lsIntensity')
        self._lsLengthScale = QLineEdit()
        self._lsLengthScale.setObjectName('lsLengthScale')
        form.addRow(QLabel(self.tr("Turbulent Intensity")), self._lsIntensity)
        form.addRow(QLabel(self.tr("Turbulent Length Scale (m)")), self._lsLengthScale)
        self._ui.verticalLayout.addWidget(self._lengthScaleGroup)

    def on(self):
        return True

    def load(self):
        db = coredb.CoreDB()
        xpath = self._xpath + self.RELATIVE_XPATH

        self._ui.specificationMethod.setCurrentText(
            self._specificationMethods[db.getValue(xpath + '/specification')])
        self._ui.turbulentKineticEnergy.setText(db.getValue(xpath + '/turbulentKineticEnergy'))
        self._ui.turbuelnetDissipationRate.setText(db.getValue(xpath + '/turbulentDissipationRate'))
        self._ui.turbulentIntensity.setText(db.getValue(xpath + '/turbulentIntensity'))
        self._ui.turbulentViscosityRatio.setText(db.getValue(xpath + '/turbulentViscosityRatio'))
        self._lsIntensity.setText(db.getValue(xpath + '/turbulentIntensity'))
        if db.exists(xpath + '/turbulentLengthScale'):
            self._lsLengthScale.setText(db.getValue(xpath + '/turbulentLengthScale'))
        try:
            _nb = db.getValue(xpath + '/nutBoundary')
        except LookupError:
            _nb = 'calculated'
        _i = self._nutBoundaryCombo.findData(_nb or 'calculated')
        self._nutBoundaryCombo.setCurrentIndex(max(0, _i))
        self._specificationMethodChanged()

    def appendToWriter(self, writer):
        xpath = self._xpath + self.RELATIVE_XPATH

        specification = self._ui.specificationMethod.currentData()
        writer.append(xpath + '/specification', specification, self.tr("Turbulence Specification"))
        # minOccurs=0 and in no document template, so a blind append raises
        # LookupError inside CoreDBWriter.updateInDB and rolls back the whole
        # boundary-condition save. Absence already means 'calculated', so only a
        # prescribed value needs the element created.
        _nb = xpath + '/nutBoundary'
        _nbv = self._nutBoundaryCombo.currentData() or 'calculated'
        if coredb.CoreDB().exists(_nb):
            writer.append(_nb, _nbv, self.tr('nut'))
        elif _nbv != 'calculated':
            writer.addElement(xpath,
                              f'<nutBoundary xmlns="https://foamflow.org">'
                              f'{_nbv}</nutBoundary>')
        if specification == KEpsilonSpecification.K_AND_EPSILON.value:
            writer.append(xpath + '/turbulentKineticEnergy', self._ui.turbulentKineticEnergy.text(),
                          self.tr('Turbulent Kinetic Energy'))
            writer.append(xpath + '/turbulentDissipationRate', self._ui.turbuelnetDissipationRate.text(),
                          self.tr("Turbulent Dissipation Rate"))
        elif specification == KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO.value:
            writer.append(xpath + '/turbulentIntensity', self._ui.turbulentIntensity.text(),
                          self.tr("Turbulent Intensity"))
            writer.append(xpath + '/turbulentViscosityRatio', self._ui.turbulentViscosityRatio.text(),
                          self.tr("Turbulent Viscosity Ratio"))
        elif specification == KEpsilonSpecification.INTENSITY_AND_LENGTH_SCALE.value:
            writer.append(xpath + '/turbulentIntensity', self._lsIntensity.text(),
                          self.tr("Turbulent Intensity"))
            writer.append(xpath + '/turbulentLengthScale', self._lsLengthScale.text(),
                          self.tr("Turbulent Length Scale"))

        return True

    def validate(self):
        specification = self._ui.specificationMethod.currentData()
        try:
            if specification == KEpsilonSpecification.K_AND_EPSILON.value:
                PFloat(self._ui.turbulentKineticEnergy.text(), self.tr('Turbulent Kinetic Energy'), low=0)
                PFloat(self._ui.turbuelnetDissipationRate.text(), self.tr("Turbulent Dissipation Rate"), low=0, lowInclusive=False)
            elif specification == KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO.value:
                PFloat(self._ui.turbulentIntensity.text(), self.tr("Turbulent Intensity"), low=0, high=100)
                PFloat(self._ui.turbulentViscosityRatio.text(), self.tr("Turbulent Viscosity Ratio"), low=0, lowInclusive=False)
            elif specification == KEpsilonSpecification.INTENSITY_AND_LENGTH_SCALE.value:
                PFloat(self._lsIntensity.text(), self.tr("Turbulent Intensity"), low=0, high=100)
                PFloat(self._lsLengthScale.text(), self.tr("Turbulent Length Scale"), low=0, lowInclusive=False)
        except ValueError as e:
            return False, str(e)

        return True, ''

    def data(self):
        return None

    def _connectSignalsSlots(self):
        self._ui.specificationMethod.currentIndexChanged.connect(self._specificationMethodChanged)

    def _setupSpecificationMethodCombo(self):
        for value, text in self._specificationMethods.items():
            self._ui.specificationMethod.addItem(text, value)

    def _specificationMethodChanged(self):
        specification = self._ui.specificationMethod.currentData()
        self._ui.kAndEpsilon.setVisible(
            specification == KEpsilonSpecification.K_AND_EPSILON.value)
        self._ui.intensityAndViscocityRatio.setVisible(
            specification == KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO.value)
        self._lengthScaleGroup.setVisible(
            specification == KEpsilonSpecification.INTENSITY_AND_LENGTH_SCALE.value)
