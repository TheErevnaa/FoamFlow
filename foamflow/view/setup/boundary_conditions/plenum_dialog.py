#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""FA-RF2-7: the Plenum Chamber boundary (OpenFOAM 13 plenumPressure on p,
pressureInletVelocity on U, fixedValue on T; tutorial fluid/helmholtzResonance).

The plenum block (plenumType in foamflow.cfg.xsd) and the p / U / T writers
already existed; this is the authoring surface. Built like the supersonic
inflow dialog: one form per group, values stored verbatim so an OpenFOAM unit
tag ("0.1 [g/s]", "100 [%]", "1 [bar]") reaches the file as written.

Keys (src/finiteVolume/fields/fvPatchFields/derived/plenumPressure/
plenumPressureFvPatchScalarField.C:42-67): gamma, R, supplyMassFlowRate,
supplyTotalTemperature, plenumVolume, plenumDensity, plenumTemperature,
inletAreaRatio, inletDischargeCoefficient (all required), timeScale (default 0).
"""

import qasync
from PySide6.QtWidgets import (QVBoxLayout, QFormLayout, QGroupBox, QLineEdit,
                               QDialogButtonBox)

from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb import coredb
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.commands.boundary import _bsteps, outlets as _outlets
from foamflow.view.widgets.resizable_dialog import ResizableDialog


class PlenumDialog(ResizableDialog):
    RELATIVE_XPATH = '/plenum'

    # (leaf, label, tooltip) per group; the order is the order of the form.
    _GROUPS = (
        ('Supply', (
            ('supplyMassFlowRate', 'Mass Flow Rate [kg/s]',
             'Mass flow rate supplied to the plenum (supplyMassFlowRate). '
             'A unit tag such as [g/s] may follow the number.'),
            ('supplyTotalTemperature', 'Total Temperature [K]',
             'Total temperature of the gas supplied to the plenum (supplyTotalTemperature).'),
        )),
        ('Plenum Chamber', (
            ('plenumVolume', 'Volume [m³]',
             'Volume of the plenum (plenumVolume). A unit tag such as [l] may follow.'),
            ('plenumDensity', 'Initial Density [kg/m³]',
             'Initial density of the gas in the plenum (plenumDensity).'),
            ('plenumTemperature', 'Initial Temperature [K]',
             'Initial temperature of the gas in the plenum (plenumTemperature).'),
            ('timeScale', 'Relaxation Time Scale [s]',
             'Time scale of the pressure relaxation (timeScale); 0 applies no relaxation.'),
        )),
        ('Inlet Expansion', (
            ('inletAreaRatio', 'Area Ratio [-]',
             'Open fraction of the inlet (inletAreaRatio). A unit tag [%] may follow.'),
            ('inletDischargeCoefficient', 'Discharge Coefficient [-]',
             'Deviation from an ideal expansion (inletDischargeCoefficient). A unit tag [%] may follow.'),
        )),
        ('Gas', (
            ('gamma', 'Ratio of Specific Heats [-]', 'Ratio of specific heats of the gas (gamma).'),
            ('R', 'Specific Gas Constant [J/(kg·K)]', 'Specific gas constant of the gas (R).'),
        )),
        ('Patch', (
            ('value', 'Initial Pressure [Pa]',
             'Initial pressure on the patch (value). A unit tag such as [bar] may follow.'),
            ('temperature', 'Temperature [K]',
             'Temperature of the gas entering through the patch (T fixedValue).'),
        )),
    )

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        self.setWindowTitle(self.tr('Plenum Chamber'))
        self.setMinimumSize(440, 420)

        layout = QVBoxLayout(self)
        self._edits = {}
        self._labels = {}
        for title, rows in self._GROUPS:
            group = QGroupBox(self.tr(title), self)
            form = QFormLayout(group)
            for leaf, label, tip in rows:
                edit = QLineEdit(self)
                edit.setObjectName(leaf)
                edit.setToolTip(self.tr(tip))
                form.addRow(self.tr(label), edit)
                self._edits[leaf] = edit
                self._labels[leaf] = self.tr(label)
            layout.addWidget(group)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load()

    def _load(self):
        xp = self._xpath + self.RELATIVE_XPATH
        # minOccurs=0 block: seeded from the schema defaults before reading (outlets.SEEDS).
        _bsteps.apply_now(_outlets.seed_steps(coredb.CoreDB(), self._xpath, 'plenum'))
        db = coredb.CoreDB()
        for leaf, edit in self._edits.items():
            edit.setText(db.getValue(xp + '/' + leaf))

    def _invalidLeaf(self):
        refused = _outlets.plenum_refusal({leaf: edit.text() for leaf, edit in self._edits.items()})
        return refused[0] if refused else None

    @qasync.asyncSlot()
    async def _accept(self):
        bad = self._invalidLeaf()
        if bad is not None:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'),
                self.tr('{0}: enter a number, optionally followed by a unit such as [g/s].')
                .format(self._labels[bad]))
            return
        try:
            _bsteps.apply_now(_outlets.plenum_steps(
                self._xpath, {leaf: edit.text() for leaf, edit in self._edits.items()}, self._labels))
            self.accept()
        except (ValueException, DocumentInvalid) as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# One code path: the form is read by boundary.fields.get (no store write on open: an absent block,
# minOccurs=0, shows the plenum table's defaults and is seeded by the save) and the OK button calls
# boundary.fields.set, the operation an API client calls, with its checks (the v13 value rule:
# outlets.plenum_v13_refusal) and its warnings.
_PLENUM_FIELDS = {leaf: _outlets.snake(leaf) for leaf, _label in _outlets.PLENUM_LEAVES}


def _PlenumDialog_load(self):
    from foamflow.commands.session import session
    got = session().call('boundary.fields.get', {'bcid': int(self._bcid)}, raw=True)['values']
    for leaf, edit in self._edits.items():
        value = got.get(_PLENUM_FIELDS[leaf])
        edit.setText('' if value is None else str(value))


@qasync.asyncSlot()
async def _PlenumDialog_accept(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    from . import one_operation as _one
    values = {_PLENUM_FIELDS[leaf]: edit.text() for leaf, edit in self._edits.items()}
    try:
        result = session().call('boundary.fields.set', {'bcid': int(self._bcid), 'values': values}, raw=True)
    except CommandError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(window_save.refusal_text(e)))
        return
    warned = _one.warnings_text(result)
    if warned:
        await AsyncMessageBox().information(self, self.tr('Warning'), warned)
    self.accept()


PlenumDialog._load = _PlenumDialog_load
PlenumDialog._accept = PlenumDialog._PlenumDialog_accept = _PlenumDialog_accept


# ------------------------------------------------------- GW.6 (widget audit bc/11_plenum, owner yes 2026-12-07)
# The same five physics-ordered groups with one label width (a straight field column), 'Patch' retitled
# 'Patch Values', units after the fields, and a muted hint under Patch Values that a unit tag may follow a
# number (before only in the tooltips while 'Initial pressure' shows '1 [bar]'). The entries still open
# blank and are refused while blank (DF-13: v13 reads all but timeScale with no default, C:42-64).
UNIT_TAG_HINT = 'A unit tag may follow a number, e.g. 0.1 [g/s] or 1 [bar].'


def _gw6PlenumLayout(self):
    import re
    from PySide6.QtWidgets import QGroupBox, QFormLayout, QLabel
    from . import bc_layout
    labels = []
    for group in self.findChildren(QGroupBox):
        form = group.layout()
        if not isinstance(form, QFormLayout):
            continue
        if group.title() == self.tr('Patch'):
            group.setTitle(self.tr('Patch Values'))
            group.setObjectName('patchValuesGroup')
        for row in range(form.rowCount()):
            fieldItem = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
            labelItem = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if fieldItem is None or labelItem is None or not isinstance(labelItem.widget(), QLabel):
                continue
            edit, label = fieldItem.widget(), labelItem.widget()
            m = re.match(r'^(.*?)\s*\[(.+)\]$', label.text())
            if not m:
                continue
            name, unit = m.group(1), m.group(2)
            label.setText(name[:1] + name[1:].lower())
            form.removeWidget(edit)
            form.setWidget(row, QFormLayout.ItemRole.FieldRole, bc_layout.unitRow(edit, unit, group))
            labels.append(label)
        if group.objectName() == 'patchValuesGroup':
            form.addRow(bc_layout.mutedHint(self.tr(UNIT_TAG_HINT), group, 'unitTagHint'))
    width = max((lab.sizeHint().width() for lab in labels), default=0)
    for lab in labels:
        lab.setMinimumWidth(width)
    units = [u for u in self.findChildren(QLabel) if u.objectName().endswith('_unit')]
    uwidth = max((u.sizeHint().width() for u in units), default=0)
    for u in units:
        u.setMinimumWidth(uwidth)


def _gw6Install():
    from . import bc_layout
    bc_layout.afterInit(PlenumDialog, _gw6PlenumLayout)


_gw6Install()
