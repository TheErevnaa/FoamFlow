# -*- coding: utf-8 -*-
"""Family ``mesh_interfaces``: the createBaffles workflow of a region (the Mesh
Interfaces part of the Multi-Region Coupling page; stream S5, work package S5-5).

``rules.py`` holds the workflow as a plain dict; ``ops.py`` the operations;
``coverage.py`` which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    registry.add_operations(ops.operations())
    from . import coupling; registry.add_operations(coupling.operations())   # S5c
