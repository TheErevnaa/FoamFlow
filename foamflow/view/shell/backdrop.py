#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Smooth rounded edges for the shell's overlays over the VTK canvas.

Owner spec 2026-12-07 (GW.6 chrome): ``smoothRoundedEdges`` is now an adapter
over ``foamflow.view.theming.smooth_corners`` (one 6 px corner, square fill,
mask cut to every pixel the outline touches, click-through corner patches
for the fringe). The text below describes the earlier paint-under approach;
``softRoundedRegion``, ``backdropAt`` and ``paintBackdrop`` are kept for
widgets that still paint their own shape.

Over the native VTK canvas an overlay (Tools box, sheet, output chip, display
list) is a native window too, so it cannot paint transparent corners: what is
outside its QSS `border-radius` came out black, and the 1-bit mask that cut
the corners off left stair-stepped, dark-fringed edges (a pixelated round
Tools button).

`smoothRoundedEdges` fixes both. On every paint it first fills the overlay
with the colour actually behind each corner -- the live canvas gradient at
that height (read from the VTK renderer), or the window colour off the canvas
-- and then has the style redraw the QSS panel over it, so the panel's own
anti-aliased edge blends into the backdrop instead of into black. The mask
keeps only the pixels the rounded shape touches (an edge pixel the outline
crosses stays, so the anti-aliasing is not cut off).
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import QStyle, QStyleOption, QWidget

logger = logging.getLogger(__name__)


def softRoundedRegion(rect: QRect, radius: float) -> QRegion:
    """The rounded rect grown by most of a pixel: every pixel the outline
    crosses is kept, so the anti-aliased edge drawn inside it survives."""
    if radius <= 0:
        return QRegion(rect)
    path = QPainterPath()
    grow = 0.75
    path.addRoundedRect(QRectF(rect).adjusted(-grow, -grow, grow, grow),
                        radius + grow, radius + grow)
    return QRegion(path.toFillPolygon().toPolygon()).intersected(QRegion(rect))


def _canvases(window: QWidget):
    try:
        from widgets.rendering.rendering_widget import RenderingWidget
    except Exception:  # noqa: BLE001  no VTK in this process
        return []
    return [w for w in window.findChildren(RenderingWidget) if w.isVisible()]


def _rgb(values) -> QColor:
    r, g, b = (max(0.0, min(1.0, float(v))) for v in tuple(values)[:3])
    return QColor.fromRgbF(r, g, b)


def _canvasPixel(renderer, area: QRect, at: QPoint) -> Optional[QColor]:
    """What the canvas last rendered around `at` (a 3x3 mean, so a mesh line
    does not decide it alone): over the model the corner takes the model's
    colour, not the background gradient's."""
    try:
        from vtkmodules.vtkCommonCore import vtkUnsignedCharArray
        rw = renderer.GetRenderWindow()
        w, h = rw.GetSize()
        if w <= 0 or h <= 0 or area.width() <= 0 or area.height() <= 0:
            return None
        x = int((at.x() - area.left()) * w / area.width())
        y = h - 1 - int((at.y() - area.top()) * h / area.height())
        x0, x1 = max(0, x - 1), min(w - 1, x + 1)
        y0, y1 = max(0, y - 1), min(h - 1, y + 1)
        data = vtkUnsignedCharArray()
        if not rw.GetPixelData(x0, y0, x1, y1, 1, data):
            return None
        n = data.GetNumberOfTuples()
        if n <= 0 or data.GetNumberOfComponents() < 3:
            return None
        sums = [0, 0, 0]
        for i in range(n):
            for c in range(3):
                sums[c] += data.GetComponent(i, c)
        return QColor(*(int(round(v / n)) for v in sums))
    except Exception:  # noqa: BLE001  no context yet, a headless run
        logger.debug('canvas pixel not read', exc_info=True)
        return None


def backdropAt(widget: QWidget, local: QPoint) -> QColor:
    """The colour on screen behind `widget` at `local`: what the VTK canvas
    shows there (read back; else its background, whose gradient runs
    Background2 at the top to Background at the bottom), else the window's
    own background."""
    window = widget.window()
    at = widget.mapToGlobal(local)
    for canvas in _canvases(window):
        top_left = canvas.mapToGlobal(QPoint(0, 0))
        area = QRect(top_left, canvas.size())
        if not area.contains(at):
            continue
        renderer = getattr(canvas, '_renderer', None)
        if renderer is None:
            break
        seen = _canvasPixel(renderer, area, at)
        if seen is not None:
            return seen
        bottom = _rgb(renderer.GetBackground())
        if not renderer.GetGradientBackground():
            return bottom
        top = _rgb(renderer.GetBackground2())
        t = (at.y() - area.top()) / max(1, area.height() - 1)
        t = max(0.0, min(1.0, t))
        return QColor.fromRgbF(top.redF() + (bottom.redF() - top.redF()) * t,
                               top.greenF() + (bottom.greenF() - top.greenF()) * t,
                               top.blueF() + (bottom.blueF() - top.blueF()) * t)
    return window.palette().window().color()


class _CanvasWatch(QObject):
    """Repaints `widget` once a canvas render behind it has settled (not on
    every frame of a drag): what it painted from the canvas is then current."""

    def __init__(self, widget: QWidget):
        super().__init__(widget)
        self._widget = widget
        self._watched: dict = {}       # render window -> observer tag
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(120)
        self._settle.timeout.connect(widget.update)
        widget.destroyed.connect(self._unwatch)

    def watch(self) -> None:
        for canvas in _canvases(self._widget.window()):
            renderer = getattr(canvas, '_renderer', None)
            rw = renderer.GetRenderWindow() if renderer is not None else None
            if rw is None or rw in self._watched:
                continue
            self._watched[rw] = rw.AddObserver('EndEvent', self._rendered)

    def _rendered(self, *_):
        try:
            self._settle.start()
        except RuntimeError:   # the widget is gone
            pass

    def _unwatch(self, *_):
        for rw, tag in list(self._watched.items()):
            try:
                rw.RemoveObserver(tag)
            except Exception:  # noqa: BLE001
                logger.debug('render-window observer not removed', exc_info=True)
        self._watched.clear()


def paintBackdrop(painter: QPainter, widget: QWidget) -> None:
    """For a widget that paints its own rounded shape over the canvas: fill
    it, quadrant by quadrant, with what is behind each corner first."""
    try:
        watch = getattr(widget, '_backdropWatch', None)
        if watch is None:
            watch = widget._backdropWatch = _CanvasWatch(widget)
        watch.watch()
        rect = widget.rect()
        cx, cy = rect.width() // 2, rect.height() // 2
        for corner, quad in ((rect.topLeft(), QRect(0, 0, cx, cy)),
                             (rect.topRight(), QRect(cx, 0, rect.width() - cx, cy)),
                             (rect.bottomLeft(), QRect(0, cy, cx, rect.height() - cy)),
                             (rect.bottomRight(), QRect(cx, cy, rect.width() - cx,
                                                        rect.height() - cy))):
            painter.fillRect(quad, backdropAt(widget, corner))
    except Exception:  # noqa: BLE001  a paint must not raise
        logger.debug('backdrop not painted', exc_info=True)


class _EdgePainter(QObject):
    """Paints the backdrop under a native overlay's QSS panel (see module)."""

    def __init__(self, widget: QWidget, radius: Callable[[QWidget], float], ring=None):
        super().__init__(widget)
        self._widget = widget
        self._radius = radius
        self._ring = ring
        self._watch = _CanvasWatch(widget)

    def eventFilter(self, obj, event):
        try:
            kind = event.type()
            if obj is not self._widget:
                return False
            if kind == QEvent.Type.Resize:
                self.remask()
            elif kind == QEvent.Type.Paint:
                self._paintUnder(obj)
        except Exception:  # noqa: BLE001  a Qt virtual must not raise
            logger.debug('rounded edge not painted', exc_info=True)
        return False

    def remask(self) -> None:
        w = self._widget
        r = float(self._radius(w) or 0)
        key = (w.width(), w.height(), r)
        if key == getattr(self, '_masked', None):
            return               # a native setMask costs ~10 ms: only on change
        self._masked = key
        if r <= 0:
            w.clearMask()
        else:
            w.setMask(softRoundedRegion(w.rect(), r))

    def _paintUnder(self, w: QWidget) -> None:
        r = int(round(float(self._radius(w) or 0))) + 1
        if r <= 1:
            return
        self._watch.watch()
        rect = w.rect()
        p = QPainter(w)
        try:
            # each corner square gets the colour behind that corner
            for corner, sq in ((rect.topLeft(), QRect(rect.left(), rect.top(), r, r)),
                               (rect.topRight(), QRect(rect.right() - r + 1, rect.top(), r, r)),
                               (rect.bottomLeft(), QRect(rect.left(), rect.bottom() - r + 1, r, r)),
                               (rect.bottomRight(), QRect(rect.right() - r + 1, rect.bottom() - r + 1, r, r))):
                p.fillRect(sq, backdropAt(w, corner))
            opt = QStyleOption()
            opt.initFrom(w)
            w.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, opt, p, w)
            paintRing(p, rect, r - 1, self._ring(w) if self._ring is not None else ())
        finally:
            p.end()


def paintRing(p: QPainter, rect: QRect, radius: float, colours) -> None:
    """F-03: the edge of a floating panel, inside its own rectangle: one
    1 px anti-aliased rounded line per colour, outermost first."""
    if not colours:
        return
    p.save()
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(Qt.BrushStyle.NoBrush)
        box = QRectF(rect)
        for i, colour in enumerate(colours):
            inset = i + 0.5
            p.setPen(QPen(QColor(colour), 1.0))
            rr = max(0.0, float(radius) - i)
            p.drawRoundedRect(box.adjusted(inset, inset, -inset, -inset), rr, rr)
    finally:
        p.restore()


def smoothRoundedEdges(widget: QWidget, radius: Callable[[QWidget], float], ring=None,
                       *, fill='bg.elevated'):
    """Round `widget` with the one smooth 6 px corner over the native canvas
    (owner spec 2026-12-07, GW.6 chrome points 3 and 4).

    An adapter over ``theming.smooth_corners.smooth``: `radius(w)` is read on
    every resize and refresh; any value > 0 gives ``smooth_corners.RADIUS``
    on all four corners, 0 a square widget with no mask. The widget must
    fill its rectangle square in `fill` (a theme token, '#rrggbb', QColor or
    callable); the fringe is painted by the corner patches. `ring` is
    ignored: the F-03 edge ring was removed by point 4. Idempotent."""
    from foamflow.view.theming import smooth_corners

    def radii(w):
        try:
            return smooth_corners.RADIUS if float(radius(w) or 0) > 0 else 0
        except Exception:  # noqa: BLE001
            return smooth_corners.RADIUS
    del ring
    return smooth_corners.smooth(widget, radii=radii, fill=fill)
