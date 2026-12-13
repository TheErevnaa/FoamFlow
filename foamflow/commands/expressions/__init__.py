# -*- coding: utf-8 -*-
"""Family ``expressions``: the Expressions page and its User Functions group
(stream S4; work packages S4-unlisted and S4-6).

``rules.py`` holds the rules as plain functions; ``ops.py`` the operations
(``page_rules.py`` / ``page_ops.py``: the Expressions page itself, S4-6);
``schemas.py`` the schemas this family closes elsewhere (none);
``coverage.py`` which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops, page_ops
    registry.add_operations(ops.operations())
    registry.add_operations(page_ops.operations())
