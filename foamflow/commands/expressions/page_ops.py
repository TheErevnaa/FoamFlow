# -*- coding: utf-8 -*-
"""Operations of the Expressions page (``solution/expressions/expressions_page.py``,
work package S4-6): list, the dialog's check, add, edit, usage, remove and
Materialize of one expression. The rules are ``page_rules.py``; the page calls
the same functions.

* Add and Edit refuse (``validation_failed``) what the Expression dialog would
  not let through: no name, no expression, an invalid one, or a name / output
  field already used in the region namespace (``details.errors[0].code`` is the
  check state).
* Edit is one results().expressions transaction; its refusals come back typed
  and nothing is changed.
* Remove is destructive (plan ``expressions.expression.usage``) and refused
  with ``precondition_failed`` / ``referenced`` while a report, monitor or
  expression consumes the expression.
"""
from __future__ import annotations

from ..errors import ExecutionFailed, FieldError, NotFound, PreconditionFailed, ValidationFailed
from ..operations import Operation, Param
from . import page_rules as rules

FAMILY = 'expressions'
DIMLESS = '[0 0 0 0 0 0 0]'

_EXPRESSION = {'type': 'object', 'properties': {
    'id': {'type': 'string'}, 'name': {'type': 'string'}, 'expression': {'type': 'string'},
    'dimensions': {'type': 'string'}, 'field_name': {'type': 'string'}, 'region': {'type': 'string'},
    'text': {'type': 'string', 'description': 'the line of the page list, name: expression'}}}
_CHECK = {'type': 'object', 'properties': {
    'state': {'type': 'string', 'enum': ['no_name', 'empty', 'invalid', 'collision', 'valid']},
    'ok': {'type': 'boolean'}, 'status': {'type': 'string'}, 'message': {'type': ['string', 'null']},
    'type_name': {'type': ['string', 'null']}, 'warning': {'type': ['string', 'null']},
    'preview': {'type': ['object', 'null'], 'properties': {
        'result_type': {'type': 'string'}, 'field_name': {'type': 'string'},
        'function_object': {'type': ['string', 'null'],
                            'description': 'null for a new expression (it is named from the id Add gives)'},
        'referenced_fields': {'type': 'array', 'items': {'type': 'string'}}}}}}
_CONSUMER = {'type': 'object', 'properties': {'kind': {'type': 'string'}, 'id': {'type': 'string'},
                                               'name': {'type': 'string'}}}
_USAGE = {'type': 'object', 'properties': {
    'consumers': {'type': 'array', 'items': _CONSUMER}, 'text': {'type': 'string'},
    'reports': {'type': 'array', 'items': {'type': 'string'}}}}

_VALUE_PARAMS = (
    Param('name', 'string', description='the expression label (its symbol in other expressions)'),
    Param('expression', 'string', description='the expression text, e.g. mag(U)*2'),
    Param('dimensions', 'string', required=False, default=DIMLESS,
          description='the declared dimensions, [M L T Θ N I J]'),
    Param('field_name', 'string', required=False, default='',
          description='the output field name; empty: from the label'),
    Param('region', 'string', required=False, default='',
          description='the region (empty: the single region of a single-region case)'))


def _stored(expression_id):
    e = rules.find(expression_id)
    if e is None:
        raise NotFound(f'no expression {expression_id!r}', id=str(expression_id))
    return e


def _check_json(state: dict) -> dict:
    return dict(state, ok=state['state'] == 'valid', status=rules.status_text(state))


def _refuse_unless_valid(cfg) -> None:
    state = rules.check(cfg)
    if state['state'] != 'valid':
        text = rules.status_text(state)
        path = 'name' if state['state'] == 'no_name' else 'expression'
        code = 'empty' if state['state'] in ('no_name', 'empty') else 'schema_refused'  # FF-0741: state = reason
        raise ValidationFailed(text, errors=[FieldError(path, code, text, reason=state['state'])])


def _values(name, expression, dimensions, field_name, region) -> dict:
    return {'name': name, 'expression': expression, 'dimensions': dimensions, 'field_name': field_name,
            'region': region}


def expressions_list() -> dict:
    return {'expressions': [rules.expression_json(e) for e in rules.expression_records()],
            'default_name': rules.default_name()}


def expression_check(name: str = '', expression: str = '', dimensions: str = DIMLESS, field_name: str = '',
                     region: str = '', id: str = '') -> dict:
    base = _stored(id) if id else rules.unsaved_configuration()
    out = _check_json(rules.check(rules.configured(base, _values(name, expression, dimensions, field_name,
                                                                 region))))
    if not id and out['preview']:
        out['preview']['function_object'] = None       # named from the id the expression gets when added
    return out


def _drawn(id):
    """VF3: the id the Add dialog drew (its preview names the function object expr_<id> from it);
    empty: a new one is drawn."""
    if not id:
        return rules.new_configuration()
    from uuid import UUID
    try:
        uid = UUID(str(id))
    except ValueError as e:
        raise ValidationFailed(f'{id!r} is not an expression id',
                               errors=[FieldError('id', 'schema_refused', str(e), reason='not_an_id')]) from e
    if rules.find(uid) is not None:
        raise ValidationFailed(f'an expression with id {id} is stored',
                               errors=[FieldError('id', 'schema_refused', 'the id is taken', reason='id_taken')])
    cfg = rules.unsaved_configuration()
    cfg.uuid = uid
    return cfg


def expression_add(name: str, expression: str, dimensions: str = DIMLESS, field_name: str = '',
                   region: str = '', id: str = '') -> dict:
    cfg = rules.configured(_drawn(id), _values(name, expression, dimensions, field_name, region))
    _refuse_unless_valid(cfg)
    rules.add(cfg)
    return rules.expression_json(_stored(cfg.uuid))


def expression_edit(id: str, name=None, expression=None, dimensions=None, field_name=None, region=None) -> dict:
    import copy
    before = copy.deepcopy(_stored(id))
    values = {k: v for k, v in _values(name, expression, dimensions, field_name, region).items() if v is not None}
    after = rules.configured(copy.deepcopy(before), values)
    _refuse_unless_valid(after)
    rules.apply_edit(before, after)
    return rules.expression_json(_stored(id))


def _consumers_json(users) -> list:
    return [{'kind': str(k), 'id': str(i), 'name': str(n)} for k, i, n, _ in users]


def expression_usage(id: str) -> dict:
    e = _stored(id)
    users = rules.consumers(e.uuid)
    text = (f'Used by: {rules.consumers_text(users)}' if users
            else 'Not used by any report, monitor or expression.')
    return {'consumers': _consumers_json(users), 'text': text, 'reports': list(rules.report_names(e.uuid))}


def expression_remove(id: str) -> None:
    e = _stored(id)
    users = rules.remove(e.uuid)
    if users:
        raise PreconditionFailed(f'Expression "{e.name}" is used by {rules.consumers_text(users)}. '
                                 f'Remove it from those first.', reason='referenced',
                                 consumers=_consumers_json(users))


async def _materialize(id: str, times: str) -> dict:
    import time as _time
    from foamflow.services.results_api.errors import ResultsApiError
    e = _stored(id)
    names, _fp = rules.closure_fingerprint(e.uuid)
    started = _time.time()
    job = rules.materialize_start(e.uuid, times)          # a refusal at once raises (typed)
    try:
        receipt = await job.result()
    except ResultsApiError:
        raise
    except Exception as exc:  # noqa: BLE001 -- the page shows it as "✗ Type: message"
        raise ExecutionFailed(f'{type(exc).__name__}: {exc}', cause=exc) from exc
    rewritten = rules.rewritten_files(receipt, names or {}, started)
    return {'id': str(e.uuid), 'times': [str(t) for t in receipt.times],
            'files': [str(f['path']) for f in receipt.files], 'rewritten': rewritten}


def expression_materialize(id: str, times: str = 'latest'):
    return _materialize(id, times)


def operations() -> list:
    src = 'view.solution.expressions.expressions_page'
    return [
        Operation('expressions.expressions.list', FAMILY, expressions_list, (),
                  errors=('no_case', 'validation_failed'), result='object', result_schema={'type': 'object', 'properties': {
                      'expressions': {'type': 'array', 'items': _EXPRESSION},
                      'default_name': {'type': 'string', 'description': 'the name Add offers'}}},
                  description='the stored expressions in their order (the Expressions list) and the name the '
                  'Add dialog offers', source=src + '.ExpressionsPage._load'),
        Operation('expressions.expression.check', FAMILY, expression_check,
                  tuple(Param(p.name, p.type, required=False, default=p.default if not p.required else '',
                              description=p.description) for p in _VALUE_PARAMS)
                  + (Param('id', 'string', required=False, default='',
                           description='the expression being edited; empty: a new one'),),
                  result='object', result_schema=_CHECK, errors=('not_found', 'no_case', 'validation_failed'),
                  description='the Expression dialog\'s live check: the status line, whether OK is enabled '
                  'and the generated-output preview', source=src + '.ExpressionDialog._revalidate'),
        Operation('expressions.expression.add', FAMILY, expression_add, _VALUE_PARAMS + (
            Param('id', 'string', required=False, default='',
                  description='the id the Add dialog drew (its preview names the function object from it); '
                  'empty: a new id'),),
                  result='object', result_schema=_EXPRESSION, errors=('validation_failed', 'no_case', 'persistence_failed'), writes=True,
                  transaction='command',
                  description='Add of the Expressions page: store a new expression (refused as the dialog '
                  'refuses OK)', source=src + '.ExpressionsPage._addExpression'),
        Operation('expressions.expression.edit', FAMILY, expression_edit, (
            Param('id', 'string', description='the expression to change'),
            Param('name', 'string', required=False, default=None, nullable=True,
                  description='new label (rename: dependant formulas follow); null keeps it'),
            Param('expression', 'string', required=False, default=None, nullable=True,
                  description='new expression text; null keeps it'),
            Param('dimensions', 'string', required=False, default=None, nullable=True,
                  description='new dimensions, [M L T Θ N I J]; null keeps them'),
            Param('field_name', 'string', required=False, default=None, nullable=True,
                  description='new output field (its consumers move with it); null keeps it'),
            Param('region', 'string', required=False, default=None, nullable=True,
                  description='new region; null keeps it')),
                  result='object', result_schema=_EXPRESSION,
                  errors=('validation_failed', 'not_found', 'conflict', 'precondition_failed', 'no_case'),
                  writes=True, transaction='layer',
                  description='Edit of the Expressions page: change an expression in one transaction '
                  '(a refusal changes nothing)', source=src + '.applyExpressionEdit'),
        Operation('expressions.expression.usage', FAMILY, expression_usage, (Param('id', 'string', description='the expression'),),
                  result='object', result_schema=_USAGE, errors=('not_found', 'no_case', 'validation_failed'),
                  description='the usage line of the selected expression: every report, monitor and '
                  'expression that consumes it', source=src + '.ExpressionsPage._updateUsage'),
        Operation('expressions.expression.remove', FAMILY, expression_remove, (Param('id', 'string', description='the expression to delete'),),
                  result='null', errors=('not_found', 'precondition_failed', 'confirm_required', 'no_case', 'persistence_failed', 'validation_failed'), writes=True, destructive=True,
                  plan_op='expressions.expression.usage', transaction='command',
                  description='Delete of the Expressions page (refused while something consumes it)',
                  source=src + '._deleteExpressionRefusingConsumers'),
        Operation('expressions.expression.materialize', FAMILY, expression_materialize, (
            Param('id', 'string', description='the expression to write as a field'),
            Param('times', 'string', required=False, default='latest', choices=rules.TIMES,
                  description='latest: the latest written time; all: every written time')),
                  result='object', result_schema={'type': 'object', 'properties': {
                      'id': {'type': 'string'}, 'times': {'type': 'array', 'items': {'type': 'string'}},
                      'files': {'type': 'array', 'items': {'type': 'string'}},
                      'rewritten': {'type': 'array', 'items': {'type': 'string'},
                                    'description': 'every field file the job wrote (the dependency closure)'}}},
                  errors=('not_found', 'precondition_failed', 'validation_failed', 'execution_failed', 'no_case'),
                  long_running=True, transaction='layer',
                  description='Materialize of the Expressions page: write the expression\'s output field '
                  '(and the fields it depends on) into the time folder(s)', source=src + '.materializeSelected'),
    ]

# Control names: the dimension spin boxes dimExponent_M, dimExponent_L,
# dimExponent_T, dimExponent_Θ, dimExponent_N, dimExponent_I, dimExponent_J are the
# seven exponents of ``dimensions`` (mass, length, time, temperature, moles,
# current, luminous intensity).
