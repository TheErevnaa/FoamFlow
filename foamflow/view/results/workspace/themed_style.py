"""Stylesheets built from theme tokens that follow a live theme switch (UI2).

`bindStyle(widget, fn)` sets `widget.styleSheet` to `fn()` now and again every
time the theme changes; the binding lives and dies with the widget.
"""
import logging
from typing import Callable

from PySide6.QtCore import QObject, Slot
from PySide6.QtWidgets import QWidget

from foamflow.view.theming.status_colors import token

logger = logging.getLogger(__name__)


class _Binding(QObject):
    def __init__(self, widget: QWidget, fn: Callable[[], str]):
        super().__init__(widget)
        self._widget = widget
        self._fn = fn
        self.apply()
        try:
            from foamflow.view.theming import themeManager
            themeManager.themeChanged.connect(self.apply)
        except Exception:
            logger.debug('themed_style: theme signal unavailable', exc_info=True)

    @Slot()
    @Slot(str)
    def apply(self, *_args) -> None:
        self._widget.setStyleSheet(self._fn())


def bindStyle(widget: QWidget, fn: Callable[[], str]) -> None:
    _Binding(widget, fn)


def mutedStyle() -> str:
    return f'color: {token("text.muted")};'


def bindMuted(widget: QWidget) -> None:
    bindStyle(widget, mutedStyle)
