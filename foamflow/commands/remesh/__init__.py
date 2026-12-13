# -*- coding: utf-8 -*-
"""Family ``remesh``: moving-body remeshing (the Moving-Body Remeshing panel of
the dynamic-mesh page and its tabs; stream S5, work package S5-3).

``rules.py`` holds the settings as a plain dict and the panel's rules;
``analysis.py`` the zone preview, mesh scale and eligibility; ``ops.py`` the
operations; ``coverage.py`` which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    registry.add_operations(ops.operations())
