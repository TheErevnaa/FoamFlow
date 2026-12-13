# -*- coding: utf-8 -*-
"""Guided Moving Boundary presets backed by existing Dynamic Mesh models (stream S5,
work package S5-1 part 3; moved here from view/setup/dynamic_mesh/moving_boundary/
presets.py, which re-exports these names).

:func:`preset_values` is the Preset dialog's OK: every field is checked, whatever
the preset, in the dialog's order with its sentences.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from uuid import uuid4

from foamflow.base.dynamic_mesh.motion_function import MotionFunction, MotionFunctionType
from foamflow.base.dynamic_mesh.moving_boundary import (
    MovingBoundaryEntry, PointMotionType, RigidBodyMotion,
)
from foamflow.base.xml_helper import Vector
from foamflow_core.pfloat import PFloat

from .rules import DynamicMeshInputError, pfloat, tr


class MovingBoundaryPreset(Enum):
    FIXED = 'fixed'
    SLIP = 'slip'
    FIXED_NORMAL_SLIP = 'fixedNormalSlip'
    TRANSLATION = 'translation'
    ROTATION = 'rotation'
    OSCILLATION = 'oscillation'
    RIGID_BODY = 'rigidBody'


PRESET_LABELS = {
    MovingBoundaryPreset.FIXED: 'Fixed boundary',
    MovingBoundaryPreset.SLIP: 'Slip boundary',
    MovingBoundaryPreset.FIXED_NORMAL_SLIP: 'Fixed-normal slip',
    MovingBoundaryPreset.TRANSLATION: 'Translating wall',
    MovingBoundaryPreset.ROTATION: 'Rotating component',
    MovingBoundaryPreset.OSCILLATION: 'Oscillating boundary',
    MovingBoundaryPreset.RIGID_BODY: 'Rigid-body boundary',
}


@dataclass
class MovingBoundaryPresetValues:
    velocity: Vector = None
    origin: Vector = None
    axis: Vector = None
    normal: Vector = None
    rpm: PFloat = None
    amplitude: Vector = None
    frequency: PFloat = None
    mass: PFloat = None

    def __post_init__(self):
        # Q-DMPHYS-14 (2026-11-20): no preset value has a default. OpenFOAM 13 reads each one the
        # presets write with no default, so the preset opens blank and refuses it as required until
        # it is entered (check_preset, at the end of the module):
        #   velocity        linearMotion.C:92
        #   origin, axis    rotatingMotion.C:58-59
        #   rpm (omega)     rotatingMotion.C:60, omega1.C:47-50 (neither rpm nor omega: fatal)
        #   normal (n)      fixedNormalSlipPointPatchField.C:51
        #   amplitude       oscillatingLinearMotion.C:92
        #   origin as the centre of mass (rigid body)  sixDoFRigidBodyMotion.C:117
        # None = not entered; PFloat is kept imported for the type hints.
        # (13 lines as before: the cited lines 142, 154, 168, 181 do not move, FF-H712.)
        pass
        # Q-DMPHYS-11: no frequency default (oscillatingLinearMotion.C:93 reads it with no default);
        # no mass default (sixDoFRigidBodyMotion.C:129): the preset does not fill a value
        # OpenFOAM 13 requires the user to enter; None = not entered
        # (check_preset, at the end of the module).


PRESET_VECTORS = ('velocity', 'origin', 'axis', 'normal', 'amplitude')
PRESET_KEYS = PRESET_VECTORS + ('rpm', 'frequency', 'mass')
_C = 'MovingBoundaryPresetDialog'


def default_values() -> dict:
    """The Preset dialog's fields as it opens (texts)."""
    # Q-DMPHYS-14: every field opens blank (no preset value has a default)
    out = {k: ['', '', ''] for k in PRESET_VECTORS}
    out.update(rpm='', frequency='', mass='')     # Q-DMPHYS-11/14: blank, required by check_preset
    return out


def preset_values(values: dict) -> MovingBoundaryPresetValues:
    """MovingBoundaryPresetDialog._accept: ``values`` (keys not given keep the dialog's
    defaults) checked in the dialog's order, every field whatever the preset."""
    from .motion_rules import vector
    if not isinstance(values, dict):
        raise DynamicMeshInputError('values: a dict', field='values', reason='not_a_dict')
    unknown = sorted(set(values) - set(PRESET_KEYS))
    if unknown:
        raise DynamicMeshInputError(f'unknown key(s) of a preset: {unknown}; known: {list(PRESET_KEYS)}',
                                    field=unknown[0], reason='unknown_key')
    for key, value in values.items():
        if key in PRESET_VECTORS:
            ok = (isinstance(value, (list, tuple)) and len(value) == 3
                  and all(isinstance(c, (str, int, float)) and not isinstance(c, bool) for c in value))
            if not ok:
                raise DynamicMeshInputError(f'{key}: a vector of three texts', field=key, reason='not_a_vector')
        elif isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise DynamicMeshInputError(f'{key}: a text', field=key, reason='not_a_text')
    v = {**default_values(), **values}
    return MovingBoundaryPresetValues(
        velocity=_optional_vector(v['velocity'], tr(_C, 'Velocity'), 'velocity'),     # Q-DMPHYS-14: check_preset
        origin=_optional_vector(v['origin'], tr(_C, 'Origin'), 'origin'),     # Q-DMPHYS-14: check_preset
        axis=_optional_vector(v['axis'], tr(_C, 'Axis'), 'axis'),     # Q-DMPHYS-14: check_preset
        normal=_optional_vector(v['normal'], tr(_C, 'Normal'), 'normal'),     # Q-DMPHYS-14: check_preset
        amplitude=_optional_vector(v['amplitude'], tr(_C, 'Amplitude'), 'amplitude'),     # Q-DMPHYS-14: check_preset
        rpm=_optional_number(v['rpm'], tr(_C, 'Speed'), 'rpm'),     # Q-DMPHYS-11: no bound; -14: check_preset
        frequency=_optional_number(v['frequency'], tr(_C, 'Frequency'), 'frequency'),     # check_preset
        mass=_optional_number(v['mass'], tr(_C, 'Mass'), 'mass'),     # check_preset
    )


def applyMovingBoundaryPreset(entry: MovingBoundaryEntry,
                              preset: MovingBoundaryPreset,
                              values: MovingBoundaryPresetValues | None = None) -> None:
    values = values or MovingBoundaryPresetValues()
    entry.useFixedNormal = False
    entry.motionFunctions = []

    if preset == MovingBoundaryPreset.FIXED:
        entry.pointMotionType = PointMotionType.FIXED
        return

    if preset == MovingBoundaryPreset.SLIP:
        entry.pointMotionType = PointMotionType.SLIP
        return

    if preset == MovingBoundaryPreset.FIXED_NORMAL_SLIP:
        entry.pointMotionType = PointMotionType.SLIP
        entry.useFixedNormal = True
        entry.normal = values.normal
        return

    if preset == MovingBoundaryPreset.TRANSLATION:
        entry.pointMotionType = PointMotionType.PRESCRIBED_MOTION
        entry.motionFunctions = [
            MotionFunction(
                uuid=uuid4(),
                order=1,
                functionType=MotionFunctionType.LINEAR_TRANSLATION,
                velocity=values.velocity,
            )
        ]
        return

    if preset == MovingBoundaryPreset.ROTATION:
        entry.pointMotionType = PointMotionType.PRESCRIBED_MOTION
        entry.motionFunctions = [
            MotionFunction(
                uuid=uuid4(),
                order=1,
                functionType=MotionFunctionType.ROTATION,
                origin=values.origin,
                axis=values.axis,
                rpm=values.rpm,
            )
        ]
        return

    if preset == MovingBoundaryPreset.OSCILLATION:
        entry.pointMotionType = PointMotionType.PRESCRIBED_MOTION
        entry.motionFunctions = [
            MotionFunction(
                uuid=uuid4(),
                order=1,
                functionType=MotionFunctionType.LINEAR_OSCILLATION,
                linearAmplitude=values.amplitude,
                frequency=values.frequency,
            )
        ]
        return

    if preset == MovingBoundaryPreset.RIGID_BODY:
        entry.pointMotionType = PointMotionType.RIGID_BODY_MOTION
        if not isinstance(entry.rigidBodyMotion, RigidBodyMotion):
            entry.rigidBodyMotion = RigidBodyMotion()
        entry.rigidBodyMotion.mass = entry.rigidBodyMotion.mass if values.mass is None else values.mass
        entry.rigidBodyMotion.centerOfMass = values.origin
        entry.rigidBodyMotion.centerOfRotation = values.origin
        return

    raise ValueError(f'Unsupported moving boundary preset: {preset}')


# DMPHYS phase 4, Q-DMPHYS-11 (coordinator decision 2026-11-19), at the tail so no cited line
# moves (FF-H712): a preset value follows the rule of the dialog that edits the same value.
# * Speed (rpm): no bound, as the Rotation dialog (motion_rules, pfloat with no bound).
# * Frequency (oscillation): OpenFOAM 13 reads it with no default (oscillatingLinearMotion.C:93): the
#   preset opens blank, blank is refused as required, 0 or a negative frequency runs and is
#   accepted with a warning (solver_limits.frequency_refusal / frequency_warnings).
# * Mass (rigid body): OpenFOAM 13 reads it with no default (sixDoFRigidBodyMotion.C:129) and
#   divides by it (:289). The preset does not fill it: blank keeps the boundary's own mass; an
#   entered 0 is refused, a negative mass warned (six_dof_mass_refusal / six_dof_mass_warnings).
#   The moments of inertia (:130) are never filled by a preset.
def _optional_number(value, label, field):
    """Blank -> None (not entered); otherwise a number with no FoamFlow bound."""
    from .solver_limits import blank
    if blank(value):
        return None
    return pfloat(str(value), label, field)


def _optional_vector(value, label, field):
    """Q-DMPHYS-14: three blank texts -> None (not entered); otherwise the dialog's vector rule
    (each component a number: a single blank component is refused by name)."""
    from .motion_rules import vector
    from .solver_limits import blank
    if all(blank(c) for c in value):
        return None
    return vector(value, label, field)


# Q-DMPHYS-14 (2026-11-20, the owner's v13 rule: a value OpenFOAM 13 requires has no default, it
# opens blank and is required): field -> (dialog label, why, what to enter), per preset.
_REQUIRED = {
    MovingBoundaryPreset.FIXED_NORMAL_SLIP: (
        ('normal', 'Normal', 'fixedNormalSlip reads n with no default (fixedNormalSlipPointPatchField.C:51)',
         'Enter the normal direction the boundary points keep fixed.'),
    ),
    MovingBoundaryPreset.TRANSLATION: (
        ('velocity', 'Velocity', 'linearMotion reads velocity with no default (linearMotion.C:92)',
         'Enter the velocity of the translating wall.'),
    ),
    MovingBoundaryPreset.ROTATION: (
        ('origin', 'Origin', 'rotatingMotion reads origin with no default (rotatingMotion.C:58)',
         'Enter a point on the rotation axis.'),
        ('axis', 'Axis', 'rotatingMotion reads axis with no default (rotatingMotion.C:59)',
         'Enter the direction of the rotation axis.'),
        ('rpm', 'Speed', 'rotatingMotion reads the speed with no default (rotatingMotion.C:60; omega1.C:47-50 '
         'stops when neither rpm nor omega is given)', 'Enter the rotational speed in rpm.'),
    ),
    MovingBoundaryPreset.OSCILLATION: (
        ('amplitude', 'Amplitude', 'oscillatingLinearMotion reads amplitude with no default '
         '(oscillatingLinearMotion.C:92)', 'Enter the amplitude of the oscillation.'),
    ),
    MovingBoundaryPreset.RIGID_BODY: (
        ('origin', 'Origin', 'sixDoFRigidBodyMotion reads centreOfMass with no default '
         '(sixDoFRigidBodyMotion.C:117); the preset writes the origin as the centre of mass and of rotation',
         'Enter the centre of mass of the body.'),
    ),
}


def preset_required_refusal(preset, values: MovingBoundaryPresetValues):
    """The first value ``preset`` uses that is not entered, in the dialog's order: (field, sentence),
    or ('', '')."""
    for field, label, why, what in _REQUIRED.get(MovingBoundaryPreset(preset), ()):
        if getattr(values, field) is None:
            return field, f'{tr(_C, label)} is required: OpenFOAM 13 {why}. {what}'
    return '', ''


def check_preset(preset, values: MovingBoundaryPresetValues) -> None:
    """The dialog rules of the values ``preset`` uses: raises DynamicMeshInputError (why, and what
    to enter), or warns (solver_limits.warn) for a value OpenFOAM 13 runs with a consequence."""
    from .solver_limits import (frequency_refusal, frequency_warnings, six_dof_mass_refusal,
                                six_dof_mass_warnings, warn)
    preset = MovingBoundaryPreset(preset)
    field, sentence = preset_required_refusal(preset, values)
    if field:
        raise DynamicMeshInputError(sentence, field=field, reason='required')
    if preset == MovingBoundaryPreset.OSCILLATION:
        label = tr(_C, 'Frequency')
        refusal = frequency_refusal('linearOscillation', values.frequency, label)
        if refusal:
            raise DynamicMeshInputError(refusal, field='frequency', reason='required')
        for sentence in frequency_warnings('linearOscillation', values.frequency, label):
            warn('frequency', sentence)
    elif preset == MovingBoundaryPreset.RIGID_BODY and values.mass is not None:
        label = tr(_C, 'Mass')
        reason, sentence = six_dof_mass_refusal(values.mass, label)
        if reason:
            raise DynamicMeshInputError(sentence, field='mass', reason=reason)
        for sentence in six_dof_mass_warnings(values.mass, label):
            warn('mass', sentence)

RIGID_BODY_NOT_FILLED = ('The preset does not fill the mass or the moments of inertia: OpenFOAM 13 reads them '
                         'with no default (sixDoFRigidBodyMotion.C:129-130). Enter them in Rigid Body Motion '
                         'before the Save.')


_apply_moving_boundary_preset_unchecked = applyMovingBoundaryPreset


def applyMovingBoundaryPreset(entry: MovingBoundaryEntry,     # noqa: F811
                              preset: MovingBoundaryPreset,
                              values: MovingBoundaryPresetValues | None = None) -> None:
    from .solver_limits import blank, warn
    values = values or MovingBoundaryPresetValues()
    check_preset(preset, values)
    _apply_moving_boundary_preset_unchecked(entry, preset, values)
    if MovingBoundaryPreset(preset) == MovingBoundaryPreset.RIGID_BODY:
        rbm = entry.rigidBodyMotion
        moments = list(getattr(rbm, 'momentOfInertia', None) or [None] * 3)
        if blank(getattr(rbm, 'mass', None)) or len(moments) != 3 or any(blank(m) for m in moments):
            warn('mass', RIGID_BODY_NOT_FILLED)


applyMovingBoundaryPreset.__wrapped__ = _apply_moving_boundary_preset_unchecked


# T8-S7 A5-4 (2026-11-23), at the tail (FF-H712). The rigidBody preset refused a boundary without
# moments of inertia ("Moment of Inertia is required", the rule of moving_boundary.update) but
# took no moment_of_inertia value, so the refusal named a field the preset did not accept. OpenFOAM 13
# reads momentOfInertia with no default (sixDoFRigidBodyMotion.C:130) and divides by each principal
# moment (sixDoFRigidBodyMotionI.H:82-98). The preset now takes the three principal moments
# (moment_of_inertia; the Preset dialog's Moment of Inertia row, enabled for Rigid-body boundary):
# blank keeps the boundary's own moments (as the mass), an entered 0 is refused with the reason of
# the Rigid Body Motion dialog (solver_limits.six_dof_moment_refusal).
PRESET_KEYS = PRESET_KEYS + ('moment_of_inertia',)     # preset_values reads the name at call time
MovingBoundaryPresetValues.momentOfInertia = None      # not entered (a class default, not a field)
RIGID_BODY_NOT_FILLED = ('The preset leaves the mass or the moments of inertia blank: OpenFOAM 13 reads them with '
                         'no default (sixDoFRigidBodyMotion.C:129-130). Enter them in the preset (Mass, Moment of '
                         'Inertia) or in Rigid Body Motion before the Save.')
_default_values_no_moments = default_values


def default_values() -> dict:     # noqa: F811
    return {**_default_values_no_moments(), 'moment_of_inertia': ['', '', '']}


default_values.__wrapped__ = _default_values_no_moments
_preset_values_no_moments = preset_values


def preset_values(values: dict) -> MovingBoundaryPresetValues:     # noqa: F811
    """... plus moment_of_inertia: three texts (the principal moments xx, yy, zz), each blank or a
    number with no FoamFlow bound; all blank = not entered."""
    if not isinstance(values, dict) or 'moment_of_inertia' not in values:
        return _preset_values_no_moments(values)
    moments = values['moment_of_inertia']
    rest = {k: v for k, v in values.items() if k != 'moment_of_inertia'}
    out = _preset_values_no_moments(rest)     # the other keys checked first
    ok = (isinstance(moments, (list, tuple)) and len(moments) == 3
          and all(isinstance(c, (str, int, float)) and not isinstance(c, bool) for c in moments))
    if not ok:
        raise DynamicMeshInputError('moment_of_inertia: three texts (the principal moments xx, yy, zz)',
                                    field='moment_of_inertia', reason='not_a_vector')
    label = tr(_C, 'Moment of Inertia')
    parsed = [_optional_number(m, label, 'moment_of_inertia') for m in moments]
    if all(p is None for p in parsed):
        return out
    if any(p is None for p in parsed):
        from .solver_limits import six_dof_moment_required
        raise DynamicMeshInputError(six_dof_moment_required(parsed, label), field='moment_of_inertia',
                                    reason='required')
    out.momentOfInertia = parsed
    return out


preset_values.__wrapped__ = _preset_values_no_moments
_check_preset_no_moments = check_preset


def check_preset(preset, values: MovingBoundaryPresetValues) -> None:     # noqa: F811
    _check_preset_no_moments(preset, values)
    moments = getattr(values, 'momentOfInertia', None)
    if MovingBoundaryPreset(preset) == MovingBoundaryPreset.RIGID_BODY and moments is not None:
        from .solver_limits import six_dof_moment_refusal, six_dof_moment_warnings, warn
        label = tr(_C, 'Moment of Inertia')
        if refusal := six_dof_moment_refusal(moments, label):
            raise DynamicMeshInputError(refusal, field='moment_of_inertia', reason='zero')
        for sentence in six_dof_moment_warnings(moments, label):
            warn('moment_of_inertia', sentence)


check_preset.__wrapped__ = _check_preset_no_moments
_apply_preset_no_moments = applyMovingBoundaryPreset


def applyMovingBoundaryPreset(entry: MovingBoundaryEntry,     # noqa: F811
                              preset: MovingBoundaryPreset,
                              values: MovingBoundaryPresetValues | None = None) -> None:
    from .solver_limits import collecting, warn
    values = values or MovingBoundaryPresetValues()
    moments = getattr(values, 'momentOfInertia', None)
    rigid = MovingBoundaryPreset(preset) == MovingBoundaryPreset.RIGID_BODY
    if not (rigid and moments is not None):
        return _apply_preset_no_moments(entry, preset, values)
    check_preset(preset, values)
    with collecting() as notes:     # RIGID_BODY_NOT_FILLED is decided after the moments are set
        _apply_preset_no_moments(entry, preset, values)
    entry.rigidBodyMotion.momentOfInertia = list(moments)
    from .solver_limits import blank
    rbm = entry.rigidBodyMotion
    for note in notes:
        if note['text'] == RIGID_BODY_NOT_FILLED and not blank(getattr(rbm, 'mass', None)):
            continue
        warn(note['field'], note['text'])


applyMovingBoundaryPreset.__wrapped__ = _apply_preset_no_moments
