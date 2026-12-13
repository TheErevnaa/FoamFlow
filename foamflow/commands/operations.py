# -*- coding: utf-8 -*-
"""Operation registry entries.

An operation is a named command: id, family, parameters (plain JSON types),
result, error codes, and flags the session enforces:

* ``reads`` / ``writes`` -- what it does to the project;
* ``destructive`` -- it needs ``confirm=True`` (the window asks a question
  first; the question's facts come from the ``plan`` query named in
  ``plan_op``). Without it the session raises ``confirm_required``;
* ``needs_case`` -- the session raises ``no_case`` when no project is open;
* ``refused_while_solver_runs`` -- the session raises ``busy``
  (reason ``solver_running``) while a solver or batch runs;
* ``long_running`` -- the function returns a coroutine or a Results ``Job``;
  the session hands back a job id (``jobs.get`` / ``jobs.cancel``). A task or
  future the window already runs on its own loop (``core_utils.tasks.spawn``)
  is a coroutine here too: the job follows it, and ``jobs.cancel`` cancels it
  (tests/test_app_cmd_core_window_jobs.py);
* ``transaction`` -- ``'command'``: the session runs the function inside one
  store transaction with rollback detection; ``'layer'``: the layer the
  operation adapts runs its own transactions; ``'none'``: a read.

``schema`` is ``'derived'`` when every parameter and the result have a plain
JSON type taken from the code, and ``'open'`` when at least one does not
(``open_reasons`` says which); an open schema is never filled in by guessing.
A module outside the adapters closes an open schema with
``Registry.attach_schema`` (``schema_attached`` is then True).

Parameter kinds (``Param.kind``): ``''`` a plain value; ``'path'`` a file or
folder the operation reads or works in; ``'path_out'`` a file or folder the
operation writes. The local API confines both to its allowed folders. An
operation that declares no kind on any parameter keeps the transport's older
rule (parameter names, ``PATH_PARAM_NAMES``) unless ``paths_declared`` is set.

``changes_mesh``: the operation changes the case's mesh; after it succeeded
(a job: when it is done) the session emits ``mesh.changed`` after
``store.changed`` (``events.py``).

``text_source``: the operation is a text source of the local API's
``/v1/text`` routes; it takes ``from_line`` and ``max_lines`` (integers) and
returns ``TEXT_LINES`` (``{lines, from_line, next_line, first_line,
end_line, truncated}``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field as _dc_field
from typing import Any, Callable, Optional

from .errors import CODES, FieldError, ValidationFailed

JSON_TYPES = ('string', 'number', 'integer', 'boolean', 'object', 'array', 'null', 'any')
OP_ID_RE = re.compile(r'^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$')
TRANSACTIONS = ('command', 'layer', 'none')
PARAM_KINDS = ('', 'path', 'path_out')
PATH_KINDS = ('path', 'path_out')
TEXT_LINES = 'text_lines'           # the result of a text source
_MISSING = object()

# The transport's name rule for operations that declare no parameter kind
# (the same list as foamflow.local_api.allow_roots; a test keeps them equal).
PATH_PARAM_NAMES = frozenset({'path', 'paths', 'src', 'dst', 'scratch', 'file', 'filename', 'directory',
                              'folder', 'dir'})
PATH_PARAM_SUFFIXES = ('_path', '_paths', '_file', '_dir', '_directory', '_folder')


def name_suggests_path(name: str) -> bool:
    name = name.lower()
    return name in PATH_PARAM_NAMES or name.endswith(PATH_PARAM_SUFFIXES)


@dataclass(frozen=True)
class Param:
    name: str
    type: str = 'any'                 # one of JSON_TYPES
    required: bool = True
    default: Any = None               # JSON-able; meaningful when not required
    nullable: bool = False
    choices: tuple = ()
    description: str = ''
    open: bool = False                # the type could not be derived
    kind: str = ''                    # '' | 'path' | 'path_out' (PARAM_KINDS)
    schema: Optional[dict] = _dc_field(default=None, compare=False)   # JSON schema, when stated

    def __post_init__(self):
        if self.kind not in PARAM_KINDS:
            raise ValueError(f'parameter {self.name}: kind {self.kind!r} is not one of {list(PARAM_KINDS)}')

    @property
    def is_path(self) -> bool:
        return self.kind in PATH_KINDS

    def nested_paths(self) -> tuple:
        """``((pointer, kind), ...)``: the places inside this parameter's value that its JSON
        ``schema`` declares as paths (``"x-kind": "path"`` or ``"path_out"`` below the top). A
        pointer is a tuple of property names and ``'*'`` (every item of a list), sorted. Empty for
        a parameter that is itself a path kind (its check covers a string or a list of strings)."""
        if self.is_path or not isinstance(self.schema, dict):
            return ()
        found = []
        _walk_schema_paths(self.schema, (), found)
        return tuple(sorted(found))

    def describe(self) -> dict:
        out = {'name': self.name, 'type': self.type, 'required': self.required,
               'default': self.default, 'nullable': self.nullable, 'choices': list(self.choices),
               'description': self.description, 'open': self.open}
        if self.kind:
            out['kind'] = self.kind
        if self.schema is not None:
            out['schema'] = self.schema
        return out

    def check(self, value) -> Optional[str]:
        """None when ``value`` fits, else the reason."""
        if value is None:
            return None if (self.nullable or self.type in ('any', 'null')) else 'null is not allowed'
        t = self.type
        ok = (t == 'any'
              or (t == 'string' and isinstance(value, str))
              or (t == 'boolean' and isinstance(value, bool))
              or (t == 'integer' and isinstance(value, int) and not isinstance(value, bool))
              or (t == 'number' and isinstance(value, (int, float)) and not isinstance(value, bool))
              or (t == 'object' and isinstance(value, dict))
              or (t == 'array' and isinstance(value, (list, tuple))))
        if not ok and not self._in_process_object(value):
            return f'expected {t}, got {type(value).__name__}'
        if not ok:
            return None
        if self.choices and value not in self.choices:
            return f'{value!r} is not one of {list(self.choices)}'
        # FF-0866: a JSON-schema enum is a choice too (setup.materials.clear_density_entry took entry='../..' and
        # removed {material}/density/../.., outside density/)
        enum = self.schema.get('enum') if isinstance(self.schema, dict) else None
        if isinstance(enum, (list, tuple)) and value not in enum:
            return f'{value!r} is not one of {list(enum)}'
        return None


@dataclass(frozen=True)
class Operation:
    id: str
    family: str
    fn: Callable = _dc_field(compare=False)
    params: tuple = ()                # of Param
    result: str = 'null'              # JSON type of the result, or a record name
    result_open: bool = False
    errors: tuple = ()                # codes it can return (beyond the session's own)
    description: str = ''
    reads: bool = True
    writes: bool = False
    destructive: bool = False
    needs_case: bool = True
    refused_while_solver_runs: bool = False
    long_running: bool = False
    transaction: str = 'none'
    plan_op: str = ''                 # the query that states what a destructive op will do
    var_kwargs: bool = False          # accepts parameters beyond ``params``
    source: str = ''                  # what it adapts (module.Class.method, contract id)
    open_reasons: tuple = ()
    text_source: bool = False         # a /v1/text source (from_line, max_lines -> text_lines)
    paths_declared: bool = False      # the path kinds are complete: no name rule in the transport
    result_schema: Optional[dict] = _dc_field(default=None, compare=False)   # JSON schema, when stated
    schema_attached: bool = False     # the schema was attached from outside (Registry.attach_schema)
    schema_source: str = ''           # who attached it (the family sub-package, when found by build())
    changes_mesh: bool = False        # the session emits mesh.changed after it succeeded

    def __post_init__(self):
        if not OP_ID_RE.match(self.id):
            raise ValueError(f'operation id {self.id!r} does not follow the naming rule')
        if not self.id.startswith(self.family + '.') and self.id != self.family:
            raise ValueError(f'{self.id}: the id must start with its family {self.family!r}')
        unknown = set(self.errors) - set(CODES)
        if unknown:
            raise ValueError(f'{self.id}: unknown error codes {sorted(unknown)}')
        if self.transaction not in TRANSACTIONS:
            raise ValueError(f'{self.id}: transaction {self.transaction!r}')
        if self.transaction == 'command' and not self.writes:
            raise ValueError(f'{self.id}: a command transaction is for operations that write')
        names = [p.name for p in self.params]
        if len(set(names)) != len(names):
            raise ValueError(f'{self.id}: duplicate parameter names')
        if self.destructive and 'confirm' in names:
            raise ValueError(f'{self.id}: confirm is added by the registry for a destructive operation')
        if self.text_source:
            if not {'from_line', 'max_lines'} <= set(names):
                raise ValueError(f'{self.id}: a text source takes from_line and max_lines')
            if self.result != TEXT_LINES:
                raise ValueError(f'{self.id}: a text source returns {TEXT_LINES!r}')

    @property
    def is_text_source(self) -> bool:
        """Flagged ``text_source``, or (the older form) a result of ``text_lines``."""
        return self.text_source or self.result == TEXT_LINES

    def path_params(self) -> tuple:
        """``(names, declared)``: the parameters the transport confines to its
        allowed folders, and whether they come from declared kinds (True) or
        from the name rule (False, no kind declared on any parameter)."""
        declared = tuple(p.name for p in self.params if p.is_path)
        if declared or self.paths_declared or self.nested_path_params():
            return declared, True
        return tuple(p.name for p in self.params if name_suggests_path(p.name)), False

    def nested_path_params(self) -> tuple:
        """``((param name, pointer, kind), ...)``: the paths declared inside object and list
        parameters (``Param.nested_paths``), sorted. A nested declaration counts as a declared
        kind for :meth:`path_params` (the name rule is then off, as for a top-level kind)."""
        return tuple(sorted((p.name, pointer, kind) for p in self.params for pointer, kind in p.nested_paths()))

    def nested_path_values(self, params: Optional[dict]) -> list:
        """``[(place, value), ...]``: every non-null value of one call at a place
        :meth:`nested_path_params` declares, in the order of that list then of the items; ``place``
        reads ``functions[1].import_file``. A value that is a list (a leaf declared as a list of
        paths) gives one entry per item. Values of the wrong shape on the way are skipped (the
        operation's own checks refuse them)."""
        params = params or {}
        out = []
        for name, pointer, _kind in self.nested_path_params():
            if name in params:
                _collect_path_values(params[name], pointer, name, out)
        return out

    @property
    def schema(self) -> str:
        return 'open' if self.open_reasons else 'derived'

    def describe(self) -> dict:
        params = [p.describe() for p in self.params]
        if self.destructive:
            params.append(Param('confirm', 'boolean', required=False, default=False,
                                description='must be true; the window asks first').describe())
        return {'id': self.id, 'family': self.family, 'description': self.description,
                'params': params, 'result': self.result, 'result_open': self.result_open,
                'errors': sorted(set(self.errors)), 'reads': self.reads, 'writes': self.writes,
                'destructive': self.destructive, 'needs_case': self.needs_case,
                'refused_while_solver_runs': self.refused_while_solver_runs,
                'long_running': self.long_running, 'transaction': self.transaction,
                'plan_op': self.plan_op, 'var_kwargs': self.var_kwargs, 'source': self.source,
                'schema': self.schema, 'open_reasons': list(self.open_reasons),
                **({'text_source': True} if self.text_source else {}),
                **({'paths_declared': True} if self.paths_declared else {}),
                **({'result_schema': self.result_schema} if self.result_schema is not None else {}),
                **({'schema_attached': True, 'schema_source': self.schema_source}
                   if self.schema_attached else {}),
                **({'changes_mesh': True} if self.changes_mesh else {})}

    def bind(self, params: Optional[dict]) -> dict:
        """Check ``params`` against the schema; returns the keyword arguments
        for ``fn`` (``confirm`` removed). Raises ``ValidationFailed`` listing
        every problem."""
        params = dict(params or {})
        if self.destructive:
            params.pop('confirm', None)
        errors = []
        known = {p.name: p for p in self.params}
        if not self.var_kwargs:
            for name in sorted(set(params) - set(known)):
                errors.append(FieldError(name, 'unknown_field', f'{self.id} has no parameter {name!r}'))
        for p in self.params:
            if p.name not in params:
                if p.required:
                    errors.append(FieldError(p.name, 'missing', f'{self.id} needs the parameter {p.name!r}'))
                continue
            reason = p.check(params[p.name])
            if reason:
                code = 'not_a_choice' if 'is not one of' in reason else 'wrong_type'
                errors.append(FieldError(p.name, code, f'{p.name}: {reason}'))
        if errors:
            raise ValidationFailed(errors=errors, operation=self.id)
        return params


def _in_process_object(self, value) -> bool:
    """FF-0275: a parameter marked ``x-in-process`` (or ``x-also-in-process``, T6-K4) keeps its JSON type and
    accepts a value that is not a JSON value at all (only an in-process caller holds one: a
    live object, a ``uuid.UUID``), so its schema need not be typeless."""
    return (isinstance(self.schema, dict) and bool(self.schema.get('x-in-process') or self.schema.get('x-also-in-process'))
            and not isinstance(value, _JSON_VALUE_TYPES))


_JSON_VALUE_TYPES = (str, bool, int, float, dict, list, tuple)
Param._in_process_object = _in_process_object


def _walk_schema_paths(schema: dict, pointer: tuple, found: list) -> None:
    """Collect ``(pointer, kind)`` for every ``x-kind`` path below the top of ``schema``."""
    kind = schema.get('x-kind')
    if pointer and kind in PATH_KINDS:
        found.append((pointer, kind))
        return
    props = schema.get('properties')
    if isinstance(props, dict):
        for key in sorted(props):
            if isinstance(props[key], dict):
                _walk_schema_paths(props[key], pointer + (str(key),), found)
    items = schema.get('items')
    if isinstance(items, dict):
        _walk_schema_paths(items, pointer + ('*',), found)


def _collect_path_values(value, pointer: tuple, place: str, out: list) -> None:
    if value is None:
        return
    if not pointer:
        if isinstance(value, (list, tuple)):
            out.extend((f'{place}[{i}]', v) for i, v in enumerate(value) if v is not None)
        else:
            out.append((place, value))
        return
    head, rest = pointer[0], pointer[1:]
    if head == '*':
        if isinstance(value, (list, tuple)):
            for i, item in enumerate(value):
                _collect_path_values(item, rest, f'{place}[{i}]', out)
    elif isinstance(value, dict) and head in value:
        _collect_path_values(value[head], rest, f'{place}.{head}', out)


__all__ = ['Param', 'Operation', 'JSON_TYPES', 'OP_ID_RE', 'TRANSACTIONS', 'PARAM_KINDS', 'PATH_KINDS',
           'TEXT_LINES', 'PATH_PARAM_NAMES', 'PATH_PARAM_SUFFIXES', 'name_suggests_path']
