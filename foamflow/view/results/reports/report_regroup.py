# -*- coding: utf-8 -*-
"""GW.6 lane E: the Results report dialogs regrouped (widget audit 2026-12-07, owner approved).

results/01..08.  Each dialog module calls ``install`` from an EOF block, so no line the
defect register cites moves (FF-H712).  The regroup runs after the dialog's own
``__init__``: it only moves, relabels and re-shows existing widgets.  Every objectName,
field, operation and app_api surface stays; the compute / save paths are untouched, and a
row that is hidden keeps its value.

Shared report rules (one footer for every report):
- footer: Copy, Export CSV, Export Markdown, <Compute | Refresh> (default), Close;
- location first (Surface / Volumes / Boundaries / Coordinate), then what is reported;
- Component shown only for a vector field (hidden, not greyed);
- a result shows a dash until Compute has run (never a 0 that looks like a real zero).
"""
from __future__ import annotations

import logging

from PySide6.QtWidgets import (QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLayout, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from foamflow.view.results.disclosure import followEnabled, hideWhenDisabled, makeDefaultButton; from foamflow.view.widgets.layout_items import layoutAt, widgetAt, isEmptySlot  # noqa: E702

logger = logging.getLogger(__name__)

DASH = '—'


# --------------------------------------------------------------------------- #
def _wrapInit(cls, post) -> None:
    original = cls.__init__
    if getattr(original, '_gw6Regroup', False):
        return

    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        try:
            post(self)
        except Exception:      # a layout nicety must never stop a report from opening
            logger.exception('report regroup failed for %s', cls.__name__)

    __init__.__wrapped__ = original
    from functools import update_wrapper; update_wrapper(__init__, original)   # keep annotations (FF-0770)
    __init__.__name__ = '__init__'
    __init__.__qualname__ = f'{cls.__name__}.__init__'
    __init__._gw6Regroup = True
    cls.__init__ = __init__


def _layoutOf(widget: QWidget):
    parent = widget.parentWidget()
    if parent is None or parent.layout() is None:
        return None
    stack = [parent.layout()]
    while stack:
        lay = stack.pop()
        if lay.indexOf(widget) >= 0:
            return lay
        for i in range(lay.count()):
            child = layoutAt(lay, i)
            if child is not None:
                stack.append(child)
    return None


def _take(widget: QWidget) -> QWidget:
    lay = _layoutOf(widget)
    if lay is not None:
        lay.removeWidget(widget)
    return widget


def _row(*widgets, stretch: int | None = None) -> QWidget:
    host = QWidget()
    lay = QHBoxLayout(host)
    lay.setContentsMargins(0, 0, 0, 0)
    for i, w in enumerate(widgets):
        lay.addWidget(_take(w), 1 if stretch == i else 0)
    return host


def footer(dialog, row: QLayout, primary: QPushButton, close: QPushButton) -> None:
    """Copy, Export CSV, Export Markdown, <primary> (default), Close, right-aligned."""
    export = [dialog.findChild(QPushButton, n) for n in
              ('attachExportButtonsCopy', 'attachExportButtonsCsv', 'attachExportButtonsMd',
               'initCopyButton', 'initCsvButton', 'initMdButton', 'initCopy', 'initCsv', 'initMd')]
    export = [b for b in export if b is not None and _layoutOf(b) is row]
    ordered = export + [primary, close]
    for b in ordered:
        row.removeWidget(b)
    # drop the old spacers so one stretch leads the row
    for i in reversed(range(row.count())):
        spacer = isEmptySlot(row, i)  # layout_items: no wrapped QLayoutItem
        if spacer:
            row.takeAt(i)
    row.addStretch(1)
    for b in ordered:
        row.addWidget(b)
    makeDefaultButton(dialog, primary)


def _componentOnlyForVectors(combo) -> None:
    """The Component row shows only for a vector field (its own enable rule decides)."""
    hideWhenDisabled(combo)


def _dashUntilComputed(value: QLabel) -> None:
    if value.text().strip() in ('', '0'):
        value.setText(DASH)


# --------------------------------------------------------------------------- #
# results/01: Surface report
def _surface(self) -> None:
    ui = self._ui
    box = ui.groupBox
    outer = box.layout()
    form = QFormLayout()
    form.setObjectName('parametersForm')
    ui.label_3.setText(self.tr('Surface'))
    ui.label.setText(self.tr('Report type'))
    ui.label_2.setText(self.tr('Field'))
    ui.label_4.setText(self.tr('Component'))
    surfaceRow = _row(ui.surface, ui.select, stretch=0)
    surfaceRow.setObjectName('surfaceRow')
    for label, field in ((ui.label_3, surfaceRow), (ui.label, ui.reportType),
                         (ui.label_2, ui.field), (ui.label_4, ui.fieldComponent)):
        form.addRow(_take(label), field if field is surfaceRow else _take(field))
    for old in (ui.widget_2, ui.widget_4, ui.widget_5, ui.widget):
        outer.removeWidget(old)
        old.hide()
    outer.insertLayout(0, form)
    _componentOnlyForVectors(ui.fieldComponent)
    ui.resultLabel.setText(self.tr('Value:'))
    _dashUntilComputed(ui.resultValue)
    footer(self, ui.horizontalLayout_2, ui.compute, ui.close)


# results/02: Volume report
def _volume(self) -> None:
    ui = self._ui
    form = ui.formLayout
    ui.label_3.setText(self.tr('Volumes'))
    ui.label.setText(self.tr('Report type'))
    ui.label_2.setText(self.tr('Field'))
    volumeRow = _row(ui.volume, ui.select, stretch=0)
    volumeRow.setObjectName('volumeRow')
    form.insertRow(0, _take(ui.label_3), volumeRow)
    _componentOnlyForVectors(ui.fieldComponent)
    ui.resultLabel.setText(self.tr('Value:'))
    _dashUntilComputed(ui.resultValue)
    row = _layoutOf(ui.compute)
    footer(self, row, ui.compute, ui.close)


# results/03: Point report
def _point(self) -> None:
    ui = self._ui
    quantity, location = ui.groupBox, ui.groupBox_2
    quantity.setTitle(self.tr('Quantity'))
    location.setTitle(self.tr('Location'))
    form = QFormLayout()
    form.setObjectName('locationForm')
    for label, text in ((ui.label_3, 'X'), (ui.label_4, 'Y'), (ui.label_5, 'Z')):
        label.setText(text)
    for edit, axis in ((ui.coordinateX, 'x'), (ui.coordinateY, 'y'), (ui.coordinateZ, 'z')):
        edit.setPlaceholderText(axis)
    coords = _row(ui.label_3, ui.coordinateX, ui.label_4, ui.coordinateY, ui.label_5, ui.coordinateZ)
    coords.setObjectName('coordinateRow')
    ui.label_6.setText(self.tr('Snap onto boundary'))
    snap = _row(ui.snapOntoBoundary, ui.select, stretch=0)
    snap.setObjectName('snapRow')
    form.addRow(self.tr('Coordinate (m)'), coords)
    form.addRow(_take(ui.label_6), snap)
    # the old coordinate form and snap row are empty now
    old = location.layout()
    for i in reversed(range(old.count())):
        w = widgetAt(old, i)  # layout_items: no wrapped QLayoutItem
        if w is not None and w not in (coords, snap):
            w.hide()
    holder = QWidget(location)
    holder.setLayout(form)
    old.addRow(holder) if isinstance(old, QFormLayout) else old.addWidget(holder)
    # Location first, then Quantity
    outer = self.layout()
    for box in (location, quantity):
        lay = _layoutOf(box)
        if lay is not None:
            lay.removeWidget(box)
    outer.insertWidget(0, location)
    outer.insertWidget(1, quantity)
    _componentOnlyForVectors(ui.fieldComponent)
    ui.resultLabel.setText(self.tr('Value:'))
    _dashUntilComputed(ui.resultValue)
    footer(self, ui.horizontalLayout_2, ui.compute, ui.close)
    self.adjustSize()


# results/04: Force report
_FORCE_ROWS = (('total', 'Total'), ('pressure', 'Pressure'), ('viscous', 'Viscous'))


def _forceTable(self, kind: str, title: str) -> QGroupBox:
    box = QGroupBox(title)
    box.setObjectName(f'{kind}Table')
    grid = QGridLayout(box)
    for c, axis in enumerate(('X', 'Y', 'Z'), start=1):
        head = QLabel(f'<b>{axis}</b>')
        grid.addWidget(head, 0, c)
    for r, (key, text) in enumerate(_FORCE_ROWS, start=1):
        grid.addWidget(QLabel(self.tr(text)), r, 0)
        for c, axis in enumerate('xyz', start=1):
            value = getattr(self._ui, f'{key}_{kind}_{axis}')
            _take(value)
            _dashUntilComputed(value)
            grid.addWidget(value, r, c)
    grid.setColumnStretch(1, 1)
    grid.setColumnStretch(2, 1)
    grid.setColumnStretch(3, 1)
    return box


def _force(self) -> None:
    ui = self._ui
    params = ui.groupBox.layout()
    # Boundaries + Select first
    for i, w in enumerate((ui.widget, ui.boundaries)):
        lay = _layoutOf(w)
        if lay is not None:
            lay.removeWidget(w)
        params.insertWidget(i, w)
    ui.groupBox_2.setTitle(self.tr('Flow direction'))
    # Specification method, then AOA / AOS (only for that method, as before), then the grid
    flow = _layoutOf(ui.direction)
    angles = ui.angles
    lay = _layoutOf(angles)
    if flow is not None and lay is flow:
        flow.removeWidget(angles)
        flow.insertWidget(flow.indexOf(ui.direction), angles)
    ui.label_17.setText(self.tr('Boundaries'))
    # Center of rotation: one X Y Z row in m
    ui.groupBox_5.setTitle(self.tr('Center of rotation (m)'))
    cor = ui.groupBox_5.layout()
    edits = (ui.centerOfRotationX, ui.centerOfRotationY, ui.centerOfRotationZ)
    labels = (ui.label_14, ui.label_15, ui.label_16)
    widgets = []
    for label, edit in zip(labels, edits):
        widgets += [label, edit]
    row = _row(*widgets)
    row.setObjectName('centerOfRotationRow')
    if isinstance(cor, QFormLayout):
        while cor.rowCount():
            cor.removeRow(0)       # the rows are empty: their widgets moved into the one row
        cor.addRow(row)
    # Results: coefficients, then the Force (N) and Moment (N m) tables
    for w in (ui.drag, ui.lift, ui.moment):
        _dashUntilComputed(w)
    note = QLabel(self.tr('Coefficients use the case Reference Values (area, length, velocity, density).'))
    note.setObjectName('forceCoefficientNote')
    note.setWordWrap(True)
    note.setProperty('role', 'caption')
    results = ui.groupBox_6.layout()
    results.insertWidget(results.indexOf(ui.groupBox_3) + 1, note)
    force = _forceTable(self, 'force', self.tr('Force (N)'))
    moment = _forceTable(self, 'moment', self.tr('Moment (N·m)'))
    tables = ui.widget_7.layout()
    for old in (ui.groupBox_12, ui.groupBox_14):
        tables.removeWidget(old)
        old.hide()
    tables.addWidget(force)
    tables.addWidget(moment)
    self._gw6ForceTable, self._gw6MomentTable = force, moment
    footer(self, ui.horizontalLayout_2, ui.compute, ui.close)


# results/05: Flux report
def _flux(self) -> None:
    outer = self.layout()
    form = None
    for i in range(outer.count()):
        lay = layoutAt(outer, i)
        if isinstance(lay, QFormLayout):
            form = lay
    params = QGroupBox(self.tr('Parameters'))
    params.setObjectName('parametersBox')
    outer.removeItem(form)
    QVBoxLayout(params).addLayout(form)
    result = QGroupBox(self.tr('Result'))
    result.setObjectName('resultBox')
    outer.removeWidget(self._table)
    QVBoxLayout(result).addWidget(self._table)
    outer.insertWidget(0, params)
    outer.insertWidget(1, result, 1)
    close = self.findChild(QPushButton, 'initCloseButton')
    footer(self, _layoutOf(self._computeButton), self._computeButton, close)


# results/06: Function object report
def _functionObject(self) -> None:
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    outer = self.layout()
    old = None
    for i in range(outer.count()):
        w = widgetAt(outer, i)
        if isinstance(w, QGroupBox) and w is not self._previewGroup:
            old = w
            break
    def box(title, name, entries):
        group = QGroupBox(title)
        group.setObjectName(name)
        f = QFormLayout(group)
        out = {}
        for key, text, field in entries:
            label = QLabel(text)
            f.addRow(label, _take(field))
            out[key] = (label, field)
        return group, f, out

    tr = self.tr
    patches = _row(self._patchesLabel, self._selectPatches, stretch=0)
    patches.setObjectName('patchesRow')
    available = _row(self._fieldSelector, self._addField, stretch=0)
    available.setObjectName('availableFieldsRow')
    expressions = _row(self._expressionSelector, self._addExpression, stretch=0)
    expressions.setObjectName('savedExpressionsRow')
    refs = _take(self._removeExpressions.parentWidget())
    saved = _row(self._savedReports, self._save, self._delete, stretch=0)
    saved.setObjectName('savedReportRow')
    savedBox, _f, _ = box(tr('Saved report'), 'savedReportBox',
                          [('saved', tr('Saved'), saved), ('name', tr('Name'), self._name)])
    functionBox = QGroupBox(tr('Function'))
    functionBox.setObjectName('functionBox')
    fl = QVBoxLayout(functionBox)
    fl.addWidget(_take(self._functionObject))
    fl.addWidget(_take(self._description))
    self._description.setProperty('role', 'caption')
    locationBox, locForm, loc = box(tr('Location'), 'locationBox',
                                    [('region', tr('Region'), self._region),
                                     ('patches', tr('Patches'), patches)])
    fieldsBox, _ff, _ = box(tr('Fields'), 'fieldsBox',
                            [('fields', tr('Fields'), self._fields),
                             ('available', tr('Available fields'), available),
                             ('expressions', tr('Saved expressions'), expressions),
                             ('refs', tr('Expression fields'), refs)])
    cutBox, _cf, _ = box(tr('Cut layers'), 'cutLayersBox',
                         [('direction', tr('Direction'), self._direction),
                          ('layers', tr('Layers'), self._layers)])
    outer.removeWidget(old)
    old.hide()
    outer.removeWidget(self._description)
    outer.removeWidget(self._previewGroup)
    for i, w in enumerate((savedBox, functionBox, locationBox, fieldsBox, cutBox)):
        outer.insertWidget(i, w)
    # Result (after Compute), then the preview collapsed and last above the footer
    self._gw6ResultBox = QGroupBox(tr('Result'))
    self._gw6ResultBox.setObjectName('resultBox')
    QVBoxLayout(self._gw6ResultBox)
    self._gw6ResultBox.hide()
    outer.insertWidget(5, self._gw6ResultBox)
    preview = CollapsibleGroup(tr('Generated Function Object (preview)'), 'previewSection', self)
    self._previewGroup.setTitle('')
    preview.setBodyWidget(self._previewGroup)
    outer.insertWidget(6, preview)
    self._gw6Preview = preview
    # hidden (not greyed) unless the function takes them: the dialog's own enable rule decides
    followEnabled(self._selectPatches, lambda on: locForm.setRowVisible(loc['patches'][1], on))
    followEnabled(self._fields, fieldsBox.setVisible)
    followEnabled(self._direction, cutBox.setVisible)
    self._addField.setAutoDefault(False)
    footer(self, _layoutOf(self._compute), self._compute, self._close)


def _foShowResultRows(original):
    def _showResultRows(self, rows):
        original(self, rows)
        box = getattr(self, '_gw6ResultBox', None)
        table = getattr(self, '_results', None)
        if box is not None and table is not None and table.parentWidget() is not box:
            _take(table)
            box.layout().addWidget(table)
            table.setParent(box)
            table.show()
        if box is not None and table is not None:
            box.show()
    _showResultRows.__wrapped__ = original
    from functools import update_wrapper; update_wrapper(_showResultRows, original)   # keep annotations (FF-0770)
    _showResultRows.__name__ = '_showResultRows'
    return _showResultRows


# results/07: DPM summary
def _dpm(self) -> None:
    outer = self.layout()
    form = None
    for i in range(outer.count()):
        lay = layoutAt(outer, i)
        if isinstance(lay, QFormLayout):
            form = lay
    strip = QGroupBox(self.tr('Filter'))
    strip.setObjectName('filterBox')
    row = QHBoxLayout(strip)
    row.addWidget(QLabel(self.tr('Cloud filter')))
    row.addWidget(_take(self._cloudFilter), 1)
    row.addWidget(_take(self._latestOnly))
    row.addWidget(_take(self._includeEmpty))
    if form is not None:
        outer.removeItem(form)
        while form.rowCount():
            form.removeRow(0)
    outer.insertWidget(0, strip)
    self._table.horizontalHeader().setDefaultSectionSize(92)   # all 10 columns show at the default width
    self.resize(max(self.width(), 1000), self.height())
    refresh = self.findChild(QPushButton, 'initRefresh')
    close = self.findChild(QPushButton, 'initClose')
    footer(self, _layoutOf(refresh), refresh, close)


# results/08: Collateral fields
_VOLUME = ('age', 'machNumber', 'q', 'totalPressure', 'vorticity')
_WALL = ('heatTransferCoefficient', 'wallHeatFlux', 'wallShearStress', 'wallYPlus')


def _collateral(self) -> None:
    ui = self._ui
    ui.q.setText(self.tr('Q (Q-criterion)'))
    holder = QWidget(self)
    holder.setObjectName('collateralBoxes')
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    for title, name, keys in ((self.tr('Volume fields'), 'volumeFieldsBox', _VOLUME),
                              (self.tr('Wall fields'), 'wallFieldsBox', _WALL)):
        box = QGroupBox(title)
        box.setObjectName(name)
        lay = QVBoxLayout(box)
        for key in keys:
            lay.addWidget(_take(getattr(ui, key)))
        lay.addStretch(1)
        row.addWidget(box)
    outer = self.layout()
    buttons = _take(ui.widget_5)
    outer.removeWidget(ui.groupBox_3)
    ui.groupBox_3.hide()
    outer.insertWidget(0, holder)
    outer.addWidget(buttons)
    footer(self, ui.horizontalLayout_2, ui.compute, ui.close)
    self.adjustSize()


# --------------------------------------------------------------------------- #
def install(cls) -> None:
    name = cls.__name__
    post = {
        'SurfaceReportDialog': _surface,
        'VolumeReportDialog': _volume,
        'PointReportDialog': _point,
        'ForceReportDialog': _force,
        'FluxReportDialog': _flux,
        'FunctionObjectReportDialog': _functionObject,
        'DPMSummaryDialog': _dpm,
        'CollateralFieldsReportDialog': _collateral,
    }[name]
    _wrapInit(cls, post)
    if name == 'FunctionObjectReportDialog' and not hasattr(cls._showResultRows, '__wrapped__'):
        cls._showResultRows = _foShowResultRows(cls._showResultRows)
