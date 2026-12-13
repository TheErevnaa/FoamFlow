# -*- coding: utf-8 -*-
"""Adapters: the layers that already exist, registered as they are.

* ``options_api`` -- the Results and Setup options API (the frozen op table);
* ``workflow`` -- the workflow facade (run, generate, validate, state, case);
* ``setup_fields`` -- the Setup fields as registry fields.
"""
from __future__ import annotations


def register(registry) -> None:
    from . import options_api, setup_fields, workflow
    registry.add_operations(options_api.operations())
    registry.add_operations(workflow.operations())
    registry.add_fields(setup_fields.fields())
