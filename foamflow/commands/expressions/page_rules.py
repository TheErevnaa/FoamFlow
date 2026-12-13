# -*- coding: utf-8 -*-
"""Rules of the Expressions page (``solution/expressions/expressions_page.py``,
work package S4-6): the stored expressions, the Expression dialog's live check,
add / edit / delete, the usage line and Materialize. No widget here; the page
and its dialog call these, and so do the ``expressions.expression*``
operations.

Kept as the page does it:

* Add stores the dialog's values with ``ExpressionManager.addExpression``
  (the dialog only lets OK through when :func:`check` says ``valid``).
* Edit goes through ``results().expressions`` in one transaction: a rename is
  EXP-08, the other changes EXP-07 (:func:`apply_edit`).
* Delete is refused while any consumer slot (reports, monitors, expressions)
  names the expression (:func:`remove`).
* Materialize is EXP-19 for one expression at the latest or every written time.
"""
from __future__ import annotations

import copy

MATERIALIZE_TIMES = (('Latest time', 'latest'), ('All written times', 'all'))
TIMES = tuple(v for _, v in MATERIALIZE_TIMES)

# the dialog's status line per check state (the page shows them through tr())
NAME_REQUIRED = '⚠ Name is required.'
ENTER_EXPRESSION = 'Enter an expression to validate.'
INVALID_EXPRESSION = 'Invalid expression.'
VALID = '✓ Valid {0} expression.'


def _manager():
    from foamflow.base.expression.expression import ExpressionManager
    return ExpressionManager


def expression_records() -> list:
    """The stored expressions (``ExpressionConfiguration``), in stored order."""
    return _manager().getExpressions()


def find(expression_id):
    """The stored expression with this id, or None."""
    return next((e for e in expression_records() if str(e.uuid) == str(expression_id)), None)


def default_name() -> str:
    """The name a new expression is offered (``expression-N``, the first free)."""
    return _manager().newName()


def new_configuration():
    """A new expression as the Add dialog opens it (new id, free name, text ``0``)."""
    from foamflow.base.expression.expression import ExpressionConfiguration
    return ExpressionConfiguration.new()


def unsaved_configuration():
    """A new expression for a check only: no id is drawn and no name is taken."""
    from uuid import UUID
    from foamflow.base.expression.expression import ExpressionConfiguration
    return ExpressionConfiguration(UUID(int=0), '', '0')


def list_text(e) -> str:
    """One line of the page's list."""
    return f'{e.name}: {e.expressionText}'


def configured(base, values: dict):
    """A copy of ``base`` with the dialog's values (stripped): name, expression,
    dimensions, field_name, region (a key left out keeps ``base``'s)."""
    cfg = copy.copy(base)
    if 'name' in values:
        cfg.name = (values['name'] or '').strip()
    if 'expression' in values:
        cfg.expressionText = (values['expression'] or '').strip()
    if 'dimensions' in values:
        cfg.dimensions = values['dimensions']
    if 'field_name' in values:
        cfg.fieldName = (values['field_name'] or '').strip()
    if 'region' in values:
        cfg.region = (values['region'] or '').strip()
    return cfg


def validation(cfg):
    """The parser / type / dimension validation of ``cfg`` (None for an empty expression)."""
    from foamflow.base.expressions.validation import make_field_resolver, validate
    if not cfg.expressionText:
        return None
    return validate(cfg.expressionText, make_field_resolver(cfg.region), cfg.dimensions)


def check(cfg) -> dict:
    """The Expression dialog's live check of ``cfg``. ``state`` is one of
    ``no_name``, ``empty``, ``invalid``, ``collision`` (a name or output field
    already used in the region namespace) or ``valid``; only ``valid`` lets OK
    through. ``message`` is the error (invalid, collision) or None;
    ``type_name``, ``warning`` and ``preview`` are set when valid."""
    from foamflow.base.expressions.ast_model import FType
    from foamflow.openfoam.function_objects.expression_resolver import (
        expression_field_name, expression_function_name,
    )
    result = validation(cfg)
    out = {'state': '', 'message': None, 'type_name': None, 'warning': None, 'preview': None}
    if not cfg.name:
        return dict(out, state='no_name')
    if result is None:
        return dict(out, state='empty')
    if not result.ok:
        return dict(out, state='invalid', message=result.errors[0] if result.errors else None)
    type_name = {FType.SCALAR: 'scalar', FType.VECTOR: 'vector'}.get(result.result_type, str(result.result_type))
    out.update(state='valid', type_name=type_name, warning=result.warnings[0] if result.warnings else None,
               preview={'result_type': type_name, 'field_name': expression_field_name(cfg),
                        'function_object': expression_function_name(cfg),
                        'referenced_fields': list(result.referenced_fields)})
    from foamflow.base.expression.expression import checkExpressionNames
    from foamflow.base.expressions.errors import NameCollisionError
    try:
        checkExpressionNames(cfg)
    except NameCollisionError as exc:
        return dict(out, state='collision', message=str(exc), type_name=None, warning=None, preview=None)
    return out


def status_text(state: dict) -> str:
    """The dialog's status line for a :func:`check` result (untranslated)."""
    s = state['state']
    if s == 'no_name':
        return NAME_REQUIRED
    if s == 'empty':
        return ENTER_EXPRESSION
    if s in ('invalid', 'collision'):
        return '✗ ' + (state['message'] or INVALID_EXPRESSION)
    text = VALID.format(state['type_name'])
    if state['warning']:
        text += '  ' + state['warning']
    return text


def add(cfg) -> None:
    """Add of the page: store ``cfg`` as a new expression."""
    _manager().addExpression(cfg)


def apply_edit(before, after) -> None:
    """Store the dialog's ``after`` over the stored ``before`` atomically
    through results().expressions (raises ResultsApiError; nothing changes then)."""
    from foamflow.services.results_api import results
    from foamflow.services.results_api._tx import transaction
    api = results().expressions
    eid = str(before.uuid)
    patch = {}
    if after.expressionText != before.expressionText:
        patch['text'] = after.expressionText
    if after.dimensions != before.dimensions:
        patch['dimensions'] = after.dimensions
    if (after.fieldName or '') != (before.fieldName or ''):
        patch['field_name'] = after.fieldName or ''
    if (after.region or '') != (before.region or ''):
        patch['region'] = after.region or ''
    with transaction():
        if after.name != before.name:
            api.rename(eid, after.name)
        if patch:
            api.set(eid, patch)


def consumers(expression_id) -> list:
    """(kind, id, name, slot) of every consumer of the expression, the report slots included."""
    from foamflow.base.expression.expression import expressionReferences
    from foamflow.services.results_api.expressions import _ensure_consumer_slots
    _ensure_consumer_slots()
    return list(expressionReferences(expression_id))


def consumers_text(users) -> str:
    return ', '.join(f'{kind} "{name}"' for kind, _, name, _ in users)


def remove(expression_id) -> list:
    """Delete of the page: remove the expression unless something consumes it.
    Returns the consumers that refused it ([] when it was removed)."""
    from foamflow.base.expression.expression import removeExpressionChecked
    from foamflow.base.expressions.errors import DependencyError
    users = consumers(expression_id)
    if users:
        return users
    try:
        removeExpressionChecked(expression_id)
    except DependencyError:
        return consumers(expression_id)
    return []


def report_names(expression_id) -> list:
    """Names of saved reports (both stores) referencing the expression."""
    from foamflow.services.results_api._expression_refs import report_names as names
    return names(expression_id)


def materialize_start(expression_id, times: str):
    """Start EXP-19 for one expression (``times`` latest / all): the Results job
    (raises ResultsApiError when refused at once)."""
    from foamflow.services.results_api import results
    return results().expressions.materialize([str(expression_id)], times=times)


def closure_fingerprint(eid):
    """{expression id: (name, field name)} of the dependency closure and the
    sorted (id, etag) fingerprint, or (None, None) for a removed or broken one."""
    from foamflow.services.results_api import results
    try:
        api = results().expressions
        graph = api.dependency_graph([str(eid)])
        tags, names = [], {}
        for nid, node in sorted(graph['nodes'].items()):
            if node.get('kind') == 'function':
                tags.append((nid, api.function(nid).etag))
            else:
                rec = api.get(nid)
                tags.append((nid, rec.etag))
                names[nid] = (rec.name, rec.field_name or rec.name)
        return names, tuple(tags)
    except Exception:  # noqa: BLE001 -- a removed/broken expression has no fingerprint
        return None, None


def rewritten_files(receipt, closure_names: dict, started: float) -> list:
    """The field files a Materialize job wrote: the receipt's, plus each closure
    expression's file in the same time folders written since ``started``."""
    from pathlib import Path
    paths = {str(f['path']) for f in receipt.files}
    for f in receipt.files:
        tdir = Path(str(f['path'])).parent
        for _name, field in closure_names.values():
            p = tdir / field
            try:
                if p.is_file() and p.stat().st_mtime >= started - 1.0:
                    paths.add(str(p))
            except OSError:
                pass
    return sorted(paths)


def expression_json(e) -> dict:
    """An ``ExpressionConfiguration`` as a plain dict, with its list line."""
    return {'id': str(e.uuid), 'name': e.name, 'expression': e.expressionText, 'dimensions': e.dimensions,
            'field_name': e.fieldName or '', 'region': e.region or '', 'text': list_text(e)}
