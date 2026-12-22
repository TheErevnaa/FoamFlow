#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import Qt, QTimer, QRectF, QEvent, QCoreApplication
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QApplication, QWidget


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
        self._covered = {}          # floating bar -> its opacity before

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
        self.show()
        self._cover()
        self._timer.start()

    def stop(self):
        self._timer.stop()
        self.hide()
        self._uncover()

    def _cover(self):
        """RG-22: stay above the panels built while the project loads, and make the window's floating
        bars (windows of their own, above every child) invisible until the page is complete."""
        host = self.parentWidget()
        if host is None:
            return
        above = [c for c in host.children() if isinstance(c, QWidget)]
        if above and above[-1] is not self:
            self.raise_()
        window = host.window()
        for w in QApplication.topLevelWidgets():
            if (w is not window and w.isVisible() and w.windowType() == Qt.WindowType.Tool
                    and w.windowFlags() & Qt.WindowType.FramelessWindowHint and w not in self._covered
                    and w.parentWidget() is not None and w.parentWidget().window() is window):
                self._covered[w] = w.windowOpacity()
                w.setWindowOpacity(0.0)

    def _uncover(self):
        covered, self._covered = self._covered, {}
        for w, opacity in covered.items():
            try:
                w.setWindowOpacity(opacity)
            except RuntimeError:        # it went with the old project
                pass

    def _rotate(self):
        self._angle = (self._angle + 12) % 360
        self._cover()
        self.update()

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.parentWidget().rect())
        return super().eventFilter(obj, event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # RG-22: a clean page; the old project's panels are taken apart behind it
        from foamflow.view.theming import themeManager
        painter.fillRect(self.rect(), QColor(themeManager.colorHex('bg.base')))
        ink = QColor(themeManager.colorHex('text.primary'))

        cx = self.width() / 2
        cy = self.height() / 2 - 12
        radius = 22
        ring = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)

        pen = QPen(ink, 4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        # A 270-degree arc rotating clockwise (Qt angles are in 1/16th degrees).
        painter.drawArc(ring, int(-self._angle * 16), 270 * 16)

        painter.setPen(ink)
        painter.drawText(QRectF(0, cy + radius + 12, self.width(), 30),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                         self._text)
