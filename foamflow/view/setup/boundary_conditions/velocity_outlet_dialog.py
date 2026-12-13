#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import (QVBoxLayout, QHBoxLayout, QFormLayout, QWidget,
                               QLineEdit, QDialogButtonBox)

from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb import coredb
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.commands.boundary import _bsteps, fields as _fields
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
        values = {'velocity_x': self._vx.text(), 'velocity_y': self._vy.text(), 'velocity_z': self._vz.text()}
        labels = {'velocity_x': self.tr('X-Velocity'), 'velocity_y': self.tr('Y-Velocity'),
                  'velocity_z': self.tr('Z-Velocity')}
        try:
            _bsteps.apply_now(_fields.plan(coredb.CoreDB(), self._bcid, values, labels)['steps'])
            self.accept()
        except (ValueException, DocumentInvalid) as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))


# One code path: the OK button calls the operation an API client calls.
@qasync.asyncSlot()
async def _VelocityOutletDialog_accept(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    values = {'velocity_x': self._vx.text(), 'velocity_y': self._vy.text(), 'velocity_z': self._vz.text()}
    try:
        session().call('boundary.fields.set', {'bcid': int(self._bcid), 'values': values}, raw=True)
    except CommandError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), window_save.refusal_text(e))
        return
    self.accept()


VelocityOutletDialog._accept = VelocityOutletDialog._VelocityOutletDialog_accept = _VelocityOutletDialog_accept


# FF-0299: the velocityOutlet block is optional (minOccurs=0); without it the dialog
# opens with the template's values (boundary.fields.set seeds the block on OK).
def _VelocityOutletDialog_load(self):
    from foamflow.commands.boundary import outlets as _outlets
    db = coredb.CoreDB()
    xp = self._xpath + self.RELATIVE_XPATH
    for a, edit in zip('xyz', (self._vx, self._vy, self._vz)):
        leaf = f'{xp}/velocity/{a}'
        edit.setText(db.getValue(leaf) if db.exists(leaf) else _outlets._seed_default('velocityOutlet', f'velocity/{a}'))


VelocityOutletDialog._load = _VelocityOutletDialog_load
