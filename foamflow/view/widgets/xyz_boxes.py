# -*- coding: utf-8 -*-
"""One place for typing a point or a direction: three boxes X, Y and Z.

``xyzBoxes(edit)`` puts three boxes in place of a one-line "x, y, z" field. The field stays behind them, hidden, as
the value the window reads and writes: setting its text fills the boxes, typing in a box rewrites its text. Its name,
its signals and the text it holds do not change, so saved projects, commands and window code stay as they are.

* Three numbers pasted into one box ("3, 0, 0", also with spaces, semicolons or brackets) fill all three.
* A box that does not hold one number has a red frame. A comma inside a number is refused, never read as the start
  of the next number.
* ``PointsTable`` does the same for a list of points: one row for each, with an empty row at the end to type in.
* ``limitPair(low, high)`` marks an axis whose minimum is larger than its maximum.
"""
import math
import re

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (QApplication, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

AXES = 'XYZ'
_BREAKS = re.compile(r'[\s,;()\[\]]+')
_PASTED = 5         # the shortest three numbers, "1 2 3"


def splitVector(text) -> list:
    """The parts of a vector text, whatever separates them."""
    return [part for part in _BREAKS.split(str(text or '')) if part]


def number(text):
    """The finite number in ``text``, else None."""
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and '_' not in str(text) else None


def threeNumbers(text):
    """The three number texts in ``text``, else None."""
    parts = splitVector(text)
    return parts if len(parts) == 3 and all(number(p) is not None for p in parts) else None


def _inserted(old: str, new: str) -> str:
    """What one edit put in: ``new`` without what it shares with ``old`` at both ends."""
    a = 0
    while a < min(len(old), len(new)) and old[a] == new[a]:
        a += 1
    b = 0
    while b < min(len(old), len(new)) - a and old[-1 - b] == new[-1 - b]:
        b += 1
    return new[a:len(new) - b]


class XyzBoxes(QWidget):
    """The three boxes of one "x, y, z" field (``carrier``)."""

    def __init__(self, carrier: QLineEdit, unit=None, separator: str = ', '):
        super().__init__(carrier.parentWidget())
        self.carrier, self._separator = carrier, separator
        self._busy, self._partner = False, None
        self._tip = carrier.toolTip()
        self.setObjectName(f'{carrier.objectName()}_boxes')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.boxes = []
        for axis in AXES:
            box = QLineEdit(self)
            box.setPlaceholderText(axis)
            box.setMinimumWidth(44)
            layout.addWidget(box, 1)
            self.boxes.append(box)
            box.textChanged.connect(self._toCarrier)
            box.textEdited.connect(lambda text, b=box: self._edited(b, text))
            box.editingFinished.connect(carrier.editingFinished)
            box.setProperty('typedBefore', '')
        if unit:
            layout.addWidget(QLabel(unit, self))
        carrier.setParent(self)
        carrier.hide()
        carrier.setFocusProxy(self.boxes[0])
        self.setFocusProxy(self.boxes[0])
        carrier.textChanged.connect(self._toBoxes)
        carrier.installEventFilter(_Follower(self))
        self.nameBoxes()
        self.setBoxesEnabled(carrier.isEnabledTo(self))
        self._toBoxes(carrier.text())

    def nameBoxes(self) -> None:
        """The boxes are named after the field; call it when the field got its name later."""
        name = self.carrier.objectName()
        self.setObjectName(f'{name}_boxes')
        for box, axis in zip(self.boxes, AXES):
            box.setObjectName(f'{name}_{axis.lower()}')
            box.setAccessibleName(f'{self.carrier.accessibleName() or name} {axis}')

    def setBoxesEnabled(self, on: bool) -> None:
        for box in self.boxes:
            box.setEnabled(on)
            box.setReadOnly(self.carrier.isReadOnly())

    # ------------------------------------------------------------- both ways
    def _toBoxes(self, text) -> None:
        if self._busy:
            return
        parts = splitVector(text)
        if len(parts) != 3:         # not a vector: shown as it is, for the user to correct
            parts = [str(text or '').strip(), '', '']
        self._put(parts)
        self.check()

    def _put(self, parts) -> None:
        busy, self._busy = self._busy, True
        try:
            for box, part in zip(self.boxes, parts):
                if box.text() != part:
                    box.setText(part)
                    box.setCursorPosition(0)
                box.setProperty('typedBefore', part)
        finally:
            self._busy = busy

    def _edited(self, box, text) -> None:
        old = str(box.property('typedBefore') or '')
        box.setProperty('typedBefore', text)
        pasted = _inserted(old, text)
        parts = threeNumbers(pasted) if len(pasted) >= _PASTED else None
        if parts is None and len(pasted) > 1:       # "0, 1, 2" pasted over a 0: the two share their start
            parts = threeNumbers(text)
        if parts:
            self._put(parts)
            self._toCarrier()

    def _toCarrier(self, *_) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            self.carrier.setText(self.text())
        finally:
            self._busy = False
        self.check()

    def text(self) -> str:
        """The field's text. A box with a comma or a space inside is put in quotes, so that no reader can take
        "1,5" as two numbers."""
        parts = [box.text().strip() for box in self.boxes]
        if not any(parts):
            return ''
        return self._separator.join(f'"{p}"' if _BREAKS.search(p) else p for p in parts)

    # ----------------------------------------------------------------- marks
    def values(self) -> list:
        return [number(box.text()) for box in self.boxes]

    def limitWith(self, high) -> None:
        """This row is a minimum, ``high`` its maximum."""
        self._partner, high._partner = (high, 'low'), (self, 'high')
        self.check()

    def _overLimit(self, index) -> bool:
        if self._partner is None:
            return False
        other, role = self._partner
        a, b = self.values()[index], other.values()[index]
        if a is None or b is None:
            return False
        return a > b if role == 'low' else a < b

    def problem(self, index) -> str:
        text = self.boxes[index].text().strip()
        if not text:
            return self.tr('A number is missing here.') if any(b.text().strip() for b in self.boxes) else ''
        if number(text) is None:
            if ',' in text:
                return self.tr('A number has a point, not a comma: 1.5')
            return self.tr('This is not a number.')
        if self._overLimit(index):
            return self.tr('The minimum is larger than the maximum.')
        return ''

    def check(self, *_, other: bool = True) -> None:
        for index, box in enumerate(self.boxes):
            problem = self.problem(index)
            box.setToolTip(problem or self._tip)
            if bool(problem) != bool(box.property('invalid')):
                box.setProperty('invalid', bool(problem))
                from foamflow.view.widgets.inline_number_check import INVALID_STYLE
                box.setStyleSheet(INVALID_STYLE if problem else '')
        if other and self._partner is not None:
            self._partner[0].check(other=False)


class _Follower(QObject):
    """The boxes are enabled, named and explained as their field is."""

    def __init__(self, boxes):
        super().__init__(boxes)
        self._boxes = boxes

    def eventFilter(self, carrier, event):
        kind, boxes = event.type(), self._boxes
        if kind in (QEvent.Type.EnabledChange, QEvent.Type.ReadOnlyChange):
            boxes.setBoxesEnabled(carrier.isEnabledTo(boxes))
        elif kind == QEvent.Type.ToolTipChange:
            for row in getattr(boxes, 'rows', (boxes,)):
                row._tip = carrier.toolTip()
                row.check()
        elif kind == QEvent.Type.StyleChange and isinstance(boxes, XyzBoxes):
            if carrier.styleSheet():        # the form marks its field as wrong
                for box in boxes.boxes:
                    box.setStyleSheet(carrier.styleSheet())
            else:
                for box in boxes.boxes:
                    box.setProperty('invalid', None)
                    box.setStyleSheet('')
                boxes.check()
        elif kind == QEvent.Type.ShowToParent and not carrier.isHidden():
            carrier.hide()          # a window that shows its fields again shows the boxes
        return False


class LimitBoxes(QWidget):
    """Two rows, minimum and maximum, for a one-line field that holds all six limits of a box.

    ``paired``: the field reads xmin, xmax, ymin, ymax, zmin, zmax; else xmin, ymin, zmin, xmax, ymax, zmax."""

    def __init__(self, carrier: QLineEdit, paired: bool = False, unit=None, separator: str = ', '):
        super().__init__(carrier.parentWidget())
        self.carrier, self._paired, self._separator, self._busy = carrier, paired, separator, False
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.rows = []
        for line, (end, label) in enumerate((('min', self.tr('Min')), ('max', self.tr('Max')))):
            inner = QLineEdit(self)
            inner.setObjectName(f'{carrier.objectName()}_{end}')
            inner.setToolTip(carrier.toolTip())
            row = XyzBoxes(inner, unit)
            layout.addWidget(QLabel(label, self), line, 0)
            layout.addWidget(row, line, 1)
            inner.textChanged.connect(self._toCarrier)
            inner.editingFinished.connect(carrier.editingFinished)
            self.rows.append(row)
        limitPair(*self.rows)
        carrier.setParent(self)
        carrier.hide()
        carrier.setFocusProxy(self.rows[0].boxes[0])
        carrier.textChanged.connect(self._toBoxes)
        carrier.installEventFilter(_Follower(self))
        self.setObjectName(f'{carrier.objectName()}_boxes')
        self.setBoxesEnabled(carrier.isEnabledTo(self))
        self._toBoxes(carrier.text())

    def setBoxesEnabled(self, on: bool) -> None:
        for row in self.rows:
            row.carrier.setEnabled(on)

    def check(self) -> None:
        for row in self.rows:
            row.check()

    def _toBoxes(self, text) -> None:
        if self._busy:
            return
        parts = splitVector(text)
        if len(parts) != 6:         # not six numbers: shown as it is, for the user to correct
            low, high = [str(text or '').strip()], []
        else:
            low, high = (parts[0::2], parts[1::2]) if self._paired else (parts[:3], parts[3:])
        self._busy = True
        try:
            for row, own in zip(self.rows, (low, high)):
                row.carrier.setText(', '.join(own))
        finally:
            self._busy = False

    def _toCarrier(self, *_) -> None:
        if self._busy:
            return
        low, high = ([f'"{t}"' if _BREAKS.search(t) else t for t in (b.text().strip() for b in row.boxes)]
                     for row in self.rows)
        parts = [v for pair in zip(low, high) for v in pair] if self._paired else low + high
        self._busy = True
        try:
            self.carrier.setText(self._separator.join(parts) if any(parts) else '')
        finally:
            self._busy = False


class _Cells(QTableWidget):
    """Rows of three numbers; pasting from a spreadsheet and Delete work on the selected cells."""

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Paste) and self.parent().paste(QApplication.clipboard().text()):
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.parent().removeSelected()
            return
        super().keyPressEvent(event)


class PointsTable(QWidget):
    """A table X, Y, Z for a one-line list of points ("x y z; x y z")."""

    def __init__(self, carrier: QLineEdit, unit=None, separator: str = ' ', lines: int = 5):
        super().__init__(carrier.parentWidget())
        self.carrier, self._separator, self._busy, self._tip = carrier, separator, False, carrier.toolTip()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = _Cells(1, 3, self)
        self.table.setObjectName(f'{carrier.objectName()}_table')
        self.table.setHorizontalHeaderLabels([f'{axis} [{unit}]' if unit else axis for axis in AXES])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        height = self.table.verticalHeader().defaultSectionSize()
        self.table.setMinimumHeight(height * (lines + 1) + 4)
        self.remove = QPushButton(self.tr('Remove point'), self)
        self.remove.setObjectName(f'{carrier.objectName()}_remove')
        self.remove.setAutoDefault(False)
        self.remove.clicked.connect(self.removeRows)
        layout.addWidget(self.table)
        layout.addWidget(self.remove, 0, Qt.AlignmentFlag.AlignLeft)
        carrier.setParent(self)
        carrier.hide()
        carrier.setFocusProxy(self.table)
        self.setObjectName(f'{carrier.objectName()}_boxes')
        carrier.textChanged.connect(self._toTable)
        carrier.installEventFilter(_Follower(self))
        self.table.itemChanged.connect(self._toCarrier)
        self.table.itemSelectionChanged.connect(self._offerRemove)
        self.setBoxesEnabled(carrier.isEnabledTo(self))
        self._toTable(carrier.text())

    def setBoxesEnabled(self, on: bool) -> None:
        self.table.setEnabled(on)
        self._offerRemove()

    def _offerRemove(self) -> None:
        self.remove.setEnabled(self.table.isEnabled() and any(self._row(r) for r in self._selectedRows()))

    def _selectedRows(self) -> list:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _row(self, index) -> list:
        """The texts of a row, [] when it is empty."""
        cells = [self.table.item(index, c) for c in range(3)]
        texts = [cell.text().strip() if cell is not None else '' for cell in cells]
        return texts if any(texts) else []

    def _toTable(self, text) -> None:
        if self._busy:
            return
        rows = [splitVector(part) for part in str(text or '').split(';') if part.strip()]
        self._busy = True
        try:
            self.table.setRowCount(len(rows) + 1)
            for r in range(len(rows) + 1):
                parts = rows[r] if r < len(rows) else []
                parts = (parts if len(parts) <= 3 else parts[:2] + [' '.join(parts[2:])]) + [''] * 3
                for c in range(3):
                    self.table.setItem(r, c, QTableWidgetItem(parts[c]))
        finally:
            self._busy = False
        self.check()

    def _toCarrier(self, *_) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            if self._row(self.table.rowCount() - 1):        # always one empty row to type in
                self.table.insertRow(self.table.rowCount())
            rows = [self._row(r) for r in range(self.table.rowCount())]
            self.carrier.setText('; '.join(
                self._separator.join(f'"{t}"' if _BREAKS.search(t) else t or '?' for t in row) for row in rows if row))
        finally:
            self._busy = False
        self.check()

    def check(self) -> None:
        busy, self._busy = self._busy, True
        try:
            for r in range(self.table.rowCount()):
                texts = self._row(r)
                for c in range(3):
                    item = self.table.item(r, c)
                    if item is None:
                        item = QTableWidgetItem('')
                        self.table.setItem(r, c, item)
                    bad = bool(texts) and number(texts[c]) is None
                    item.setData(Qt.ItemDataRole.BackgroundRole, QColor(211, 47, 47, 90) if bad else None)
                    item.setToolTip(self.tr('A number is missing here.') if bad and not texts[c]
                                    else self.tr('A number has a point, not a comma: 1.5') if bad and ',' in texts[c]
                                    else self.tr('This is not a number.') if bad else self._tip)
        finally:
            self._busy = busy
        self._offerRemove()

    def paste(self, text) -> bool:
        """Rows of three numbers from a spreadsheet, a file or this field's own text go in from the current row on."""
        rows = [threeNumbers(line) for line in re.split(r'[\r\n;]+', str(text or '')) if line.strip()]
        rows = [row for row in rows if row]
        if not rows:
            return False            # one number: the cell takes it
        at = max(0, self.table.currentRow())
        have = [self._row(r) for r in range(self.table.rowCount())]
        texts = have[:at] + rows + have[at + len(rows):]
        self.carrier.setText('; '.join(self._separator.join(t or '?' for t in row) for row in texts if row))
        return True

    def removeSelected(self) -> None:
        """Delete: whole rows when they are fully selected, else the selected cells."""
        self._busy = True
        try:
            for index in self.table.selectedIndexes():
                item = self.table.item(index.row(), index.column())
                if item is not None:
                    item.setText('')
        finally:
            self._busy = False
        self._toCarrier()
        self._toTable(self.carrier.text())

    def removeRows(self) -> None:
        rows = self._selectedRows()
        self._busy = True
        try:
            for r in reversed(rows):
                self.table.removeRow(r)
            if not self.table.rowCount() or self._row(self.table.rowCount() - 1):
                self.table.insertRow(self.table.rowCount())
        finally:
            self._busy = False
        self._toCarrier()


def xyzBoxes(carrier: QLineEdit, unit=None, separator: str = ', ') -> XyzBoxes:
    """The boxes for ``carrier``; put the returned row where the field would be."""
    return XyzBoxes(carrier, unit, separator)


def replaceField(carrier: QLineEdit, unit=None, separator: str = ', ', make=XyzBoxes, **options):
    """Put boxes where ``carrier`` stands in its layout. Returns them, or None when it stands in no layout.
    ``make=LimitBoxes`` for a field with the six limits of a box."""
    parent = carrier.parentWidget()
    layout = parent.layout() if parent is not None else None
    if layout is None:
        return None
    holder = QWidget(parent)            # keeps the place while the field moves behind the boxes
    if layout.replaceWidget(carrier, holder, Qt.FindChildOption.FindChildrenRecursively) is None:
        holder.deleteLater()
        return None
    boxes = make(carrier, unit=unit, separator=separator, **options)
    layout.replaceWidget(holder, boxes, Qt.FindChildOption.FindChildrenRecursively)
    holder.deleteLater()
    boxes.show()
    return boxes


def limitPair(low: XyzBoxes, high: XyzBoxes) -> None:
    """Mark an axis whose minimum is larger than its maximum, in both rows."""
    low.limitWith(high)


def boxesOf(carrier):
    """The boxes in front of ``carrier``, else None."""
    parent = carrier.parentWidget() if carrier is not None else None
    return parent if isinstance(parent, (XyzBoxes, LimitBoxes, PointsTable)) else None


def rowWidget(field):
    """What stands in the layout for ``field``: its boxes, or the field itself."""
    return boxesOf(field) or field
