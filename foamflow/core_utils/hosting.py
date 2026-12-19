# -*- coding: utf-8 -*-
"""Is FoamFlow shown inside an Erevnaa.AI tab? (Erevnaa handover "one tab
behaviour", 2026-12-19.)

Erevnaa.AI starts every app it hosts with

* ``EREVNAA_HOSTED`` (``Erevnaa.AI``): the window goes into a tab, so the
  window keeps only maximise/restore (the tab has its own close, and
  minimise means nothing inside a tab), never minimises itself, starts
  neither minimised nor maximised and leaves the saved standalone geometry
  alone;
* ``EREVNAA_HOST_RECT`` (``x,y,w,h``): the tab on the screen, in physical
  pixels as ``GetWindowRect`` gives them; empty while the tab is not laid
  out yet. The start-up splash is centred on it.

This is not ``coredb.project_folder.hosted()``, which reads
``FOAMFLOW_HOST_WINDOW_FILE`` (1.1.2: a host keeps a record of the pid of the
window it shows) and is left as it is. Without ``EREVNAA_HOSTED`` nothing in
FoamFlow changes.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional, Sequence

HOSTED_VARIABLE = 'EREVNAA_HOSTED'
HOST_RECT_VARIABLE = 'EREVNAA_HOST_RECT'

Rect = tuple[int, int, int, int]


def isHosted(environ: Optional[Mapping[str, str]] = None) -> bool:
    """``EREVNAA_HOSTED`` is set to something other than blanks."""
    env = os.environ if environ is None else environ
    return bool(str(env.get(HOSTED_VARIABLE, '') or '').strip())


def parseRect(text) -> Optional[Rect]:
    """``'x,y,w,h'`` (integers, w and h above 0) as a tuple; None for an
    empty or malformed value."""
    parts = [p.strip() for p in str(text or '').split(',')]
    if len(parts) != 4:
        return None
    try:
        x, y, w, h = (int(float(p)) for p in parts)
    except ValueError:
        return None
    if w <= 0 or h <= 0:
        return None
    return x, y, w, h


def hostRect(environ: Optional[Mapping[str, str]] = None) -> Optional[Rect]:
    """The tab's rectangle in physical screen pixels, or None (not hosted,
    not set, empty or malformed)."""
    env = os.environ if environ is None else environ
    if not isHosted(env):
        return None
    return parseRect(env.get(HOST_RECT_VARIABLE, ''))


# --- physical -> Qt logical pixels (pure; Qt screens passed in) --------------

def _screenPhysical(origin: tuple[int, int], size: tuple[int, int], dpr: float) -> Rect:
    """Qt keeps a screen's top-left corner at its physical position and scales
    the size by the device-pixel ratio."""
    return origin[0], origin[1], int(round(size[0] * dpr)), int(round(size[1] * dpr))


def _overlap(a: Rect, b: Rect) -> int:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


def screenIndexFor(physical: Rect, screens: Sequence[tuple[tuple[int, int], tuple[int, int], float]]
                   ) -> Optional[int]:
    """The screen (``(logical origin, logical size, dpr)`` each) holding most
    of *physical*; None when it is on none of them."""
    best, index = 0, None
    for i, (origin, size, dpr) in enumerate(screens):
        area = _overlap(physical, _screenPhysical(origin, size, dpr))
        if area > best:
            best, index = area, i
    return index


def toLogical(physical: Rect, origin: tuple[int, int], dpr: float) -> Rect:
    """*physical* in the logical pixels of the screen at *origin* with
    device-pixel ratio *dpr*."""
    dpr = float(dpr or 1.0)
    x, y, w, h = physical
    ox, oy = origin
    return (int(round(ox + (x - ox) / dpr)), int(round(oy + (y - oy) / dpr)),
            int(round(w / dpr)), int(round(h / dpr)))


def centredTopLeft(area: Rect, size: tuple[int, int]) -> tuple[int, int]:
    """The top-left corner that centres a *size* box on *area*."""
    x, y, w, h = area
    return x + (w - size[0]) // 2, y + (h - size[1]) // 2


def hostAreaLogical(environ: Optional[Mapping[str, str]] = None):
    """The tab as a logical ``QRect`` and the ``QScreen`` it is on; else the
    primary screen's geometry and the primary screen. None when not hosted
    or there is no screen (offscreen platform without screens)."""
    if not isHosted(environ):
        return None
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QGuiApplication
    screens = list(QGuiApplication.screens())
    primary = QGuiApplication.primaryScreen()
    physical = hostRect(environ)
    if physical is not None and screens:
        table = [((s.geometry().x(), s.geometry().y()),
                  (s.geometry().width(), s.geometry().height()),
                  float(s.devicePixelRatio() or 1.0)) for s in screens]
        index = screenIndexFor(physical, table)
        if index is not None:
            origin, _size, dpr = table[index]
            return QRect(*toLogical(physical, origin, dpr)), screens[index]
    if primary is None:
        return None
    return primary.geometry(), primary


__all__ = ['HOSTED_VARIABLE', 'HOST_RECT_VARIABLE', 'isHosted', 'hostRect', 'parseRect',
           'screenIndexFor', 'toLogical', 'centredTopLeft', 'hostAreaLogical']
