# -*- coding: utf-8 -*-
"""Family ``parallel``: Parallel > Environment (stream S5, work package S5-6
part B3): the number of solver processes (serial or local MPI) and the
decomposition, with the window's apply (store, then prepare the local MPI
workspace when the case is generated). ``rules.py`` holds the dialog's reading
and the apply, ``ops.py`` the operations, ``coverage.py`` the controls.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    registry.add_operations(ops.operations())
