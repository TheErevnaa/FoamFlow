#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import (QVBoxLayout, QHBoxLayout, QFormLayout, QWidget,
                               QLineEdit, QDialogButtonBox)

from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb import coredb
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.commands.boundary import _bsteps, fields as _fields, outlets as _outlets
from foamflow.view.widgets.resizable_dialog import ResizableDialog


class SupersonicInflowDialog(ResizableDialog):
    """Supersonic inflow BC (OpenFOAM supersonicFreestream/supersonic inflow):
    a fixed supersonic inlet state — velocity vector + static pressure + static
    temperature. Backing schema (supersonicInflowType) and the U/p/T/turbulence
    writers already exist; this is the authoring surface for density-based cases.
    """

    RELATIVE_XPATH = '/supersonicInflow'
    TITLE = 'Supersonic Inflow'
    HAS_GAMMA = False

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        self.setWindowTitle(self.tr(self.TITLE))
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
        self._gamma = None
        if self.HAS_GAMMA:
            self._gamma = QLineEdit()
            self._gamma.setObjectName('gamma')
            self._gamma.setToolTip(self.tr('Ratio of specific heats used for the free-stream characteristics.'))
            form.addRow(self.tr('Gamma'), self._gamma)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load()

    def _load(self):
        xp = self._xpath + self.RELATIVE_XPATH
        # minOccurs=0 block (a project from before the type was offered):
        # seeded from the schema defaults before reading (outlets.SEEDS).
        _bsteps.apply_now(_outlets.seed_steps(coredb.CoreDB(), self._xpath, self.RELATIVE_XPATH[1:]))
        db = coredb.CoreDB()
        
        self._vx.setText(db.getValue(xp + '/velocity/x'))
        self._vy.setText(db.getValue(xp + '/velocity/y'))
        self._vz.setText(db.getValue(xp + '/velocity/z'))
        self._staticPressure.setText(db.getValue(xp + '/staticPressure'))
        self._staticTemperature.setText(db.getValue(xp + '/staticTemperature'))
        self._loadExtra(db, xp)

    def _loadExtra(self, db, xp):
        # Hook: the freestream subclass reads gamma against its OWN root.
        pass

    def _extraValues(self):
        return {}, {}

    @qasync.asyncSlot()
    async def _accept(self):
        values = {'velocity_x': self._vx.text(), 'velocity_y': self._vy.text(), 'velocity_z': self._vz.text(),
                  'static_pressure': self._staticPressure.text(), 'static_temperature': self._staticTemperature.text()}
        labels = {'velocity_x': self.tr('X-Velocity'), 'velocity_y': self.tr('Y-Velocity'),
                  'velocity_z': self.tr('Z-Velocity'), 'static_pressure': self.tr('Static Pressure'),
                  'static_temperature': self.tr('Static Temperature')}
        extra, extraLabels = self._extraValues()
        try:
            _bsteps.apply_now(_fields.plan(coredb.CoreDB(), self._bcid, {**values, **extra},
                                           {**labels, **extraLabels})['steps'])
            self.accept()
        except (ValueException, DocumentInvalid) as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))


# One code path: the OK button calls the operation an API client calls (the
# freestream subclass adds its values through _extraValues, as before).
@qasync.asyncSlot()
async def _SupersonicInflowDialog_accept(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    values = {'velocity_x': self._vx.text(), 'velocity_y': self._vy.text(), 'velocity_z': self._vz.text(),
              'static_pressure': self._staticPressure.text(), 'static_temperature': self._staticTemperature.text()}
    extra, _extraLabels = self._extraValues()
    try:
        session().call('boundary.fields.set', {'bcid': int(self._bcid), 'values': {**values, **extra}}, raw=True)
    except CommandError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), window_save.refusal_text(e))
        return
    self.accept()


SupersonicInflowDialog._accept = SupersonicInflowDialog._SupersonicInflowDialog_accept = _SupersonicInflowDialog_accept


# One code path for the seed on open as well: an absent block (minOccurs=0) is
# seeded by boundary.fields.set's own seeding step (outlets.SEEDS), the operation
# the OK button calls; then the values are read as before.
def _SupersonicInflowDialog_load(self):
    from . import one_path
    xp = self._xpath + self.RELATIVE_XPATH
    if not coredb.CoreDB().exists(xp):
        one_path.call('boundary.fields.set', {'bcid': int(self._bcid), 'values': {}})
    db = coredb.CoreDB()
    self._vx.setText(db.getValue(xp + '/velocity/x'))
    self._vy.setText(db.getValue(xp + '/velocity/y'))
    self._vz.setText(db.getValue(xp + '/velocity/z'))
    self._staticPressure.setText(db.getValue(xp + '/staticPressure'))
    self._staticTemperature.setText(db.getValue(xp + '/staticTemperature'))
    self._loadExtra(db, xp)


SupersonicInflowDialog._load = _SupersonicInflowDialog_load

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: the free-stream entries start blank (supersonicFreestream reads UInf, pInf,
# TInf and gamma with no default), so opening the form no longer writes a seeded block (a set of
# nothing would be refused for the blank entries): the form is read by boundary.fields.get (an
# absent block shows the table's defaults) and the OK button's boundary.fields.set seeds it.
class _Values:
    """``getValue`` over boundary.fields.get's values, for the subclasses' ``_loadExtra``."""

    def __init__(self, xp, values):
        self._xp, self._values = xp, values

    def getValue(self, xpath):
        leaf = xpath[len(self._xp) + 1:]
        name = {'gamma': 'gamma'}.get(leaf, leaf)
        value = self._values.get(name)
        return '' if value is None else str(value)


def _SupersonicInflowDialog_load_v13(self):
    from foamflow.commands.session import session
    got = session().call('boundary.fields.get', {'bcid': int(self._bcid)}, raw=True)['values']

    def text(name):
        value = got.get(name)
        return '' if value is None else str(value)
    self._vx.setText(text('velocity_x'))
    self._vy.setText(text('velocity_y'))
    self._vz.setText(text('velocity_z'))
    self._staticPressure.setText(text('static_pressure'))
    self._staticTemperature.setText(text('static_temperature'))
    self._loadExtra(_Values(self._xpath + self.RELATIVE_XPATH, got), self._xpath + self.RELATIVE_XPATH)


SupersonicInflowDialog._load = _SupersonicInflowDialog_load_v13
