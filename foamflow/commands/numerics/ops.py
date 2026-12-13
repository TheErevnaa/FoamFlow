# -*- coding: utf-8 -*-
"""Operations of the family ``numerics``.

S4-unlisted: the fixedTemperature sources table of the Advanced dialog
(``solution/numerical_conditions/fixed_temperature_sources_widget.py``). The
table keeps its rows as the YAML text the dialog stores in the
fvConstraints; these operations turn that text into the table's rows and
back, as the table does (they write nothing: the dialog's own save does).
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from . import fixed_temperature as ft

FAMILY = 'numerics'

_ROW = {'type': 'object', 'properties': {
    'name': {'type': 'string'}, 'zone': {'type': 'string', 'enum': list(ft.ZONES)},
    'zone_text': {'type': 'string', 'description': 'a named zone, or the numbers: centre (sphere), '
                  'min max (box), point1 point2 (cylinder)'},
    'radius': {'type': 'string'}, 'temperature': {'type': 'string'},
    'region': {'type': 'string', 'description': 'the region the source acts in; required in a case with several'}, 'extra': {'type': 'object', 'description': 'keys the table does not show, kept as they are'},
    'zone_extra': {'type': 'object', 'description': "keys of the zone generator the table does not show"}},
    'required': ['zone']}


def sources_parse(text: str) -> dict:
    return {'rows': ft.text_to_rows(text)}


def sources_format(rows: list) -> dict:
    errors = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            errors.append(FieldError(f'rows[{i}]', 'wrong_type', 'a row is an object'))
        elif (row.get('zone') or ft.NAMED) not in ft.ZONES:
            errors.append(FieldError(f'rows[{i}].zone', 'not_a_choice',
                                     f"{row.get('zone')!r} is not one of {list(ft.ZONES)}"))
    if errors:
        raise ValidationFailed('; '.join(f"{e['field']}: {e['message']}" for e in errors), errors=errors)
    return {'text': ft.rows_to_text(rows)}


def operations() -> list:
    src = 'view.solution.numerical_conditions.fixed_temperature_sources_widget.FixedTemperatureSourcesWidget'
    return [
        Operation('numerics.fixed_temperature_sources.parse', FAMILY, sources_parse,
                  (Param('text', 'string', description='the stored YAML list of fixedTemperature sources'),),
                  result='object', result_schema={'type': 'object', 'properties': {
                      'rows': {'type': 'array', 'items': _ROW}}},
                  needs_case=False,
                  description='the fixedTemperature sources text as the rows of the table (unreadable text: '
                  'no row)', source=src + '.setText'),
        Operation('numerics.fixed_temperature_sources.format', FAMILY, sources_format,
                  (Param('rows', 'array', schema={'type': 'array', 'items': _ROW},
                         description='the rows of the table, in order'),),
                  result='object', result_schema={'type': 'object', 'properties': {'text': {'type': 'string'}}},
                  errors=('validation_failed',), needs_case=False,
                  description='the rows of the table (Add, Remove, the cells, the zone choice) as the stored '
                  'text', source=src + '.text'),
    ]
