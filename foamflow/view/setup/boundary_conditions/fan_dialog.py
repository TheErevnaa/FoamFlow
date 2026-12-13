#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from uuid import UUID

from PySide6.QtCore import Qt

from foamflow.commands.boundary import _bsteps, fan as _fan
from foamflow_core.natural_name_uuid import uuidToNnstr
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.base import TrackedData
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.services.region.region_service import RegionService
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
        _form = QFormLayout(); self._ui.dialogConetns.layout().addLayout(_form)
        _form.addRow(self.tr('Jump Specification'), self._jumpSpecification)
        _form.addRow(self._pressureJumpLabel, self._pressureJump)
        # Into the dialog body. The .ui names it `dialogConetns` (sic); this
        # asked for `dialogContents`, so the hasattr fallback always ran and
        # the form was appended to the top-level layout below the button box
        # (FF-P006).
        # '_form' joined its layout above, while still empty (layout_items.py)
        self._jumpSpecification.currentIndexChanged.connect(self._updateJumpInputs)

        self._connectSignalsSlots()
        self._load()

    def _updateJumpInputs(self):
        constant = self._jumpSpecification.currentData() == 'constantJump'
        self._pressureJump.setVisible(constant)
        self._pressureJumpLabel.setVisible(constant)
        if hasattr(self._ui, 'editFanCurve'):
            self._ui.editFanCurve.setVisible(not constant)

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
        # the fan's values through the family's rules (boundary.fields, table fan): its two refusals,
        # then the pair, both sides and the curve in one transaction (D-S2-7: closes after a refusal)
        curve = self._fanCurve.data() if self._fanCurve.isModified() else None
        spec = self._jumpSpecification.currentData() or 'fanCurve'
        refused = _fan.check({'coupled_boundary': self._coupledBoundary, 'jump_specification': spec,
                              'fan_curve': curve, 'fan_curve_name': str(self._fanCurveName)})
        if refused:
            texts = {'Select Coupled Boundary': self.tr('Select Coupled Boundary'),
                     'Edit Fan Curve': self.tr('Edit Fan Curve')}
            await AsyncMessageBox().information(self, self.tr('Input Error'), texts.get(refused[2], refused[2]))
            return
        plan = _fan.plan(coredb.CoreDB(), self._bcid, self._coupledBoundary,
                         self._ui.reverseFanDirection.isChecked(), spec, self._pressureJump.text() or '0', curve)
        try:
            _bsteps.apply_now(plan['steps'])
        except ValueException as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))
        finally:
            for bcid in plan['touched']:
                RegionService.reloadBoundary(bcid)

        super().accept()

    def _reject(self):
        # FF-0830 (owner decision 2026-12-02): Cancel, Esc and the window X always discard the edits and
        # close. A fan boundary left without a curve is refused when the case is generated, naming the
        # boundary (services/setup_api/rules.py, boundary.fanCurve); a constant jump needs no curve.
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
            try:
                zoneAverageDirection = BoundaryService.getZoneAverageDirectionForFan(self._bcid, self._coupledBoundary)
            except RuntimeError:
                from foamflow.app import app
                if app.meshModelLoaded():
                    raise
                # Measured on the mesh, and none is loaded. The direction is display-only:
                # the dialog still opens and saves, and the fields say why they are empty.
                message = self.tr('No mesh loaded. Open or load a mesh first.')
                for field in (self._ui.zoneAverageDirectionX, self._ui.zoneAverageDirectionY,
                              self._ui.zoneAverageDirectionZ):
                    field.clear()
                    field.setPlaceholderText(message)
                    field.setToolTip(message)
                return
            self._ui.zoneAverageDirectionX.setText(str(zoneAverageDirection[0]))
            self._ui.zoneAverageDirectionY.setText(str(zoneAverageDirection[1]))
            self._ui.zoneAverageDirectionZ.setText(str(zoneAverageDirection[2]))


# FF-0459 / FF-0333 / FF-0331: OK through boundary.fields.set (table fan), the
# operation an API client calls. The dialog's two refusals keep their own texts;
# then one call. Any refusal of the operation (a pressure jump the store refuses,
# schema_refused; the solver running, busy) is shown in the box and the dialog
# stays open. Appended at the tail (register-cited lines above stay in place).
@qasync.asyncSlot()
async def _FanDialog_accept(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    curve = self._fanCurve.data() if self._fanCurve.isModified() else None
    spec = self._jumpSpecification.currentData() or 'fanCurve'
    refused = _fan.check({'coupled_boundary': self._coupledBoundary, 'jump_specification': spec,
                          'fan_curve': curve, 'fan_curve_name': str(self._fanCurveName)})
    if refused:
        texts = {'Select Coupled Boundary': self.tr('Select Coupled Boundary'),
                 'Edit Fan Curve': self.tr('Edit Fan Curve')}
        await AsyncMessageBox().information(self, self.tr('Input Error'), texts.get(refused[2], refused[2]))
        return
    reverse = self._ui.reverseFanDirection.isChecked()
    jump = self._pressureJump.text() or '0'
    touched = _fan.plan(coredb.CoreDB(), self._bcid, self._coupledBoundary, reverse, spec, jump, curve)['touched']
    values = {'coupled_boundary': int(self._coupledBoundary), 'reverse_direction': reverse,
              'jump_specification': spec, 'pressure_jump': jump,
              'fan_curve': None if curve is None else [list(r) for r in curve]}
    try:
        session().call('boundary.fields.set', {'bcid': int(self._bcid), 'values': values}, raw=True)
    except CommandError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), window_save.refusal_text(e))
        return
    finally:
        for bcid in touched:
            RegionService.reloadBoundary(bcid)
    super(FanDialog, self).accept()


FanDialog._accept = FanDialog._FanDialog_accept = _FanDialog_accept


# ---------------------------------------------------------------------------------------------- W3B
# HO3 wave 3 lane W3B (plan G5 jump surfaces): the fan surface's normal measured by FoamMesh, shown
# for orientation. Nothing is filled from it: the direction's sign stays the person's choice.
def _w3bAddFanNormal(self):
    from PySide6.QtWidgets import QLabel
    from foamflow.base.boundary import handoff_jumps
    rname, name = BoundaryDB.getBoundaryRegion(self._bcid), BoundaryDB.getBoundaryName(self._bcid)
    j = handoff_jumps.jumpOf(rname, name)
    text = handoff_jumps.normalText(j)
    if text is None:
        return
    label = QLabel(self.tr('Fan surface "{0}" normal from the FoamMesh file: {1}. The direction the fan '
                           'blows (its sign) is your choice.').format(j['name'], text), self)
    label.setObjectName('fanFileNormal')
    label.setWordWrap(True)
    self._ui.verticalLayout.addWidget(label)
    self._fanFileNormal = label


def _w3bInstall():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(FanDialog, _w3bAddFanNormal, 'fan surface normal note')


_w3bInstall()


# ------------------------------------------------------- GW.6 (widget audit bc/22_fan, owner yes 2026-12-07)
# Coupled boundary, then a 'Pressure Jump' group: Jump specification first, then the fan-curve row
# ('Fan curve (P-Q)' + status + secondary Show/Edit) or the constant 'Pressure jump (Pa)' in its place,
# 'Reverse fan direction' with the FoamMesh fan-normal note directly under it; then the zone-average
# direction on one X Y Z row. OK is the primary button, not Select. Only moves: every control, its
# objectName and the save path (_accept reads the same controls) stay.
def _gw6FanLayout(self):
    from PySide6.QtWidgets import QGroupBox, QVBoxLayout, QFormLayout, QWidget, QHBoxLayout
    from . import bc_layout
    ui = self._ui
    # the jump form (built in __init__, appended at the end of the body)
    old = None
    from foamflow.view.widgets.layout_items import childLayouts  # no bare itemAt: its wrapper dangles
    for sub in childLayouts(ui.verticalLayout):                   # once removeWidget frees the item
        if isinstance(sub, QFormLayout) and sub.indexOf(self._jumpSpecification) >= 0:
            old = sub
            break
    group = QGroupBox(self.tr('Pressure Jump'), ui.widget)
    group.setObjectName('pressureJumpGroup')
    box = QVBoxLayout(group)
    form = QFormLayout()
    box.addLayout(form)
    if old is not None:
        while old.rowCount():
            taken = old.takeRow(0)
            lab = taken.labelItem.widget() if taken.labelItem is not None else None
            fld = taken.fieldItem.widget() if taken.fieldItem is not None else None
            if fld is self._jumpSpecification:
                if lab is not None:
                    lab.hide()
                    lab.deleteLater()
                form.addRow(self.tr('Jump specification'), fld)
            elif fld is self._pressureJump:
                self._pressureJumpLabel.setText(self.tr('Pressure jump (Pa)'))
                form.addRow(self._pressureJumpLabel, fld)
        ui.verticalLayout.removeItem(old)
    # the curve row, directly under the specification
    curveRow = QWidget(group)
    curveRow.setObjectName('fanCurveRow')
    h = QHBoxLayout(curveRow)
    h.setContentsMargins(0, 0, 0, 0)
    ui.horizontalLayout_2.removeWidget(ui.label)
    ui.horizontalLayout_2.removeWidget(ui.editFanCurve)
    h.addWidget(ui.editFanCurve)
    ui.verticalLayout_3.removeItem(ui.horizontalLayout_2)
    form.insertRow(1, ui.label, curveRow)
    bc_layout.fanCurveRow(self, ui.label, ui.editFanCurve, h)
    self._fanCurveRow = curveRow
    self._jumpForm = form
    ui.verticalLayout_3.removeWidget(ui.reverseFanDirection)
    ui.reverseFanDirection.setText(self.tr('Reverse fan direction'))
    ui.label_2.setText(self.tr('Coupled boundary'))
    box.addWidget(ui.reverseFanDirection)
    note = getattr(self, '_fanFileNormal', None)
    if note is not None:
        ui.verticalLayout.removeWidget(note)
        box.addWidget(note)
    ui.verticalLayout_3.insertWidget(1, group)
    # zone-average direction: one X Y Z row
    for lab in (ui.label_3, ui.label_4, ui.label_5):
        lab.hide()
    for e in (ui.zoneAverageDirectionX, ui.zoneAverageDirectionY, ui.zoneAverageDirectionZ):
        ui.formLayout.removeWidget(e)
    row = bc_layout.xyzRow(ui.zoneAverageDirectionX, ui.zoneAverageDirectionY, ui.zoneAverageDirectionZ,
                           parent=ui.groupBox)
    ui.formLayout.addRow(self.tr('Direction (x y z)'), row)
    ui.groupBox.setTitle(self.tr('Zone Average Direction'))
    bc_layout.okIsDefault(ui.ok, ui.cancel, ui.coupledBoundarySelect, ui.editFanCurve)
    self._updateJumpInputs()


def _FanDialog_updateJumpInputs_gw6(self):
    constant = self._jumpSpecification.currentData() == 'constantJump'
    self._pressureJump.setVisible(constant)
    self._pressureJumpLabel.setVisible(constant)
    self._ui.editFanCurve.setVisible(not constant)
    row = getattr(self, '_fanCurveRow', None)
    if row is not None:
        self._jumpForm.setRowVisible(row, not constant)


FanDialog._updateJumpInputs = _FanDialog_updateJumpInputs_gw6


def _gw6Install():
    from . import bc_layout
    bc_layout.afterInit(FanDialog, _gw6FanLayout)


_gw6Install()
