# -*- coding: utf-8 -*-
"""What the numerics windows call to save (sub-stream VF1).

The Numerical Conditions page and its four editors (scheme overrides,
advanced, per-region numerics, relaxation overrides) save through registered
operations of this family, run by the command session, so the session's
events, its run-time refusals and its transaction apply to a window's save as
they apply to a call from outside.

* ``call`` runs one operation through the session (``raw``);
* ``routed`` is true while a project is open (the operations need a case;
  without one the windows have no store to save to);
* ``writer_text`` gives a refusal the text the window's batch writer showed
  for the same store refusal (``CoreDBWriter``'s first error), so the boxes the
  windows show do not change;
* ``numerics.page.save_shown`` (registered here): the page's save of the
  values it holds. ``numerics.page.save`` takes edits as a person makes them
  and refuses an edit of a control the page hides or disables, judged edit by
  edit; the page sends its whole state (every control as it holds it, and
  what it remembers from its load), and its save stores that state through
  the same rules (``conditions_rules.save_plan`` / ``queue``) with the same
  checks and texts.

No ``foamflow.view`` import here.
"""
from __future__ import annotations

from ..errors import FieldError, ValidationFailed
from ..operations import Operation, Param
from . import conditions_rules as rules

FAMILY = 'numerics'
_PAGE_SRC = 'view.solution.numerical_conditions.numerical_conditions_page.NumericalConditionsPage'


# ----------------------------------------------------------------------------- the windows' side

def routed() -> bool:
    """A project is open: the windows save through the operations."""
    from foamflow.coredb import coredb
    return coredb.loaded()


def call(op_id: str, params: dict):
    from foamflow.commands import session
    return session().call(op_id, params, raw=True)


def writer_text(err) -> str:
    """The window's text for a refusal of its save: what ``CoreDBWriter`` showed
    for the store's exception behind it (``DBWriterError(label, ...)``), else the
    refusal's own message."""
    from foamflow.coredb.coredb import DBError, ValueException
    from foamflow.coredb.coredb_writer import DBWriterError
    errors = getattr(err, 'errors', None) or []
    first = errors[0] if errors else None
    cause = getattr(first, 'cause', None) if first is not None else getattr(err, 'cause', None)
    name = first['field'] if first is not None else None
    if isinstance(cause, ValueException) and len(cause.args) == 2:
        error, message = cause.args
        return DBWriterError(name, error, message).toMessage()
    if isinstance(cause, LookupError):
        return DBWriterError(name, DBError.REFERENCED, str(cause) or 'Invalid configuration path.').toMessage()
    if cause is not None and name:
        return DBWriterError(name, DBError.REFERENCED, str(cause) or type(cause).__name__).toMessage()
    if first is not None and first.get('message'):
        return first['message']
    return getattr(err, 'message', '') or str(err)


def page_context(ctx: dict) -> dict:
    """The page's ``_ruleContext()`` as plain JSON (sets as sorted lists)."""
    out = dict(ctx)
    for key in ('optional_schemes_stored', 'alpha_edited'):
        out[key] = sorted(out.get(key) or ())
    return out


# ----------------------------------------------------------------------------- numerics.page.save_shown

_CONTEXT_PROPS = {
    'optional_schemes_stored': {'type': 'array', 'items': {'type': 'string'},
                                'description': 'the optional scheme leaves the store held at the load'},
    'phase_pressure_offered': {'type': 'boolean'},
    'euler': {'type': 'boolean'},
    'alpha_offered': {'type': 'boolean'},
    'alpha_edited': {'type': 'array', 'items': {'type': 'string'},
                     'description': 'the alpha counts a person edited since the load'},
    'mules_auto_offered': {'type': 'boolean'},
    'mules_edited': {'type': 'boolean'},
    'mules_stored': {'type': ['boolean', 'null']},
}
_CONTEXT = {'type': 'object', 'additionalProperties': False, 'required': sorted(_CONTEXT_PROPS),
            'properties': _CONTEXT_PROPS}
_MESSAGE = {'type': 'object', 'additionalProperties': False, 'required': ['title', 'text', 'fatal'],
            'properties': {'title': {'type': 'string'}, 'text': {'type': 'string'}, 'fatal': {'type': 'boolean'}}}
_SAVED = {'type': 'object', 'additionalProperties': False, 'required': ['messages'],
          'properties': {'messages': {'type': 'array', 'items': _MESSAGE}}}
_REFUSAL_FIELDS = {'Film Residual Control': 'filmResidualControl',
                   'Multiphase Sub-Cycles per Time Step': 'multiphaseMaxIterationsPerTimeStep',
                   'Unsupported Combination': 'discretizationSchemeTime'}


def _values_schema() -> dict:
    from .conditions_ops import _VALUES
    return dict(_VALUES, required=sorted(rules.KEYS))


def _check_values(values) -> dict:
    errors = [FieldError(f'values.{k}', 'unknown_field', f'{k!r} is not a control of the page')
              for k in values if k not in rules.KEYS]
    errors += [FieldError(f'values.{k}', 'missing', 'the page sends every control') for k in rules.KEYS
               if k not in values]
    for key in rules.KEYS:
        if key not in values:
            continue
        value = values[key]
        if key in rules.BOOLEAN_KEYS:
            ok = isinstance(value, bool)
        elif key in rules.COMBOS:
            ok = value is None or isinstance(value, str)
        else:
            ok = isinstance(value, str)
        if not ok:
            errors.append(FieldError(f'values.{key}', 'wrong_type', 'the type the page holds is expected'))
    if errors:
        raise ValidationFailed(errors=errors)
    return dict(values)


def _check_context(context) -> dict:
    errors = [FieldError(f'context.{k}', 'unknown_field', f'{k!r} is not known here')
              for k in context if k not in _CONTEXT_PROPS]
    errors += [FieldError(f'context.{k}', 'missing', f'{k!r} is required') for k in _CONTEXT_PROPS
               if k not in context]
    if errors:
        raise ValidationFailed(errors=errors)
    out = dict(context)
    for key in ('optional_schemes_stored', 'alpha_edited'):
        value = out[key]
        if not isinstance(value, (list, tuple, set, frozenset)) or not all(isinstance(x, str) for x in value):
            raise ValidationFailed(errors=[FieldError(f'context.{key}', 'wrong_type', 'a list of names')])
        out[key] = set(value)
    for key in ('phase_pressure_offered', 'euler', 'alpha_offered', 'mules_auto_offered', 'mules_edited'):
        if not isinstance(out[key], bool):
            raise ValidationFailed(errors=[FieldError(f'context.{key}', 'wrong_type', 'true or false')])
    if out['mules_stored'] is not None and not isinstance(out['mules_stored'], bool):
        raise ValidationFailed(errors=[FieldError('context.mules_stored', 'wrong_type', 'true, false or null')])
    return out


def page_save_shown(values: dict, context: dict) -> dict:
    """The page's save of its whole state: the checks and messages of
    ``conditions_rules.save_plan`` in the page's order, then its items on an
    ``UnchangedValueSkippingWriter`` in this command's transaction."""
    from foamflow.coredb.unchanged_value_writer import UnchangedValueSkippingWriter
    from ..transaction import require_case
    db = require_case()
    v, ctx = _check_values(values), _check_context(context)
    plan = rules.save_plan(db, v, ctx)
    messages = [{'title': m['title'], 'text': m['text'], 'fatal': bool(m['fatal'])} for m in plan['messages']]
    if plan['refused']:
        last = messages[-1]
        field = ('values.' + _REFUSAL_FIELDS.get(last['title'], '')).rstrip('.')
        if last['title'] == 'Unsupported Combination':      # Q6: the two-control rule, as page.save
            from .conditions_ops import combination_error
            error = combination_error(field, last['text'], reason='refused')
        else:
            error = FieldError(field, 'schema_refused', last['text'], reason='refused')
        raise ValidationFailed(last['text'], errors=[error], messages=messages)
    writer = UnchangedValueSkippingWriter()
    rules.queue(writer, plan['items'])
    if writer.write() > 0:
        text = writer.firstError().toMessage()
        raise ValidationFailed(text, errors=[FieldError('values', 'schema_refused', text, reason='invalid')], messages=messages,
                               store_refused=True)
    return {'messages': messages}


def operations() -> list:
    return [
        Operation('numerics.page.save_shown', FAMILY, page_save_shown, (
            Param('values', 'object', schema=_values_schema(),
                  description='every control of the page as the page holds it, keyed as numerics.page.get '
                  'names them (texts as typed, a choice\'s item or null, booleans for tick boxes, radios and '
                  'groups); not judged edit by edit'),
            Param('context', 'object', schema=_CONTEXT,
                  description='what the page remembers from its load: the optional scheme leaves stored then, '
                  'whether phase pressure / the alpha and MULES Automatic boxes are offered, which of them a '
                  'person edited, and the MULES variant stored')),
                  result='object', result_schema=_SAVED, errors=('validation_failed',), writes=True,
                  transaction='command', refused_while_solver_runs=True,
                  description="the Numerical Conditions page's own save of the state it shows: the page's "
                  'checks in its order (a refused film residual control, sub-cycle Function1 or ddt(alpha) / '
                  'sub-cycle combination: validation_failed with code refused and every message in '
                  'details.messages, nothing written), a value the store refuses (validation_failed with the '
                  "writer's text, details.store_refused, nothing written), else the messages the page shows "
                  'and goes on after. To change controls as a person does, use numerics.page.save',
                  source=_PAGE_SRC + '.save'),
    ]


__all__ = ['routed', 'call', 'writer_text', 'page_context', 'page_save_shown', 'operations']


# ---- MRMP / FF-0841 (lane C): the page saves ONE region's multiphase block -------------------------------
# The page sends the region its Region box shows (numerics.page.get / save take the same ``region``); the
# rules then read and write that region's regions/region/multiphase/numerics. Appended so no cited line moves.
_page_save_shown_before_region = page_save_shown


def page_save_shown(values: dict, context: dict, region=None) -> dict:  # noqa: F811
    from .conditions_ops import _mp_region_scope
    with _mp_region_scope(region):
        return _page_save_shown_before_region(values, context)


page_save_shown.__wrapped__ = _page_save_shown_before_region
_operations_before_region = operations


def operations() -> list:  # noqa: F811
    import dataclasses
    from .conditions_ops import _REGION
    out = []
    for op in _operations_before_region():
        if op.id == 'numerics.page.save_shown':
            errors = tuple(op.errors) + tuple(e for e in ('not_found',) if e not in op.errors)
            op = dataclasses.replace(op, fn=page_save_shown, params=(*op.params, _REGION), errors=errors)
        out.append(op)
    return out


operations.__wrapped__ = _operations_before_region
