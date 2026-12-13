#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Inline stylesheets that follow a live theme switch.

``status_colors`` resolves a token to a literal hex when it is called, so a
stylesheet built once at construction keeps the old theme's colours after the
user switches theme. ``themedStyle`` keeps the *builder* instead and re-runs it
on ``themeManager.themeChanged``.

    themedStyle(label, lambda: f'color: {status_colors.muted()};')

Calling it again on the same widget replaces the builder (state-driven labels
that recolour themselves keep one hook, not a growing list).
"""

from typing import Callable

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

from foamflow.view.theming import status_colors, themeManager

# Dialog outer margin shared by the small setup dialogs (UI-B-008).
DIALOG_MARGIN = 12


def warningBoxStyle() -> str:
    """Inline warning box: status.warning.text on a tint of the same colour."""
    fg = QColor(status_colors.warning())
    tint = f'rgba({fg.red()}, {fg.green()}, {fg.blue()}, 0.14)'
    return (f'color: {fg.name()}; background: {tint}; '
            'padding: 8px; border-radius: 4px;')


class _ThemedStyle(QObject):
    """Child of the widget; re-applies the stylesheet when the theme changes."""

    def __init__(self, widget: QWidget, builder: Callable[[], str]):
        super().__init__(widget)
        self._widget = widget
        self._builder = builder
        themeManager.themeChanged.connect(self.reapply)

    def setBuilder(self, builder: Callable[[], str]) -> None:
        self._builder = builder

    def reapply(self, *_args) -> None:
        self._widget.setStyleSheet(self._builder())


def themedStyle(widget: QWidget, builder: Callable[[], str]) -> None:
    """Set ``builder()`` as the widget's stylesheet and keep it theme-current."""
    hook = widget.findChild(_ThemedStyle, 'themedStyleHook',
                            options=Qt.FindChildOption.FindDirectChildrenOnly)
    if hook is None:
        hook = _ThemedStyle(widget, builder)
        hook.setObjectName('themedStyleHook')
    else:
        hook.setBuilder(builder)
    hook.reapply()
