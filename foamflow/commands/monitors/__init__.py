# -*- coding: utf-8 -*-
"""Family ``monitors``: the Monitors page, its dedicated dialogs (force, point,
surface, volume), the Function Object monitor dialog and the Function Objects
page (stream S4, work package S4-5).

``rules.py``, ``fo_rules.py`` and ``options.py`` hold the rules as plain
functions the views call; ``ops.py`` the operations; ``schemas.py`` the
schemas this family closes elsewhere (none); ``coverage.py`` which control
each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    registry.add_operations(ops.operations())
