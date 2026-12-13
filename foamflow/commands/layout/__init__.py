# -*- coding: utf-8 -*-
"""The layout family (rewrite stream S6A, S6-7): the free layout's own hosts
-- the outline, the settings sheet, the Customise-layout dialog, the status
bar's notifications -- as window operations (``ops``); ``coverage`` names the
controls they cover, and the View menu's layout actions, which run the shell
family's ``shell.layout.action.trigger``."""
from __future__ import annotations


def register(registry) -> None:
    from . import ops
    from .._conform import conform
    registry.add_operations(conform(ops.operations()))
