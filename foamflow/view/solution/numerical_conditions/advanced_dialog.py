#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit

from widgets.async_message_box import AsyncMessageBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.coredb.numerical_db import NumericalDB
from .advanced_dialog_ui import Ui_AdvancedDialog
from foamflow.commands.inputs import _steps
from foamflow.commands.numerics import advanced_rules
class AdvancedDialog(QDialog):
    RELATIVE_XPATH = '/advanced'

    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_AdvancedDialog()
        self._ui.setupUi(self)

        self._xpath = NumericalDB.NUMERICAL_CONDITIONS_XPATH + self.RELATIVE_XPATH
        self._setupPressureLimitControls()

        isEnergeOn = ModelsDB.isEnergyModelOn()

        if not isEnergeOn:
            self._ui.equationEnergy.setEnabled(False)
            # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
            # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
            # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.

        self._ui.equationUDS.setEnabled(UserDefinedScalarsDB.hasDefined()); self._ui.equationFlow.setVisible(False); self._ui.equationEnergy.setVisible(False)  # FA-RG-5, FA-RG-6

        self._ui.collateralAge.setEnabled(not GeneralDB.isTimeTransient())
        self._ui.collateralHeatTransferCoefficient.setEnabled(isEnergeOn)
        self._ui.collateralMachNumber.setEnabled(isEnergeOn)

        if WorkflowAPIFacade.instance().is_batch_running():
            self._ui.dialogContents.setEnabled(False)
            self._ui.ok.setEnabled(False)

        self._connectSignalsSlots()
        self._load()

    def _connectSignalsSlots(self):
        self._ui.ok.clicked.connect(self._accept)
        self._ui.equationEnergy.toggled.connect(self._equationEnergyToggled)
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.

    @qasync.asyncSlot()
    async def _accept(self):
        # VF1: OK saves through numerics.advanced.set, run by the command session (its events, its refusal
        # while a batch runs, one transaction for the limits and the fvModels leaves): _routedAccept at the
        # module tail. The YAML boxes are checked first (FA-A07-7); a store refusal shows the text the batch
        # writer showed. Without a project open there is no store to save to. The line count is kept.
        return await _routedAccept(self)
        #
        #
        #
        #

    def _values(self):
        """The boxes as the plain dict advanced_rules takes (its keys)."""
        # FA-RG-5: the Flow / Energy equation boxes changed no OpenFOAM 13 keyword (PIMPLE flow /
        # thermophysics on Solution Controls are the switches); they are hidden and not saved.
        ui = self._ui
        edits = self._gsolFvConstraintEdits
        values = {
            'minimum_static_temperature': ui.minimumStaticTemperature.text(),
            'maximum_static_temperature': ui.maximumStaticTemperature.text(),
            'minimum_pressure_factor': self._minimumPressureFactor.text(),
            'maximum_pressure_factor': self._maximumPressureFactor.text(),
            'maximum_viscosity_ratio': ui.maximumViscosityRatio.text(),
            'limit_pressure_min': self._limitPressureMin.text(),
            'limit_pressure_max': self._limitPressureMax.text(),
            'limit_temperature_phases': self._limitTemperaturePhases.text(),
            'bound_fields': self._boundFields.text(),
            'fixed_temperature_sources': self._fixedTemperatureSources.text(),
            'auto_limits': self._autoLimits.isChecked(),
            'equation_uds': ui.equationUDS.isChecked(),
        }
        for key, tag in advanced_rules.FV_LEAVES.items():
            if key not in values:
                values[key] = edits[tag].text()
        for key, (leaf, _label) in advanced_rules.COLLATERAL.items():
            values[key] = getattr(ui, 'collateral' + leaf[0].upper() + leaf[1:]).isChecked()
        return values

    def _fvYamlRefused(self) -> bool:
        """FA-A07-7: the YAML boxes are checked at entry; the message names the box as the window shows it."""
        names = {}
        for key in advanced_rules.FV_YAML_REQUIRED:
            edit = self._gsolFvConstraintEdits.get(advanced_rules.FV_LEAVES[key])
            label = self._ui.formLayout.labelForField(edit) if edit is not None else None
            if label is not None:
                names[key] = label.text()
        bad = advanced_rules.fv_yaml_refusal(self._values(), names, self.tr)
        self._fvYamlError = bad[2] if bad else ''
        return bad is not None

    # Declared order of the trailing fvModels leaves (advanced_rules): a created element goes there, not at the end.
    _FVMODELS_TAIL_ORDER = advanced_rules.FVMODELS_TAIL_ORDER

    def _load(self):
        db = coredb.CoreDB()
        self._ui.minimumStaticTemperature.setText(db.getValue(self._xpath + '/limits/minimumStaticTemperature'))
        self._ui.maximumStaticTemperature.setText(db.getValue(self._xpath + '/limits/maximumStaticTemperature'))
        self._minimumPressureFactor.setText(db.getValue(self._xpath + '/limits/minimumPressureFactor'))
        try:
            self._boundFields.setText(
                db.getValue('/models/fvModels/boundFields') or '')
        except LookupError:
            self._boundFields.setText('')
        self._maximumPressureFactor.setText(db.getValue(self._xpath + '/limits/maximumPressureFactor'))
        self._ui.maximumViscosityRatio.setText(db.getValue(self._xpath + '/limits/maximumViscosityRatio'))
        try:
            self._limitPressureMin.setText(db.getValue('/models/fvModels/limitPressureMin'))
        except LookupError:
            self._limitPressureMin.clear()
        try:  # GG-356: absolute limitPressure max, next to the minimum
            self._limitPressureMax.setText(
                db.getValue('/models/fvModels/limitPressureMax') or '')
        except LookupError:
            self._limitPressureMax.clear()
        try:
            self._limitTemperaturePhases.setText(
                db.getValue('/models/fvModels/limitTemperaturePhases'))
        except LookupError:
            self._limitTemperaturePhases.clear()

        from foamflow.coredb.write_switches import isOn
        self._autoLimits.setChecked(isOn(db, 'autoLimits'))
        equationEnergyOn = db.getAttribute(self._xpath + '/equations/energy', 'disabled') == 'false'
        self._ui.equationFlow.setChecked(db.getBool(self._xpath + '/equations/flow'))
        self._ui.equationEnergy.setChecked(equationEnergyOn)
        self._ui.equationUDS.setChecked(db.getBool(self._xpath + '/equations/UDS'))

        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        self._ui.collateralAge.setChecked(db.getBool(self._xpath + '/collateralFields/age'))
        self._ui.collateralHeatTransferCoefficient.setChecked(
            db.getBool(self._xpath + '/collateralFields/heatTransferCoefficient'))
        self._ui.collateralMachNumber.setChecked(db.getBool(self._xpath + '/collateralFields/machNumber'))
        self._ui.collateralQ.setChecked(db.getBool(self._xpath + '/collateralFields/q'))
        self._ui.collateralTotalPressure.setChecked(db.getBool(self._xpath + '/collateralFields/totalPressure'))
        self._ui.collateralVorticity.setChecked(db.getBool(self._xpath + '/collateralFields/vorticity'))
        self._ui.collateralWallHeatFlux.setChecked(db.getBool(self._xpath + '/collateralFields/wallHeatFlux'))
        self._ui.collateralWallShearStress.setChecked(db.getBool(self._xpath + '/collateralFields/wallShearStress'))
        self._ui.collateralWallYPlus.setChecked(db.getBool(self._xpath + '/collateralFields/wallYPlus'))
        for _tag, _edit in self._gsolFvConstraintEdits.items():  # GSOL
            try:
                _edit.setText(db.getValue('/models/fvModels/' + _tag) or '')
            except LookupError:
                _edit.clear()
        try:  # GG-542..550
            self._fixedTemperatureSources.setText(
                db.getValue('/models/fvModels/fixedTemperatureSources') or '')
        except LookupError:
            self._fixedTemperatureSources.clear()

    def _equationEnergyToggled(self, checked):
        # FF-0406: the three energy-term boxes this slot used to follow are removed (no OpenFOAM 13
        # code reads includeViscousDissipation / includeKineticEnergy / includePressureWork).
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        # FF-0406 (owner decision 2026-11-20): energy-term box code removed; kept as a comment so later lines do not move.
        pass


    def _setupPressureLimitControls(self):
        self._minimumPressureFactor = QLineEdit(self._ui.groupBox)
        self._minimumPressureFactor.setObjectName('minimumPressureFactor')
        self._maximumPressureFactor = QLineEdit(self._ui.groupBox)
        self._maximumPressureFactor.setObjectName('maximumPressureFactor')
        self._minimumPressureFactor.setToolTip(
            self.tr('OpenFOAM v13 limitPressure minFactor.'))
        self._maximumPressureFactor.setToolTip(
            self.tr('OpenFOAM v13 limitPressure maxFactor.'))

        self._ui.formLayout.insertRow(
            2, QLabel(self.tr('Minimum Pressure Factor'), self._ui.groupBox), self._minimumPressureFactor)
        self._ui.formLayout.insertRow(
            3, QLabel(self.tr('Maximum Pressure Factor'), self._ui.groupBox), self._maximumPressureFactor)

        self._limitPressureMin = QLineEdit(self._ui.groupBox)
        self._limitPressureMin.setObjectName('limitPressureMin')
        self._limitPressureMin.setToolTip(self.tr(
            'Expert absolute minimum for the OpenFOAM limitPressure fvConstraint.'))
        self._limitTemperaturePhases = QLineEdit(self._ui.groupBox)
        self._limitTemperaturePhases.setObjectName('limitTemperaturePhases')
        self._limitTemperaturePhases.setToolTip(self.tr(
            'Expert YAML list of per-phase limitTemperature constraints.'))
        self._ui.formLayout.insertRow(
            4, QLabel(self.tr('Absolute Pressure Minimum [Pa]'), self._ui.groupBox),
            self._limitPressureMin)
        # fv::bound — verified registered in OpenFOAM 13 as TypeName("bound").
        # Clips a scalar field at a minimum; ballValve and throttle both bound p
        # so the pressure solve cannot go negative in the first steps. Sits with
        # the other expert constraints it belongs to.
        self._boundFields = QLineEdit(self._ui.groupBox)
        self._boundFields.setObjectName('boundFields')
        self._boundFields.setToolTip(self.tr(
            'Expert YAML/JSON list of fv::bound constraints, e.g. '
            '[{"field": "p", "min": 100}].'))
        self._ui.formLayout.insertRow(
            5, QLabel(self.tr('Per-Phase Temperature Limits (YAML)'), self._ui.groupBox),
            self._limitTemperaturePhases)
        self._ui.formLayout.insertRow(
            6, QLabel(self.tr('Field Bounds (YAML)'), self._ui.groupBox),
            self._boundFields)
        # GG-542..550: fixedTemperature sources (sphere or zone, time window).
        from .fixed_temperature_sources_widget import FixedTemperatureSourcesWidget
        self._fixedTemperatureSources = FixedTemperatureSourcesWidget(self._ui.groupBox)
        self._ui.formLayout.insertRow(
            7, QLabel(self.tr('Fixed Temperature Sources'), self._ui.groupBox),
            self._fixedTemperatureSources)

        # GG-356 (fluid/mixerVessel2DMRF `max 1.2e5`, multiphaseEuler/hydrofoil
        # `max 1e12`): the absolute maximum of the limitPressure fvConstraint,
        # next to the absolute minimum. v13 limitPressure.C:53-58 reads both
        # absolutes, and :114-117 a lone `max`. Saved by _accept with
        # limitPressureMin.
        self._limitPressureMax = QLineEdit(self._ui.groupBox)
        self._limitPressureMax.setObjectName('limitPressureMax')
        self._limitPressureMax.setToolTip(self.tr(
            'Expert absolute maximum for the OpenFOAM limitPressure fvConstraint '
            '(empty: not written).'))
        row, _role = self._ui.formLayout.getWidgetPosition(self._limitPressureMin)
        self._ui.formLayout.insertRow(
            row + 1, QLabel(self.tr('Absolute Pressure Maximum [Pa]'), self._ui.groupBox),
            self._limitPressureMax)

        # GSOL (SMC-032/033, MA-075): further fvConstraints entries, all empty
        # = not written; stored as the trailing fvModels leaves.
        self._gsolFvConstraintEdits = {}
        for _tag, _label, _tip in (
                ('limitMagFields', self.tr('Magnitude Limits (YAML)'),
                 self.tr('limitMag constraints: [{field: U, max: 50}]. Both keys are required.')),
                ('patchMeanVelocityForces', self.tr('Patch Mean Velocity Forces (YAML)'),
                 self.tr('patchMeanVelocityForce: [{patch: inlet, Ubar: [1, 0, 0], relaxation: 1}]. '
                         'patch is required.')),
                ('limitPressureName', self.tr('Limited Pressure Field'),
                 self.tr('Name of the pressure field limitPressure acts on (empty: p).')),
                ('limitPressureMaxFactor', self.tr('Max Factor With Absolute Minimum'),
                 self.tr('Written as maxFactor beside the absolute pressure minimum.')),
                ('zeroDimensionalPressureName', self.tr('0-D Fixed Pressure: p Field'),
                 self.tr('Pressure field name of zeroDimensionalFixedPressure (empty: p).')),
                ('zeroDimensionalDensityName', self.tr('0-D Fixed Pressure: rho Field'),
                 self.tr('Density field name of zeroDimensionalFixedPressure (empty: rho).')),
                ('meanVelocityForceFieldName', self.tr('Mean Velocity Force: U Field'),
                 self.tr('Velocity field name of meanVelocityForce (empty: U).'))):
            _edit = QLineEdit(self._ui.groupBox)
            _edit.setObjectName(_tag)
            _edit.setToolTip(_tip)
            self._ui.formLayout.addRow(QLabel(_label, self._ui.groupBox), _edit)
            self._gsolFvConstraintEdits[_tag] = _edit

        # R2-fix5 SW (GG-161/174/254/137): switch for the auto limitp / limitT
        # in system/fvConstraints (default on = today's output).
        from PySide6.QtWidgets import QCheckBox
        self._autoLimits = QCheckBox(self.tr('Write automatic limitPressure / limitTemperature'),
                                     self._ui.groupBox)
        self._autoLimits.setObjectName('autoLimits')
        self._autoLimits.setChecked(True)
        self._autoLimits.setToolTip(self.tr(
            'Untick to omit the limitp and limitT constraints FoamFlow adds to '
            'system/fvConstraints from the limits above. Expert entries (absolute '
            'minimum/maximum, per-phase limits) are still written.'))
        row, _role = self._ui.formLayout.getWidgetPosition(self._minimumPressureFactor)
        self._ui.formLayout.insertRow(row, self._autoLimits)


async def _routedAccept(self):
    """OK of the Advanced dialog (VF1): the YAML boxes are checked as the window shows them (FA-A07-7,
    the message names the box by its label), then numerics.advanced.set stores every box and the expert
    fvModels leaves (advanced_rules.steps, then apply_fv_models) in the command's transaction."""
    from foamflow.commands import CommandError, ValidationFailed
    from foamflow.commands.numerics import window_vf1 as route
    if not route.routed():          # no project open: there is no store to save to
        return
    if self._fvYamlRefused():
        await AsyncMessageBox().information(self, self.tr("Input Error"), self._fvYamlError)
        return
    try:
        route.call('numerics.advanced.set', self._values())
    except ValidationFailed as e:
        await AsyncMessageBox().information(self, self.tr("Input Error"), route.writer_text(e))
        return
    except CommandError as e:
        await AsyncMessageBox().information(self, self.tr("Input Error"), e.message)
        return
    self.accept()


# ----------------------------------------------------------------------------- FF-0406
# The Flow / Energy boxes under Equations are shown and saved: they are the OpenFOAM 13
# PIMPLE/SIMPLE `flow` / `thermophysics` switches (advanced_rules.SOLVE has the v13
# citations). The load shows the stored switches (ticked unless 'no') and keeps a box
# disabled where the rules say so; OK sends both through numerics.advanced.set (the same
# operation as the API). After OK the Numerical Conditions page's Solve Flow / Solve
# Thermophysics combos are set to what the store now holds, so the page's save does not
# write its older value back. The three energy-term boxes stay as they were (hidden).
from PySide6.QtCore import QT_TRANSLATE_NOOP  # noqa: E402

_SOLVE_BOXES = {'solve_flow': 'equationFlow', 'solve_energy': 'equationEnergy'}
_SOLVE_TIPS = {
    'solve_flow': QT_TRANSLATE_NOOP('AdvancedDialog',
                                    'OpenFOAM 13 PIMPLE/SIMPLE "flow" switch. Untick to freeze the flow: '
                                    'momentum and pressure are not solved (written as flow no).'),
    'solve_energy': QT_TRANSLATE_NOOP('AdvancedDialog',
                                      'OpenFOAM 13 PIMPLE/SIMPLE "thermophysics" switch. Untick to freeze the '
                                      'energy and species solution (written as thermophysics no).'),
}
_SOLVE_OFF = QT_TRANSLATE_NOOP('AdvancedDialog',
                               'Not offered on this case: OpenFOAM 13 reads it on a PIMPLE-loop case that is '
                               'not a structural solid (Energy also needs the energy model on).')
_load_without_solve = AdvancedDialog._load
_values_without_solve = AdvancedDialog._values
_routedAccept_without_page_sync = _routedAccept


def _load_with_solve(self):
    from PySide6.QtCore import QSignalBlocker
    _load_without_solve(self)
    db = coredb.CoreDB()
    checked = advanced_rules.solve_read(db)
    enabled = advanced_rules.solve_editable(db)
    for key, name in _SOLVE_BOXES.items():
        box = getattr(self._ui, name)
        box.setVisible(True)
        blocker = QSignalBlocker(box)       # the hidden energy-term boxes are left as they were
        box.setChecked(bool(checked[key]))
        del blocker
        box.setEnabled(bool(enabled[key]))
        tip = self.tr(_SOLVE_TIPS[key])
        box.setToolTip(tip if enabled[key] else tip + '\n' + self.tr(_SOLVE_OFF))


def _values_with_solve(self):
    values = _values_without_solve(self)
    for key, name in _SOLVE_BOXES.items():
        values[key] = getattr(self._ui, name).isChecked()
    return values


def _syncPageCombos(dialog) -> None:
    combos = getattr(dialog.parent(), '_solutionControlCombos', None)
    if not combos:
        return
    db = coredb.CoreDB()
    for leaf in ('flow', 'thermophysics'):
        combo = combos.get(leaf)
        if combo is None:
            continue
        index = combo.findData(advanced_rules._stored_switch(db, leaf))
        if index >= 0:
            combo.setCurrentIndex(index)


async def _routedAccept(self):     # noqa: F811
    await _routedAccept_without_page_sync(self)
    if self.result() == QDialog.DialogCode.Accepted:
        _syncPageCombos(self)


_load_with_solve.__wrapped__ = _load_without_solve
_values_with_solve.__wrapped__ = _values_without_solve
_routedAccept.__wrapped__ = _routedAccept_without_page_sync
AdvancedDialog._load = _load_with_solve
AdvancedDialog._values = _values_with_solve


# ---- GW.6 (widget decision solution/06, 2026-12-07) ------------------------------------------------
# The 17-row Limits list is split over three tabs at the present width:
#   Limits:      the automatic limitPressure / limitTemperature switch; Temperature (minimum and
#                maximum static, per-phase YAML); Pressure (all six pressure rows, including the
#                limited pressure field and the max factor with an absolute minimum); Turbulence
#                (maximum viscosity ratio).
#   Constraints: the Fixed Temperature Sources table at full tab width; Field limits (bounds,
#                magnitude limits); Mean velocity force (U field, patch mean velocity forces);
#                0-D fixed pressure (p field, rho field).
#   Equations & Output Fields: Equations, then Collateral Fields in three columns with the note.
# The same widgets (same objectNames, same labels) move; nothing is removed, the load and OK read
# them as before. Field-name defaults show as placeholders ('empty: p'). Equation switches and
# collateral fields refused on this case stay greyed with their reason tooltip. The YAML refusal
# names a box by its label, looked up in the new forms. Code added at the module tail so no line
# the register cites moves.
class _LabelIndex:
    """Stands in for the old single form layout where the dialog asks for a box's label."""

    def __init__(self, labels):
        self._labels = labels

    def labelForField(self, field):
        return self._labels.get(field)


def _AdvancedDialog_init_gw6(self, parent):
    _AdvancedDialog_init_gw6.__wrapped__(self, parent)
    from PySide6.QtWidgets import QFormLayout, QGridLayout, QGroupBox, QTabWidget, QVBoxLayout, QWidget
    ui = self._ui
    old = ui.formLayout
    edits = self._gsolFvConstraintEdits
    labels = {}

    def take(field):
        label = old.labelForField(field)
        if label is not None:
            old.removeWidget(label)
            labels[field] = label
        old.removeWidget(field)
        return label, field

    def group(title, name, fields, parentWidget):
        box = QGroupBox(title, parentWidget)
        box.setObjectName(name)
        form = QFormLayout(box)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        for field in fields:
            label, field = take(field)
            if label is None:
                form.addRow(field)
            else:
                form.addRow(label, field)
        return box

    tabs = QTabWidget(ui.dialogContents)
    tabs.setObjectName('advancedTabs')

    limitsTab = QWidget(tabs)
    limitsTab.setObjectName('limitsTab')
    limitsLayout = QVBoxLayout(limitsTab)
    old.removeWidget(self._autoLimits)
    limitsLayout.addWidget(self._autoLimits)
    limitsLayout.addWidget(group(self.tr('Temperature'), 'temperatureLimits',
                                 (ui.minimumStaticTemperature, ui.maximumStaticTemperature,
                                  self._limitTemperaturePhases), limitsTab))
    limitsLayout.addWidget(group(self.tr('Pressure'), 'pressureLimits',
                                 (self._minimumPressureFactor, self._maximumPressureFactor,
                                  self._limitPressureMin, self._limitPressureMax,
                                  edits['limitPressureName'], edits['limitPressureMaxFactor']), limitsTab))
    limitsLayout.addWidget(group(self.tr('Turbulence'), 'turbulenceLimits',
                                 (ui.maximumViscosityRatio,), limitsTab))
    limitsLayout.addStretch(1)

    constraintsTab = QWidget(tabs)
    constraintsTab.setObjectName('constraintsTab')
    constraintsLayout = QVBoxLayout(constraintsTab)
    fixedBox = QGroupBox(constraintsTab)
    fixedBox.setObjectName('fixedTemperatureSourcesGroup')
    fixedLayout = QVBoxLayout(fixedBox)
    label, field = take(self._fixedTemperatureSources)
    fixedBox.setTitle(label.text() if label is not None else self.tr('Fixed Temperature Sources'))
    if label is not None:
        label.hide()            # the group title says it; the label stays the YAML refusal's name
    fixedLayout.addWidget(field)
    constraintsLayout.addWidget(fixedBox, 1)
    # all five columns in the tab's width: the long zone-geometry header is shortened, the full
    # text is its tooltip (the cells and what they hold are unchanged)
    from PySide6.QtCore import Qt as _Qt
    table = field.findChild(QWidget, 'fixedTemperatureSourcesTable')
    header = table.horizontalHeaderItem(2) if table is not None else None
    if header is not None:
        header.setToolTip(header.text())
        header.setText(self.tr('Zone geometry'))
        table.resizeColumnsToContents()
        table.setHorizontalScrollBarPolicy(_Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    constraintsLayout.addWidget(group(self.tr('Field limits'), 'fieldLimits',
                                      (self._boundFields, edits['limitMagFields']), constraintsTab))
    constraintsLayout.addWidget(group(self.tr('Mean velocity force'), 'meanVelocityForce',
                                      (edits['meanVelocityForceFieldName'], edits['patchMeanVelocityForces']),
                                      constraintsTab))
    constraintsLayout.addWidget(group(self.tr('0-D fixed pressure'), 'zeroDimensionalFixedPressure',
                                      (edits['zeroDimensionalPressureName'], edits['zeroDimensionalDensityName']),
                                      constraintsTab))

    equationsTab = QWidget(tabs)
    equationsTab.setObjectName('equationsOutputTab')
    equationsLayout = QVBoxLayout(equationsTab)
    contents = ui.dialogContents.layout()
    for box in (ui.groupBox_2, ui.groupBox_3):
        contents.removeWidget(box)
        equationsLayout.addWidget(box)
    collateral = ui.groupBox_3.layout()
    from foamflow.view.widgets.layout_items import widgetAt; boxes = [widgetAt(collateral, i) for i in range(collateral.count())]  # noqa: E702 (layout_items, no bare itemAt)
    checks = [w for w in boxes if w is not None and w is not ui.label_4]
    for w in checks + [ui.label_4]:
        collateral.removeWidget(w)
    grid = QGridLayout()
    for i, check in enumerate(checks):
        grid.addWidget(check, i // 3, i % 3)
    collateral.addLayout(grid)
    collateral.addWidget(ui.label_4)
    equationsLayout.addStretch(1)

    tabs.addTab(limitsTab, self.tr('Limits'))
    tabs.addTab(constraintsTab, self.tr('Constraints'))
    tabs.addTab(equationsTab, self.tr('Equations && Output Fields'))
    contents.removeWidget(ui.groupBox)
    ui.groupBox.hide()          # emptied; its rows live in the tabs now
    contents.insertWidget(0, tabs)

    for tag, text in (('limitPressureName', 'empty: p'), ('zeroDimensionalPressureName', 'empty: p'),
                      ('zeroDimensionalDensityName', 'empty: rho'),
                      ('meanVelocityForceFieldName', 'empty: U')):
        edits[tag].setPlaceholderText(self.tr(text))
    ui.formLayout = _LabelIndex(labels)
    self.setMinimumWidth(0)
    self.resize(max(self.width(), 560), max(self.height(), 560))


def _installAdvancedTabs(cls):
    import functools
    functools.update_wrapper(_AdvancedDialog_init_gw6, cls.__init__, assigned=(), updated=())
    cls.__init__ = _AdvancedDialog_init_gw6


_installAdvancedTabs(AdvancedDialog)


# FF-0969 (2026-12-12): in a case with several regions each entry of the four constraint lists names its region
# (``region:``); the boxes' tooltips say so and name the regions. A single-region case shows them as before.
def _offerListRegions(self):
    from foamflow.commands.numerics.fixed_temperature import case_regions
    regions = case_regions()
    if not regions:
        return
    note = self.tr('This case has several regions ({0}): every entry names the region it acts in, e.g. region: {1}. '
                   'It is written to system/<region>/fvConstraints of that region only.').format(
        ', '.join(regions), regions[0])
    for box in (self._limitTemperaturePhases, self._boundFields, self._gsolFvConstraintEdits['limitMagFields'],
                self._gsolFvConstraintEdits['patchMeanVelocityForces']):
        box.setToolTip(f'{box.toolTip()}\n{note}' if box.toolTip() else note)


_AdvancedDialog_init_without_list_regions = AdvancedDialog.__init__


def _AdvancedDialog_init_list_regions(self, *args, **kwargs):
    _AdvancedDialog_init_without_list_regions(self, *args, **kwargs)
    _offerListRegions(self)


_AdvancedDialog_init_list_regions.__wrapped__ = _AdvancedDialog_init_without_list_regions
AdvancedDialog.__init__ = _AdvancedDialog_init_list_regions
