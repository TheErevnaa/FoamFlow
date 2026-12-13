#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Local stylesheets that follow a live theme switch (UI2 A3_SETUP).

``setStyleSheet(f'color: {status_colors.muted()}')`` resolves the token once, at
construction, and keeps the old theme's colour after a switch. ``themedStyle``
takes a *builder* instead and calls it again on ``themeManager.themeChanged``.
"""

from PySide6.QtCore import QObject, Qt

from foamflow.view.theming.theme_manager import themeManager


class _StyleBinder(QObject):
    def __init__(self, widget, builder):
        super().__init__(widget)            # dies with the widget: no stale slot
        self._widget = widget
        self._builder = builder
        themeManager.themeChanged.connect(self._apply)
        self._apply()

    def _apply(self, *_args):
        self._widget.setStyleSheet(self._builder())


def themedStyle(widget, builder):
    """Apply ``builder()`` as the widget's stylesheet now and after every theme change.

    Calling it again on the same widget replaces the earlier builder.
    """
    for old in widget.findChildren(_StyleBinder, options=Qt.FindChildOption.FindDirectChildrenOnly):
        themeManager.themeChanged.disconnect(old._apply)
        old.setParent(None)
        old.deleteLater()
    return _StyleBinder(widget, builder)


def mutedStyle(widget, extra=''):
    """Muted hint text (token ``status.muted.text``) that follows a live theme switch."""
    from foamflow.view.theming import status_colors
    return themedStyle(widget, lambda: f'color: {status_colors.muted()}; {extra}'.strip())
