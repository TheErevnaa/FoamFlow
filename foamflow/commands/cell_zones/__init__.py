# -*- coding: utf-8 -*-
"""Family ``cell_zones``: the Cell Zone Conditions page and its dialogs
(stream S3, work packages S3-3 and S3-4).

``rotor_disk.py`` holds the global Rotor Disk dialog's rule and operations;
``condition.py`` the Cell Zone Condition dialog's, its preview's, the Copy
dialog's and the page list's;
``coverage.py`` says which control each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import condition, rotor_disk
    registry.add_operations(rotor_disk.operations())
    registry.add_operations(condition.operations())
