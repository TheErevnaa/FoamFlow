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


class VelocityOutletDialog(ResizableDialog):
    """Fixed-velocity outlet: prescribes the outflow velocity (fixedValue U),
    with fixedFluxPressure on p/p_rgh and zeroGradient on turbulence/alpha. Used
    where the outlet flux is known (e.g. tank draining at a fixed rate)."""

    RELATIVE_XPATH = '/velocityOutlet'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        self.setWindowTitle(self.tr('Velocity Outlet'))
        self.setMinimumSize(420, 180)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._vx, self._vy, self._vz = QLineEdit(), QLineEdit(), QLineEdit()
        vrow = QWidget()
        h = QHBoxLayout(vrow)
        h.setContentsMargins(0, 0, 0, 0)
        for w in (self._vx, self._vy, self._vz):
            h.addWidget(w)
        form.addRow(self.tr('Velocity (x y z) [m/s]'), vrow)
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

    @qasync.asyncSlot()
    async def _accept(self):
        xp = self._xpath + self.RELATIVE_XPATH
        try:
            with coredb.CoreDB() as db:
                db.setValue(xp + '/velocity/x', self._vx.text(), self.tr('X-Velocity'))
                db.setValue(xp + '/velocity/y', self._vy.text(), self.tr('Y-Velocity'))
                db.setValue(xp + '/velocity/z', self._vz.text(), self.tr('Z-Velocity'))
            self.accept()
        except ValueException as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))
