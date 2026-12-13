# -*- coding: utf-8 -*-
"""Results graphics pages as commands (rewrite stream S6A, S6-3).

The graphic dialogs, the colour-map dialog and legend pop-up, the graphic
view's panels and the workspace graphic editor edit a ``Graphic`` model object
(and its ``DisplayItem`` objects) and persist it through the model layer.
Those persists go through the operations of ``ops.py`` (and ``custom.py``,
the editor's custom kinds); the views call them
through ``client.py``. ``window.py`` holds the operations on the open graphic
views (family ``results.graphic_view``, through ``shell.host``). ``scenes.py`` holds
the Scenes page's store writes and its window part (family
``results.scenes``, S6-4 part 4b); ``sections.py`` the section tool's
(family ``results.sections``, part 4c). ``coverage.py`` names the controls they cover."""
from __future__ import annotations


def register(registry) -> None:
    from .._conform import conform
    from . import custom, ops, scenes, sections, window
    registry.add_operations(conform(ops.operations()))
    registry.add_operations(conform(scenes.operations()))
    registry.add_operations(conform(sections.operations()))
    registry.add_operations(conform(custom.operations()))
    registry.add_operations(conform(window.operations()))
