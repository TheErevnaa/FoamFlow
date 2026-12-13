#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fit a Solution page to the fixed 420 px settings panel (UI2, PKG-01/02/03).

The Setup and Solution panels are one 420 px wide.  Nothing is widened to make
a page fit; these helpers make the content give way instead:

inlineScrollArea
    Take the page's own QScrollArea out so the page has the one scroll bar of
    the shell's scroll area (PKG-02).
wrapCheckBoxes / wrapLabels
    Long check-box captions and labels word-wrap.
fitPanel
    Form rows wrap, combos shrink to ~12 characters (full text in the tooltip),
    number fields are about 100 px wide.
twoLineButton
    Break a long button caption over two lines; the full text is the tooltip.
fitTable / ExpandTableButton
    Tables show about 8 rows with columns sized to the contents and the last one
    stretching, cut cells get a tooltip, and a wide table can be opened in a
    pop-out while editing.
"""
from __future__ import annotations

import weakref

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QDoubleValidator, QIntValidator
from PySide6.QtWidgets import (QAbstractScrollArea, QCheckBox, QComboBox, QDialog, QFormLayout,
                               QHeaderView, QLabel, QLineEdit, QPushButton, QSizePolicy,
                               QTableView, QToolButton, QToolTip, QVBoxLayout, QWidget)

from foamflow.view.widgets.narrow_widgets import WrapCheckBox, fitFormsAndCombos

PANEL_WIDTH = 420
NUMBER_FIELD_WIDTH = 100
COMBO_MIN_CHARS = 12
CAPTION_WRAP_CHARS = 24
TABLE_ROWS = 8


def inlineScrollArea(ui, name: str = 'scrollArea') -> QWidget:
    """Remove the inner scroll area ``ui.<name>``; its contents take its place
    in the page's layout.  ``ui.<name>`` then names the contents widget, so
    code that enables or disables the whole body keeps working."""
    area = getattr(ui, name)
    contents = area.takeWidget()
    parent = area.parentWidget()
    layout = parent.layout()
    index = layout.indexOf(area)
    layout.removeWidget(area)
    area.setParent(None)
    area.deleteLater()
    contents.setParent(parent)
    contents.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    layout.insertWidget(index, contents)
    contents.show()
    setattr(ui, name, contents)
    return contents


def _layoutOf(widget: QWidget):
    """The layout that directly holds ``widget`` (searching nested layouts)."""
    parent = widget.parentWidget()
    if parent is None or parent.layout() is None:
        return None
    stack = [parent.layout()]
    while stack:
        lay = stack.pop()
        if lay.indexOf(widget) >= 0:
            return lay
        from foamflow.view.widgets.layout_items import childLayouts  # no itemAt() wrappers
        stack.extend(childLayouts(lay))
    return None


def wrapCheckBoxes(root: QWidget, ui=None, minChars: int = CAPTION_WRAP_CHARS) -> None:
    """Swap every plain QCheckBox under ``root`` whose caption is longer than
    ``minChars`` for a WrapCheckBox with the same name, state and tooltip.  Call
    it right after setupUi, before any signal is connected.  ``ui`` (the
    generated Ui object) is repointed to the new box."""
    for box in root.findChildren(QCheckBox):
        if isinstance(box, WrapCheckBox) or len(box.text()) <= minChars:
            continue
        lay = _layoutOf(box)
        if lay is None:
            continue
        new = WrapCheckBox(box.text(), box.parentWidget())
        new.setObjectName(box.objectName())
        new.setToolTip(box.toolTip())
        new.setChecked(box.isChecked())
        new.setEnabled(box.isEnabled())
        if isinstance(lay, QFormLayout):
            row, role = lay.getWidgetPosition(box)
            lay.removeWidget(box)
            lay.setWidget(row, role, new)
        else:
            lay.replaceWidget(box, new)
        if ui is not None and getattr(ui, box.objectName(), None) is box:
            setattr(ui, box.objectName(), new)
        box.setParent(None)
        box.deleteLater()


def twoLineButton(button: QPushButton, lines: tuple[str, str] | None = None) -> None:
    """Show a long caption on two lines; the full caption is the tooltip."""
    full = button.text()
    if lines is None:
        words = full.split(' ')
        if len(words) < 2:
            return
        best, bestGap = 1, None
        for i in range(1, len(words)):
            gap = abs(len(' '.join(words[:i])) - len(full) / 2)
            if bestGap is None or gap < bestGap:
                best, bestGap = i, gap
        lines = (' '.join(words[:best]), ' '.join(words[best:]))
    button.setText('\n'.join(lines))
    if not button.toolTip():
        button.setToolTip(full)


def fitNumberFields(root: QWidget, width: int = NUMBER_FIELD_WIDTH) -> None:
    """Number fields are about ``width`` px; only line edits that carry a number
    validator are touched."""
    for edit in root.findChildren(QLineEdit):
        if edit.objectName().startswith('qt_'):
            continue
        if isinstance(edit.validator(), (QDoubleValidator, QIntValidator)):
            edit.setMinimumWidth(min(edit.minimumWidth() or width, width))
            edit.setMaximumWidth(width)


def wrapLabels(root: QWidget, minChars: int = CAPTION_WRAP_CHARS) -> None:
    """Word-wrap long plain-text labels; the tooltip keeps the whole text."""
    for label in root.findChildren(QLabel):
        if label.wordWrap() or label.pixmap() is not None or len(label.text()) <= minChars:
            continue
        if label.objectName().startswith('qt_') or '<' in label.text():
            continue
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        if not label.toolTip():
            label.setToolTip(label.text())


def comboTooltips(root: QWidget) -> None:
    """A combo whose text is cut shows the whole selected text as its tooltip."""
    for combo in root.findChildren(QComboBox):
        if combo.property('uiFitTip'):
            continue
        combo.setProperty('uiFitTip', True)
        base = combo.toolTip()

        def update(_=None, combo=combo, base=base):
            text = combo.currentText()
            combo.setToolTip(f'{base}\n{text}' if base and text and text not in base else (base or text))
        combo.currentTextChanged.connect(update)
        update()


def fitPanel(root: QWidget, ui=None, *, combos: int = COMBO_MIN_CHARS,
             checkBoxes: bool = True, labels: bool = True, numbers: bool = True) -> None:
    """The fit pass for a page (call at the end of __init__)."""
    if checkBoxes:
        wrapCheckBoxes(root, ui)
    if labels:
        wrapLabels(root)
    fitFormsAndCombos(root, combos)
    comboTooltips(root)
    if numbers:
        fitNumberFields(root)


# -- theme colours that follow a live theme switch --------------------------

_THEMED_COLOURS: 'weakref.WeakKeyDictionary' = weakref.WeakKeyDictionary()
_themeHooked = False


def _reapplyThemedColours(*_):
    for widget, colour in list(_THEMED_COLOURS.items()):
        try:
            widget.setStyleSheet(f'color: {colour()};')
        except RuntimeError:        # the widget was deleted under us
            pass


def setThemedColor(widget: QWidget, colour) -> None:
    """Give ``widget`` the text colour ``colour()`` (a theme-token lookup, e.g.
    ``status_colors.danger``) and re-read it when the theme changes, so no hex
    value taken at build time goes stale (UI-A-088, UI-B-026)."""
    global _themeHooked
    if not _themeHooked:
        from foamflow.view.theming import themeManager
        themeManager.themeChanged.connect(_reapplyThemedColours)
        _themeHooked = True
    _THEMED_COLOURS[widget] = colour
    widget.setStyleSheet(f'color: {colour()};')


# -- tables ----------------------------------------------------------------

class _CellTips(QObject):
    """Tooltip a cell whose text is cut by the column width."""

    def __init__(self, table):
        super().__init__(table)
        self._table = table
        table.viewport().installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.ToolTip:
            index = self._table.indexAt(event.pos())
            if index.isValid():
                text = index.data(Qt.ItemDataRole.DisplayRole)
                if text and not index.data(Qt.ItemDataRole.ToolTipRole):
                    width = self._table.fontMetrics().horizontalAdvance(str(text)) + 12
                    if width > self._table.visualRect(index).width():
                        QToolTip.showText(event.globalPos(), str(text), self._table)
                        return True
        return False


def fitTable(table: QTableView, rows: int = TABLE_ROWS, *, stretchLast: bool = True,
             hscroll: bool = False) -> None:
    """About ``rows`` rows high, columns sized to the contents with the last one
    stretching, a tooltip on cut cells and no sideways bar."""
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    if stretchLast and header.count():
        # the last column takes the room that is left and its text wraps
        header.setSectionResizeMode(header.count() - 1, QHeaderView.ResizeMode.Stretch)
    header.setStretchLastSection(stretchLast)
    header.setMinimumSectionSize(24)
    table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if hscroll
                                       else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    table.setWordWrap(True)
    table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
    table.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored)
    rowHeight = table.verticalHeader().defaultSectionSize() or 22
    table.setMinimumHeight((header.height() or 26) + rowHeight * rows + 4)
    table.setMaximumHeight(16777215)
    table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    _CellTips(table)


def sizeColumnsCapped(table: QTableView, maxWidth: int = 110) -> None:
    """Columns before the last take their contents' width, at most ``maxWidth``
    (a cut cell has a tooltip); the last column keeps the rest and wraps."""
    header = table.horizontalHeader()
    last = header.count() - 1
    for col in range(last):
        header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        table.resizeColumnToContents(col)
        header.resizeSection(col, min(header.sectionSize(col), maxWidth))
    table.resizeRowsToContents()


def sizeColumnsToWidgets(table: QTableView, headerPad: int = 44) -> int:
    """Each column takes the width of its header or of its cell widget (a combo
    box in a cell is not measured by ResizeToContents); the last one stretches.
    Returns the total width the columns ask for."""
    header = table.horizontalHeader()
    metrics = table.fontMetrics()
    model = table.model()
    last = header.count() - 1
    total = 0
    for col in range(header.count()):
        title = str(model.headerData(col, Qt.Orientation.Horizontal) or '')
        width = metrics.horizontalAdvance(title) + headerPad
        for row in range(model.rowCount()):
            cell = table.indexWidget(model.index(row, col))
            if cell is not None:
                width = max(width, cell.sizeHint().width() + 4)
            else:
                text = model.index(row, col).data(Qt.ItemDataRole.DisplayRole)
                if text:
                    width = max(width, metrics.horizontalAdvance(str(text)) + 16)
        total += width
        if col == last:
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
            header.setMinimumSectionSize(min(width, 120))
        else:
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(col, width)
    return total


def autoSizeColumns(table: QTableView) -> None:
    """Keep ``sizeColumnsToWidgets`` applied as rows come and go (the cell
    widgets of a new row exist only after the row is inserted)."""
    pending = []

    def run():
        pending.clear()
        sizeColumnsToWidgets(table)

    def schedule(*_):
        if not pending:
            pending.append(True)
            QTimer.singleShot(0, table, run)   # the table owns the timer: a deleted table is never sized
    table.model().rowsInserted.connect(schedule)
    table.model().rowsRemoved.connect(schedule)
    schedule()


class ExpandTableButton(QToolButton):
    """An Expand button for a table too wide for the panel: the table moves into
    a floating dialog while it is open and goes back to its place on close."""

    def __init__(self, table: QTableView, title: str, parent=None, capWidth: int = 0):
        super().__init__(parent)
        self._table = table
        self._capWidth = capWidth
        self._title = title
        self._dialog = None
        self._slot = None
        self.setText(self.tr('Expand'))
        self.setToolTip(self.tr('Open this table in a larger window'))
        self.setObjectName((table.objectName() or 'table') + '_expand')
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.clicked.connect(self.expand)

    def expand(self):
        table = self._table
        layout = _layoutOf(table)
        if layout is None or self._dialog is not None:
            return
        home = table.parentWidget()
        placeholder = QWidget(home)
        placeholder.setFixedHeight(table.height())
        layout.replaceWidget(table, placeholder)
        dlg = QDialog(self.window())
        dlg.setObjectName(self.objectName() + '_dialog')
        dlg.setWindowTitle(self._title)
        dlg.resize(820, 520)
        QVBoxLayout(dlg).addWidget(table)
        minHeight, policy = table.minimumHeight(), table.sizePolicy()
        table.setMinimumHeight(0)
        table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        table.show()
        if self._capWidth:
            for col in range(table.horizontalHeader().count()):
                table.resizeColumnToContents(col)
        self._dialog = dlg

        def restore(_=0):
            dlg.layout().removeWidget(table)
            table.setParent(home)
            table.setMinimumHeight(minHeight)
            table.setSizePolicy(policy)
            layout.replaceWidget(placeholder, table)
            placeholder.deleteLater()
            table.show()
            if self._capWidth:
                sizeColumnsCapped(table, self._capWidth)
            self._dialog = None
        dlg.finished.connect(restore)
        dlg.open()
