# -*- coding: utf-8 -*-
"""``boundary.wall.get`` / ``boundary.wall.set``: the whole wall dialog as one
operation (FF-0459, owner's yes 2026-11-19). The wall dialog's OK calls
``boundary.wall.set``; an API client calls the same operation.

Why an operation of its own and not ``boundary.fields.set``: fields.set writes
one table or one group per call, so the wall dialog's OK would be four to six
calls (four to six transactions), and it refuses a value its table does not
apply (API_CONVENTIONS 4.3) where the wall dialog sends every part it shows
and the rule leaves out what does not apply. ``boundary.wall.set`` takes the
wall table's values and the embedded groups' values together, checks them all
first, and writes everything or nothing in one command transaction.

``values``: the wall table's values (``boundary.fields.get`` without a group
names them; table ``wall``, commands/boundary/wall.py). A part not given is
not written (as the dialog leaves out a part it does not show).

``groups``: ``{group: values}`` for the groups the dialog embeds:

* ``wall_heat_transfer`` -- the heat transfer group's values (fields group
  ``wall_heat_transfer``), with the energy model only;
* ``thermal_extras`` -- ``{leaf: text}`` of the thermal extras form
  (commands/boundary/thermal_extras.py ``TEXT`` / ``CHECK``; a check leaf is
  ``'true'`` / ``'false'``), with the energy model only;
* ``adsorption`` -- ``{on, property, coefficients}`` (fields group
  ``adsorption``), where the region adsorbs;
* ``velocity_seed`` -- ``{velocity_seed}`` (fields group ``velocity_seed``);
* ``patch_interaction`` -- ``{type, normal, tangential}`` (fields group
  ``patch_interaction``), with a particle model.

The write order is the dialog's (``wall.dialog_steps``): motion, shear,
roughness, rarefied gas; then the groups on the store as it is at that point
(the heat transfer block placed, then its thermal-baffle pair; the thermal
extras; the adsorption); then contact angles, emissivity, turbulence,
structural; the velocity seed; the pressure treatment; the particle
interaction. The parts after the groups are computed before any write, as the
dialog computed them.
"""
from __future__ import annotations

from . import _bsteps

GROUPS = ('wall_heat_transfer', 'thermal_extras', 'adsorption', 'velocity_seed', 'patch_interaction')
TYPES = ('wall',)


def _refuse(field, code, message, **extra):
    from .custom_types import _refuse as refuse
    refuse(field, code, message, **extra)


def _offered(db, ctx, group):
    """None when ``group`` applies to this wall, else the reason."""
    from . import adsorption, patch_interaction, wall_heat_transfer
    if group in ('wall_heat_transfer', 'thermal_extras'):
        return wall_heat_transfer._offered(db, ctx)
    if group == 'adsorption':
        return adsorption.offered(db, ctx)
    if group == 'patch_interaction':
        return patch_interaction.offered(db, ctx)
    return None


def _extras_leaves():
    from . import thermal_extras
    return tuple(k for k, _d in thermal_extras.TEXT) + tuple(thermal_extras.CHECK)


def _wall_fields():
    from . import wall
    return {f.name for t in wall.TABLES for f in t.fields}


def check(db, ctx, values: dict, groups: dict):
    """The refusals of the whole dialog in its order, before any write:
    ``(field, code, message)`` of the first, else None."""
    from . import adsorption, patch_interaction, wall, wall_heat_transfer
    env = {'db': db, 'ctx': ctx}
    got = (wall.check_motion(values) or wall.check_roughness(values) or wall.check_shear(values))
    if got:
        return (f'values.{got[0]}',) + tuple(got[1:3])
    if 'adsorption' in groups:
        got = adsorption.check(groups['adsorption'], env)
        if got:
            return (f'groups.adsorption.{got[0]}',) + tuple(got[1:3])
    if 'wall_heat_transfer' in groups:
        got = wall_heat_transfer.check(groups['wall_heat_transfer'], env)
        if got:
            return (f'groups.wall_heat_transfer.{got[0]}',) + tuple(got[1:3])
        try:
            wall_heat_transfer.build(groups['wall_heat_transfer'])
        except (ValueError, KeyError) as e:
            return 'groups.wall_heat_transfer', 'not_a_number', str(e)
    got = (wall.check_contact(values) or wall.check_emissivity(values) or wall.check_turbulence(values))
    if got:
        return (f'values.{got[0]}',) + tuple(got[1:3])
    if 'patch_interaction' in groups:
        got = patch_interaction.check(groups['patch_interaction'], env)
        if got:
            return (f'groups.patch_interaction.{got[0]}',) + tuple(got[1:3])
    got = wall.check_prescribed(values) or wall.check_structural(values)
    if got:
        return (f'values.{got[0]}',) + tuple(got[1:3])
    return None


def _shape(db, ctx, values, groups):
    """Refuse an unknown value, an unknown group or key, a group that does not apply."""
    values = dict(values or {})
    groups = dict(groups or {})
    known = _wall_fields()
    for name in values:
        if name not in known:
            _refuse(f'values.{name}', 'unknown_field', f'the wall has no value {name!r}', fields=sorted(known))
    keys = {'wall_heat_transfer': None, 'thermal_extras': set(_extras_leaves()),
            'adsorption': {'on', 'property', 'coefficients'}, 'velocity_seed': {'velocity_seed'},
            'patch_interaction': {'type', 'normal', 'tangential'}}
    from . import wall_heat_transfer
    keys['wall_heat_transfer'] = {f.name for f in wall_heat_transfer.TABLES[0].fields}
    for g, gv in groups.items():
        if g not in GROUPS:
            _refuse(f'groups.{g}', 'not_a_choice', f'the wall dialog embeds no group {g!r}', choices=list(GROUPS))
        if not isinstance(gv, dict):
            _refuse(f'groups.{g}', 'wrong_type', f'{g} takes an object of values')
        for k in gv:
            if k not in keys[g]:
                _refuse(f'groups.{g}.{k}', 'unknown_field', f'{g} has no value {k!r}', fields=sorted(keys[g]))
        reason = _offered(db, ctx, g)
        if reason:
            _refuse(f'groups.{g}', 'not_applicable', reason)
    if 'wall_heat_transfer' in groups and 'mode' not in groups['wall_heat_transfer']:
        _refuse('groups.wall_heat_transfer.mode', 'missing', 'the heat transfer mode is needed')
    if 'adsorption' in groups and groups['adsorption'].get('on'):
        for k in ('property', 'coefficients'):
            if k not in groups['adsorption']:
                _refuse(f'groups.adsorption.{k}', 'missing', f'an adsorbing wall needs {k}')
    if 'patch_interaction' in groups and 'type' not in groups['patch_interaction']:
        _refuse('groups.patch_interaction.type', 'missing', 'the particle interaction type is needed')
    return values, groups


def plan_parts(db, ctx, values, groups):
    """``(head, middle, rest)``: ``head`` and ``rest`` are steps computed now;
    ``middle`` is a list of callables ``f(db) -> steps`` run in order, each on
    the store as the steps before it left it."""
    from . import adsorption, patch_interaction, thermal_extras, wall, wall_heat_transfer
    from .inlet_types import SEED_RELATIVE, seed_steps
    env = {'db': db, 'ctx': ctx}
    bcid, bx = ctx['bcid'], ctx['xpath']
    seed = (seed_steps(db, bx, SEED_RELATIVE['wall'], groups['velocity_seed'].get('velocity_seed'))
            if 'velocity_seed' in groups else [])
    after = []
    if 'patch_interaction' in groups:
        pv = {'normal': None, 'tangential': None, **groups['patch_interaction']}
        after = patch_interaction.write(db, ctx, pv, None, env)
    head = wall.head_steps(db, bx, values)
    rest = wall.tail_steps(db, bx, bcid, values) + list(seed) + wall.last_steps(db, bx, values) + list(after)
    middle = []
    if 'wall_heat_transfer' in groups:
        new = wall_heat_transfer.build(groups['wall_heat_transfer'])
        middle.append(lambda d: wall_heat_transfer.heat_transfer_steps(d, bcid, new))
        middle.append(lambda d: wall_heat_transfer.pair_steps(d, bcid, new))
    if 'thermal_extras' in groups:
        middle.append(lambda d: thermal_extras.steps(d, bx, groups['thermal_extras']))
    if 'adsorption' in groups:
        av = {'property': None, 'coefficients': {}, **groups['adsorption']}
        middle.append(lambda d: adsorption.write(d, ctx, av, None, env))
    return head, middle, rest


def read_groups(db, ctx) -> dict:
    from . import adsorption, inlet_types, patch_interaction, thermal_extras, wall_heat_transfer
    out = {'velocity_seed': inlet_types._seed_read(db, ctx)}
    if _offered(db, ctx, 'wall_heat_transfer') is None:
        out['wall_heat_transfer'] = wall_heat_transfer._read(db, ctx)
        out['thermal_extras'] = thermal_extras.read(db, ctx['xpath'], _extras_leaves())
    if _offered(db, ctx, 'adsorption') is None:
        out['adsorption'] = adsorption.read(db, ctx)
    if _offered(db, ctx, 'patch_interaction') is None:
        out['patch_interaction'] = patch_interaction.read(db, ctx)
    return out


# ----------------------------------------------------------------- operations
def op_get(bcid) -> dict:
    from ..transaction import require_case
    from . import applies, wall
    db = require_case()
    ctx = applies.require(db, bcid, TYPES, what='the wall dialog')
    return {'bcid': int(ctx['bcid']), 'values': wall._read(db, ctx), 'groups': read_groups(db, ctx)}


def op_set(bcid, values=None, groups=None) -> dict:
    from ..transaction import require_case
    from . import applies
    db = require_case()
    ctx = applies.require(db, bcid, TYPES, what='the wall dialog')
    values, groups = _shape(db, ctx, values, groups)
    refused = check(db, ctx, values, groups)
    if refused:
        _refuse(*refused)
    head, middle, rest = plan_parts(db, ctx, values, groups)
    _bsteps.apply_in_command(db, head)
    for part in middle:
        _bsteps.apply_in_command(db, part(db))
    _bsteps.apply_in_command(db, rest)
    return {'bcid': int(ctx['bcid']), 'groups': sorted(groups)}


def operations() -> list:
    from ..operations import Operation, Param
    from .applies import BCID_DESCRIPTION
    bcid = Param('bcid', 'integer', description=BCID_DESCRIPTION)
    errors = ('validation_failed', 'not_found', 'not_applicable', 'no_case')
    return [
        Operation('boundary.wall.get', 'boundary', op_get, (bcid,), result='object', errors=errors, reads=True,
                  result_schema={'type': 'object', 'properties': {
                      'bcid': {'type': 'integer'}, 'values': {'type': 'object'}, 'groups': {'type': 'object'}}},
                  description='{bcid, values, groups}: the whole wall dialog (the wall table and the groups it '
                              'embeds that apply to this wall)', source=__name__),
        Operation('boundary.wall.set', 'boundary', op_set,
                  (bcid,
                   Param('values', 'object', required=False, default=None, nullable=True,
                         description="the wall table's values (boundary.fields.get names them); a part not given "
                                     'is not written'),
                   Param('groups', 'object', required=False, default=None, nullable=True,
                         description='{group: values} for the embedded groups: ' + ', '.join(GROUPS))),
                  result='object', errors=errors + ('persistence_failed', 'busy'), writes=True,
                  transaction='command', refused_while_solver_runs=True,
                  result_schema={'type': 'object', 'properties': {
                      'bcid': {'type': 'integer'}, 'groups': {'type': 'array', 'items': {'type': 'string'}}}},
                  description="write the whole wall dialog (the wall table and its embedded groups) in one "
                              'transaction, everything or nothing, with the dialog\'s own checks', source=__name__),
    ]


__all__ = ['GROUPS', 'check', 'plan_parts', 'read_groups', 'op_get', 'op_set', 'operations']

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# A number-conversion refusal reads one way in the window and in the API: the field, why, what to
# enter (numbers.reword). The wall parts' own rules answer in older wordings too;
# the one operation passes every refused field's message through the one helper.
_op_set_python_texts = op_set


def op_set(bcid, values=None, groups=None) -> dict:      # noqa: F811
    from ..errors import CommandError
    from .numbers import reword_errors
    try:
        return _op_set_python_texts(bcid, values, groups)
    except CommandError as e:
        raise reword_errors(e)


op_set.__wrapped__ = _op_set_python_texts

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: a wall value OpenFOAM 13 runs with but whose physics breaks is accepted with a
# warning naming the consequence (wall.wall_v13_warnings), on the result as boundary.fields.set's are
# (``warnings``: [{field, code: 'v13_runs', message}], left out when there are none).
_op_set_without_warnings = op_set


def op_set(bcid, values=None, groups=None) -> dict:      # noqa: F811
    out = _op_set_without_warnings(bcid, values, groups)
    if values:
        from ..transaction import require_case
        from . import applies, v13_values, wall
        db = require_case()
        ctx = applies.require(db, bcid, TYPES, what='the wall dialog')
        warnings = v13_values.warnings_of('wall', wall._read(db, ctx))
        if warnings:
            out = {**out, 'warnings': warnings}
    return out


op_set.__wrapped__ = _op_set_without_warnings
_operations_without_warnings = operations


def operations() -> list:                                      # noqa: F811 - wraps the operations above
    import dataclasses
    out = []
    for op in _operations_without_warnings():
        if op.id == 'boundary.wall.set':
            schema = dict(op.result_schema or {})
            schema['properties'] = {**schema.get('properties', {}), 'warnings': {
                'type': 'array', 'items': {'type': 'object'},
                'description': 'values OpenFOAM 13 runs with but whose physics breaks (accepted); left out '
                               'when there are none'}}
            op = dataclasses.replace(op, result_schema=schema, fn=op_set)
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_warnings
_check_before_v13 = check


def check(db, ctx, values: dict, groups: dict):      # noqa: F811
    """As before, then the rarefied-gas accommodation coefficients (the v13 value rule:
    wall.check_rarefied_v13; the contact angles and the prescribed velocity are in wall.check_contact
    and wall.check_prescribed)."""
    got = _check_before_v13(db, ctx, values, groups)
    if got:
        return got
    from . import wall
    got = wall.check_rarefied_v13(values)
    return (f'values.{got[0]}',) + tuple(got[1:3]) if got else None


check.__wrapped__ = _check_before_v13


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The embedded groups' v13 warnings (v13_values.WARNERS by group name: the adsorbing wall's negative
# c) ride on the same ``warnings`` list as the wall table's.
_op_set_without_group_warnings = op_set
from ..save_rules import carries as _carries  # noqa: E402 -- FF-0858: the live op_set carries its save rule


# FF-0858: the wall's advanced thermal options name the radiative flux field (externalQr); a field the radiation
# model does not create is refused here with the T writer's text (gbcs_thermal._requireQrField), not at Generate.
@_carries('boundary.wall.set', 'U-O2-QR-FIELD')
def op_set(bcid, values=None, groups=None) -> dict:      # noqa: F811
    out = _op_set_without_group_warnings(bcid, values, groups)
    from . import v13_values
    more = [w for name, part in (groups or {}).items() if isinstance(part, dict)
            for w in v13_values.warnings_of(name, part)]
    if more:
        out = {**out, 'warnings': list(out.get('warnings') or []) + more}
    return out


op_set.__wrapped__ = _op_set_without_group_warnings
_operations_without_group_warnings = operations


def operations() -> list:                                      # noqa: F811 - the op takes the op_set above
    import dataclasses
    return [dataclasses.replace(op, fn=op_set) if op.id == 'boundary.wall.set' else op
            for op in _operations_without_group_warnings()]


operations.__wrapped__ = _operations_without_group_warnings


# ------------------------------------------------------- shape rules (2026-11-20; module tail)
# boundary.wall.set's two object parameters state their JSON schema (s2b shape rule: every object
# parameter is typed): ``values`` is the wall table by store name (boundary.fields.get names them),
# ``groups`` holds only the embedded groups of GROUPS (check() refuses any other name). Appended so no
# register-cited line moves.
_WALL_VALUES_SCHEMA = {
    'type': 'object',
    'description': "{field name: value} of the wall table as boundary.fields.get names them; a number field "
                   'takes a JSON number or its text; a part not given is not written'}
_WALL_GROUPS_SCHEMA = {
    'type': 'object',
    'description': '{group: {field name: value}} for the embedded groups that apply to this wall',
    'properties': {g: {'type': 'object', 'description': f'the values of the embedded {g} group'} for g in GROUPS},
    'additionalProperties': False}
_operations_without_param_schemas = operations


def operations() -> list:                                      # noqa: F811 - states the object params' schemas
    import dataclasses
    schemas = {'values': _WALL_VALUES_SCHEMA, 'groups': _WALL_GROUPS_SCHEMA}
    out = []
    for op in _operations_without_param_schemas():
        if op.id == 'boundary.wall.set':
            op = dataclasses.replace(op, params=tuple(
                dataclasses.replace(p, schema=schemas[p.name]) if p.name in schemas and p.schema is None else p
                for p in op.params))
        out.append(op)
    return out


operations.__wrapped__ = _operations_without_param_schemas


# ------------------------------------------------- T8-S6 RX1-003 (module tail)
# The rarefied-gas value rule applies where the group is offered (wall.rarefied_offered, the gate the
# writer uses in wall.head_steps); elsewhere the group is not applicable and nothing of it is written.
_check_before_t8_s6 = check


def check(db, ctx, values: dict, groups: dict):      # noqa: F811
    got = _check_before_v13(db, ctx, values, groups)
    if got:
        return got
    from . import wall
    if not wall.rarefied_offered():
        return None
    got = wall.check_rarefied_v13(values)
    return (f'values.{got[0]}',) + tuple(got[1:3]) if got else None


check.__wrapped__ = _check_before_t8_s6
