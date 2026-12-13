#!/usr/bin/env python
# -*- coding: utf-8 -*-

from uuid import UUID
import qasync

from PySide6.QtCore import Qt
import pandas as pd

from foamflow.base.base import TrackedData
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from foamflow_core.natural_name_uuid import uuidToNnstr
from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb.project import Project
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.commands.boundary import _bsteps, outlets as _outlets
from foamflow.view.widgets.piecewise_linear_dialog import PiecewiseLinearDialog
from foamflow.view.widgets.resizable_dialog import ResizableDialog

from .exhaust_fan_dialog_ui import Ui_ExhaustFanDialog


class ExhaustFanDialog(ResizableDialog):
    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_ExhaustFanDialog()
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

        self._connectSignalsSlots()

        self._load()

    def closeEvent(self, event):
        self._ui.cancel.click()
        event.ignore()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._ui.cancel.click()
            event.ignore()
        else:
            super().keyPressEvent(event)

    @qasync.asyncSlot()
    async def _accept(self):
        refused = _outlets.exhaust_check({'fan_curve': None if self._fanCurve.isNone() else self._fanCurve.data(),
                                          'fan_curve_name': str(self._fanCurveName)})
        if refused and refused[1] == 'missing':
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Edit Fan Curve'))
            return
        edited = self._fanCurve.data() if self._fanCurve.isModified() else None
        try:
            _bsteps.apply_now(_outlets.exhaust_steps(self._xpath, self._bcid, self._ui.totalPressure.text(), edited,
                                                     self.tr("Total Pressure")))
        except (ValueException, DocumentInvalid) as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))
            return
        if edited is None:  # D-S2-11: an unedited save puts the stored name again with an empty table
            Project.instance().fileDB().putDataFrame(uuidToNnstr(self._fanCurveName), pd.DataFrame(self._fanCurve.data()))
        else:
            self._fanCurveName = UUID(coredb.CoreDB().getValue(self._xpath + '/fanCurveName'))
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


# FF-0334 / FF-0459 (exhaust fan): OK through boundary.fields.set (table
# exhaustFan), the operation an API client calls. An unedited save sends no
# curve, so the stored curve is left alone (the old path put the stored name
# again with an empty table). An edited curve is put under a new name by the
# operation. Any refusal is shown and the dialog stays open. Appended at the
# tail (register-cited lines above stay in place).
@qasync.asyncSlot()
async def _ExhaustFanDialog_accept(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    refused = _outlets.exhaust_check({'fan_curve': None if self._fanCurve.isNone() else self._fanCurve.data(),
                                      'fan_curve_name': str(self._fanCurveName)})
    if refused and refused[1] == 'missing':
        await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Edit Fan Curve'))
        return
    edited = self._fanCurve.data() if self._fanCurve.isModified() else None
    values = {'total_pressure': self._ui.totalPressure.text(),
              'fan_curve': None if edited is None else [list(r) for r in edited]}
    try:
        session().call('boundary.fields.set', {'bcid': int(self._bcid), 'values': values}, raw=True)
    except CommandError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), window_save.refusal_text(e))
        return
    if edited is not None:
        self._fanCurveName = UUID(coredb.CoreDB().getValue(self._xpath + '/fanCurveName'))
    self.accept()


ExhaustFanDialog._accept = ExhaustFanDialog._ExhaustFanDialog_accept = _ExhaustFanDialog_accept


# ------------------------------------------------------- GW.6 (widget audit bc/16_exhaustFan, owner yes 2026-12-07)
# One 'Fan' group: Total pressure, then 'Fan curve (P-Q)' with its status ('not set' / n points) and a
# secondary Show/Edit button; OK is the primary button; no fixed 500 x 400 minimum: sized to its rows.
def _gw6ExhaustFanLayout(self):
    from . import bc_layout
    self.setWindowTitle(self.tr('Exhaust Fan'))
    self._ui.pressure.setTitle(self.tr('Fan'))
    self._ui.label.setText(self.tr('Total pressure (Pa)'))
    bc_layout.fanCurveRow(self, self._ui.label_2, self._ui.editFanCurve, self._ui.horizontalLayout)
    bc_layout.okIsDefault(self._ui.ok, self._ui.cancel, self._ui.editFanCurve)
    bc_layout.sizeToContent(self)


def _gw6Install():
    from . import bc_layout
    bc_layout.afterInit(ExhaustFanDialog, _gw6ExhaustFanLayout)


_gw6Install()
