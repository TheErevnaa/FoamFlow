# -*- coding: utf-8 -*-
"""Family ``app_settings``: the application's own settings dialogs of the Settings
menu (stream S5, work package S5-6 part B): Solver Environment, 3D view quality,
OpenFOAM v13 Readiness. ``rules.py`` holds the dialogs' values and rules as plain
dicts, ``ops.py`` the operations, ``coverage.py`` which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    registry.add_operations(ops.operations())
