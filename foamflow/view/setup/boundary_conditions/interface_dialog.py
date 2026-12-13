#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.commands.boundary import _bsteps, fields as _fields
from widgets.async_message_box import AsyncMessageBox
from widgets.selector_dialog import SelectorDialog

from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
from foamflow.coredb.libdb import dbErrorToMessage, DBError, ValueException, DocumentInvalid
from foamflow.openfoam.polymesh.non_conformal_interface import MoveUpdate, optionalLeaf
from .interface_dialog_ui import Ui_InterfaceDialog
from .coupled_boundary_condition_dialog import CoupledBoundaryConditionDialog
from foamflow.core_utils import tasks


class InterfaceDialog(CoupledBoundaryConditionDialog):
    BOUNDARY_TYPE = BoundaryType.INTERFACE
    RELATIVE_XPATH = '/interface'

    def __init__(self, parent, bcid):
        super().__init__(parent, bcid)
        self._ui = Ui_InterfaceDialog()
        self._ui.setupUi(self)

        self._xpath = BoundaryDB.getXPath(bcid)
        self._region = BoundaryDB.getBoundaryRegion(bcid)
        self._coupledBoundary = None
        self._dialog = None

        self._setupModeCombo()
        self._setupNonConformal()

        self._connectSignalsSlots()
        self._load()

    @tasks.guardedAsyncSlot()
    async def accept(self):
        if not self._ui.coupledBoundary.text():
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Coupled Boundary'))
            return

        try:
            db = coredb.CoreDB()
            # the dialog's own sector-copies check, the pair, then the values on the
            # boundary and on the partner in one transaction (the boundary.coupled
            # interface rules, which the command boundary.fields.set runs too)
            coupleTypeChanged = self._apply(db, self._values())

            if coupleTypeChanged:
                self.boundaryTypeChanged.emit(int(self._coupledBoundary))

            super().accept()
        except ValueException as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))
        except DocumentInvalid as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))

    def _connectSignalsSlots(self):
        self._ui.mode.currentDataChanged.connect(self._modeChanged)
        self._ui.select.clicked.connect(self._selectCoupledBoundary)

    def _modeChanged(self, mode):
        # GG-231: any pair can be non-conformal, a Region Interface one included.
        self._updateNonConformalRows(mode)
        self._ui.rotationalPeriodic.setVisible(mode == InterfaceMode.ROTATIONAL_PERIODIC)
        self._ui.translationalPeriodic.setVisible(mode == InterfaceMode.TRANSLATIONAL_PERIODIC)
        self._dialog = None
        if (self._coupledBoundary
                and (mode == InterfaceMode.REGION_INTERFACE
                     or BoundaryDB.getBoundaryRegion(self._coupledBoundary) == self._region)):
            self._ui.coupledBoundary.setText(BoundaryDB.getBoundaryText(self._coupledBoundary))
        else:
            self._ui.coupledBoundary.setText('')

    def _pairIsNonConformal(self):
        """Move Update and Sector Copies are read only for a non-conformal pair (v13 moveUpdate
        belongs to nonConformalCyclic). A pair whose mesh cannot be read is not hidden."""
        if not self._coupledBoundary:
            return True
        try:
            from foamflow.services.workflow_api_facade import WorkflowAPIFacade
            from foamflow.openfoam.polymesh.non_conformal_interface import (
                boundaryFile, readBoundaryEntries, isNonConformal)
            caseRoot = WorkflowAPIFacade.caseRoot()
            if caseRoot is None:
                return True
            a, b = str(self._bcid), str(self._coupledBoundary)
            ra, rb = BoundaryDB.getBoundaryRegion(a), BoundaryDB.getBoundaryRegion(b)
            na, nb = BoundaryDB.getBoundaryName(a), BoundaryDB.getBoundaryName(b)
            ea = readBoundaryEntries(boundaryFile(caseRoot, ra))
            if ra == rb:
                return isNonConformal(ea, na, nb)
            eb = readBoundaryEntries(boundaryFile(caseRoot, rb))
            return (isNonConformal(ea, na, na) or isNonConformal(eb, nb, nb)
                    or int(ea[na]['nFaces']) != int(eb[nb]['nFaces']))
        except Exception:
            return True

    def _updateNonConformalRows(self, mode=None):
        mode = mode if mode is not None else self._ui.mode.currentData()
        nonConformal = mode is not None and self._pairIsNonConformal()
        for w in (self._ui.moveUpdateLabel, self._ui.moveUpdate):
            w.setVisible(nonConformal)
        for w in (self._ui.rotationalCopiesLabel, self._ui.rotationalCopies):
            w.setVisible(nonConformal and mode == InterfaceMode.ROTATIONAL_PERIODIC)

    def _load(self):
        db = coredb.CoreDB()
        path = self._xpath + self.RELATIVE_XPATH
        self._ui.mode.setCurrentData(InterfaceMode(db.getValue(path + '/mode')))
        self._setCoupledBoundary(db.getValue(self._xpath + '/coupledBoundary'))
        self._ui.rotationAxisX.setText(db.getValue(path + '/rotationAxisOrigin/x'))
        self._ui.rotationAxisY.setText(db.getValue(path + '/rotationAxisOrigin/y'))
        self._ui.rotationAxisZ.setText(db.getValue(path + '/rotationAxisOrigin/z'))
        self._ui.rotationDirectionX.setText(db.getValue(path + '/rotationAxisDirection/x'))
        self._ui.rotationDirectionY.setText(db.getValue(path + '/rotationAxisDirection/y'))
        self._ui.rotationDirectionZ.setText(db.getValue(path + '/rotationAxisDirection/z'))
        self._ui.translationVectorX.setText(db.getValue(path + '/translationVector/x'))
        self._ui.translationVectorY.setText(db.getValue(path + '/translationVector/y'))
        self._ui.translationVectorZ.setText(db.getValue(path + '/translationVector/z'))
        self._ui.moveUpdate.setCurrentData(MoveUpdate(optionalLeaf(db, path + '/moveUpdate', MoveUpdate.ALWAYS.value)))
        self._ui.rotationalCopies.setText(optionalLeaf(db, path + '/rotationalCopies', '0'))

    def _setupNonConformal(self):
        self._ui.moveUpdate.addEnumItems({
            MoveUpdate.ALWAYS: self.tr('Always'),
            MoveUpdate.DETECT: self.tr('Detect'),
            MoveUpdate.NEVER: self.tr('Never')
        })

    def _setupModeCombo(self):
        db = coredb.CoreDB()
        self._ui.mode.addEnumItems({
            InterfaceMode.INTERNAL_INTERFACE: self.tr('Internal Interface'),
            InterfaceMode.ROTATIONAL_PERIODIC: self.tr('Rotational Periodic'),
            InterfaceMode.TRANSLATIONAL_PERIODIC: self.tr('Translational Periodic')
        })

        if len(db.getRegions()) > 1:
            self._ui.mode.addEnumItem(InterfaceMode.REGION_INTERFACE, self.tr('Region Interface'))

    def _selectCoupledBoundary(self):
        if not self._dialog:
            self._dialog = SelectorDialog(self, self.tr("Select Boundary"), self.tr("Select Boundary"),
                                          BoundaryDB.getBoundarySelectorItemsForCoupling(
                                              self._bcid,
                                              self._ui.mode.currentData() != InterfaceMode.REGION_INTERFACE))
            self._dialog.accepted.connect(self._coupledBoundaryAccepted)

        self._dialog.open()

    def _coupledBoundaryAccepted(self):
        try:  # GG-232: OK with no current row (selectedItem reads None.data) keeps the last pick
            bcid = self._dialog.selectedItem()
        except AttributeError:
            return
        self._setCoupledBoundary(str(bcid))

    def _setCoupledBoundary(self, bcid):
        if bcid != '0':
            self._coupledBoundary = str(bcid)
            self._ui.coupledBoundary.setText(BoundaryDB.getBoundaryText(bcid))
        else:
            self._coupledBoundary = 0
            self._ui.coupledBoundary.setText('')
        self._updateNonConformalRows()

    def _values(self):
        """The dialog's values as the rule takes them (boundary.coupled interface table)."""
        ui = self._ui
        return {'coupled_boundary': self._coupledBoundary, 'mode': ui.mode.currentData().value,
                'rotation_origin_x': ui.rotationAxisX.text(), 'rotation_origin_y': ui.rotationAxisY.text(),
                'rotation_origin_z': ui.rotationAxisZ.text(), 'rotation_direction_x': ui.rotationDirectionX.text(),
                'rotation_direction_y': ui.rotationDirectionY.text(),
                'rotation_direction_z': ui.rotationDirectionZ.text(),
                'translation_x': ui.translationVectorX.text(), 'translation_y': ui.translationVectorY.text(),
                'translation_z': ui.translationVectorZ.text(),
                'move_update': ui.moveUpdate.currentValue(),  # every mode, Region Interface included
                'rotational_copies': ui.rotationalCopies.text()}

    def _labels(self):
        return {'mode': self.tr('Interface Mode'), 'move_update': self.tr('Move Update'),
                'rotational_copies': self.tr('Sector Copies'),
                'rotation_origin_x': self.tr('Rotation Axis Origin X'),
                'rotation_origin_y': self.tr('Rotation Axis Origin Y'),
                'rotation_origin_z': self.tr('Rotation Axis Origin Z'),
                'rotation_direction_x': self.tr('Rotation Axis Direction X'),
                'rotation_direction_y': self.tr('Rotation Axis Direction Y'),
                'rotation_direction_z': self.tr('Rotation Axis Direction Z'),
                'translation_x': self.tr('Translation Vector X'), 'translation_y': self.tr('Translation Vector Y'),
                'translation_z': self.tr('Translation Vector Z')}

    def _apply(self, db, values) -> bool:
        """The pair, then the values on the boundary and on the partner; True when the partner changed type."""
        refused = _fields.refusal(_fields.table_for(self.BOUNDARY_TYPE), values, None)
        if refused and refused[0] == 'rotational_copies':
            raise ValueException(DBError.INTEGER_ONLY, self._xpath + '/interface/rotationalCopies',
                                 self.tr('Sector Copies'))
        plan = _fields.plan(db, self._bcid, values, self._labels())
        _bsteps.apply_now(plan['steps'])
        return plan['partner_type_changed']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# One code path: the OK calls boundary.fields.set (table interface: the pair, then the values on the
# boundary and on the partner), the operation an API client calls; its refusal is the text the box
# shows. The former body stays for a store the operation does not take (no project open).
_acceptByStepsLocal = InterfaceDialog.accept


@tasks.guardedAsyncSlot()
async def _acceptByOperation(self):
    import inspect
    from . import one_operation as _one, one_path
    if not _one.routable():
        return await inspect.unwrap(_acceptByStepsLocal)(self)
    if not self._ui.coupledBoundary.text():
        await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Coupled Boundary'))
        return
    try:
        result = one_path.call('boundary.fields.set', {'bcid': int(self._bcid), 'values': self._values()})
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return
    if (result or {}).get('partner_type_changed'):
        self.boundaryTypeChanged.emit(int(self._coupledBoundary))
    super(InterfaceDialog, self).accept()
    await _one.show_warnings(self)


InterfaceDialog.accept = _acceptByOperation


# ---- FF-0769 (lane B): the structural constraint of a region interface of a structural region --------------------
# As the thermo-coupled wall (structural_constraint_group.py): shown only for a Region Interface whose region runs
# solidDisplacement, default Free, written by boundary.structural.set before boundary.fields.set (one code path);
# a refusal keeps the dialog open. Other interface modes write a constraint patch type for D and show no group.
# Appended so no cited line moves.
_init_before_ff0769 = InterfaceDialog.__init__
_accept_before_ff0769 = InterfaceDialog.accept


def _ff0769_init(self, parent, bcid):
    _init_before_ff0769(self, parent, bcid)
    from .structural_constraint_group import attach_to_coupled_dialog
    attach_to_coupled_dialog(self, self._ui.verticalLayout, bcid, any_mode=True)
    self._ui.mode.currentDataChanged.connect(lambda *_: self._ff0769SyncStructural())
    self._ff0769SyncStructural()


def _ff0769_sync_structural(self):
    group = getattr(self, '_structuralGroup', None)
    if group is not None:
        group.setVisible(self._ui.mode.currentData() == InterfaceMode.REGION_INTERFACE)


@tasks.guardedAsyncSlot()
async def _ff0769_accept(self):
    from . import one_operation as _one
    group = getattr(self, '_structuralGroup', None)
    save = group is not None and not group.isHidden() and self._ui.coupledBoundary.text() and _one.routable()
    if save and group.offeredAtOpen:     # stored as a Region Interface: the constraint first, a refusal keeps it open
        try:
            group.saveBoundary(self._bcid)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
            return
    await _accept_before_ff0769.__wrapped__(self)   # the BND2 OK (boundary.fields.set)
    if save and not group.offeredAtOpen:  # just made a Region Interface: boundary.structural.set accepts it only now
        try:
            group.saveBoundary(self._bcid)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))


InterfaceDialog.__init__ = _ff0769_init
InterfaceDialog._ff0769SyncStructural = _ff0769_sync_structural
InterfaceDialog.accept = InterfaceDialog._ff0769_accept = _ff0769_accept


# AB1.FXQ: the FF-0769 OK delegates to the BND2 OK (boundary.fields.set); __wrapped__ says so, as every append-override here.
# AB1.U4: set on the undecorated body (qasync slot -> guard -> body), so the slot's own __wrapped__ still names the guard (gh_s8).
_ff0769_accept.__wrapped__.__wrapped__.__wrapped__ = _accept_before_ff0769


# ------------------------------------------------- HO3 wave 3 lane W3A (plan part 3, G5; module tail)
# A rotational periodic pair whose transform FoamMesh carried (the relation's rotationCentre,
# rotationAxis, rotationAngleDegrees; verification not failed) is offered it in the Rotational Periodic
# group: a button fills the rotation axis origin and direction, and Sector Copies (360 / angle, only
# when that is whole). OK stores them through the dialog's own operation; the offer writes nothing.
import logging as _w3aLogging  # noqa: E402 - module tail

_w3aLogger = _w3aLogging.getLogger(__name__)
_InterfaceDialog_init_noPeriodicOffer = InterfaceDialog.__init__


def _InterfaceDialog_init_w3a(self, parent, bcid):
    _InterfaceDialog_init_noPeriodicOffer(self, parent, bcid)
    try:
        _addPeriodicOffer(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the dialog works without it
        _w3aLogger.warning('periodic-transform offer not built', exc_info=True)


def _addPeriodicOffer(self):
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget
    from foamflow.base.boundary import handoff_setup
    offer = handoff_setup.periodicOffer(BoundaryDB.getBoundaryRegion(self._bcid),
                                        BoundaryDB.getBoundaryName(self._bcid))
    self._periodicOffer = offer
    if offer is None:
        return
    row = QWidget(self._ui.rotationalPeriodic)
    row.setObjectName('periodicOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    copies = self.tr(', {0} sector copies').format(offer['copies']) if offer['copies'] else ''
    layout.addWidget(QLabel(self.tr('FoamMesh transform: origin ({0}), axis ({1}){2}').format(
        ' '.join(offer['origin']), ' '.join(offer['axis']), copies), row), 1)
    button = QPushButton(self.tr('Use this transform'), row)
    button.setObjectName('applyPeriodicOffer')
    button.setToolTip(self.tr('Fill the rotation axis and sector copies from the FoamMesh file. OK stores them.'))
    button.clicked.connect(lambda: _applyPeriodicOffer(self))
    layout.addWidget(button)
    self._ui.verticalLayout_3.insertWidget(0, row)
    self._ui.applyPeriodicOffer = button


def _applyPeriodicOffer(self):
    offer = getattr(self, '_periodicOffer', None)
    if offer is None:
        return
    ui = self._ui
    for w, v in zip((ui.rotationAxisX, ui.rotationAxisY, ui.rotationAxisZ), offer['origin']):
        w.setText(v)
    for w, v in zip((ui.rotationDirectionX, ui.rotationDirectionY, ui.rotationDirectionZ), offer['axis']):
        w.setText(v)
    if offer['copies'] is not None:
        ui.rotationalCopies.setText(offer['copies'])


_InterfaceDialog_init_w3a.__wrapped__ = _InterfaceDialog_init_noPeriodicOffer
InterfaceDialog.__init__ = _InterfaceDialog_init_w3a


# ------------------------------------------------- GW.7 PF-19 (2026-12-11; module tail, FF-H712)
# Shear condition of a Region Interface (v13 multiRegion/CHT/reverseBurner/0/gas/U gas_to_solid is slip): the same
# check box as the thermo-coupled wall's, off by default, shown only for a Region Interface of a fluid region.
_InterfaceDialog_init_before_pf19 = InterfaceDialog.__init__
_InterfaceDialog_values_before_pf19 = InterfaceDialog._values


def _InterfaceDialog_init_pf19(self, parent, bcid):
    from PySide6.QtWidgets import QCheckBox
    from foamflow.coredb.boundary_db import ShearCondition
    from foamflow.coredb.region_db import RegionDB
    from foamflow.base.material.material import Phase
    _InterfaceDialog_init_before_pf19(self, parent, bcid)
    self._slipInterface = QCheckBox(self.tr('Slip (frictionless) interface'), self)
    self._slipInterface.setObjectName('slipInterface')
    self._slipInterface.setToolTip(self.tr('Write U slip on this side instead of noSlip.'))
    self._slipInterface.setChecked(coredb.CoreDB().getValue(
        self._xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value)
    self._ui.verticalLayout.insertWidget(self._ui.verticalLayout.indexOf(self._ui.rotationalPeriodic), self._slipInterface)
    self._slipOffered = RegionDB.getPhase(self._region) != Phase.SOLID
    self._ui.mode.currentDataChanged.connect(lambda *_: self._syncSlipInterface())
    self._syncSlipInterface()


def _syncSlipInterface(self):
    self._slipInterface.setVisible(
        self._slipOffered and self._ui.mode.currentData() == InterfaceMode.REGION_INTERFACE)


def _InterfaceDialog_values_pf19(self):
    values = _InterfaceDialog_values_before_pf19(self)
    if not self._slipInterface.isHidden():
        values['slip_interface'] = self._slipInterface.isChecked()
    return values


_InterfaceDialog_init_pf19.__wrapped__ = _InterfaceDialog_init_before_pf19
_InterfaceDialog_values_pf19.__wrapped__ = _InterfaceDialog_values_before_pf19
InterfaceDialog._syncSlipInterface = _syncSlipInterface
InterfaceDialog.__init__ = _InterfaceDialog_init_pf19
InterfaceDialog._values = _InterfaceDialog_values_pf19


# ------------------------------------------------- GW.7 PF-24 (2026-12-11; module tail)
# Thermal Wall Function of a Region Interface of a fluid region: the choice a wall offers, standard by default as in
# v13's multiRegion cases.
_InterfaceDialog_init_before_pf24 = InterfaceDialog.__init__
_InterfaceDialog_values_before_pf24 = InterfaceDialog._values


def _InterfaceDialog_init_pf24(self, parent, bcid):
    from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget
    from foamflow.commands.boundary import coupled as _coupled
    _InterfaceDialog_init_before_pf24(self, parent, bcid)
    names = {'standard': self.tr('Standard (alphatWallFunction)'),
             'jayatilleke': self.tr('Jayatilleke (alphatJayatillekeWallFunction)'),
             'boiling': self.tr('Boiling (alphatBoilingWallFunction)')}
    self._thermalWallFunctionRow = QWidget(self)
    self._thermalWallFunctionCombo = QComboBox(self._thermalWallFunctionRow)
    self._thermalWallFunctionCombo.setObjectName('thermalWallFunction')
    self._thermalWallFunctionCombo.setToolTip(self.tr(
        'Turbulent thermal diffusivity on this side of the interface. The standard form uses alpha_t = mu_t/Pr_t; '
        'the Jayatilleke form adds the P-function correction for the thermal sublayer.'))
    for form in _coupled.interface_thermal_forms(self._region):
        self._thermalWallFunctionCombo.addItem(names[form], form)
    self._thermalWallFunctionCombo.setCurrentIndex(max(0, self._thermalWallFunctionCombo.findData(
        _coupled.interface_thermal_form(coredb.CoreDB(), self._xpath))))
    form = QFormLayout(self._thermalWallFunctionRow)
    form.setContentsMargins(0, 0, 0, 0)
    form.addRow(self.tr('Thermal Wall Function'), self._thermalWallFunctionCombo)
    self._ui.verticalLayout.insertWidget(
        self._ui.verticalLayout.indexOf(self._slipInterface) + 1, self._thermalWallFunctionRow)
    self._ui.mode.currentDataChanged.connect(lambda *_: self._syncThermalWallFunction())
    self._syncThermalWallFunction()


def _syncThermalWallFunction(self):
    self._thermalWallFunctionRow.setVisible(
        self._slipOffered and self._ui.mode.currentData() == InterfaceMode.REGION_INTERFACE)


def _InterfaceDialog_values_pf24(self):
    values = _InterfaceDialog_values_before_pf24(self)
    if not self._thermalWallFunctionRow.isHidden():
        values['thermal_wall_function'] = self._thermalWallFunctionCombo.currentData()
    return values


_InterfaceDialog_init_pf24.__wrapped__ = _InterfaceDialog_init_before_pf24
_InterfaceDialog_values_pf24.__wrapped__ = _InterfaceDialog_values_before_pf24
InterfaceDialog._syncThermalWallFunction = _syncThermalWallFunction
InterfaceDialog.__init__ = _InterfaceDialog_init_pf24
InterfaceDialog._values = _InterfaceDialog_values_pf24
