#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget, QGroupBox, QFormLayout, QLineEdit, QLabel

from foamflow_core.pfloat import PFloat

from foamflow.base.boundary.turbulence import KOmegaSpecification, BoundaryKOmega, KOmega, BoundaryTransitionSST
from foamflow.base.boundary.turbulence import TransitionSST
from foamflow.coredb import coredb
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel
from .turbulence_k_omega_widget_ui import Ui_turbulenceKOmegaWidget


class TurbulenceKOmegaWidget(QWidget):
    RELATIVE_XPATH = '/turbulence'

    def __init__(self, xpath):
        super().__init__()
        self._ui = Ui_turbulenceKOmegaWidget()
        self._ui.setupUi(self)
        # Qualified because this widget is EMBEDDED in boundary-condition
        # dialogs that have a `specificationMethod` of their own -- FreeStream's
        # is the flow-direction one. Two controls under a single objectName mean
        # an untyped `findChild(QWidget, ...)` reaches only the first, so ten
        # combinations were enumerated from this combo and driven on that one.
        self._ui.specificationMethod.setObjectName('turbulenceSpecificationMethod')

        self._ui.specificationMethod.addItem(self.tr("K and Omega"),
                                             KOmegaSpecification.K_AND_OMEGA)
        self._ui.specificationMethod.addItem(self.tr("Intensity and Viscosity Ratio"),
                                             KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO)
        self._ui.specificationMethod.addItem(self.tr("Intensity and Length Scale"),
                                             KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE)
        self._ui.specificationMethod.addItem(self.tr("External Mapped Data (boundaryData)"),
                                             KOmegaSpecification.SPATIAL_DISTRIBUTION)
        self._ui.specificationMethod.addItem(self.tr("Extrapolated (zero gradient)"),
                                             KOmegaSpecification.EXTRAPOLATED)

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

    def _buildLengthScaleGroup(self):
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

        self._ui.specificationMethod.setCurrentIndex(
            self._ui.specificationMethod.findData(KOmegaSpecification(db.getValue(xpath + '/k-omega/specification'))))
        self._ui.turbulentKineticEnergy.setText(db.getValue(xpath + '/k-omega/turbulentKineticEnergy'))
        self._ui.specificDissipationRate.setText(db.getValue(xpath + '/k-omega/specificDissipationRate'))
        self._ui.turbulentIntensity.setText(db.getValue(xpath + '/k-omega/turbulentIntensity'))
        self._ui.turbulentViscosityRatio.setText(db.getValue(xpath + '/k-omega/turbulentViscosityRatio'))
        self._lsIntensity.setText(db.getValue(xpath + '/k-omega/turbulentIntensity'))
        if db.exists(xpath + '/k-omega/turbulentLengthScale'):
            self._lsLengthScale.setText(db.getValue(xpath + '/k-omega/turbulentLengthScale'))
        # The nut combo had no load side at all, so a saved 'fixedValue' came
        # back as 'Solver-calculated' every time. Absent means calculated.
        _nb = xpath + '/k-omega/nutBoundary'
        _nbv = (db.getValue(_nb) or 'calculated') if db.exists(_nb) else 'calculated'
        self._nutBoundaryCombo.setCurrentIndex(
            max(0, self._nutBoundaryCombo.findData(_nbv)))
        self._specificationMethodChanged()

        if TurbulenceModelsDB.getRASModel() == TurbulenceModel.TRANSITION_SST:
            self._ui.intermittency.setText(db.getValue(xpath + '/transitionSST/intermittency'))
            self._ui.momentumThicknessRe.setText(db.getValue(xpath + '/transitionSST/momentumThicknessRe'))
        else:
            self._ui.transitionSST.setVisible(False)

    def appendToWriter(self, writer):
        # The nut combo is the ONE control here that CoreDBWriter has to carry:
        # `KOmega` has no field for it, so `data()` cannot, and without this the
        # selection was discarded on every save while `nut.py` reads the leaf for
        # k-omega cases. Same optional-leaf rules as the k-epsilon widget.
        # RELATIVE_XPATH is '/turbulence' here, NOT '/turbulence/k-omega' as in
        # the k-epsilon widget: the leaf lives under the model sub-element, which
        # is also where nut.py:64 reads it from.
        parent = self._xpath + self.RELATIVE_XPATH + '/k-omega'
        xpath = parent + '/nutBoundary'
        value = self._nutBoundaryCombo.currentData() or 'calculated'
        if coredb.CoreDB().exists(xpath):
            writer.append(xpath, value, self.tr('nut'))
        elif value != 'calculated':
            writer.addElement(parent,
                              f'<nutBoundary xmlns="https://foamflow.org">'
                              f'{value}</nutBoundary>')
        return True

    def data(self):
        specification = self._ui.specificationMethod.currentData()
        kOmega = KOmega(specification=specification)
        if specification == KOmegaSpecification.K_AND_OMEGA:
            kOmega.turbulentKineticEnergy = str(
                PFloat(self._ui.turbulentKineticEnergy.text(), self.tr("Turbulent Kinetic Energy"), low=0))
            kOmega.specificDissipationRate = str(
                PFloat(self._ui.specificDissipationRate.text(), self.tr("Specific Dissipation Rate"), low=0, lowInclusive=False))
        elif specification == KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO:
            kOmega.turbulentIntensity = str(
                PFloat(self._ui.turbulentIntensity.text(), self.tr("Turbulent Intensity"), low=0, high=100))
            kOmega.turbulentViscosityRatio = str(
                PFloat(self._ui.turbulentViscosityRatio.text(), self.tr("Turbulent Viscosity Ratio"), low=0, lowInclusive=False))
        elif specification == KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE:
            kOmega.turbulentIntensity = str(
                PFloat(self._lsIntensity.text(), self.tr("Turbulent Intensity"), low=0, high=100))
            kOmega.turbulentLengthScale = str(
                PFloat(self._lsLengthScale.text(), self.tr("Turbulent Length Scale"), low=0, lowInclusive=False))

        if TurbulenceModelsDB.getRASModel() == TurbulenceModel.TRANSITION_SST:
            return BoundaryTransitionSST(
                kOmega=kOmega,
                transitionSST=TransitionSST(
                    intermittency=str(PFloat(self._ui.intermittency.text(), self.tr("Intermittency"), low=0, high=1)),
                    momentumThicknessRe=str(
                        PFloat(self._ui.momentumThicknessRe.text(), self.tr("Transition onset momentum-thickness Re"),
                               low=0))))
        else:
            return BoundaryKOmega(kOmega=kOmega)

    def _connectSignalsSlots(self):
        self._ui.specificationMethod.currentIndexChanged.connect(self._specificationMethodChanged)

    def _specificationMethodChanged(self):
        specification = self._ui.specificationMethod.currentData()
        self._ui.kAndOmega.setVisible(specification == KOmegaSpecification.K_AND_OMEGA)
        self._ui.intensityAndViscocityRatio.setVisible(
            specification == KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO)
        self._lengthScaleGroup.setVisible(
            specification == KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE)
