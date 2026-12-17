# -*- coding: utf-8 -*-
"""The viewport family: the 3D canvas of the open window, by value.

Camera, projection, axes, ruler, rotation centre, background, legends, mouse
mapping, pick mode, picking at a pixel, the clip plane (origin and normal),
named views, the Results context mesh (the Setup mesh behind the graphics,
shown or hidden, with or without edges), the snapshot to a file, the viewport tools (charts, display
list) and the edge bars / floating toolbox of the free layouts.

Every operation acts on the window that is open, through the provider the
window attaches (``foamflow/view/shell/viewport_tools.py:
ViewportCommandHost``); without a window it answers ``precondition_failed``
with reason ``no_window``. Operations that need a displayed graphic answer
reason ``no_graphic`` when the canvas shows none.

The presentation operations write nothing to the store. The ones that change
a graphic's saved view options (background preset, log colour map, named
views, remembered projection) save the graphic through the results objects
service, which runs its own transaction (``transaction='layer'``).
"""
from __future__ import annotations


def register(registry) -> None:
    from . import ops
    from .._conform import conform
    registry.add_operations(conform(ops.operations()))
