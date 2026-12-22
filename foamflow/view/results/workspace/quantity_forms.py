#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Inline forms of Results > Reports > Quantities (WP-F, mockup ``QSPEC`` / ``QEXP``).

``QuantityForm(spec, data)`` lays out one row per spec entry (label left,
control right, ``cond`` hides a row) and edits ``data`` -- the definition's
options dict, values as text the way the CoreDB stores them.  ``changed``
fires after each edit.  ``SPECS[kind]()`` returns a kind's rows in the
mockup's order and labels; the choices come from the case (boundaries,
fields, cell zones, clouds, the function-object registry), never demo data.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field as _f
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from foamflow.view.results.reports import quantity_compute as qc

logger = logging.getLogger(__name__)


@dataclass
class Row:
    label: str
    type: str                       # seg v n i ch s c t nn spin over snap preview
    key: str = ''
    keys: tuple = ()
    options: object = None          # list[(value, text)] or a callable returning it
    caption: str = ''
    unit: str = ''
    placeholder: str = ''
    cond: Optional[Callable] = None
    info: Optional[Callable] = None
    disabled: Optional[Callable] = None     # value -> reason text, or ''
    editable: bool = False
    lo: int = 0
    hi: int = 999
    extra: dict = _f(default_factory=dict)


def _choices(options):
    if callable(options):
        try:
            return list(options())
        except Exception:
            logger.debug('quantities: choices unavailable', exc_info=True)
            return []
    return list(options or [])


class QuantityForm(QWidget):
    changed = Signal(str)          # the key that changed

    def __init__(self, kind: str, spec: list, data: dict, parent=None):
        super().__init__(parent)
        self.setObjectName(f'results.quantities.form.{kind}')
        self._kind, self._spec, self.data = kind, spec, data
        self._rows = []            # (Row, holder, sync)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(2)
        self._building = True
        for row in spec:
            self._build(row)
        self._building = False
        self.refresh()

    # ---- plumbing ------------------------------------------------------- #
    def _name(self, key):
        return f'results.quantities.{self._kind}.{key}'

    def set(self, key, value):
        if self._building:
            return
        self.data[key] = value
        if self._kind == 'force' and key == 'boundaries':
            # W4 REP: `region` (read by the Classic dialog) follows the boundaries.
            try:
                self.data['region'] = qc.forceRegion(self.data)
            except qc.QuantityRefusal:
                self.data['region'] = ''
        self.refresh()
        self.changed.emit(key)

    def refresh(self):
        for row, holder, sync in self._rows:
            if sync is not None:
                sync()
            if row.cond is not None:
                try:
                    holder.setVisible(bool(row.cond(self.data)))
                except Exception:
                    holder.setVisible(True)
            if callable(row.extra.get('label')):
                holder.findChild(QLabel, 'rowLabel').setText(row.extra['label'](self.data))

    def rowVisible(self, key) -> bool:
        for row, holder, _ in self._rows:
            if row.key == key or key in row.keys:
                return not holder.isHidden()
        return False

    def control(self, key):
        return self.findChild(QWidget, self._name(key))

    def _add(self, row: Row, widget: QWidget, sync=None):
        holder = QWidget(self)
        lay = QHBoxLayout(holder)
        lay.setContentsMargins(0, 1, 0, 1)
        label = QLabel(row.label)
        label.setObjectName('rowLabel')
        label.setFixedWidth(130)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        lay.addWidget(label)
        lay.addWidget(widget, 1)
        self._lay.addWidget(holder)
        self._rows.append((row, holder, sync))

    # ---- controls ------------------------------------------------------- #
    def _build(self, row: Row):
        getattr(self, '_' + row.type)(row)

    def _seg(self, row: Row):
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        group = QButtonGroup(box)
        buttons = {}
        for value, text in _choices(row.options):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setObjectName(self._name(f'{row.key}.{value}'))
            group.addButton(b)
            lay.addWidget(b)
            buttons[value] = b
            b.clicked.connect(lambda _c=False, v=value: self.set(row.key, v))
        lay.addStretch(1)
        default = next(iter(buttons), '')

        def sync():
            cur = str(self.data.get(row.key, default))
            for v, b in buttons.items():
                b.blockSignals(True)
                b.setChecked(str(v) == cur)
                b.blockSignals(False)
        self._add(row, box, sync)

    def _vectorEdits(self, keys, placeholder=''):
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        edits = []
        for key in keys:
            e = QLineEdit()
            e.setObjectName(self._name(key))
            e.setValidator(QDoubleValidator())
            if placeholder:
                e.setPlaceholderText(placeholder)
            e.editingFinished.connect(lambda k=key, w=e: self.set(k, w.text().strip()))
            lay.addWidget(e)
            edits.append((key, e))

        def sync():
            for k, e in edits:
                if not e.hasFocus():
                    e.setText(str(self.data.get(k, '')))
        return box, sync

    def _v(self, row: Row):
        box, sync = self._vectorEdits(row.keys, row.placeholder)
        self._add(row, box, sync)

    def _nn(self, row: Row):
        box, sync = self._vectorEdits(row.keys)
        self._add(row, box, sync)

    def _n(self, row: Row):
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        e = QLineEdit()
        e.setObjectName(self._name(row.key))
        e.setValidator(QDoubleValidator())
        e.editingFinished.connect(lambda: self.set(row.key, e.text().strip()))
        lay.addWidget(e)
        if row.unit:
            lay.addWidget(QLabel(row.unit))
        lay.addStretch(1)
        self._add(row, box, lambda: e.hasFocus() or e.setText(str(self.data.get(row.key, ''))))

    def _spin(self, row: Row):
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        s = QSpinBox()
        s.setObjectName(self._name(row.key))
        s.setRange(row.lo, row.hi)
        s.valueChanged.connect(lambda v: self.set(row.key, str(v)))
        lay.addWidget(s)
        if row.unit:
            lay.addWidget(QLabel(row.unit))
        lay.addStretch(1)

        def sync():
            s.blockSignals(True)
            try:
                s.setValue(int(float(self.data.get(row.key, row.lo))))
            except (TypeError, ValueError):
                s.setValue(row.lo)
            s.blockSignals(False)
        self._add(row, box, sync)

    def _t(self, row: Row):
        e = QLineEdit()
        e.setObjectName(self._name(row.key))
        e.setPlaceholderText(row.placeholder)
        e.editingFinished.connect(lambda: self.set(row.key, e.text().strip()))
        self._add(row, e, lambda: e.hasFocus() or e.setText(str(self.data.get(row.key, ''))))

    def _i(self, row: Row):
        lab = QLabel()
        lab.setObjectName(self._name(row.key or 'info'))
        lab.setWordWrap(True)

        def sync():
            try:
                lab.setText(row.info(self.data) if row.info else '')
            except Exception as e:
                lab.setText(str(e))
        self._add(row, lab, sync)

    def _c(self, row: Row):
        c = QCheckBox(row.caption)
        c.setObjectName(self._name(row.key))
        c.toggled.connect(lambda on: self.set(row.key, str(bool(on))))

        def sync():
            c.blockSignals(True)
            c.setChecked(qc.flag(self.data.get(row.key), bool(row.extra.get('default', False))))
            c.blockSignals(False)
        self._add(row, c, sync)

    def _fillCombo(self, combo, row: Row):
        cur = str(self.data.get(row.key, ''))
        combo.blockSignals(True)
        combo.clear()
        for value, text in row.extra.get('filter', _keepChoices)(self.data, _choices(row.options)):  # AK FU1
            combo.addItem(text, value)
        i = combo.findData(cur)
        if i < 0 and cur and (row.editable or 'filter' not in row.extra):
            combo.addItem(cur if row.editable else self.tr('{0} (not in this case now)').format(cur), cur)
            i = combo.count() - 1
        combo.setCurrentIndex(max(0, i))
        combo.blockSignals(False)
        if i < 0 and combo.count() and (not cur or (not self._building and 'filter' in row.extra)):
            self.data[row.key] = str(combo.itemData(0))     # AK FU1, RG-141: what is shown is what is used

    def _s(self, row: Row):
        combo = QComboBox()
        combo.setObjectName(self._name(row.key))
        combo.setEditable(row.editable)
        combo.activated.connect(lambda i: self.set(row.key, str(combo.itemData(i))))
        if row.editable:
            combo.lineEdit().editingFinished.connect(
                lambda: self.set(row.key, combo.currentText().split(' ')[0].strip() or 'phi'))

        def sync():
            self._fillCombo(combo, row)
            if row.disabled is not None:
                combo.setEnabled(not row.disabled(self.data))
        self._add(row, combo, sync)
        if not self.data.get(row.key) and combo.count():
            self.data[row.key] = str(combo.itemData(0))

    def _ch(self, row: Row):
        box = QWidget()
        box.setObjectName(self._name(row.key))
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        boxes = {}
        choices = _choices(row.options)
        cols = 3
        for i, (value, text) in enumerate(choices):
            c = QCheckBox(text)
            c.setObjectName(self._name(f'{row.key}.{value}'))
            reason = row.disabled(value) if row.disabled else ''
            if reason:
                c.setEnabled(False)
                c.setToolTip(reason)
            c.toggled.connect(lambda _on, v=value: self._chipToggled(row.key, boxes))
            grid.addWidget(c, i // cols, i % cols)
            boxes[str(value)] = c
        if not choices:
            grid.addWidget(QLabel(row.placeholder or '—'), 0, 0)

        def sync():
            on = set(qc.words(self.data.get(row.key)))
            for v, c in boxes.items():
                c.blockSignals(True)
                c.setChecked(v in on)
                c.blockSignals(False)
        self._add(row, box, sync)

    def _chipToggled(self, key, boxes):
        self.set(key, ' '.join(v for v, c in boxes.items() if c.isChecked()))

    # Volume "Over": All cells | A cell zone | A cell selection, and the zone
    # (or region, or saved cell selection) it is.
    def _over(self, row: Row):
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        group = QButtonGroup(box)
        buttons = {}
        for value, text in (('all', 'All cells'), ('zone', 'A cell zone'), ('selection', 'A cell selection')):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setObjectName(self._name(f'over.{value}'))
            group.addButton(b)
            lay.addWidget(b)
            buttons[value] = b
            b.clicked.connect(lambda _c=False, v=value: self._overChanged(v, combo))
        combo = QComboBox()
        combo.setObjectName(self._name('volumeId'))
        combo.activated.connect(lambda i: self.set(
            'selection' if self.data.get('over') == 'selection' else 'volumeId', str(combo.itemData(i))))
        lay.addWidget(combo, 1)

        def sync():
            items = _choices(row.options)       # (czid, label, whole region)
            known = {c for c, _t, _w in items}
            if self.data.get('over') != 'selection' and str(self.data.get('volumeId', '')) in known:
                # W4 REP: a stored volume decides the mode (a Classic-saved or
                # API-written volumeId is never replaced by the first entry).
                self.data['over'] = self._overOf(items)
            over = self.data.get('over') or self._overOf(items)
            # FA-A52-3: offer a zone / selection only when the case has one to pick
            has = {'all': True, 'zone': any(not w for _c, _t, w in items),
                   'selection': bool(_choices(getattr(qc, 'cellSelectionItems', None)))}
            for v, b in buttons.items():
                b.setVisible(has[v] or v == over)
                b.blockSignals(True)
                b.setChecked(v == over)
                b.blockSignals(False)
            if over == 'selection':
                key = 'selection'
                shown = _choices(getattr(qc, 'cellSelectionItems', None))    # (scaffold:<uuid>, name)
            else:
                key = 'volumeId'
                shown = [(c, t) for c, t, whole in items if whole == (over == 'all')]
            combo.blockSignals(True)
            combo.clear()
            for c, t in shown:
                combo.addItem(t, c)
            i = combo.findData(str(self.data.get(key, '')))
            if i < 0 and shown:
                i = 0
                self.data[key] = shown[0][0]
            combo.setCurrentIndex(i)
            combo.setVisible(over in ('zone', 'selection') or len(shown) > 1)
            combo.blockSignals(False)
        self._add(row, box, sync)

    def _overOf(self, items):
        cur = str(self.data.get('volumeId', ''))
        for c, _t, whole in items:
            if c == cur:
                return 'all' if whole else 'zone'
        return 'all'

    def _overChanged(self, value, combo):
        self.data['over'] = value
        self.data['volumeId'] = ''
        if value != 'selection':
            self.data.pop('selection', None)
        self.set('over', value)

    # Point "Snap": the checkbox and the boundary it snaps onto.
    def _snap(self, row: Row):
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        c = QCheckBox(row.caption)
        c.setObjectName(self._name('snap'))
        combo = QComboBox()
        combo.setObjectName(self._name('snapBoundary'))
        lay.addWidget(c)
        lay.addWidget(combo, 1)
        c.toggled.connect(lambda on: self._snapToggled(on, combo))
        combo.activated.connect(lambda i: self.set('snapBoundary', str(combo.itemData(i))))

        def sync():
            on = qc.flag(self.data.get('snap'), bool(self.data.get('snapBoundary')))
            c.blockSignals(True)
            c.setChecked(on)
            c.blockSignals(False)
            combo.blockSignals(True)
            combo.clear()
            for value, text in _choices(row.options):
                combo.addItem(text, value)
            combo.setCurrentIndex(max(0, combo.findData(str(self.data.get('snapBoundary', '')))))
            combo.setEnabled(on)
            combo.blockSignals(False)
        self._add(row, box, sync)

    def _snapToggled(self, on, combo):
        self.data['snap'] = str(bool(on))
        if on and not self.data.get('snapBoundary') and combo.count():
            self.data['snapBoundary'] = str(combo.itemData(0))
        if not on:
            self.data['snapBoundary'] = ''
        self.set('snap', str(bool(on)))

    # Function object "Preview": the dictionary foamPostProcess will read.
    def _preview(self, row: Row):
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        c = QCheckBox(row.caption)
        c.setObjectName(self._name('preview'))
        text = QPlainTextEdit()
        text.setObjectName(self._name('previewText'))
        text.setReadOnly(True)
        text.setMinimumHeight(120)
        lay.addWidget(c)
        lay.addWidget(text)
        c.toggled.connect(lambda on: self.set('preview', str(bool(on))))

        def sync():
            on = qc.flag(self.data.get('preview'), True)
            c.blockSignals(True)
            c.setChecked(on)
            c.blockSignals(False)
            text.setVisible(on)
            if on and row.info is not None:
                try:
                    text.setPlainText(row.info(self.data))
                except Exception as e:
                    text.setPlainText(f'// {e}')
        self._add(row, box, sync)


# ---------------------------------------------------------------------------
# Choices from the case
# ---------------------------------------------------------------------------

def _surfaceTypes():
    from foamflow.coredb.monitor_db import MonitorDB
    from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
    return [(t.value, MonitorDB.surfaceReportTypeToText(t) or t.value) for t in SurfaceReportType]


def _volumeTypes():
    from foamflow.coredb.monitor_db import MonitorDB
    from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType
    return [(t.value, MonitorDB.volumeReportTypeToText(t) or t.value) for t in VolumeReportType]


def _regions():
    from foamflow.coredb import coredb
    from foamflow.coredb.coredb_reader import CoreDBReader
    if not coredb.loaded():
        return [('', 'region0')]
    return [(r, r or 'region0') for r in CoreDBReader().getRegions()]


def _solverFields():
    from foamflow.openfoam.solver_field import getSolverFieldName
    out = []
    for f in qc.availableFields():
        try:
            name = getSolverFieldName(f)
        except Exception:
            continue
        if (name, name) not in out:
            out.append((name, name))
    return out


def _expressions():
    from foamflow.base.expression.expression import ExpressionManager
    return [(str(e.uuid), e.name) for e in ExpressionManager.getExpressions()]


def _fluxFields():
    return [('phi', 'phi (mass flux)' if qc.isCompressible() else 'phi (volumetric)')]


def _referenceText(_d):
    try:
        r = qc.referenceValues()
    except Exception:
        return 'Reference values are read from Setup › Reference Values when a case is open.'
    return (f'U∞ {qc.fmt(r["velocity"], 6)} m/s · ρ {qc.fmt(r["density"], 6)} kg/m³ · '
            f'A {qc.fmt(r["area"], 6)} m² · L {qc.fmt(r["length"], 6)} m (Setup › Reference Values)')


def _flowRate(d):
    return d.get('reportType') in ('massFlowRate', 'volumeFlowRate')


def _foPreview(d):
    return qc.plan('functionObject', d).preview


def _isDirect(d):
    return (d.get('specificationMethod') or 'direct') == 'direct'


SPECS = {
    'force': lambda: [
        Row('Method', 'seg', 'specificationMethod',
            options=[('direct', 'Direct (drag and lift vectors)'), ('AoA_AoS', 'Angle of attack · sideslip')]),
        # FA-A69-1: in angle mode the stored vectors are rotated by AoA/AoS
        # (_quantity.planForce), so they stay visible as the 0° directions.
        Row('Drag direction', 'v', keys=('dragX', 'dragY', 'dragZ'),
            extra={'label': lambda d: 'Drag direction' if _isDirect(d) else 'Drag at AoA=0, AoS=0'}),
        Row('Lift direction', 'v', keys=('liftX', 'liftY', 'liftZ'),
            extra={'label': lambda d: 'Lift direction' if _isDirect(d) else 'Lift at AoA=0, AoS=0'}),
        Row('Angle of attack', 'n', 'AoA', unit='°', cond=lambda d: not _isDirect(d)),
        Row('Sideslip', 'n', 'AoS', unit='°', cond=lambda d: not _isDirect(d)),
        Row('Pitch axis', 'v', keys=('pitchX', 'pitchY', 'pitchZ'), placeholder='auto'),
        Row('Centre of rotation', 'v', keys=('centerX', 'centerY', 'centerZ')),
        Row('Boundaries', 'ch', 'boundaries', options=qc.boundaryItems, placeholder='no boundaries'),
        Row('Reference values', 'i', 'reference', info=_referenceText),
    ],
    'surface': lambda: [
        Row('Report type', 's', 'reportType', options=_surfaceTypes, extra={'filter': _surfaceTypesFor}),
        Row('Field', 's', 'field', options=qc.fieldChoices, disabled=_flowRate),
        Row('Surfaces', 'ch', 'surfaces', options=qc.surfaceItems, placeholder='no surfaces'),
        Row('Region', 's', 'region', options=_regions, disabled=_noScaffoldSurface),
        Row('Per surface', 'c', 'perSurface', caption='One row per surface, then the total',
            extra={'default': True}),
    ],
    'volume': lambda: [
        Row('Report type', 's', 'reportType', options=_volumeTypes),
        Row('Field', 's', 'field', options=qc.fieldChoices),
        Row('Over', 'over', 'over', options=qc.cellZoneItems),
    ],
    'point': lambda: [
        Row('Point', 'v', keys=('x', 'y', 'z')),
        Row('Fields', 'ch', 'fields', options=qc.fieldChoices, placeholder='no fields'),
        Row('Snap', 'snap', 'snap', caption='Snap onto the nearest boundary face', options=qc.boundaryItems),
    ],
    'flux': lambda: [
        Row('Flux field', 's', 'field', options=_fluxFields, editable=True),
        Row('Patches', 'ch', 'patches', options=qc.boundaryItems, placeholder='no boundaries'),
        Row('Filter', 't', 'filter', placeholder='name contains…'),
        Row('Net row', 'c', 'includeNet', caption='Add a net-imbalance row', extra={'default': True}),
    ],
    'collateral': lambda: [
        Row('Checks', 'ch', 'fields', options=list(qc.COLLATERAL_KEYS),
            disabled=lambda key: qc.collateralAvailability().get(key, '')),
    ],
    'functionObject': lambda: [
        Row('Function', 's', 'key', options=qc.functionSpecs),
        Row('Region', 's', 'region', options=_regions),
        Row('Patches', 'ch', 'patches', options=qc.boundaryItems, placeholder='no boundaries'),
        Row('Fields', 'ch', 'fields', options=_solverFields, placeholder='no fields'),
        Row('Expressions', 'ch', 'expressionRefs', options=_expressions, placeholder='no saved expressions'),
        Row('Direction', 'v', keys=('dirX', 'dirY', 'dirZ')),
        Row('Layers', 'spin', 'layerCount', lo=1, hi=10000),
        Row('Preview', 'preview', 'preview', caption='Show the generated dictionary', info=_foPreview),
    ],
    'dpm': lambda: [
        Row('Cloud', 's', 'cloudFilter', options=lambda: [('', 'All clouds'), *[(c, c) for c in qc.clouds()]]),
        Row('Time', 'seg', 'latestOnly', options=[('True', 'Current'), ('False', 'Every written time')]),
        Row('Filter', 's', 'filterField', options=list(qc.DPM_FILTERS)),
        Row('Min · max', 'nn', keys=('fmin', 'fmax')),
    ],
}

#: FA-A52-4: kinds whose compute does not take Over time (collateral: a
#: transient case gives every time, a steady one the latest; dpm: its own Time row)
NO_OVER_TIME_KINDS = ('collateral', 'dpm')

EXPORT_SPEC = lambda kind=None: [  # noqa: E731
    Row('Format', 'seg', 'exportFormat', options=[('csv', 'CSV'), ('md', 'Markdown'), ('txt', 'TXT')]),
    Row('Precision', 'spin', 'exportPrecision', unit='significant digits', lo=1, hi=17),
    Row('Header', 'c', 'exportHeader', caption='Column names', extra={'default': True}),
    Row('Units', 'c', 'exportUnits', caption='Units row', extra={'default': True}),
] + ([] if kind in NO_OVER_TIME_KINDS else [
    Row('Over time', 'c', 'overTime', caption='One row per written time'),
])

EXPORT_DEFAULTS = {'exportFormat': 'csv', 'exportPrecision': '6', 'exportHeader': 'True',
                   'exportUnits': 'True', 'overTime': 'False'}


def defaults(kind: str) -> dict:
    """A new definition's options (the mockup's QDEF shape, without its demo values)."""
    d = {
        'force': {'specificationMethod': 'direct', 'dragX': '1', 'dragY': '0', 'dragZ': '0',
                  'liftX': '0', 'liftY': '1', 'liftZ': '0', 'AoA': '0', 'AoS': '0',
                  'centerX': '0', 'centerY': '0', 'centerZ': '0', 'boundaries': ''},
        'surface': {'reportType': 'areaWeightedAverage', 'perSurface': 'True'},
        'volume': {'reportType': 'volumeAverage', 'over': 'all'},
        'point': {'x': '0', 'y': '0', 'z': '0', 'snap': 'False'},
        'flux': {'field': 'phi', 'includeNet': 'True'},
        'collateral': {'fields': ''},
        'functionObject': {'dirX': '1', 'dirY': '0', 'dirZ': '0', 'layerCount': '1', 'fields': 'p',
                           'preview': 'True'},
        'dpm': {'latestOnly': 'True', 'filterField': 'd', 'fmin': '0', 'fmax': '1000'},
    }.get(kind, {})
    d = dict(d)
    d.update(EXPORT_DEFAULTS)
    return d


# ---------------------------------------------------------------------------
# P3 REP-18: an input the planner would refuse is flagged when it is typed.
#
# The number edits carried an unbounded QDoubleValidator: letters were blocked
# without a word, "1e400" / "-" / an empty box were Intermediate (never
# committed, silently reverted) and an angle of attack of 95 was accepted until
# Compute refused it.  Each number edit now checks its text as it is edited
# (finite number; the Classic force dialog's -90..90 for AoA / AoS; DPM
# min <= max; empty only where the row allows it): a bad value gets a red
# frame, a tooltip and the form's error line, and is not stored; blocked
# keystrokes say so.  The flux field's free text must be a field name.
# ``hasInputErrors()`` lets the page refuse Compute while one is shown.
import math as _p3_math  # noqa: E402
import re as _p3_re  # noqa: E402

INVALID_STYLE = 'border: 2px solid #d32f2f;'
OPTIONAL_NUMBERS = frozenset({'pitchX', 'pitchY', 'pitchZ', 'fmin', 'fmax'})
NUMBER_RANGES = {'AoA': (-90.0, 90.0), 'AoS': (-90.0, 90.0)}     # ForceReportDialog (Classic)
FIELD_NAME_RE = _p3_re.compile(r'^[A-Za-z_][\w.:()]*$')


def numberError(key: str, text: str, label: str = '') -> str:
    """Why ``text`` is not a valid value for number ``key`` ('' when it is)."""
    name = label or key
    t = str(text or '').strip()
    if not t:
        return '' if key in OPTIONAL_NUMBERS else f'{name}: enter a number.'
    try:
        v = float(t)
    except ValueError:
        return f'{name}: "{t}" is not a number.'
    if not _p3_math.isfinite(v):
        return f'{name}: enter a finite number.'
    lo_hi = NUMBER_RANGES.get(key)
    if lo_hi is not None and not (lo_hi[0] <= v <= lo_hi[1]):
        return f'{name}: {t} is outside {lo_hi[0]:g} to {lo_hi[1]:g}.'
    return ''


def fieldNameError(text: str) -> str:
    t = str(text or '').split(' ')[0].strip()
    if not t:
        return ''
    return '' if FIELD_NAME_RE.match(t) else f'"{t}" is not a field name (letters, digits, _ . : only).'


def _labelOf(self, key) -> str:
    for row in self._spec:
        if row.key == key or key in row.keys:
            if len(row.keys) == 3:
                return f'{row.label} {key[-1].upper()}'
            if row.keys:
                return f'{row.label} ({"min" if key == row.keys[0] else "max"})'
            return row.label
    return key


def _errorLine(self):
    lab = getattr(self, '_inputErrorLabel', None)
    if lab is None:
        lab = QLabel(self)
        lab.setObjectName(self._name('inputError'))
        lab.setWordWrap(True)
        lab.setStyleSheet('color: #d32f2f;')
        lab.hide()
        self._lay.addWidget(lab)
        self._inputErrorLabel = lab
    return lab


def _showInputError(self, key, widget, message: str) -> None:
    errors = self.__dict__.setdefault('_inputErrors', {})
    if message:
        errors[key] = message
        widget.setStyleSheet(INVALID_STYLE)
        widget.setToolTip(message)
    else:
        errors.pop(key, None)
        widget.setStyleSheet('')
        widget.setToolTip('')
    lab = self._errorLine()
    lab.setText('\n'.join(errors.values()))
    lab.setVisible(bool(errors))


def inputErrors(self) -> dict:
    """{key: message} of the flagged inputs on rows that are shown."""
    return {k: m for k, m in self.__dict__.get('_inputErrors', {}).items() if self.rowVisible(k)}


def hasInputErrors(self) -> bool:
    return bool(self.inputErrors())


def _rangeError(self, key, text) -> str:
    """DPM min <= max (the pair of a 'nn' row)."""
    pair = {'fmin': 'fmax', 'fmax': 'fmin'}.get(key)
    if pair is None or not str(text).strip() or not str(self.data.get(pair, '')).strip():
        return ''
    try:
        v, other = float(text), float(self.data.get(pair))
    except (TypeError, ValueError):
        return ''
    lo, hi = (v, other) if key == 'fmin' else (other, v)
    return f'{self._labelOf(key)}: min {lo:g} is greater than max {hi:g}.' if lo > hi else ''


def _numberEdit(self, key) -> QLineEdit:
    e = QLineEdit()
    e.setObjectName(self._name(key))
    e.setValidator(QDoubleValidator())
    label = self._labelOf(key)

    def check(text):
        message = numberError(key, text, label) or self._rangeError(key, text)
        self._showInputError(key, e, message)
        return message

    def commit():
        if not check(e.text()):
            self.set(key, e.text().strip())
    e.textEdited.connect(check)
    e.editingFinished.connect(commit)
    e.inputRejected.connect(lambda: self._showInputError(
        key, e, f'{label}: only a number can be typed here (e.g. 1.5 or -2e-3).'))
    return e


def _keepsTyped(self, key, edit) -> bool:
    """While ``key`` is flagged its edit keeps what the user typed."""
    return edit.hasFocus() or key in self.__dict__.get('_inputErrors', {})


def _vectorEditsChecked(self, keys, placeholder=''):
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    edits = []
    for key in keys:
        e = self._numberEdit(key)
        if placeholder:
            e.setPlaceholderText(placeholder)
        lay.addWidget(e)
        edits.append((key, e))

    def sync():
        for k, e in edits:
            if not self._keepsTyped(k, e):
                e.setText(str(self.data.get(k, '')))
    return box, sync


def _nChecked(self, row: Row):
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    e = self._numberEdit(row.key)
    lay.addWidget(e)
    if row.unit:
        lay.addWidget(QLabel(row.unit))
    lay.addStretch(1)
    self._add(row, box, lambda: self._keepsTyped(row.key, e) or e.setText(str(self.data.get(row.key, ''))))


def _sChecked(self, row: Row):
    combo = QComboBox()
    combo.setObjectName(self._name(row.key))
    combo.setEditable(row.editable)
    combo.activated.connect(lambda i: self.set(row.key, str(combo.itemData(i))))
    if row.editable:
        edit = combo.lineEdit()

        def check(text):
            message = fieldNameError(text)
            self._showInputError(row.key, edit, message)
            return message

        def commit():
            if not check(combo.currentText()):
                self.set(row.key, combo.currentText().split(' ')[0].strip() or 'phi')
        edit.textEdited.connect(check)
        edit.editingFinished.connect(commit)

    def sync():
        if row.editable and self._keepsTyped(row.key, combo.lineEdit()):
            return
        self._fillCombo(combo, row)
        if row.disabled is not None:
            combo.setEnabled(not row.disabled(self.data))
    self._add(row, combo, sync)
    if not self.data.get(row.key) and combo.count():
        self.data[row.key] = str(combo.itemData(0))


QuantityForm._labelOf = _labelOf
QuantityForm._errorLine = _errorLine
QuantityForm._showInputError = _showInputError
QuantityForm.inputErrors = inputErrors
QuantityForm.hasInputErrors = hasInputErrors
QuantityForm._rangeError = _rangeError
QuantityForm._numberEdit = _numberEdit
QuantityForm._keepsTyped = _keepsTyped
QuantityForm._vectorEdits = _vectorEditsChecked
QuantityForm._n = _nChecked
QuantityForm._s = _sChecked


# P3 REP-14: the Flux "Patches" picker lists only boundaries with faces (the
# Surface picker's qc.surfaceItems drops them itself).
def _fluxSpecWithFacedPatches(_spec=SPECS['flux']):
    rows = _spec()
    for row in rows:
        if row.key == 'patches':
            row.options = qc.reportBoundaryItems
    return rows


SPECS['flux'] = _fluxSpecWithFacedPatches


# ---------------------------------------------------------------------------
# P4 rep: rows of the Phase 4 report capabilities (services/results_api/_quantity_p4).
from foamflow.view.results.workspace import quantity_forms_p4 as _p4  # noqa: E402,F401


# ---------------------------------------------------------------------------
# AK FU1: a combo offers only what runs on the current selection.
def _keepChoices(_data, choices):
    return choices


def _surfaceTypesFor(data, choices):
    """The surface report types for the selected surfaces: on a scaffold (an OpenFOAM sampled
    surface, which carries no face flux) the flux-weighted types, Mass-Weighted Average and
    the mass flow rate cannot run, so the list does not contain them."""
    if all(t.startswith('boundary:') for t in qc.surfaceTokens(data)):
        return choices
    from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType, sampledSurfaceRefusal
    kept = []
    for value, text in choices:
        try:
            t = SurfaceReportType(value)
        except ValueError:
            kept.append((value, text))      # a Phase 4 type (heat rate, standard deviation)
            continue
        if not sampledSurfaceRefusal(t, ''):
            kept.append((value, text))
    return kept


def _noScaffoldSurface(data):
    """FA-RL6-4: the Region choice applies to scaffold surfaces of a multi-region case only."""
    tokens = str(data.get('surfaces') or '').split()
    return not any(t.startswith('scaffold:') for t in tokens) or len(_regions()) < 2


# ---------------------------------------------------------------------------
# The command layer (S6-5 part b). Every control of a form ends in ``set``;
# while a project is open, a form of the live Reports page (provider
# 'quantities', commands/workspace/quantity_ops.py) runs it as the operation
# workspace.quantities.set (the options the control wrote with it go as
# ``with``); the operation calls the old body, kept as setLocal. Appended at
# the end so no earlier line moves.
from foamflow.commands.shell import host as _cmdHost  # noqa: E402

_quantityFormSetLocal = QuantityForm.set
QuantityForm.setLocal = _quantityFormSetLocal


def _routedSet(self, key, value):
    if self._building:
        return _quantityFormSetLocal(self, key, value)
    from foamflow.commands.workspace import quantity_ops
    prov = _cmdHost.attached(quantity_ops.PART)
    form = prov.formName(self) if prov is not None and hasattr(prov, 'formName') else None
    page = getattr(prov, '_page', None)
    if form is None or getattr(page, '_cmdInside', 0) or not quantity_ops.store_open():
        return _quantityFormSetLocal(self, key, value)
    also = {k: v for k, v in self.data.items() if k != key}
    return _cmdHost.via(quantity_ops.PART, 'workspace.quantities.set',
                        {'form': form, 'key': key, 'value': value, 'with': also},
                        lambda: _quantityFormSetLocal(self, key, value), owner=self)


_routedSet.__name__, _routedSet.__wrapped__, _routedSet.__qualname__ = 'set', _quantityFormSetLocal, 'QuantityForm.set'
QuantityForm.set = _routedSet


# ---------------------------------------------------------------------------
# FF-0465 (step 4 S4, 2026-11-20): the DPM "Min · max" pair is checked as a pair.
# A change of either edit re-checks both against the other's typed text (a typed
# value counts before it is stored), clears or sets both errors, and when an edit
# is committed, the other edit's typed text, now valid, is stored too (the max a
# min > max refusal held back is no longer lost).  Appended: the lines above are
# register-cited (FF-H712).
_PAIR = {'fmin': 'fmax', 'fmax': 'fmin'}
_numberEditUnpaired = QuantityForm._numberEdit


def _pairRangeError(self, key, text, otherText) -> str:
    """min <= max between this edit's text and the other edit's text."""
    if not str(text).strip() or not str(otherText).strip():
        return ''
    try:
        v, other = float(text), float(otherText)
    except (TypeError, ValueError):
        return ''
    lo, hi = (v, other) if key == 'fmin' else (other, v)
    return f'{self._labelOf(key)}: min {lo:g} is greater than max {hi:g}.' if lo > hi else ''


def _pairMessage(self, key, edit, otherEdit) -> str:
    return (numberError(key, edit.text(), self._labelOf(key))
            or _pairRangeError(self, key, edit.text(), otherEdit.text()))


def _numberEditPaired(self, key) -> QLineEdit:
    e = _numberEditUnpaired(self, key)
    pair = _PAIR.get(key)
    if pair is None:
        return e
    edits = self.__dict__.setdefault('_pairEdits', {})
    held = self.__dict__.setdefault('_pairHeld', {})     # typed, not stored (a refused pair)
    edits[key] = e

    def recheck(_text=None):
        other = edits.get(pair)
        if other is None:
            return
        otherText = other.text()
        if otherText.strip() != str(self.data.get(pair, '')).strip():
            held[pair] = otherText
        else:
            held.pop(pair, None)
        self._showInputError(key, e, _pairMessage(self, key, e, other))
        self._showInputError(pair, other, _pairMessage(self, pair, other, e))

    def storeOther():
        other = edits.get(pair)
        if other is None or self.__dict__.get('_inputErrors', {}).get(key):
            return
        text = held.pop(pair, None)
        if text is None:
            return
        if other.text() != text:
            other.setText(text)          # the store's refresh put the stored value back
        message = _pairMessage(self, pair, other, e)
        self._showInputError(pair, other, message)
        if not message and text.strip() != str(self.data.get(pair, '')).strip():
            self.set(pair, text.strip())
    e.textEdited.connect(recheck)
    e.editingFinished.connect(storeOther)
    return e


_numberEditPaired.__name__ = '_numberEdit'
_numberEditPaired.__wrapped__ = _numberEditUnpaired
QuantityForm._numberEdit = _numberEditPaired
