# -*- coding: utf-8 -*-
"""Operations of the Linear Solvers dialog
(``solution/numerical_conditions/linear_solvers_dialog.py``, work package
S4-2 part 5; opened by the Numerical Conditions page's Linear Solvers
button). The rules are ``linear_solver_rules.py``; the dialog calls the same
functions.

* ``numerics.linear_solvers.get``: every group as the dialog opens it (the
  shown values of its 34 controls, the combos' choices, the names disabled for
  the group's matrix in this case with their reason, whether it is stored,
  whether opening it already marks it changed, and the keys OK would write).
* ``numerics.linear_solvers.set``: OK, in one transaction. ``groups`` names
  the groups to change and the controls to change (group -> key -> value);
  every other control keeps what the dialog opened with. A named group is
  written whole, as OK writes a page that was touched; a group the dialog
  marks changed on opening is written too. The dialog's refusals are
  ``validation_failed`` with its message, and nothing changes.
"""
from __future__ import annotations

from ..errors import FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param
from . import linear_solver_rules as rules, region_linear_solver_rules as region_rules

FAMILY = 'numerics'
SRC = 'view.solution.numerical_conditions.linear_solvers_dialog.LinearSolversDialog'

_TABLE_ROWS = {'type': 'array', 'items': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 2,
                                          'maxItems': 2},
               'description': 'the manual processor agglomeration table: [merge level, processor groups] rows, '
                              'e.g. ["0", "(0 1) (2 3)"]'}
_VALUE_PROPS = {**{k: {'type': 'string', 'description': f'combo ({leaf}); one of the group\'s choices'}
                   for k, leaf in rules.COMBO_KEYS.items()},
                **{k: {'type': 'string', 'description': f'box ({leaf}) as typed; empty: not written'}
                   for k, leaf in rules.EDIT_KEYS.items()},
                rules.TABLE_KEY: _TABLE_ROWS}
_VALUES = {'type': 'object', 'additionalProperties': False, 'properties': _VALUE_PROPS}
_GROUP = {'type': 'object', 'additionalProperties': False, 'properties': {
    'group': {'type': 'string', 'enum': list(rules.GROUP_NAMES)},
    'label': {'type': 'string', 'description': "the group's entry in the dialog's list"},
    'values': _VALUES,
    'choices': {'type': 'object', 'description': 'combo key -> the names it offers, in order',
                'additionalProperties': {'type': 'array', 'items': {'type': 'string'}}},
    'disabled': {'type': 'object', 'description': 'combo key -> {name: reason}: names shown but not available '
                 'for this group\'s matrix in this case',
                 'additionalProperties': {'type': 'object', 'additionalProperties': {'type': 'string'}}},
    'stored': {'type': 'boolean', 'description': 'the store holds this group'},
    'changed_on_open': {'type': 'boolean', 'description': 'opening the dialog already marks the group changed '
                        '(a stored name moved to what the writer emits), so OK writes it'},
    'written': {'type': 'array', 'items': {'type': 'string'}, 'description': 'the keys OK stores for these values'},
    'matrix_kinds': {'type': 'array', 'items': {'type': 'string'},
                     'description': 'the matrix kinds the group is solved as in this case (symmetric, asymmetric, '
                     'diagonal, mixed)'},
    'accepted': {'type': 'object', 'description': 'preconditioner / final_preconditioner -> the names OpenFOAM 13 '
                 'runs with the shown solver for this case (the names the dialog lists); null when that solver '
                 'reads no preconditioner',
                 'additionalProperties': {'type': ['array', 'null'], 'items': {'type': 'string'}}},
    'accepted_pairs': {'type': 'object', 'description': 'solver -> the preconditioners OpenFOAM 13 runs with it '
                       'for this case (every offered solver that reads a preconditioner)',
                       'additionalProperties': {'type': 'array', 'items': {'type': 'string'}}},
    'refused': {'type': 'object', 'description': 'combo key -> why the shown pair is refused (a stored pair the '
                'dialog flags; OK, Save and Run refuse it until it is changed)',
                'additionalProperties': {'type': 'string'}}}}
_RESULT = {'type': 'object', 'additionalProperties': False, 'properties': {
    'groups': {'type': 'array', 'items': _GROUP}}}
_IN_GROUPS = {'type': 'object', 'additionalProperties': False,
              'properties': {g: _VALUES for g in rules.GROUP_NAMES}}


def _db():
    from ..transaction import require_case
    return require_case()


def linear_solvers_get() -> dict:
    return {'groups': rules.read(_db())}


def _fail(field, code, message):
    raise ValidationFailed(errors=[_field_error(field, code, message)])


def _checked(group, edits) -> dict:
    if not isinstance(edits, dict):
        _fail(group, 'wrong_type', 'a group is an object of control values')
    out = {}
    for key, value in edits.items():
        field = f'{group}.{key}'
        if key not in rules.KEYS:
            _fail(field, 'unknown_field', f'{key!r} is not a control of the group')
        if key == rules.TABLE_KEY:
            if not isinstance(value, list) or any(
                    not isinstance(r, (list, tuple)) or len(r) != 2
                    or any(isinstance(c, bool) or not isinstance(c, (str, int)) for c in r) for r in value):
                _fail(field, 'wrong_type', 'a list of [merge level, processor groups] rows')
            out[key] = [[str(c) for c in r] for r in value]
            continue
        if value is None:
            value = ''
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            _fail(field, 'wrong_type', 'a text is expected')
        out[key] = value if isinstance(value, str) else str(value)
    return out


def _writer_message(exc, label, path) -> str:
    """The text the dialog's batch writer shows for a refused write
    (``CoreDBWriter.write`` / ``DBWriterError.toMessage``)."""
    from foamflow.coredb.coredb import DBError, ValueException
    from foamflow.coredb.coredb_writer import DBWriterError
    if isinstance(exc, ValueException):
        error, message = exc.args
        return DBWriterError(label, error, message).toMessage()
    return DBWriterError(label or str(path), DBError.REFERENCED, str(exc) or
                         ('Invalid configuration path.' if isinstance(exc, LookupError)
                          else exc.__class__.__name__)).toMessage()


def _changed(names, opened, stored, groups, at='', prefix='') -> dict:
    """OK's checks over the groups ``names``: {group: the values OK writes}. ``opened(group)``: the group as the
    dialog opens it; ``stored(group)``: this scope's store holds it (only then does a group changed on open or
    a stored pair count); ``at`` / ``prefix``: before a refusal's field and text."""
    changed, opened_groups, held = {}, {}, {}
    for group in names:
        w = opened(group)
        held[group] = stored(group)
        if group in groups:
            edits = _checked(group, groups[group])
            for key, value in edits.items():
                if key in rules.COMBO_KEYS:
                    if value not in w.choices[key]:
                        _fail(f'{at}{group}.{key}', 'not_a_choice',
                              f'{prefix}{key} is one of {w.choices[key]}')
                    reason = w.disabled.get(key, {}).get(value)
                    if reason and value != w.values[key]:
                        _fail(f'{at}{group}.{key}', 'not_available', prefix + reason)
            shown = dict(w.values)
            rules.changed(w, edits)
            keep = set(rules.written(group, w.values))
            for key, value in edits.items():
                if key not in keep and value != shown[key] and value not in ('', []):
                    _fail(f'{at}{group}.{key}', 'not_applicable',
                          f'{prefix}{group}: OK does not store {key} with these settings')
        elif prefix and not held[group]:
            w.dirty = False                          # a region's group that follows the case is not written
        if w.dirty:
            changed[group] = dict(w.values)
        opened_groups[group] = (dict(w.values), w.case_kinds, w.dirty)
    bad = rules.refusal(changed)
    if bad:
        _fail(f'{at}{bad[0]}.processorAgglomerator', 'refused', prefix + bad[1])
    # FF-H1187 / LS-1 / LS-2: a solver / preconditioner pair OpenFOAM 13 does not run for the group's matrix in
    # this case, in a group OK writes or the store holds (a stored one is refused until it is changed)
    bad = rules.ok_pair_refusal(opened_groups, held)
    if bad:
        _fail(f'{at}{bad[0]}.{bad[1]}', 'not_available', prefix + bad[2])
    return changed


def _apply(db, steps):
    from ..inputs import _steps
    for step in steps:
        try:
            _steps.apply_step(db, step)
        except Exception as exc:                     # noqa: BLE001 - the writer's text, as the dialog shows it
            name = step.get('xpath')
            raise ValidationFailed(errors=[FieldError(name, 'schema_refused',
                                                      _writer_message(exc, step.get('label'), name),
                                                      cause=exc)]) from exc


def operations() -> list:
    return [
        Operation('numerics.linear_solvers.get', FAMILY, linear_solvers_get, (),
                  result='object', result_schema=_RESULT, errors=('no_case',),
                  description='every linear solver group as the Linear Solvers dialog opens it: the shown values, '
                  'choices, disabled names with their reason, and what OK would write',
                  source=SRC + '.load'),
        Operation('numerics.linear_solvers.set', FAMILY, linear_solvers_set, (
            Param('groups', 'object', schema=_IN_GROUPS,
                  description='group -> the controls to change (key -> value); the rest keep what the dialog '
                  'opened with; a named group is written whole'),),
                  result='object', result_schema=_RESULT, errors=('validation_failed', 'not_found'), writes=True,
                  transaction='command',
                  description='OK of the dialog: the changed groups are written in one transaction',
                  source=SRC + '.accept_changes'),
    ]


__all__ = ['linear_solvers_get', 'linear_solvers_set', 'operations']


# a refusal kind of the dialog -> field code (API_CONVENTIONS.md 4.2; the kind kept as ``reason``)
_FIELD_CODE = {'not_available': 'not_applicable', 'refused': 'schema_refused'}


def _field_error(field, code, message) -> dict:
    mapped = _FIELD_CODE.get(code, code)
    return FieldError(field, mapped, message, **({'reason': code} if mapped != code else {}))


# FF-0780 (2026-11-30): every number box is checked against its bound here (linear_solver_rules.NUMBER_BOUNDS),
# so a refusal names the box, the bound and the remedy per field. Before, a value the schema refused reached
# the document validation and the caller got lxml's raw union-type text.
_checked_before_bounds = _checked


def _checked(group, edits) -> dict:  # noqa: F811
    out = _checked_before_bounds(group, edits)
    for key, value in out.items():
        if key in rules.NUMBER_BOUNDS and isinstance(value, str):
            reason = rules.number_refusal(key, value)
            if reason:
                code = rules.number_refusal_code(key, value)
                _fail(f'{group}.{key}', code, f'{group}: {reason}')
    return out


_checked.__wrapped__ = _checked_before_bounds


# GW.7 n1 (2026-12-10): in a multi-region case each region may state its own solvers (OpenFOAM 13 reads ``solvers``
# from system/<region>/fvSolution). Both operations take ``region``, the dialog's Region selector. ``get`` then lists
# the groups that region solves, with ``own`` true where the region states the group and false where it follows the
# case. ``set`` with ``region`` makes every group it names the region's own, written whole from the values shown;
# ``follow_case`` returns groups to the case setting. ``regions`` is the dialog's OK: the case groups and several
# regions in one transaction. The rules are region_linear_solver_rules.py. At the end of the file so no cited line moves.
_GROUP['properties']['own'] = {'type': 'boolean', 'description': 'a region read only: true when the region states this group itself, '
    'false when it follows the case setting (the values shown are then the case\'s)'}
_GROUP_LIST = {'type': 'array', 'items': {'type': 'string', 'enum': list(rules.GROUP_NAMES)}}
_REGION_ROW = {'type': 'object', 'additionalProperties': False, 'properties': {
    'region': {'type': 'string'},
    'label': {'type': 'string', 'description': "the region's entry in the dialog's Region selector"},
    'offered': dict(_GROUP_LIST, description='the groups the region solves in OpenFOAM 13 (and any it still stores)'),
    'own': dict(_GROUP_LIST, description='the groups the region states itself; the others follow the case'),
    'note': {'type': 'string', 'description': 'why the region lists no group (a film region: its solvers are rows '
             'of the Film model); empty otherwise'}}}
_RESULT = {'type': 'object', 'additionalProperties': False, 'properties': {
    'groups': {'type': 'array', 'items': _GROUP},
    'region': {'type': 'string', 'description': 'the region the groups are of; empty: the case setting'},
    'regions': {'type': 'array', 'items': _REGION_ROW, 'description': 'the regions of a multi-region case that can '
                'state their own solvers; empty in a single-region case'}}}
_IN_REGIONS = {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['region'],
                                          'properties': {'region': {'type': 'string'}, 'groups': _IN_GROUPS,
                                                         'follow_case': _GROUP_LIST}}}


def _result(db, region=None) -> dict:
    groups = region_rules.read(db, region) if region else rules.read(db)
    return {'groups': groups, 'region': region or '', 'regions': region_rules.describe_regions(db)}


def linear_solvers_get(region: str = None) -> dict:
    db = _db()
    if region:
        _check_region(db, region, (), '')
    return _result(db, region)


def _check_region(db, region, groups, at):
    """Refuse a region or a group the region does not solve, with what is accepted."""
    bad = region_rules.refusal(db, region, groups)
    if bad:
        code, field, text = bad
        _fail(at + field, code, text)


def _check_groups(groups, field='groups'):
    if not isinstance(groups, dict):
        _fail(field, 'wrong_type', 'an object: group -> control values')
    unknown = [g for g in groups if g not in rules.GROUP_NAMES]
    if unknown:
        raise NotFound(f'no linear solver group {unknown[0]!r}', field=f'{field}.{unknown[0]}')


def _set_region(db, region, groups, follow_case, at=''):
    """One region's part of OK."""
    _check_groups(groups, at + 'groups')
    follow_case = list(follow_case or ())
    _check_groups(dict.fromkeys(follow_case, {}), at + 'follow_case')
    _check_region(db, region, list(groups) + follow_case, at)
    both = [g for g in follow_case if g in groups]
    if both:
        _fail(f'{at}follow_case', 'not_applicable', region_rules.BOTH_TEXT.format(region=region, group=both[0]))
    for group, edits in groups.items():             # a box out of its bounds: name the region and the row
        try:
            _checked(group, edits)
        except ValidationFailed as e:
            raise ValidationFailed(errors=[{**x, 'field': at + x['field'],
                                            'message': f'Region "{region}": ' + x['message']}
                                           for x in e.errors]) from e
    own = set(region_rules.own_groups(db, region))
    with region_rules.scope(region):
        defaults = rules.writer_defaults()
        changed = _changed([g for g in region_rules.listed_groups(db, region) if g not in follow_case],
                           lambda g: region_rules.opened(db, region, g, defaults), own.__contains__, groups, at,
                           f'Region "{region}": ')
    _apply(db, region_rules.steps(db, region, changed, follow_case))


def linear_solvers_set(groups: dict = None, region: str = None, follow_case: list = None,
                       regions: list = None) -> dict:
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    groups = {} if groups is None else groups
    if region:
        if regions:
            _fail('regions', 'not_applicable', 'region names one region; regions changes several. Use one of them.')
        _set_region(db, region, groups, follow_case)
        return _result(db, region)
    if follow_case:
        _fail('follow_case', 'not_applicable', 'follow_case returns a region\'s groups to the case setting; name the '
              'region.')
    _check_groups(groups)
    defaults = rules.writer_defaults()
    _apply(db, rules.steps(db, _changed(rules.GROUP_NAMES, lambda g: rules.opened(db, g, defaults),
                                        lambda g: rules._is_stored(db, g), groups)))
    for i, row in enumerate(regions or ()):
        at = f'regions[{i}].'
        if not isinstance(row, dict) or not row.get('region'):
            _fail(at + 'region', 'wrong_type', 'a row names its region')
        _set_region(db, row['region'], row.get('groups') or {}, row.get('follow_case'), at)
    return _result(db)


_operations_of_the_case = operations


def operations() -> list:  # noqa: F811 - the same two operations, with the region parameters
    from dataclasses import replace
    get, set_ = _operations_of_the_case()
    region = 'a region of a multi-region case'
    return [
        replace(get, result_schema=_RESULT, errors=(*get.errors, 'validation_failed'), params=(
            Param('region', 'string', required=False, nullable=True,
                  description=region + ': the groups it solves, its own or the case values it follows (own); left out: '
                  'the case setting (All regions)'),)),
        replace(set_, result_schema=_RESULT, params=(
            Param('groups', 'object', required=False, nullable=True, schema=_IN_GROUPS,
                  description=set_.params[0].description + '. With region: the named groups become own '
                  'settings of that region'),
            Param('region', 'string', required=False, nullable=True,
                  description=region + ': groups and follow_case are of that region; left out: the case setting '
                  '(All regions)'),
            Param('follow_case', 'array', required=False, nullable=True, schema=_GROUP_LIST,
                  description='with region: its groups returned to the case setting'),
            Param('regions', 'array', required=False, nullable=True, schema=_IN_REGIONS,
                  description='several regions changed with the case groups in one save: rows of region, groups and '
                  'follow_case, as with region'),))]
