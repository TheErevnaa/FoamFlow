# -*- coding: utf-8 -*-
"""Family ``mesh``: the Mesh menu (Scale / Translate / Rotate, Info), the checkMesh
quality dialog and the repair dialog (stream S5, work package S5-4).

``importing.py`` and ``import_ops.py``: File > Import's mesh import (part B), run
by the window. ``check_mesh.py`` parses checkMesh output (moved from the view; the old module
name is the same module object); ``rules.py`` holds the dialogs' values as plain
dicts and their rules; ``ops.py`` the operations; ``coverage.py`` which control
each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import import_ops, ops
    registry.add_operations(ops.operations())
    registry.add_operations(import_ops.operations())
    from . import window_steps_vf4; registry.add_operations(window_steps_vf4.operations())  # noqa: E702  VF4 (F6)
    from . import foammesh_ops; registry.add_operations(foammesh_ops.operations())  # noqa: E702  HO3 G2/G9 (.foammesh)


# HO3 wave 3 lane W3B: the read operations of the hand-off's datums, regions and bodies (module tail).
_register_noW3B = register


def register(registry):  # noqa: F811 - wraps register above
    _register_noW3B(registry)
    from . import handoff_datums_bodies_ops
    registry.add_operations(handoff_datums_bodies_ops.operations())


# HO3 wave 4 lane W4B: the read operation of the hand-off's offers and the 2D / wedge banner's apply
# (module tail).
_register_noW4B = register


def register(registry):  # noqa: F811 - wraps register above
    _register_noW4B(registry)
    from . import handoff_offers_ops
    registry.add_operations(handoff_offers_ops.operations())
