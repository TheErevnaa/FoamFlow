#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Viewport framing (WP-34, R-4): centre and fit the model in CLEAR.

`vtkRenderer.ResetCamera()` fits the bounds to the whole renderer, so a
floating sheet or toolbar over part of the canvas hides part of the model.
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
_legendProvider: Optional[Callable[[], Any]] = None
_clearListeners: list = []


def setClearProvider(provider: Optional[Callable[[], Any]], legends: Optional[Callable[[], Any]] = None) -> None:
    """Install (or remove, with None) the shell's CLEAR source.

    `provider()` returns `(clearRect, viewportRect)` (both `Rect`, window logical
    pixels) or None when no framing applies (Classic layout). `legends` answers the
    same for the legends: without the options of a graphic, which hang from the top
    right corner and seldom reach down to them (RG-162)."""
    global _clearProvider, _legendProvider
    _clearProvider, _legendProvider = provider, legends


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


def clearRects(legends: bool = False) -> Optional[tuple[Rect, Rect]]:
    """`(clear, viewport)` from the installed provider, or None.

    None means: no shell, Classic, or an unusable rectangle, so callers must
    behave exactly as before this feature existed."""
    provider = _legendProvider if legends and _legendProvider is not None else _clearProvider
    if provider is None:
        return None
    try:
        rects = provider()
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
        from foamflow.base.render import camera_lens
        # R11.26: the camera moves, the lens stays (camera.Zoom changed the view
        # angle with every fit). The corners of the bounds fill CLEAR, so a long
        # domain is not drawn as small as the sphere around it.
        if not camera_lens.fitBounds(renderer, renderer.ComputeVisiblePropBounds(),
                                     self._fill * clear.w / viewport.w, self._fill * clear.h / viewport.h):
            renderer.ResetCamera()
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
    kept = getattr(camera, '_ffLens', None), getattr(camera, '_ffStraight', None)
    from foamflow.view.results.graphics import view_corners
    try:
        with view_corners.wholeView():
            camera.SetWindowCenter(0.0, 0.0)
            renderer.ResetCamera()
            yield camera
    finally:
        camera.DeepCopy(saved)
        camera._ffLens, camera._ffStraight = kept


_framing = ViewportFraming()


def framing() -> ViewportFraming:
    return _framing
