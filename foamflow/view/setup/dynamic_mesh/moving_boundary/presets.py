#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Guided Moving Boundary presets backed by existing Dynamic Mesh models."""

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
        if self.velocity is None:
            self.velocity = Vector.xUnit()
        if self.origin is None:
            self.origin = Vector.zero()
        if self.axis is None:
            self.axis = Vector.zUnit()
        if self.normal is None:
            self.normal = Vector.yUnit()
        if self.rpm is None:
            self.rpm = PFloat('60')
        if self.amplitude is None:
            self.amplitude = Vector.xUnit()
        if self.frequency is None:
            self.frequency = PFloat('1')
        if self.mass is None:
            self.mass = PFloat('1')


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
        entry.rigidBodyMotion.mass = values.mass
        entry.rigidBodyMotion.centerOfMass = values.origin
        entry.rigidBodyMotion.centerOfRotation = values.origin
        return

    raise ValueError(f'Unsupported moving boundary preset: {preset}')
