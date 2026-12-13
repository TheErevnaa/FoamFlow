# -*- coding: utf-8 -*-
"""Operations of the Advanced Scheme Overrides dialog
(``solution/numerical_conditions/scheme_overrides_dialog.py``, work package
S4-2; opened by the Numerical Conditions page's Advanced Scheme Overrides
button). The rules are ``scheme_rules.py``; the dialog calls the same
functions.

* ``numerics.scheme_overrides.get``: the table as the dialog opens it and the
  families its first combo offers.
* ``numerics.scheme_overrides.set``: the whole table and OK, in one
  transaction (a row with no term, or with no scheme unless it is a bare word,
  is dropped, as OK drops it). A combination OpenFOAM v13 would stop at its
  first step is ``validation_failed`` with code ``cross_field`` (rule and reason
  ``unsupported_combination``) and the dialog's text; nothing changes.
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from . import scheme_rules as rules

FAMILY = 'numerics'
SRC = 'view.solution.numerical_conditions.scheme_overrides_dialog.SchemeOverridesDialog'

_ROW = {'type': 'object', 'additionalProperties': False, 'properties': {
    'family': {'type': 'string', 'enum': list(rules.FAMILIES), 'description': 'the scheme family'},
    'key': {'type': 'string', 'description': "the term, e.g. 'default' or 'div(phi,U)' (stripped)"},
    'scheme': {'type': 'string', 'description': 'the scheme text (stripped); empty only for a bare word'}},
    'required': ['family', 'key']}
_TABLE = {'type': 'object', 'additionalProperties': False, 'properties': {
    'rows': {'type': 'array', 'items': _ROW},
    'families': {'type': 'object', 'description': 'value -> caption of the family combo'}}}


def _db():
    from ..transaction import require_case
    return require_case()


def _table(db) -> dict:
    return {'rows': rules.read(db), 'families': dict(rules.FAMILIES)}


def overrides_get() -> dict:
    return _table(_db())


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
        for k in _ROW['required']:
            if k not in row:
                raise ValidationFailed(errors=[FieldError(f'rows[{i}].{k}', 'missing', f'{k!r} is required')])
        family = _text(row, 'family', i)
        if family not in rules.FAMILIES:
            raise ValidationFailed(errors=[FieldError(f'rows[{i}].family', 'not_a_choice',
                                                      f'family is one of {list(rules.FAMILIES)}')])
        out.append({'family': family, 'key': _text(row, 'key', i), 'scheme': _text(row, 'scheme', i)})
    return out


def overrides_set(rows: list) -> dict:
    from foamflow.coredb import coredb
    from ..inputs import _steps
    db = coredb.CoreDB()
    kept = rules.kept(_rows(rows))
    refused = rules.conflict(db, kept)
    if refused:
        raise ValidationFailed(errors=[_combination(refused)])
    _steps.apply_in_command(db, rules.steps(db, kept))
    return _table(db)


def operations() -> list:
    return [
        Operation('numerics.scheme_overrides.get', FAMILY, overrides_get, (),
                  result='object', result_schema=_TABLE, errors=('no_case',),
                  description='the scheme overrides as the dialog opens them, and its family list',
                  source=SRC + '._load'),
        Operation('numerics.scheme_overrides.set', FAMILY, overrides_set, (
            Param('rows', 'array', schema={'type': 'array', 'items': _ROW},
                  description='the whole table, in order (Add, Remove and the cells); a row with no term, or '
                  'with no scheme unless it is a bare word, is dropped'),),
                  result='object', result_schema=_TABLE, errors=('validation_failed',), writes=True,
                  transaction='command',
                  description='OK of the dialog: the stored scheme overrides are replaced by the rows in one '
                  'transaction, unless a row asks for a combination OpenFOAM v13 stops at',
                  source=SRC + '.accept'),
    ]


__all__ = ['overrides_get', 'overrides_set', 'operations']


def _combination(message) -> dict:
    """An override set the time scheme refuses together (ddt(alpha) / sub-cycles): a rule over
    fields, ``cross_field`` (Q6, as the layout's two-field rule): ``fields`` names the rows and the
    page's two controls; ``reason`` kept for the dialog."""
    from .conditions_ops import COMBINATION_FIELDS, combination_error
    return combination_error('rows', message, fields=('rows',) + COMBINATION_FIELDS,
                             reason='unsupported_combination')


# T9-W2 (v13 support table, kind scheme; EOF override): a row the OpenFOAM v13 support table refuses
# in the case's solver module (commands/numerics/v13_scheme_support.override_refusal: the row's text,
# and a ddt row's scheme word, e.g. localEuler where the module builds no rDeltaT) is refused per row
# with the table's reason and citation; nothing changes. The dialog's shortlists drop the same texts.
_overrides_set_before_v13_table = overrides_set


def overrides_set(rows: list) -> dict:  # noqa: F811 -- T9-W2 end-of-file override
    from . import v13_scheme_support as _v13
    checked = _rows(rows)
    mod = _v13.module()
    errors = []
    for i, row in enumerate(checked):
        why = _v13.op_refusal(row['family'], row['scheme'], mod)
        if why:
            errors.append(FieldError(f'rows[{i}].scheme', 'not_applicable',
                                     f'{row["family"]} {row["key"]}: {row["scheme"].strip()} is not accepted by the '
                                     f'OpenFOAM 13 solver module {mod}: {why}'))
    if errors:
        raise ValidationFailed(errors=errors)
    return _overrides_set_before_v13_table(rows)


overrides_set.__wrapped__ = _overrides_set_before_v13_table
from . import v13_scheme_support as _v13_scheme_support  # noqa: E402,F401 -- registers save rule U-V13-SCHEME


# T9-O2 (step O): op-level carrier of U-FILM-LTS (a ddt default row): a localEuler ddt on a standalone film
# case is refused by the override save itself with generation's text (case_generator.filmTimeSchemeError;
# the module builds no rDeltaT, localEulerDdt.C:44-53).
from ..save_rules import carries as _carries  # noqa: E402

overrides_set = _carries('numerics.scheme_overrides.set', 'U-FILM-LTS')(overrides_set)
