#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""UI2 A7 (PKG-11, UI-E-007): legend position presets.

A preset is an orientation plus the legend's box as fractions of the viewport
(x, y of the lower-left corner, width, height; the keys ``colormap.x/y/w/h`` and
``colormap.orientation``).  The numeric fields stay; a preset only fills them in.
"""
from __future__ import annotations

# name -> (label, orientation, (x, y, w, h))
PRESETS = {
    'bottom': ('Bottom', 'horizontal', (0.35, 0.03, 0.30, 0.10)),
    'right': ('Right', 'vertical', (0.88, 0.15, 0.08, 0.70)),
    'top': ('Top', 'horizontal', (0.35, 0.87, 0.30, 0.10)),
    'left': ('Left', 'vertical', (0.02, 0.15, 0.08, 0.70)),
}
ORDER = ('bottom', 'right', 'top', 'left')


def presetBox(name: str):
    """(orientation, (x, y, w, h)) of preset ``name``; KeyError when unknown."""
    _label, orientation, box = PRESETS[name]
    return orientation, box


def applyPreset(name: str, orientation, x, y, w, h) -> bool:
    """Fill the orientation combo and the four spin boxes of a dialog / editor."""
    if name not in PRESETS:
        return False
    which, (px, py, pw, ph) = presetBox(name)
    index = orientation.findData(which)
    if index >= 0:
        orientation.setCurrentIndex(index)
    x.setValue(px)
    y.setValue(py)
    w.setValue(pw)
    h.setValue(ph)
    return True


def nearestPreset(x: float, y: float, w: float, h: float) -> str | None:
    """The preset a legend box matches (within 2 %), else None (a dragged place)."""
    for name, (_label, _orientation, box) in PRESETS.items():
        if all(abs(a - b) <= 0.02 for a, b in zip((x, y, w, h), box)):
            return name
    return None
