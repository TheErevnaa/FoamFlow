# -*- coding: utf-8 -*-
"""Vectors graphic: colour-by options, legend unit and the default glyph floor (R6 VEC).

No Qt.  ``carried`` keeps the Colour-by options a surface can really draw
(R5-GFX-05: Age was offered on a steady case and drew white arrows),
``titleWithAutoUnit`` puts the field's unit into an automatic legend title
(R5-GFX-10) and ``FLOOR_FRACTION`` is the shortest default glyph as a fraction
of the longest (R5-GFX-02 / R5-SCN-01 / R5-SURF-05).
"""
from __future__ import annotations

FLOOR_FRACTION = 0.25


def carried(options, dataset):
    """``options`` ((solverName, text) pairs) whose point array ``dataset`` has;
    all of them when there is no dataset to ask."""
    if dataset is None:
        return list(options)
    data = dataset.GetPointData()
    return [(name, text) for name, text in options if data.GetArray(name) is not None]


def titleWithAutoUnit(title: str, fieldText: str, unit: str) -> str:
    """'Velocity (Magnitude)' -> 'Velocity [m/s] (Magnitude)'."""
    unit = str(unit or '').strip()
    if not unit or f'[{unit}]' in title:
        return title
    if fieldText and title.startswith(fieldText):
        return f'{fieldText} [{unit}]{title[len(fieldText):]}'
    return f'{title} [{unit}]'
