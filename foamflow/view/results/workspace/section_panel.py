#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Interactive section tool: the panel (plain Qt) and the selection resolver.

``SectionPanel`` only shows and edits plane numbers; it owns no VTK, no CoreDB
and no gizmo.  The controller (``section_tool``) connects its signals.  All
values leaving the panel are SI (metres); the display unit is a presentation
detail (``setLengthUnit``).

``resolvePlaneScaffold(ref)`` maps a Results-tree selection to the uuid of the
plane the section tool may drive.
"""
from __future__ import annotations

import math
import re
from typing import Optional
from uuid import UUID

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QValidator
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QGridLayout,
                               QGroupBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
                               QSpinBox, QToolButton, QVBoxLayout, QWidget)
import logging

logger = logging.getLogger(__name__)

PREFIX = 'section'

SLIDER_STEPS = 1000
# Display unit name -> metres per unit.  FoamFlow has no project length-unit
# setting for results (plane scaffolds are stored in metres), so the default is m.
LENGTH_UNITS = {'m': 1.0, 'cm': 0.01, 'mm': 0.001, 'in': 0.0254, 'ft': 0.3048}
# P3 VT-09: the units the panel's selector offers (display only; stored values stay m).
DISPLAY_UNITS = ('m', 'cm', 'mm', 'in')
# The unit last picked in the selector, so a re-opened panel keeps it (this session).
_chosenUnit = ['m']

_AXIS_LOCKS = (('Free', 'free'), ('Along X', 'x'), ('Along Y', 'y'),
               ('Along Z', 'z'), ('Along normal', 'normal'))


_NUMBER = re.compile(r'^\s*([+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?)\s*([A-Za-z]*)\s*$')
_INVALID_STYLE = 'border: 2px solid #d32f2f;'


def parseNumber(text: str, unit: Optional[str]) -> float:
    """``text`` as a number in the display ``unit`` (None = unitless field).

    Accepts plain and scientific notation ("0.35", "1.5e-3") and, for a length
    field, a unit ("12 mm", "1e-2 m").  Anything else raises ``ValueError`` with
    the message to show; nothing is ever dropped or guessed.
    """
    if not text or not text.strip():
        raise ValueError('Nothing was entered: type a number such as 0.35 or 1.5e-3.')
    match = _NUMBER.match(text)
    if match is None:
        raise ValueError(f"Cannot read '{text.strip()}' as a number: use 0.35, 1.5e-3 or 12 mm.")
    number, tail = match.group(1).replace(',', '.'), match.group(2)
    value = float(number)
    if not math.isfinite(value):
        raise ValueError(f"'{text.strip()}' is not a finite number.")
    if tail:
        if unit is None:
            raise ValueError(f"This field has no unit: '{tail}' was not understood.")
        key = next((k for k in LENGTH_UNITS if k.lower() == tail.lower()), None)
        if key is None:
            raise ValueError(f"Unknown unit '{tail}': use " + ', '.join(LENGTH_UNITS) + '.')
        value = value * LENGTH_UNITS[key] / LENGTH_UNITS.get(unit, 1.0)
    return value


class _CompactSpin(QDoubleSpinBox):
    """A spin box sized for a plausible value, not for its +-1e9 range.

    Free text is accepted while typing and parsed on commit by ``parseNumber``
    (scientific notation and a unit are allowed).  Text that cannot be read is
    never mangled into a different number: the value is kept and
    ``inputRejected(message)`` tells the panel to show why.
    """

    inputRejected = Signal(str)
    inputAccepted = Signal()

    def __init__(self, parent=None, positive=False):
        super().__init__(parent)
        self._positive = positive

    def validate(self, text, pos):
        return QValidator.State.Acceptable, text, pos

    def valueFromText(self, text):
        suffix = self.suffix().strip()
        text = text.strip()
        # Qt appends the suffix to what was typed ("250 mm" arrives as "250 mm m"):
        # drop it when what is left is itself a number with an optional unit.
        if self.suffix() and text.endswith(self.suffix()) and _NUMBER.match(text[:-len(self.suffix())]):
            text = text[:-len(self.suffix())]
        try:
            value = parseNumber(text.strip(), suffix or None)
            if self._positive and value <= 0:
                raise ValueError('The step must be larger than zero: the previous step is kept.')
            if not (self.minimum() <= value <= self.maximum()):
                raise ValueError(f'{value:g} is outside the allowed range '
                                 f'{self.minimum():g} to {self.maximum():g}.')
            if value != 0 and round(value, self.decimals()) == 0:
                raise ValueError(f'{value:g} is smaller than this field can hold '
                                 f'(1e-{self.decimals()}).')
        except ValueError as exc:
            self.inputRejected.emit(str(exc))
            return self.value()
        self.inputAccepted.emit()
        return value

    def sizeHint(self):
        hint = super().sizeHint()
        fm = self.fontMetrics()
        text = '-000.000000' + (self.suffix() or '')
        hint.setWidth(fm.horizontalAdvance(text) + 36)
        return hint

    def minimumSizeHint(self):
        return self.sizeHint()


class _CountSpin(QSpinBox):
    """An integer spin box that reports unreadable or out-of-range text."""

    inputRejected = Signal(str)
    inputAccepted = Signal()

    def validate(self, text, pos):
        return QValidator.State.Acceptable, text, pos

    def valueFromText(self, text):
        raw = text.strip()
        suffix = self.suffix().strip()
        if suffix and raw.endswith(suffix):
            raw = raw[:-len(suffix)].strip()
        try:
            if not re.fullmatch(r'[+-]?\d+', raw):
                raise ValueError(f"Cannot read '{text.strip()}' as a whole number of steps.")
            value = int(raw)
            if not (self.minimum() <= value <= self.maximum()):
                raise ValueError(f'{value} steps is not allowed: use {self.minimum()} to '
                                 f'{self.maximum()}. The previous value is kept.')
        except ValueError as exc:
            self.inputRejected.emit(str(exc))
            return self.value()
        self.inputAccepted.emit()
        return value


class SectionPanel(QWidget):
    presetRequested = Signal(str)       # 'x' | 'y' | 'z' | 'view'
    flipRequested = Signal()
    offsetChanged = Signal(float)       # SI metres
    stepRequested = Signal(int, bool)   # direction +-1, fine (Shift = 1/10 step)
    originNormalEdited = Signal(object, object)   # (x, y, z) SI, (nx, ny, nz)
    dragAxisChanged = Signal(str)       # 'free' | 'x' | 'y' | 'z' | 'normal'
    lockToggled = Signal(bool)
    rescaleOnReleaseToggled = Signal(bool)
    copyPlaneRequested = Signal()
    quickGraphicRequested = Signal(str)  # GH R4A T8: 'contour' | 'vectors' | 'pathlines'
    sweepRequested = Signal(int, bool)  # steps, export_animation
    closeRequested = Signal()
    sliderReleased = Signal()           # the user let go of the slider
    # Additive (not in the contract): the step field was edited; SI metres.
    stepSizeChanged = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName(PREFIX + 'Panel')
        self._unit = 'm'
        self._scale = 1.0              # metres per display unit
        self._range = (0.0, 1.0)       # SI
        self._offsetSI = 0.0
        self._origin = (0.0, 0.0, 0.0)
        self._normal = (1.0, 0.0, 0.0)
        self._step = 0.1               # SI
        self._notice = ''
        self._statusText = ''
        self._originSpins = []
        self._normalSpins = []
        self._build()
        self._buildShortcuts()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    # -- construction -----------------------------------------------------
    def _name(self, widget, name):
        widget.setObjectName(PREFIX + name)
        return widget

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(6)

        # ---- Normal
        box = self._name(QGroupBox(self.tr('Normal')), 'NormalGroup')
        lay = QVBoxLayout(box)
        row = QHBoxLayout()
        for key, text in (('x', 'X'), ('y', 'Y'), ('z', 'Z'), ('view', self.tr('View'))):
            b = self._name(QPushButton(text), 'Preset' + key.capitalize())
            b.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            b.setToolTip(self.tr('Set the plane normal to the %s direction') % text
                         if key != 'view' else self.tr('View normal: face the plane towards the camera'))
            b.clicked.connect(lambda _=False, k=key: self.presetRequested.emit(k))
            row.addWidget(b)
        self._flip = self._name(QPushButton(self.tr('Flip')), 'Flip')
        self._flip.setToolTip(self.tr('Reverse the normal (the same plane)'))
        self._flip.clicked.connect(self.flipRequested.emit)
        row.addWidget(self._flip)
        lay.addLayout(row)
        lockRow = QHBoxLayout()
        lockRow.addWidget(QLabel(self.tr('Drag axis')))
        self._axis = self._name(QComboBox(), 'AxisLock')
        for text, data in _AXIS_LOCKS:
            self._axis.addItem(self.tr(text), data)
        self._axis.setToolTip(self.tr('Restrict a drag of the plane to one direction'))
        self._axis.currentIndexChanged.connect(
            lambda _i: self.dragAxisChanged.emit(self._axis.currentData()))
        lockRow.addWidget(self._axis, 1)
        lay.addLayout(lockRow)
        outer.addWidget(box)

        # ---- Position
        box = self._name(QGroupBox(self.tr('Position')), 'PositionGroup')
        lay = QVBoxLayout(box)
        self._slider = self._name(QSlider(Qt.Orientation.Horizontal), 'Slider')
        self._slider.setRange(0, SLIDER_STEPS)
        self._slider.setToolTip(self.tr('Move the plane across the model'))
        self._slider.valueChanged.connect(self._onSlider)
        self._slider.sliderReleased.connect(self.sliderReleased.emit)
        lay.addWidget(self._slider)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.addWidget(QLabel(self.tr('Offset')), 0, 0)
        self._offset = self._name(self._spin(), 'Offset')
        self._offset.setKeyboardTracking(False)
        self._offset.valueChanged.connect(self._onOffset)
        grid.addWidget(self._offset, 0, 1)
        grid.addWidget(QLabel(self.tr('Step')), 1, 0)
        stepRow = QHBoxLayout()
        self._minus = self._name(QToolButton(), 'StepMinus')
        self._minus.setText('−')
        self._minus.setToolTip(self.tr('Step back (PgDn; Shift = 1/10 step)'))
        self._plus = self._name(QToolButton(), 'StepPlus')
        self._plus.setText('+')
        self._plus.setToolTip(self.tr('Step forward (PgUp; Shift = 1/10 step)'))
        self._minus.clicked.connect(lambda: self._emitStep(-1))
        self._plus.clicked.connect(lambda: self._emitStep(+1))
        self._stepField = self._name(self._spin(minimum=1e-12, positive=True), 'StepSize')
        self._stepField.setKeyboardTracking(False)
        self._stepField.valueChanged.connect(self._onStepField)
        stepRow.addWidget(self._minus)
        stepRow.addWidget(self._stepField, 1)
        stepRow.addWidget(self._plus)
        grid.addLayout(stepRow, 1, 1)
        grid.addWidget(QLabel(self.tr('Units')), 2, 0)
        self._unitBox = self._name(QComboBox(), 'LengthUnit')
        for unit in DISPLAY_UNITS:
            self._unitBox.addItem(unit, unit)
        self._unitBox.setToolTip(self.tr(
            'Length unit of the offset, step and origin fields (display only: planes are '
            'saved in metres). A unit typed after a number, such as 12 mm, also works.'))
        self._unitBox.currentIndexChanged.connect(self._onUnitPicked)
        grid.addWidget(self._unitBox, 2, 1)
        lay.addLayout(grid)
        outer.addWidget(box)

        # ---- More...
        self._more = self._name(QToolButton(), 'More')
        self._more.setText(self._moreText(False))
        self._more.setCheckable(True)
        self._more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._more.setToolTip(self.tr('Show or hide the direction, origin, lock, copy and sweep controls'))
        self._more.setAutoRaise(True)
        self._more.toggled.connect(self._onMore)
        outer.addWidget(self._more, 0, Qt.AlignmentFlag.AlignLeft)
        self._moreBox = self._name(QGroupBox(self.tr('Origin and normal')), 'MoreGroup')
        grid = QGridLayout(self._moreBox)
        self._originSpins = []
        self._normalSpins = []
        grid.addWidget(QLabel(self.tr('Origin')), 0, 0)
        grid.addWidget(QLabel(self.tr('Normal')), 1, 0)
        for i, axis in enumerate('XYZ'):
            s = self._name(self._spin(), 'Origin' + axis)
            s.editingFinished.connect(self._onOriginNormalEdited)
            self._originSpins.append(s)
            grid.addWidget(s, 0, i + 1)
            n = self._name(self._spin(decimals=6, unit=False), 'Normal' + axis)
            n.editingFinished.connect(self._onOriginNormalEdited)
            self._normalSpins.append(n)
            grid.addWidget(n, 1, i + 1)
        self._error = self._name(QLabel(''), 'Error')
        self._error.setWordWrap(True)
        self._error.setProperty('severity', 'error')
        self._error.hide()
        grid.addWidget(self._error, 2, 0, 1, 4)
        self._moreBox.hide()
        outer.addWidget(self._moreBox)

        # ---- GH R4A T8: one action to a graphic on this plane
        box = self._name(QGroupBox(self.tr('Show on this plane')), 'QuickGroup')
        row = QHBoxLayout(box)
        for preset, label, name, tip in (
                ('contour', self.tr('Contour'), 'QuickContour',
                 self.tr('Save a contour graphic on this plane and show it')),
                ('vectors', self.tr('Vectors'), 'QuickVectors',
                 self.tr('Save a vectors graphic on this plane and show it')),
                ('pathlines', self.tr('Streamlines'), 'QuickStreamlines',
                 self.tr('Save streamlines seeded on this plane and show them'))):
            button = self._name(QPushButton(label), name)
            button.setToolTip(tip)
            button.clicked.connect(lambda _c=False, p=preset: self.quickGraphicRequested.emit(p))
            row.addWidget(button)
        outer.addWidget(box)

        # ---- Footer
        box = self._name(QGroupBox(self.tr('Plane')), 'FooterGroup')
        lay = QVBoxLayout(box)
        row = QHBoxLayout()
        self._lock = self._name(QToolButton(), 'Lock')
        self._lock.setText(self.tr('Lock'))
        self._lock.setCheckable(True)
        self._lock.setToolTip(self.tr('Lock the plane: drag and the slider are blocked. '
                                      'Ctrl+drag still moves it once; typed values and presets still apply'))
        self._lock.toggled.connect(self._onLockToggled)
        self._styleLock()
        try:
            from foamflow.view.theming.theme_manager import themeManager
            themeManager.themeChanged.connect(lambda *_: self._styleLock())
        except Exception as exc:                                   # noqa: BLE001
            logger.debug('theme manager unavailable: %s', exc)
        row.addWidget(self._lock)
        self._rescale = self._name(QCheckBox(self.tr('Rescale colours on release')), 'RescaleOnRelease')
        self._rescale.setChecked(True)  # R6 SURF-04: on by default; a custom range is never touched
        self._rescale.toggled.connect(self.rescaleOnReleaseToggled.emit)
        row.addWidget(self._rescale, 1)
        lay.addLayout(row)
        self._copy = self._name(QPushButton(self.tr('Copy plane here')), 'CopyPlane')
        self._copy.setToolTip(self.tr('Save a new plane at the current position and draw it as another section'))
        self._copy.clicked.connect(self.copyPlaneRequested.emit)
        lay.addWidget(self._copy)
        row = QHBoxLayout()
        row.addWidget(QLabel(self.tr('Sweep')))
        self._sweepSteps = self._name(_CountSpin(), 'SweepSteps')
        self._track(self._sweepSteps)
        self._sweepSteps.setRange(2, 1000)
        self._sweepSteps.setValue(20)
        self._sweepSteps.setSuffix(self.tr(' steps'))
        row.addWidget(self._sweepSteps, 1)
        self._sweep = self._name(QPushButton(self.tr('Sweep')), 'Sweep')
        self._sweep.setToolTip(self.tr('Step the plane through the domain'))
        self._sweep.clicked.connect(
            self._onSweepClicked)
        row.addWidget(self._sweep)
        lay.addLayout(row)
        self._sweepExport = self._name(QCheckBox(self.tr('Export animation')), 'SweepExport')
        lay.addWidget(self._sweepExport)
        self._status = self._name(QLabel(''), 'Status')
        self._status.setWordWrap(True)
        outer.addWidget(box)
        outer.addWidget(self._status)

        row = QHBoxLayout()
        row.addStretch(1)
        self._close = self._name(QPushButton(self.tr('Close')), 'Close')
        self._close.clicked.connect(self.closeRequested.emit)
        row.addWidget(self._close)
        outer.addLayout(row)
        self._applyUnit()
        if _chosenUnit[0] != self._unit:
            self.setLengthUnit(_chosenUnit[0])

    def _buildShortcuts(self):
        self._shortcuts = []
        for seq, direction, fine in (('PgUp', +1, False), ('PgDown', -1, False),
                                     ('Shift+PgUp', +1, True), ('Shift+PgDown', -1, True)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(lambda d=direction, f=fine: self.stepRequested.emit(d, f))
            self._shortcuts.append(sc)

    def _spin(self, minimum=-1e9, decimals=6, positive=False, unit=True):
        s = _CompactSpin(positive=positive)
        s.setRange(minimum, 1e9)
        s.setDecimals(decimals)
        s.setAccelerated(True)
        s.setStepType(QDoubleSpinBox.StepType.AdaptiveDecimalStepType)
        s.setProperty('lengthField', unit)
        self._track(s)
        return s

    def _track(self, spin):
        spin.inputRejected.connect(lambda text, w=spin: self._reject(w, text))
        spin.inputAccepted.connect(lambda w=spin: self._accept(w))

    # -- visible input feedback ---------------------------------------------
    def _reject(self, widget, text: str) -> None:
        """Red frame + tooltip on ``widget`` and the message on the status line."""
        widget.setStyleSheet(_INVALID_STYLE)
        widget.setToolTip(text)
        widget.setProperty('invalid', True)
        self._notice = text
        if widget in self._originSpins or widget in self._normalSpins:
            self._error.setText(text)
            self._error.show()
        self._renderStatus()

    def _accept(self, widget) -> None:
        if widget.property('invalid'):
            widget.setStyleSheet('')
            widget.setToolTip('')
            widget.setProperty('invalid', False)
            self._clearNotice()

    def _clearNotice(self) -> None:
        if self._notice:
            self._notice = ''
            self._renderStatus()

    def notice(self) -> str:
        return self._notice

    def _renderStatus(self) -> None:
        text = self._statusText
        if self._notice:
            text = self._notice + ('  ' + text if text else '')
        self._status.setText(text)
        if self.isVisible():
            self.adjustSize()

    def _onSweepClicked(self):
        self._sweepSteps.interpretText()
        self.sweepRequested.emit(self._sweepSteps.value(), self._sweepExport.isChecked())

    # -- viewport key forwarding -----------------------------------------
    def handleStepKey(self, event) -> bool:
        """PgUp/PgDn from the viewport (focus there): emit the step; True if used."""
        key = event.key()
        if key not in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            return False
        fine = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        self.stepRequested.emit(+1 if key == Qt.Key.Key_PageUp else -1, fine)
        return True

    def keyPressEvent(self, event):
        if not self.handleStepKey(event):
            super().keyPressEvent(event)

    # -- units ------------------------------------------------------------
    def setLengthUnit(self, unit: str) -> None:
        """Change the display unit (a key of ``LENGTH_UNITS``); values stay SI inside."""
        if unit not in LENGTH_UNITS:
            raise ValueError(f'unknown length unit {unit!r}')
        self._unit = unit
        self._scale = LENGTH_UNITS[unit]
        self._applyUnit()
        self._refresh()
        box = getattr(self, '_unitBox', None)
        if box is not None:
            with QSignalBlocker(box):
                if box.findData(unit) < 0:
                    box.addItem(unit, unit)
                box.setCurrentIndex(box.findData(unit))

    def _onUnitPicked(self, _index) -> None:
        unit = self._unitBox.currentData()
        if unit and unit != self._unit:
            _chosenUnit[0] = unit
            self.setLengthUnit(unit)

    def lengthUnit(self) -> str:
        return self._unit

    def _applyUnit(self):
        for s in (self._offset, self._stepField, *self._originSpins):
            s.setSuffix(' ' + self._unit)

    def _toSI(self, display: float) -> float:
        return display * self._scale

    def _toDisplay(self, si: float) -> float:
        return si / self._scale

    # -- state in ---------------------------------------------------------
    def setPlane(self, origin, normal, offset, offset_range, step) -> None:
        """Update every field without emitting a signal.  All arguments are SI."""
        self._origin = tuple(float(v) for v in origin)
        self._normal = tuple(float(v) for v in normal)
        lo, hi = float(offset_range[0]), float(offset_range[1])
        self._range = (lo, hi) if hi >= lo else (hi, lo)
        self._step = float(step)
        self._offsetSI = float(offset)
        self._refresh()

    def _refresh(self):
        blockers = [QSignalBlocker(w) for w in
                    (self._slider, self._offset, self._stepField,
                     *self._originSpins, *self._normalSpins)]
        try:
            offset = getattr(self, '_offsetSI', 0.0)
            self._offset.setValue(self._toDisplay(offset))
            self._stepField.setValue(self._toDisplay(self._step))
            self._slider.setValue(self._sliderFromOffset(offset))
            for s, v in zip(self._originSpins, self._origin):
                s.setValue(self._toDisplay(v))
            for s, v in zip(self._normalSpins, self._normal):
                s.setValue(v)
        finally:
            del blockers
        self._error.hide()
        self._error.setText('')

    def isSliderDown(self) -> bool:
        return self._slider.isSliderDown()

    def setStatus(self, text: str) -> None:
        self._statusText = text
        self._renderStatus()

    def status(self) -> str:
        return self._status.text()

    def step(self) -> float:
        """The step size in SI metres as currently shown in the step field."""
        return self._toSI(self._stepField.value())

    # -- slider mapping ---------------------------------------------------
    def _sliderFromOffset(self, offset: float) -> int:
        lo, hi = self._range
        if hi <= lo:
            return 0
        t = (offset - lo) / (hi - lo)
        return int(round(min(1.0, max(0.0, t)) * SLIDER_STEPS))

    def _offsetFromSlider(self, pos: int) -> float:
        lo, hi = self._range
        return lo + (hi - lo) * (pos / SLIDER_STEPS)

    # -- handlers ---------------------------------------------------------
    def _styleLock(self):
        """Lock looks like a toggle: a raised button, filled with the accent when checked."""
        from foamflow.view.theming.status_colors import token
        self._lock.setAutoRaise(False)
        self._lock.setStyleSheet(
            'QToolButton {border: 1px solid %(b)s; border-radius: 4px; padding: 2px 10px;'
            ' background: %(bg)s; color: %(fg)s;}'
            'QToolButton:hover {background: %(h)s;}'
            'QToolButton:checked {background: %(a)s; color: %(at)s; border-color: %(a)s;'
            ' font-weight: bold;}' % {
                'b': token('border'), 'bg': token('bg.input'), 'fg': token('text.primary'),
                'h': token('bg.hover'), 'a': token('accent'), 'at': token('accent.text')})

    def _onLockToggled(self, on: bool):
        self._slider.setEnabled(not on)
        self.lockToggled.emit(on)

    def isLocked(self) -> bool:
        return self._lock.isChecked()

    def _onSlider(self, pos: int):
        if self._lock.isChecked():                  # Lock: the slider cannot move the plane
            with QSignalBlocker(self._slider):
                self._slider.setValue(self._sliderFromOffset(self._offsetSI))
            return
        self._clearNotice()
        offset = self._offsetFromSlider(pos)
        self._offsetSI = offset
        with QSignalBlocker(self._offset):
            self._offset.setValue(self._toDisplay(offset))
        self.offsetChanged.emit(offset)

    def _onOffset(self, display: float):
        self._clearNotice()
        offset = self._toSI(display)
        lo, hi = self._range
        if hi > lo and not (lo <= offset <= hi):
            clamped = min(hi, max(lo, offset))
            self._reject(self._offset,
                         self.tr('Offset %(v)s is outside the model (%(lo)s to %(hi)s): moved to %(c)s.') % {
                             'v': self._fmt(offset), 'lo': self._fmt(lo), 'hi': self._fmt(hi),
                             'c': self._fmt(clamped)})
            with QSignalBlocker(self._offset):
                self._offset.setValue(self._toDisplay(clamped))
            offset = clamped
        self._offsetSI = offset
        with QSignalBlocker(self._slider):
            self._slider.setValue(self._sliderFromOffset(offset))
        self.offsetChanged.emit(offset)

    def _fmt(self, si: float) -> str:
        return f'{self._toDisplay(si):.4g} {self._unit}'

    def _onStepField(self, display: float):
        self._clearNotice()
        self._step = self._toSI(display)
        self.stepSizeChanged.emit(self._step)

    def _emitStep(self, direction: int):
        self._clearNotice()
        from PySide6.QtWidgets import QApplication
        fine = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        self.stepRequested.emit(direction, fine)

    def _moreText(self, on: bool) -> str:
        return self.tr('Fewer') if on else self.tr('More…')

    def preferredWidth(self) -> int:
        """Width that shows every label and value, including the opened More box."""
        was = self._moreBox.isVisibleTo(self)
        self._moreBox.show()
        self.layout().activate()
        width = max(self.sizeHint().width(), self.minimumSizeHint().width())
        self._moreBox.setVisible(was)
        self.layout().activate()
        return width

    def _onMore(self, on: bool):
        self._moreBox.setVisible(on)
        self._more.setText(self._moreText(on))

    def _onOriginNormalEdited(self):
        normal = tuple(s.value() for s in self._normalSpins)
        if math.sqrt(sum(v * v for v in normal)) < 1e-12:
            self._error.setText(self.tr('The normal cannot be zero: enter a direction such as 0, 0, 1.'))
            self._error.show()
            return
        if not any(w.property('invalid') for w in (*self._originSpins, *self._normalSpins)):
            self._error.hide()
        origin = tuple(self._toSI(s.value()) for s in self._originSpins)
        if (origin == self._origin and normal == self._normal):
            return
        self._origin, self._normal = origin, normal
        self.originNormalEdited.emit(origin, normal)

    def errorText(self) -> str:
        return self._error.text() if not self._error.isHidden() else ''


# ---------------------------------------------------------------------------
# selection -> plane
# ---------------------------------------------------------------------------
def resolvePlaneScaffold(ref) -> Optional[UUID]:
    """The uuid of the plane scaffold a Results-tree selection stands for, else None.

    * a ``PlaneScaffold`` row -> its own uuid;
    * a graphic row -> a ``PlaneScaffold`` among its ``displayItems``: the only
      plane if there is one, otherwise the first one whose display item is
      visible (then the first plane in display order);
    * anything else (including None) -> None.
    """
    if ref is None:
        return None
    payload = getattr(ref, 'payload', None)
    if payload is None:
        return None
    from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
    if isinstance(payload, PlaneScaffold):
        return payload.uuid
    items = getattr(payload, 'displayItems', None)
    if not items:
        return None
    from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
    db = ScaffoldsDB()
    planes = []
    for scaffoldUuid, item in items.items():
        if isinstance(db.findScaffold(scaffoldUuid), PlaneScaffold):
            planes.append((scaffoldUuid, item))
    if not planes:
        return None
    if len(planes) == 1:
        return planes[0][0]
    for scaffoldUuid, item in planes:
        if getattr(item, 'visibility', True):
            return scaffoldUuid
    return planes[0][0]


# ---------------------------------------------------------------------------
# R11.26: a click on a plane in the 3D view opens this panel, so it opens small: its name, the position and the
# one-click graphics. Direction, origin, lock, copy, sweep and the other sections are under More.
_buildAll = SectionPanel._build
_onMoreFields = SectionPanel._onMore


def _buildCompact(self):
    _buildAll(self)
    outer = self.layout()
    self._title = self._name(QLabel(self.tr('Section plane')), 'Title')
    self._title.setProperty('role', 'title')
    font = self._title.font()
    font.setBold(True)
    self._title.setFont(font)
    outer.insertWidget(0, self._title)
    position = self.findChild(QGroupBox, PREFIX + 'PositionGroup')
    outer.removeWidget(position)
    outer.insertWidget(1, position)
    quick = self.findChild(QGroupBox, PREFIX + 'QuickGroup')
    outer.removeWidget(quick)
    outer.insertWidget(2, quick)
    outer.removeWidget(self._more)
    outer.insertWidget(3, self._more, 0, Qt.AlignmentFlag.AlignLeft)
    self._onMore(False)


def _extraGroups(self):
    return [g for g in self.findChildren(QGroupBox, options=Qt.FindChildOption.FindDirectChildrenOnly)
            if g.objectName() not in (PREFIX + 'PositionGroup', PREFIX + 'QuickGroup', PREFIX + 'MoreGroup')]


def _onMoreAll(self, on: bool):
    _onMoreFields(self, on)
    for group in _extraGroups(self):
        group.setVisible(on and bool(getattr(group, 'rows', lambda: True)()))
    self.layout().activate()
    if self.isVisible():
        self.adjustSize()


def _setPlaneName(self, name: str) -> None:
    self._title.setText(name or self.tr('Section plane'))


SectionPanel._build = _buildCompact
SectionPanel._onMore = _onMoreAll
SectionPanel.setPlaneName = _setPlaneName
