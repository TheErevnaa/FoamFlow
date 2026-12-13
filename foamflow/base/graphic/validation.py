#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Model-level validation of a Graphic and the inline editor's row checks.

Wave 4 GFX (API_CONTRACTS §3 seam S-MOVE "GraphicEditor.inputProblems",
GFX-04 ``graphics.validate``, product defect "Graphic.saveToCoreDB has no
validation").  Qt-widget-free and view-free, so the results API and the
GUI share ONE set of rules:

* ``graphicProblems(graphic)``: the option ranges every saved graphic must
  satisfy -- the same rules the Classic ``GraphicDialog._valid`` and
  ``ColormapDialog._valid`` refuse with a message box.  ``Graphic.saveToCoreDB``
  (overridden at the end of graphic.py) refuses to persist a graphic that
  breaks them.
* The editor-row checks (``explicitLevelsProblems``, ``clipBoundsProblems``,
  ``thresholdProblems``, ``meshQualityProblems``): moved from the closures of
  ``view/results/workspace/graphic_editor.py`` (0 register-cited lines).
* ``parseFloats`` / ``checkFloats``: moved from
  ``view/results/graphics/filters_panel.py`` (0 cited), which re-exports them.

A ``Problem`` keeps an untranslated ``template`` + ``args`` so a view can run
the template through ``tr`` and get exactly the text it showed before.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Problem:
    path: str               # the persisted address (see editor_control_map) or row name
    code: str               # stable machine code (API ValidationError.errors[].code)
    template: str           # English text with {} placeholders (translatable)
    args: tuple = field(default_factory=tuple)

    @property
    def message(self) -> str:
        return self.template.format(*self.args)

    def to_json(self) -> dict:
        return {'path': self.path, 'code': self.code, 'message': self.message}


class GraphicValidationError(ValueError):
    """A graphic was refused before it was persisted (nothing was written)."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__('; '.join(p.message for p in self.problems))


# ---------------------------------------------------------------------- #
# number parsing (moved from filters_panel, B-20)
# ---------------------------------------------------------------------- #
def parseFloats(text, count, nonZero=False):
    """Exactly ``count`` comma-separated finite numbers, else ValueError (B-20).

    ``nonZero`` also refuses the zero vector (a plane normal or projection
    direction with no direction)."""
    parts = [x.strip() for x in str(text).split(',')]
    if len(parts) != count:
        raise ValueError(f'expected {count} comma-separated numbers, got {len(parts)}')
    try:
        values = [float(x) for x in parts]
    except ValueError:
        raise ValueError('not a list of numbers') from None
    if not all(math.isfinite(v) for v in values):
        raise ValueError('numbers must be finite')
    if nonZero and not any(values):
        raise ValueError('must not be the zero vector')
    return values


def checkFloats(problems, label, text, count, nonZero=False):
    """Append ``label: reason`` to ``problems`` when ``text`` does not parse."""
    try:
        return parseFloats(text, count, nonZero)
    except ValueError as exc:
        problems.append(f'{label}: "{text}" -- {exc}')
        return None


def _number(text, conv):
    """``conv(text)`` when it is a finite number of the wanted type, else None
    (the dialogs' ``_parseNumber`` plus a finiteness check)."""
    try:
        value = conv(str(text).strip())
    except (TypeError, ValueError):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


# ---------------------------------------------------------------------- #
# Graphic option ranges (GraphicDialog._valid + ColormapDialog._valid)
# ---------------------------------------------------------------------- #
_POSITIVE_FLOATS = (
    # (attribute, dialog message)
    ('stepSize', 'Step Size should be greater than zero.'),
    ('maxLength', 'Maximum Length should be greater than zero.'),
    ('tolerance', 'Tolerance should be greater than zero.'),
    ('lineWidth', 'Line width should be greater than zero.'),
)


def graphicProblems(graphic) -> list[Problem]:
    """Every option-range problem of ``graphic`` (empty when it can be saved)."""
    out: list[Problem] = []
    add = out.append
    name = getattr(graphic, 'name', None)
    if not isinstance(name, str) or not name.strip():
        add(Problem('graphic.name', 'required', 'Graphic Name is required.'))
    if getattr(graphic, 'field', None) is None:
        add(Problem('graphic.field', 'required', 'Please select valid Color-by field'))
    if _number(getattr(graphic, 'time', None), float) is None:
        add(Problem('graphic.time', 'not_a_number', 'Time "{}" is not a number.',
                    (getattr(graphic, 'time', None),)))
    for attr, message in _POSITIVE_FLOATS:
        value = _number(getattr(graphic, attr, None), float)
        if value is None or value <= 0:
            add(Problem(f'graphic.{attr}', 'not_positive', message))
    steps = getattr(graphic, 'maxSteps', None)
    steps = steps if isinstance(steps, int) and not isinstance(steps, bool) \
        else _number(steps, int)
    if steps is None or steps <= 0:
        add(Problem('graphic.maxSteps', 'not_positive', 'Steps should be greater than zero.'))
    levels = getattr(graphic, 'numberOfLevels', None)
    levels = levels if isinstance(levels, int) and not isinstance(levels, bool) \
        else _number(levels, int)
    if levels is None or levels < 1:
        add(Problem('graphic.numberOfLevels', 'out_of_range',
                    'Number of levels should be greater than 0'))
    elif levels > 256:
        add(Problem('graphic.numberOfLevels', 'out_of_range',
                    'Number of levels should be less than 257'))
    if getattr(graphic, 'useCustomRange', False):
        lo = _number(getattr(graphic, 'customRangeMin', None), float)
        hi = _number(getattr(graphic, 'customRangeMax', None), float)
        if lo is None or hi is None:
            add(Problem('graphic.customRangeMin', 'not_a_number',
                        'Custom Range Min and Max must be numbers'))
        elif lo >= hi:
            add(Problem('graphic.customRangeMax', 'range_order',
                        'Custom Range Max should be greater than Custom Range Min'))
        elif lo <= 0 and str((getattr(graphic, 'renderOptions', None) or {}).get(
                'colormap.log', '')).lower() == 'true':
            add(Problem('graphic.customRangeMin', 'log_range',
                        'Log scale needs a Custom Range Min greater than zero'))
    if _number(getattr(graphic, 'vectorScaleFactor', None), float) is None:
        add(Problem('graphic.vectorScaleFactor', 'not_a_number',
                    'Vector scale factor "{}" is not a number.',
                    (getattr(graphic, 'vectorScaleFactor', None),)))
    numMax = getattr(graphic, 'vectorNumMax', None)
    if not isinstance(numMax, int) or isinstance(numMax, bool) or numMax < 1:
        add(Problem('graphic.vectorNumMax', 'out_of_range',
                    'Max Vectors should be at least 1.'))
    for attr in ('customMinColor', 'customMaxColor'):
        colour = getattr(graphic, attr, None)
        isValid = getattr(colour, 'isValid', None)
        if colour is None or (isValid is not None and not isValid()):
            add(Problem(f'graphic.{attr}', 'invalid_colour', 'Invalid colour.'))
    for uid, item in (getattr(graphic, 'displayItems', None) or {}).items():
        out.extend(displayItemProblems(item, f'item[{uid}]'))
    return out


def displayItemProblems(item, prefix: str = 'item') -> list[Problem]:
    out: list[Problem] = []
    opacity = _number(getattr(item, 'opacity', None), float)
    if opacity is None or not 0.0 <= opacity <= 1.0:
        out.append(Problem(f'{prefix}.opacity', 'out_of_range',
                           'Opacity must be between 0 and 1.'))
    samples = getattr(item, 'maxNumberOfSamplePoints', None)
    if not isinstance(samples, int) or isinstance(samples, bool) or samples < 1:
        out.append(Problem(f'{prefix}.maxNumberOfSamplePoints', 'out_of_range',
                           'Max sampling points must be at least 1.'))
    return out


# ---------------------------------------------------------------------- #
# Inline editor row checks (moved out of GraphicEditor's closures)
# ---------------------------------------------------------------------- #
def explicitLevelsProblems(explicit: bool, text: str) -> list[Problem]:
    """Levels "Type the level values": numbers separated by spaces/commas."""
    if not explicit:
        return []
    try:
        numbers = [float(x) for x in str(text).replace(',', ' ').split()]
    except ValueError:
        numbers = []
    if not numbers:
        return [Problem('item.properties[contour.levels]', 'not_a_number_list',
                        'Levels: "{}" -- expected numbers separated by spaces', (text,))]
    return []


def explicitLevelsValue(explicit: bool, text: str) -> str:
    """The stored ``contour.levels`` text for the row (normalised spacing)."""
    return ' '.join(str(text).replace(',', ' ').split()) if explicit else ''


def clipBoundsProblems(minLabel: str, minText: str, maxLabel: str, maxText: str):
    """(problem lines, interleaved bounds or None) for the Filters "Bounds
    min/max" rows: ``[xmin, xmax, ymin, ymax, zmin, zmax]`` (``clip.bounds``)."""
    lines: list[str] = []
    lo = checkFloats(lines, minLabel, minText, 3)
    hi = checkFloats(lines, maxLabel, maxText, 3)
    if lo is not None and hi is not None:
        return lines, [v for pair in zip(lo, hi) for v in pair]
    return lines, None


def thresholdProblems(on: bool, fieldText: str) -> list[Problem]:
    if on and not str(fieldText or '').strip():
        return [Problem('item.properties[threshold.field]', 'required',
                        'Threshold: choose the field')]
    return []


#: mesh-quality field names (mesh_quality_fields.FIELDS) with an "only bad cells" limit
MESH_QUALITY_LIMITED = ('nonOrthoAngle', 'skewness', 'aspectRatio')


def meshQualityProblems(fieldName, fieldWritten: bool, onlyBad: bool,
                        hasFilters: bool) -> list[Problem]:
    out: list[Problem] = []
    if fieldName and not fieldWritten:
        out.append(Problem('graphic.field', 'field_not_written',
                           'Colour cells by: the field "{}" is not written yet -- '
                           'Generate Mesh-Quality Fields first', (fieldName,)))
    if onlyBad and (not hasFilters or fieldName not in MESH_QUALITY_LIMITED):
        out.append(Problem('item.properties[threshold.field]', 'needs_limited_field',
                           'Only bad cells: choose non-orthogonality, skewness '
                           'or aspect ratio'))
    return out


def collectProblems(checks, custom=None) -> list[str]:
    """``GraphicEditor.inputProblems``: run every row check, then the custom
    kind's Definition checks; returns display lines."""
    problems: list[str] = []
    for check in checks:
        check(problems)
    if custom is not None:
        problems.extend(custom.inputProblems())
    return problems
