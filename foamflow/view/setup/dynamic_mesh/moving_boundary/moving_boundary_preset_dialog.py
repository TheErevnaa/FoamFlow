#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Guided preset dialog for Moving Boundary entries."""

from __future__ import annotations

import qasync

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QVBoxLayout,
)

from foamflow.commands.dynamic_mesh import boundary_presets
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
        self._rpm = PFloatLineEdit('')     # Q-DMPHYS-14: required, no default (rotatingMotion.C:60)
        self._rpm.setObjectName('rpm')
        self._frequency = PFloatLineEdit('')     # Q-DMPHYS-11: required, no default
        self._frequency.setObjectName('frequency')
        self._mass = PFloatLineEdit('')     # Q-DMPHYS-11: not filled by the preset
        self._mass.setObjectName('mass')

        # Q-DMPHYS-14 (2026-11-20): every vector opens blank: OpenFOAM 13 reads each with no default
        # (boundary_presets.check_preset cites the lines); OK refuses a blank one the preset uses.
        for w in (self._velocity, self._origin, self._axis, self._normal, self._amplitude):
            for c in (w._x, w._y, w._z):
                c.setText('')
        # (six lines as before: the cited lines 108-109 do not move, FF-H712)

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

    def values(self) -> dict:
        """The fields as a plain dict (boundary_presets.PRESET_KEYS), texts as typed."""
        vec = _vectorTexts      # defined at the end: the cited lines 108-109 (FF-H1181) stay put
        return {'velocity': vec(self._velocity), 'origin': vec(self._origin), 'axis': vec(self._axis),
                'normal': vec(self._normal), 'amplitude': vec(self._amplitude), 'rpm': self._rpm.text(),
                'frequency': self._frequency.text(), 'mass': self._mass.text()}

    @qasync.asyncSlot()
    async def _accept(self):
        """The rules dynamic_mesh.moving_boundary.preset uses (boundary_presets)."""
        try:
            values = boundary_presets.preset_values(self.values())
        except ValueError as exc:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(exc))
            return

        applyMovingBoundaryPreset(self._entry, self._presetCombo.currentData(), values)
        self.accept()


def _vectorTexts(w) -> list:
    """A VectorWidget's three texts as typed."""
    return [w._x.text(), w._y.text(), w._z.text()]


# DMPHYS phase 4, Q-DMPHYS-11 (2026-11-19), at the tail (FF-H712: lines 108-109 are cited): OK
# checks the values the chosen preset uses by the dialog rules (boundary_presets.check_preset, the
# rules dynamic_mesh.moving_boundary.preset applies) and shows a refusal before anything changes.
_MovingBoundaryPresetDialog_accept_unchecked = MovingBoundaryPresetDialog._accept


@qasync.asyncSlot()
async def _MovingBoundaryPresetDialog_accept(self):
    try:
        values = boundary_presets.preset_values(self.values())
        boundary_presets.check_preset(self._presetCombo.currentData(), values)
    except ValueError as exc:
        await AsyncMessageBox().warning(self, self.tr('Warning'), str(exc))
        return
    applyMovingBoundaryPreset(self._entry, self._presetCombo.currentData(), values)
    self.accept()


MovingBoundaryPresetDialog._acceptUnchecked = _MovingBoundaryPresetDialog_accept_unchecked     # __wrapped__ stays the coroutine (asyncSlot)
MovingBoundaryPresetDialog._accept = _MovingBoundaryPresetDialog_accept


# DMPHYS phase 5, FF-0479 (2026-11-20), at the tail (FF-H712: lines 36-37 and 108-109 are cited):
# a preset whose point motion type the boundary's type dialog does not offer (shape_rules,
# check_preset_offered: the rule dynamic_mesh.moving_boundary.preset applies) is listed disabled,
# its tooltip saying why and what makes it offered, as the type dialog disables those types; OK
# refuses it with the same sentence before anything changes.
def _presetOfferedProblem(dialog, preset) -> str:
    from foamflow.commands.dynamic_mesh import shape_rules
    try:
        return shape_rules.preset_offered_problem(dialog._entry, preset)
    except ValueError as exc:
        return str(exc)
    except Exception:
        return ''      # a boundary the store cannot read: the type dialog has no rule for it either


def _disableNotOfferedPresets(dialog) -> None:
    combo = dialog._presetCombo
    model = combo.model()
    firstOffered = None
    for i in range(combo.count()):
        problem = _presetOfferedProblem(dialog, combo.itemData(i))
        item = model.item(i) if hasattr(model, 'item') else None
        if item is not None:
            item.setEnabled(not problem)
            item.setToolTip(problem)
        if not problem and firstOffered is None:
            firstOffered = i
    if firstOffered is not None and _presetOfferedProblem(dialog, combo.currentData()):
        combo.setCurrentIndex(firstOffered)


_MovingBoundaryPresetDialog_init_all = MovingBoundaryPresetDialog.__init__


def _MovingBoundaryPresetDialog_init(self, parent, entry):
    _MovingBoundaryPresetDialog_init_all(self, parent, entry)
    _disableNotOfferedPresets(self)


_MovingBoundaryPresetDialog_init.__wrapped__ = _MovingBoundaryPresetDialog_init_all
MovingBoundaryPresetDialog.__init__ = _MovingBoundaryPresetDialog_init


@qasync.asyncSlot()
async def _MovingBoundaryPresetDialog_accept_offered(self):     # noqa: F811
    preset = self._presetCombo.currentData()
    try:
        problem = _presetOfferedProblem(self, preset)
        if problem:
            raise ValueError(problem)
        values = boundary_presets.preset_values(self.values())
        boundary_presets.check_preset(preset, values)
    except ValueError as exc:
        await AsyncMessageBox().warning(self, self.tr('Warning'), str(exc))
        return
    applyMovingBoundaryPreset(self._entry, preset, values)
    self.accept()


MovingBoundaryPresetDialog._accept = MovingBoundaryPresetDialog._MovingBoundaryPresetDialog_accept_offered = _MovingBoundaryPresetDialog_accept_offered


# T8-S7 A5-4 (2026-11-23), at the tail (FF-H712): a Moment of Inertia row (the three principal
# moments xx, yy, zz), enabled for the Rigid-body boundary preset. OpenFOAM 13 reads momentOfInertia
# with no default (sixDoFRigidBodyMotion.C:130); blank keeps the boundary's own moments, as the Mass
# row does (boundary_presets, its tail: the rule dynamic_mesh.moving_boundary.preset applies).
_MovingBoundaryPresetDialog_init_no_moments = MovingBoundaryPresetDialog.__init__
_MovingBoundaryPresetDialog_values_no_moments = MovingBoundaryPresetDialog.values
_MovingBoundaryPresetDialog_enabled_no_moments = MovingBoundaryPresetDialog._updateEnabledFields


def _MovingBoundaryPresetDialog_init_moments(self, parent, entry):
    self._momentOfInertia = None
    _MovingBoundaryPresetDialog_init_no_moments(self, parent, entry)
    from foamflow.view.widgets.layout_items import layoutAt
    form = layoutAt(self.layout(), 0)
    self._momentOfInertia = VectorWidget(self)
    self._momentOfInertia.setObjectName('momentOfInertia')
    for c in (self._momentOfInertia._x, self._momentOfInertia._y, self._momentOfInertia._z):
        c.setText('')
    self._momentOfInertia.setToolTip(self.tr(
        'The principal moments of inertia (xx, yy, zz) of the body. OpenFOAM 13 has no default; blank keeps '
        "the boundary's own moments (Rigid Body Motion)."))
    form.addRow(self.tr('Moment of Inertia'), self._momentOfInertia)
    self._updateEnabledFields()


def _MovingBoundaryPresetDialog_values_moments(self) -> dict:
    out = _MovingBoundaryPresetDialog_values_no_moments(self)
    if self._momentOfInertia is not None:
        out['moment_of_inertia'] = _vectorTexts(self._momentOfInertia)
    return out


def _MovingBoundaryPresetDialog_enabled_moments(self):
    _MovingBoundaryPresetDialog_enabled_no_moments(self)
    if getattr(self, '_momentOfInertia', None) is not None:
        self._momentOfInertia.setEnabled(self._presetCombo.currentData() == MovingBoundaryPreset.RIGID_BODY)


_MovingBoundaryPresetDialog_init_moments.__wrapped__ = _MovingBoundaryPresetDialog_init_no_moments
MovingBoundaryPresetDialog.__init__ = _MovingBoundaryPresetDialog_init_moments
MovingBoundaryPresetDialog.values = _MovingBoundaryPresetDialog_values_moments
MovingBoundaryPresetDialog._updateEnabledFields = _MovingBoundaryPresetDialog_enabled_moments


# GW.6 widget decision dynmesh/26_mb_preset (2026-12-07), at the tail (FF-H712: lines 36-37 and
# 108-109 are cited): only the Preset combo on first open; the chosen preset shows just its own box
# (Slip plane, Translation, Rotation, Oscillation, Rigid body), every row with its unit; Fixed / Slip
# boundary show a "needs no values" note and no box. The fields keep their objectNames, values and
# enabled rule (_updateEnabledFields); a hidden field still reads into values() unchanged.
_MovingBoundaryPresetDialog_init_flat = MovingBoundaryPresetDialog.__init__
_MovingBoundaryPresetDialog_enabled_flat = MovingBoundaryPresetDialog._updateEnabledFields


def _gw6Group(dialog, objectName, title):
    from PySide6.QtWidgets import QFormLayout, QGroupBox
    group = QGroupBox(dialog.tr(title), dialog)
    group.setObjectName(objectName)
    form = QFormLayout(group)
    return group, form


def _gw6Slot(dialog, objectName):
    from PySide6.QtWidgets import QVBoxLayout, QWidget
    slot = QWidget(dialog)
    slot.setObjectName(objectName)
    layout = QVBoxLayout(slot)
    layout.setContentsMargins(0, 0, 0, 0)
    return slot


def _MovingBoundaryPresetDialog_init_grouped(self, parent, entry):
    self._gw6Groups = None
    _MovingBoundaryPresetDialog_init_flat(self, parent, entry)
    from PySide6.QtWidgets import QLabel
    from foamflow.view.setup.themed_style import mutedStyle
    from foamflow.view.widgets.layout_items import layoutAt
    form = layoutAt(self.layout(), 0)
    moved = (self._velocity, self._origin, self._axis, self._normal, self._amplitude, self._rpm,
             self._frequency, self._mass, self._momentOfInertia)
    for w in moved:     # the flat rows' labels go; each field gets a labelled row in its preset's box
        label = form.labelForField(w)
        if label is not None:
            label.hide()
            label.deleteLater()

    self._presetNote = QLabel('', self)
    self._presetNote.setObjectName('presetNote')
    self._presetNote.setWordWrap(True)
    mutedStyle(self._presetNote, 'font-style: italic;')

    slip, slipForm = _gw6Group(self, 'slipPlaneGroup', 'Slip plane')
    slipForm.addRow(self.tr('Normal'), self._normal)
    translation, translationForm = _gw6Group(self, 'translationGroup', 'Translation')
    translationForm.addRow(self.tr('Velocity (m/s)'), self._velocity)
    rotation, rotationForm = _gw6Group(self, 'rotationGroup', 'Rotation')
    self._originRotationSlot = _gw6Slot(rotation, 'originRotationSlot')
    rotationForm.addRow(self.tr('Origin / Centre (m)'), self._originRotationSlot)
    rotationForm.addRow(self.tr('Axis'), self._axis)
    rotationForm.addRow(self.tr('Speed (rpm)'), self._rpm)
    oscillation, oscillationForm = _gw6Group(self, 'oscillationGroup', 'Oscillation')
    oscillationForm.addRow(self.tr('Amplitude (m)'), self._amplitude)
    oscillationForm.addRow(self.tr('Frequency (Hz)'), self._frequency)
    rigid, rigidForm = _gw6Group(self, 'rigidBodyGroup', 'Rigid body')
    self._originRigidSlot = _gw6Slot(rigid, 'originRigidSlot')
    rigidForm.addRow(self.tr('Origin / Centre (centre of mass) (m)'), self._originRigidSlot)
    rigidForm.addRow(self.tr('Mass (kg)'), self._mass)
    rigidForm.addRow(self.tr('Moment of Inertia (xx, yy, zz) (kg m2)'), self._momentOfInertia)
    blank = QLabel(self.tr("Blank mass or moments keep the boundary's own values."), rigid)
    blank.setObjectName('rigidBodyBlankNote')
    blank.setWordWrap(True)
    mutedStyle(blank, 'font-style: italic;')
    rigidForm.addRow(blank)

    outer = self.layout()
    at = outer.indexOf(self._buttonBox)
    for i, w in enumerate((self._presetNote, slip, translation, rotation, oscillation, rigid)):
        outer.insertWidget(at + i, w)
    self._gw6Groups = {MovingBoundaryPreset.FIXED_NORMAL_SLIP: slip,
                       MovingBoundaryPreset.TRANSLATION: translation,
                       MovingBoundaryPreset.ROTATION: rotation,
                       MovingBoundaryPreset.OSCILLATION: oscillation,
                       MovingBoundaryPreset.RIGID_BODY: rigid}
    self._updateEnabledFields()


def _MovingBoundaryPresetDialog_enabled_grouped(self):
    _MovingBoundaryPresetDialog_enabled_flat(self)
    groups = getattr(self, '_gw6Groups', None)
    if not groups:
        return
    preset = self._presetCombo.currentData()
    # Origin / Centre is read by Rotation and Rigid body: it sits in the box of the chosen one
    slot = self._originRigidSlot if preset == MovingBoundaryPreset.RIGID_BODY else self._originRotationSlot
    if self._origin.parentWidget() is not slot:
        slot.layout().addWidget(self._origin)
    for p, group in groups.items():
        group.setVisible(p == preset)
    noValues = preset not in groups
    self._presetNote.setText(self.tr('{0} needs no values.').format(self._presetCombo.currentText())
                             if noValues else '')
    self._presetNote.setVisible(noValues)
    self.adjustSize()


_MovingBoundaryPresetDialog_init_grouped.__wrapped__ = _MovingBoundaryPresetDialog_init_flat
MovingBoundaryPresetDialog.__init__ = _MovingBoundaryPresetDialog_init_grouped
MovingBoundaryPresetDialog._updateEnabledFields = _MovingBoundaryPresetDialog_enabled_grouped
