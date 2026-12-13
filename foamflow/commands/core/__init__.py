# -*- coding: utf-8 -*-
"""Operations of the command layer itself.

* ``fields.describe`` / ``fields.get`` / ``fields.set`` / ``fields.validate``
  -- read and write any registered field by id;
* ``catalogue.get`` / ``catalogue.hash`` -- the registered set;
* ``jobs.list`` / ``jobs.get`` / ``jobs.cancel`` -- long-running commands;
* ``run.status`` -- the run state (solver, batch, workflow) without Qt;
* ``app.state`` / ``app.quit`` -- the application (``app_ops``; the window
  hands over its quit hook with ``app_ops.set_app_host``).
"""
from __future__ import annotations


def register(registry) -> None:
    from . import app_ops, field_ops, misc_ops
    registry.add_operations(field_ops.operations(registry))
    registry.add_operations(misc_ops.operations(registry))
    registry.add_operations(app_ops.operations(registry))
