#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget, QGroupBox, QFormLayout, QLineEdit, QLabel

from foamflow.commands.boundary import turbulence as _turbulence
from foamflow.commands.inputs import _steps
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
        form.addRow(QLabel(self.tr("Turbulent Intensity (%)")), self._lsIntensity)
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

    def _values(self):
        spec = self._ui.specificationMethod.currentData()
        lengthScale = spec == KEpsilonSpecification.INTENSITY_AND_LENGTH_SCALE.value
        return {'specification': spec, 'nutBoundary': self._nutBoundaryCombo.currentData() or 'calculated',
                'turbulentKineticEnergy': self._ui.turbulentKineticEnergy.text(),
                'turbulentDissipationRate': self._ui.turbuelnetDissipationRate.text(),
                'turbulentIntensity': (self._lsIntensity if lengthScale else self._ui.turbulentIntensity).text(),
                'turbulentViscosityRatio': self._ui.turbulentViscosityRatio.text(),
                'turbulentLengthScale': self._lsLengthScale.text()}

    def _labels(self):
        return {'specification': self.tr("Turbulence Specification"), 'nutBoundary': self.tr('nut'),
                'turbulentKineticEnergy': self.tr('Turbulent Kinetic Energy'),
                'turbulentDissipationRate': self.tr("Turbulent Dissipation Rate"),
                'turbulentIntensity': self.tr("Turbulent Intensity"),
                'turbulentViscosityRatio': self.tr("Turbulent Viscosity Ratio"),
                'turbulentLengthScale': self.tr("Turbulent Length Scale")}

    def appendToWriter(self, writer):
        # The saving rule is the command layer's (boundary.turbulence.set):
        # the same steps, queued on the dialog's batch writer. nutBoundary is
        # optional (minOccurs=0, in no template): an absent leaf is created
        # only for a prescribed value, since absence already means calculated.
        db = coredb.CoreDB()
        steps = _turbulence.plan('k_epsilon', self._xpath, self._values(),
                                 _turbulence.optional_leaves(db, self._xpath, 'k_epsilon'), self._labels())
        _steps.apply_to_writer(writer, steps)
        return True

    def validate(self):
        refused = _turbulence.check('k_epsilon', self._values(), self._labels())
        if refused:
            return False, refused[1]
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


# ------------------------------------------------------- FF-0459 (BND2, 2026-11-19; module tail)
# One code path: on the dialog's batch writer the widget queues boundary.turbulence.set, the operation
# an API client calls, with the values it shows (one_operation.turbulence_values); the former body
# still runs first on a scratch writer as the widget's own checks (it raises on a bad offset). No
# project open (or not a batch writer): the former body, as before.
_appendToWriter_before_route = TurbulenceKEpsilonWidget.appendToWriter


def _TurbulenceKEpsilonWidget_appendToWriter_routed(self, writer):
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


_TurbulenceKEpsilonWidget_appendToWriter_routed.__wrapped__ = _appendToWriter_before_route
TurbulenceKEpsilonWidget.appendToWriter = _TurbulenceKEpsilonWidget_appendToWriter_routed
