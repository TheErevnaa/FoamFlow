# -*- coding: utf-8 -*-
"""Family ``run``: the Run page and its batch tools (stream S4; work packages
S4-7 and S4-6).

``rules.py`` holds the page's rules as plain functions over the workflow
facade; ``ops.py`` the operations; ``doe.py`` / ``batch.py`` the rules of the
batch tools (Generate Samples, Import, the batch case list) and
``batch_ops.py`` their operations; ``schemas.py`` the schemas this family
closes on the adapter operations it uses; ``coverage.py`` which control each
route covers.
"""
from __future__ import annotations


def register(registry):
    from . import batch_ops, ops
    registry.add_operations(ops.operations())
    registry.add_operations(batch_ops.operations())
