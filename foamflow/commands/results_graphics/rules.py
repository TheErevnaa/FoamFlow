# -*- coding: utf-8 -*-
"""Rules of the Results graphics pages, each a function of a plain dict.

The views call them with what their widgets hold; the operations call them
with a JSON caller's values. No widget here.
"""
from __future__ import annotations

COLORMAP_KEYS = ('use_custom_range', 'custom_range_min', 'custom_range_max', 'log_scale', 'number_of_levels')


def _number(text, conv):
    try:
        return conv(str(text).strip())
    except (TypeError, ValueError):
        return None


def colormap_refusals(values: dict) -> list:
    """The colour-map dialog's input checks, in its order (first one shown).

    ``values``: use_custom_range (bool), custom_range_min / _max (text),
    log_scale (bool), number_of_levels (text)."""
    if values.get('use_custom_range'):
        low = _number(values.get('custom_range_min'), float)
        high = _number(values.get('custom_range_max'), float)
        if low is None or high is None:
            return ['Custom Range Min and Max must be numbers']
        if low >= high:
            return ['Custom Range Max should be greater than Custom Range Min']
        if values.get('log_scale') and low <= 0:
            return ['Log scale needs a Custom Range Min greater than zero']
    levels = _number(values.get('number_of_levels'), int)
    if levels is None or levels < 1:
        return ['Number of levels should be greater than 0']
    if levels > 256:
        return ['Number of levels should be less than 257']
    return []


def colormap_check(values: dict) -> list:
    from ..errors import FieldError, ValidationFailed
    if not isinstance(values, dict):
        raise ValidationFailed(errors=[FieldError('values', 'wrong_type', 'values must be an object')])
    unknown = sorted(set(values) - set(COLORMAP_KEYS))
    if unknown:
        raise ValidationFailed(errors=[FieldError(f'values.{unknown[0]}', 'unknown_field',
                                                  f'takes {", ".join(COLORMAP_KEYS)}')])
    return colormap_refusals(values)


def read_colormap_preset(path) -> tuple:
    """Import ParaView Colour Map (.json): ``(RGBPoints, Name)`` of the file's
    preset (the first of a list). Raises what reading raises (OSError,
    ValueError, KeyError, TypeError ...); the window shows "Could not read
    preset: <that>"."""
    import json
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    preset = data[0] if isinstance(data, list) else data
    rgbPoints = preset['RGBPoints']
    return rgbPoints, str(preset.get('Name', ''))
