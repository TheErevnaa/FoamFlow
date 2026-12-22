#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""V-01: Results legends keep clear of what floats over the viewport.

The shell lays the floating settings panel, the Output pill (or floating
Output) and the floating toolbar over the 3D view. A legend at its default
place could sit under them. Before each render this module moves every
visible legend to the nearest free place, and puts it back home once the way
is clear again. A legend the user placed (the graphic's stored ``colormap.x``)
is never moved, as in `VisualReportView.keepLegendClear`.

The rectangles come from the shell's read-only `ShellController.legendAvoidRects`
(global screen pixels). Without a shell, in Classic, or in a window of its own
the list is empty and nothing moves.

Pure placement (`place`) is Qt-free and unit tested; `install(view)` wires it.
"""
from __future__ import annotations

import logging
import weakref
from typing import Iterable, Optional, Sequence

logger = logging.getLogger(__name__)

#: px left between a legend and what it avoids (design rule: 8 between floating things)
GAP = 8

#: px VTK draws the end tick labels outside the bar's box, on each side
LABEL_PAD = 32

#: (x, y, w, h) in view pixels, y down
PxRect = tuple


def _overlaps(a: PxRect, b: PxRect) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def place(home: PxRect, obstacles: Sequence[PxRect], width: float, height: float,
          gap: float = GAP) -> PxRect:
    """The free spot nearest to `home` for a box of home's size inside
    width x height, beside or above/below the obstacles; `home` when it is
    already free or when no spot is free."""
    x0, y0, w, h = home
    obstacles = [o for o in obstacles if o[2] > 0 and o[3] > 0]
    if not any(_overlaps(home, o) for o in obstacles):
        return home
    xs = {x0}
    ys = {y0}
    for ox, oy, ow, oh in obstacles:
        xs.update((ox + ow + gap, ox - gap - w))
        ys.update((oy + oh + gap, oy - gap - h))
    best, bestCost = None, None
    for x in xs:
        if x < 0 or x + w > width:
            continue
        for y in ys:
            if y < 0 or y + h > height:
                continue
            box = (x, y, w, h)
            if any(_overlaps(box, o) for o in obstacles):
                continue
            # a sideways step reads better than a jump up the view
            cost = abs(x - x0) + 2 * abs(y - y0)
            if bestCost is None or cost < bestCost:
                best, bestCost = box, cost
    return best if best is not None else home


# ---- the legends of a view --------------------------------------------------------------

class _Bar:
    """One legend: the primary scalar-bar representation or a scalar-bar actor."""

    def __init__(self, obj, isRepresentation: bool):
        self.obj = obj
        self.isRep = isRepresentation

    def key(self):
        """The VTK object's address: a fresh Python wrapper of the same bar has a new id()."""
        return getattr(self.obj, '__this__', None) or id(self.obj)

    def get(self):
        if self.isRep:
            x, y = self.obj.GetPosition()
            w, h = self.obj.GetPosition2()
        else:
            x, y = self.obj.GetPosition()
            w, h = self.obj.GetWidth(), self.obj.GetHeight()
        return x, y, w, h

    def setXY(self, x, y):
        self.obj.SetPosition(x, y)


def _legends(view) -> list:
    """The visible legends of a VisualReportView, primary first (stacking order)."""
    from foamflow.view.results.graphics import legends_on_view
    out = []
    for entry in sum(legends_on_view.entries(view), []):
        if not entry.visible():
            continue
        if entry.primary:
            # RG-170: an upright legend at its usual place moves too; only a place the user chose is kept
            if 'colormap.x' not in (getattr(entry.graphic, 'renderOptions', None) or {}):
                out.append(_Bar(entry.bar.GetScalarBarRepresentation(), True))
        else:
            out.append(_Bar(entry.bar, False))
    return out


def _avoidRects(view) -> list:
    """The shell's rectangles, plus the view's own display-control panel, in the
    rendering widget's pixels."""
    from PySide6.QtCore import QPoint
    canvas = view._view
    out = []
    window = view.window()
    getter = getattr(window, 'shellController', None)
    shell = getter() if callable(getter) else None
    rects = getattr(shell, 'legendAvoidRects', None)
    for r in (rects() if callable(rects) else []):
        p = canvas.mapFromGlobal(QPoint(r.x(), r.y()))
        out.append((p.x(), p.y(), r.width(), r.height()))
    frame = getattr(view, '_overlayFrame', None)
    if frame is not None and frame.isVisibleTo(canvas):
        g = frame.geometry()
        out.append((g.x(), g.y(), g.width(), g.height()))
    return out


def keepClear(view, obstacles: Optional[Iterable[PxRect]] = None) -> bool:
    """Move each visible legend of `view` off the obstacles (default: the shell's
    rectangles); True when a legend moved. Each legend's home is remembered, so a
    legend goes back once the way is clear, and a position set by anyone else
    becomes the new home."""
    canvas = getattr(view, '_view', None)
    if canvas is None:
        return False
    width, height = canvas.width(), canvas.height()
    if width < 50 or height < 50:
        return False
    obstacles = list(_avoidRects(view) if obstacles is None else obstacles)
    memo = view.__dict__.setdefault('_lvLegendHomes', {})
    bars = []
    for bar in _legends(view):
        x, y, w, h = bar.get()
        home, applied = memo.get(bar.key(), (None, None))
        if applied is None or abs(applied[0] - x) > 1e-6 or abs(applied[1] - y) > 1e-6:
            home = (x, y)           # placed by someone else: that is home now
        # the box plus the end labels that spill out of it
        bars.append((bar, home, (home[0] * width - LABEL_PAD, (1 - home[1] - h) * height,
                                 w * width + 2 * LABEL_PAD, h * height)))
    if not bars:
        return False
    # the legends move together, so the stack stays even; one by one only when no place takes them all
    left, top = min(b[0] for *_x, b in bars), min(b[1] for *_x, b in bars)
    stack = (left, top, max(b[0] + b[2] for *_x, b in bars) - left, max(b[1] + b[3] for *_x, b in bars) - top)
    px, py, _w, _h = place(stack, obstacles, width, height)
    together = not any(_overlaps((px, py, stack[2], stack[3]), o) for o in obstacles if o[2] > 0 and o[3] > 0)
    blocked = list(obstacles)
    moved = False
    for bar, home, box in bars:
        if together:
            nx0, ny0 = box[0] + px - left, box[1] + py - top
        else:
            nx0, ny0, _w, _h = place(box, blocked, width, height)
            blocked.append((nx0, ny0, box[2], box[3]))      # the next one avoids it
        x, y, _bw, h = bar.get()
        nx, ny = (nx0 + LABEL_PAD) / width, 1 - ny0 / height - h
        if abs(nx - x) > 1e-6 or abs(ny - y) > 1e-6:
            bar.setXY(nx, ny)
            moved = True
        memo[bar.key()] = (home, (nx, ny))
    return moved


def install(view) -> None:
    """Run `keepClear` before every render of `view`, and re-render when the shell's
    floating panels move (they move without resizing the canvas)."""
    ref = weakref.ref(view)

    def beforeRender(_caller=None, _event=None):
        v = ref()
        if v is None:
            return
        try:
            keepClear(v)
        except Exception:
            logger.debug('legend clearance failed', exc_info=True)

    def clearMoved():
        v = ref()
        if v is None:
            return
        try:
            if keepClear(v):
                v._view.refresh()
        except Exception:
            logger.debug('legend clearance failed', exc_info=True)

    view._view.renderer().AddObserver('StartEvent', beforeRender)
    from foamflow.view.results.graphics import viewport_framing
    viewport_framing.addClearListener(clearMoved)
    view.destroyed.connect(lambda *_a: viewport_framing.removeClearListener(clearMoved))
