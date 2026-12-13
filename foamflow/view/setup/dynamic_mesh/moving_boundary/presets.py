#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Guided Moving Boundary presets backed by existing Dynamic Mesh models.

The presets live in the command layer (foamflow/commands/dynamic_mesh/boundary_presets.py,
stream S5-1 part 3), where dynamic_mesh.moving_boundary.preset uses them too; the
names stay importable from here.
"""

from __future__ import annotations

from foamflow.base.dynamic_mesh.moving_boundary import MovingBoundaryEntry
from foamflow.commands.dynamic_mesh import boundary_presets as _presets
from foamflow.commands.dynamic_mesh.boundary_presets import (  # noqa: F401
    PRESET_LABELS, MovingBoundaryPreset, MovingBoundaryPresetValues,
)


def applyMovingBoundaryPreset(entry: MovingBoundaryEntry,
                              preset: MovingBoundaryPreset,
                              values: MovingBoundaryPresetValues | None = None) -> None:
    """boundary_presets.applyMovingBoundaryPreset (the preset's point motion type, motion
    functions, normal or rigid-body mass / centre onto the entry)."""
    _presets.applyMovingBoundaryPreset(entry, preset, values)
