# -*- coding: utf-8 -*-
"""Operations of the Relaxation Factor Overrides dialog
(``solution/numerical_conditions/relaxation_overrides_dialog.py``, work
package S4-2; opened by the Numerical Conditions page's Relaxation Overrides
button). The rules are ``relaxation_rules.py``; the dialog calls the same
functions.

* ``numerics.relaxation_overrides.get``: the table as the dialog opens it and
  the field list its combos offer.
* ``numerics.relaxation_overrides.set``: the whole table and OK, in one
  transaction (rows with no field or no factor are dropped, as OK drops them;
  a number the store refuses is ``validation_failed`` with the store's text,
  and nothing changes).
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from . import relaxation_rules as rules

FAMILY = 'numerics'
SRC = 'view.solution.numerical_conditions.relaxation_overrides_dialog.RelaxationOverridesDialog'

_ROW = {'type': 'object', 'additionalProperties': False, 'properties': {
    'field': {'type': 'string', 'description': 'a field name (the combo offers a list; any text is taken)'},
    'target': {'type': 'string', 'enum': list(rules.TARGETS), 'description': 'auto (default), fields or equations'},
    'factor': {'type': 'string', 'description': 'the factor as typed; empty: none'},
    'final_factor': {'type': 'string', 'description': 'the final factor as typed; empty: none'}},
    'required': ['field']}
_TABLE = {'type': 'object', 'additionalProperties': False, 'properties': {
    'rows': {'type': 'array', 'items': _ROW},
    'fields': {'type': 'array', 'items': {'type': 'string'}, 'description': "the field combo's list"}}}
# FF-0370: the set also gives the warnings of the save (a field factor of 0 is accepted)
_SAVED = {'type': 'object', 'additionalProperties': False, 'properties': {
    **_TABLE['properties'],
    'warnings': {'type': 'array', 'items': {'type': 'string'},
                 'description': 'what the saved rows do that the solver runs but the physics may not want '
                                '(a field factor of 0 holds the field)'}}}


def _db():
    from ..transaction import require_case
    return require_case()


def overrides_get() -> dict:
    db = _db()
    return {'rows': rules.read(db), 'fields': rules.field_choices(db)}


def _text(row, key, i) -> str:
    value = row.get(key, '')
    if value is None:
        return ''
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValidationFailed(errors=[FieldError(f'rows[{i}].{key}', 'wrong_type', 'a text is expected')])
    return value if isinstance(value, str) else str(value)


def _rows(rows) -> list:
    out = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValidationFailed(errors=[FieldError(f'rows[{i}]', 'wrong_type', 'a row is an object')])
        bad = [k for k in row if k not in _ROW['properties']]
        if bad:
            raise ValidationFailed(errors=[FieldError(f'rows[{i}].{k}', 'unknown_field', f'{k!r} is not known here')
                                           for k in bad])
        target = row.get('target') or 'auto'
        if target not in rules.TARGETS:
            raise ValidationFailed(errors=[FieldError(f'rows[{i}].target', 'not_a_choice',
                                                      f'target is one of {list(rules.TARGETS)}')])
        out.append({'field': _text(row, 'field', i), 'target': target, 'factor': _text(row, 'factor', i),
                    'final_factor': _text(row, 'final_factor', i)})
    return out


def overrides_set(rows: list) -> dict:
    from foamflow.coredb import coredb
    from ..inputs import _steps
    db = coredb.CoreDB()
    kept = rules.kept(_rows(rows))
    _steps.apply_in_command(db, rules.steps(db, kept))
    return {'rows': rules.read(db), 'fields': rules.field_choices(db),
            'warnings': rules.zero_field_warnings(kept)}


def operations() -> list:
    return [
        Operation('numerics.relaxation_overrides.get', FAMILY, overrides_get, (),
                  result='object', result_schema=_TABLE, errors=('no_case',),
                  description='the relaxation factor overrides as the dialog opens them, and its field list',
                  source=SRC + '._load'),
        Operation('numerics.relaxation_overrides.set', FAMILY, overrides_set, (
            Param('rows', 'array', schema={'type': 'array', 'items': _ROW},
                  description='the whole table, in order (Add, Remove and the cells); a row with no field or '
                  'with neither factor is dropped'),),
                  result='object', result_schema=_SAVED, errors=('validation_failed',), writes=True,
                  transaction='command',
                  description='OK of the dialog: the stored overrides are replaced by the rows in one transaction',
                  source=SRC + '.accept'),
    ]


__all__ = ['overrides_get', 'overrides_set', 'operations']
