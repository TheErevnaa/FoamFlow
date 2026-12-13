# -*- coding: utf-8 -*-
"""The shell family: the window's layout, pages, menus and docks as
operations, and the pieces the presentation families share (``host``: the
live window; ``kit``: operation and value helpers).

The shell operations themselves (``shell.state``, the layout presets and View
menu layout actions, the edge bars, the navigator page, an output tab, the
Panels toggles) are in ``ops`` (S6-unlisted part 4); their provider is the
shell controller's ``ShellCommandHost`` (``host.attach('shell', ...)``).
"""
from __future__ import annotations


def register(registry) -> None:
    from . import ops
    registry.add_operations(ops.operations())
    from . import ops_s6bc
    registry.add_operations(ops_s6bc.operations())
