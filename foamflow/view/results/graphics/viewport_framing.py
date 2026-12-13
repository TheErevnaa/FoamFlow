#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Viewport framing (WP-34, R-4): centre and fit the model in CLEAR.

`vtkRenderer.ResetCamera()` fits the bounds to the whole renderer, so a
floating sheet or toolbox over part of the canvas hides part of the model.
`ViewportFraming` fits the bounds to the CLEAR rectangle instead and shifts the
projection with `vtkCamera.SetWindowCenter`, which leaves the renderer viewport
(and therefore the background fill and picking) untouched.

Qt-free: only vtk and `foamflow.view.shell.interfaces.Rect` are used, so it can
be tested with an off-screen render window.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Callable, Optional

from foamflow.view.shell.interfaces import Rect

logger = logging.getLogger(__name__)

# Fraction of CLEAR's smaller side the bounding sphere may fill. Slightly under
# 1 so the projected corners stay inside CLEAR after pixel rounding.
FILL_FRACTION = 0.96

_clearProvider: Optional[Callable[[], Any]] = None
_clearListeners: list = []


def setClearProvider(provider: Optional[Callable[[], Any]]) -> None:
    """Install (or remove, with None) the shell's CLEAR source.

    `provider()` returns `(clearRect, viewportRect)` (both `Rect`, window logical
    pixels) or None when no framing applies (Classic layout)."""
    global _clearProvider
    _clearProvider = provider


def addClearListener(listener: Callable[[], None]) -> None:
    """`listener()` runs whenever CLEAR moves (a panel docked, floated, minimised)."""
    _clearListeners.append(listener)


def removeClearListener(listener: Callable[[], None]) -> None:
    if listener in _clearListeners:
        _clearListeners.remove(listener)


def clearChanged() -> None:
    for listener in list(_clearListeners):
        try:
            listener()
        except Exception:
            logger.debug('clear listener failed', exc_info=True)


def clearInViewport() -> Optional[Rect]:
    """CLEAR in the viewport's own pixels, for what sits on the canvas; None as
    `clearRects`."""
    rects = clearRects()
    if rects is None:
        return None
    clear, viewport = rects
    return Rect(clear.x - viewport.x, clear.y - viewport.y, clear.w, clear.h)


def clearRects() -> Optional[tuple[Rect, Rect]]:
    """`(clear, viewport)` from the installed provider, or None.

    None means: no shell, Classic, or an unusable rectangle, so callers must
    behave exactly as before this feature existed."""
    if _clearProvider is None:
        return None
    try:
        rects = _clearProvider()
    except Exception:
        return None
    if not rects:
        return None
    clear, viewport = rects
    if clear is None or viewport is None or clear.isEmpty() or viewport.isEmpty():
        return None
    return clear, viewport


def windowCenterFor(clear: Rect, viewport: Rect) -> tuple[float, float]:
    """`SetWindowCenter` arguments that put the focal point at CLEAR's centre.

    CLEAR's offset from the viewport centre is normalised to [-1, 1] (y up).
    VTK's window centre moves the image the opposite way (measured:
    SetWindowCenter(0.5, 0.5) puts the focal point left of and below the
    centre), so both signs are negated."""
    ccx, ccy = clear.center()
    vcx, vcy = viewport.center()
    return (-2.0 * (ccx - vcx) / viewport.w, 2.0 * (ccy - vcy) / viewport.h)


class ViewportFraming:
    """Implements `interfaces.FramingService`."""

    def __init__(self, fillFraction: float = FILL_FRACTION):
        self._fill = fillFraction

    def fit(self, renderer: Any, clear: Rect, viewport: Rect) -> None:
        renderer.ResetCamera()
        camera = renderer.GetActiveCamera()
        # ResetCamera makes the bounding sphere's projection touch the smaller
        # side of the renderer; scale that to the smaller side of CLEAR.
        scale = self._fill * min(clear.w, clear.h) / float(min(viewport.w, viewport.h))
        if scale > 0.0:
            camera.Zoom(scale)  # divides parallel scale / view angle tangent
        self.recentre(renderer, clear, viewport)

    def recentre(self, renderer: Any, clear: Rect, viewport: Rect) -> None:
        cx, cy = windowCenterFor(clear, viewport)
        renderer.GetActiveCamera().SetWindowCenter(cx, cy)

    def resetForExport(self, renderer: Any):
        return _exportReset(renderer)


@contextmanager
def _exportReset(renderer: Any):
    from vtkmodules.vtkRenderingCore import vtkCamera
    camera = renderer.GetActiveCamera()
    saved = vtkCamera()
    saved.DeepCopy(camera)
    try:
        camera.SetWindowCenter(0.0, 0.0)
        renderer.ResetCamera()
        yield camera
    finally:
        camera.DeepCopy(saved)


_framing = ViewportFraming()


def framing() -> ViewportFraming:
    return _framing
