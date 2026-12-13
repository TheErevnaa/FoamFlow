#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from widgets.async_message_box import AsyncMessageBox

# the save: boundary.fields pressureInlet's rule (commands/boundary/inlet_types.py)
from foamflow.commands.boundary import _bsteps, inlet_types as _inlets
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.region_db import RegionDB
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .pressure_inlet_dialog_ui import Ui_PressureInletDialog
from .conditional_widget_helper import ConditionalWidgetHelper


class PressureInletDialog(ResizableDialog):
    RELATIVE_XPATH = '/pressureInlet'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_PressureInletDialog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(500, 400)

        # P1-E: Programmatic QScrollArea wrapping
        from PySide6.QtWidgets import QScrollArea
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        self.layout().removeWidget(self._ui.dialogContents)
        scroll.setWidget(self._ui.dialogContents)
        self.layout().insertWidget(0, scroll)

        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.totalPressure, 'pressure', self.tr('Total Pressure'), xpath=self._xpath + '/pressure/totalPressure')

        self._turbulenceWidget = None
        self._temperatureWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None

        # Total vs static, the same choice the pressure OUTLET has always had.
        # An inlet that simply holds a static level (capillaryRise's p_rgh inlet
        # is a plain fixedValue 0) could not be expressed before this.
        from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox
        self._pressureSpecCombo = QComboBox(self)
        self._pressureSpecCombo.setObjectName('pressureSpecification')
        self._pressureSpecCombo.addItem(self.tr('Total pressure'), 'totalPressure')
        self._pressureSpecCombo.addItem(self.tr('Static pressure'), 'staticPressure')
        self._pressureSpecCombo.setToolTip(self.tr(
            'Total pressure adds the dynamic head, so the imposed level varies '
            'with the inflow speed; static pressure holds the stated value.'))
        _specGroup = QGroupBox(self.tr('Pressure Specification'), self)
        _specForm = QFormLayout(_specGroup)
        _specForm.addRow(self.tr('Specification'), self._pressureSpecCombo)
        self._buildVelocityTreatment(_specForm)  # GAP-V03-38/39/40/42/45
        self._ui.dialogContents.layout().addWidget(_specGroup)

        layout = self._ui.dialogContents.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, layout)
        self._temperatureWidget = ConditionalWidgetHelper.temperatureWidget(self._xpath, bcid, layout)
        self._volumeFractionWidget = ConditionalWidgetHelper.volumeFractionWidget(rname, layout)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)

        self._connectSignalsSlots()
        self._load()

    @qasync.asyncSlot()
    async def _accept(self):
        #
        # Validation check for parameters
        #
        valid, msg = self._volumeFractionWidget.validate()
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        valid, msg = ConditionalWidgetHelper.validateWidgets(
            self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        try:
            self._velocityTreatmentValues()
            writer = CoreDBWriter()

            if not self._turbulenceWidget.appendToWriter(writer):
                return

            if not self._temperatureWidget.appendToWriter(writer):
                return

            if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
                return

            if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
                return

            if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
                return

            steps = _inlets.pressure_inlet_steps(self._xpath, self._ui.totalPressure.text(),
                                                 self.tr("Total Pressure"), writer)
            self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
            try:
                _bsteps.apply_now(steps)
            except ValueException as e:
                raise ValueError(dbErrorToMessage(e)) from e
            finally:
                RegionService.reloadBoundary(self._bcid)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        # Optional elements (absent = total pressure, pressureInletOutletVelocity), so
        # created in a second transaction: boundary.fields pressureInlet's rule.
        try:
            db = coredb.CoreDB()  # read only: the steps carry their own transaction
            # pressure_spec_steps: the specification leaf (missing = totalPressure), created
            # or set; velocity_treatment_steps: the treatment leaf ('' leaves it missing)
            # and its shown coefficients, created when missing; then the configuration
            # count (_bsteps.validate). A store refusal is shown in the box below.
            _bsteps.apply_now(_inlets.pressure_inlet_extra_steps(
                db, self._xpath, self._pressureSpecCombo.currentData(),
                self._velocityTreatmentCombo.currentData(), self._velocityTreatmentValues()))
        except Exception as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _load(self):
        db = coredb.CoreDB()
        path = self._xpath + self.RELATIVE_XPATH

        self._ui.totalPressure.setText(db.getValue(path + '/pressure'))
        _specPath = path + '/pressureSpecification'
        _spec = (db.getValue(_specPath) if db.exists(_specPath) else 'totalPressure')
        self._pressureSpecCombo.setCurrentIndex(
            max(0, self._pressureSpecCombo.findData(_spec or 'totalPressure')))
        self._loadVelocityTreatment(db)

        self._turbulenceWidget.load()
        self._temperatureWidget.load()
        self._temperatureWidget.offerProfiles('constant', 'spatialDistribution')  # R5: T0 is per-face in v13
        self._volumeFractionWidget.load(self._xpath + '/volumeFractions')
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)


# Step E (GAP-V03-38, 39, 40, 42, 45): how the inlet velocity follows the pressure,
# written by u.py _constructPressureInletU. Each treatment shows only its own coefficients.
# The rows and defaults are boundary.fields pressureInlet's (inlet_types.py).
_VELOCITY_ROWS = _inlets.VELOCITY_ROWS
_VELOCITY_DEFAULTS = _inlets.VELOCITY_DEFAULTS


def _buildVelocityTreatment(self, form):
    from PySide6.QtWidgets import QComboBox, QLineEdit
    c = QComboBox(self)
    c.setObjectName('velocityTreatment')
    c.addItem(self.tr('From the flux, clamped on outflow (pressureInletOutletVelocity)'), '')
    c.addItem(self.tr('Uniform, from the flux (pressureInletUniformVelocity)'), 'pressureInletUniformVelocity')
    c.addItem(self.tr('Along a direction, inflow only (pressureDirectedInletVelocity)'),
              'pressureDirectedInletVelocity')
    c.addItem(self.tr('Along a direction, inflow and outflow (pressureDirectedInletOutletVelocity)'),
              'pressureDirectedInletOutletVelocity')
    c.addItem(self.tr('Normal to the patch, inflow and outflow (pressureNormalInletOutletVelocity)'),
              'pressureNormalInletOutletVelocity')
    c.addItem(self.tr('In a rotating frame (rotatingPressureInletOutletVelocity)'),
              'rotatingPressureInletOutletVelocity')
    self._velocityTreatmentCombo = c
    form.addRow(self.tr('Velocity'), c)
    labels = {'inletDirection': self.tr('Inflow direction (x y z)'),
              'origin': self.tr('Rotation origin (x y z) [m]'),
              'axis': self.tr('Rotation axis (x y z)'),
              'omegaRpm': self.tr('Rotation speed [rpm]')}
    self._velocityCoeffEdits = {}
    for leaf, default in _VELOCITY_DEFAULTS.items():
        e = QLineEdit(default)
        e.setObjectName('velocityCoeff_' + leaf)
        self._velocityCoeffEdits[leaf] = e
        form.addRow(labels[leaf], e)
    self._velocityForm = form
    c.currentIndexChanged.connect(self._syncVelocityTreatment)
    self._syncVelocityTreatment()


def _syncVelocityTreatment(self, *_):
    wanted = _VELOCITY_ROWS.get(self._velocityTreatmentCombo.currentData() or '', ())
    for leaf, e in self._velocityCoeffEdits.items():
        self._velocityForm.setRowVisible(e, leaf in wanted)


def _velocityTreatmentValues(self):
    """The shown coefficients by leaf (inlet_types.velocity_values); ValueError with the dialog's text."""
    texts = {leaf: e.text() for leaf, e in self._velocityCoeffEdits.items()}
    return _inlets.velocity_values(self._velocityTreatmentCombo.currentData() or '', texts, {
        'enter': self.tr('{0}: enter {1}.'), 'a_number': self.tr('a number'),
        'three_numbers': self.tr('three numbers'), 'non_zero': self.tr('{0} must be non-zero.')})


def _saveVelocityTreatment(self, db):
    _bsteps.apply_to_db(db, _inlets.velocity_treatment_steps(
        db, self._xpath, self._velocityTreatmentCombo.currentData(), self._velocityTreatmentValues()))


def _loadVelocityTreatment(self, db):
    base = self._xpath + self.RELATIVE_XPATH
    if db.exists(base + '/velocityTreatment'):
        idx = self._velocityTreatmentCombo.findData(db.getValue(base + '/velocityTreatment') or '')
        self._velocityTreatmentCombo.setCurrentIndex(max(idx, 0))
    for leaf, e in self._velocityCoeffEdits.items():
        if db.exists(base + '/velocityCoeffs/' + leaf):
            e.setText(db.getValue(base + '/velocityCoeffs/' + leaf) or _VELOCITY_DEFAULTS[leaf])
    self._syncVelocityTreatment()


PressureInletDialog._buildVelocityTreatment = _buildVelocityTreatment
PressureInletDialog._syncVelocityTreatment = _syncVelocityTreatment
PressureInletDialog._velocityTreatmentValues = _velocityTreatmentValues
PressureInletDialog._saveVelocityTreatment = _saveVelocityTreatment
PressureInletDialog._loadVelocityTreatment = _loadVelocityTreatment


# ------------------------------------------------------- BND2 Q2 (owner, 2026-11-19; module tail)
# The dialog's OK is one transaction, all or nothing: the total pressure, the widgets' writer, then
# the pressure specification and the velocity treatment (optional elements, built from the store as
# the steps before them left it: _bsteps.later), then the configuration count. Before, the second
# part was its own transaction, so a refusal there left the total pressure written and the rest not.
@qasync.asyncSlot()
async def _acceptInOneTransaction(self):
    valid, msg = self._volumeFractionWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
        return

    valid, msg = ConditionalWidgetHelper.validateWidgets(
        self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
        return

    try:
        treatment = self._velocityTreatmentValues()     # ValueError: shown, nothing written
        writer = CoreDBWriter()

        if not self._turbulenceWidget.appendToWriter(writer):
            return

        if not self._temperatureWidget.appendToWriter(writer):
            return

        if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
            return

        if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
            return

        if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
            return

        steps = _inlets.pressure_inlet_steps(self._xpath, self._ui.totalPressure.text(),
                                             self.tr("Total Pressure"), writer)
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        specification = self._pressureSpecCombo.currentData()
        velocity = self._velocityTreatmentCombo.currentData()

        def later(tx):
            return _inlets.pressure_inlet_extra_steps(tx, self._xpath, specification, velocity, treatment)
        try:
            _bsteps.apply_now(steps + [_bsteps.later(later), _bsteps.validate()])
        except ValueException as e:
            raise ValueError(dbErrorToMessage(e)) from e
        finally:
            RegionService.reloadBoundary(self._bcid)
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        return

    self.accept()


_acceptInTwoTransactions = PressureInletDialog._accept
PressureInletDialog._accept = _acceptInOneTransaction


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# VF2 (one operation per OK): the dialog's OK is ONE writing operation, boundary.fields.set with the
# total pressure, the pressure specification and the velocity treatment as its values and the
# embedded parts as groups (temperature, volume_fractions, scalars, species, turbulence), all or
# nothing. The checks run first, in the dialog's order, with the dialog's own messages, as before.
# The former one-transaction body is kept for a store the operation does not take (no project open,
# or an input widget that answered with a store write: one_operation.GroupWriter).
_acceptInOneTransactionLocal = _acceptInOneTransaction


@qasync.asyncSlot()
async def _acceptInOneOperation(self):
    import inspect
    from . import one_operation as _one
    if not _one.routable():
        return await inspect.unwrap(_acceptInOneTransactionLocal)(self)

    valid, msg = self._volumeFractionWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    valid, msg = ConditionalWidgetHelper.validateWidgets(
        self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    try:
        self._velocityTreatmentValues()     # ValueError: shown, nothing written
        if not self._temperatureWidget.appendToWriter(CoreDBWriter()):   # its own checks only (a scratch writer)
            return
        queued = _one.GroupWriter(self._bcid)
        if not await self._volumeFractionWidget.appendToWriter(queued, self._xpath + '/volumeFractions'):
            return
        if not self._scalarsWidget.appendToWriter(queued, self._xpath + '/userDefinedScalars'):
            return
        if not await self._speciesWidget.appendToWriter(queued, self._xpath + '/species'):
            return
        inputs = queued.groups()
        if inputs is None:
            return await inspect.unwrap(_acceptInOneTransactionLocal)(self)

        total = _inlets.number_text(self._ui.totalPressure.text(), self.tr("Total Pressure"))
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        values = {'total_pressure': total, 'pressure_specification': self._pressureSpecCombo.currentData(),
                  'velocity_treatment': self._velocityTreatmentCombo.currentData() or ''}
        values.update({_inlets.VELOCITY_FIELDS[leaf]: e.text() for leaf, e in self._velocityCoeffEdits.items()})
        values = _one.applicable(self._bcid, None, values)
        groups = {}
        for name, part in (('temperature', _one.temperature_of_widget(self._temperatureWidget)),
                           ('volume_fractions', inputs.get('volume_fractions')),
                           ('scalars', inputs.get('scalars')),
                           ('species', inputs.get('species')),
                           ('turbulence', _one.turbulence_values(self._turbulenceWidget))):
            if part:
                groups[name] = part
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return

    try:
        refused = _one.call('boundary.fields.set', self._bcid, values, groups)
    finally:
        RegionService.reloadBoundary(self._bcid)
    if refused:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(refused))
        return

    self.accept()


PressureInletDialog._accept = PressureInletDialog._acceptInOneOperation = _acceptInOneOperation


# ------------------------------------------------- GW.6 widget audit bc/04 (owner-approved, 2026-12-07; module tail)
# Layout only (out_D2 bc/04_pressureInlet, Fable's layout): one Pressure group (Specification method Total / Static
# first, then the value whose label follows it), an 'Inlet Velocity' group with the velocity treatment under short
# plain names (the OpenFOAM type name shown under the combo, which removes the horizontal scroll) and only its own
# direction / rotation rows, then Turbulence, Temperature and the conditional groups. Item data, objectNames, load
# and save are unchanged. Appended so no cited line moves (FF-H712).
_PressureInletDialog_init_noGW6 = PressureInletDialog.__init__

_GW6_VELOCITY_NAMES = {
    '': ('From the flux, clamped on outflow', 'pressureInletOutletVelocity'),
    'pressureInletUniformVelocity': ('Uniform, from the flux', 'pressureInletUniformVelocity'),
    'pressureDirectedInletVelocity': ('Along a direction, inflow only', 'pressureDirectedInletVelocity'),
    'pressureDirectedInletOutletVelocity': ('Along a direction, inflow and outflow',
                                            'pressureDirectedInletOutletVelocity'),
    'pressureNormalInletOutletVelocity': ('Normal to the patch, inflow and outflow',
                                          'pressureNormalInletOutletVelocity'),
    'rotatingPressureInletOutletVelocity': ('In a rotating frame', 'rotatingPressureInletOutletVelocity'),
}


def _PressureInletDialog_init_gw6(self, parent, bcid):
    _PressureInletDialog_init_noGW6(self, parent, bcid)
    from PySide6.QtCore import Qt
    from .bc_layout import mutedHint
    ui = self._ui
    vform = self._velocityForm
    group = vform.parentWidget()
    # the Total / Static choice moves to the top of Pressure, labelled as the family's method combos
    row, _ = vform.getWidgetPosition(self._pressureSpecCombo)
    taken = vform.takeRow(row)
    if taken.labelItem is not None and taken.labelItem.widget() is not None:
        taken.labelItem.widget().deleteLater()
    pform = ui.formLayout
    pform.insertRow(0, self.tr('Specification method'), self._pressureSpecCombo)
    # the rest is the Inlet Velocity group
    group.setTitle(self.tr('Inlet Velocity'))
    group.setObjectName('inletVelocityGroup')
    c = self._velocityTreatmentCombo
    for i in range(c.count()):
        name = _GW6_VELOCITY_NAMES.get(c.itemData(i) or '')
        if name:
            c.setItemText(i, self.tr(name[0]))
            c.setItemData(i, name[1], Qt.ItemDataRole.ToolTipRole)
    label = vform.labelForField(c)
    if label is not None:
        label.setText(self.tr('Velocity treatment'))
    typeName = mutedHint('', group, 'velocityTreatmentTypeName')
    vrow, _ = vform.getWidgetPosition(c)
    vform.insertRow(vrow + 1, '', typeName)

    def follow(*_):
        typeName.setText((_GW6_VELOCITY_NAMES.get(c.currentData() or '') or ('', ''))[1])
        ui.label.setText(self.tr('Static pressure (Pa)') if self._pressureSpecCombo.currentData() == 'staticPressure'
                         else self.tr('Total pressure (Pa)'))
    c.currentIndexChanged.connect(follow)
    self._pressureSpecCombo.currentIndexChanged.connect(follow)
    follow()


_PressureInletDialog_init_gw6.__wrapped__ = _PressureInletDialog_init_noGW6
PressureInletDialog.__init__ = _PressureInletDialog_init_gw6
