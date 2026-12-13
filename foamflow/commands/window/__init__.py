# -*- coding: utf-8 -*-
"""Family ``window``: the main window's own controls (stream S5, work package S5-6
part B3): File > New / Open / Open Recent / Close / Save / Save Project As /
Save As, the Outline (pages and filter), View > Terminal and Settings > Theme.
They run on the open window through ``view/main_window/window_host.py``.
``ops.py`` the operations, ``coverage.py`` which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    from .._conform import conform
    registry.add_operations(conform(ops.operations()))
