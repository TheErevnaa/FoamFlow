#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The legend number format as words (R11.26, owner 2026-12-21).

The legend stores a printf code (``%-#6.5g``). The row shows a style, the number of digits and the first and last
number of its legend as they are written; the code itself (the caller's line edit, unchanged in name, text and
signals) is shown only for "Custom code". Which code means Automatic: ``label_format.automaticDigits``.
"""
from __future__ import annotations

import math
import re

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QSpinBox, QVBoxLayout, QWidget

from foamflow.base.render import label_format

_STYLES = (
    ('auto', 'Automatic', 'g'),
    ('decimal', 'Decimal', 'f'),
    ('scientific', 'Scientific', 'e'),
)
_SAMPLE = 1234.5678


def _tr(text: str) -> str:
    return QCoreApplication.translate('NumberFormatRow', text)


def describe(code: str) -> tuple[str, int | None]:
    """(style, digits) of a stored code; ('custom', None) for a code the styles do not write."""
    text = (code or '').strip() or label_format.DEFAULT_FORMAT
    digits = label_format.automaticDigits(text)
    if digits is not None:
        return 'auto', digits
    match = re.fullmatch(r'%\.(\d{1,2})([fe])', text)
    if match is not None:
        return next(s[0] for s in _STYLES if s[2] == match.group(2)), int(match.group(1))
    return 'custom', None


def codeOf(style: str, digits: int) -> str:
    letter = {s[0]: s[2] for s in _STYLES}[style]
    return label_format.automaticCode(digits) if style == 'auto' else f'%.{digits}{letter}'


def sample(code: str, legend=None) -> str:
    """What ``code`` writes: the first and last number of ``legend`` (it returns lo, hi, count and log
    scale), or one fixed number when there is no legend yet."""
    try:
        lo, hi, count, log = legend()
        if math.isfinite(lo) and math.isfinite(hi):
            written = label_format.texts(code, lo, hi, count, log)
            return _tr('First and last number: {0} and {1}').format(written[0], written[-1])
    except (TypeError, ValueError):
        pass
    written = label_format.texts(code, _SAMPLE, _SAMPLE)
    return _tr('{0} is written {1}').format(_SAMPLE, written[0])


class NumberFormatRow(QWidget):
    def __init__(self, edit: QLineEdit, parent=None, legend=None):
        super().__init__(parent)
        self._legend = legend       # () -> (lo, hi, count, log scale) of the legend, or None
        self._edit = edit
        name = edit.objectName()
        self._style = QComboBox()
        self._style.setObjectName(f'{name}Style')
        for style, label, _letter in _STYLES:
            self._style.addItem(_tr(label), style)
        self._style.addItem(_tr('Custom code'), 'custom')
        self._style.setToolTip(_tr('How the numbers on the legend are written. Automatic writes all of them with the '
                                   'same number of decimals, and in the form 1.2e+07 only when the values are very '
                                   'large or very small. Every style shows more digits when a number would '
                                   'otherwise be wrong.'))
        self._style.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._style.setMinimumContentsLength(5)     # the options panel keeps its width
        self._digits = QSpinBox()
        self._digits.setObjectName(f'{name}Digits')
        self._digits.setRange(0, 12)
        self._digits.setSuffix(_tr(' digits'))
        self._digits.setMinimumWidth(self._digits.fontMetrics().horizontalAdvance('12' + _tr(' digits')) + 40)
        self._digits.setToolTip(_tr('Automatic: digits of the largest number. Decimal and Scientific: digits after '
                                    'the point.'))
        self._sample = QLabel()
        self._sample.setEnabled(False)
        self._sample.setMinimumWidth(1)     # two long numbers do not widen the panel
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self._style, 1)
        line.addWidget(self._digits)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        column.addLayout(line)
        column.addWidget(edit)
        column.addWidget(self._sample)
        self._busy = False
        edit.textChanged.connect(self._show)
        self._style.activated.connect(self._choose)
        self._digits.valueChanged.connect(self._choose)
        self._show()

    def _show(self, *_args) -> None:
        if self._busy:
            return
        code = self._edit.text().strip() or label_format.DEFAULT_FORMAT
        style, digits = describe(code)
        self._busy = True
        try:
            self._style.setCurrentIndex(self._style.findData(style))
            if digits is not None:
                self._digits.setMinimum(1 if style == 'auto' else 0)
                self._digits.setValue(digits)
        finally:
            self._busy = False
        self._arrange(style, code)

    def _arrange(self, style: str, code: str) -> None:
        custom = style == 'custom'
        self._digits.setVisible(not custom)
        self._edit.setVisible(custom)
        error = label_format.validationError(code)
        self._sample.setText(error or sample(code, self._legend))

    def setLegend(self, legend) -> None:
        """Where the row reads its legend from: () -> (lo, hi, count, log scale), or None."""
        self._legend = legend
        self.refresh()

    def refresh(self, *_args) -> None:
        """The range, the number of labels or the log scale changed."""
        self._arrange(self._style.currentData(), self._edit.text().strip() or label_format.DEFAULT_FORMAT)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh()

    def _choose(self, *_args) -> None:
        if self._busy:
            return
        style = self._style.currentData()
        if style == 'custom':
            self._arrange(style, self._edit.text().strip() or label_format.DEFAULT_FORMAT)
            self._edit.setFocus()
            return
        self._busy = True
        try:
            self._digits.setMinimum(1 if style == 'auto' else 0)
            code = codeOf(style, self._digits.value())
            changed = code != self._edit.text()
            self._edit.setText(code)
        finally:
            self._busy = False
        self._arrange(style, code)
        if changed:
            self._edit.editingFinished.emit()
