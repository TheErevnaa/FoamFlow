#!/usr/bin/env python
# -*- coding: utf-8 -*-

from uuid import UUID
import qasync

from PySide6.QtCore import Qt

from foamflow_core.natural_name_uuid import uuidToNnstr
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.base import TrackedData
from foamflow.commands.boundary import _bsteps, inlet_types as _inlets, outlets as _outlets
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.project import Project
from foamflow.coredb.region_db import RegionDB
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.piecewise_linear_dialog import PiecewiseLinearDialog
from .conditional_widget_helper import ConditionalWidgetHelper
from .intake_fan_dialog_ui import Ui_IntakeFanDialog


class IntakeFanDialog(ResizableDialog):
    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_IntakeFanDialog()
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

        self._dialog: PiecewiseLinearDialog
        self._fanCurveName: UUID
        self._fanCurve = TrackedData()

        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.totalPressure, 'pressure', self.tr('Total Pressure'), xpath=self._xpath + '/pressure/totalPressure')

        layout = self._ui.dialogContents.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, layout)
        self._temperatureWidget = ConditionalWidgetHelper.temperatureWidget(self._xpath, bcid, layout)
        self._volumeFractionWidget = ConditionalWidgetHelper.volumeFractionWidget(rname, layout)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)

        self._connectSignalsSlots()

        self._load()

    def closeEvent(self, event):
        self._ui.cancel.click()
        event.ignore()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._ui.cancel.click()
            event.ignore()
        else:
            super().keyPressEvent(event)

    @qasync.asyncSlot()
    async def _accept(self):
        # the fan curve rule of boundary.fields intakeFan (no curve edited, none stored)
        refused = _outlets.exhaust_check({'fan_curve': None if self._fanCurve.isNone() else self._fanCurve.data(),
                                          'fan_curve_name': str(self._fanCurveName)})
        if refused:     # FF-0340: a missing curve, or one that is not ascending (the table's two refusals)
            await AsyncMessageBox().information(self, self.tr('Input Error'), _curve_refusal_text(self, refused))
            return

        valid, msg = self._volumeFractionWidget.validate()
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        valid, msg = ConditionalWidgetHelper.validateWidgets(
            self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        try:
            writer = CoreDBWriter()
            # the total pressure is boundary.fields intakeFan's (inlet_types.intake_fan_steps)

            if not self._turbulenceWidget.appendToWriter(writer):
                return

            if not self._temperatureWidget.appendToWriter(writer):
                return

            if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
                return

            if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
                return

            if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
                return

            edited = self._fanCurve.data() if self._fanCurve.isModified() else None
            steps = _inlets.intake_fan_steps(self._xpath, self._bcid, self._ui.totalPressure.text(), edited,
                                             self.tr("Total Pressure"), writer)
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

    def _reject(self):
        # FF-0830 (owner decision 2026-12-02): Cancel, Esc and the window X always discard the edits and
        # close. A fan boundary left without a curve is refused when the case is generated, naming the
        # boundary (services/setup_api/rules.py, boundary.fanCurve); a constant jump needs no curve.
        self.reject()

    def _load(self):
        db = coredb.CoreDB()
        self._ui.totalPressure.setText(db.getValue(self._xpath + '/pressure'))

        self._fanCurveName = UUID(db.getValue(self._xpath + '/fanCurveName'))

        self._turbulenceWidget.load()
        self._temperatureWidget.load()
        # R5: v13 takes a fixed T in any profile here (temperature_widget.py foot).
        self._volumeFractionWidget.load(self._xpath + '/volumeFractions')
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')

    def _connectSignalsSlots(self):
        self._ui.editFanCurve.clicked.connect(self._editFanCurve)
        self._ui.ok.clicked.connect(self._accept)
        self._ui.cancel.clicked.connect(self._reject)

    def _editFanCurve(self):
        if self._fanCurve.isNone() and self._fanCurveName.int != 0:
            df = Project.instance().fileDB().getDataFrame(uuidToNnstr(self._fanCurveName))
            if df is not None:
                self._fanCurve = TrackedData(df.values.tolist())

        self._dialog = PiecewiseLinearDialog(self, self.tr('Fan Curve'), 'Q', 'm3/s', ['P'], 'Pa', self._fanCurve.data())
        self._dialog.accepted.connect(self._fanCurveAccepted)
        self._dialog.open()

    def _fanCurveAccepted(self):
        self._fanCurve.setData(self._dialog.getData())



# FF-0340: the text of the fan curve rule's refusal (boundary.fields table
# intakeFan, outlets.exhaust_check): no curve, or a curve that is not ascending.
def _curve_refusal_text(dialog, refused) -> str:
    if refused[1] == 'missing':
        return dialog.tr('Edit Fan Curve')
    return str(refused[2])


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# VF2 (one operation per OK): the dialog's OK is ONE writing operation, boundary.fields.set with the
# total pressure and a newly edited fan curve as its values (table intakeFan) and the embedded parts
# as groups (turbulence, temperature, volume_fractions, scalars, species), all or nothing. The
# checks run first, in the dialog's order, with the dialog's own messages, as before. The former
# body is kept for a store the operation does not take (no project open, or an input widget that
# answered with a store write: one_operation.GroupWriter).
_acceptLocal = IntakeFanDialog._accept


@qasync.asyncSlot()
async def _acceptInOneOperation(self):
    import inspect
    from . import one_operation as _one
    if not _one.routable():
        return await inspect.unwrap(_acceptLocal)(self)

    refused = _outlets.exhaust_check({'fan_curve': None if self._fanCurve.isNone() else self._fanCurve.data(),
                                      'fan_curve_name': str(self._fanCurveName)})
    if refused:     # FF-0340: a missing curve, or one that is not ascending (the table's two refusals)
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(_curve_refusal_text(self, refused)))
        return

    valid, msg = self._volumeFractionWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    valid, msg = ConditionalWidgetHelper.validateWidgets(
        self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    try:
        if not self._turbulenceWidget.appendToWriter(CoreDBWriter()):     # its own checks only (a scratch writer)
            return
        if not self._temperatureWidget.appendToWriter(CoreDBWriter()):
            return
        queued = _one.GroupWriter(self._bcid)
        if not await self._volumeFractionWidget.appendToWriter(queued, self._xpath + '/volumeFractions'):
            return
        if not self._scalarsWidget.appendToWriter(queued, self._xpath + '/userDefinedScalars'):
            return
        if not await self._speciesWidget.appendToWriter(queued, self._xpath + '/species'):
            return
        inputs = queued.groups()
        if inputs is None:
            return await inspect.unwrap(_acceptLocal)(self)
        values = {'total_pressure': self._ui.totalPressure.text()}
        if self._fanCurve.isModified():
            values['fan_curve'] = self._fanCurve.data()
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        groups = {name: part for name, part in (('turbulence', _one.turbulence_values(self._turbulenceWidget)),
                                                ('temperature', _one.temperature_of_widget(self._temperatureWidget)),
                                                ('volume_fractions', inputs.get('volume_fractions')),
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


IntakeFanDialog._accept = IntakeFanDialog._acceptInOneOperation = _acceptInOneOperation


# ------------------------------------------------------- GW.6 (widget audit bc/05_intakeFan, owner yes 2026-12-07)
# The group is 'Fan', as in the Exhaust Fan dialog (rule 6); window title 'Intake Fan'; the curve row is
# 'Fan curve (P-Q)' with its status ('not set' / n points) and a secondary Show/Edit button; OK is primary.
def _gw6IntakeFanLayout(self):
    from . import bc_layout
    self.setWindowTitle(self.tr('Intake Fan'))
    self._ui.pressure.setTitle(self.tr('Fan'))
    self._ui.label.setText(self.tr('Total pressure (Pa)'))
    bc_layout.fanCurveRow(self, self._ui.label_2, self._ui.editFanCurve, self._ui.horizontalLayout)
    bc_layout.okIsDefault(self._ui.ok, self._ui.cancel, self._ui.editFanCurve)


def _gw6Install():
    from . import bc_layout
    bc_layout.afterInit(IntakeFanDialog, _gw6IntakeFanLayout)


_gw6Install()
