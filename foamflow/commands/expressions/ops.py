# -*- coding: utf-8 -*-
"""Operations of the family ``expressions``.

S4-unlisted: the User Functions group of the Expressions page
(``solution/expressions/function_editor.py``): list, parse, save (define or
replace) and remove a user function. The saves go through
``results().expressions`` as the dialog's do; its refusals come back typed
(a name already used, a bad expression or dimensions, a stale etag, a
function still called).
"""
from __future__ import annotations

from types import SimpleNamespace

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from . import rules

FAMILY = 'expressions'

_FUNCTION = {'type': 'object', 'properties': {
    'id': {'type': 'string'}, 'definition': {'type': 'string'}, 'tooltip': {'type': 'string'},
    'name': {'type': 'string'},
    'params': {'type': 'array', 'items': {'type': 'object'}}, 'body': {'type': 'string'},
    'result_type': {'type': 'string'}, 'result_dims': {'type': ['string', 'null']},
    'description': {'type': 'string'}, 'signature': {'type': 'string'}, 'etag': {'type': ['string', 'null']}}}


def _syntax(exc: rules.DefinitionSyntaxError) -> ValidationFailed:
    return ValidationFailed(f'{exc.path}: {exc}', errors=[FieldError(exc.path, 'schema_refused', str(exc),
                                                                     reason='definition_syntax')], cause=exc)


def functions_list() -> dict:
    return {'functions': [rules.record_json(r) for r in rules.function_records()]}


def function_parse(definition: str) -> dict:
    try:
        return rules.parse_definition(definition)
    except rules.DefinitionSyntaxError as e:
        raise _syntax(e) from e


def function_save(definition: str, result_type: str = 'scalar', result_dims: str = '', description: str = '',
                  id: str = '', etag: str = '') -> dict:
    try:
        spec = rules.spec_from({'definition': definition, 'result_type': result_type,
                                'result_dims': result_dims, 'description': description})
    except rules.DefinitionSyntaxError as e:
        raise _syntax(e) from e
    record = None
    if id:
        current = rules.api().function(id)
        record = SimpleNamespace(id=current.id, etag=etag or current.etag)
    new_id = rules.save_spec(spec, record)
    return rules.record_json(rules.api().function(new_id))


def function_remove(id: str, etag: str = '') -> None:
    rules.remove_function(id, etag or None)


def operations() -> list:
    src = 'view.solution.expressions.function_editor'
    return [
        Operation('expressions.functions.list', FAMILY, functions_list, (),
                  errors=('no_case', 'validation_failed'), result='object', result_schema={'type': 'object', 'properties': {
                      'functions': {'type': 'array', 'items': _FUNCTION}}},
                  description='the user functions name(args) = expression, in their stored order (the User '
                  'Functions list)', source=src + '.FunctionsGroup.load'),
        Operation('expressions.function.parse', FAMILY, function_parse,
                  (Param('definition', 'string', description='one line: name(args) = expression; a parameter '
                         'is name, name: type or name: type [dims], the type scalar or vector'),),
                  result='object', result_schema={'type': 'object', 'properties': {
                      'name': {'type': 'string'}, 'params': {'type': 'array'}, 'body': {'type': 'string'}}},
                  errors=('validation_failed', 'no_case'),
                  description='the definition line as name, params and body (definition_syntax when it is '
                  'not name(args) = expression)', source=src + '.parse_definition'),
        Operation('expressions.function.save', FAMILY, function_save, (
            Param('definition', 'string', description='name(args) = expression'),
            Param('result_type', 'string', required=False, default='scalar', choices=rules.RESULT_TYPES,
                  description='the type of the value the function returns'),
            Param('result_dims', 'string', required=False, default='',
                  description='optional dimensions of the result, e.g. [0 1 -1 0 0 0 0]'),
            Param('description', 'string', required=False, default='', description='a free note shown with the function'),
            Param('id', 'string', required=False, default='',
                  description='the function to replace; empty defines a new one'),
            Param('etag', 'string', required=False, default='',
                  description='the etag the caller read (stale -> conflict); empty: the current one')),
                  result='object', result_schema=_FUNCTION, errors=('validation_failed', 'conflict', 'precondition_failed', 'not_found', 'no_case'),
                  writes=True, transaction='layer',
                  description='OK of the User Function dialog: define a function, or replace the one named by id',
                  source=src + '.FunctionDialog.save'),
        Operation('expressions.function.remove', FAMILY, function_remove,
                  (Param('id', 'string', description='the function to remove'),
                   Param('etag', 'string', required=False, default='',
                         description='the etag the caller read (stale -> conflict); empty: the current one')),
                  result='null', errors=('precondition_failed', 'conflict', 'not_found', 'confirm_required', 'no_case', 'validation_failed'), writes=True,
                  destructive=True, plan_op='expressions.functions.list', transaction='layer',
                  description='Delete of the User Functions group: remove a function (refused while '
                  'an expression or function calls it)', source=src + '.FunctionsGroup.deleteCurrent'),
    ]
