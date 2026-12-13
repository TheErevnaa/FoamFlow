# -*- coding: utf-8 -*-
"""Family ``case_tools``: the main window's Case Tools menu and its "Preview
Generated Files" dialog (stream S5, work package S5-6 part B), on the open case's
folder: clean time folders and postProcessing, the .foam marker, open the folder,
validate, list and read the case files. ``rules.py`` acts on a folder given as a
path, ``ops.py`` the operations, ``coverage.py`` which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops
    registry.add_operations(ops.operations())
