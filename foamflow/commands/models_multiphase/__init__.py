# -*- coding: utf-8 -*-
"""Multiphase model commands (stream S1): the wave conditions (work package
S1-4); the multiphase dialog follows in S1-1. Control coverage: ``coverage.py``.
"""
from __future__ import annotations


def register(registry) -> None:
    from . import wave_conditions
    registry.add_operations(wave_conditions.operations())


# ----------------------------------------------------------------------------- SC-008 (API_CONVENTIONS.md 10)
def declared(op):
    """``op`` with the session's own codes it can answer declared: no_case (needs a case), busy (refused
    while the solver runs), confirm_required (destructive), validation_failed (takes parameters),
    persistence_failed (writes in a command transaction)."""
    import dataclasses
    own = (('no_case', op.needs_case), ('busy', op.refused_while_solver_runs),
           ('confirm_required', op.destructive), ('validation_failed', bool(op.params)),
           ('persistence_failed', op.transaction == 'command'))
    errors = tuple(op.errors) + tuple(c for c, on in own if on and c not in op.errors)
    return op if errors == tuple(op.errors) else dataclasses.replace(op, errors=errors)


class _Declaring:
    def __init__(self, registry):
        self._registry = registry

    def add_operations(self, ops):
        return self._registry.add_operations([declared(op) for op in ops])

    def __getattr__(self, name):
        return getattr(self._registry, name)


_register = register


def register(registry):  # noqa: F811 - the family's operations, declared
    return _register(_Declaring(registry))


# local API review G-S1: the family runs _conform like the other families (field codes in the
# errors.FIELD_CODES vocabulary, the original kept in ``rule``).
_register_unconformed = register


def register(registry) -> None:  # noqa: F811
    from ..models import _Conforming
    return _register_unconformed(_Conforming(registry))


register.__wrapped__ = _register_unconformed
