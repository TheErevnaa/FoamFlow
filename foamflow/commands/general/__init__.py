# -*- coding: utf-8 -*-
"""Family ``general``: the General page (stream S3, work package S3-5).

``rules.py`` holds the page's save rule on a plain dict, ``ops.py`` the
operations, ``writes.py`` the window writer's rule inside a command
transaction (also used by ``run_conditions``), ``coverage.py`` which control
each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    registry.add_operations(ops.operations())
