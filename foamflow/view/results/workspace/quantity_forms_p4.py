# -*- coding: utf-8 -*-
"""Phase 4 (rep) rows of the Quantities inline forms.

Each row edits a definition option the compute path reads
(``services/results_api/_quantity_p4``):

* Surface  Report type + "Standard deviation" (REP-04) and "Heat-transfer
           rate (W)" (REP-07); "Combine": Total | Drop (first − second)
           (REP-10, shown when two surfaces are picked).
* Volume   Report type + "Standard deviation" (REP-04).
* Force    "Rotating zone" (an MRF zone fills the axis, origin and speed),
           "Rotation axis", "Speed [rpm]" -> torque and power rows (REP-23).
* Force / Surface / Volume / Point / Flux  "Time": Latest | At time | Range
           with the written times (REP-15).
* Export   "Auto-save" after every Compute, its file and mode (REP-16).
"""
from __future__ import annotations

import logging

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from foamflow.services.results_api import _quantity_p4 as p4
from foamflow.view.results.reports import quantity_compute as qc
from foamflow.view.results.workspace import quantity_forms as forms
from foamflow.view.results.workspace.quantity_forms import QuantityForm, Row, _choices

logger = logging.getLogger(__name__)

TORQUE_KEYS = ('torqueAxisX', 'torqueAxisY', 'torqueAxisZ')
forms.OPTIONAL_NUMBERS = frozenset(forms.OPTIONAL_NUMBERS | set(TORQUE_KEYS) | {'rotationSpeed'})

TIME_MODES = [('latest', 'Latest'), ('time', 'At time'), ('range', 'Range')]
COMBINE = [('total', 'Total'), ('difference', 'Drop (first − second)')]
AUTO_SAVE_MODES = [('overwrite', 'Overwrite'), ('append', 'Append rows')]
EXTRA_SURFACE_TYPES = [(p4.STD_DEV, 'Standard deviation'), (p4.HEAT_RATE, 'Heat-transfer rate (W)')]
EXTRA_VOLUME_TYPES = [(p4.STD_DEV, 'Standard deviation')]


def _withExtraTypes(base, extra):
    def options():
        refused = qc.energyRefusedKeys()      # FA-RR1-5: no heat-transfer rate without energy
        return list(base()) + [item for item in extra if item[0] not in refused]
    return options


def timeRows() -> list:
    return [
        Row('Time', 'seg', 'timeMode', options=TIME_MODES),
        Row('At', 'trange', 'timeValue', keys=('timeValue',), options=p4.timeItems,
            cond=lambda d: d.get('timeMode') == 'time'),
        Row('From · to', 'trange', 'timeRange', keys=('timeFrom', 'timeTo'), options=p4.timeItems,
            cond=lambda d: d.get('timeMode') == 'range'),
    ]


def _twoOrMoreSurfaces(d) -> bool:
    if d.get('reportType') == 'flowSplit':      # AK P303: four flows per surface; no drop between two
        return False
    return len(qc.words(d.get('surfaces'))) >= 2 or d.get('combine') == 'difference'


def _noField(d) -> bool:
    return d.get('reportType') in ('massFlowRate', 'volumeFlowRate', p4.HEAT_RATE, 'flowSplit')  # AK P303: the flux


def _mrfItems():
    try:
        return [('', 'None (enter the axis)')] + [(c, t) for c, t, *_rest in p4.mrfZones()]
    except Exception:
        logger.debug('quantities: MRF zones unavailable', exc_info=True)
        return [('', 'None (enter the axis)')]


def _extend(kind, change):
    base = forms.SPECS[kind]

    def spec():
        rows = base()
        change(rows)
        return rows
    forms.SPECS[kind] = spec


def _surface(rows):
    for row in rows:
        if row.key == 'reportType':
            row.options = _withExtraTypes(row.options, EXTRA_SURFACE_TYPES)
        elif row.key == 'field':
            row.disabled = _noField
    at = next((i for i, r in enumerate(rows) if r.key == 'perSurface'), len(rows) - 1) + 1
    rows.insert(at, Row('Combine', 'seg', 'combine', options=COMBINE, cond=_twoOrMoreSurfaces))
    rows.extend(timeRows())


def _volume(rows):
    for row in rows:
        if row.key == 'reportType':
            row.options = _withExtraTypes(row.options, EXTRA_VOLUME_TYPES)
    rows.extend(timeRows())


def _force(rows):
    at = next((i for i, r in enumerate(rows) if r.key == 'boundaries'), len(rows))
    rows[at:at] = [
        Row('Rotating zone', 'mrf', 'rotatingZone', options=_mrfItems),
        Row('Rotation axis', 'v', keys=TORQUE_KEYS, placeholder='none'),
        Row('Speed', 'n', 'rotationSpeed', unit='rpm'),
    ]
    rows.extend(timeRows())


_extend('surface', _surface)
_extend('volume', _volume)
_extend('force', _force)
_extend('point', lambda rows: rows.extend(timeRows()))
_extend('flux', lambda rows: rows.extend(timeRows()))

_exportSpecBase = forms.EXPORT_SPEC


def _autoSave(d) -> bool:
    return qc.flag(d.get('autoSave'), False)


def exportSpec(kind=None):
    return list(_exportSpecBase(kind)) + [
        Row('Auto-save', 'c', 'autoSave', caption='Write this table to a file after every Compute'),
        Row('File', 't', 'autoSavePath', placeholder='postProcessing/reports/<name>.<format> in the case',
            cond=_autoSave),
        Row('Mode', 'seg', 'autoSaveMode', options=AUTO_SAVE_MODES, cond=_autoSave),
    ]


forms.EXPORT_SPEC = exportSpec


# ---- custom row types ------------------------------------------------------ #
def _trange(self, row: Row):
    """Combos of the written times (one: a time; two: first and last).  While
    the row is shown an empty one defaults to the latest time (one) or to the
    first / last written time (two); a hidden row writes nothing.  FF-0824: with
    two, a range that starts after it ends shows the refusal text under the combos
    (Compute still refuses it; nothing is clamped)."""
    box = QWidget()
    outer = QVBoxLayout(box)
    outer.setContentsMargins(0, 0, 0, 0)
    line = QWidget()
    lay = QHBoxLayout(line)
    lay.setContentsMargins(0, 0, 0, 0)
    outer.addWidget(line)
    hint = QLabel()
    hint.setObjectName(self._name(row.key) + 'Hint')
    hint.setWordWrap(True)
    hint.setProperty('severity', 'warning')
    hint.hide()
    outer.addWidget(hint)
    combos = []
    for key in row.keys:
        c = QComboBox()
        c.setObjectName(self._name(key))
        c.activated.connect(lambda i, k=key, w=c: self.set(k, str(w.itemData(i))))
        lay.addWidget(c, 1)
        combos.append((key, c))
        if key != row.keys[-1]:
            lay.addWidget(QLabel('…'))

    def sync():
        items = _choices(row.options)
        for n, (key, c) in enumerate(combos):
            c.blockSignals(True)
            c.clear()
            for value, text in items:
                c.addItem(text, value)
            i = c.findData(str(self.data.get(key, '')))
            shown = row.cond is None or bool(row.cond(self.data))
            if i < 0 and items and shown:
                i = len(items) - 1 if n == len(combos) - 1 else 0
                self.data[key] = str(items[i][0])
            c.setCurrentIndex(i)
            c.blockSignals(False)
        problem = (p4.rangeOrderProblem(*(self.data.get(k) for k in row.keys))
                   if len(row.keys) == 2 else None)
        hint.setText(problem or '')
        hint.setVisible(bool(problem))
    self._add(row, box, sync)


def _mrf(self, row: Row):
    """Rotating zone: picking an MRF zone fills the rotation axis, the centre of
    rotation (its origin) and the speed; 'None' leaves them for entry."""
    combo = QComboBox()
    combo.setObjectName(self._name(row.key))

    def picked(i):
        czid = str(combo.itemData(i) or '')
        self.data[row.key] = czid
        for c, _t, origin, axis, rpm in (p4.mrfZones() if czid else ()):
            if c == czid:
                for k, v in zip(TORQUE_KEYS, axis):
                    self.data[k] = qc.fmt(float(v))
                for k, v in zip(('centerX', 'centerY', 'centerZ'), origin):
                    self.data[k] = qc.fmt(float(v))
                self.data['rotationSpeed'] = qc.fmt(float(rpm))
        self.set(row.key, czid)
    combo.activated.connect(picked)

    def sync():
        self._fillCombo(combo, row)
    self._add(row, combo, sync)


QuantityForm._trange = _trange
QuantityForm._mrf = _mrf


# DF-23 extension (owner 2026-12-09): under the Pitch axis row, the axis Cm and M pitch are taken about, stated as
# the Reference values row states its inputs (blank boxes = drag x lift; _quantity.pitchAxisStatement).
def _pitchAxisUsedRow(rows):
    at = next((i + 1 for i, r in enumerate(rows) if r.keys == ('pitchX', 'pitchY', 'pitchZ')), len(rows))
    rows.insert(at, Row('Pitch axis used', 'i', 'pitchAxisUsed', info=qc.pitchAxisStatement))


_extend('force', _pitchAxisUsedRow)
