#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""A QRadioButton whose label word-wraps under a narrow width.

Mirror of ``narrow_widgets.WrapCheckBox`` for radio buttons: a model label such
as 'k-Epsilon Lopes da Costa (canopy; equals k-Epsilon without a porosityField)'
no longer decides the width of the dialog, it wraps onto a second line.
"""

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QRadioButton, QSizePolicy, QStyle, QStyleOptionButton


class WrapRadioButton(QRadioButton):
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
        opt = self._option()
        opt.text = ''
        style = self.style()
        indicator = style.subElementRect(QStyle.SubElement.SE_RadioButtonIndicator, opt, self)
        spacing = style.pixelMetric(QStyle.PixelMetric.PM_RadioButtonLabelSpacing, opt, self)
        return max(indicator.right() + 1, indicator.width()) + max(0, spacing)

    def _indicatorHeight(self) -> int:
        return self.style().pixelMetric(QStyle.PixelMetric.PM_ExclusiveIndicatorHeight, self._option(), self)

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
        self.style().drawControl(QStyle.ControlElement.CE_RadioButton, opt, painter, self)
        indent = self._indent()
        textRect = QRect(indent, 1 + max(0, (lineHeight - self.fontMetrics().height()) // 2),
                         max(1, self.width() - indent), self.height())
        self.style().drawItemText(
            painter, textRect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop) | int(Qt.TextFlag.TextWordWrap),
            self.palette(), self.isEnabled(), self.text(), QPalette.ColorRole.WindowText)
