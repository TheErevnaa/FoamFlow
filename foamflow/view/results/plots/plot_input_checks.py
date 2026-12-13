#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Input checks of the Results > Plots page with visible feedback (P3 plot).

* ``CheckedSpin`` / ``CheckedDoubleSpin`` (PLT-14): spin boxes that accept any
  typed text and, when it is not a number in range, keep the previous value,
  frame the box in red with the reason as its tooltip and emit
  ``inputRejected(message)`` -- the pattern of ``section_panel._CountSpin``.
  A plain QSpinBox clamps or reverts the text without a word.
* ``rangeError`` (PLT-10): why an axis range text 'min,max' is not one (the old
  export dialog that used it on OK is removed, D-PLOT2 2b).
* ``lineSamples`` (PLT-08): a line whose two points coincide is refused.

The module holds the logic so that ``plots_page`` changes line for line (its
lines are cited by the register).
"""
from __future__ import annotations

import math
import re

import numpy as np
from PySide6.QtCore import Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDoubleSpinBox, QSpinBox, QToolTip

INVALID_STYLE = 'border: 2px solid #d32f2f;'     # section_panel._INVALID_STYLE


def _showRejected(spin, message):
    spin.setStyleSheet(INVALID_STYLE)
    spin.setToolTip(message)
    spin.setProperty('invalid', True)
    if spin.isVisible():
        QToolTip.showText(spin.mapToGlobal(spin.rect().bottomLeft()), message, spin)


def _clearRejected(spin):
    if spin.property('invalid'):
        spin.setStyleSheet('')
        spin.setToolTip('')
        spin.setProperty('invalid', False)


class CheckedSpin(QSpinBox):
    """An integer spin box that says why typed text was not taken."""

    inputRejected = Signal(str)
    inputAccepted = Signal()

    def validate(self, text, pos):
        return QValidator.State.Acceptable, text, pos

    def valueFromText(self, text):
        raw = text.strip()
        if self.specialValueText() and raw == self.specialValueText().strip():
            return self.minimum()
        for affix in (self.prefix().strip(), self.suffix().strip()):
            if affix:
                raw = raw.replace(affix, '').strip()
        try:
            if not re.fullmatch(r'[+-]?\d+', raw):
                raise ValueError(f"Cannot read '{text.strip()}' as a whole number: "
                                 f'{self.value()} is kept.')
            value = int(raw)
            if not (self.minimum() <= value <= self.maximum()):
                raise ValueError(f'{value} is outside {self.minimum()} to {self.maximum()}: '
                                 f'{self.value()} is kept.')
        except ValueError as exc:
            _showRejected(self, str(exc))
            self.inputRejected.emit(str(exc))
            return self.value()
        _clearRejected(self)
        self.inputAccepted.emit()
        return value

    def fixup(self, text):
        return text


class CheckedDoubleSpin(QDoubleSpinBox):
    """A decimal spin box that says why typed text was not taken."""

    inputRejected = Signal(str)
    inputAccepted = Signal()

    def validate(self, text, pos):
        return QValidator.State.Acceptable, text, pos

    def valueFromText(self, text):
        raw = text.strip()
        if self.specialValueText() and raw == self.specialValueText().strip():
            return self.minimum()
        for affix in (self.prefix().strip(), self.suffix().strip()):
            if affix:
                raw = raw.replace(affix, '').strip()
        try:
            try:
                value = float(raw)
            except ValueError:
                raise ValueError(f"Cannot read '{text.strip()}' as a number: "
                                 f'{self.value():g} is kept.') from None
            if not math.isfinite(value) or not (self.minimum() <= value <= self.maximum()):
                raise ValueError(f'{value:g} is outside {self.minimum():g} to '
                                 f'{self.maximum():g}: {self.value():g} is kept.')
        except ValueError as exc:
            _showRejected(self, str(exc))
            self.inputRejected.emit(str(exc))
            return self.value()
        _clearRejected(self)
        self.inputAccepted.emit()
        return value

    def fixup(self, text):
        return text


def reportRejections(widget, setText):
    """Send every checked spin box's rejection under ``widget`` to ``setText``
    (an editor's status line)."""
    for spin in widget.findChildren(QSpinBox) + widget.findChildren(QDoubleSpinBox):
        if isinstance(spin, (CheckedSpin, CheckedDoubleSpin)) and not spin.property('reported'):
            spin.inputRejected.connect(setText)
            spin.setProperty('reported', True)


def pendingRejections(widget) -> str:
    """R5-PLOT-05: the messages of the checked spin boxes under ``widget`` whose
    last typed text was refused (their red frame is still up), so that the next
    Plot does not wipe the only explanation of a reverted value."""
    out = []
    for spin in widget.findChildren(QSpinBox) + widget.findChildren(QDoubleSpinBox):
        if isinstance(spin, (CheckedSpin, CheckedDoubleSpin)) and spin.property('invalid') \
                and spin.toolTip() and spin.toolTip() not in out:
            out.append(spin.toolTip())
    return '  '.join(out)


# ---------------------------------------------------------------- export ranges
def rangeError(text: str):
    """Why an axis range text ('min,max' or empty) is not one, or None."""
    text = (text or '').strip()
    if not text:
        return None
    parts = [p.strip() for p in text.split(',')]
    try:
        if len(parts) != 2:
            raise ValueError
        lo, hi = float(parts[0]), float(parts[1])
    except ValueError:
        return f"'{text}' is not a range: give min,max (for example 0,1) or leave it empty."
    if not (math.isfinite(lo) and math.isfinite(hi)) or lo >= hi:
        return f"'{text}' is not a range: min must be smaller than max."
    return None


# ---------------------------------------------------------------- sample line
def lineSamples(p1, p2, n):
    """``n`` when the line P1-P2 has a length; a zero-length line is refused."""
    if float(np.linalg.norm(np.asarray(p2, float) - np.asarray(p1, float))) == 0.0:
        raise ValueError('Point 1 and Point 2 are the same point: the line has no length.')
    return n


__all__ = ['CheckedSpin', 'CheckedDoubleSpin', 'reportRejections', 'rangeError',
           'lineSamples', 'pendingRejections']
