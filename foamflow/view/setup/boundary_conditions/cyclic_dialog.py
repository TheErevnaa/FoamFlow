#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from widgets.async_message_box import AsyncMessageBox
from widgets.selector_dialog import SelectorDialog

from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from foamflow.coredb.models_db import ModelsDB
from foamflow.commands.boundary import cyclic
from foamflow.commands.boundary import _bsteps
from .cyclic_dialog_ui import Ui_CyclicDialog
from .coupled_boundary_condition_dialog import CoupledBoundaryConditionDialog


class CyclicDialog(CoupledBoundaryConditionDialog):
    BOUNDARY_TYPE = BoundaryType.CYCLIC
    RELATIVE_XPATH = '/cyclic'

    def __init__(self, parent, bcid):
        super().__init__(parent, bcid)
        self._ui = Ui_CyclicDialog()
        self._ui.setupUi(self)

        self._xpath = BoundaryDB.getXPath(bcid)
        self._coupledBoundary = None
        self._dialog = None

        self._buildPrghCyclicWidgets()

        self._connectSignalsSlots()
        self._load()

    def _buildPrghCyclicWidgets(self):
        # Buoyant/VoF cyclic hydrostatic pressure (prghCyclicPressure, e.g.
        # trayedPipe). Only meaningful when the case solves p_rgh, so gate on a
        # multiphase or plain-p buoyancy model. Built programmatically to avoid
        # regenerating the .ui.
        from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit
        self._prghCyclicGroup = QGroupBox(self.tr('Hydrostatic Cyclic Pressure (prghCyclicPressure)'))
        self._prghCyclicGroup.setCheckable(True)
        self._prghCyclicGroup.setChecked(False)
        form = QFormLayout(self._prghCyclicGroup)
        self._rhoInf = QLineEdit()
        self._rhoInf.setObjectName('rhoInf')
        self._rhoInf.setPlaceholderText(self.tr('required — reference density (kg/m3)'))
        form.addRow(self.tr('rhoInf (kg/m3)'), self._rhoInf)

        try:
            visible = ModelsDB.anyMultiphaseRegion() or ModelsDB.isBuoyancyForceOn()
        except Exception:
            visible = True
        self._prghCyclicGroup.setVisible(visible)

        layout = self.layout()
        if layout is not None:
            layout.addWidget(self._prghCyclicGroup)

    @qasync.asyncSlot()
    async def accept(self):
        # FA-A73-9: prghCyclicPressure reads rhoInf with no default
        # (prghCyclicPressureFvPatchScalarField.C:48-53); the rule is cyclic.check.
        checked = self._prghCyclicGroup.isChecked() and self._prghCyclicGroup.isVisible()
        refusal = cyclic.check(self._coupledBoundary, checked, self._rhoInf.text(), True)
        if refusal:
            text = (self.tr('Select Coupled Boundary') if refusal[0] == 'coupled_boundary'
                    else self.tr('Enter rhoInf, a positive reference density (kg/m3).'))
            await AsyncMessageBox().information(self, self.tr('Input Error'), text)
            return

        try:
            plan = cyclic.plan(coredb.CoreDB(), self._bcid, self._coupledBoundary, self.BOUNDARY_TYPE.value,
                               checked, self._rhoInf.text())
            _bsteps.apply_now(plan['steps'])
            if plan['partner_type_changed']:
                self.boundaryTypeChanged.emit(int(self._coupledBoundary))

            super().accept()
        except (ValueException, DocumentInvalid) as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectCoupledBoundary)

    def _load(self):
        db = coredb.CoreDB()
        self._setCoupledBoundary(db.getValue(self._xpath + '/coupledBoundary'))

        if db.exists(self._xpath + '/cyclic/prghCyclicPressure'):
            self._prghCyclicGroup.setChecked(db.getBool(self._xpath + '/cyclic/prghCyclicPressure'))
        if db.exists(self._xpath + '/cyclic/rhoInf'):
            self._rhoInf.setText(db.getValue(self._xpath + '/cyclic/rhoInf'))

    def _selectCoupledBoundary(self):
        if not self._dialog:
            self._dialog = SelectorDialog(self, self.tr("Select Boundary"), self.tr("Select Boundary"),
                                          BoundaryDB.getBoundarySelectorItemsForCoupling(self._bcid))
            self._dialog.accepted.connect(self._coupledBoundaryAccepted)

        self._dialog.open()

    def _coupledBoundaryAccepted(self):
        self._setCoupledBoundary(self._dialog.selectedItem())

    def _setCoupledBoundary(self, bcid):
        if bcid != '0':
            self._coupledBoundary = str(bcid)
            self._ui.coupledBoundary.setText(BoundaryDB.getBoundaryName(bcid))
        else:
            self._coupledBoundary = 0
            self._ui.coupledBoundary.setText('')


# One code path: the OK button calls the operation an API client calls, after
# the dialog's own check and texts (as before). rhoInf is sent only with the
# hydrostatic group checked: unchecked, the rule writes none (cyclic.plan).
@qasync.asyncSlot()
async def _CyclicDialog_accept(self):
    from . import one_path
    checked = self._prghCyclicGroup.isChecked() and self._prghCyclicGroup.isVisible()
    refusal = cyclic.check(self._coupledBoundary, checked, self._rhoInf.text(), True)
    if refusal:
        text = (self.tr('Select Coupled Boundary') if refusal[0] == 'coupled_boundary'
                else self.tr('Enter rhoInf, a positive reference density (kg/m3).'))
        await AsyncMessageBox().information(self, self.tr('Input Error'), text)
        return

    try:
        result = one_path.call('boundary.cyclic.set', {'bcid': int(self._bcid),
                                                       'coupled_boundary': int(self._coupledBoundary),
                                                       'prgh_cyclic_pressure': bool(checked),
                                                       'rho_inf': self._rhoInf.text() if checked else None})
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        return
    if (result or {}).get('partner_type_changed'):
        self.boundaryTypeChanged.emit(int(self._coupledBoundary))
    super(CyclicDialog, self).accept()


CyclicDialog.accept = _CyclicDialog_accept


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# One code path: the OK calls boundary.cyclic.set (the pair, prghCyclicPressure and rhoInf), the
# operation an API client calls; its refusal is the text the box shows (rhoInf blank: v13 requires
# it, prghCyclicPressureFvPatchScalarField.C:52) and its warnings show after the OK (rhoInf at or
# below 0, which v13 runs with). The former body stays for a store the operation does not take (no
# project open, or the boundary not yet of a cyclic type).
_acceptByStepsLocal = CyclicDialog.accept


@qasync.asyncSlot()
async def _acceptByOperation(self):
    import inspect
    from . import one_operation as _one, one_path
    stored = coredb.CoreDB().getValue(self._xpath + '/physicalType') if _one.routable() else None
    if stored not in cyclic.TYPES:
        return await inspect.unwrap(_acceptByStepsLocal)(self)
    checked = self._prghCyclicGroup.isChecked() and self._prghCyclicGroup.isVisible()
    couple = int(self._coupledBoundary) if self._coupledBoundary and str(self._coupledBoundary) != '0' else None
    params = {'bcid': int(self._bcid), 'coupled_boundary': couple, 'prgh_cyclic_pressure': checked}
    if checked:
        params['rho_inf'] = self._rhoInf.text()
    try:
        result = one_path.call('boundary.cyclic.set', params)
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return
    if (result or {}).get('partner_type_changed'):
        self.boundaryTypeChanged.emit(int(self._coupledBoundary))
    super(CyclicDialog, self).accept()
    await _one.show_warnings(self)


CyclicDialog.accept = CyclicDialog._acceptByOperation = _acceptByOperation
