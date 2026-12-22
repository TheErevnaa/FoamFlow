# -*- coding: utf-8 -*-
"""Numbers that come from the mouse (a dragged handle, a clicked point), written as long as they are exact.

A pixel of the view is about a thousandth of the model, so a dragged ``9.72793526322`` says more than it knows and does
not fit its box. The places kept follow the size of what is shown, never the size of the number: a small model far
from the origin keeps its millimetres."""
from __future__ import annotations

import math

_PARTS = 6          # one millionth of the model


def places(bounds):
    """Decimal places for a position in ``bounds``; None when the size is not known."""
    try:
        size = math.sqrt(sum((float(bounds[i + 1]) - float(bounds[i])) ** 2 for i in (0, 2, 4)))
    except (TypeError, ValueError, IndexError):
        return None
    if not math.isfinite(size) or size <= 0:
        return None
    return _PARTS - 1 - math.floor(math.log10(size))


def shortNumber(value, digits):
    return float(value) if digits is None else round(float(value), digits)


def shortPoint(point, bounds) -> tuple:
    digits = places(bounds)
    return tuple(shortNumber(v, digits) for v in point)


def shortPayload(kind, payload, bounds) -> tuple:
    """What a handle of ``kind`` reports: positions by the size of the model, a normal to six places."""
    if kind in ('plane', 'disk'):
        return (shortPoint(payload[0], bounds), tuple(round(float(v), 6) for v in payload[1])) + tuple(payload[2:])
    if kind == 'sphere':
        return shortPoint(payload[0], bounds), shortNumber(payload[1], places(bounds)) or float(payload[1])
    return tuple(shortPoint(p, bounds) for p in payload)
