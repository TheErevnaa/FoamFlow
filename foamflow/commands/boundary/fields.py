# -*- coding: utf-8 -*-
"""``boundary.fields.get`` / ``boundary.fields.set``: the values of a boundary
type's dialog, one get/set pair driven by the boundary's type.

Every type dialog (view/setup/boundary_conditions/*_dialog.py) does the same
three things on OK: refuse what its own checks refuse, write a set of leaves
of the boundary's document (some only when another value says so, some
created when an older project lacks them, some mirrored on the coupled
partner), and sometimes a block whole (a table, a replaced element). The
mechanism holds that once:

* a ``Table`` per boundary type (``key`` = the type's value) or per shared
  group a dialog embeds (``group``: ``patch_interaction``, ``adsorption``,
  ``coded_velocity``, ...), naming its ``Field`` s;
* a ``Field``: name, leaf path relative to the boundary, kind (``number``,
  ``text``, ``bool``, ``choice``, ``boundary``), the dialog's English label
  (the store's note: a refused value names the field as the dialog did),
  ``when`` (the field applies when the other values say so), ``optional``
  (the leaf may be missing: written when present, created only when the value
  is not this default), ``partner`` (written on the coupled partner too),
  ``leaf=False`` (read from its path, written by the table's own steps);
* the table's ``check`` (the dialog's own refusals, before any write),
  ``offered`` (the "applies when" model check of ``applies.require``),
  ``before`` / ``write`` / ``after`` (the steps that are not one leaf each:
  the coupling, a block written whole).

A dialog's save is a thin call: ``refusal(...)`` to show its own message,
then ``plan(db, bcid, values, labels)['steps']`` applied in its transaction
(``_bsteps.apply_to_db``) or queued on its batch writer. The command does the
same in one command transaction with plain values; values left out keep
their stored value.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field as _field
from typing import Any, Callable, Optional

from . import _bsteps

NS = 'https://foamflow.org'
KINDS = ('number', 'text', 'bool', 'choice', 'boundary', 'map', 'table', 'vector', 'vector_map')
# the modules holding tables (each defines TABLES, a list of Table)
TABLE_MODULES = ('patch_interaction', 'adsorption', 'coded_velocity', 'coupled', 'wave', 'fan', 'mapped',
                 'outlets', 'temperature', 'free_stream', 'pressure_outlet', 'velocity_inlet', 'inlet_groups')
TABLE_MODULES += ('thermo_coupled_wall', 'wall_heat_transfer', 'wall')  # S2-1 (sub-stream S2b)
TABLE_MODULES += ('inlet_types', 'viscoelastic_stress')


@dataclass(frozen=True)
class Field:
    name: str
    path: str = ''
    kind: str = 'text'
    label: str = ''
    choices: tuple = ()
    when: Optional[Callable] = None          # when(values, env) -> bool
    when_text: str = ''
    optional: Optional[str] = None           # default of a leaf that may be missing
    partner: bool = False                    # mirrored on the coupled partner
    default: Any = None                      # read when the leaf is missing
    description: str = ''
    leaf: bool = True                        # False: read here, written by the table's before/write
    read_only: bool = False                  # shown by get; a set naming it is refused (read_only)


@dataclass(frozen=True)
class Table:
    key: str
    types: tuple
    what: str
    fields: tuple
    group: Optional[str] = None
    offered: Optional[Callable] = None       # offered(db, ctx) -> None | reason
    check: Optional[Callable] = None         # check(values, env) -> (field, code, message) | None
    read: Optional[Callable] = None          # read(db, ctx) -> values (instead of the leaves)
    choices: Optional[Callable] = None       # choices(db, ctx) -> {field: [values]} (choices of the case)
    before: Optional[Callable] = None        # before(db, ctx, values, env) -> steps
    write: Optional[Callable] = None         # write(db, ctx, values, labels, env) -> steps (instead of the leaves)
    after: Optional[Callable] = None         # after(db, ctx, values, env) -> steps
    notes: tuple = _field(default=())        # keys a plan reports besides its steps

    def field(self, name) -> Optional[Field]:
        for f in self.fields:
            if f.name == name:
                return f
        return None


_REGISTRY: dict = {}


def _tables() -> dict:
    if not _REGISTRY:
        for name in TABLE_MODULES:
            for t in importlib.import_module(f'{__package__}.{name}').TABLES:
                for bctype in t.types:
                    key = (t.group, bctype)
                    if key in _REGISTRY:
                        raise RuntimeError(f'two tables for {key}')
                    _REGISTRY[key] = t
    return _REGISTRY


def groups() -> list:
    return sorted({g for g, _t in _tables() if g is not None})


def types_of(group=None) -> list:
    return sorted(t for g, t in _tables() if g == group)


def table_for(bctype, group=None) -> Optional[Table]:
    return _tables().get((group, getattr(bctype, 'value', bctype)))


def env_of(db, ctx) -> dict:
    return {'db': db, 'ctx': ctx}


# ----------------------------------------------------------------- reading
def _leaf(db, xpath, f: Field):
    if not db.exists(xpath + f.path):
        return f.default if f.default is not None else (False if f.kind == 'bool' else (f.optional or ''))
    if f.kind == 'bool':
        return db.getBool(xpath + f.path)
    if f.kind == 'boundary':                 # '0': none chosen
        value = db.getValue(xpath + f.path)
        return None if value in (None, '', '0') else int(value)
    return db.getValue(xpath + f.path)


def read(db, ctx, table: Table) -> dict:
    if table.read is not None:
        return table.read(db, ctx)
    return {f.name: _leaf(db, ctx['xpath'], f) for f in table.fields if f.path}


def applies(table: Table, values: dict, env: dict) -> dict:
    return {f.name: bool(f.when is None or f.when(values, env)) for f in table.fields}


# ----------------------------------------------------------------- the rules
def refusal(table: Table, values: dict, env: dict) -> Optional[tuple]:
    """The dialog's own first refusal ``(field, code, message)``, else None."""
    return table.check(values, env) if table.check is not None else None


def _text(f: Field, value) -> str:
    if f.kind == 'bool':
        return 'true' if value else 'false'
    return '' if value is None else str(value)


def leaf_steps(xpath: str, table: Table, values: dict, labels: dict, env: dict, db) -> list:
    """The leaves of ``table`` that apply, written under ``xpath``."""
    steps = []
    for f in table.fields:
        if (not f.path or not f.leaf or f.name not in values
                or (f.when is not None and not f.when(values, env))):
            continue
        text = _text(f, values[f.name])
        note = labels.get(f.name, f.label or None)
        where = xpath + f.path
        if f.optional is not None and not db.exists(where):
            if text != f.optional:
                parent, leaf = where.rsplit('/', 1)
                steps.append(_bsteps.add(parent, f'<{leaf} xmlns="{NS}">{text}</{leaf}>', f.name))
            continue
        steps.append(_bsteps.setNoted(where, text, f.name, note))
    return steps


def plan(db, bcid, values: dict, labels: Optional[dict] = None, group=None) -> dict:
    """``{'steps', **notes}``: the ordered store steps of saving ``values`` on
    boundary ``bcid`` (its type's table, or ``group``'s); ``labels``: the
    dialog's translated labels by field name."""
    from . import applies as _applies
    ctx = _applies.context(db, bcid)
    table = table_for(ctx['type'], group)
    env = env_of(db, ctx)
    labels = labels or {}
    notes: dict = {}
    env['notes'] = notes
    steps = list(table.before(db, ctx, values, env)) if table.before else []
    if table.write is not None:
        steps += table.write(db, ctx, values, labels, env)
    else:
        steps += leaf_steps(ctx['xpath'], table, values, labels, env, db)
        partner = env.get('partner_xpath')
        if partner:
            mirror = Table(table.key, table.types, table.what, tuple(f for f in table.fields if f.partner))
            steps += leaf_steps(partner, mirror, values, labels, env, db)
    if table.after is not None:
        steps += table.after(db, ctx, values, env)
    return {'steps': steps, **notes}


# ----------------------------------------------------------------- operations
def _resolve(db, bcid, group):
    from ..errors import NotApplicable
    from . import applies as _applies
    ctx = _applies.context(db, bcid)
    table = table_for(ctx['type'], group)
    what = f'the {group} group' if group else 'the type dialog values'
    if table is None:
        raise NotApplicable(f'{what} does not apply to boundary {ctx["bcid"]} ({ctx["name"]}): its type is '
                            f'{ctx["type"]}', field='bcid', reason='type', bcid=ctx['bcid'],
                            physical_type=ctx['type'], applies_to=types_of(group))
    if table.offered is not None:
        reason = table.offered(db, ctx)
        if reason:
            raise NotApplicable(reason, field='bcid', reason='model', bcid=ctx['bcid'])
    return ctx, table


def _choices(db, ctx, table) -> dict:
    out = {f.name: list(f.choices) for f in table.fields if f.choices}
    if table.choices is not None:
        out.update(table.choices(db, ctx))
    return out


def describe(table: Table, choices: dict) -> list:
    return [{'name': f.name, 'kind': f.kind, 'label': f.label, 'path': f.path,
             **({'choices': choices[f.name]} if f.name in choices else {}),
             **({'applies_when': f.when_text} if f.when_text else {}),
             **({'optional_default': f.optional} if f.optional is not None else {}),
             **({'mirrored_on_partner': True} if f.partner else {}),
             **({'written': 'by the table (not one leaf)'} if not f.leaf and not f.read_only else {}),
             **({'read_only': True} if f.read_only else {}),
             **({'description': f.description} if f.description else {})} for f in table.fields]


def op_get(bcid, group=None) -> dict:
    from ..transaction import require_case
    db = require_case()
    ctx, table = _resolve(db, bcid, group)
    values = read(db, ctx, table)
    return {'bcid': int(ctx['bcid']), 'type': ctx['type'], 'group': group, 'what': table.what,
            'values': values, 'applies': applies(table, values, env_of(db, ctx)),
            'fields': describe(table, _choices(db, ctx, table))}


def _coerce(f: Field, value, choices, errors, stored=None):
    from ..errors import FieldError
    key = f'values.{f.name}'
    if f.kind == 'bool':
        if not isinstance(value, bool):
            errors.append(FieldError(key, 'wrong_type', f'{f.name} is true or false'))
        return value
    if f.kind == 'map':
        if not isinstance(value, dict):
            errors.append(FieldError(key, 'wrong_type', f'{f.name} is {{key: number or its text}}'))
            return None
        out = {}
        for k, v in value.items():
            if f.name in choices and str(k) not in choices[f.name]:
                errors.append(FieldError(f'{key}.{k}', 'not_a_choice', f'{k!r} is not one of {choices[f.name]}',
                                         choices=choices[f.name]))
            elif isinstance(v, bool) or not isinstance(v, (int, float, str)):
                errors.append(FieldError(f'{key}.{k}', 'wrong_type', f'{f.name}.{k} is a number or its text'))
            else:
                out[str(k)] = v if isinstance(v, str) else str(v)
        return out
    if f.kind == 'vector_map':
        if not isinstance(value, dict):
            errors.append(FieldError(key, 'wrong_type', f'{f.name} is {{key: [x, y, z]}}'))
            return None
        out = {}
        for k, v in value.items():
            if (not isinstance(v, (list, tuple)) or len(v) != 3
                    or any(isinstance(c, bool) or not isinstance(c, (int, float, str)) for c in v)):
                errors.append(FieldError(f'{key}.{k}', 'wrong_type', f'{f.name}.{k} is [x, y, z]'))
            else:
                out[str(k)] = [c if isinstance(c, str) else str(c) for c in v]
        return out
    if f.kind in ('table', 'vector'):
        if value is None and f.kind == 'table':
            return None
        if not isinstance(value, (list, tuple)) or (f.kind == 'table' and not all(
                isinstance(r, (list, tuple)) for r in value)):
            errors.append(FieldError(key, 'wrong_type', f'{f.name} is a list of rows' if f.kind == 'table'
                                     else f'{f.name} is [x, y, z]'))
            return None

        def cell(v):
            if isinstance(v, bool):
                return v
            try:
                return float(v)
            except (TypeError, ValueError):
                return v
        return [[cell(v) for v in r] for r in value] if f.kind == 'table' else [cell(v) for v in value]
    if f.kind == 'boundary':
        if value is None:
            return None
        if isinstance(value, bool) or not (isinstance(value, int) or (isinstance(value, str) and value.isdigit())):
            errors.append(FieldError(key, 'wrong_type', f'{f.name} is a boundary id'))
            return None
        if f.name in choices and int(value) not in choices[f.name] and int(value) != stored:
            errors.append(FieldError(key, 'not_a_choice', f'no boundary {value} to choose here',
                                     choices=choices[f.name]))
        return int(value)
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        errors.append(FieldError(key, 'wrong_type', f'{f.name} is a number or its text'
                                 if f.kind == 'number' else f'{f.name} is a text'))
        return None
    text = value if isinstance(value, str) else str(value)
    if f.name in choices and text not in choices[f.name] and text != stored:
        # API_CONVENTIONS 4.2 / 4.4: a choice that exists but is not offered in this case is
        # not_applicable; a stored value sent back unchanged is kept; anything else not_a_choice
        code = 'not_applicable' if text in f.choices else 'not_a_choice'
        errors.append(FieldError(key, code, getattr(choices[f.name], 'why', lambda _t: '')(text)  # FF-0777: the reason
                                 or f'{text!r} is not one of {choices[f.name]}', choices=list(choices[f.name])))
    return text


def _number_refusal(f: Field, text, stored):
    """API_CONVENTIONS 3: a number field's text that parses is finite (nan / inf refused), and a
    ``$name`` names a batch parameter of the case; ``(code, message, extra)`` or None. Empty text,
    the stored value and a text that is no number at all are the table's / the store's to judge."""
    import math
    text = '' if text is None else str(text)
    if not text.strip() or text == stored:
        return None
    t = text.strip()
    if t.startswith('$'):
        # FF-0285: the family's one resolver (_params: the run's parameters, then the store's
        # batch parameters), the same the tables' number checks use
        from ._params import parameter_value
        if parameter_value(t[1:]) is not None:
            return None
        return 'not_a_choice', f'{f.name}: no batch parameter {t[1:]!r}', {'reason': 'reference'}
    try:
        if math.isfinite(float(t)):
            return None
    except ValueError:
        return None     # not a number at all: the table's check or the store refuses it, with its own text
    return 'not_a_number', f'{f.name}: {text!r} is not a finite number', {}


def op_set(bcid, values: dict, group=None) -> dict:
    from ..errors import FieldError, ValidationFailed
    from ..transaction import require_case
    db = require_case()
    ctx, table = _resolve(db, bcid, group)
    env = env_of(db, ctx)
    choices = _choices(db, ctx, table)
    errors = []
    stored = read(db, ctx, table)
    merged = dict(stored)
    given = {}
    for name, value in (values or {}).items():
        f = table.field(name)
        if f is None:
            errors.append(FieldError(f'values.{name}', 'unknown_field', f'{table.what} has no value {name!r}',
                                     fields=[x.name for x in table.fields]))
            continue
        if f.read_only:
            errors.append(FieldError(f'values.{name}', 'read_only', f'{name} is shown, not set'))
            continue
        got = _coerce(f, value, choices, errors, stored.get(name))
        given[name] = got
        merged[name] = ({**(merged.get(name) or {}), **got} if f.kind in ('map', 'vector_map') and got is not None
                        else got)
    if errors:
        raise ValidationFailed(errors=errors)
    on = applies(table, merged, env)
    # API_CONVENTIONS 4.3: a value for a field that does not apply is refused per field, unless it is
    # what get answers for that field (the get answer can be sent back unchanged)
    off = [n for n in (values or {}) if not on[n] and given.get(n) != stored.get(n)]
    if off:
        raise ValidationFailed(errors=[FieldError(f'values.{n}', 'not_applicable',
                                                  f'{n} applies only when {table.field(n).when_text}')
                                       for n in off])
    refused = _given_refusal(table, merged, stored, set(given), env)
    if refused:
        extra = refused[3] if len(refused) > 3 else {}
        code = refused[1]
        # API_CONVENTIONS 3: a $name that names no batch parameter is not_a_choice (reason
        # reference); the table's message (the dialog's box) is kept
        f0 = table.field(refused[0])
        text0 = merged.get(refused[0])
        if (code == 'not_a_number' and f0 is not None and f0.kind == 'number' and isinstance(text0, str)
                and text0.strip().startswith('$')):
            bad = _number_refusal(f0, text0, stored.get(refused[0]))
            if bad and bad[0] == 'not_a_choice':
                code, extra = 'not_a_choice', {**extra, **bad[2]}
        raise ValidationFailed(errors=[FieldError(f'values.{refused[0]}', code, refused[2], **extra)])
    numbers = []
    for name in (values or {}):
        f = table.field(name)
        if f.kind == 'number' and on[name]:
            bad = _number_refusal(f, merged.get(name), stored.get(name))
            if bad:
                numbers.append(FieldError(f'values.{name}', bad[0], bad[1], **bad[2]))
    if numbers:
        raise ValidationFailed(errors=numbers)
    p = plan(db, ctx['bcid'], merged, group=group)
    _bsteps.apply_in_command(db, p['steps'])
    out = {k: p[k] for k in table.notes if k in p}
    return {'bcid': int(ctx['bcid']), 'type': ctx['type'], 'group': group, 'values': read(db, ctx, table), **out}


def operations() -> list:
    from ..operations import Operation, Param
    from .applies import BCID_DESCRIPTION
    group = Param('group', 'string', required=False, default=None, nullable=True, choices=tuple(groups()),
                  description="null: the boundary type's own dialog values; else a group the dialog embeds")
    errors = ('not_found', 'not_applicable', 'validation_failed', 'no_case')
    field_schema = {'type': 'object', 'properties': {
        'name': {'type': 'string'}, 'kind': {'type': 'string', 'enum': list(KINDS)}, 'label': {'type': 'string'},
        'written': {'type': 'string'},
        'path': {'type': 'string'}, 'choices': {'type': 'array'}, 'applies_when': {'type': 'string'},
        'optional_default': {'type': 'string'}, 'mirrored_on_partner': {'type': 'boolean'},
        'read_only': {'type': 'boolean'},
        'description': {'type': 'string'}}}
    head = {'bcid': {'type': 'integer'}, 'type': {'type': 'string'}, 'group': {'type': ['string', 'null']},
            'values': {'type': 'object'}}
    return [
        Operation('boundary.fields.get', 'boundary', op_get,
                  (Param('bcid', 'integer', description=BCID_DESCRIPTION), group),
                  result='object', errors=errors, reads=True,
                  result_schema={'type': 'object', 'properties': {
                      **head, 'what': {'type': 'string'}, 'applies': {'type': 'object'},
                      'fields': {'type': 'array', 'items': field_schema}}},
                  description="a boundary's dialog values for its type (or one group the dialog embeds): the "
                              'values, which apply now, and each field (kind, choices, when it applies)',
                  source=__name__),
        Operation('boundary.fields.set', 'boundary', op_set,
                  (Param('bcid', 'integer', description=BCID_DESCRIPTION),
                   Param('values', 'object', description='{field name: value} as boundary.fields.get names them; '
                                                         'fields left out keep their stored value',
                         schema={'type': 'object', 'description': '{field name: value}; a number field takes a JSON number or its text, a $name batch parameter where the window accepts one'}),
                   group),
                  result='object', errors=errors + ('persistence_failed', 'busy'), reads=True, writes=True,
                  transaction='command', refused_while_solver_runs=True,
                  result_schema={'type': 'object', 'properties': {
                      **head, 'partner_type_changed': {'type': 'boolean'}}},
                  description="write a boundary's dialog values (its type's, or one group's) in one "
                              'transaction, with the dialog\'s own checks', source=__name__),
    ]


__all__ = ['Field', 'Table', 'KINDS', 'TABLE_MODULES', 'groups', 'types_of', 'table_for', 'env_of', 'read',
           'applies', 'refusal', 'leaf_steps', 'plan', 'describe', 'op_get', 'op_set', 'operations']


def _given_refusal(table: Table, merged: dict, stored: dict, given: set, env: dict) -> Optional[tuple]:
    """FF-0284: the table's check of the values a set gives. A refusal that
    names a field the set does not give, and that the stored values alone
    already raise (an old stored value), is not the set's; a value the
    boundary lacks (nothing stored, or ``missing``) still refuses. The check runs
    again with that field's old value replaced by a stand-in the check passes
    (left out, then '0', then '1'), so a given value behind it is still
    checked; when no stand-in passes, the refusal stands (as before: nothing
    given is left unchecked). A refusal the given values cause in another
    field (a cross-field rule) stands."""
    standins: dict = {}
    while True:
        refused = refusal(table, _with(merged, standins), env)
        if not refused or refused[0] in given:
            return refused
        name = refused[0]
        tried = standins.get(name, ())
        if not tried and (refused[1] == 'missing' or stored.get(name) in (None, '')):
            return refused                         # nothing stored: a value the boundary still lacks
        if not tried:
            try:
                before = refusal(table, _with(stored, standins), env)
            except Exception:                      # noqa: BLE001 - the stored values cannot be judged alone
                return refused
            if not before or before[0] != name:
                return refused
        nxt = [c for c in _STANDINS if c not in [t[0] for t in tried]]
        if not nxt:
            return refused
        standins[name] = tried + ((nxt[0],),)


_STANDINS = (None, '0', '1')


def _with(values: dict, standins: dict) -> dict:
    out = dict(values)
    for name, tried in standins.items():
        if tried[-1][0] is None:
            out.pop(name, None)
        else:
            out[name] = tried[-1][0]
    return out


# ------------------------------------------------------- BND2 Q2 (owner, 2026-11-19; module tail)
# boundary.fields.set takes an optional ``groups`` ({group: values}): the type's
# own values and the values of the groups its dialog embeds are set in the one
# command transaction, all or nothing, as boundary.wall.set sets the wall
# dialog's parts. Every part is checked (in the dialog's order: the type's
# values, then the groups as given); a refused part refuses the whole call with
# every part's refusals (fields ``groups.<group>.<field>``), and the command
# transaction rolls back what earlier parts wrote, so half-written conditions
# (a velocity set, its pressure treatment not) never reach the case.
_op_set_one_part = op_set
_GROUP_NAMES = groups


def _rekeyed(err, prefix: str) -> list:
    from ..errors import FieldError
    out = []
    for e in getattr(err, 'errors', None) or []:
        name = str(e.get('field') or '')
        name = name[len('values.'):] if name.startswith('values.') else name
        extra = {k: v for k, v in e.items() if k not in ('field', 'code', 'message')}
        out.append(FieldError(prefix + name if name else prefix.rstrip('.'), e.get('code', ''), e.get('message', ''),
                              **extra))
    return out


def op_set_with_groups(bcid, values: dict, group=None, groups=None) -> dict:    # noqa: A002 - the parameters' names
    from ..errors import CommandError, FieldError, ValidationFailed
    if groups is None:
        return _op_set_one_part(bcid, values, group)
    if not isinstance(groups, dict) or not all(isinstance(v, dict) for v in groups.values()):
        raise ValidationFailed(errors=[FieldError('groups', 'wrong_type',
                                                  'groups is {group name: {field name: value}}')])
    known = _GROUP_NAMES()
    errors = [FieldError(f'groups.{g}', 'not_a_choice', f'{g!r} is not a group a boundary dialog embeds',
                         choices=list(known)) for g in groups if g not in known]
    errors += [FieldError(f'groups.{g}', 'cross_field', f'groups.{g} is refused: the group is also the call\'s group; '
                                                        f'accepted with its values given once (in values or in groups)',
                          rule='group_given_once', fields=['group', f'groups.{g}'])
               for g in groups if g == group]
    if errors:
        raise ValidationFailed(errors=errors)
    parts = ([(group, values, 'values.')] if (values or not groups) else []) + \
        [(g, v, f'groups.{g}.') for g, v in groups.items()]
    head, done = None, {}
    for g, vals, prefix in parts:
        try:
            got = _op_set_one_part(bcid, vals or {}, g)
        except ValidationFailed as err:
            errors += err.errors if prefix == 'values.' else _rekeyed(err, prefix)
            continue
        except CommandError as err:
            if err.code in ('not_found', 'no_case', 'busy'):
                raise
            errors.append(FieldError(prefix.rstrip('.') if prefix != 'values.' else 'values', err.code,
                                     str(getattr(err, 'message', '') or err)))
            continue
        if prefix == 'values.':
            head = got
        else:
            done[g] = {k: v for k, v in got.items() if k not in ('bcid', 'type', 'group')}
    if errors:
        raise ValidationFailed(errors=errors)              # the command transaction rolls every part back
    if head is None:
        from ..transaction import require_case
        from . import applies as _applies
        ctx = _applies.context(require_case(), bcid)
        head = {'bcid': int(ctx['bcid']), 'type': ctx['type'], 'group': group, 'values': {}}
    return {**head, 'groups': done}


op_set_with_groups.__wrapped__ = _op_set_one_part
op_set = op_set_with_groups

_operations_without_groups = operations


def operations() -> list:                                      # noqa: F811 - wraps the operations above
    import dataclasses
    from ..operations import Param
    out = []
    for op in _operations_without_groups():
        if op.id == 'boundary.fields.set':
            schema = dict(op.result_schema or {})
            schema['properties'] = {**schema.get('properties', {}), 'groups': {'type': 'object'}}
            op = dataclasses.replace(
                op, fn=op_set,
                params=tuple(op.params) + (Param(
                    'groups', 'object', required=False, default=None, nullable=True,
                    schema={'type': 'object', 'propertyNames': {'enum': list(_GROUP_NAMES())},
                            'additionalProperties': {'type': 'object'}},
                    description='{group: {field name: value}}: the groups the dialog embeds, set with the values '
                                'in the one transaction, all or nothing (values may then be {})'),),
                result_schema=schema,
                description=op.description + '; with groups, the type\'s values and every group given are set '
                                             'together, all or nothing ({..., groups: {group: result}})')
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_groups


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# The inputs a boundary dialog embeds are groups of boundary.fields.set too, so a
# dialog's OK is ONE writing operation (VF2: one operation per OK): turbulence,
# species, volume_fractions and scalars. Each is set by the operation an API client
# calls for it alone (boundary.turbulence.set, inputs.species.set,
# inputs.volume_fractions.set, inputs.scalars.set), with that operation's own checks,
# inside this call's transaction; a refusal is keyed groups.<group>.<field> and rolls
# the whole call back. species is {mixture material id: {'values': {specie id: ratio},
# 'enabled': bool}} (enabled only for a secondary-phase mixture, as the dialog offers
# it). A group the type's own check reads (coded_velocity: the coded profile needs its
# name and code) is set before the type's values; the other groups follow in the order
# given, which is the dialog's order (volume fractions before the per-phase flow rates
# that read them).
BEFORE_VALUES = ('coded_velocity',)


def _boundary_target(bcid) -> dict:
    return {'kind': 'boundary', 'bcid': int(bcid)}


def _set_turbulence(bcid, values: dict) -> dict:
    from . import turbulence
    return turbulence.set_(bcid, values)


def _set_scalars(bcid, values: dict) -> dict:
    from ..inputs import scalars
    return scalars.set_(_boundary_target(bcid), values)


def _set_volume_fractions(bcid, values: dict) -> dict:
    from ..inputs import volume_fractions
    return volume_fractions.set_(_boundary_target(bcid), values)


def _set_species(bcid, values: dict) -> dict:
    """{mixture: {'values': {...}, 'enabled': bool}}, each through inputs.species.set;
    the refusals are keyed <mixture>.<field> (values.<specie>, enabled, mixture)."""
    from ..errors import CommandError, FieldError, ValidationFailed
    from ..inputs import species
    errors, out = [], {}
    for mid, part in values.items():
        if not isinstance(part, dict) or set(part) - {'values', 'enabled'}:
            errors.append(FieldError(f'{mid}', 'wrong_type', "a mixture's part is {'values': {specie id: ratio}, "
                                                             "'enabled': bool}"))
            continue
        try:
            got = species.set_(_boundary_target(bcid), part.get('values'), mixture=mid, enabled=part.get('enabled'))
        except ValidationFailed as err:
            errors += [FieldError(f'{mid}.{e.get("field") or "values"}', e.get('code', ''), e.get('message', ''),
                                  **{k: v for k, v in e.items() if k not in ('field', 'code', 'message')})
                       for e in err.errors]
            continue
        except CommandError as err:
            if err.code in ('no_case', 'busy'):
                raise
            text = str(getattr(err, 'message', '') or err)
            if err.code == 'not_found':
                from foamflow.coredb.region_db import RegionDB
                from . import applies as _applies
                from ..transaction import require_case
                region = _applies.context(require_case(), bcid)['region']
                mixtures = [str(RegionDB.getMaterial(region))] + [str(m) for m in RegionDB.getSecondaryMaterials(region)]
                errors.append(FieldError(f'{mid}', 'not_a_choice', f'{text}; accepted for a material of the '
                                         f'region of this boundary that is a mixture', choices=mixtures))
            else:
                errors.append(FieldError(f'{mid}', err.code, text))
            continue
        out[str(mid)] = {k: v for k, v in got.items() if k not in ('target', 'mixture')}
    if errors:
        raise ValidationFailed(errors=errors)
    return {'mixtures': out}


DELEGATED_GROUPS = {'turbulence': _set_turbulence, 'species': _set_species,
                    'volume_fractions': _set_volume_fractions, 'scalars': _set_scalars}
_TABLE_GROUP_NAMES = groups


def _all_group_names() -> list:
    return sorted(set(_TABLE_GROUP_NAMES()) | set(DELEGATED_GROUPS))


_GROUP_NAMES = _all_group_names
_op_set_table_groups = op_set_with_groups


def op_set_with_input_groups(bcid, values: dict, group=None, groups=None) -> dict:  # noqa: A002 - the parameters
    from ..errors import CommandError, FieldError, ValidationFailed
    if groups is None:
        return _op_set_one_part(bcid, values, group)
    if not isinstance(groups, dict) or not all(isinstance(v, dict) for v in groups.values()):
        raise ValidationFailed(errors=[FieldError('groups', 'wrong_type',
                                                  'groups is {group name: {field name: value}}')])
    known = _GROUP_NAMES()
    errors = [FieldError(f'groups.{g}', 'not_a_choice', f'{g!r} is not a group a boundary dialog embeds',
                         choices=list(known)) for g in groups if g not in known]
    errors += [FieldError(f'groups.{g}', 'cross_field', f'groups.{g} is refused: the group is also the call\'s group; '
                                                        f'accepted with its values given once (in values or in groups)',
                          rule='group_given_once', fields=['group', f'groups.{g}'])
               for g in groups if g == group]
    if errors:
        raise ValidationFailed(errors=errors)
    first = [(g, v, f'groups.{g}.') for g, v in groups.items() if g in BEFORE_VALUES]
    rest = [(g, v, f'groups.{g}.') for g, v in groups.items() if g not in BEFORE_VALUES]
    parts = first + ([(group, values, 'values.')] if (values or not groups) else []) + rest
    head, done = None, {}
    for g, vals, prefix in parts:
        try:
            if prefix != 'values.' and g in DELEGATED_GROUPS:
                got = DELEGATED_GROUPS[g](bcid, vals or {})
            else:
                got = _op_set_one_part(bcid, vals or {}, g)
        except ValidationFailed as err:
            errors += err.errors if prefix == 'values.' else _rekeyed(err, prefix)
            continue
        except CommandError as err:
            if err.code in ('not_found', 'no_case', 'busy'):
                raise
            errors.append(FieldError(prefix.rstrip('.') if prefix != 'values.' else 'values', err.code,
                                     str(getattr(err, 'message', '') or err)))
            continue
        if prefix == 'values.':
            head = got
        else:
            done[g] = {k: v for k, v in got.items() if k not in ('bcid', 'type', 'group', 'target')}
    if errors:
        raise ValidationFailed(errors=errors)              # the command transaction rolls every part back
    if head is None:
        from ..transaction import require_case
        from . import applies as _applies
        ctx = _applies.context(require_case(), bcid)
        head = {'bcid': int(ctx['bcid']), 'type': ctx['type'], 'group': group, 'values': {}}
    return {**head, 'groups': done}


op_set_with_input_groups.__wrapped__ = _op_set_table_groups
op_set = op_set_with_input_groups


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# Group flow_rate_functions: the flow-rate inlet values hosted as a function, {rate, rpm, radial},
# each {type, params, table, children} or null (null removes it: the plain value holds), set by
# boundary.flow_rate_functions.set inside this call's transaction. It follows the type's values,
# so the swirl profile the rpm and radial need is in place when the same call sets it.
FLOW_RATE_FUNCTION_FIELDS = ('rate', 'rpm', 'radial')


def _set_flow_rate_functions(bcid, values: dict) -> dict:
    from ..errors import FieldError, ValidationFailed
    from . import inlet_functions
    unknown = sorted(set(values) - set(FLOW_RATE_FUNCTION_FIELDS))
    if unknown:
        raise ValidationFailed(errors=[FieldError(k, 'not_a_choice', f'{k!r} is refused: not a value the flow-rate '
                                                  f'inlet hosts as a function; accepted: rate, rpm, radial',
                                                  choices=list(FLOW_RATE_FUNCTION_FIELDS)) for k in unknown])
    return inlet_functions.set_(bcid, **{k: values.get(k) for k in FLOW_RATE_FUNCTION_FIELDS})


DELEGATED_GROUPS['flow_rate_functions'] = _set_flow_rate_functions

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# A number-conversion refusal reads one way in the window and in the API: the field, why, what to
# enter (numbers.reword). The groups' own rules (inputs.*, older texts) answer in other wordings;
# the one operation passes every refused field's message through the one helper.
_op_set_python_texts = op_set


def op_set(bcid, values: dict, group=None, groups=None) -> dict:      # noqa: F811
    from ..errors import CommandError
    from .numbers import reword_errors
    try:
        return _op_set_python_texts(bcid, values, group, groups)
    except CommandError as e:
        raise reword_errors(e)


op_set.__wrapped__ = _op_set_python_texts

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: a value OpenFOAM 13 runs with but whose physics breaks is accepted with a
# warning naming the consequence (v13_values.WARNERS by table key); the warnings ride on the
# result (``warnings``: [{field, code: 'v13_runs', message}], left out when there are none), so
# the window shows the API's own words after the save.
_op_set_without_warnings = op_set


def op_set(bcid, values: dict, group=None, groups=None) -> dict:      # noqa: F811
    out = _op_set_without_warnings(bcid, values, group, groups)
    from . import v13_values as _v13
    table = table_for(out.get('type'), out.get('group')) if isinstance(out, dict) else None
    warnings = _v13.warnings_of(table.key if table is not None else None, (out or {}).get('values') or {})
    return {**out, 'warnings': warnings} if warnings else out


op_set.__wrapped__ = _op_set_without_warnings
_operations_without_warnings = operations


def operations() -> list:                                      # noqa: F811 - wraps the operations above
    import dataclasses
    out = []
    for op in _operations_without_warnings():
        if op.id == 'boundary.fields.set':
            schema = dict(op.result_schema or {})
            schema['properties'] = {**schema.get('properties', {}), 'warnings': {
                'type': 'array', 'items': {'type': 'object', 'properties': {
                    'field': {'type': 'string'}, 'code': {'type': 'string', 'enum': ['v13_runs']},
                    'message': {'type': 'string'}}},
                'description': 'values OpenFOAM 13 runs with but whose physics breaks (accepted); '
                              'left out when there are none'}}
            op = dataclasses.replace(op, result_schema=schema)
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_warnings


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# Group phase_temperature: a pressure outlet's per-phase outlet temperature treatment, {phase
# material id: '' | 'inletOutlet' | 'zeroGradient'}, set by inputs.phase_temperature.set inside this
# call's transaction (the pressure outlet dialog's embedded widget, multiphaseEuler with energy).
def _set_phase_temperature(bcid, values: dict) -> dict:
    from ..inputs import phase_temperature
    return phase_temperature.set_(_boundary_target(bcid), values)


DELEGATED_GROUPS['phase_temperature'] = _set_phase_temperature


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The flow-rate inlet's functions given in this call (groups.flow_rate_functions) stand for the swirl
# numbers they host while the type's values are checked and written (inlet_types.CALL_FUNCTIONS).
_op_set_without_call_functions = op_set


def op_set(bcid, values: dict, group=None, groups=None) -> dict:      # noqa: F811
    from . import inlet_types
    given = (groups or {}).get('flow_rate_functions') if isinstance(groups, dict) else None
    inlet_types.CALL_FUNCTIONS = dict(given) if isinstance(given, dict) else {}
    try:
        return _op_set_without_call_functions(bcid, values, group, groups)
    finally:
        inlet_types.CALL_FUNCTIONS = {}


op_set.__wrapped__ = _op_set_without_call_functions


# ------------------------------------------------------- BND2 addition (2026-11-20; module tail)
# A $name that names no batch parameter is refused in the family's one form, with what makes it
# accepted (numbers.not_a_number_text): "<field>: '$t' names no batch parameter; enter a number or a
# defined $parameter." (was "<field>: no batch parameter 't'"). Code and reason are unchanged.
_number_refusal_without_remedy = _number_refusal


def _number_refusal(f: Field, text, stored):      # noqa: F811
    out = _number_refusal_without_remedy(f, text, stored)
    if out is not None and out[2].get('reason') == 'reference':
        from .numbers import not_a_number_text
        return out[0], not_a_number_text(f.name, str(text).strip()), out[2]
    return out


_number_refusal.__wrapped__ = _number_refusal_without_remedy


# T9-O2 (step O): boundary.fields.set refuses at save what the writers of the pressure field refuse at generate
# (foamflow/commands/writer_save_rules.py), with the writer's own text; the store keeps nothing.
from ..save_rules import carries as _carries  # noqa: E402

op_set = _carries('boundary.fields.set', 'U-O2-PRESSURE-FIELD')(op_set)


# ------------------------------------------------------- HO3 lane W5 (owner decision 2026-12-07, item 3; module tail)
# boundary.fields.set takes the optional ``opening_flow_rate`` (m³/s) the Velocity Inlet dialog's "Fill velocity"
# takes: the velocity is filled from it over the opening's area from the FoamMesh file
# (base/boundary/handoff_dependent.planOpeningFill), set with the dialog's own checks, and recorded as
# ``openingFlowRate`` after the save went through (handoff_dependent.recordOpeningFill), so a re-import lists the
# dependent velocity whether the API or the dialog saved it. The dialog's OK passes the flow rate here (one code
# path). The result carries ``opening_flow_rate`` {flowRate, area, specification, velocity, recorded, note}; the
# note points to v13's flowRateInletVelocity (Flow Rate Inlet) for a flow rate held constant.
_op_set_without_opening_flow_rate = op_set


def op_set(bcid, values: dict, group=None, groups=None, opening_flow_rate=None) -> dict:      # noqa: F811
    if opening_flow_rate is None or (isinstance(opening_flow_rate, str) and not opening_flow_rate.strip()):
        return _op_set_without_opening_flow_rate(bcid, values, group, groups)
    from ..errors import FieldError, ValidationFailed
    from ..transaction import require_case
    from . import applies as _applies
    from foamflow.base.boundary import handoff_dependent as hd
    P = hd.PARAM_OPENING_FLOW_RATE
    db = require_case()
    ctx = _applies.context(db, bcid)
    if ctx['type'] != 'velocityInlet' or group is not None:
        raise ValidationFailed(errors=[FieldError(
            P, 'not_applicable', f'{P} is refused: it fills the velocity of a velocity inlet\'s own values '
                                 f'(this boundary is {ctx["type"]}, group {group!r}). Accepted on a velocity inlet '
                                 f'with group null.')])
    try:
        fill = hd.planOpeningFill(ctx['bcid'], opening_flow_rate, values or {}, read(db, ctx, table_for(ctx['type'])))
    except ValueError as e:
        field, code, message = e.args
        raise ValidationFailed(errors=[FieldError(field, code, message)])
    out = _op_set_without_opening_flow_rate(bcid, {**(values or {}), **fill['values']}, group, groups)
    try:
        recorded = hd.recordOpeningFill(ctx['bcid'], fill['applied'])
    except Exception:  # noqa: BLE001 - the velocity is stored; only its record failed
        import logging
        logging.getLogger(__name__).warning('the velocity filled from a flow rate was not recorded', exc_info=True)
        recorded = False
    return {**out, P: {**fill['applied'], 'recorded': bool(recorded), 'note': hd.NATIVE_INLET_NOTE}}


op_set.__wrapped__ = _op_set_without_opening_flow_rate
_operations_without_opening_flow_rate = operations


def operations() -> list:                                      # noqa: F811 - wraps the operations above
    import dataclasses
    from ..operations import Param
    out = []
    for op in _operations_without_opening_flow_rate():
        if op.id == 'boundary.fields.set':
            schema = dict(op.result_schema or {})
            schema['properties'] = {**schema.get('properties', {}), 'opening_flow_rate': {
                'type': 'object', 'description': 'with opening_flow_rate given: {flowRate, area, specification, '
                                                 'velocity, recorded, note}'}}
            op = dataclasses.replace(
                op, fn=op_set, result_schema=schema,
                params=tuple(op.params) + (Param(
                    'opening_flow_rate', 'any', required=False, default=None, nullable=True,
                    schema={'type': ['number', 'string', 'null']},
                    description='a velocity inlet only: a volumetric flow rate (m³/s); the velocity is filled '
                                'from it over the opening area the .foammesh file gives (Magnitude, or along the '
                                'inward normal for Component, profile constant), as the dialog\'s "Fill velocity", '
                                'and recorded so a re-import lists it when the area changes. A fixed velocity, '
                                'not a held flow rate: for that use the Flow Rate Inlet (v13 '
                                'flowRateInletVelocity)'),),
                description=op.description + '; with opening_flow_rate, the inlet velocity is filled from the '
                                             'flow rate and recorded')
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_opening_flow_rate
