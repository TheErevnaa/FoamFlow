#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import Qt, QTimer, QRectF, QEvent, QCoreApplication
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QWidget


class LoadingOverlay(QWidget):
    """A semi-transparent overlay with an animated spinner, shown over its
    parent widget while a long operation (e.g. switching projects) runs.

    Parented to a host widget (typically the main window's central widget); it
    tracks the host's size and intercepts mouse events so the UI underneath
    cannot be interacted with while it is visible.
    """

    def __init__(self, parent: QWidget, text: str = None):
        super().__init__(parent)
        self._text = text or QCoreApplication.translate('LoadingOverlay', 'Loading project…')
        self._angle = 0

        # Default attributes already let the overlay receive (and so swallow)
        # mouse events; keep a styled background so it paints over its host.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._rotate)

        if parent is not None:
            parent.installEventFilter(self)
            self.setGeometry(parent.rect())

        self.hide()

    def start(self, text: str = None):
        if text is not None:
            self._text = text
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self._timer.start()

    def stop(self):
        self._timer.stop()
        self.hide()

    def _rotate(self):
        self._angle = (self._angle + 12) % 360
        self.update()

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.parentWidget().rect())
        return super().eventFilter(obj, event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Dim the content underneath.
        painter.fillRect(self.rect(), QColor(0, 0, 0, 120))

        cx = self.width() / 2
        cy = self.height() / 2 - 12
        radius = 22
        ring = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)

        pen = QPen(QColor(255, 255, 255, 230), 4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        # A 270-degree arc rotating clockwise (Qt angles are in 1/16th degrees).
        painter.drawArc(ring, int(-self._angle * 16), 270 * 16)

        painter.setPen(QColor(255, 255, 255, 230))
        painter.drawText(QRectF(0, cy + radius + 12, self.width(), 30),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                         self._text)
