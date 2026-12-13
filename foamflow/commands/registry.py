# -*- coding: utf-8 -*-
"""The registry: every field and every operation, by id.

Families register in their own sub-package of ``foamflow/commands/`` (for
example ``foamflow/commands/models/``). A sub-package whose ``__init__``
defines ``register(registry)`` is discovered and called once, in sorted name
order, when the default registry is first built. Nobody edits this file to add
a family.

    def register(registry):
        registry.add_field(Field(...))
        registry.add_operation(Operation(...))

Ids are unique: registering an id twice raises ``ValueError`` at start-up,
so two families can never claim the same field or operation.

Schemas from outside. An operation registered with ``schema: open`` (most
often by the adapters, from a method without plain annotations) is closed by
another module with ``registry.attach_schema(op_id, params=..., result=...)``.
After every family has registered, :func:`build` also picks up a
module-level ``SCHEMAS`` dict from each family sub-package (its
``__init__`` or its ``schemas`` module) and attaches every entry::

    SCHEMAS = {'results.reports.get': {'params': {'report_id': {'type': 'string'}},
                                       'result': {'type': 'object'}}}

An unknown id, a parameter the operation does not have, or an operation that
already has a schema (derived, or attached before) is a ``ValueError`` at
start-up.
"""
from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import pkgutil
import threading
import time
from typing import Iterable, Optional

from .errors import NotFound
from .fields import Field
from .operations import JSON_TYPES, PARAM_KINDS, Operation, Param

SCHEMA_KEYS = frozenset({'params', 'result', 'in_process', 'kinds', 'no_extra_params'})


def json_type(schema) -> tuple:
    """``(type, nullable)`` of a JSON schema: its ``type`` when it is one of
    ``JSON_TYPES`` (a ``[t, 'null']`` pair gives ``t`` and nullable), else ``'any'``."""
    if not isinstance(schema, dict):
        return 'any', False
    t = schema.get('type')
    if isinstance(t, str):
        return (t if t in JSON_TYPES else 'any'), t == 'null'
    if isinstance(t, (list, tuple)):
        rest = [x for x in t if x != 'null']
        nullable = len(rest) != len(t)
        if len(rest) == 1 and rest[0] in JSON_TYPES:
            return rest[0], nullable
        return 'any', nullable
    return 'any', False


class Registry:
    def __init__(self):
        self.fields: dict = {}
        self.operations: dict = {}
        self.families: list = []           # names of the sub-packages registered
        self.built_at: Optional[float] = None   # time.time() when build() started (never in the catalogue)

    # -- registration
    def add_field(self, f: Field) -> Field:
        if f.id in self.fields:
            raise ValueError(f'field {f.id} registered twice')
        self.fields[f.id] = f
        return f

    def add_operation(self, op: Operation) -> Operation:
        if op.id in self.operations:
            raise ValueError(f'operation {op.id} registered twice')
        self.operations[op.id] = op
        return op

    def add_fields(self, items: Iterable[Field]) -> None:
        for f in items:
            self.add_field(f)

    def add_operations(self, items: Iterable[Operation]) -> None:
        for op in items:
            self.add_operation(op)

    def attach_schema(self, op_id: str, params: Optional[dict] = None, result=None, *,
                      in_process: Iterable[str] = (), kinds: Optional[dict] = None,
                      no_extra_params: bool = False, source: str = '') -> Operation:
        """Close the open schema of a registered operation from outside.

        ``params`` maps parameter names to JSON schemas; ``result`` is the JSON
        schema of the result (None keeps the result as registered). A result
        schema with a ``final`` key describes a job: the result becomes
        ``'job'`` and the operation ``long_running``. ``in_process`` names
        parameters only an in-process caller can give (marked
        ``x-in-process`` in their schema; the name ``result``, when the
        operation has no parameter of that name, marks the result). ``kinds`` gives parameter kinds
        (``path``, ``path_out``); a parameter schema may also say
        ``"x-kind": "path"``. ``no_extra_params`` drops ``var_kwargs`` (the
        operation then refuses parameters it does not name).

        Raises ``ValueError`` when the id is unknown, the operation already
        has a schema, or a named parameter does not exist."""
        op = self.operations.get(op_id)
        if op is None:
            raise ValueError(f'attach_schema: no operation {op_id!r}')
        if op.schema_attached:
            raise ValueError(f'attach_schema: {op_id} already has an attached schema')
        if op.schema != 'open':
            raise ValueError(f'attach_schema: {op_id} already has a schema (derived from its code)')
        params = dict(params or {})
        kinds = dict(kinds or {})
        in_process = set(in_process)
        known = {p.name for p in op.params}
        result_in_process = 'result' in in_process and 'result' not in known
        if result_in_process:
            in_process.discard('result')
        unknown = sorted((set(params) | set(kinds) | in_process) - known)
        if unknown and not op.var_kwargs:
            raise ValueError(f'attach_schema: {op_id} has no parameter(s) {unknown}')
        new_params, attached = [], set()
        for p in op.params + _kwargs_params(unknown, params):
            schema = params.get(p.name)
            kind = kinds.get(p.name, (schema or {}).get('x-kind', p.kind) if isinstance(schema, dict) else p.kind)
            if kind not in PARAM_KINDS:
                raise ValueError(f'attach_schema: {op_id}.{p.name}: kind {kind!r}')
            if schema is None and p.name not in in_process and kind == p.kind:
                new_params.append(p)
                continue
            changes = {'kind': kind}
            if schema is not None or p.name in in_process:
                schema = dict(schema or {})
                if p.name in in_process:
                    schema['x-in-process'] = True
                jtype, nullable = json_type(schema)
                changes.update(type=jtype, open=False, schema=schema, nullable=p.nullable or nullable)
                attached.add(p.name)
            new_params.append(dataclasses.replace(p, **changes))
        reasons = [r for r in op.open_reasons
                   if not any(r.startswith(f'param {name}:') for name in attached)]
        changes = {'params': tuple(new_params), 'schema_attached': True}
        if result is not None and result_in_process and isinstance(result, dict):
            result = dict(result, **{'x-in-process': True})
        if result is not None:
            reasons = [r for r in reasons if not r.startswith('result ')]
            if isinstance(result, dict) and 'final' in result:
                changes.update(result='job', long_running=True)
            else:
                changes['result'] = json_type(result)[0]
            changes.update(result_open=False, result_schema=result)
        if no_extra_params:
            reasons = [r for r in reasons if r != 'takes *args/**kwargs']
            changes['var_kwargs'] = False
        changes['open_reasons'] = tuple(reasons)
        changes['schema_source'] = source
        new = dataclasses.replace(op, **changes)
        self.operations[op_id] = new
        return new

    def attach_schemas(self, schemas: dict, source: str = '') -> list:
        """``attach_schema`` for every entry of a ``SCHEMAS`` dict
        (``{op_id: {'params', 'result', 'in_process', 'kinds', 'no_extra_params'}}``)."""
        out = []
        for op_id in sorted(schemas):
            spec = schemas[op_id] or {}
            extra = sorted(set(spec) - SCHEMA_KEYS)
            if extra:
                raise ValueError(f'attach_schema: {op_id}: unknown keys {extra}')
            out.append(self.attach_schema(op_id, spec.get('params'), spec.get('result'),
                                          in_process=spec.get('in_process') or (),
                                          kinds=spec.get('kinds'),
                                          no_extra_params=bool(spec.get('no_extra_params')), source=source))
        return out

    def schema_counts(self) -> dict:
        """How many operations have an open, derived or attached schema."""
        ops = list(self.operations.values())
        return {'operations': len(ops), 'fields': len(self.fields),
                'schema_open': sum(op.schema == 'open' for op in ops),
                'schema_derived': sum(op.schema == 'derived' and not op.schema_attached for op in ops),
                'schema_attached': sum(op.schema_attached for op in ops)}

    # -- lookup
    def field(self, field_id: str) -> Field:
        try:
            return self.fields[field_id]
        except KeyError:
            raise NotFound(f'no field {field_id!r}', field=field_id, reason='unknown_field') from None

    def operation(self, op_id: str) -> Operation:
        try:
            return self.operations[op_id]
        except KeyError:
            raise NotFound(f'no operation {op_id!r}', reason='unknown_operation', operation=op_id) from None

    def check(self) -> list:
        """Cross-checks between entries; [] when consistent."""
        problems = []
        for f in self.fields.values():
            if not f.read_only and f.operation not in self.operations:
                problems.append(f'field {f.id}: its operation {f.operation} is not registered')
        for op in self.operations.values():
            if op.plan_op and op.plan_op not in self.operations:
                problems.append(f'operation {op.id}: its plan query {op.plan_op} is not registered')
        return problems


def family_packages() -> list:
    """The sub-packages of foamflow.commands, sorted (the discovery order)."""
    from foamflow import commands
    return sorted(name for _finder, name, ispkg in pkgutil.iter_modules(commands.__path__)
                  if ispkg and not name.startswith('_'))


def has_submodule(family: str, sub: str) -> bool:
    """``foamflow.commands.<family>.<sub>`` exists (False for a family that is
    not a package on disk)."""
    try:
        return importlib.util.find_spec(f'foamflow.commands.{family}.{sub}') is not None
    except (ImportError, ValueError):
        return False


def family_schemas(name: str, module=None) -> Optional[dict]:
    """The module-level ``SCHEMAS`` dict of a family sub-package: from its
    ``__init__``, else from its ``schemas`` module; None when it has none."""
    module = module or importlib.import_module(f'foamflow.commands.{name}')
    schemas = getattr(module, 'SCHEMAS', None)
    if schemas is None and has_submodule(name, 'schemas'):
        schemas = getattr(importlib.import_module(f'foamflow.commands.{name}.schemas'), 'SCHEMAS', None)
    if schemas is not None and not isinstance(schemas, dict):
        raise ValueError(f'foamflow.commands.{name}: SCHEMAS must be a dict by operation id')
    return schemas


def build(packages: Optional[Iterable[str]] = None) -> Registry:
    """A new registry filled by the family sub-packages (all when None); then
    every family's ``SCHEMAS`` is attached (``Registry.attach_schemas``)."""
    reg = Registry()
    reg.built_at = time.time()       # a source edited after this is not in the registry
    modules = []
    for name in (family_packages() if packages is None else packages):
        module = importlib.import_module(f'foamflow.commands.{name}')
        modules.append((name, module))
        hook = getattr(module, 'register', None)
        if hook is None:
            continue
        hook(reg)
        reg.families.append(name)
    for name, module in modules:
        schemas = family_schemas(name, module)
        if schemas:
            reg.attach_schemas(schemas, source=name)
    problems = reg.check()
    if problems:
        raise ValueError('inconsistent registry: ' + '; '.join(problems))
    return reg


_default: Optional[Registry] = None
_lock = threading.Lock()


def default_registry() -> Registry:
    global _default
    if _default is None:
        with _lock:
            if _default is None:
                _default = build()
    return _default


def _kwargs_params(names, params) -> tuple:
    """FF-0275: the inputs of a ``**kwargs`` method named by ``attach_schema``, as new
    parameters (not required unless their schema says ``"x-required": true``; a schema
    ``default`` is the default). Their schema is then attached like any other's."""
    out = []
    for name in names:
        schema = params.get(name)
        schema = schema if isinstance(schema, dict) else {}
        out.append(Param(name, required=bool(schema.get('x-required')), default=schema.get('default'),
                         open=True))
    return tuple(out)


__all__ = ['Registry', 'build', 'default_registry', 'family_packages', 'family_schemas', 'json_type',
           'SCHEMA_KEYS', 'has_submodule']


# FF-0294 (owner's yes 2026-11-18): "no window" answers ``not_ready`` (reason
# ``no_window``). Every operation whose function reaches the window host
# (``commands.shell.host``, directly or through a ``__wrapped__`` chain)
# declares ``not_ready`` among the codes it can return.
def _reaches_window_host(fn) -> bool:
    from .shell import host
    seen = set()
    while fn is not None and id(fn) not in seen:
        seen.add(id(fn))
        g = getattr(fn, '__globals__', None) or {}
        if any(v is host or getattr(v, '__module__', None) == host.__name__ for v in g.values()):
            return True
        fn = getattr(fn, '__wrapped__', None)
    return False


def declare_not_ready(reg: Registry) -> list:
    """Add ``not_ready`` to the declared errors of every window-reaching operation
    of ``reg``; the ids changed."""
    import dataclasses
    changed = []
    for op_id, op in list(reg.operations.items()):
        if 'not_ready' in op.errors or not _reaches_window_host(op.fn):
            continue
        reg.operations[op_id] = dataclasses.replace(op, errors=tuple(sorted(set(op.errors) | {'not_ready'})))
        changed.append(op_id)
    return changed


_build_without_not_ready = build


def build(packages: Optional[Iterable[str]] = None) -> Registry:     # noqa: F811
    reg = _build_without_not_ready(packages)
    declare_not_ready(reg)
    return reg


build.__doc__ = _build_without_not_ready.__doc__
build.__wrapped__ = _build_without_not_ready
__all__ += ['declare_not_ready']


# FF-0294 (owner's yes 2026-11-18; decisions 15, 16, 18): operation and parameter
# aliases (foamflow/commands/aliases.py). ``operation(old)`` answers the renamed
# entry; ``check()`` covers the aliases; ``build()`` reads each family's
# ``ALIASES`` / ``PARAM_ALIASES``.
from . import aliases as _aliases   # noqa: E402

_operation_by_id = Registry.operation
_check_without_aliases = Registry.check


def _operation_or_alias(self, op_id: str) -> Operation:
    return _operation_by_id(self, _aliases.resolve(self, op_id))


def _check_with_aliases(self) -> list:
    return _check_without_aliases(self) + _aliases.check(self)


def _alias(self, old: str, new: str) -> None:
    """``old`` keeps naming the operation ``new`` (a renamed operation)."""
    _aliases.add_alias(self, old, new)


def _param_alias(self, op_id: str, old: str, new: str) -> None:
    """In ``op_id``, the parameter ``old`` keeps naming ``new`` (a renamed parameter)."""
    _aliases.add_param_alias(self, op_id, old, new)


def _resolve(self, op_id: str) -> str:
    """The current id of ``op_id`` (itself when it is not an alias)."""
    return _aliases.resolve(self, op_id)


_operation_or_alias.__wrapped__ = _operation_by_id
_check_with_aliases.__wrapped__ = _check_without_aliases
Registry.operation = _operation_or_alias
Registry.check = _check_with_aliases
Registry.alias = _alias
Registry.param_alias = _param_alias
Registry.resolve = _resolve

_build_without_aliases = build


def build(packages: Optional[Iterable[str]] = None) -> Registry:     # noqa: F811
    reg = _build_without_aliases(packages)
    for name in reg.families:
        _aliases.read_family(reg, importlib.import_module(f'foamflow.commands.{name}'))
    problems = _aliases.check(reg)
    if problems:
        raise ValueError('inconsistent registry: ' + '; '.join(problems))
    return reg


build.__doc__ = _build_without_not_ready.__doc__
build.__wrapped__ = _build_without_aliases
