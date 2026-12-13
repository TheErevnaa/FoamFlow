#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""D9 GAP-V03-58: the Wave patch dialog.

The wave train itself is constant/waveProperties. Per patch there are two
grouped blocks:
  * Phase Fractions: the tutorials' waveAlpha (default) or one value above and
    one below the wave for each phase (waveInletOutlet), multiphase only;
  * User-defined Scalars: one value above and one below the wave per scalar.
Writer: foamflow.openfoam.boundary_conditions.wave_inlet_outlet. The checks
and the save are the rules of foamflow.commands.boundary.wave (the command
``boundary.fields.set`` runs the same).
"""
import qasync
from PySide6.QtWidgets import (QComboBox, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QVBoxLayout, QWidget)

from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.libdb import ValueException, dbErrorToMessage, DocumentInvalid
from foamflow.coredb.material_db import MaterialDB
from foamflow.commands.boundary import _bsteps, turbulence as _turbulenceRules, wave as _rules
from foamflow.openfoam.boundary_conditions import wave_inlet_outlet as wio
from foamflow.view.widgets.resizable_dialog import ResizableDialog


def _phases(rname):
    return _rules.phases(rname)


def _scalars(rname):
    return _rules.scalars(rname)


def _liquid(rname, mid) -> bool:
    """The phase setWaves fills (setWavesAlpha, default alpha.water)."""
    return _rules.liquid(rname, mid)


class WaveDialog(ResizableDialog):
    @staticmethod
    def hasContent(bcid) -> bool:
        rname = BoundaryDB.getBoundaryRegion(bcid)
        return bool(_phases(rname) or _scalars(rname) or _turbulenceRules.model_of())  # PF-10

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)
        self._rname = BoundaryDB.getBoundaryRegion(bcid)
        self.setWindowTitle(self.tr('Wave'))
        self.setMinimumSize(460, 160)
        self._phaseRows = {}    # mid -> (above, below, name)
        self._scalarRows = {}   # scalarID -> (above, below, name)

        layout = QVBoxLayout(self)

        self._phaseGroup = QGroupBox(self.tr('Phase Fractions at the Wave'), self)
        self._phaseGroup.setObjectName('wavePhaseFractions')
        form = QFormLayout(self._phaseGroup)
        self._mode = QComboBox(self._phaseGroup)
        self._mode.setObjectName('wavePhaseFractionMode')
        self._mode.addItem(self.tr('From the wave profile (waveAlpha)'), wio.WAVE_ALPHA)
        self._mode.addItem(self.tr('Values above / below the wave (waveInletOutlet)'), wio.INLET_OUTLET)
        form.addRow(self.tr('Phase Fraction'), self._mode)
        for mid in _phases(self._rname):
            name = MaterialDB.getName(mid)
            self._phaseRows[mid] = self._row(form, name, f'wavePhase_{mid}')
        self._phaseGroup.setVisible(bool(self._phaseRows))
        layout.addWidget(self._phaseGroup)

        self._scalarGroup = QGroupBox(self.tr('User-defined Scalars at the Wave'), self)
        self._scalarGroup.setObjectName('waveScalars')
        sform = QFormLayout(self._scalarGroup)
        for sid, name in _scalars(self._rname):
            self._scalarRows[sid] = self._row(sform, name, f'waveScalar_{sid}')
        self._scalarGroup.setVisible(bool(self._scalarRows))
        layout.addWidget(self._scalarGroup)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._mode.currentIndexChanged.connect(self._updateEnabled)
        self._load()

    def _row(self, form, name, objectName):
        holder = QWidget(self)
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        above = QLineEdit('0', holder)
        below = QLineEdit('0', holder)
        above.setObjectName(objectName + '_above')
        below.setObjectName(objectName + '_below')
        hl.addWidget(QLabel(self.tr('Above'), holder))
        hl.addWidget(above)
        hl.addWidget(QLabel(self.tr('Below'), holder))
        hl.addWidget(below)
        form.addRow(name, holder)
        return above, below, name

    def _updateEnabled(self):
        on = self._mode.currentData() == wio.INLET_OUTLET
        for above, below, _ in self._phaseRows.values():
            above.setEnabled(on)
            below.setEnabled(on)

    def _load(self):
        db = coredb.CoreDB()
        self._mode.setCurrentIndex(max(0, self._mode.findData(wio.phase_mode(db, self._xpath))))
        for mid, (above, below, _) in self._phaseRows.items():
            values = wio.phase_values(db, self._xpath, mid)
            if values is None:  # liquid below the wave, gas above
                values = ('0', '1') if _liquid(self._rname, mid) else ('1', '0')
            above.setText(values[0])
            below.setText(values[1])
        for sid, (above, below, _) in self._scalarRows.items():
            values = wio.scalar_values(db, self._xpath, sid)
            if values is None:
                p = f'{self._xpath}/userDefinedScalars/scalar[scalarID="{sid}"]/value'
                v = db.getValue(p) if db.exists(p) else '0'
                values = (v, v)
            above.setText(values[0])
            below.setText(values[1])
        self._updateEnabled()

    def _values(self):
        """The rows as the rule takes them: {'phases_above': {mid: text}, ...}."""
        out = {}
        for stem, rows in (('phases', self._phaseRows), ('scalars', self._scalarRows)):
            out[stem + '_above'] = {key: above.text() for key, (above, _b, _n) in rows.items()}
            out[stem + '_below'] = {key: below.text() for key, (_a, below, _n) in rows.items()}
        return out

    @qasync.asyncSlot()
    async def _accept(self):
        labels = {'above': self.tr('{0} above the wave'), 'below': self.tr('{0} below the wave'),
                  'range': self.tr('A phase fraction must be between 0 and 1.')}
        try:
            phases, scalars = _rules.values_of({k: n for k, (_a, _b, n) in self._phaseRows.items()},
                                               {k: n for k, (_a, _b, n) in self._scalarRows.items()},
                                               self._values(), labels)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return
        try:
            _bsteps.apply_now(_rules.steps(coredb.CoreDB(), self._xpath, self._mode.currentData(), phases, scalars))
            self.accept()
        except (ValueException, DocumentInvalid) as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# One code path: the OK runs the dialog's check with its own texts, as before, then ONE writing
# operation, boundary.fields.set (table wave) with the mode and the rows; the phase rows go only with
# mode inletOutlet (the operation's field rule, as the dialog greys them). The former body stays for
# a store the operation does not take (no project open). The OK shows the warnings the operation
# answers (a phase fraction outside 0..1, which v13 runs with).
_acceptByStepsLocal = WaveDialog._accept


@qasync.asyncSlot()
async def _acceptByOperation(self):
    import inspect
    from . import one_operation as _one
    if not _one.routable():
        return await inspect.unwrap(_acceptByStepsLocal)(self)
    labels = {'above': self.tr('{0} above the wave'), 'below': self.tr('{0} below the wave')}
    try:
        _rules.values_of({k: n for k, (_a, _b, n) in self._phaseRows.items()},
                         {k: n for k, (_a, _b, n) in self._scalarRows.items()}, self._values(), labels)
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return
    values = _one.applicable(self._bcid, None, {'mode': self._mode.currentData(), **self._values()})
    refused = _one.call('boundary.fields.set', self._bcid, values, {})
    if refused:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(refused))
        return
    self.accept()
    await _one.show_warnings(self)


WaveDialog._accept = _acceptByOperation


# ------------------------------------------------------- GW.6 lane B (widget audit bc/12, owner 2026-12-07; module tail)
# A muted note that the wave train is set in waveProperties; the phase and scalar rows as tables with one header
# row (Phase | Above | Below) instead of 'Above' / 'Below' on every row; the phase table hidden (not greyed) while
# the mode is 'From the wave profile' (the phase rows are not sent then: the operation's field rule); an
# empty-state line when the region has neither phases nor user-defined scalars. The edits keep their
# objectNames, values, load and save.
_WaveDialog_init_before_gw6 = WaveDialog.__init__


def _gw6Table(self, form, rows, header, objectName):
    from PySide6.QtWidgets import QGridLayout
    table = QWidget(form.parentWidget())
    table.setObjectName(objectName)
    grid = QGridLayout(table)
    grid.setContentsMargins(0, 0, 0, 0)
    for col, text in enumerate((header, self.tr('Above'), self.tr('Below'))):
        h = QLabel(f'<b>{text}</b>', table)
        grid.addWidget(h, 0, col)
    for r, (above, below, name) in enumerate(rows.values(), 1):
        holder = above.parentWidget()
        form.takeRow(holder)
        grid.addWidget(QLabel(name, table), r, 0)
        above.setParent(table)
        below.setParent(table)
        grid.addWidget(above, r, 1)
        grid.addWidget(below, r, 2)
        holder.hide()
        holder.deleteLater()
    grid.setColumnStretch(1, 1)
    grid.setColumnStretch(2, 1)
    form.addRow(table)
    return table


def _WaveDialog_init_gw6(self, parent, bcid):
    from .bc_layout import mutedHint
    _WaveDialog_init_before_gw6(self, parent, bcid)
    layout = self.layout()
    note = mutedHint(self.tr('The wave train (type, height, length) is set in waveProperties, not here. '
                             'This patch sets its values above and below the wave and, with a turbulence model, its turbulence.'),
                     self, 'waveNote')
    layout.insertWidget(0, note)
    form = self._phaseGroup.layout()
    label = form.labelForField(self._mode)
    if label is not None:
        label.setText(self.tr('Phase fraction mode'))
    self._phaseTable = _gw6Table(self, form, self._phaseRows, self.tr('Phase'), 'wavePhaseTable')
    self._scalarTable = _gw6Table(self, self._scalarGroup.layout(), self._scalarRows, self.tr('Scalar'),
                                  'waveScalarTable')
    self._emptyNote = mutedHint(self.tr('This region has no phases, no user-defined scalars and no turbulence model: there is '
                                        'nothing to set on a wave patch.'), self, 'waveEmptyNote')
    self._emptyNote.setVisible(not self._phaseRows and not self._scalarRows)
    layout.insertWidget(layout.count() - 1, self._emptyNote)
    self._updateEnabled()


def _WaveDialog_updateEnabled_gw6(self):
    on = self._mode.currentData() == wio.INLET_OUTLET
    for above, below, _ in self._phaseRows.values():
        above.setEnabled(on)
        below.setEnabled(on)
    table = getattr(self, '_phaseTable', None)
    if table is not None:
        table.setVisible(on)


_WaveDialog_init_gw6.__wrapped__ = _WaveDialog_init_before_gw6
WaveDialog.__init__ = _WaveDialog_init_gw6
WaveDialog._updateEnabled = _WaveDialog_updateEnabled_gw6


# ------------------------------------------------------- GW.7 PF-10 (gw7-pf, 2026-12-11; module tail)
# The turbulence values of the wave patch: the block the velocity inlet and pressure outlet dialogs embed
# (ConditionalWidgetHelper.turbulenceWidget: k-epsilon, k-omega / transition SST, Spalart-Allmaras or the LES
# k-equation models; none otherwise), read from and saved to <patch>/turbulence. v13 incompressibleFluid/
# waveSubSurface holds k and epsilon there as inletOutlet with their own inlet values. The OK stays one writing
# operation: boundary.fields.set with the wave values (phases or scalars present) and group turbulence.
_WaveDialog_init_before_pf10 = WaveDialog.__init__
_acceptByOperation_before_pf10 = WaveDialog._accept


def _WaveDialog_init_pf10(self, parent, bcid):
    from PySide6.QtWidgets import QVBoxLayout as _QVBoxLayout
    from .conditional_widget_helper import ConditionalWidgetHelper
    _WaveDialog_init_before_pf10(self, parent, bcid)
    holder = _QVBoxLayout()
    holder.setContentsMargins(0, 0, 0, 0)
    self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, holder)
    self._turbulenceWidget.load()
    layout = self.layout()
    layout.insertLayout(layout.count() - 2, holder)      # above the empty-state note and the buttons
    if self._turbulenceWidget.on():
        self._emptyNote.setVisible(False)


@qasync.asyncSlot()
async def _accept_pf10(self):
    import inspect
    from foamflow.coredb.coredb_writer import CoreDBWriter
    from . import one_operation as _one
    if not self._turbulenceWidget.on():
        return await inspect.unwrap(_acceptByOperation_before_pf10)(self)
    valid, msg = self._turbulenceWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return
    if not _one.routable():                              # no project open: the former body, then the block
        writer = CoreDBWriter()
        if not self._turbulenceWidget.appendToWriter(writer):
            return
        try:
            _bsteps.apply_now([_bsteps.writer(writer)])  # the local OK's steps, through boundary.window.save
        except (ValueError, DocumentInvalid) as e:       # ValueError: the writer's own text of the refused value
            await AsyncMessageBox().information(
                self, self.tr('Input Error'), str(e) if isinstance(e, ValueError) else dbErrorToMessage(e))
            return
        return await inspect.unwrap(_acceptByStepsLocal)(self)
    labels = {'above': self.tr('{0} above the wave'), 'below': self.tr('{0} below the wave')}
    values = {}
    try:
        if self._phaseRows or self._scalarRows:
            _rules.values_of({k: n for k, (_a, _b, n) in self._phaseRows.items()},
                             {k: n for k, (_a, _b, n) in self._scalarRows.items()}, self._values(), labels)
            values = _one.applicable(self._bcid, None, {'mode': self._mode.currentData(), **self._values()})
        if not self._turbulenceWidget.appendToWriter(CoreDBWriter()):     # its own checks only (a scratch writer)
            return
        self._turbulenceWidget.data()                    # the k-omega widget's refusal raises here
        groups = {'turbulence': _one.turbulence_values(self._turbulenceWidget)}
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return
    refused = _one.call('boundary.fields.set', self._bcid, values, groups)
    if refused:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(refused))
        return
    self.accept()
    await _one.show_warnings(self)


_WaveDialog_init_pf10.__wrapped__ = _WaveDialog_init_before_pf10
WaveDialog.__init__ = _WaveDialog_init_pf10
WaveDialog._accept = WaveDialog._accept_pf10 = _accept_pf10
