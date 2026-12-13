# -*- coding: utf-8 -*-
"""Family ``help``: what the Help menu's dialogs show (stream S5, work package S5-6
part B): the third-party software list, the material library's attribution and
licence files, the OpenFOAM v13 capability matrix. Read-only; no case needed.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    from .._conform import conform
    registry.add_operations(conform(ops.operations()))
