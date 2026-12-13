#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Where the Results legends go and what colour their text is (GH RT, T4).

`VisualReportView._restackScalarBars` used to force every legend, the primary
one included, to a horizontal bar at x = 0.20 + 0.27 * column in whole-canvas
fractions.  That threw away a stored orientation and position (Colour >
Legend > Orientation / Position / Place x, y, or a dragged bar), and put the
bar under a floating sheet when one covered the left of the canvas.

This module holds the rules, Qt-free so they can be tested alone:

* `isUserPlaced` / `storedPlacement`: a primary legend with a stored position
  (``colormap.x``, the convention `ScalarBarWidget.storedFractions` and
  `keepLegendClear` already use) or a vertical orientation keeps it.
* `stackSlots`: the automatic bars, stacked from the bottom left of CLEAR
  (`viewport_framing.clearInViewport`), right of the axis triad, around any
  rectangle to avoid.  With no CLEAR (Classic) it is the old layout.
* `textColourFor`: dark text on a light background, light text on a dark one,
  both taken from the theme files' ``text.primary``.
"""
from __future__ import annotations

import logging
from functools import lru_cache
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

TRIAD = 0.18            # scene.showOrientationAxes: viewport 0..0.18 (R5-SCN-04)
MARGIN = 0.02
BAR_W, BAR_H = 0.26, 0.085
STEP_X, STEP_Y = 0.27, 0.115
ROWS = 7

# _updateLookupTable's defaults per orientation: (x, y, w, h)
DEFAULTS = {'vertical': (0.88, 0.15, 0.08, 0.7), 'horizontal': (0.35, 0.03, 0.3, 0.1)}


def _float(options, key, default) -> float:
    try:
        return float(options.get(key, default))
    except (TypeError, ValueError):
        return float(default)


def orientationOf(options) -> str:
    value = str((options or {}).get('colormap.orientation', 'horizontal') or 'horizontal')
    return 'vertical' if value == 'vertical' else 'horizontal'


def isUserPlaced(options) -> bool:
    """True when the primary legend has a placement of its own to keep."""
    options = options or {}
    return 'colormap.x' in options or orientationOf(options) == 'vertical'


def storedPlacement(options) -> tuple[str, float, float, float, float]:
    """(orientation, x, y, w, h) from the stored options, with the defaults
    `_updateLookupTable` has always used."""
    options = options or {}
    orientation = orientationOf(options)
    dx, dy, dw, dh = DEFAULTS[orientation]
    return (orientation, _float(options, 'colormap.x', dx), _float(options, 'colormap.y', dy),
            _float(options, 'colormap.w', dw), _float(options, 'colormap.h', dh))


def clearFractions() -> Optional[tuple[float, float, float, float]]:
    """CLEAR as (left, bottom, right, top) fractions of the viewport, VTK
    style (origin bottom left); None when there is no CLEAR (Classic)."""
    try:
        from foamflow.view.results.graphics import viewport_framing
        rects = viewport_framing.clearRects()
    except Exception:   # noqa: BLE001 - no framing means the old layout
        logger.debug('legend layout: no clear rectangle', exc_info=True)
        return None
    if rects is None:
        return None
    clear, viewport = rects
    if viewport.w <= 0 or viewport.h <= 0:
        return None

    def clamp(v):
        return min(1.0, max(0.0, v))
    left = clamp((clear.x - viewport.x) / viewport.w)
    right = clamp((clear.x - viewport.x + clear.w) / viewport.w)
    top = clamp(1.0 - (clear.y - viewport.y) / viewport.h)
    bottom = clamp(1.0 - (clear.y - viewport.y + clear.h) / viewport.h)
    if right - left < 0.05 or top - bottom < 0.05:
        return None
    return left, bottom, right, top


def _overlaps(a, b) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def stackSlots(count: int, clear=None, avoid: Iterable = ()) -> list[tuple[float, float, float, float]]:
    """(x, y, w, h) for ``count`` horizontal bars.

    Column-major from the bottom left of ``clear`` (left, bottom, right, top),
    right of the axis triad; a slot that overlaps a rectangle in ``avoid`` is
    skipped.  ``clear`` None and nothing to avoid gives the old layout
    (x = 0.20 + 0.27 * column, y = 0.02 + 0.115 * row, 7 per column)."""
    left, bottom, right, top = clear if clear is not None else (0.0, 0.0, 1.0, 1.0)
    x0 = max(TRIAD + MARGIN, left + MARGIN)
    y0 = max(MARGIN, bottom + MARGIN)
    width = BAR_W if clear is None else max(0.10, min(BAR_W, right - MARGIN - x0))
    stepX = width + (STEP_X - BAR_W)
    rows = max(1, min(ROWS, int((top - y0 - BAR_H) / STEP_Y + 1e-9) + 1))
    avoid = [tuple(r) for r in avoid]
    out = []
    index = 0
    while len(out) < count and index < count + 8 * ROWS:   # bounded: avoid holds a few rects
        column, row = divmod(index, rows)
        slot = (x0 + stepX * column, y0 + STEP_Y * row, width, BAR_H)
        index += 1
        if any(_overlaps(slot, r) for r in avoid):
            continue
        out.append(slot)
    return out


@lru_cache(maxsize=4)
def _themeText(name: str) -> Optional[tuple[float, float, float]]:
    try:
        from foamflow.view.theming.tokens import TokenSet
        value = TokenSet.load(name).color('text.primary').lstrip('#')
        return tuple(int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except Exception:   # noqa: BLE001 - no theme file: leave the text as it is
        logger.debug('legend text colour: theme %s unreadable', name, exc_info=True)
        return None


def textColourFor(background) -> Optional[tuple[float, float, float]]:
    """The theme's text colour that reads on ``background`` (r, g, b in 0..1):
    the light theme's text.primary on a light background, the dark theme's on
    a dark one."""
    try:
        r, g, b = (float(c) for c in tuple(background)[:3])
    except (TypeError, ValueError):
        return None
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return _themeText('light' if luminance >= 0.5 else 'dark')
