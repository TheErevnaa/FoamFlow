#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Rigid-body inertia helper presets.

Body models use OpenFOAM's six-value symmetric inertia tensor order:
Ixx, Ixy, Ixz, Iyy, Iyz, Izz.

The helpers are the rules of the rigid-body commands (foamflow/commands/dynamic_mesh/rbd_rules.py).
"""

from foamflow.commands.dynamic_mesh.rbd_rules import (  # noqa: F401
    boxInertia,
    sphereInertia,
    cylinderInertia,
    diagonalInertia,
    movingBoundaryDiagonalInertia,
    validateBodyInertia,
    _requirePositive,
    _pf,
)
