# -*- coding: utf-8 -*-
"""Family ``dynamic_mesh``: the dynamic-mesh page and its dialogs (stream S5).

``model.py`` is the way from the shared dynamic-mesh model to the store; the
families ``remesh`` and ``dynamic_mesh`` both use it.
"""
from __future__ import annotations


def register(registry):
    from .shape_rules import declare    # declared errors completed (shape items 2026-11-18, SC-008)
    from . import ops
    registry.add_operations(declare(ops.operations()))
    from . import ops_page  # S5-1 part 4: the page's region selector and raw dictionary
    registry.add_operations(declare(ops_page.operations()))
    from . import ops_s5b
    registry.add_operations(declare(ops_s5b.operations()))
    from . import ops_model; registry.add_operations(declare(ops_model.operations()))  # noqa: E702 R-DM2
