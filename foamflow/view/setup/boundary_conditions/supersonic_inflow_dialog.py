#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import (QVBoxLayout, QHBoxLayout, QFormLayout, QWidget,
                               QLineEdit, QDialogButtonBox)

from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb import coredb
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.view.widgets.resizable_dialog import ResizableDialog


class SupersonicInflowDialog(ResizableDialog):
    """Supersonic inflow BC (OpenFOAM supersonicFreestream/supersonic inflow):
    a fixed supersonic inlet state — velocity vector + static pressure + static
    temperature. Backing schema (supersonicInflowType) and the U/p/T/turbulence
    writers already exist; this is the authoring surface for density-based cases.
    """

    RELATIVE_XPATH = '/supersonicInflow'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        self.setWindowTitle(self.tr('Supersonic Inflow'))
        self.setMinimumSize(420, 240)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._vx, self._vy, self._vz = QLineEdit(), QLineEdit(), QLineEdit()
        vrow = QWidget()
        h = QHBoxLayout(vrow)
        h.setContentsMargins(0, 0, 0, 0)
        for w in (self._vx, self._vy, self._vz):
            h.addWidget(w)

        self._staticPressure = QLineEdit()
        self._staticPressure.setObjectName('staticPressure')
        self._staticTemperature = QLineEdit()
        self._staticTemperature.setObjectName('staticTemperature')
        self._staticPressure.setToolTip(self.tr('Free-stream static pressure (Pa).'))
        self._staticTemperature.setToolTip(self.tr('Free-stream static temperature (K).'))

        form.addRow(self.tr('Velocity (x y z) [m/s]'), vrow)
        form.addRow(self.tr('Static Pressure [Pa]'), self._staticPressure)
        form.addRow(self.tr('Static Temperature [K]'), self._staticTemperature)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load()

    def _load(self):
        db = coredb.CoreDB()
        xp = self._xpath + self.RELATIVE_XPATH
        self._vx.setText(db.getValue(xp + '/velocity/x'))
        self._vy.setText(db.getValue(xp + '/velocity/y'))
        self._vz.setText(db.getValue(xp + '/velocity/z'))
        self._staticPressure.setText(db.getValue(xp + '/staticPressure'))
        self._staticTemperature.setText(db.getValue(xp + '/staticTemperature'))

    @qasync.asyncSlot()
    async def _accept(self):
        xp = self._xpath + self.RELATIVE_XPATH
        try:
            with coredb.CoreDB() as db:
                db.setValue(xp + '/velocity/x', self._vx.text(), self.tr('X-Velocity'))
                db.setValue(xp + '/velocity/y', self._vy.text(), self.tr('Y-Velocity'))
                db.setValue(xp + '/velocity/z', self._vz.text(), self.tr('Z-Velocity'))
                db.setValue(xp + '/staticPressure', self._staticPressure.text(), self.tr('Static Pressure'))
                db.setValue(xp + '/staticTemperature', self._staticTemperature.text(), self.tr('Static Temperature'))
            self.accept()
        except ValueException as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))
