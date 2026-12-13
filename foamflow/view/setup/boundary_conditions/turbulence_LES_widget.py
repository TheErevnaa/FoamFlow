#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import QLineEdit, QWidget

from foamflow.commands.boundary import turbulence as _turbulence
from foamflow.commands.inputs import _steps
from foamflow.base.xml_helper import Vector
from foamflow.coredb import coredb
from foamflow.view.widgets.vector_widget import VectorWidget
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
        self._ui.specificationMethod.setObjectName('turbulenceSpecificationMethod'); self._ui.label_5.hide(); self._ui.turbulentViscosityRatio.hide()  # noqa: E702  FA-RF2-4: an LES nut is calculated; nothing reads the ratio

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
        # FF-P006: v13 needs a mapper for mappedInternalValue; on an ordinary
        # patch k must carry `offset` or the solver stops at startup.
        self._mappedOffset = VectorWidget(self)
        self._mappedOffset.setObjectName('lesMappedOffset')
        self._mappedOffset.setToolTip(self.tr(
            'Vector from each inlet face to the plane the inflow is sampled from, inside the domain, e.g. (0.0495 0 0) in pitzDailyLESDevelopedInlet. OpenFOAM needs it to find the sampled cells on an ordinary patch. (0 0 0) samples the cells next to the inlet. Ignored when the mesh patch is already of type mappedInternal, which carries its own offset.'))
        self._ui.parametersLayout.addRow(self.tr('Sampling Offset (m)'), self._mappedOffset)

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
        if db.exists(xpath + '/mappedOffset'):
            self._mappedOffset.setVector(Vector.fromElement(db.getElement(xpath + '/mappedOffset')))

    def _values(self):
        offset = self._mappedOffset
        return {'specification': self._ui.specificationMethod.currentData().value,
                'subgridKineticEnergy': self._ui.kineticEnergy.text(),
                'subgridTurbulentIntensity': self._ui.turbulentIntensity.text(),
                # hidden (FA-RF2-4) but still checked and written, as before
                'turbulentViscosityRatio': self._ui.turbulentViscosityRatio.text(),
                'mappedInterpolationScheme': self._mappedInterpolationScheme.text(),
                'mappedOffset': {c: e.text() for c, e in zip('xyz', (offset._x, offset._y, offset._z))}}

    def _labels(self):
        return {'les_specification': self.tr("LES Specification"),
                'subgridKineticEnergy': self.tr('Subgrid Kinetic Energy'),
                'subgridTurbulentIntensity': self.tr("Subgrid Turbulent Intensity"),
                'turbulentViscosityRatio': self.tr("Turbulent Viscosity Ratio"),
                'mappedInterpolationScheme': self.tr('Interpolation Scheme'),
                'mappedOffset': self.tr('Sampling Offset')}

    def appendToWriter(self, writer):
        # The saving rule is the command layer's (boundary.turbulence.set). For
        # the mapped method k.py writes 'type mappedInternalValue' with the
        # scheme and the subgrid k as the seeded 'value'; the scheme and offset
        # leaves are optional (a BC older than them lacks them) and are created
        # when absent, a created offset checked as numbers first (raises).
        db = coredb.CoreDB()
        steps = _turbulence.plan('les', self._xpath, self._values(),
                                 _turbulence.optional_leaves(db, self._xpath, 'les'), self._labels())
        _steps.apply_to_writer(writer, steps)
        return True

    def validate(self):
        refused = _turbulence.check('les', self._values(), self._labels())
        if refused:
            return False, refused[1]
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
        self._ui.parametersLayout.setRowVisible(
            self._mappedOffset,
            specification == SubgridKineticEnergySpecificationMethod.MAPPED_INTERNAL_VALUE)


# ------------------------------------------------------- FF-0459 (BND2, 2026-11-19; module tail)
# One code path: on the dialog's batch writer the widget queues boundary.turbulence.set, the operation
# an API client calls, with the values it shows (one_operation.turbulence_values); the former body
# still runs first on a scratch writer as the widget's own checks (it raises on a bad offset). No
# project open (or not a batch writer): the former body, as before.
_appendToWriter_before_route = TurbulenceLESWidget.appendToWriter


def _TurbulenceLESWidget_appendToWriter_routed(self, writer):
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


_TurbulenceLESWidget_appendToWriter_routed.__wrapped__ = _appendToWriter_before_route
TurbulenceLESWidget.appendToWriter = _TurbulenceLESWidget_appendToWriter_routed
