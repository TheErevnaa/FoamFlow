# -*- coding: utf-8 -*-
"""Operation and parameter aliases (FF-0294, owner's yes 2026-11-18; decisions 15, 16, 18).

An alias is an old name that keeps working after a rename:

* an operation alias ``old.id -> new.id``: ``Registry.operation('old.id')``
  answers the ``new.id`` entry, so the session, the local API and recorded
  scripts run the new operation under either name;
* a parameter alias ``(op, old) -> new``: a call that names ``old`` runs as if
  it had named ``new``. Naming both is refused (``validation_failed``, field
  code ``unknown_field`` on the old name), and nothing runs.

Declared with ``Registry.alias(old, new)`` / ``Registry.param_alias(op, old, new)``
or, in a family sub-package, with the module attributes

    ALIASES = {'old.id': 'new.id'}
    PARAM_ALIASES = {'new.id': {'on': 'enabled'}}

which ``build()`` reads after the family's ``register`` hook. The catalogue
lists them (an operation's ``aliases``; a parameter's ``aliases``; the
top-level ``aliases`` map old -> new) only when there is at least one, so a
registry without aliases has the same catalogue (and hash) as before.

Kept on the registry instance (``registry.aliases``, ``registry.param_aliases``)
so a test registry has its own.
"""
from __future__ import annotations

from typing import Optional

from .errors import FieldError, ValidationFailed


def op_aliases(reg) -> dict:
    """``{old: new}`` of ``reg`` (created on first use)."""
    got = reg.__dict__.get('aliases')
    if got is None:
        got = reg.__dict__['aliases'] = {}
    return got


def param_aliases(reg) -> dict:
    """``{op_id: {old: new}}`` of ``reg`` (created on first use)."""
    got = reg.__dict__.get('param_aliases')
    if got is None:
        got = reg.__dict__['param_aliases'] = {}
    return got


def add_alias(reg, old: str, new: str) -> None:
    """``old`` names the operation ``new`` from now on. ``new`` must be registered
    when the registry is checked; ``old`` must not be an operation itself."""
    from .operations import OP_ID_RE
    if not OP_ID_RE.match(old):
        raise ValueError(f'alias {old!r} does not follow the naming rule')
    if old == new:
        raise ValueError(f'alias {old!r} names itself')
    if old in reg.operations:
        raise ValueError(f'alias {old!r} is a registered operation')
    table = op_aliases(reg)
    if table.get(old, new) != new:
        raise ValueError(f'alias {old!r} already names {table[old]!r}')
    table[old] = new


def add_param_alias(reg, op_id: str, old: str, new: str) -> None:
    """In operation ``op_id`` (its current id), the parameter ``old`` is ``new``."""
    if old == new:
        raise ValueError(f'{op_id}: parameter alias {old!r} names itself')
    table = param_aliases(reg).setdefault(op_id, {})
    if table.get(old, new) != new:
        raise ValueError(f'{op_id}: parameter alias {old!r} already names {table[old]!r}')
    table[old] = new


def resolve(reg, op_id: str) -> str:
    """The current id of ``op_id`` (itself when it is not an alias)."""
    if op_id in reg.operations:
        return op_id
    return op_aliases(reg).get(op_id, op_id)


def aliases_of(reg, op_id: str) -> list:
    return sorted(old for old, new in op_aliases(reg).items() if new == op_id)


def value_aliases(reg) -> dict:
    """``{op_id: {param: fn}}``: an old form of a parameter's value -> its current form."""
    got = reg.__dict__.get('value_aliases')
    if got is None:
        got = reg.__dict__['value_aliases'] = {}
    return got


def add_value_alias(reg, op_id: str, param: str, fn) -> None:
    """A value alias: ``fn(value)`` answers the current form of an old value of
    ``param`` (and any other value unchanged). Applied after the name aliases,
    before the parameters are checked (FF-0259: a chart's old serial number)."""
    if not callable(fn):
        raise ValueError(f'value alias {op_id}.{param}: not callable')
    value_aliases(reg).setdefault(op_id, {})[param] = fn


def canonical_params(reg, op_id: str, params: Optional[dict]) -> dict:
    """``params`` with every parameter alias of ``op_id`` (a current id) renamed and
    every old value form converted (value aliases).
    Raises ``ValidationFailed`` when an alias and its new name are both given."""
    params = dict(params or {})
    table = param_aliases(reg).get(op_id)
    errors = []
    for old, new in sorted((table or {}).items()):
        if old not in params:
            continue
        if new in params:
            errors.append(FieldError(old, 'unknown_field',
                                     f'{op_id}: give {new!r} or its old name {old!r}, not both',
                                     alias_of=new))
            continue
        params[new] = params.pop(old)
    if errors:
        raise ValidationFailed(errors=errors, operation=op_id)
    for name, fn in sorted((value_aliases(reg).get(op_id) or {}).items()):
        if name in params:
            params[name] = fn(params[name])
    return params


def check(reg) -> list:
    """Problems with the aliases of ``reg``; [] when consistent."""
    problems = []
    for old, new in sorted(op_aliases(reg).items()):
        if old in reg.operations:
            problems.append(f'alias {old}: it is also a registered operation')
        if new not in reg.operations:
            problems.append(f'alias {old}: its operation {new} is not registered')
    for op_id, table in sorted(param_aliases(reg).items()):
        op = reg.operations.get(op_id)
        if op is None:
            problems.append(f'parameter aliases of {op_id}: the operation is not registered')
            continue
        names = {p.name for p in op.params}
        for old, new in sorted(table.items()):
            if new not in names:
                problems.append(f'{op_id}: parameter alias {old} -> {new}: no parameter {new}')
            if old in names:
                problems.append(f'{op_id}: parameter alias {old} is itself a parameter')
    for op_id, table in sorted(value_aliases(reg).items()):
        op = reg.operations.get(op_id)
        names = {p.name for p in op.params} if op is not None else set()
        for name in sorted(table):
            if name not in names:
                problems.append(f'{op_id}: value alias of {name}: no such parameter')
    return problems


def read_family(reg, module) -> None:
    """Declare the ``ALIASES`` / ``PARAM_ALIASES`` / ``VALUE_ALIASES`` of a family sub-package."""
    for old, new in sorted((getattr(module, 'ALIASES', None) or {}).items()):
        add_alias(reg, old, new)
    for op_id, table in sorted((getattr(module, 'PARAM_ALIASES', None) or {}).items()):
        for old, new in sorted(table.items()):
            add_param_alias(reg, op_id, old, new)
    for op_id, table in sorted((getattr(module, 'VALUE_ALIASES', None) or {}).items()):
        for name, fn in sorted(table.items()):
            add_value_alias(reg, op_id, name, fn)


def describe_into(reg, cat: dict) -> dict:
    """Add the aliases of ``reg`` to a catalogue dict (nothing when there are none)."""
    ops = op_aliases(reg)
    pars = param_aliases(reg)
    if not ops and not any(pars.values()):
        return cat
    if ops:
        cat['aliases'] = dict(sorted(ops.items()))
    for entry in cat.get('operations', ()):
        olds = aliases_of(reg, entry['id'])
        if olds:
            entry['aliases'] = olds
        table = pars.get(entry['id']) or {}
        for p in entry.get('params', ()):
            names = sorted(old for old, new in table.items() if new == p['name'])
            if names:
                p['aliases'] = names
    return cat


__all__ = ['op_aliases', 'param_aliases', 'add_alias', 'add_param_alias', 'resolve', 'aliases_of',
           'value_aliases', 'add_value_alias', 'canonical_params', 'check', 'read_family', 'describe_into']
