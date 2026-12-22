#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Small widgets for panes that must fit a narrow floating sheet (350-440 px).

A Results page sits in the shell's floating sheet, and the shell widens that
sheet to the page's ``minimumSizeHint`` (``ShellController._fitSheetToPage``).
A single long check box, a row of seven buttons or a one-line status text
therefore decides the width of the whole sheet, or clips inside a scroll area.
These pieces keep the content usable at the preset width instead:

WrapRowLayout
    A row that wraps onto further lines when the width runs out (a flow
    layout).  Its minimum width is its widest item, not the sum of all items.
WrapCheckBox
    A QCheckBox whose text word-wraps under a narrow width.
ElidedLabel
    A one-line QLabel that draws ``…`` when it does not fit; ``text()`` and the
    tooltip keep the full text.
chevronInText
    For a menu button whose text already ends in ``▾``: hide Qt's own
    menu-indicator arrow so the button shows ONE chevron, not two.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (QCheckBox, QLabel, QLayout, QSizePolicy, QSpacerItem, QStyle,
                               QStyleOptionButton, QWidget)

CHEVRON_IN_TEXT_QSS = ('QToolButton::menu-indicator, QPushButton::menu-indicator '
                       '{ image: none; width: 0px; height: 0px; }')


def fitFormsAndCombos(root, minChars: int = 10) -> None:
    """Let every form row and combo box under ``root`` give way to a narrow
    width: a form row too long for the width puts its field under its label,
    and a combo box's minimum is ``minChars`` characters, not its longest
    item (the full text still shows in the open list).  A combo already
    given a shorter minimum keeps it."""
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QComboBox, QFormLayout
    widgets = [root] + root.findChildren(QWidget)
    for w in widgets:
        lay = w.layout()
        # Nested layouts are QObject children of their layout, so find them
        # without itemAt(): a wrapped QLayoutItem stays registered after Qt
        # deletes it (a row re-housed elsewhere), and PySide 6.11 then crashes
        # building a QObject at the recycled address (dep-segv, 2026-11-06).
        layouts = [lay, *lay.findChildren(QLayout)] if lay is not None else []
        for current in layouts:
            if isinstance(current, QFormLayout):
                current.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        if isinstance(w, QComboBox):
            w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            if not 0 < w.minimumContentsLength() <= minChars:
                w.setMinimumContentsLength(minChars)
            # QComboBox caches its minimumSizeHint and neither setter above
            # clears it; a style-change event does (QComboBox::changeEvent)
            QApplication.sendEvent(w, QEvent(QEvent.Type.StyleChange))
            w.updateGeometry()


def wrapLabel(text: str = '', parent=None) -> QLabel:
    """A word-wrapped QLabel (its minimum width is a word, not the line)."""
    label = QLabel(text, parent)
    label.setWordWrap(True)
    return label


def chevronInText(button) -> None:
    """Hide the style's menu-indicator on ``button`` (its text carries ``▾``)."""
    sheet = button.styleSheet() or ''
    if CHEVRON_IN_TEXT_QSS not in sheet:
        button.setStyleSheet((sheet + '\n' if sheet else '') + CHEVRON_IN_TEXT_QSS)
    button.setProperty('chevronInText', True)


class WrapRowLayout(QLayout):
    """Left-to-right items that wrap to a new line instead of widening the row.

    ``justify=True`` widens the items of each line to fill it (a line holding
    a stretch is not justified), so a set of chips reads as a tidy block."""

    def __init__(self, parent=None, spacing: int = 4, justify: bool = False):
        super().__init__(parent)
        self._items = []
        self._space = int(spacing)
        self._justify = bool(justify)
        if parent is not None:
            self.setContentsMargins(0, 0, 0, 0)

    def __del__(self):
        while self._items:
            self._items.pop()

    # -- QLayout -----------------------------------------------------------
    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._doLayout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._doLayout(rect, False)

    def sizeHint(self):
        """One line: the natural width of every item side by side."""
        m = self.contentsMargins()
        width, height, n = 0, 0, 0
        for item in self._visible():
            hint = item.sizeHint()
            width += hint.width()
            height = max(height, hint.height())
            n += 1
        width += self._space * max(0, n - 1)
        return QSize(width + m.left() + m.right(), height + m.top() + m.bottom())

    def minimumSize(self):
        m = self.contentsMargins()
        size = QSize(0, 0)
        for item in self._visible():
            size = size.expandedTo(item.minimumSize())
        return QSize(size.width() + m.left() + m.right(), size.height() + m.top() + m.bottom())

    def setSpacing(self, spacing: int) -> None:
        self._space = int(spacing)
        self.invalidate()

    def spacing(self) -> int:
        return self._space

    def addStretch(self, _factor: int = 1) -> None:
        """A flexible gap: on the line it lands on, the items after it are
        pushed to the right edge (the mockup's right-aligned icon group)."""
        self.addItem(QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))

    # -- placement ---------------------------------------------------------
    def _visible(self):
        return [item for item in self._items if not item.isEmpty()]

    def _lines(self, width):
        """Items grouped into lines that fit ``width``; a stretch is kept as
        ``None`` and never starts a line."""
        lines, line, x = [], [], 0
        for item in self._items:
            if item.spacerItem() is not None:
                if line:
                    line.append(None)
                continue
            if item.isEmpty():
                continue
            w = min(item.sizeHint().width(), max(item.minimumSize().width(), width))
            if line and x + w > width:
                while line and line[-1] is None:
                    line.pop()
                lines.append(line)
                line, x = [], 0
            line.append((item, w))
            x += w + self._space
        while line and line[-1] is None:
            line.pop()
        if line:
            lines.append(line)
        return lines

    def _doLayout(self, rect, testOnly):
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        y = area.y()
        lines = self._lines(max(1, area.width()))
        for n, line in enumerate(lines):
            entries = [e for e in line if e is not None]
            used = sum(w for _i, w in entries) + self._space * max(0, len(entries) - 1)
            gaps = line.count(None)
            spare = max(0, area.width() - used)
            extra = spare // gaps if gaps else 0
            grow = spare // len(entries) if self._justify and not gaps else 0
            height = max(item.sizeHint().height() for item, _w in entries)
            x = area.x()
            for entry in line:
                if entry is None:
                    x += extra
                    continue
                item, w = entry
                w += grow
                if not testOnly:
                    item.setGeometry(QRect(QPoint(x, y), QSize(w, height)))
                x += w + self._space
            y += height + (self._space if n < len(lines) - 1 else 0)
        return y - rect.y() + m.bottom()


def wrapRow(widgets, spacing: int = 4, parent=None) -> QWidget:
    """A holder widget whose WrapRowLayout carries ``widgets``."""
    holder = QWidget(parent)
    lay = WrapRowLayout(holder, spacing)
    for w in widgets:
        lay.addWidget(w)
    return holder


class WrapCheckBox(QCheckBox):
    """A check box whose label word-wraps when the width is short."""

    MIN_TEXT_WIDTH = 110

    def __init__(self, text: str = '', parent=None):
        super().__init__(text, parent)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _option(self) -> QStyleOptionButton:
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        return opt

    def _indent(self) -> int:
        """Where the text starts: the indicator plus the label spacing."""
        opt = self._option()
        opt.text = ''
        style = self.style()
        indicator = style.subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
        spacing = style.pixelMetric(QStyle.PixelMetric.PM_CheckBoxLabelSpacing, opt, self)
        return max(indicator.right() + 1, indicator.width()) + max(0, spacing)

    def _indicatorHeight(self) -> int:
        return self.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorHeight, self._option(), self)

    def _textHeight(self, width: int) -> int:
        rect = self.fontMetrics().boundingRect(
            QRect(0, 0, max(1, width), 100000), int(Qt.TextFlag.TextWordWrap), self.text())
        return rect.height()

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return max(self._textHeight(width - self._indent()), self._indicatorHeight()) + 2

    def sizeHint(self) -> QSize:
        indent = self._indent()
        width = indent + self.fontMetrics().horizontalAdvance(self.text()) + 2
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        natural = self.sizeHint()
        width = min(natural.width(), self._indent() + self.MIN_TEXT_WIDTH)
        return QSize(width, self.heightForWidth(width))

    def hitButton(self, pos) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        opt = self._option()
        opt.text = ''
        lineHeight = max(self._indicatorHeight(), self.fontMetrics().height())
        opt.rect = QRect(0, 0, self.width(), lineHeight + 2)
        self.style().drawControl(QStyle.ControlElement.CE_CheckBox, opt, painter, self)
        indent = self._indent()
        textRect = QRect(indent, 1 + max(0, (lineHeight - self.fontMetrics().height()) // 2),
                         max(1, self.width() - indent), self.height())
        self.style().drawItemText(
            painter, textRect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop) | int(Qt.TextFlag.TextWordWrap),
            self.palette(), self.isEnabled(), self.text(), QPalette.ColorRole.WindowText)


class ElidedLabel(QLabel):
    """One line that elides on the right instead of clipping; ``text()`` stays
    the full text and the tooltip shows it."""

    def __init__(self, text: str = '', parent=None, mode=Qt.TextElideMode.ElideRight):
        super().__init__(text, parent)
        self._mode = mode
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def elidedText(self, width=None) -> str:
        width = self.contentsRect().width() if width is None else int(width)
        return self.fontMetrics().elidedText(self.text(), self._mode, max(0, width))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        rect = self.contentsRect()
        self.style().drawItemText(
            painter, rect, int(self.alignment()) | int(Qt.AlignmentFlag.AlignVCenter),
            self.palette(), self.isEnabled(), self.elidedText(rect.width()),
            self.foregroundRole())


class WrapBox(QWidget):
    """A box for a WrapRowLayout that asks its form or column for all of its
    lines: they gave it the height of one, so the second line lay on the row
    below or was cut (RG-90, RG-117)."""

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def event(self, event) -> bool:
        done = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest:
            self._fit()
        return done

    def _fit(self) -> None:
        lay = self.layout()
        if lay is None or self.width() <= 0:
            return
        height = lay.heightForWidth(self.width())
        if height != self.minimumHeight():
            self.setMinimumHeight(height)
