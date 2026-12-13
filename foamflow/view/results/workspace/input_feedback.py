#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Visible feedback for refused input in the Results workspace (P3 VT-07/VT-08).

A plain QSpinBox clamps or reverts out-of-range text without a word.  These
helpers keep the previous value but say so: a red frame plus a tooltip with the
reason, cleared by the next good entry.  Same look as the section panel's
``_CompactSpin`` / ``_CountSpin`` (section_panel._INVALID_STYLE).
"""
from __future__ import annotations

import math
import re

from PySide6.QtCore import Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDoubleSpinBox, QSpinBox

INVALID_STYLE = 'border: 2px solid #d32f2f;'
_TIP = '_validTip'


def _isWidget(widget) -> bool:
    return hasattr(widget, 'property') and hasattr(widget, 'setStyleSheet')


def markInvalid(widget, text: str) -> None:
    """Red frame + the reason as tooltip; the widget's own tooltip comes back later."""
    if not _isWidget(widget):
        return
    if not widget.property('invalid'):
        widget.setProperty(_TIP, widget.toolTip())
    widget.setStyleSheet(INVALID_STYLE)
    widget.setToolTip(text)
    widget.setProperty('invalid', True)


def clearInvalid(widget) -> None:
    if _isWidget(widget) and widget.property('invalid'):
        widget.setStyleSheet('')
        widget.setToolTip(widget.property(_TIP) or '')
        widget.setProperty('invalid', False)


def isInvalid(widget) -> bool:
    return _isWidget(widget) and bool(widget.property('invalid'))


def _strip(box, text: str) -> str:
    raw = text.strip()
    prefix, suffix = box.prefix().strip(), box.suffix().strip()
    if prefix and raw.startswith(prefix):
        raw = raw[len(prefix):].strip()
    if suffix and raw.endswith(suffix):
        raw = raw[:-len(suffix)].strip()
    return raw


class _Checked:
    """Mixin: accept any text while typing, parse it on commit, refuse visibly.
    The concrete classes declare ``inputRejected(str)`` / ``inputAccepted()``."""

    def _setUpChecked(self):
        self.editingFinished.connect(self._showKeptValue)

    def validate(self, text, pos):
        return QValidator.State.Acceptable, text, pos

    def _parse(self, raw):          # -> value; ValueError(message) when refused
        raise NotImplementedError

    def _fmt(self, value) -> str:
        return self.textFromValue(value)

    def valueFromText(self, text):
        kept = self.value()
        try:
            value = self._parse(_strip(self, text))
            if not (self.minimum() <= value <= self.maximum()):
                raise ValueError(f'{self._fmt(value)} is outside the allowed range '
                                 f'{self._fmt(self.minimum())} to {self._fmt(self.maximum())}: '
                                 f'{self._fmt(kept)} is kept.')
        except ValueError as exc:
            markInvalid(self, str(exc))
            self.inputRejected.emit(str(exc))
            return kept
        clearInvalid(self)
        self.inputAccepted.emit()
        return value

    def _showKeptValue(self):
        """After a refused commit show the kept value (the frame and tip stay)."""
        if isInvalid(self):
            shown = self.prefix() + self.textFromValue(self.value()) + self.suffix()
            if self.lineEdit().text() != shown:
                self.lineEdit().setText(shown)


class CheckedSpinBox(_Checked, QSpinBox):
    inputRejected = Signal(str)
    inputAccepted = Signal()

    def __init__(self, parent=None):
        QSpinBox.__init__(self, parent)
        self._setUpChecked()

    def _parse(self, raw):
        if not re.fullmatch(r'[+-]?\d+', raw):
            raise ValueError(f"Cannot read '{raw}' as a whole number: "
                             f'{self.value()} is kept.')
        return int(raw)


class CheckedDoubleSpinBox(_Checked, QDoubleSpinBox):
    inputRejected = Signal(str)
    inputAccepted = Signal()

    def __init__(self, parent=None, decimals=None, minimum=None, maximum=None):
        QDoubleSpinBox.__init__(self, parent)
        if decimals is not None:
            self.setDecimals(decimals)
        if minimum is not None:
            self.setMinimum(minimum)
        if maximum is not None:
            self.setMaximum(maximum)
        self._setUpChecked()

    def _fmt(self, value) -> str:
        return f'{value:g}'

    def _parse(self, raw):
        try:
            value = float(raw.replace(',', '.'))
        except ValueError:
            raise ValueError(f"Cannot read '{raw}' as a number: "
                             f'{self._fmt(self.value())} is kept.') from None
        if not math.isfinite(value):
            raise ValueError(f"'{raw}' is not a finite number: "
                             f'{self._fmt(self.value())} is kept.')
        return value


def checkedFloat(text: str):
    """A finite float from ``text``, else None (the Classic dialog rule plus finiteness)."""
    try:
        value = float(str(text).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None
