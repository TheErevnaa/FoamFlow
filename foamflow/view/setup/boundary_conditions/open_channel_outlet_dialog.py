#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from widgets.async_message_box import AsyncMessageBox

from foamflow.commands.boundary import _bsteps, outlets as _outlets
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .open_channel_outlet_dialog_ui import Ui_OpenChannelOutletDialog
from .conditional_widget_helper import ConditionalWidgetHelper


class OpenChannelOutletDialog(ResizableDialog):
    RELATIVE_XPATH = '/openChannelOutlet'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_OpenChannelOutletDialog()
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
        apply_numeric_validator_with_feedback(self._ui.meanVelocity, 'velocity', self.tr('Mean Velocity'), xpath=self._xpath + '/velocity/meanVelocity')

        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, self._ui.dialogContents.layout())

        self._connectSignalsSlots()
        self._load()

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            writer = CoreDBWriter()

            if not self._turbulenceWidget.appendToWriter(writer):
                return

            steps = _outlets.open_channel_steps(self._xpath, self._ui.meanVelocity.text(), self.tr("Mean Velocity"),
                                                writer, self._volumeFractionCombo.currentData())  # PF-28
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

        self._ui.meanVelocity.setText(db.getValue(path + '/meanVelocity'))

        self._turbulenceWidget.load()


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# VF2 (one operation per OK): the dialog's OK is ONE writing operation, boundary.fields.set with
# the mean velocity as its value and the embedded parts as groups (turbulence), all or nothing. The checks run
# first, in the dialog's order, with the dialog's own messages, as before. The former body is kept
# for a store the operation does not take (no project open, or an input widget that answered with
# a store write: one_operation.GroupWriter).
_acceptLocal = OpenChannelOutletDialog._accept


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
        values = {'mean_velocity': number_text(self._ui.meanVelocity.text(), self.tr("Mean Velocity")),
                  _outlets.OCO_FRACTION: self._volumeFractionCombo.currentData()}  # PF-28
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        groups = {'turbulence': t} if (t := _one.turbulence_values(self._turbulenceWidget)) else {}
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


OpenChannelOutletDialog._accept = OpenChannelOutletDialog._acceptInOneOperation = _acceptInOneOperation


# ------------------------------------------------------- GW.6 (widget audit bc/17_openChannelOutlet, owner yes 2026-12-07)
# The mean velocity goes into a 'Flow' group, Turbulence follows with nut as a plain row; no 500 x 400
# minimum, so no gap: the dialog sizes to its content.
def _gw6OpenChannelOutletLayout(self):
    from . import bc_layout
    self._ui.label.setText(self.tr('Mean velocity, U<sub>mean</sub> (m/s)'))
    bc_layout.boxWidget(self._ui.dialogContents.layout(), self._ui.widget, self.tr('Flow'), 'flowGroup')
    self._ui.dialogContents.layout().addStretch(1)
    bc_layout.okIsDefault(self._ui.ok, self._ui.cancel)
    bc_layout.sizeToContent(self)


def _gw6Install():
    from . import bc_layout
    bc_layout.afterInit(OpenChannelOutletDialog, _gw6OpenChannelOutletLayout)


_gw6Install()


# ------------------------------------------------------- GW.7 PF-28 (2026-12-11; module tail)
# Volume Fraction: the two forms v13 states beside outletPhaseMeanVelocity (commands/boundary/outlets.py tail).
_OpenChannelOutletDialog_init_before_pf28 = OpenChannelOutletDialog.__init__


def _OpenChannelOutletDialog_init_pf28(self, parent, bcid):
    from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget
    _OpenChannelOutletDialog_init_before_pf28(self, parent, bcid)
    row = QWidget(self)
    self._volumeFractionCombo = QComboBox(row)
    self._volumeFractionCombo.setObjectName('openChannelVolumeFraction')
    names = {'variableHeightFlowRate': self.tr('Variable height flow rate'), 'zeroGradient': self.tr('Zero gradient')}
    for form in _outlets.OCO_FRACTION_FORMS:
        self._volumeFractionCombo.addItem(names[form], form)
    self._volumeFractionCombo.setToolTip(self.tr(
        'Phase volume fractions at the outlet. Variable height flow rate lets the surface height float, with '
        'zero-gradient pressure. Zero gradient is written with fixed-flux pressure, as at the outlet of a wave tank.'))
    self._volumeFractionCombo.setCurrentIndex(self._volumeFractionCombo.findData(
        _outlets.open_channel_fraction(coredb.CoreDB(), self._xpath)))
    form = QFormLayout(row)
    form.setContentsMargins(0, 0, 0, 0)
    form.addRow(self.tr('Volume Fraction'), self._volumeFractionCombo)
    self._ui.widget.parentWidget().layout().addWidget(row)
    from . import bc_layout
    bc_layout.sizeToContent(self)


_OpenChannelOutletDialog_init_pf28.__wrapped__ = _OpenChannelOutletDialog_init_before_pf28
OpenChannelOutletDialog.__init__ = _OpenChannelOutletDialog_init_pf28
