# -*- coding: utf-8 -*-
"""Family ``numerics``: the Numerical Conditions page and its editors
(stream S4; work packages S4-unlisted, S4-2 and S4-1).

``fixed_temperature.py`` holds the rules of the fixedTemperature sources
table as plain functions; ``ops.py`` its operations;
``relaxation_rules.py`` / ``relaxation_ops.py`` the Relaxation Factor
Overrides dialog; ``region_rules.py`` / ``region_ops.py`` the Per-Region
Numerics dialog; ``schemas.py`` the
schemas this family closes elsewhere (none); ``coverage.py`` which control
each route covers.
"""
from __future__ import annotations


def register(registry):
    from . import ops, region_ops, relaxation_ops
    registry.add_operations(ops.operations() + relaxation_ops.operations() + region_ops.operations())
    from . import conditions_ops  # S4-1 (S4c): the Numerical Conditions page
    registry.add_operations(conditions_ops.operations())
    from . import advanced_ops, scheme_ops   # S4-2 parts 3 and 4
    registry.add_operations(advanced_ops.operations() + scheme_ops.operations())
    from . import linear_solver_ops
    registry.add_operations(linear_solver_ops.operations())
    from . import window_vf1; registry.add_operations(window_vf1.operations())  # VF1: the page's own save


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


# FF-0769: the stress-analysis numerics of a structural region (numerics.structural_region.*).
_register_before_ff0769 = register


def register(registry):  # noqa: F811
    _register_before_ff0769(registry)
    from . import structural_region_ops
    registry.add_operations([declared(op) for op in structural_region_ops.operations()])


register.__wrapped__ = _register_before_ff0769
