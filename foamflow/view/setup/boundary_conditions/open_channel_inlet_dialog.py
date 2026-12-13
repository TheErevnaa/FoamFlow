#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from widgets.async_message_box import AsyncMessageBox

from foamflow.commands.boundary import _bsteps, inlet_types as _inlets
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.region_db import RegionDB
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .open_channel_inlet_dialog_ui import Ui_OpenChannelInletDialog
from .conditional_widget_helper import ConditionalWidgetHelper


class OpenChannelInletDialog(ResizableDialog):
    RELATIVE_XPATH = '/openChannelInlet'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_OpenChannelInletDialog()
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

        self._turbulenceWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None

        layout = self._ui.dialogContents.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, layout)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)

        self._connectSignalsSlots()
        self._load()

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            writer = CoreDBWriter()

            if not self._turbulenceWidget.appendToWriter(writer):
                return

            if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
                return

            if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
                return

            steps = _inlets.open_channel_inlet_steps(self._xpath, self._ui.volumeFlowRate.text(),
                                                     self.tr("Volume Flow Rate"), writer)
            self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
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

    def _load(self):
        db = coredb.CoreDB()
        path = self._xpath + self.RELATIVE_XPATH

        self._ui.volumeFlowRate.setText(db.getValue(path + '/volumeFlowRate'))

        self._turbulenceWidget.load()
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# VF2 (one operation per OK): the dialog's OK is ONE writing operation, boundary.fields.set with
# the volume flow rate as its value and the embedded parts as groups (turbulence, scalars, species), all or nothing. The checks run
# first, in the dialog's order, with the dialog's own messages, as before. The former body is kept
# for a store the operation does not take (no project open, or an input widget that answered with
# a store write: one_operation.GroupWriter).
_acceptLocal = OpenChannelInletDialog._accept


@qasync.asyncSlot()
async def _acceptInOneOperation(self):
    import inspect
    from foamflow.commands.boundary.inlet_types import number_text
    from . import one_operation as _one
    if not _one.routable():
        return await inspect.unwrap(_acceptLocal)(self)
    try:
        if not self._turbulenceWidget.appendToWriter(CoreDBWriter()):     # its own checks only (a scratch writer)
            return
        queued = _one.GroupWriter(self._bcid)
        if not self._scalarsWidget.appendToWriter(queued, self._xpath + '/userDefinedScalars'):
            return
        if not await self._speciesWidget.appendToWriter(queued, self._xpath + '/species'):
            return
        inputs = queued.groups()
        if inputs is None:
            return await inspect.unwrap(_acceptLocal)(self)
        values = {'volume_flow_rate': number_text(self._ui.volumeFlowRate.text(), self.tr("Volume Flow Rate"))}
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        groups = {name: part for name, part in (('turbulence', _one.turbulence_values(self._turbulenceWidget)),
                                                ('scalars', inputs.get('scalars')),
                                                ('species', inputs.get('species'))) if part}
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return

    try:
        refused = _one.call('boundary.fields.set', self._bcid, values, groups)
    finally:
        RegionService.reloadBoundary(self._bcid)
    if refused:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(refused))
        return

    self.accept()


OpenChannelInletDialog._accept = OpenChannelInletDialog._acceptInOneOperation = _acceptInOneOperation


# ------------------------------------------------------- GW.6 (widget audit bc/07_openChannelInlet, owner yes 2026-12-07)
# The volume flow rate goes into a 'Flow Rate' group (as in the Flow Rate Inlet), Turbulence follows with
# nut as a plain row; no 500 x 400 minimum, so no empty band: the dialog sizes to its content.
def _gw6OpenChannelInletLayout(self):
    from . import bc_layout
    self._ui.label.setText(self.tr('Volume flow rate (m³/s)'))
    bc_layout.boxWidget(self._ui.dialogContents.layout(), self._ui.widget, self.tr('Flow Rate'), 'flowRateGroup')
    self._ui.dialogContents.layout().addStretch(1)
    bc_layout.okIsDefault(self._ui.ok, self._ui.cancel)
    bc_layout.sizeToContent(self)


def _gw6Install():
    from . import bc_layout
    bc_layout.afterInit(OpenChannelInletDialog, _gw6OpenChannelInletLayout)


_gw6Install()
