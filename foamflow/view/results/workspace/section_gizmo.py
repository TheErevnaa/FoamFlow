#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The draggable section-plane gizmo for the Results viewport.

Since GH S18 this is the shared :class:`~.plane_manipulator.PlaneManipulator`
(a model-sized sheet, arrow, tilt ball, rotation arcs and centre handle at a
constant size on screen) with the section tool's defaults.  The section tool
(``section_tool.py``) keeps its API:

* ``setPlane`` / ``plane`` / ``setBounds`` (silent), the signals
  ``interactionStarted``, ``planeMoved`` (every move), ``interactionFinished``;
* a drag-axis constraint (free / x / y / z / normal) that reads the pointer ray;
* Lock, with Ctrl+drag moving a locked plane for that one drag;
* a sheet opacity of 0..0.5; the sheet is pickable by default (it pushes the
  plane) and ``setSheetPickable(False)`` hands a press on it to the camera.

Event priorities: the manipulator's interactor observers sit at 1.0, above the
FoamFlow interactor styles (default priority 0), and abort a press they take,
so the camera only sees presses on no handle.  A locked gizmo takes no press
unless Ctrl is held.

The pure geometry (axis direction, pointer-ray travel, the lock decision) lives
in ``plane_manipulator`` and is re-exported here.
"""
from __future__ import annotations

from foamflow.view.results.workspace.plane_manipulator import (  # noqa: F401
    DEFAULT_SHEET_OPACITY, DRAG_AXES, MAX_SHEET_OPACITY, LockGate, PlaneManipulator,
    axis_direction, clamp_opacity, constrained_origin, pointer_travel,
    project_onto_axis)


class SectionGizmo(PlaneManipulator):
    """The section tool's plane: the shared manipulator, sheet pickable."""

    def __init__(self, interactor, parent=None):
        super().__init__(interactor, parent)
        self.setSheetPickable(True)
