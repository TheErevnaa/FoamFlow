#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re

from PySide6.QtCore import QFile, QIODevice, QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QIconEngine, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer


class PaintedIconEngine(QIconEngine):
    """An icon drawn at the size and device pixel ratio it is asked for, so a
    125 % or 150 % screen gets a crisp icon instead of a 1x/2x (or one large)
    pixmap rescaled. `draw(painter, rect, mode, state)` paints into `rect`."""

    def __init__(self, draw):
        super().__init__()
        self._draw = draw

    def paint(self, painter, rect, mode, state):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if mode == QIcon.Mode.Disabled:
            painter.setOpacity(painter.opacity() * 0.4)
        self._draw(painter, QRectF(rect), mode, state)
        painter.restore()

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1.0)

    def scaledPixmap(self, size, mode, state, scale):
        scale = scale or 1.0
        pm = QPixmap(QSize(max(1, round(size.width() * scale)),
                           max(1, round(size.height() * scale))))
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        self.paint(painter, QRect(QPoint(0, 0), pm.size()), mode, state)
        painter.end()
        pm.setDevicePixelRatio(scale)
        return pm

    def clone(self):
        return PaintedIconEngine(self._draw)


def _fitted(box: QRectF, w: float, h: float) -> QRectF:
    """`w` x `h` scaled to fit `box`, centred (the SVG's aspect kept)."""
    if w <= 0 or h <= 0:
        return box
    k = min(box.width() / w, box.height() / h)
    return QRectF(box.x() + (box.width() - w * k) / 2,
                  box.y() + (box.height() - h * k) / 2, w * k, h * k)


def load_themed_icon(path: str, size: QSize = QSize(256, 256)) -> QIcon:
    """The SVG recoloured to the palette's ButtonText and drawn as a vector at
    whatever size the widget asks for (`size` is kept for old callers)."""
    data = _readAll(path)
    if data is None or b'<svg' not in data:
        return QIcon(path)

    color = QGuiApplication.palette().color(QPalette.ColorRole.ButtonText).name()
    text = data.decode('utf-8').replace('#000000', color).replace('#000', color)
    text = re.sub(r'<svg\b', f'<svg fill="{color}"', text, count=1)

    renderer = QSvgRenderer(text.encode('utf-8'))
    if not renderer.isValid():
        return QIcon(path)
    view = renderer.viewBoxF()
    w, h = (view.width(), view.height()) if not view.isEmpty() else (
        renderer.defaultSize().width(), renderer.defaultSize().height())

    def draw(painter, rect, _mode, _state):
        renderer.render(painter, _fitted(rect, w, h))

    return QIcon(PaintedIconEngine(draw))


def _readAll(path: str) -> bytes | None:
    f = QFile(path)
    if not f.open(QIODevice.OpenModeFlag.ReadOnly):
        return None
    try:
        return bytes(f.readAll().data())
    finally:
        f.close()
