# -*- coding: utf-8 -*-
"""LOOK-15: start-up splash with a progress line.

Colours come from the application palette, which the theme manager sets, so
the splash follows light/dark once the theme is loaded (it is redrawn on
every step). No colour is hard-coded here.

The splash never blocks start-up:
- it is not created on the offscreen/minimal platforms, under pytest, or
  when FOAMFLOW_NO_SPLASH=1;
- it closes itself as soon as any other top-level window is shown (the main
  window, a consent dialog, an error box), so it never covers a dialog;
- it closes after ``MAX_LIFETIME_MS`` whatever happens;
- ``close()`` is safe to call any number of times, from any failure path.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QSplashScreen, QWidget

logger = logging.getLogger(__name__)

MAX_LIFETIME_MS = 60_000
_HEADLESS_PLATFORMS = ('offscreen', 'minimal', 'vnc')
_WIDTH, _HEIGHT = 460, 260
# The branded card (resources/foamflow_splash.png, 800x400, light in both themes).
# It carries the logo, name and version; only the progress line is drawn on it.
_CARD_RESOURCE = 'foamflow_splash.png'
_CARD_WIDTH, _CARD_HEIGHT = 640, 320
_CARD_TEXT_RECT = (0.0475, 0.875, 0.60, 0.07)   # x, y, w, h as fractions of the card


def _loadCard() -> Optional[QPixmap]:
    try:
        from resources import resource
        card = QPixmap(str(resource.file(_CARD_RESOURCE)))
    except Exception:
        logger.warning('Could not load the splash card; using the drawn splash', exc_info=True)
        return None
    return None if card.isNull() else card


def splashAllowed() -> bool:
    if os.environ.get('FOAMFLOW_NO_SPLASH') == '1':
        return False
    if 'pytest' in sys.modules or os.environ.get('PYTEST_CURRENT_TEST'):
        return False
    platform = (QGuiApplication.platformName() or os.environ.get('QT_QPA_PLATFORM', '')).lower()
    return not any(platform.startswith(p) for p in _HEADLESS_PLATFORMS)


class StartupSplash(QObject):
    def __init__(self, application: QApplication, title: str, version: str, icon=None):
        super().__init__()
        self._application = application
        self._title = title
        self._version = version
        self._icon = icon
        self._card = None
        self._text = ''
        self._closed = False

        self._splash = _SplashScreen(self._render())
        self._splash.setObjectName('startupSplash')
        application.installEventFilter(self)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.close)
        self._timer.start(MAX_LIFETIME_MS)

    def widget(self) -> QSplashScreen:
        return self._splash

    def isClosed(self) -> bool:
        return self._closed

    def show(self) -> None:
        if self._closed:
            return
        self._splash.show()
        # One pass so the window is mapped before the long imports and set-up;
        # user input waits until the main window is up.
        self._application.processEvents()

    def step(self, text: str) -> None:
        """Show ``text`` as the progress line (redraws with the current palette)."""
        if self._closed:
            return
        self._text = str(text)
        try:
            self._splash.setPixmap(self._render())
            self._splash.repaint()
        except RuntimeError:
            logger.debug('splash step after the widget was deleted', exc_info=True)
            self._closed = True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._timer.stop()
            self._application.removeEventFilter(self)
            self._splash.close()
            self._splash.deleteLater()
        except RuntimeError:
            logger.debug('splash already gone', exc_info=True)

    def eventFilter(self, watched, event) -> bool:
        if (not self._closed and event.type() == QEvent.Type.Show
                and isinstance(watched, QWidget) and watched.isWindow()
                and watched is not self._splash):
            QTimer.singleShot(0, self.close)
        return False

    def _renderCard(self, card: QPixmap, ratio: float) -> QPixmap:
        pixmap = QPixmap(int(_CARD_WIDTH * ratio), int(_CARD_HEIGHT * ratio))
        pixmap.setDevicePixelRatio(ratio)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(QRect(0, 0, _CARD_WIDTH, _CARD_HEIGHT), card)
        # The card is a fixed light image, so its text colour is sampled from the
        # card's own tagline, not taken from the (possibly dark) theme.
        image = card.toImage()
        painter.setPen(self._cardTextColor(image))
        x, y, w, h = _CARD_TEXT_RECT
        painter.drawText(QRect(int(x * _CARD_WIDTH), int(y * _CARD_HEIGHT),
                               int(w * _CARD_WIDTH), int(h * _CARD_HEIGHT)),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._text)
        painter.end()
        return pixmap

    @staticmethod
    def _cardTextColor(image):
        # Darkest pixel along the tagline row: the card's body-text colour.
        y = int(image.height() * 0.6125)
        best = None
        for x in range(int(image.width() * 0.31), int(image.width() * 0.62), 2):
            c = image.pixelColor(x, y)
            if best is None or c.lightness() < best.lightness():
                best = c
        return best

    def _render(self) -> QPixmap:
        palette = self._application.palette()
        ratio = self._application.primaryScreen().devicePixelRatio() if self._application.primaryScreen() else 1.0
        if self._card is None:
            self._card = _loadCard() or False
        if self._card:
            return self._renderCard(self._card, ratio)
        pixmap = QPixmap(int(_WIDTH * ratio), int(_HEIGHT * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(palette.color(QPalette.ColorRole.Window))

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(palette.color(QPalette.ColorRole.Mid))
        painter.drawRect(0, 0, _WIDTH - 1, _HEIGHT - 1)

        left = 32
        if self._icon is not None and not self._icon.isNull():
            painter.drawPixmap(left, 48, self._icon.pixmap(80, 80))
            left += 104

        title = QFont(self._application.font())
        title.setPointSizeF(title.pointSizeF() * 2.2)
        title.setBold(True)
        painter.setFont(title)
        painter.setPen(palette.color(QPalette.ColorRole.WindowText))
        painter.drawText(QRect(left, 52, _WIDTH - left - 24, 44),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._title)

        body = QFont(self._application.font())
        painter.setFont(body)
        painter.setPen(palette.color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(QRect(left, 96, _WIDTH - left - 24, 24),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._version)

        painter.setPen(palette.color(QPalette.ColorRole.WindowText))
        painter.drawText(QRect(24, _HEIGHT - 48, _WIDTH - 48, 24),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._text)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(palette.color(QPalette.ColorRole.Highlight))
        painter.drawRect(0, _HEIGHT - 4, _WIDTH, 4)
        painter.end()
        return pixmap


def createSplash(application: QApplication, title: str, version: str,
                 icon=None) -> Optional[StartupSplash]:
    """A shown splash, or None where no splash belongs (offscreen, tests) or
    when it cannot be built. Never raises."""
    if not splashAllowed():
        return None
    try:
        # Started from Erevnaa_AI: the splash draws before the theme manager is
        # initialised, so it takes the host theme's palette first.
        from foamflow.view.theming import themeManager
        themeManager.applyHostPalette(application)
    except Exception:
        logger.warning('Host theme not applied to the splash', exc_info=True)
    try:
        splash = StartupSplash(application, title, version, icon)
        splash.show()
        return splash
    except Exception:
        logger.warning('Start-up splash not shown', exc_info=True)
        return None


# Inside an Erevnaa.AI tab (handover "one tab behaviour", 2026-12-19; module tail, so no line above
# moves): with EREVNAA_HOSTED set the splash is centred on EREVNAA_HOST_RECT (the tab, in physical
# pixels, turned into the logical pixels of the screen holding most of it) before it is first shown,
# and again after each step (QSplashScreen.setPixmap centres it on its own screen). An empty or
# malformed rectangle: the primary screen. Without the variable QSplashScreen places it as before.
class _SplashScreen(QSplashScreen):
    def __init__(self, pixmap):
        super().__init__(pixmap)
        self.placeOnHost()

    def setPixmap(self, pixmap) -> None:
        super().setPixmap(pixmap)
        self.placeOnHost()

    def placeOnHost(self) -> bool:
        """Centre on the Erevnaa.AI tab; False when not hosted (left as it is)."""
        try:
            from foamflow.core_utils.hosting import centredTopLeft, hostAreaLogical
            found = hostAreaLogical()
            if found is None:
                return False
            area, screen = found
            if screen is not None and self.screen() is not screen:
                self.setScreen(screen)
            x, y = centredTopLeft((area.x(), area.y(), area.width(), area.height()),
                                  (self.width(), self.height()))
            self.move(x, y)
            return True
        except Exception:  # noqa: BLE001 - the splash shows where Qt put it
            logger.debug('splash not centred on the Erevnaa.AI tab', exc_info=True)
            return False
