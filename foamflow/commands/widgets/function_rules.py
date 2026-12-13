# -*- coding: utf-8 -*-
"""The rules of the Function1 / Function2 editors (foamflow/view/widgets/function1_editor.py)
as plain functions: which types an editor offers, the value it hands its host, and the
refusals of ``validate()`` (OpenFOAM 13's checks, ``Function1.validate`` /
``Function2.validate``).

A Function1 or Function2 is the plain object ``{type, params, table, children}``
(``params`` {key: text}, ``table`` rows of texts, ``children`` {entry: object}), the
object the hosts' commands take. The editor drops empty params; so does
:func:`function1_from`.
"""
from __future__ import annotations

from typing import Iterable, Optional

from ..errors import FieldError, ValidationFailed

#: wrapper levels an editor nests (function1_editor.py MAX_DEPTH): the editors at depth
#: 0 and 1 may pick a wrapper type, the one at depth 2 offers plain types only
MAX_DEPTH = 2


def _bad(field: str, code: str, message: str) -> ValidationFailed:
    return ValidationFailed(errors=[FieldError(field, code, message)])


def _wrapper(t) -> bool:
    from foamflow.base.function1 import CHILD_KEYS, Function1Type
    return t in CHILD_KEYS and t != Function1Type.SCALE


def offered_function1(types: Optional[Iterable] = None, standard_units: bool = True, depth: int = 0) -> tuple:
    """The types an editor at ``depth`` offers: ``types`` (default HOSTED_TYPES) less the ones
    that refuse a unit conversion when the host's units are not standard, less the wrapper
    types at the depth limit."""
    from foamflow.base.function1 import Function1Type, HOSTED_TYPES, typesForUnits
    base = HOSTED_TYPES if types is None else tuple(Function1Type(t) for t in types)
    out = typesForUnits(base, standard_units)
    return tuple(t for t in out if not (depth >= MAX_DEPTH and _wrapper(t)))


def _texts(value, field: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise _bad(field, 'wrong_type', 'params is an object {key: text}')
    out = {}
    for k, v in value.items():
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (str, int, float)):
            raise _bad(f'{field}.{k}', 'wrong_type', 'a param is a text or a number')
        text = str(v).strip()
        if text:
            out[str(k)] = text
    return out


def _rows(value, field: str, width: Optional[int]) -> list:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise _bad(field, 'wrong_type', 'table is a list of rows')
    out = []
    for i, row in enumerate(value):
        if not isinstance(row, (list, tuple)) or (width is not None and len(row) != width):
            raise _bad(f'{field}[{i}]', 'wrong_type', f'a row is a list of {width or "some"} texts')
        texts = tuple('' if c is None else str(c).strip() for c in row)
        if any(texts):           # the editor's grid skips an empty row
            out.append(texts)
    return out


def function1_from(d, field: str = 'function1', offered: Optional[tuple] = None, standard_units: bool = True,
                   depth: int = 0):
    """A Function1 from its object; refuses a type the editor at ``depth`` does not offer."""
    from foamflow.base.function1 import CHILD_KEYS, Function1, Function1Type, childStandardUnits
    if not isinstance(d, dict):
        raise _bad(field, 'wrong_type', 'a Function1 is an object {type, params, table, children}')
    unknown = set(d) - {'type', 'params', 'table', 'children'}
    if unknown:
        raise _bad(f'{field}.{sorted(unknown)[0]}', 'unknown_field', 'not a key of a Function1 object')
    try:
        t = Function1Type(d.get('type'))
    except ValueError:
        raise _bad(f'{field}.type', 'not_a_choice', f'{d.get("type")!r} is not a Function1 type') from None
    offered = offered_function1(None, standard_units, depth) if offered is None else offered
    if t not in offered:
        raise _bad(f'{field}.type', 'not_a_choice',
                   f'{t.value} is not offered here (offered: {", ".join(o.value for o in offered)})')
    params = _texts(d.get('params'), f'{field}.params')
    table = _rows(d.get('table'), f'{field}.table', 2)
    children_in = d.get('children') or {}
    if not isinstance(children_in, dict):
        raise _bad(f'{field}.children', 'wrong_type', 'children is an object {entry: Function1}')
    keys = CHILD_KEYS.get(t, ())
    children = {}
    for key, child in children_in.items():
        if key not in keys:
            raise _bad(f'{field}.children.{key}', 'unknown_field', f'{t.value} has no entry {key}')
        if child is None:
            continue
        if t == Function1Type.SCALE:      # the editor's scale shape: a ramp or squarePulse
            from foamflow.base.function1 import RAMP_TYPES
            shapes = RAMP_TYPES
            children[key] = function1_from(child, f'{field}.children.{key}', shapes, True, MAX_DEPTH)
        else:
            sub = offered_function1(None, childStandardUnits(t, standard_units), depth + 1)
            children[key] = function1_from(child, f'{field}.children.{key}', sub,
                                           childStandardUnits(t, standard_units), depth + 1)
    return Function1(type=t, params=params, table=table, children=children)


def function2_from(d, field: str = 'function2', depth: int = 0):
    from foamflow.base.function2 import F1_CHILDREN, F2_CHILDREN, Function2, Function2Type
    if not isinstance(d, dict):
        raise _bad(field, 'wrong_type', 'a Function2 is an object {type, params, table, children}')
    unknown = set(d) - {'type', 'params', 'table', 'children'}
    if unknown:
        raise _bad(f'{field}.{sorted(unknown)[0]}', 'unknown_field', 'not a key of a Function2 object')
    try:
        t = Function2Type(d.get('type'))
    except ValueError:
        raise _bad(f'{field}.type', 'not_a_choice', f'{d.get("type")!r} is not a Function2 type') from None
    if t == Function2Type.SCALE and depth >= 1:
        raise _bad(f'{field}.type', 'not_a_choice', 'a scaled Function2 does not nest another scale')
    params = _texts(d.get('params'), f'{field}.params')
    if t == Function2Type.FUNCTION1:
        arg = params.get('argument', 'x')
        if arg not in ('x', 'y'):
            raise _bad(f'{field}.params.argument', 'not_a_choice', 'argument is x or y')
        params['argument'] = arg
    table = _rows(d.get('table'), f'{field}.table', None)
    children_in = d.get('children') or {}
    if not isinstance(children_in, dict):
        raise _bad(f'{field}.children', 'wrong_type', 'children is an object {entry: function}')
    children = {}
    for key, child in children_in.items():
        if child is None:
            continue
        if key in F1_CHILDREN.get(t, ()):
            from foamflow.base.function1 import HOSTED_TYPES
            children[key] = function1_from(child, f'{field}.children.{key}', offered_function1(HOSTED_TYPES, True, 1),
                                           True, 1)
        elif key in F2_CHILDREN.get(t, ()):
            children[key] = function2_from(child, f'{field}.children.{key}', depth + 1)
        else:
            raise _bad(f'{field}.children.{key}', 'unknown_field', f'{t.value} has no entry {key}')
    return Function2(type=t, params=params, table=table, children=children)


def as_dict(f) -> Optional[dict]:
    if f is None:
        return None
    return {'type': f.type.value, 'params': {str(k): str(v) for k, v in (f.params or {}).items()},
            'table': [[str(c) for c in r] for r in (f.table or [])],
            'children': {k: as_dict(c) for k, c in (f.children or {}).items()}}


def check_function1(function1, label: str = 'Value', standard_units: bool = True, types=None) -> dict:
    """The value the editor hands its host, and OpenFOAM 13's refusal (validation_failed,
    field ``function1``, code ``out_of_range``, the editor's message)."""
    if types is not None:
        from foamflow.base.function1 import Function1Type
        bad = [t for t in types if t not in {x.value for x in Function1Type}]
        if bad:
            raise _bad('types', 'not_a_choice', f'{bad[0]!r} is not a Function1 type')
    f = function1_from(function1, 'function1', offered_function1(types, standard_units, 0), standard_units, 0)
    try:
        f.validate(label or 'Value', standardUnits=standard_units)
    except ValueError as e:
        raise _bad('function1', 'out_of_range', str(e)) from None
    return {'function1': as_dict(f), 'openfoam': f.toOpenFOAM()}


def check_function2(function2, label: str = 'Value') -> dict:
    f = function2_from(function2, 'function2', 0)
    try:
        f.validate(label or 'Value')
    except ValueError as e:
        raise _bad('function2', 'out_of_range', str(e)) from None
    return {'function2': as_dict(f), 'openfoam': f.toOpenFOAM()}
