# -*- coding: utf-8 -*-
"""Family ``case_wizard``: the choices of the New Project wizard (stream S3,
work package S3-6).

``rules.py`` turns the wizard's choices (a plain dict) into the ordered store
values it writes; ``ops.py`` holds the operations; ``coverage.py`` which
control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    registry.add_operations(ops.operations())
