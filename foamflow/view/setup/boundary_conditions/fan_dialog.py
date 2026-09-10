#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from uuid import UUID

from PySide6.QtCore import Qt

from foamflow.base.file_data_manager import TableDataForFileDB
from foamflow_core.natural_name_uuid import uuidToNnstr
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.base import TrackedData
from foamflow.base.boundary.boundary_patch import FanPatch
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.base.boundary.fan import Fan
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.project import Project
from foamflow.view.widgets.piecewise_linear_dialog import PiecewiseLinearDialog
from .fan_dialog_ui import Ui_FanDialog
from .coupled_boundary_condition_dialog import CoupledBoundaryConditionDialog


class FanDialog(CoupledBoundaryConditionDialog):
    BOUNDARY_TYPE = BoundaryType.FAN
    RELATIVE_XPATH = '/fan'

    def __init__(self, parent, bcid):
        super().__init__(parent, bcid)
        self._ui = Ui_FanDialog()
        self._ui.setupUi(self)

        self._coupleNameDisplay = self._ui.coupledBoundary

        self._xpath = BoundaryDB.getXPath(bcid)

        self._fanCurveName: UUID
        self._fanCurve = TrackedData()

        self._coupleNameDisplay = self._ui.coupledBoundary
        self._dialog = None

        # How the rise is stated. A measured fan curve is the default; a single
        # constant jump is the idealisation TJunctionFan uses, and the fan curve
        # editor cannot express it (a curve needs at least two points, and the
        # dialog refuses to close without one).
        from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel
        from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit
        self._jumpSpecification = QComboBox(self)
        self._jumpSpecification.setObjectName('jumpSpecification')
        self._jumpSpecification.addItem(
            self.tr('Fan curve (rise against flow rate)'), 'fanCurve')
        self._jumpSpecification.addItem(
            self.tr('Constant pressure jump'), 'constantJump')
        self._jumpSpecification.setToolTip(self.tr(
            'A fan curve makes the rise depend on how much the fan is moving; '
            'a constant jump holds the same rise whatever the flow does.'))
        self._pressureJump = BatchableFloatEdit('0')
        self._pressureJump.setObjectName('pressureJump')
        self._pressureJumpLabel = QLabel(self.tr('Pressure Jump (Pa)'))
        _form = QFormLayout()
        _form.addRow(self.tr('Jump Specification'), self._jumpSpecification)
        _form.addRow(self._pressureJumpLabel, self._pressureJump)
        _layout = self._ui.dialogContents.layout() if hasattr(self._ui, 'dialogContents')             else self.layout()
        if _layout is not None:
            _layout.addLayout(_form) if hasattr(_layout, 'addLayout') else None
        self._jumpSpecification.currentIndexChanged.connect(self._updateJumpInputs)

        self._connectSignalsSlots()
        self._load()

    def _updateJumpInputs(self):
        constant = self._jumpSpecification.currentData() == 'constantJump'
        self._pressureJump.setVisible(constant)
        self._pressureJumpLabel.setVisible(constant)
        if hasattr(self._ui, 'editFanCurve'):
            self._ui.editFanCurve.setEnabled(not constant)

    def closeEvent(self, event):
        self._ui.cancel.click()
        event.ignore()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._ui.cancel.click()
            event.ignore()
        else:
            super().keyPressEvent(event)

    def _connectSignalsSlots(self):
        self._ui.editFanCurve.clicked.connect(self._editFanCurve)
        self._ui.coupledBoundarySelect.clicked.connect(self._openCoupledBoundarySelector)
        self._ui.ok.clicked.connect(self._accept)
        self._ui.cancel.clicked.connect(self._reject)

    def _load(self):
        db = coredb.CoreDB()

        self._setCoupledBoundary(db.getValue(self._xpath + '/coupledBoundary'))
        self._fanCurveName = UUID(db.getValue(self._xpath + '/fanCurveName'))
        self._ui.reverseFanDirection.setChecked(db.getBool(self._xpath + '/fan/reverseDirection'))
        _js = self._xpath + '/fan/jumpSpecification'
        _jsv = (db.getValue(_js) or 'fanCurve') if db.exists(_js) else 'fanCurve'
        self._jumpSpecification.setCurrentIndex(
            max(0, self._jumpSpecification.findData(_jsv)))
        _pj = self._xpath + '/fan/pressureJump'
        self._pressureJump.setText(db.getValue(_pj) if db.exists(_pj) else '0')
        self._updateJumpInputs()

    @qasync.asyncSlot()
    async def _accept(self):
        if self._coupledBoundary == '0':
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Coupled Boundary'))
            return

        _constant = self._jumpSpecification.currentData() == 'constantJump'
        if not _constant and self._fanCurve.isNone() and self._fanCurveName.int == 0:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Edit Fan Curve'))
            return

        data = FanPatch(
            fan=Fan(reverseDirection=self._ui.reverseFanDirection.isChecked(),
                    fanCurve=TableDataForFileDB(data=self._fanCurve.data()) if self._fanCurve.isModified() else None,
                    jumpSpecification=self._jumpSpecification.currentData() or 'fanCurve',
                    pressureJump=self._pressureJump.text() or '0'),
            coupledBoundary=self._coupledBoundary)

        try:
            BoundaryService.updateBoundaryCondition(self._bcid, data)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))

        super().accept()

    @qasync.asyncSlot()
    async def _reject(self):
        if self._fanCurveName.int == 0:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Be sure to edit Fan Curve'))
        else:
            self.reject()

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

    def _setCoupledBoundary(self, bcid):
        super()._setCoupledBoundary(bcid)

        if self._coupledBoundary == '0':
            self._ui.zoneAverageDirectionX.clear()
            self._ui.zoneAverageDirectionY.clear()
            self._ui.zoneAverageDirectionZ.clear()
        else:
            zoneAverageDirection = BoundaryService.getZoneAverageDirectionForFan(self._bcid, self._coupledBoundary)
            self._ui.zoneAverageDirectionX.setText(str(zoneAverageDirection[0]))
            self._ui.zoneAverageDirectionY.setText(str(zoneAverageDirection[1]))
            self._ui.zoneAverageDirectionZ.setText(str(zoneAverageDirection[2]))

    def _writeConditions(self, db, xpath):
        db.setValue(xpath + '/fanCurveName', str(self._fanCurveName), self.tr("Fan Curve Name"))
