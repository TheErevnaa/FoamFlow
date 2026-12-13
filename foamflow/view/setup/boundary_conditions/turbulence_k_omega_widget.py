#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget, QGroupBox, QFormLayout, QLineEdit, QLabel

from foamflow.commands.boundary import turbulence as _turbulence
from foamflow.commands.inputs import _steps
from foamflow.base.boundary.turbulence import KOmegaSpecification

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
        self._nutBoundaryCombo.addItem(self.tr('Extrapolated (zeroGradient)'), 'zeroGradient')
        self._nutBoundaryCombo.setToolTip(self.tr(
            'Eddy viscosity (nut) on this patch. Prescribed holds the initial '
            'value for the whole run.'))
        _nb = QWidget(); _nb.setObjectName('nutBoundaryRow')  # noqa: E702  GW.6: a plain Turbulence row, no box
        _nbf = QFormLayout(_nb); _nbf.setContentsMargins(0, 0, 0, 0)  # noqa: E702
        _nbf.addRow(QLabel(self.tr('Eddy viscosity (nut)')), self._nutBoundaryCombo)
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
        form.addRow(QLabel(self.tr("Turbulent Intensity (%)")), self._lsIntensity)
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
        # The saving rule is the command layer's (boundary.turbulence.set): every
        # k-omega (and transition SST) value is queued here as one batch on the
        # dialog's writer; `data()` only checks. nutBoundary keeps the optional-
        # leaf rules of the k-epsilon widget (nut.py reads it for k-omega cases).
        # RELATIVE_XPATH is '/turbulence' here, NOT '/turbulence/k-omega' as in
        # the k-epsilon widget: the leaf lives under the model sub-element, which
        # is also where nut.py:64 reads it from.
        db = coredb.CoreDB()
        sst = _turbulence.is_transition_sst(db)
        steps = _turbulence.plan('k_omega', self._xpath, self._values(),
                                 _turbulence.optional_leaves(db, self._xpath, 'k_omega'), self._labels(), sst=sst)
        _steps.apply_to_writer(writer, steps)
        return True

    def _values(self):
        spec = self._ui.specificationMethod.currentData()
        lengthScale = spec == KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE
        return {'specification': spec.value, 'nutBoundary': self._nutBoundaryCombo.currentData() or 'calculated',
                'turbulentKineticEnergy': self._ui.turbulentKineticEnergy.text(),
                'specificDissipationRate': self._ui.specificDissipationRate.text(),
                'turbulentIntensity': (self._lsIntensity if lengthScale else self._ui.turbulentIntensity).text(),
                'turbulentViscosityRatio': self._ui.turbulentViscosityRatio.text(),
                'turbulentLengthScale': self._lsLengthScale.text(),
                'intermittency': self._ui.intermittency.text(),
                'momentumThicknessRe': self._ui.momentumThicknessRe.text()}

    def _labels(self):
        return {'specification': self.tr("Turbulence Specification"), 'nutBoundary': self.tr('nut'),
                'turbulentKineticEnergy': self.tr("Turbulent Kinetic Energy"),
                'specificDissipationRate': self.tr("Specific Dissipation Rate"),
                'turbulentIntensity': self.tr("Turbulent Intensity"),
                'turbulentViscosityRatio': self.tr("Turbulent Viscosity Ratio"),
                'turbulentLengthScale': self.tr("Turbulent Length Scale"),
                'intermittency': self.tr("Intermittency"),
                'momentumThicknessRe': self.tr("Transition onset momentum-thickness Re")}

    def data(self):
        # The host asks data() before it saves; a refused value raises here with
        # the dialog's text (shown as an input error), as before. The values
        # themselves go through appendToWriter.
        refused = _turbulence.check('k_omega', self._values(), self._labels(),
                                    sst=_turbulence.is_transition_sst(coredb.CoreDB()))
        if refused:
            raise ValueError(refused[1])
        return None

    def _connectSignalsSlots(self):
        self._ui.specificationMethod.currentIndexChanged.connect(self._specificationMethodChanged)

    def _specificationMethodChanged(self):
        specification = self._ui.specificationMethod.currentData()
        self._ui.kAndOmega.setVisible(specification == KOmegaSpecification.K_AND_OMEGA)
        self._ui.intensityAndViscocityRatio.setVisible(
            specification == KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO)
        self._lengthScaleGroup.setVisible(
            specification == KOmegaSpecification.INTENSITY_AND_LENGTH_SCALE)


# ------------------------------------------------------- FF-0459 (BND2, 2026-11-19; module tail)
# One code path: on the dialog's batch writer the widget queues boundary.turbulence.set, the operation
# an API client calls, with the values it shows (one_operation.turbulence_values); the former body
# still runs first on a scratch writer as the widget's own checks (it raises on a bad offset). No
# project open (or not a batch writer): the former body, as before.
_appendToWriter_before_route = TurbulenceKOmegaWidget.appendToWriter


def _TurbulenceKOmegaWidget_appendToWriter_routed(self, writer):
    from foamflow.coredb.coredb_writer import CoreDBWriter
    from foamflow.view.widgets import input_route
    from . import one_operation as _one
    target = input_route.target_of(self._xpath)
    if not input_route.can_queue(writer) or not target or target.get('kind') != 'boundary':
        return _appendToWriter_before_route(self, writer)
    if not _appendToWriter_before_route(self, CoreDBWriter()):      # its own checks (a scratch writer)
        return False
    _one.queue_on(writer, 'boundary.turbulence.set',
                  {'bcid': int(target['bcid']), 'values': _one.turbulence_values(self)})
    return True


_TurbulenceKOmegaWidget_appendToWriter_routed.__wrapped__ = _appendToWriter_before_route
TurbulenceKOmegaWidget.appendToWriter = _TurbulenceKOmegaWidget_appendToWriter_routed
