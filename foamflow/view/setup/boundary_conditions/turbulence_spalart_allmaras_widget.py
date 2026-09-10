#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget

from foamflow_core.pfloat import PFloat

from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import SpalartAllmarasSpecification
from .turbulence_spalart_allmaras_widget_ui import Ui_turbulenceSpalartAllmarasWidget


class TurbulenceSpalartAllmarasWidget(QWidget):
    RELATIVE_XPATH = '/turbulence/spalartAllmaras'

    def __init__(self, xpath):
        super().__init__()
        self._ui = Ui_turbulenceSpalartAllmarasWidget()
        self._ui.setupUi(self)
        # Qualified because this widget is EMBEDDED in boundary-condition
        # dialogs that have a `specificationMethod` of their own -- FreeStream's
        # is the flow-direction one. Two controls under a single objectName mean
        # an untyped `findChild(QWidget, ...)` reaches only the first, so ten
        # combinations were enumerated from this combo and driven on that one.
        self._ui.specificationMethod.setObjectName('turbulenceSpecificationMethod')

        self._specificationMethods = {
            SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY.value: self.tr("Modified Turbulent Viscosity"),
            SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO.value: self.tr("Modified Turbulent Viscosity Ratio (nuTilda/nu)"),
        }
        self._setupSpecificationMethodCombo()

        self._xpath = xpath

        self._connectSignalsSlots()

    def on(self):
        return True

    def load(self):
        db = coredb.CoreDB()
        xpath = self._xpath + self.RELATIVE_XPATH

        self._ui.specificationMethod.setCurrentText(
            self._specificationMethods[db.getValue(xpath + '/specification')])
        self._ui.modifiedTurbulentViscosity.setText(db.getValue(xpath + '/modifiedTurbulentViscosity'))
        self._ui.turbulentViscosityRatio.setText(db.getValue(xpath + '/turbulentViscosityRatio'))
        self._specificationMethodChanged()

    def appendToWriter(self, writer):
        xpath = self._xpath + self.RELATIVE_XPATH

        specification = self._ui.specificationMethod.currentData()
        writer.append(xpath + '/specification', specification, self.tr("Turbulence Specification"))
        if specification == SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY.value:
            writer.append(xpath + '/modifiedTurbulentViscosity', self._ui.modifiedTurbulentViscosity.text(),
                          self.tr("Modified Turbulent Viscosity"))
        elif specification == SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO.value:
            writer.append(xpath + '/turbulentViscosityRatio', self._ui.turbulentViscosityRatio.text(),
                          self.tr("Turbulent Viscosity Ratio"))

        return True

    def validate(self):
        specification = self._ui.specificationMethod.currentData()
        try:
            if specification == SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY.value:
                PFloat(self._ui.modifiedTurbulentViscosity.text(), self.tr("Modified Turbulent Viscosity"), low=0)
            elif specification == SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO.value:
                PFloat(self._ui.turbulentViscosityRatio.text(), self.tr("Turbulent Viscosity Ratio"), low=0, lowInclusive=False)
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
        self._ui.modifiedTurbulentViscosityWidget.setVisible(
            specification == SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY.value)
        self._ui.turbulentViscosityRatioWidget.setVisible(
            specification == SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO.value)
