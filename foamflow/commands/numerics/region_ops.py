# -*- coding: utf-8 -*-
"""Operations of the Per-Region Numerics dialog
(``solution/numerical_conditions/region_numerics_dialog.py``, work package
S4-2; opened by the Numerical Conditions page's Per-Region Numerics button).
The rules are ``region_rules.py``; the dialog calls the same functions.

* ``numerics.region_numerics.get``: the rows as the dialog opens them (one per
  region, with which boxes are editable) and the combos' choices.
* ``numerics.region_numerics.set``: OK, in one transaction. ``rows`` names the
  regions to change and the cells to change; every other region and cell keeps
  what the dialog opened with (OK stores every region, so an unchanged row is
  written back as the dialog would write it). A refusal of the dialog's checks
  is ``validation_failed`` with the dialog's message, and nothing changes; so
  is a change to a box the dialog does not let the user edit
  (``not_editable``).
"""
from __future__ import annotations

from ..errors import FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param
from . import region_rules as rules

FAMILY = 'numerics'
SRC = 'view.solution.numerical_conditions.region_numerics_dialog.RegionNumericsDialog'
_CELLS = ('ddt', 'energy_relaxation', 'sn_grad', 'non_orthogonal_correctors')

_ROW = {'type': 'object', 'additionalProperties': False, 'properties': {
    'region': {'type': 'string', 'description': "the region's name ('' in a single-region case)"},
    'ddt': {'type': 'string', 'enum': list(rules.DDT_LABELS), 'description': "'' follows the case"},
    'energy_relaxation': {'type': 'string', 'description': "a factor in [0, 1] as typed; '' follows the case"},
    'energy_relaxation_enabled': {'type': 'boolean', 'description': 'the region solves an energy equation'},
    'sn_grad': {'type': 'string', 'enum': list(rules.CORRECTION_LABELS),
                'description': "the region's non-orthogonal correction; '' follows the case (film: corrected)"},
    'sn_grad_enabled': {'type': 'boolean', 'description': 'always true: every region has the correction'},
    'non_orthogonal_correctors': {'type': 'string', 'description': "a whole number as typed (no bound in "
                                  "OpenFOAM 13; a negative count is accepted with a warning); '' follows the case"}},
    'required': ['region']}
_IN_ROW = {'type': 'object', 'additionalProperties': False, 'required': ['region'],
           'properties': {k: _ROW['properties'][k] for k in ('region',) + _CELLS}}
_TABLE = {'type': 'object', 'additionalProperties': False, 'properties': {
    'rows': {'type': 'array', 'items': _ROW},
    'ddt_choices': {'type': 'object', 'description': 'value -> label of the time scheme combo'},
    'sn_grad_choices': {'type': 'object', 'description': 'value -> label of the correction combo'}}}
_SAVED = {'type': 'object', 'additionalProperties': False, 'properties': {
    **_TABLE['properties'],
    'warnings': {'type': 'array', 'items': {'type': 'string'},
                 'description': 'what the saved rows do that OpenFOAM 13 runs but the physics may not want'}}}


def _db():
    from ..transaction import require_case
    return require_case()


def _table(db) -> dict:
    return {'rows': rules.read(db), 'ddt_choices': dict(rules.DDT_LABELS),
            'sn_grad_choices': dict(rules.CORRECTION_LABELS)}


def region_numerics_get() -> dict:
    return _table(_db())


def _text(value, field) -> str:
    if value is None:
        return ''
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValidationFailed(errors=[FieldError(field, 'wrong_type', 'a text is expected')])
    return value if isinstance(value, str) else str(value)


def _merged(opened: list, rows: list) -> list:
    """The table at OK: the opened rows with the given cells changed."""
    by_name = {r['region']: dict(r) for r in opened}
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValidationFailed(errors=[FieldError(f'rows[{i}]', 'wrong_type', 'a row is an object')])
        bad = [k for k in row if k not in _IN_ROW['properties']]
        if bad:
            raise ValidationFailed(errors=[FieldError(f'rows[{i}].{k}', 'unknown_field', f'{k!r} is not known here')
                                           for k in bad])
        name = _text(row.get('region'), f'rows[{i}].region')
        if name not in by_name:
            raise NotFound(f'no region {name!r}', field=f'rows[{i}].region')
        target = by_name[name]
        for key in _CELLS:
            if key not in row:
                continue
            value = _text(row[key], f'rows[{i}].{key}')
            choices = {'ddt': rules.DDT_LABELS, 'sn_grad': rules.CORRECTION_LABELS}.get(key)
            if choices is not None and value not in choices:
                raise ValidationFailed(errors=[FieldError(f'rows[{i}].{key}', 'not_a_choice',
                                                          f'{key} is one of {list(choices)}')])
            locked = {'energy_relaxation': 'energy_relaxation_enabled', 'sn_grad': 'sn_grad_enabled'}.get(key)
            if locked and not target[locked] and value != target[key]:
                raise ValidationFailed(errors=[FieldError(f'rows[{i}].{key}', 'read_only',
                                                          f'region {name!r}: the dialog does not let {key} change')])
            target[key] = value
    return [by_name[r['region']] for r in opened]


def region_numerics_set(rows: list) -> dict:
    from foamflow.coredb import coredb
    from ..inputs import _steps
    db = coredb.CoreDB()
    table = _merged(rules.read(db), rows)
    kept = []
    for i, row in enumerate(table):
        bad = rules.refusal(row)
        if bad:
            text = rules.RELAX_REFUSED if bad == 'energy_relaxation' else rules.NON_ORTH_REFUSED
            raise ValidationFailed(errors=[FieldError(f'{row["region"]}.{bad}', 'out_of_range',
                                                      text.format(row['region']))])
        kept.append(rules.stored(dict(row, sn_grad=row['sn_grad'] if row['sn_grad_enabled'] else '')))
    _steps.apply_in_command(db, rules.steps(kept))
    return dict(_table(db), warnings=rules.non_orth_warnings(kept))


def operations() -> list:
    return [
        Operation('numerics.region_numerics.get', FAMILY, region_numerics_get, (),
                  result='object', result_schema=_TABLE, errors=('no_case',),
                  description='the per-region numerics rows as the dialog opens them, and its combo choices',
                  source=SRC + '.__init__'),
        Operation('numerics.region_numerics.set', FAMILY, region_numerics_set, (
            Param('rows', 'array', schema={'type': 'array', 'items': _IN_ROW},
                  description='the regions and cells to change; the rest keep what the dialog opened with'),),
                  result='object', result_schema=_SAVED, errors=('validation_failed', 'not_found'), writes=True,
                  transaction='command',
                  description="OK of the dialog: every region's numerics element is written in one transaction",
                  source=SRC + '.save'),
    ]


__all__ = ['region_numerics_get', 'region_numerics_set', 'operations']
