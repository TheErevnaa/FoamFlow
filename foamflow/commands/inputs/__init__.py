# -*- coding: utf-8 -*-
"""``inputs.*``: the shared input groups several windows embed.

* ``inputs.species.get`` / ``.set`` -- one mixture's composition;
* ``inputs.volume_fractions.get`` / ``.set`` -- secondary-material fractions;
* ``inputs.scalars.get`` / ``.set`` -- user-defined scalar values;
* ``inputs.potential_patches.get`` / ``.set`` -- potential boundary per patch;
* ``inputs.phase_temperature.get`` / ``.set`` -- outlet temperature per phase.

Each group's saving rule is one ``plan`` function in its module: it takes
plain dicts (the values, what is stored) and returns ordered steps
(``_steps``). A window applies the steps to the batch writer it saves with
(``_steps.apply_to_writer``) or to its open transaction
(``_steps.apply_to_db``); the operation applies them inside its own command
transaction. So the window and a command reach the same store.
"""
from __future__ import annotations

MODULES = ('species', 'volume_fractions', 'scalars', 'potential_patches', 'phase_temperature')


def register(registry) -> None:
    import importlib
    for name in MODULES:
        registry.add_operations(importlib.import_module(f'{__name__}.{name}').operations())
