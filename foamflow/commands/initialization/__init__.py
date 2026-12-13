# -*- coding: utf-8 -*-
"""Family ``initialization``: the Initialization page and its read-outs
(stream S4; work packages S4-unlisted, S4-3 and S4-4).

``rules.py`` / ``page_rules.py`` / ``section_rules.py`` hold the rules as plain
functions; ``ops.py`` / ``page_ops.py`` / ``section_ops.py`` the operations;
``schemas.py`` the schemas this family closes elsewhere (none);
``coverage.py`` which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import free_stream, ops, page_ops, section_ops
    registry.add_operations(ops.operations() + page_ops.operations() + section_ops.operations()
                            + free_stream.operations())
