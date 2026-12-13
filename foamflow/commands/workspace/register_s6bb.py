# -*- coding: utf-8 -*-
"""The operations of sub-stream S6Bb (S6-5 parts b, c, d), registered into
the workspace family by ``__init__.register``."""
from __future__ import annotations


def register(registry) -> None:
    from . import animation_ops, cell_selection_ops, image_ops, quantity_ops
    registry.add_operations(cell_selection_ops.operations())
    registry.add_operations(animation_ops.operations())
    registry.add_operations(quantity_ops.operations())
    registry.add_operations(image_ops.operations())
