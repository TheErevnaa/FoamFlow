#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QWidget

from foamflow.commands.boundary import turbulence as _turbulence
from foamflow.commands.inputs import _steps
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

    def _values(self):
        return {'specification': self._ui.specificationMethod.currentData(),
                'modifiedTurbulentViscosity': self._ui.modifiedTurbulentViscosity.text(),
                'turbulentViscosityRatio': self._ui.turbulentViscosityRatio.text()}

    def _labels(self):
        return {'specification': self.tr("Turbulence Specification"),
                'modifiedTurbulentViscosity': self.tr("Modified Turbulent Viscosity"),
                'turbulentViscosityRatio': self.tr("Turbulent Viscosity Ratio")}

    def appendToWriter(self, writer):
        # The saving rule is the command layer's (boundary.turbulence.set).
        _steps.apply_to_writer(writer, _turbulence.plan('spalart_allmaras', self._xpath, self._values(), {},
                                                        self._labels()))
        return True

    def validate(self):
        refused = _turbulence.check('spalart_allmaras', self._values(), self._labels())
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
        self._ui.modifiedTurbulentViscosityWidget.setVisible(
            specification == SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY.value)
        self._ui.turbulentViscosityRatioWidget.setVisible(
            specification == SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO.value)


# ------------------------------------------------------- FF-0459 (BND2, 2026-11-19; module tail)
# One code path: on the dialog's batch writer the widget queues boundary.turbulence.set, the operation
# an API client calls, with the values it shows (one_operation.turbulence_values); the former body
# still runs first on a scratch writer as the widget's own checks (it raises on a bad offset). No
# project open (or not a batch writer): the former body, as before.
_appendToWriter_before_route = TurbulenceSpalartAllmarasWidget.appendToWriter


def _TurbulenceSpalartAllmarasWidget_appendToWriter_routed(self, writer):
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


_TurbulenceSpalartAllmarasWidget_appendToWriter_routed.__wrapped__ = _appendToWriter_before_route
TurbulenceSpalartAllmarasWidget.appendToWriter = _TurbulenceSpalartAllmarasWidget_appendToWriter_routed
