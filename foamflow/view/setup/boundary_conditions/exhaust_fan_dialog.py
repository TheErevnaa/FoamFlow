#!/usr/bin/env python
# -*- coding: utf-8 -*-

from uuid import UUID, uuid4
import qasync

from PySide6.QtCore import Qt
import pandas as pd

from foamflow.base.base import TrackedData
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow_core.natural_name_uuid import uuidToNnstr
from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb.project import Project
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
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
            event.ignore()
        else:
            super().keyPressEvent(event)

    @qasync.asyncSlot()
    async def _accept(self):
        if self._fanCurve.isNone() and self._fanCurveName.int == 0:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Edit Fan Curve'))
            return

        try:
            with coredb.CoreDB() as db:
                db.setValue(self._xpath + '/pressure', self._ui.totalPressure.text(), self.tr("Total Pressure"))

                if self._fanCurve.isModified():
                    self._fanCurveName = uuid4()
                    db.setValue(self._xpath + '/fanCurveName', str(self._fanCurveName), self.tr("Fan Curve Name"))
        except ValueException as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))

        Project.instance().fileDB().putDataFrame(uuidToNnstr(self._fanCurveName), pd.DataFrame(self._fanCurve.data()))

        self.accept()

    @qasync.asyncSlot()
    async def _reject(self):
        if self._fanCurveName.int == 0:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Be sure to edit Fan Curve'))
        else:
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
