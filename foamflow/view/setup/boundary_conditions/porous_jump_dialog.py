#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from foamflow.commands.boundary import _bsteps, fields as _fields
from widgets.async_message_box import AsyncMessageBox
from widgets.selector_dialog import SelectorDialog

from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from .porous_jump_dialog_ui import Ui_PorousJumpDialog
from .coupled_boundary_condition_dialog import CoupledBoundaryConditionDialog


class PorousJumpDialog(CoupledBoundaryConditionDialog):
    BOUNDARY_TYPE = BoundaryType.POROUS_JUMP
    RELATIVE_XPATH = '/porousJump'

    def __init__(self, parent, bcid):
        super().__init__(parent, bcid)
        self._ui = Ui_PorousJumpDialog()
        self._ui.setupUi(self)

        self._xpath = BoundaryDB.getXPath(bcid)
        self._coupledBoundary = None
        self._dialog = None

        self._connectSignalsSlots()
        self._load()

    @qasync.asyncSlot()
    async def accept(self):
        if not self._coupledBoundary:
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Coupled Boundary'))
            return

        try:
            db = coredb.CoreDB()
            # the pair, then the values on the boundary and on the partner (boundary.coupled rules)
            plan = _fields.plan(db, self._bcid, self._values(), self._labels())
            _bsteps.apply_now(plan['steps'])  # one transaction
            coupleTypeChanged = plan['partner_type_changed']

            super().accept()
        except ValueException as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))
            return
        except DocumentInvalid as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))
            return
        if coupleTypeChanged:
            self.boundaryTypeChanged.emit(int(self._coupledBoundary))

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectCoupledBoundary)

    def _load(self):
        db = coredb.CoreDB()
        path = self._xpath + self.RELATIVE_XPATH

        self._ui.darcyCoefficient.setText(db.getValue(path + '/darcyCoefficient'))
        self._ui.inertialCoefficient.setText(db.getValue(path + '/inertialCoefficient'))
        self._ui.porousMedieThickness.setText(db.getValue(path + '/porousMediaThickness'))
        self._setCoupledBoundary(db.getValue(self._xpath + '/coupledBoundary'))

    def _selectCoupledBoundary(self):
        if not self._dialog:
            self._dialog = SelectorDialog(self, self.tr("Select Boundary"), self.tr("Select Boundary"),
                                          BoundaryDB.getBoundarySelectorItemsForCoupling(self._bcid))
            self._dialog.accepted.connect(self._coupledBoundaryAccepted)

        self._dialog.open()

    def _coupledBoundaryAccepted(self):
        self._setCoupledBoundary(str(self._dialog.selectedItem()))

    def _setCoupledBoundary(self, bcid):
        if bcid != '0':
            self._coupledBoundary = str(bcid)
            self._ui.coupledBoundary.setText(BoundaryDB.getBoundaryName(bcid))
        else:
            self._coupledBoundary = 0
            self._ui.coupledBoundary.setText('')

    def _values(self):
        return {'coupled_boundary': self._coupledBoundary, 'darcy': self._ui.darcyCoefficient.text(),
                'inertial': self._ui.inertialCoefficient.text(), 'thickness': self._ui.porousMedieThickness.text()}

    def _labels(self):
        return {'darcy': self.tr('Darcy Coefficient'), 'inertial': self.tr('Inertial Coefficient'),
                'thickness': self.tr('Porous Media Thickness')}


# One code path: OK goes through boundary.fields.set (table porousJump, the
# operation an API client calls), not the rules directly. The partner check
# keeps its own text; a refusal of the operation is shown in the box and the
# dialog stays open. Appended at the tail (cited lines above stay in place).
@qasync.asyncSlot()
async def _PorousJumpDialog_accept(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    if not self._coupledBoundary:
        await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Coupled Boundary'))
        return
    values = {**self._values(), 'coupled_boundary': int(self._coupledBoundary)}
    try:
        result = session().call('boundary.fields.set', {'bcid': int(self._bcid), 'values': values}, raw=True)
    except CommandError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), window_save.refusal_text(e))
        return
    super(PorousJumpDialog, self).accept()
    if (result or {}).get('partner_type_changed'):
        self.boundaryTypeChanged.emit(int(self._coupledBoundary))


PorousJumpDialog.accept = PorousJumpDialog._PorousJumpDialog_accept = _PorousJumpDialog_accept


# ---------------------------------------------------------------------------------------------- W3B
# HO3 wave 3 lane W3B (plan G5 jump surfaces): the reset arrow beside the porous medium thickness
# (v13 porousBafflePressure ``length``) when the .foammesh file gave it and the field now holds
# something else. Clicking writes the file's value into the field; OK stores it through
# ``boundary.fields.set`` as any other edit.
def _w3bShowThicknessArrow(self):
    arrow = getattr(self, '_thicknessResetArrow', None)
    if arrow is None:
        return
    value = self._thicknessFileValue
    arrow.setChanged(value is not None and self._ui.porousMedieThickness.text() != value, value)


def _w3bAddThicknessArrow(self):
    from foamflow.base.boundary import handoff_jumps
    from foamflow.view.widgets.datum_picker import holdBeside
    from foamflow.view.widgets.reset_arrow import ResetArrowButton
    rname, name = BoundaryDB.getBoundaryRegion(self._bcid), BoundaryDB.getBoundaryName(self._bcid)
    self._thicknessFileValue = handoff_jumps.fileLength(rname, name)
    if self._thicknessFileValue is None:
        return
    arrow = ResetArrowButton(self, 'thicknessResetArrow')
    if not holdBeside(self._ui.formLayout, self._ui.porousMedieThickness, arrow):
        arrow.deleteLater()
        return
    self._thicknessResetArrow = arrow
    arrow.clicked.connect(lambda: self._ui.porousMedieThickness.setText(self._thicknessFileValue))
    self._ui.porousMedieThickness.textChanged.connect(lambda _t: _w3bShowThicknessArrow(self))
    _w3bShowThicknessArrow(self)


def _w3bInstall():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(PorousJumpDialog, _w3bAddThicknessArrow, 'porous-jump thickness reset arrow')


_w3bInstall()


# ------------------------------------------------------- GW.6 (widget audit bc/21_porousJump, owner yes 2026-12-07)
# Coupled boundary first (as in every coupled-patch dialog), then a 'Porous Media' group with the Darcy
# coefficient, the inertial coefficient and the thickness, units after the fields. DF-16: the three start
# empty (v13 porousBafflePressureFvPatchField.C:56, 62, 68 read D, I and length with no default); the
# tutorial values are placeholders only.
POROUS_PLACEHOLDERS = {'darcyCoefficient': 'e.g. 10', 'inertialCoefficient': 'e.g. 5',
                       'porousMedieThickness': 'e.g. 0.15'}
POROUS_PLACEHOLDER_TIP = 'Placeholder values from the v13 tutorial incompressibleVoF/damBreakPorousBaffle.'


def _gw6PorousJumpLayout(self):
    from PySide6.QtWidgets import QGroupBox, QFormLayout
    from . import bc_layout
    ui = self._ui
    form = ui.formLayout
    group = QGroupBox(self.tr('Porous Media'), ui.dialogContents)
    group.setObjectName('porousMediaGroup')
    gform = QFormLayout(group)
    rows = ((ui.darcyCoefficient, ui.label, 'Darcy coefficient', '1/m²'),
            (ui.inertialCoefficient, ui.label_2, 'Inertial coefficient', '1/m'),
            (ui.porousMedieThickness, ui.label_3, 'Thickness', 'm'))
    for edit, label, name, unit in rows:
        row, _role = form.getWidgetPosition(label)
        taken = form.takeRow(row)
        field = taken.fieldItem.widget()          # the edit, or the holder with the FoamMesh reset arrow
        label.setText(self.tr(name))
        gform.addRow(label, bc_layout.unitRow(field, unit, group))
        edit.setPlaceholderText(self.tr(POROUS_PLACEHOLDERS[edit.objectName()]))
        edit.setToolTip(self.tr(POROUS_PLACEHOLDER_TIP))
    ui.label_4.setText(self.tr('Coupled boundary'))
    form.addRow(group)
    ui.select.setAutoDefault(False)


def _gw6Install():
    from . import bc_layout
    bc_layout.afterInit(PorousJumpDialog, _gw6PorousJumpLayout)


_gw6Install()
