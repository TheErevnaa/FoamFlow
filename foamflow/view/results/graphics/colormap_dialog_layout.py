#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""UI2 A7 (UI-E-002, UI-A-008, UI-E-005, UI-E-007): the colour-scale dialog regrouped.

The dialog used to stack ``Advanced legend options`` (15 rows) and ``More
colour-map options`` (30 rows) under the .ui form, so it needed far more room than
a screen has.  ``regroup(dialog)`` keeps every control (same widgets, same object
names, same save path) and lays them out in four tabs of small named sections:

    Range       Scale range | Out-of-range colours
    Colour map  Map | Control points | Field default
    Legend      Labels | Text and box
    Position    Place (presets Bottom / Right / Top / Left, orientation, x y w h)

and gives the .ui's Range area the shared four-way ``Range`` box (PKG-10).
A row nobody lists lands in "Other" so a control can never be dropped.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QSizePolicy, QTabWidget, QVBoxLayout, QWidget)

from foamflow.base.graphic import props_xml as P
from foamflow.view.results.graphics import colormap_legend_presets as LP
from foamflow.view.results.graphics import colormap_range_modes as RM


def _takeRows(form: QFormLayout) -> list[tuple]:
    """Every row of ``form`` as (label widget | None, field widget | None)."""
    rows = []
    while form.rowCount():
        taken = form.takeRow(0)
        label = taken.labelItem.widget() if taken.labelItem is not None else None
        field = taken.fieldItem.widget() if taken.fieldItem is not None else None
        rows.append((label, field))
    return rows


def _key(label, field):
    return field if field is not None else label


def _newForm(group: QGroupBox) -> QFormLayout:
    form = QFormLayout(group)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return form


def _addRow(form: QFormLayout, label, field) -> None:
    if label is not None and field is not None:
        form.addRow(label, field)
    elif field is not None:
        form.addRow(field)
    elif label is not None:
        form.addRow(label)


def regroup(dialog) -> QTabWidget | None:
    """Re-house the dialog's option rows in tabs / sections; returns the tab box."""
    x = getattr(dialog, '_p4Extras', None)
    advanced = getattr(dialog, '_quickPreset', None)
    if x is None or advanced is None:
        return None
    advancedBox = advanced.parentWidget()
    rows = {}
    for form in (advancedBox.layout(), x.form):
        for label, field in _takeRows(form):
            rows[id(_key(label, field))] = (label, field)
    d = dialog
    tr = dialog.tr

    place = _presetRow(dialog)
    spec = (
        (tr('Range'), (
            (tr('Scale range'), (x.rescaleVisible, x.lockRange, x.centre, x.linkGroup,
                                 x.sharedLegend, x.histogram)),
            (tr('Out-of-range colours'), (d._belowColor, d._aboveColor,
                                          d._useAboveRangeColor)),
        )),
        (tr('Colour map'), (
            (tr('Map'), (d._quickPreset, x.reverse, d._logScale, d._banded, x.opacity,
                         x.nanPair)),
            (tr('Control points'), (x.usePoints, x.points, x.pointButtons,
                                    d._importPreset)),
            (tr('Field default'), (x.defaultButtons, x.defaultNote)),
        )),
        (tr('Legend'), (
            (tr('Labels'), (d._title, x.units, d._labelCount, d._labelFormat, x.ticks,
                            x.rangeLabels)),
            (tr('Text and box'), (x.fontFamily, x.fontSize, x.textPair,
                                  x.backgroundPair, x.framePair)),
        )),
        (tr('Position'), (
            (tr('Place'), (d._autoPosition, place, d._orientation, d._legendX, d._legendY, d._legendW,
                           d._legendH)),
        )),
    )

    tabs = QTabWidget()
    tabs.setObjectName('cmapSections')
    used = set()
    for tabTitle, groups in spec:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(6, 6, 6, 6)
        for title, widgets in groups:
            column.addWidget(_group(title, widgets, rows, used, place))
        column.addStretch(1)
        tabs.addTab(page, tabTitle)
    leftovers = [pair for key, pair in rows.items() if key not in used]
    if leftovers:                       # a row nobody listed is kept, never dropped
        page = QWidget()
        column = QVBoxLayout(page)
        group = QGroupBox(tr('Other'))
        form = _newForm(group)
        for label, field in leftovers:
            _addRow(form, label, field)
        column.addWidget(group)
        column.addStretch(1)
        tabs.addTab(page, tr('Other'))

    layout = dialog.layout()
    at = layout.indexOf(advancedBox)
    layout.insertWidget(at if at >= 0 else layout.count() - 1, tabs)
    advancedBox.setVisible(False)
    x.box.setVisible(False)
    dialog._cmapTabs = tabs
    _rangeBox(dialog)
    return tabs


def _group(title, widgets, rows, used, place) -> QGroupBox:
    group = QGroupBox(title)
    form = _newForm(group)
    for widget in widgets:
        if widget is place:
            form.addRow(place.label, place)
            continue
        found = rows.get(id(widget))
        if found is None:
            continue
        used.add(id(widget))
        _addRow(form, *found)
    return group


# --------------------------------------------------------------------------- #
# Position: presets (UI-E-007)
# --------------------------------------------------------------------------- #
def _presetRow(dialog) -> QComboBox:
    tr = dialog.tr
    box = QComboBox()
    box.setObjectName('legendPreset')
    for name in LP.ORDER:
        box.addItem(tr(LP.PRESETS[name][0]), name)
    box.addItem(tr('Where I drag it'), 'free')
    box.label = QLabel(tr('Preset'))
    box.setToolTip(tr('Put the legend at an edge of the view. You can also drag it in '
                      'the view; the numbers below stay editable.'))
    d = dialog
    here = LP.nearestPreset(d._legendX.value(), d._legendY.value(),
                            d._legendW.value(), d._legendH.value())
    box.setCurrentIndex(max(0, box.findData(here or 'free')))
    box.activated.connect(lambda *_: LP.applyPreset(   # FF-0749: a chosen preset is a placement
        box.currentData(), d._orientation, d._legendX, d._legendY, d._legendW, d._legendH) and d._autoPosition.setChecked(False))
    return box


# --------------------------------------------------------------------------- #
# Range: one vocabulary (PKG-10, UI-E-005)
# --------------------------------------------------------------------------- #
def _rangeBox(dialog) -> QComboBox | None:
    ui = dialog._ui
    host = ui.useCustomRange.parentWidget().layout()
    if host is None:
        return None
    graphic = dialog._graphic
    dialog._globalRange = P.getStr(graphic.renderOptions or {}, RM.RANGE_KEY, '') == 'global'
    dialog._rangeModeTouched = False

    row = QWidget()
    line = QHBoxLayout(row)
    line.setContentsMargins(0, 0, 0, 0)
    line.addWidget(QLabel(dialog.tr('Range')))
    combo = QComboBox()
    combo.setObjectName('cmapRangeMode')
    for mode, label, tip in RM.MODES:
        combo.addItem(dialog.tr(label), mode)
        combo.setItemData(combo.count() - 1, dialog.tr(tip), Qt.ItemDataRole.ToolTipRole)
    combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    line.addWidget(combo, 1)
    host.insertWidget(host.indexOf(ui.useCustomRange), row)
    # the two check boxes it replaces stay (hidden): they are what OK reads
    ui.useCustomRange.setVisible(False)
    ui.relevantScaffoldsOnly.setVisible(False)
    dialog._rangeMode = combo
    dialog._rangeModeRow = row

    def mode() -> str:
        if ui.useCustomRange.isChecked():
            return RM.CUSTOM
        if ui.relevantScaffoldsOnly.isChecked():
            return RM.VISIBLE
        return RM.ALL_TIMES if dialog._globalRange else RM.TIME

    def follow(*_):
        index = combo.findData(mode())
        if index >= 0 and combo.currentIndex() != index:
            combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(False)

    def picked(*_):
        chosen = combo.currentData()
        dialog._rangeModeTouched = True
        dialog._globalRange = chosen == RM.ALL_TIMES
        if chosen == RM.CUSTOM:
            _seedCustom(ui)
        ui.relevantScaffoldsOnly.setChecked(chosen == RM.VISIBLE)
        ui.useCustomRange.setChecked(chosen == RM.CUSTOM)

    def typed(*_):
        # typing Min or Max IS choosing a custom range
        if not ui.useCustomRange.isChecked():
            ui.useCustomRange.setChecked(True)

    ui.useCustomRange.toggled.connect(follow)
    ui.relevantScaffoldsOnly.toggled.connect(follow)
    combo.activated.connect(picked)
    ui.customRangeMin.textEdited.connect(typed)
    ui.customRangeMax.textEdited.connect(typed)
    follow()
    return combo


def _seedCustom(ui) -> None:
    """Custom starting from nothing begins at the range now shown."""
    if RM.typedRangeValid(ui.customRangeMin.text(), ui.customRangeMax.text()) is None:
        ui.customRangeMin.setText(ui.rangeMin.text())
        ui.customRangeMax.setText(ui.rangeMax.text())
