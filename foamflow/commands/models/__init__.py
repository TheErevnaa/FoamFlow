# -*- coding: utf-8 -*-
"""Models commands (stream S1): energy, solver algorithm, turbulence and the
fvModels groups the Models dialogs edit. Control coverage: ``coverage.py``.
"""
from __future__ import annotations


def register(registry) -> None:
    from . import (attached_files, energy, fvmodel_editors, fvmodels, solver_algorithm, structural, turbulence,
                   user_defined_scalars)
    registry.add_operations(energy.operations())
    registry.add_operations(solver_algorithm.operations())
    registry.add_operations(fvmodels.operations())
    registry.add_operations(turbulence.operations())
    registry.add_operations(fvmodel_editors.operations())   # S1-5
    registry.add_operations(attached_files.operations())    # S1-5
    registry.add_operations(structural.operations())        # S1-6 part A
    registry.add_operations(user_defined_scalars.operations())  # S1-6 part A
    from . import ops_s1b; registry.add_operations(ops_s1b.operations())  # S1-6 parts C, D (S1b)
    from . import ops_s1c
    registry.add_operations(ops_s1c.operations())   # S1c
    from . import register_s1   # S1, after the family was shared (S1-6 part B onward)
    register_s1.register(registry)


# local API review G-S1: the models family runs _conform like the other families, so a field code
# outside errors.FIELD_CODES is mapped onto the vocabulary (the original kept in the
# field's ``rule``), and an OSError leaves as execution_failed / os_error.
class _Conforming:
    def __init__(self, registry):
        self._registry = registry

    def add_operations(self, ops):
        from .._conform import conform
        return self._registry.add_operations(conform(ops))

    def __getattr__(self, name):
        return getattr(self._registry, name)


_register_unconformed = register


def register(registry) -> None:  # noqa: F811
    return _register_unconformed(_Conforming(registry))


register.__wrapped__ = _register_unconformed


# FF-0769: structural solid regions of a multi-region case (models.structural_region.*).
_register_before_ff0769 = register


def register(registry) -> None:  # noqa: F811
    _register_before_ff0769(registry)
    from . import structural_region
    from .._conform import conform
    registry.add_operations(conform(structural_region.operations()))


register.__wrapped__ = _register_before_ff0769
