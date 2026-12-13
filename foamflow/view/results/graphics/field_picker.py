#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Grouped field list with units and a search box (P4 GFX-03).

The graphic's Field combo was a flat list of display names.  ``populate``
rebuilds it as category groups (a bold, unselectable heading per group), each
field followed by its unit, read from the ``dimensions`` entry of the field's
file at the graphic's time.  Units, and kinematic pressure shown in Pa, come
from the one unit module ``foamflow.base.units.field_units`` (GH U-1, U-2).  ``installSearch`` adds a "Find field" box that hides the rows whose
text does not contain what was typed; Enter picks the first field shown.

The combo's item data stays the Field (headings carry None), so every reader
of ``currentData()`` / ``findData()`` is unchanged.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QComboBox, QLineEdit

from foamflow.base.constants import FieldCategory
from foamflow.base.units import field_units

logger = logging.getLogger(__name__)

HEADING_ROLE = Qt.ItemDataRole.UserRole + 41

# group order and titles
GROUPS = (
    ('basic', 'Solution fields'),
    ('phase', 'Phase fractions'),
    ('specie', 'Species'),
    ('userScalar', 'User-defined scalars'),
    ('collateral', 'Derived fields'),
    ('expression', 'Expressions'),
    ('geometry', 'Geometry'),
)


def groupOf(field) -> str:
    from foamflow.base.field import isExpressionField
    if isExpressionField(field):
        return 'expression'
    category = getattr(field, 'category', None)
    return category.value if isinstance(category, FieldCategory) else 'basic'


def unitText(dims) -> str:
    """'' for no dimensions, '-' for dimensionless, else SI symbols (field_units)."""
    return field_units.unitText(dims)


def readDimensions(path: Path):
    """The exponents of a field file's ``dimensions`` entry (plain or .gz), or None."""
    return field_units.readDimensions(path)


def caseUnit(caseRoot, time: str, solverName: str, region: str = '') -> str:
    """The stored unit of ``solverName`` from its file at ``time`` (region
    sub-directory, .gz, processor directories, then the 0 directory); ''
    when no file has it."""
    if caseRoot is None or not solverName:
        return ''
    return field_units.fieldUnit(caseRoot, time, solverName, region)


def defaultDisplayOf(time: str, region: str = '') -> Callable[[object], field_units.Display]:
    """field -> Display (unit, factor, tooltip) of the open case at ``time``."""
    root = field_units.openCaseRoot()

    def displayOf(field) -> field_units.Display:
        if root is None:
            return field_units.Display()
        try:
            return field_units.displayForField(field, time, root, region)
        except Exception:   # noqa: BLE001 - a missing unit never breaks the list
            logger.debug('unit of %s not found', getattr(field, 'text', field), exc_info=True)
            return field_units.Display()
    return displayOf


def defaultUnitOf(time: str, region: str = '') -> Callable[[object], str]:
    """field -> shown unit text ('Pa' for kinematic pressure unless the project
    shows kinematic values); ``.displayOf`` gives the full Display."""
    displayOf = defaultDisplayOf(time, region)

    def unitOf(field) -> str:
        return displayOf(field).unit
    unitOf.displayOf = displayOf
    return unitOf


def labelFor(field, unit: str) -> str:
    return f'{field.text} [{unit}]' if unit else field.text


def populate(combo: QComboBox, fields: list, unitOf: Optional[Callable] = None,
             tr=lambda s: s) -> None:
    """Fill ``combo`` with ``fields`` grouped by category; keeps the current
    Field selected.  Signals are blocked while it is rebuilt."""
    unitOf = unitOf or (lambda field: '')
    current = combo.currentData()
    groups: dict[str, list] = {}
    for field in fields:
        groups.setdefault(groupOf(field), []).append(field)
    blocked = combo.blockSignals(True)
    try:
        combo.clear()
        bold = QFont(combo.font())
        bold.setBold(True)
        for key, title in GROUPS + tuple((k, k) for k in groups if k not in dict(GROUPS)):
            members = groups.get(key)
            if not members:
                continue
            combo.addItem(tr(title), None)
            row = combo.count() - 1
            item = combo.model().item(row)
            if item is not None:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                item.setFont(bold)
            combo.setItemData(row, True, HEADING_ROLE)
            displayOf = getattr(unitOf, 'displayOf', None)
            for field in members:
                display = displayOf(field) if displayOf is not None else None
                if display is not None:
                    combo.addItem(display.label(field.text), field)
                    tip = f'{field.text}: {display.tooltip}' if display.tooltip else field.text
                else:
                    combo.addItem(labelFor(field, unitOf(field)), field)
                    tip = field.text
                combo.setItemData(combo.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
        index = -1
        if current is not None:
            for i in range(combo.count()):
                if combo.itemData(i) == current:
                    index = i
                    break
        combo.setCurrentIndex(index)      # a field not in the list stays unselected (-1)
    finally:
        combo.blockSignals(blocked)
    if not getattr(combo, '_ffHeadingSnap', False):
        combo._ffHeadingSnap = True
        combo.currentIndexChanged.connect(lambda row: _snapOffHeading(combo, row))


def _snapOffHeading(combo: QComboBox, row: int) -> None:
    """A heading is never the selection: an index set onto one (by code; the
    view cannot select it) moves to the first field after it."""
    if row < 0 or not isHeading(combo, row):
        return
    for i in range(row + 1, combo.count()):
        if not isHeading(combo, i):
            combo.setCurrentIndex(i)
            return


def isHeading(combo: QComboBox, row: int) -> bool:
    return bool(combo.itemData(row, HEADING_ROLE))


def firstField(combo: QComboBox, visibleOnly: bool = False) -> int:
    view = combo.view()
    for i in range(combo.count()):
        if isHeading(combo, i):
            continue
        if visibleOnly and view.isRowHidden(i):
            continue
        return i
    return -1


def applyFilter(combo: QComboBox, text: str) -> int:
    """Hide the field rows not containing ``text`` (case-insensitive) and the
    headings left empty; returns the number of fields shown."""
    needle = (text or '').strip().lower()
    view = combo.view()
    shown = 0
    heading = None
    headingHasRows = False

    def closeHeading():
        if heading is not None:
            view.setRowHidden(heading, not headingHasRows)
    for i in range(combo.count()):
        if isHeading(combo, i):
            closeHeading()
            heading, headingHasRows = i, False
            continue
        visible = not needle or needle in combo.itemText(i).lower()
        view.setRowHidden(i, not visible)
        if visible:
            shown += 1
            headingHasRows = True
    closeHeading()
    return shown


class _SearchBox(QLineEdit):
    """Enter picks the first match here instead of reaching the dialog's
    default button (QLineEdit lets Return propagate)."""

    def __init__(self, combo, parent=None):
        super().__init__(parent)
        self._combo = combo

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            pickFirstMatch(self._combo)
            event.accept()
            return
        super().keyPressEvent(event)


def pickFirstMatch(combo: QComboBox) -> int:
    """Select the first shown field unless the current one is shown."""
    current = combo.currentIndex()
    if current >= 0 and not combo.view().isRowHidden(current) and not isHeading(combo, current):
        return current
    row = firstField(combo, visibleOnly=True)
    if row >= 0:
        combo.setCurrentIndex(row)
    return row


def installSearch(combo: QComboBox, parent=None) -> QLineEdit:
    """A search box filtering ``combo``'s rows; Enter selects the first match."""
    box = _SearchBox(combo, parent)
    box.setObjectName('fieldSearch')
    box.setPlaceholderText(box.tr('Find a field…'))
    box.setToolTip(box.tr('Type part of a field name or unit to narrow the Field list; '
                          'Enter picks the first match.'))
    box.textChanged.connect(lambda text: applyFilter(combo, text))
    return box
