# -*- coding: utf-8 -*-
"""Operations of the Results workspace pages (rewrite stream S6A)."""


def register(registry) -> None:
    from . import surfaces
    registry.add_operations(surfaces.operations())
    from . import surface_editor_ops
    registry.add_operations(surface_editor_ops.operations())
