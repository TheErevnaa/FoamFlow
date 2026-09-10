#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QLineEdit, QWidget

from foamflow_core.pfloat import PFloat

from foamflow.coredb import coredb
from foamflow.coredb.turbulence_model_db import SubgridKineticEnergySpecificationMethod
from .turbulence_LES_widget_ui import Ui_TurbulenceLESWidget


class TurbulenceLESWidget(QWidget):
    RELATIVE_XPATH = '/turbulence/les'

    def __init__(self, xpath):
        super().__init__()
        self._ui = Ui_TurbulenceLESWidget()
        self._ui.setupUi(self)
        # Qualified because this widget is EMBEDDED in boundary-condition
        # dialogs that have a `specificationMethod` of their own -- FreeStream's
        # is the flow-direction one. Two controls under a single objectName mean
        # an untyped `findChild(QWidget, ...)` reaches only the first, so ten
        # combinations were enumerated from this combo and driven on that one.
        self._ui.specificationMethod.setObjectName('turbulenceSpecificationMethod')

        self._ui.specificationMethod.addEnumItems({
            SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_K:            self.tr('Subgrid-Scale K'),
            SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_INTENSITY:    self.tr('Subgrid-Scale Intensity'),
            SubgridKineticEnergySpecificationMethod.MAPPED_INTERNAL_VALUE:      self.tr('Mapped Internal Value')
        })

        # Recycling / developed LES inlet (pitzDailyLESDevelopedInlet): k is
        # sampled from the internal field, so the mapped sampling scheme joins
        # the other subgrid parameters in this same form rather than becoming a
        # separate dialog — it is one more parameter of the LES inlet spec.
        self._mappedInterpolationScheme = QLineEdit('cell', self)
        self._mappedInterpolationScheme.setObjectName('mappedInterpolationScheme')
        self._ui.parametersLayout.addRow(self.tr('Interpolation Scheme'),
                                         self._mappedInterpolationScheme)

        self._xpath = xpath

        self._connectSignalsSlots()
        self._specificationMethodChanged(self._ui.specificationMethod.currentData())

    def on(self):
        return True

    def load(self):
        db = coredb.CoreDB()
        xpath = self._xpath + self.RELATIVE_XPATH

        self._ui.specificationMethod.setCurrentData(
            SubgridKineticEnergySpecificationMethod(db.getValue(xpath + '/specification')))
        self._ui.kineticEnergy.setText(db.getValue(xpath + '/subgridKineticEnergy'))
        self._ui.turbulentIntensity.setText(db.getValue(xpath + '/subgridTurbulentIntensity'))
        self._ui.turbulentViscosityRatio.setText(db.getValue(xpath + '/turbulentViscosityRatio'))
        if db.exists(xpath + '/mappedInterpolationScheme'):
            self._mappedInterpolationScheme.setText(
                db.getValue(xpath + '/mappedInterpolationScheme') or 'cell')

    def appendToWriter(self, writer):
        xpath = self._xpath + self.RELATIVE_XPATH

        specification = self._ui.specificationMethod.currentData()
        writer.append(xpath + '/specification', specification.value, self.tr("LES Specification"))
        if specification == SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_K:
            writer.append(xpath + '/subgridKineticEnergy', self._ui.kineticEnergy.text(),
                          self.tr('Subgrid Kinetic Energy'))
        elif specification == SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_INTENSITY:
            writer.append(xpath + '/subgridTurbulentIntensity', self._ui.turbulentIntensity.text(),
                          self.tr("Subgrid Turbulent Intensity"))
        elif specification == SubgridKineticEnergySpecificationMethod.MAPPED_INTERNAL_VALUE:
            # k.py writes 'type mappedInternalValue' with this scheme and the
            # subgrid k as the seeded 'value'.
            writer.append(xpath + '/subgridKineticEnergy', self._ui.kineticEnergy.text(),
                          self.tr('Subgrid Kinetic Energy'))
            writer.append(xpath + '/mappedInterpolationScheme',
                          self._mappedInterpolationScheme.text().strip() or 'cell',
                          self.tr('Interpolation Scheme'))

        writer.append(xpath + '/turbulentViscosityRatio', self._ui.turbulentViscosityRatio.text(),
                      self.tr("Turbulent Viscosity Ratio"))

        return True

    def validate(self):
        specification = self._ui.specificationMethod.currentData()
        try:
            if specification in (SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_K,
                                 SubgridKineticEnergySpecificationMethod.MAPPED_INTERNAL_VALUE):
                PFloat(self._ui.kineticEnergy.text(), self.tr('Subgrid Kinetic Energy'), low=0)
            elif specification == SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_INTENSITY:
                PFloat(self._ui.turbulentIntensity.text(), self.tr("Subgrid Turbulent Intensity"), low=0, high=100)
            PFloat(self._ui.turbulentViscosityRatio.text(), self.tr("Turbulent Viscosity Ratio"), low=0, lowInclusive=False)
        except ValueError as e:
            return False, str(e)

        return True, ''

    def data(self):
        return None

    def _connectSignalsSlots(self):
        self._ui.specificationMethod.currentDataChanged.connect(self._specificationMethodChanged)

    def _specificationMethodChanged(self, specification):
        # A mapped inlet still seeds a subgrid k value, so the K row stays with it.
        self._ui.parametersLayout.setRowVisible(
            self._ui.kineticEnergy,
            specification in (SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_K,
                              SubgridKineticEnergySpecificationMethod.MAPPED_INTERNAL_VALUE))
        self._ui.parametersLayout.setRowVisible(
            self._ui.turbulentIntensity,
            specification == SubgridKineticEnergySpecificationMethod.SUBGRID_SCALE_INTENSITY)
        self._ui.parametersLayout.setRowVisible(
            self._mappedInterpolationScheme,
            specification == SubgridKineticEnergySpecificationMethod.MAPPED_INTERNAL_VALUE)
