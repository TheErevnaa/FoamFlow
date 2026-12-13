# -*- coding: utf-8 -*-
"""Results report dialogs and pages as commands (rewrite stream S6A, S6-1).

See ``ops.py`` for the operations and ``coverage.py`` for the controls they
cover."""
from __future__ import annotations


def register(registry) -> None:
    from . import ops
    from .._conform import conform
    registry.add_operations(conform(ops.operations()))
