# -*- coding: utf-8 -*-
"""The console family: the window's Console (the solver output it shows) and
the solver's log files, by value.

Reads are text sources (``from_line``, ``max_lines`` -> ``text_lines``):
``console.text`` is exactly what the Console shows now (after its filter and
fold), ``console.lines`` every line it holds, ``console.log`` the case's
``stdout.log`` / ``stderr.log`` as written by the solver. Actions are the
Console's tools: filter, Find (text, next, previous), Fold, Follow, Wrap, the
jump to the last warning, Load full log.

Every operation acts on the window that is open, through the provider the
Console attaches (``foamflow/view/dock_widgets/console_dock.py:
ConsoleCommandHost``); without a window it answers ``precondition_failed``
with reason ``no_window``. Nothing here writes the store.
"""
from __future__ import annotations


def register(registry) -> None:
    from . import ops
    from .._conform import conform
    registry.add_operations(conform(ops.operations()))
