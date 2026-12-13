# -*- coding: utf-8 -*-
"""``boundary.*``: the Boundary Conditions page and the groups every boundary
dialog shares.

* ``applies`` -- the one "applies when" check of every boundary command
  (the boundary exists, has the type, holds the block, the model is on);
* ``type_ops`` -- ``boundary.list``, ``boundary.type.offered``,
  ``boundary.type.set``;
* ``presets`` -- ``boundary.presets.apply`` (custom presets of the picker);
* ``copy`` -- ``boundary.copy.plan`` / ``boundary.copy``;
* ``turbulence`` -- ``boundary.turbulence.get`` / ``.set`` (the turbulence
  group the inlet and outlet dialogs embed);
* ``phase_fields`` -- ``boundary.phase_fields.get`` / ``.set`` (per-phase
  field BC overrides);
* ``custom_types`` -- ``boundary.custom_types.*`` (user presets and named
  Field BCs of the case's custom-BC file; the Custom BC editor's aids);
* ``custom_fields`` -- ``boundary.custom_fields.get`` / ``.set`` (a boundary's
  field overrides in the case's custom-BC file);
* ``expressions`` -- ``boundary.expressions.plan`` (the editor's Bind row);
* ``fields`` -- ``boundary.fields.get`` / ``.set``: a type dialog's values, one pair driven by
  the boundary type (per-type tables; groups ``patch_interaction``, ``adsorption``,
  ``coded_velocity``);
* ``cyclic`` -- ``boundary.cyclic.get`` / ``.set`` (the cyclic and non-conformal
  cyclic pair);
* ``schemas`` -- schemas attached to existing-layer operations the family
  routes (``setup.boundary_expressions.compile_check``).

A group's saving rule is a ``plan`` function over plain dicts returning
ordered steps (``foamflow.commands.inputs._steps``): a dialog queues them on
the batch writer it saves with, so one dialog save stays one transaction; the
operation applies them in its own command transaction.
"""
from __future__ import annotations

MODULES = ('type_ops', 'presets', 'copy', 'turbulence', 'phase_fields', 'custom_types', 'custom_fields', 'expressions',
           'cyclic', 'fields')
MODULES += ('inlet_functions',)
MODULES += ('window_save',)  # VF2: the boundary windows' saves


def register(registry) -> None:
    import importlib
    for name in MODULES:
        registry.add_operations(importlib.import_module(f'{__name__}.{name}').operations())


# FF-0286: declared result schemas for the operations that had none (result_schemas_dcore.py).
_register_base = register


def register(registry) -> None:  # noqa: F811 - FF-0286
    _register_base(registry)
    from . import result_schemas_dcore
    result_schemas_dcore.apply(registry)


register.__wrapped__ = _register_base


# FF-0459 (owner's yes 2026-11-19): the whole wall dialog as one operation
MODULES += ('wall_whole',)


# FF-0769 (amendment 2): boundary.structural.get / .set, the structural constraint of a coupled boundary.
MODULES += ('thermo_coupled_wall',)


# FF-0769 (hydrostatic): the whole-wall check carries its boundary to wall.check_structural, so the gravity refusal
# names "<boundary>" of region "<region>" as case_generator.structuralHydrostaticError does.
def _ff0769_wall_whole_check():
    from . import wall, wall_whole
    before = wall_whole.check

    def check(db, ctx, values: dict, groups: dict):
        token = wall.WALL_CTX.set(ctx)
        try:
            return before(db, ctx, values, groups)
        finally:
            wall.WALL_CTX.reset(token)
    check.__wrapped__ = before
    wall_whole.check = check


_ff0769_wall_whole_check()
