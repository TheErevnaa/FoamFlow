#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QComboBox, QFormLayout

from widgets.async_message_box import AsyncMessageBox
from widgets.selector_dialog import SelectorDialog

from foamflow.commands.boundary import _bsteps, fields as _fields, thermo_coupled_wall as _tcw
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, ShearCondition
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from foamflow.coredb.models_db import ModelsDB
from foamflow.view.setup.input_refused import InputRefused
from .thermo_coupled_wall_dialog_ui import Ui_ThermoCoupledWallDailog
from .coupled_boundary_condition_dialog import CoupledBoundaryConditionDialog


class ThermoCoupledWallDialog(CoupledBoundaryConditionDialog):
    BOUNDARY_TYPE = BoundaryType.THERMO_COUPLED_WALL
    RELATIVE_XPATH = '/thermoCoupledWall'

    def __init__(self, parent, bcid):
        super().__init__(parent, bcid)
        self._ui = Ui_ThermoCoupledWallDailog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(500, 400)

        # GG-010: the interface's thermal wall function, stored in the same
        # wall/turbulence/thermalWallFunction leaf the Wall dialog writes.
        self._thermalWallFunctionCombo = QComboBox(self)
        self._thermalWallFunctionCombo.setObjectName('thermalWallFunction')
        self._thermalWallFunctionCombo.addItem(
            self.tr('Default (alphatJayatillekeWallFunction)'), 'auto')
        self._thermalWallFunctionCombo.addItem(
            self.tr('Standard (alphatWallFunction)'), 'standard')
        self._thermalWallFunctionCombo.addItem(
            self.tr('Jayatilleke (alphatJayatillekeWallFunction)'), 'jayatilleke')
        # GG-314: the interface's (nut) wall function, in the same
        # wall/turbulence/wallFunction leaf nut.py already reads for a
        # thermo-coupled wall (_constructWallFunctionByModel). Extrapolated is
        # left out: the thermo-coupled k/epsilon/omega writers keep wall
        # functions regardless.
        self._wallFunctionCombo = QComboBox(self)
        self._wallFunctionCombo.setObjectName('wallFunction')
        for _label, _data in (
                (self.tr('Auto (turbulence model default)'), 'auto'),
                (self.tr('Spalding, all y+ (nutUSpaldingWallFunction)'), 'spalding'),
                (self.tr('Log-law (nutUWallFunction)'), 'logLaw'),
                (self.tr('k-based (nutkWallFunction)'), 'nutk'),
                (self.tr('Low-Re / Resolved (Low-Re BC)'), 'resolved')):
            self._wallFunctionCombo.addItem(_label, _data)
        _twfForm = QFormLayout()
        _twfForm.addRow(self.tr('Wall Function Option'), self._wallFunctionCombo)
        _twfForm.addRow(self.tr('Thermal Wall Function'), self._thermalWallFunctionCombo)
        self._ui.verticalLayout_2.insertLayout(
            self._ui.verticalLayout_2.indexOf(self._ui.slipInterface) + 1, _twfForm)
        self._buildMovingMappedWall()  # GAP-V03-32
        from .thermal_extras_widget import ThermalExtrasWidget  # GBCS: BFS-003/MA-042 coupled qs/Qs, multiphase, solidRadiation
        self._thermalExtras = ThermalExtrasWidget(self, leaves=(
            'coupledQs', 'coupledQ', 'multiphaseTemperature', 'solidRadiationEmissivity'))
        self._ui.verticalLayout_2.addWidget(self._thermalExtras)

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
            # the rule of boundary.fields table thermoCoupledWall (commands/boundary/thermo_coupled_wall.py):
            # the pair, the shear, the wall motion, the two wall functions, the thermal extras and the
            # wall layers (the partner's reversed), in one transaction
            plan = _fields.plan(coredb.CoreDB(), self._bcid, self._values(), self._labels())
            _bsteps.apply_now(plan['steps'])
        except InputRefused as r:
            # A2-09: nothing was written; now tell the user.
            if str(r):
                await AsyncMessageBox().information(self, self.tr('Input Error'), str(r))
            return
        except (ValueException, DocumentInvalid) as ve:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(ve))
            return
        super().accept()
        if plan['partner_type_changed']:
            self.boundaryTypeChanged.emit(int(self._coupledBoundary))

    def _values(self):
        """The dialog's values by field of table thermoCoupledWall (a wall layer the box refuses raises)."""
        extras = self._thermalExtras.values()
        values = {'coupled_boundary': int(self._coupledBoundary),
                  'slip_interface': self._ui.slipInterface.isChecked(),
                  'moving_mapped_wall': self._movingMappedWallOn(),
                  'wall_function': self._wallFunctionCombo.currentData(),
                  'thermal_wall_function': self._thermalWallFunctionCombo.currentData(),
                  'coupledQs': extras['coupledQs'], 'coupledQ': extras['coupledQ'],
                  'multiphaseTemperature': extras['multiphaseTemperature'] == 'true',
                  'solidRadiationEmissivity': extras['solidRadiationEmissivity'] == 'true'}
        if ModelsDB.isEnergyModelOn():
            on = self._ui.wallLayers.isChecked()
            values.update({'wall_layers_on': on, 'wall_layers': self._ui.wallLayers.rows() if on else None})
        return values

    def _labels(self):
        return {'wall_function': self.tr('Wall Function Option'),
                'thermal_wall_function': self.tr('Thermal Wall Function'), **self._ui.wallLayers.labels()}

    def _saveShearCondition(self, db):
        # GG-205: the interface's own shear condition (reverseBurner's gas side
        # of gas_to_solid is slip), in a host's transaction (the table's rule).
        _bsteps.apply_to_db(db, _tcw.shear_steps(self._xpath, self._ui.slipInterface.isChecked()))

    def _saveWallFunction(self, db):
        _bsteps.apply_to_db(db, _tcw.wall_function_steps(db, self._xpath, self._wallFunctionCombo.currentData(),
                                                         self.tr('Wall Function Option')))

    def _saveThermalWallFunction(self, db):
        # minOccurs=0 leaf (default auto): seeded only when a choice is made (the table's rule).
        _bsteps.apply_to_db(db, _tcw.thermal_wall_function_steps(
            db, self._xpath, self._thermalWallFunctionCombo.currentData(), self.tr('Thermal Wall Function')))

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectCoupledBoundary)

    def _load(self):
        db = coredb.CoreDB()
        self._setCoupledBoundary(db.getValue(self._xpath + '/coupledBoundary'))
        self._thermalExtras.load(db, self._xpath)
        self._ui.slipInterface.setChecked(
            db.getValue(self._xpath + '/wall/velocity/shearCondition') == ShearCondition.SLIP.value)
        self._loadMovingMappedWall(db)
        _wf = self._xpath + '/wall/turbulence/wallFunction'
        self._wallFunctionCombo.setCurrentIndex(max(0, self._wallFunctionCombo.findData(
            db.getValue(_wf) if db.exists(_wf) else 'auto')))
        _twf = self._xpath + '/wall/turbulence/thermalWallFunction'
        self._thermalWallFunctionCombo.setCurrentIndex(max(0, self._thermalWallFunctionCombo.findData(
            db.getValue(_twf) if db.exists(_twf) else 'auto')))

        if ModelsDB.isEnergyModelOn():
            self._ui.wallLayers.load(self._xpath + '/thermoCoupledWall/temperature/wallLayers')

            if (self._coupledBoundary
                and db.getAttribute(BoundaryDB.getXPath(self._coupledBoundary) + '/thermoCoupledWall/temperature/wallLayers', 'disabled') == 'false'):
                self._ui.wallLayers.setChecked(True)
        else:
            self._ui.temperatureGroup.hide()

    def _selectCoupledBoundary(self):
        if not self._dialog:
            self._dialog = SelectorDialog(self, self.tr("Select Boundary"), self.tr("Select Boundary"),
                                          BoundaryDB.getBoundarySelectorItemsForCoupling(self._bcid, _tcw.PARTNER_IN_REGION))
            self._dialog.accepted.connect(self._coupledBoundaryAccepted)

        self._dialog.open()

    def _coupledBoundaryAccepted(self):
        self._setCoupledBoundary(str(self._dialog.selectedItem()))

    def _setCoupledBoundary(self, bcid):
        if bcid != '0':
            self._coupledBoundary = str(bcid)
            self._ui.coupledBoundary.setText(BoundaryDB.getBoundaryText(bcid))
        else:
            self._coupledBoundary = None
            self._ui.coupledBoundary.setText('')
        self._syncMovingMappedWall()


# GAP-V03-32: movingMappedWallVelocity (OpenFOAM 13 src/finiteVolume/fields/fvPatchFields/
# derived/movingMappedWallVelocity/movingMappedWallVelocityFvPatchVectorField.C:36-45, 85-137):
# a no-slip wall whose velocity is the neighbouring region's mesh motion mapped across the
# interface (engine2Valve2D/0/fluid/U:50). Offered only when the coupled boundary's region
# has a moving mesh, as the wall velocity is otherwise the fixed `value`. Stored in the wall
# block's existing motion leaves (movingWall + meshMotion), the mesh-motion wall's own idiom.
def _buildMovingMappedWall(self):
    from PySide6.QtWidgets import QCheckBox
    self._movingMappedWall = QCheckBox(
        self.tr("Wall moves with the coupled region's mesh (movingMappedWallVelocity)"), self)
    self._movingMappedWall.setObjectName('movingMappedWall')
    self._ui.verticalLayout_2.insertWidget(
        self._ui.verticalLayout_2.indexOf(self._ui.slipInterface) + 1, self._movingMappedWall)
    self._ui.slipInterface.toggled.connect(self._syncMovingMappedWall)
    self._movingMappedWall.hide()


def _neighbourMeshMoves(self):
    if not self._coupledBoundary:
        return False
    try:
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        return bool(DynamicMeshService().hasMotionForRegion(
            BoundaryDB.getBoundaryRegion(self._coupledBoundary)))
    except Exception:
        return False


def _syncMovingMappedWall(self, *_):
    if not hasattr(self, '_movingMappedWall'):
        return
    self._movingMappedWall.setVisible(self._neighbourMeshMoves())
    self._movingMappedWall.setEnabled(not self._ui.slipInterface.isChecked())


def _movingMappedWallOn(self):
    return (self._movingMappedWall.isVisibleTo(self) and self._movingMappedWall.isEnabled()
            and self._movingMappedWall.isChecked())


def _saveMovingMappedWall(self, db):
    # the wall motion of table thermoCoupledWall's rule, in a host's transaction
    _bsteps.apply_to_db(db, _tcw.motion_steps(self._xpath, self._movingMappedWallOn()))


def _loadMovingMappedWall(self, db):
    from foamflow.coredb.boundary_db import MovingWallMotion, WallMotion
    self._movingMappedWall.setChecked(
        db.getValue(self._xpath + '/wall/velocity/wallMotion/type') == WallMotion.MOVING_WALL.value
        and db.getValue(self._xpath + '/wall/velocity/wallMotion/movingWall/motion')
        == MovingWallMotion.MESH_MOTION.value)
    self._syncMovingMappedWall()


ThermoCoupledWallDialog._buildMovingMappedWall = _buildMovingMappedWall
ThermoCoupledWallDialog._neighbourMeshMoves = _neighbourMeshMoves
ThermoCoupledWallDialog._syncMovingMappedWall = _syncMovingMappedWall
ThermoCoupledWallDialog._movingMappedWallOn = _movingMappedWallOn
ThermoCoupledWallDialog._saveMovingMappedWall = _saveMovingMappedWall
ThermoCoupledWallDialog._loadMovingMappedWall = _loadMovingMappedWall


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# One code path: the OK calls boundary.fields.set (table thermoCoupledWall: the pair, the shear, the
# wall motion, the two wall functions, the thermal extras and the wall layers, the partner's
# reversed), the operation an API client calls; its refusal is the text the box shows. A wall layer
# the box refuses still raises in _values (InputRefused), before the call. The former body stays for
# a store the operation does not take (no project open).
_acceptByStepsLocal = ThermoCoupledWallDialog.accept


@qasync.asyncSlot()
async def _acceptByOperation(self):
    import inspect
    from . import one_operation as _one, one_path
    if not _one.routable():
        return await inspect.unwrap(_acceptByStepsLocal)(self)
    if not self._coupledBoundary:
        await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Coupled Boundary'))
        return
    try:
        result = one_path.call('boundary.fields.set', {'bcid': int(self._bcid), 'values': self._values()})
    except InputRefused as r:
        if str(r):
            await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(r))
        return
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return
    super(ThermoCoupledWallDialog, self).accept()
    if (result or {}).get('partner_type_changed'):
        self.boundaryTypeChanged.emit(int(self._coupledBoundary))
    await _one.show_warnings(self)


ThermoCoupledWallDialog.accept = _acceptByOperation


# ---- FF-0769 (lane B): the structural constraint of a thermo-coupled wall of a structural region -----------------
# The thermal side stays coupledTemperature; the D side is a plain patch condition (OpenFOAM 13 has no mechanical
# coupling across the interface), default Free here, Clamped on a plain wall (structural_constraint_group.py). The
# group is shown only when the wall's region runs solidDisplacement; its OK writes boundary.structural.set (one
# code path) before boundary.fields.set, and a refusal keeps the dialog open. Appended so no cited line moves.
_init_before_ff0769 = ThermoCoupledWallDialog.__init__
_accept_before_ff0769 = ThermoCoupledWallDialog.accept


def _ff0769_init(self, parent, bcid):
    _init_before_ff0769(self, parent, bcid)
    from .structural_constraint_group import attach_to_coupled_dialog
    attach_to_coupled_dialog(self, self._ui.verticalLayout_2, bcid)


@qasync.asyncSlot()
async def _ff0769_accept(self):
    from . import one_operation as _one, one_path
    group = getattr(self, '_structuralGroup', None)
    if group is not None and not group.isHidden() and self._coupledBoundary and _one.routable():
        try:
            # AB1.FX1: the operation is named here (StructuralConstraintGroup.saveBoundary's call), so the OK is
            # seen to route: boundary.structural.set, then boundary.fields.set below
            one_path.call('boundary.structural.set', {'bcid': int(self._bcid), **group.values()})
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
            return
    await _accept_before_ff0769.__wrapped__(self)   # the BND2 OK (boundary.fields.set)


ThermoCoupledWallDialog.__init__ = _ff0769_init
ThermoCoupledWallDialog.accept = ThermoCoupledWallDialog._ff0769_accept = _ff0769_accept


# AB1.FXQ: the FF-0769 OK delegates to the BND2 OK (boundary.fields.set); __wrapped__ says so, as every append-override here
_ff0769_accept_coroutine = _ff0769_accept.__wrapped__   # the FF-0769 OK itself (the slot's coroutine), for tests
_ff0769_accept.__wrapped__ = _accept_before_ff0769


# ------------------------------------------------- GW.6 B3 (widget audit out_D2 bc/20_thermoCoupledWall, owner
# approved 2026-12-07; module tail). Order: 'Coupling' (Coupled boundary + Select, Slip interface, the moving-mesh
# check where offered) -> the Structural Constraint group on a structural side -> 'Wall functions' (the two combos,
# hidden for a laminar case) -> 'Wall layers (thermal resistance)' (one box; the table as tall as its rows) -> the
# closed 'Advanced thermal options' -> OK / Cancel last, OK the default button (not Select). Controls move; their
# objectNames, values and the save path (boundary.fields.set, boundary.structural.set) are unchanged.
def _gw6Layout(self):
    from PySide6.QtWidgets import QDialogButtonBox, QGroupBox, QVBoxLayout
    from foamflow.commands.boundary import thermal_extras as _te
    from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
    from .bc_layout import AdvancedSection
    ui = self._ui
    top = ui.verticalLayout_2
    coupling = QGroupBox(self.tr('Coupling'), self)
    coupling.setObjectName('couplingGroup')
    cl = QVBoxLayout(coupling)
    for w in (ui.dialogContents, ui.slipInterface, self._movingMappedWall):
        hidden = w.isHidden()
        top.removeWidget(w)
        cl.addWidget(w)
        w.setHidden(hidden)
    wf = QGroupBox(self.tr('Wall functions'), self)
    wf.setObjectName('wallFunctionsGroup')
    wl = QVBoxLayout(wf)
    from foamflow.view.widgets.layout_items import childLayouts, detachLayout
    for lay in childLayouts(top):   # no bare itemAt, and no takeAt + re-add (a double free)
        if lay.indexOf(self._wallFunctionCombo) >= 0:
            detachLayout(top, lay)
            wl.addLayout(lay)
            break
    # (GW.6 2026-12-08: the wall-function row moves through layout_items.detachLayout)
    try:
        laminar = TurbulenceModelsDB.getModel() == TurbulenceModel.LAMINAR
    except Exception:                                    # noqa: BLE001 - no case: as built
        laminar = False
    wf.setVisible(not laminar)
    self._gw6WallFunctionsGroup = wf
    ui.temperatureGroup.setTitle(self.tr('Wall layers (thermal resistance)'))
    ui.wallLayers.setTitle(self.tr('Wall layers on'))
    ui.wallLayers.setFlat(True)
    extras = self._thermalExtras
    top.removeWidget(extras)
    section = AdvancedSection(self, objectName='advancedThermalOptions', title=self.tr('Advanced thermal options'))
    extras.setTitle('')
    extras.setFlat(True)
    section.addWidget(extras)
    section.openIf(any(v != _te.default_of(k) for k, v in extras.values().items()))
    self._gw6ThermalSection = section
    structural = getattr(self, '_structuralGroup', None)
    if structural is not None:
        top.removeWidget(structural)
    top.removeWidget(ui.temperatureGroup)
    top.removeWidget(ui.buttonBox)
    from PySide6.QtWidgets import QSizePolicy
    for w in (coupling, structural, wf, ui.temperatureGroup, section):
        if w is not None:
            w.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
            top.addWidget(w)
    ui.dialogContents.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    top.addStretch(1)
    top.addWidget(ui.buttonBox)
    ui.select.setAutoDefault(False)
    ui.select.setDefault(False)
    ok = ui.buttonBox.button(QDialogButtonBox.StandardButton.Ok)
    if ok is not None:
        ok.setDefault(True)
        ok.setAutoDefault(True)


_ThermoCoupledWallDialog_init_before_gw6 = ThermoCoupledWallDialog.__init__


def _ThermoCoupledWallDialog_init_gw6(self, parent, bcid):
    _ThermoCoupledWallDialog_init_before_gw6(self, parent, bcid)
    _gw6Layout(self)
    self.adjustSize()


_ThermoCoupledWallDialog_init_gw6.__wrapped__ = _ThermoCoupledWallDialog_init_before_gw6
ThermoCoupledWallDialog.__init__ = _ThermoCoupledWallDialog_init_gw6
