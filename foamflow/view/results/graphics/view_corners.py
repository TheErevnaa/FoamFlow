#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The corners of the part of the 3D view that no panel covers (R11.26, RG-69, RG-115).

The case/time stamp and the origin axes stood in the corners of the whole view, where the settings panel lies over
them. They are placed in the corners of the free area here and move with it.
"""
from __future__ import annotations

import logging
import weakref
from contextlib import contextmanager

from foamflow.base.render import capture_area
from foamflow.view.results.graphics import viewport_framing

logger = logging.getLogger(__name__)

#: corner -> x, y in the free area (0..1), horizontal, vertical justification
ANCHORS = {'top-left': (0.02, 0.97, 'Left', 'Top'), 'top-right': (0.98, 0.97, 'Right', 'Top'),
           'bottom-left': (0.02, 0.03, 'Left', 'Bottom'), 'bottom-right': (0.98, 0.03, 'Right', 'Bottom')}

_placed = weakref.WeakKeyDictionary()       # text actor -> (corner, slot, step)
_axesSide = [0.0]                           # width of the origin axes at the bottom left, part of the view
_legends = [()]                             # (left, bottom, right, top) of the legends drawn, parts of the view
_whole = [False]                            # while a picture is written the panels do not count


def freeArea() -> tuple:
    """(left, bottom, right, top) of the free area as parts of the view, y up."""
    return (None if _whole[0] else panelFreeArea()) or (0.0, 0.0, 1.0, 1.0)


def panelFreeArea(legends: bool = False):
    """The part of the view the panels leave free, also while a picture is written (the legends keep their place
    in it); None when nothing is over the view. `legends`: the area for them, see `setClearProvider`."""
    rects = viewport_framing.clearRects(legends)
    if rects is None or rects[1].w <= 0 or rects[1].h <= 0:
        return None
    clear, view = rects
    left, right = (clear.x - view.x) / view.w, (clear.right - view.x) / view.w
    bottom, top = 1.0 - (clear.bottom - view.y) / view.h, 1.0 - (clear.y - view.y) / view.h
    return tuple(min(1.0, max(0.0, v)) for v in (left, bottom, right, top))


def _filmArea():
    """What a film shows, see base/render/capture_area.py: the free part, with what lies under open options."""
    rects, area = viewport_framing.clearRects(True), panelFreeArea(True)
    return None if rects is None or area is None else (*area, rects[1].w / rects[1].h)


capture_area.setProvider(_filmArea)


def setLegendBoxes(boxes) -> None:
    """The legends now lie here; the texts in the corners keep clear of them (RG-201)."""
    boxes = tuple(tuple(round(float(v), 4) for v in box) for box in boxes)
    if boxes != _legends[0]:
        _legends[0] = boxes
        replaceAll()


def edgeBesideLegends(x0: float, x1: float, upper: bool) -> float | None:
    """The y a text between x0 and x1 must stay below (`upper`) or above because of a lying legend at that edge of
    the free area; None when there is none."""
    _left, bottom, _right, top = freeArea()
    middle, found = 0.5 * (bottom + top), []
    for l, b, r, t in _legends[0]:
        if r - l > t - b and l < x1 and r > x0 and (b >= middle if upper else t <= middle):
            found.append(b if upper else t)
    return (min(found) if upper else max(found)) if found else None


def _put(actor, corner, slot, step) -> None:
    x, y, horizontal, vertical = ANCHORS.get(corner, ANCHORS['bottom-left'])
    left, bottom, right, top = freeArea()
    half = 0.5 * (left + right)
    upper = vertical == 'Top'
    edge = edgeBesideLegends(*((left, half) if horizontal == 'Left' else (half, right)), upper)
    if edge is not None:
        part = (edge - bottom) / max(1e-6, top - bottom)
        y = min(y, part - 0.015) if upper else max(y, part + 0.015)
    y = y - slot * step if upper else y + slot * step
    x = left + x * (right - left)
    if corner == 'bottom-left':
        x += _axesSide[0]
    actor.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
    actor.SetPosition(x, bottom + y * (top - bottom))
    prop = actor.GetTextProperty()
    getattr(prop, f'SetJustificationTo{horizontal}')()
    getattr(prop, f'SetVerticalJustificationTo{vertical}')()


def place(actor, corner: str, slot: int = 0, step: float = 0.05) -> None:
    """Anchor a text in a corner of the free area; it follows when a panel opens or closes."""
    _placed[actor] = (corner, slot, step)
    _put(actor, corner, slot, step)


def replaceAll() -> None:
    for actor, where in list(_placed.items()):
        _put(actor, *where)


def axesViewport(width: float, height: float, side: float = 0.16) -> tuple:
    """The square at the bottom left of the free area where the origin axes are drawn."""
    left, bottom, right, top = freeArea()
    pixels = side * min(width * (right - left), height * (top - bottom))
    w, h = pixels / max(1.0, width), pixels / max(1.0, height)
    return left, bottom, min(1.0, left + w), min(1.0, bottom + h)


def axesSide() -> float:
    """The part of the view's width the origin axes take at the left of the free area (0: not shown)."""
    return _axesSide[0]


def setAxesSide(part: float) -> None:
    """The origin axes take this part of the view's width at the bottom left (0: not shown)."""
    if abs(part - _axesSide[0]) > 1e-6:
        _axesSide[0] = float(part)
        replaceAll()


@contextmanager
def wholeView():
    """While a picture is written the whole view is free: the texts stand in its corners."""
    before, _whole[0] = _whole[0], True
    replaceAll()
    try:
        yield
    finally:
        _whole[0] = before
        replaceAll()


viewport_framing.addClearListener(replaceAll)
