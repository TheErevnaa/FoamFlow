#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from widgets.async_message_box import AsyncMessageBox

from foamflow.base.boundary.flow_rate_port import FlowRateSpecification
from foamflow.commands.boundary import _bsteps, outlets as _outlets
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
# FA-A79-15: Volume Flow Rate is offered on every case, compressible included
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .flow_rate_outlet_dialog_ui import Ui_FlowRateOutletDialog


class FlowRateOutletDialog(ResizableDialog):
    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_FlowRateOutletDialog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(500, 400)

        # P1-E: Programmatic QScrollArea wrapping
        from PySide6.QtWidgets import QScrollArea
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        self.layout().removeWidget(self._ui.dialogContents)
        scroll.setWidget(self._ui.dialogContents)
        self.layout().insertWidget(0, scroll)

        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.volumeFlowRate, 'volumeFlowRate', self.tr('Volume Flow Rate'), xpath=self._xpath + '/flowRate/volumeFlowRate')
        apply_numeric_validator_with_feedback(self._ui.massFlowRate, 'massFlowRate', self.tr('Mass Flow Rate'), xpath=self._xpath + '/flowRate/massFlowRate')

        # FA-A79-15: v13 reads volumetricFlowRate on any case (flowRateOutletVelocityFvPatchVectorField.C:88-98,176)
        self._ui.flowRateSpecificationMethod.addItem(self.tr('Volume Flow Rate'),
                                                     FlowRateSpecification.VOLUME_FLOW_RATE)
        self._ui.flowRateSpecificationMethod.addItem(self.tr('Mass Flow Rate'), FlowRateSpecification.MASS_FLOW_RATE)

        self._connectSignalsSlots()
        self._load()

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            spec = self._ui.flowRateSpecificationMethod.currentData()
            edit, label = ((self._ui.volumeFlowRate, self.tr('Volume Flow Rate'))
                           if spec == FlowRateSpecification.VOLUME_FLOW_RATE
                           else (self._ui.massFlowRate, self.tr('Mass Flow Rate')))
            steps = _outlets.flow_rate_steps(self._xpath, spec.value, edit.text(), label)
            try:
                _bsteps.apply_now(steps)
            except ValueException as e:
                raise ValueError(dbErrorToMessage(e)) from e
            finally:
                RegionService.reloadBoundary(self._bcid)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _connectSignalsSlots(self):
        self._ui.flowRateSpecificationMethod.currentIndexChanged.connect(self._onFlowRateSpecificationMethodChanged)
        self._ui.ok.clicked.connect(self._accept)

    def _load(self):
        db = coredb.CoreDB()
        path = self._xpath + '/flowRateOutlet'

        self._ui.flowRateSpecificationMethod.setCurrentIndex(
            self._ui.flowRateSpecificationMethod.findData(
                FlowRateSpecification(db.getValue(path + '/flowRate/specification'))))
        self._ui.volumeFlowRate.setText(db.getValue(path + '/flowRate/volumeFlowRate'))
        self._ui.massFlowRate.setText(db.getValue(path + '/flowRate/massFlowRate'))
        self._onFlowRateSpecificationMethodChanged()

    def _onFlowRateSpecificationMethodChanged(self):
        specification = self._ui.flowRateSpecificationMethod.currentData()
        self._ui.volumeFlowRateWidget.setVisible(specification == FlowRateSpecification.VOLUME_FLOW_RATE)
        self._ui.massFlowRateWidget.setVisible(specification == FlowRateSpecification.MASS_FLOW_RATE)


# One code path: the OK button calls the operation an API client calls.
@qasync.asyncSlot()
async def _FlowRateOutletDialog_accept(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    spec = self._ui.flowRateSpecificationMethod.currentData()
    key, edit = (('volume_flow_rate', self._ui.volumeFlowRate) if spec == FlowRateSpecification.VOLUME_FLOW_RATE
                 else ('mass_flow_rate', self._ui.massFlowRate))
    values = {'specification': spec.value, key: edit.text()}
    try:
        try:
            session().call('boundary.fields.set', {'bcid': int(self._bcid), 'values': values}, raw=True)
        except CommandError as e:
            raise ValueError(window_save.refusal_text(e)) from e
        finally:
            RegionService.reloadBoundary(self._bcid)
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        return
    self.accept()


FlowRateOutletDialog._accept = FlowRateOutletDialog._FlowRateOutletDialog_accept = _FlowRateOutletDialog_accept


# ------------------------------------------------------- GW.6 (widget audit bc/14_flowRateOutlet, owner yes 2026-12-07)
# One Flow Rate group: 'Specification method' (the family wording) with its value directly under it, one
# value row at a time in the same place (as before), unit after the name; no 500 x 400 minimum, so the
# dialog is sized to its two rows.
def _gw6FlowRateOutletLayout(self):
    from . import bc_layout
    self._ui.label.setText(self.tr('Specification method'))
    self._ui.label_2.setText(self.tr('Volume flow rate (m³/s)'))
    self._ui.label_3.setText(self.tr('Mass flow rate (kg/s)'))
    self._ui.dialogContents.layout().addStretch(1)
    bc_layout.okIsDefault(self._ui.ok, self._ui.cancel)
    bc_layout.sizeToContent(self)


def _gw6Install():
    from . import bc_layout
    bc_layout.afterInit(FlowRateOutletDialog, _gw6FlowRateOutletLayout)


_gw6Install()
