# -*- coding: utf-8 -*-
"""The JSON form of any value an operation returns.

Objects with ``to_json()`` (the Results/Setup value types) use it; other
dataclasses become dicts; enums their value; paths, decimals and uuids text;
tuples and sets lists. A non-finite float (NaN, +/-infinity) becomes ``null``,
because JSON has no such numbers (``nonfinite='text'`` keeps the older form,
its ``repr`` text such as ``'nan'``, for a caller that wants it). Anything
else becomes ``str(value)``.
"""
from __future__ import annotations

import dataclasses
import enum
import math
from decimal import Decimal
from pathlib import PurePath
from uuid import UUID

NONFINITE = ('null', 'text')


def to_jsonable(value, *, nonfinite: str = 'null'):
    if nonfinite not in NONFINITE:
        raise ValueError(f'nonfinite must be one of {NONFINITE}')
    return _convert(value, nonfinite == 'text')


def _convert(value, as_text: bool):
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        return repr(value) if as_text else None
    if isinstance(value, enum.Enum):
        return _convert(value.value, as_text)
    if isinstance(value, (PurePath, Decimal, UUID)):
        return str(value)
    to_json = getattr(value, 'to_json', None)
    if callable(to_json) and not isinstance(value, type):
        return _convert(to_json(), as_text)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _convert(getattr(value, f.name), as_text) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(k): _convert(v, as_text) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_convert(v, as_text) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_convert(v, as_text) for v in value), key=repr)
    if isinstance(value, BaseException):
        return f'{type(value).__name__}: {value}'
    return str(value)


__all__ = ['to_jsonable', 'NONFINITE']
