# -*- coding: utf-8 -*-
"""Rules of the User Functions group (``solution/expressions/function_editor.py``):
the one-line definition syntax and the saves through ``results().expressions``
(EXP-14..17). No widget here; the group and its dialog call these, and so do
the ``expressions.function*`` operations.

Definition syntax (one line)::

    twice(x) = 2*x
    speedSq(v: vector) = mag(v)*mag(v)
    scaled(a: scalar [0 1 -1 0 0 0 0], k) = a*k

A parameter is ``name``, ``name: type`` or ``name: type [dims]``; the type is
``scalar`` (default) or ``vector``.
"""
from __future__ import annotations

import re

_DEF = re.compile(r'^\s*([A-Za-z_]\w*)\s*\(([^()]*)\)\s*=\s*(.+?)\s*$', re.S)
_PARAM = re.compile(r'^\s*([A-Za-z_]\w*)\s*(?::\s*([A-Za-z]+)\s*(\[[^\]]*\])?)?\s*$')

RESULT_TYPES = ('scalar', 'vector')


class DefinitionSyntaxError(ValueError):
    """The one-line definition is not ``name(args) = expression``."""

    def __init__(self, message, path='definition'):
        super().__init__(message)
        self.path = path


def parse_definition(text: str) -> dict:
    """``name(args) = body`` -> the EXP-14 spec keys name / params / body."""
    m = _DEF.match(text or '')
    if not m:
        raise DefinitionSyntaxError('Write the function as name(args) = expression, e.g. twice(x) = 2*x')
    name, args, body = m.group(1), m.group(2).strip(), m.group(3)
    params = []
    if args:
        for i, raw in enumerate(args.split(',')):
            pm = _PARAM.match(raw)
            if not pm:
                raise DefinitionSyntaxError(
                    f'Parameter {i + 1} ({raw.strip() or "empty"}) must be name, name: type or name: type [dims]',
                    path=f'params[{i}]')
            p = {'name': pm.group(1), 'type': (pm.group(2) or 'scalar').lower()}
            if pm.group(3):
                p['dims'] = pm.group(3)
            params.append(p)
    return {'name': name, 'params': params, 'body': body}


def format_definition(record) -> str:
    """A FunctionRecord (or EXP-14 spec) back to its one-line definition."""
    get = (lambda k: record[k]) if isinstance(record, dict) else (lambda k: getattr(record, k))
    args = []
    for p in get('params'):
        a = p['name']
        if p.get('type', 'scalar') != 'scalar' or p.get('dims'):
            a += f": {p.get('type', 'scalar')}"
        if p.get('dims'):
            a += f" {p['dims']}"
        args.append(a)
    return f"{get('name')}({', '.join(args)}) = {get('body')}"


def describe_refusal(exc) -> str:
    """One inline line for an API refusal: ``[code] path: message``."""
    errors = getattr(exc, 'errors', None) or [
        {'path': getattr(exc, 'details', {}).get('path', ''), 'code': getattr(exc, 'code', ''),
         'message': getattr(exc, 'message', str(exc))}]
    parts = []
    for e in errors:
        where = f"{e.get('path')}: " if e.get('path') else ''
        parts.append(f"[{e.get('code') or type(exc).__name__}] {where}{e.get('message') or ''}")
    return '; '.join(parts)


def api():
    from foamflow.services.results_api import results
    return results().expressions


def spec_from(values: dict) -> dict:
    """The dialog's values (definition, result_type, result_dims, description)
    -> the EXP-14 spec. Raises :class:`DefinitionSyntaxError`."""
    spec = parse_definition(values.get('definition', ''))
    spec['result_type'] = values.get('result_type') or 'scalar'
    spec['result_dims'] = (values.get('result_dims') or '').strip() or None
    spec['description'] = (values.get('description') or '').strip()
    return spec


def save_spec(spec: dict, record=None) -> str:
    """Define a new function (``record`` None) or replace ``record`` (its etag
    must still match); returns the function id. The API's refusals raise."""
    if record is None:
        receipt = api().define_function(spec)
    else:
        receipt = api().set_function(record.id, spec, if_match=record.etag)
    return receipt.object.id


def function_records() -> tuple:
    """The stored functions (``FunctionRecord``), in their stored order."""
    return api().functions()


def remove_function(record_id, etag=None) -> None:
    """Remove a function (refused while something calls it)."""
    api().remove_function(record_id, if_match=etag)


def list_tooltip(r) -> str:
    """The tooltip of a function in the list: its signature, then its description."""
    return r.signature + (f'\n{r.description}' if r.description else '')


def record_json(r) -> dict:
    """A ``FunctionRecord`` as a plain dict."""
    return {'id': str(r.id), 'definition': format_definition(r), 'tooltip': list_tooltip(r), 'name': r.name,
            'params': [dict(p) for p in r.params], 'body': r.body, 'result_type': r.result_type,
            'result_dims': r.result_dims, 'description': r.description, 'signature': r.signature,
            'etag': r.etag}
