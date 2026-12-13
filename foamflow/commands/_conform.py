# -*- coding: utf-8 -*-
"""Bring a family's operations to the command-layer conventions at
registration (API_CONVENTIONS.md 3 and 4; shape decisions 2026-11-18).

``conform(ops)`` returns the operations with:

* numbers -- every ``number`` / ``integer`` parameter (and every array
  parameter whose items are numbers: a point, a direction, a colour) takes a
  JSON number **or** text that parses as a finite number. The parameter's
  schema says so (``oneOf`` number, string); the text is turned into the
  number before the operation's own checks run. Text that is not a finite
  number is refused ``not_a_number``; a fraction for an integer
  ``not_an_integer``; a boolean ``wrong_type``. A batch-parameter reference
  (``$name``) is not accepted by these presentation fields (``not_a_number``).
* one error vocabulary -- a field code outside ``errors.FIELD_CODES`` raised
  by the operation (or by the window's provider it calls) is mapped onto the
  vocabulary; the original code is kept in the field's ``rule`` key. A file
  that cannot be written or read is ``execution_failed`` reason ``os_error``
  with ``details.path``: an ``OSError`` never escapes as ``internal_error``,
  and the older reasons ``not_written`` / ``export_failed`` (a file write)
  become ``os_error`` (the older reason is kept in ``details.source_reason``).

The wrapper keeps the operation's coroutine / job behaviour: an awaitable
result is awaited inside a coroutine that applies the same mapping.
"""
from __future__ import annotations

import dataclasses
import functools
import inspect
import math
from typing import Iterable

from .errors import FIELD_CODES, ExecutionFailed, FieldError, ValidationFailed
from .operations import Operation, Param

#: field codes seen in these families (and their providers) -> the vocabulary
FIELD_CODE_MAP = {
    'required': 'missing',
    'invalid': 'schema_refused',
    'refused': 'schema_refused',
    'unreadable': 'schema_refused',
    'invalid_choice': 'not_a_choice',
    'not_in_choices': 'not_a_choice',
    'choice': 'not_a_choice',
    'enum': 'not_a_choice',
    'wrong_kind': 'not_a_choice',
    'same_graphic': 'not_a_choice',
    'not_a_plane': 'not_a_choice',
    'no_directory': 'not_a_choice',
    'type': 'wrong_type',
    'not_a_string': 'wrong_type',
    'not_a_text': 'wrong_type',
    'not_text': 'wrong_type',
    'range': 'out_of_range',
    'negative': 'out_of_range',
    'not_a_float': 'not_a_number',
    'invalid_number': 'not_a_number',
    'empty_name': 'empty',
    'unknown_option': 'unknown_field',
    'unknown_key': 'unknown_field',
    'not_offered': 'not_applicable',
    'not_editable': 'read_only',
    'conflict': 'schema_refused',       # "give a or b, not both": a two-field rule (cross_field when it lands)
}
FILE_REASONS = ('not_written', 'export_failed')

_NUMBER_TEXT = {'type': 'string', 'description': 'a number as text (checked to be a finite number)'}


# --------------------------------------------------------------------------- numbers
def _numeric_items(p: Param) -> bool:
    """An array parameter whose items are numbers (a point, a direction, a colour)."""
    if p.type != 'array':
        return False
    items = (p.schema or {}).get('items') if isinstance(p.schema, dict) else None
    if isinstance(items, dict) and items.get('type') == 'number':
        return True
    d = (p.description or '').lower()
    return d.startswith('three numbers') or 'rgb 0-1' in d


def _bad(field: str, code: str, message: str) -> ValidationFailed:
    return ValidationFailed(errors=[FieldError(field, code, message)])


def to_number(value, field: str, integer: bool = False):
    """``value`` (a JSON number or its text) as a number; refusals as the
    conventions say (``wrong_type``, ``not_a_number``, ``not_an_integer``)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise _bad(field, 'wrong_type', f'{field}: a boolean is not a number')
    if isinstance(value, str):
        text = value.strip()
        try:
            number = float(text)
        except ValueError:
            raise _bad(field, 'not_a_number', f'{field}: {value!r} is not a number') from None
        if not math.isfinite(number):
            raise _bad(field, 'not_a_number', f'{field}: {value!r} is not a finite number')
        if integer:
            if not number.is_integer():
                raise _bad(field, 'not_an_integer', f'{field}: {value!r} is not an integer')
            return int(number)
        return int(text) if _is_int_text(text) else number
    if isinstance(value, (int, float)):
        if integer and isinstance(value, float):
            if not math.isfinite(value) or not value.is_integer():
                raise _bad(field, 'not_an_integer', f'{field}: {value!r} is not an integer')
            return int(value)
        return value
    raise _bad(field, 'wrong_type', f'{field}: expected a number or its text, got {type(value).__name__}')


def _is_int_text(text: str) -> bool:
    body = text[1:] if text[:1] in '+-' else text
    return body.isdigit()


def _number_param(p: Param) -> Param:
    base = {'type': p.type}
    if isinstance(p.schema, dict):
        base.update({k: v for k, v in p.schema.items() if k not in ('type', 'description')})
    alts = [base, _NUMBER_TEXT] + ([{'type': 'null'}] if p.nullable else [])
    schema = {'oneOf': alts}
    if p.description:
        schema['description'] = p.description
    return dataclasses.replace(p, type='any', schema=schema)


def _items_param(p: Param) -> Param:
    schema = dict(p.schema) if isinstance(p.schema, dict) else {'type': ['array', 'null'] if p.nullable
                                                                 else 'array'}
    schema['items'] = {'oneOf': [{'type': 'number'}, _NUMBER_TEXT]}
    if p.description and 'description' not in schema:
        schema['description'] = p.description
    return dataclasses.replace(p, schema=schema)


def _convert(kwargs: dict, scalars: dict, arrays: tuple) -> dict:
    out = dict(kwargs)
    for name, (integer, nullable) in scalars.items():
        if name in out:
            if out[name] is None and not nullable:
                raise _bad(name, 'wrong_type', f'{name}: null is not allowed')
            out[name] = to_number(out[name], name, integer)
    for name in arrays:
        value = out.get(name)
        if isinstance(value, (list, tuple)):
            out[name] = [_item(v) for v in value]
    return out


def _item(value):
    """A number-array item: its text as the number; text that is no finite
    number is left as it is, so that the operation's own check refuses it
    with its own words (the window's text)."""
    if not isinstance(value, str):
        return value
    try:
        return to_number(value, '')
    except ValidationFailed:
        return value


# --------------------------------------------------------------------------- errors
def normalise(exc: BaseException) -> BaseException:
    """The same refusal in the vocabulary (the object itself when it fits)."""
    if isinstance(exc, ValidationFailed):
        changed = False
        for err in exc.errors:
            code = err.get('code')
            if code and code not in FIELD_CODES:
                err.setdefault('rule', code)
                err['code'] = FIELD_CODE_MAP.get(code, 'schema_refused')
                changed = True
        if changed:
            exc.details['errors'] = [dict(e) for e in exc.errors]
        return exc
    if isinstance(exc, ExecutionFailed):
        reason = exc.details.get('reason')
        cause = getattr(exc, 'cause', None)
        if reason in FILE_REASONS and (isinstance(cause, OSError) or (cause is None and reason == 'not_written')):
            exc.details['source_reason'] = reason
            exc.details['reason'] = 'os_error'
            if not exc.details.get('path') and isinstance(cause, OSError) and cause.filename is not None:
                exc.details['path'] = str(cause.filename)
        return exc
    if isinstance(exc, OSError):
        path = exc.filename if exc.filename is not None else ''
        out = ExecutionFailed(f'{exc}', cause=exc, reason='os_error', path=str(path),
                              exception=type(exc).__name__)
        return out
    return exc


async def _awaited(awaitable):
    try:
        return await awaitable
    except Exception as exc:          # noqa: BLE001 - mapped, then raised again
        out = normalise(exc)
        if out is exc:
            raise
        raise out from exc


def _wrap(op: Operation, scalars: dict, arrays: tuple):
    fn = op.fn

    @functools.wraps(fn)
    def wrapper(**kwargs):
        try:
            value = fn(**_convert(kwargs, scalars, arrays))
        except Exception as exc:          # noqa: BLE001 - mapped, then raised again
            out = normalise(exc)
            if out is exc:
                raise
            raise out from exc
        if inspect.isawaitable(value):
            return _awaited(value)
        return value
    return wrapper


def conform_one(op: Operation) -> Operation:
    scalars, arrays, params = {}, [], []
    for p in op.params:
        if p.type in ('number', 'integer') and not p.choices:
            scalars[p.name] = (p.type == 'integer', p.nullable)
            params.append(_number_param(p))
        elif _numeric_items(p):
            arrays.append(p.name)
            params.append(_items_param(p))
        else:
            params.append(p)
    return dataclasses.replace(op, params=tuple(params), fn=_wrap(op, scalars, tuple(arrays)))


def conform(ops: Iterable[Operation]) -> list:
    return [conform_one(op) for op in ops]


__all__ = ['conform', 'conform_one', 'normalise', 'to_number', 'FIELD_CODE_MAP', 'FILE_REASONS']
