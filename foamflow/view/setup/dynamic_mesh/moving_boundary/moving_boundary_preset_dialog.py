#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Guided preset dialog for Moving Boundary entries."""

from __future__ import annotations

import qasync

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QVBoxLayout,
)

from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.async_message_box import AsyncMessageBox
from widgets.pfloat_line_edit import PFloatLineEdit

from .presets import (
    PRESET_LABELS, MovingBoundaryPreset, MovingBoundaryPresetValues,
    applyMovingBoundaryPreset,
)


class MovingBoundaryPresetDialog(QDialog):
    def __init__(self, parent, entry):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Moving Boundary Preset'))
        self._entry = entry

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self._presetCombo = QComboBox(self)
        self._presetCombo.setObjectName('presetCombo')
        for preset, label in PRESET_LABELS.items():
            self._presetCombo.addItem(self.tr(label), preset)
        form.addRow(self.tr('Preset'), self._presetCombo)

        self._velocity = VectorWidget(self)
        self._velocity.setObjectName('velocity')
        self._origin = VectorWidget(self)
        self._origin.setObjectName('origin')
        self._axis = VectorWidget(self)
        self._axis.setObjectName('axis')
        self._normal = VectorWidget(self)
        self._normal.setObjectName('normal')
        self._amplitude = VectorWidget(self)
        self._amplitude.setObjectName('amplitude')
        self._rpm = PFloatLineEdit('60')
        self._rpm.setObjectName('rpm')
        self._frequency = PFloatLineEdit('1')
        self._frequency.setObjectName('frequency')
        self._mass = PFloatLineEdit('1')
        self._mass.setObjectName('mass')

        defaults = MovingBoundaryPresetValues()
        self._velocity.setVector(defaults.velocity)
        self._origin.setVector(defaults.origin)
        self._axis.setVector(defaults.axis)
        self._normal.setVector(defaults.normal)
        self._amplitude.setVector(defaults.amplitude)

        form.addRow(self.tr('Velocity'), self._velocity)
        form.addRow(self.tr('Origin / Centre'), self._origin)
        form.addRow(self.tr('Axis'), self._axis)
        form.addRow(self.tr('Normal'), self._normal)
        form.addRow(self.tr('Amplitude'), self._amplitude)
        form.addRow(self.tr('Speed (rpm)'), self._rpm)
        form.addRow(self.tr('Frequency'), self._frequency)
        form.addRow(self.tr('Mass'), self._mass)

        self._buttonBox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(self._buttonBox)

        self._presetCombo.currentIndexChanged.connect(self._updateEnabledFields)
        self._buttonBox.accepted.connect(self._accept)
        self._buttonBox.rejected.connect(self.reject)
        self._updateEnabledFields()

    def _updateEnabledFields(self):
        preset = self._presetCombo.currentData()
        self._velocity.setEnabled(preset == MovingBoundaryPreset.TRANSLATION)
        self._origin.setEnabled(preset in (MovingBoundaryPreset.ROTATION, MovingBoundaryPreset.RIGID_BODY))
        self._axis.setEnabled(preset == MovingBoundaryPreset.ROTATION)
        self._normal.setEnabled(preset == MovingBoundaryPreset.FIXED_NORMAL_SLIP)
        self._amplitude.setEnabled(preset == MovingBoundaryPreset.OSCILLATION)
        self._rpm.setEnabled(preset == MovingBoundaryPreset.ROTATION)
        self._frequency.setEnabled(preset == MovingBoundaryPreset.OSCILLATION)
        self._mass.setEnabled(preset == MovingBoundaryPreset.RIGID_BODY)

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            values = MovingBoundaryPresetValues(
                velocity=self._velocity.vector(self.tr('Velocity')),
                origin=self._origin.vector(self.tr('Origin')),
                axis=self._axis.vector(self.tr('Axis')),
                normal=self._normal.vector(self.tr('Normal')),
                amplitude=self._amplitude.vector(self.tr('Amplitude')),
                rpm=self._rpm.pFloat(self.tr('Speed'), low=0, lowInclusive=True),
                frequency=self._frequency.pFloat(self.tr('Frequency'), low=0, lowInclusive=False),
                mass=self._mass.pFloat(self.tr('Mass'), low=0, lowInclusive=False),
            )
        except ValueError as exc:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(exc))
            return

        applyMovingBoundaryPreset(self._entry, self._presetCombo.currentData(), values)
        self.accept()
