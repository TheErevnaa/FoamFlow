#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Re-apply theme colours when the theme changes (UI2 PKG-06).

A widget that bakes a token hex into ``setStyleSheet`` at construction keeps the
old theme's colours after a live switch. Give such a widget a *builder* (a
function that reads the tokens now) and bind it here: it runs once straight
away and again on every ``themeChanged``, and the connection goes away with the
widget. Prefer a QSS role in ``base.qss.tmpl`` (``setRole``) when the colour is
one of the standard ones; use ``bindStyleSheet`` / ``onThemeChanged`` for the
rest.
"""

from typing import Callable

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from foamflow.view.theming.theme_manager import themeManager


def onThemeChanged(owner: QObject, callback: Callable[[], None], *, runNow: bool = True) -> None:
    """Call ``callback()`` now and whenever the theme changes, for as long as
    ``owner`` lives. The callback takes no argument: read the tokens inside it."""
    def _slot(_resolved: str = '') -> None:
        try:
            callback()
        except RuntimeError:   # the widget's C++ object is already gone
            _disconnect(_slot)

    # Connecting to a bound slot of ``owner`` is not possible for a plain
    # function, so tie the lifetime to ``owner`` through its destroyed signal.
    themeManager.themeChanged.connect(_slot)
    owner.destroyed.connect(lambda *_: _disconnect(_slot))
    if runNow:
        callback()


def _disconnect(slot) -> None:
    try:
        themeManager.themeChanged.disconnect(slot)
    except (RuntimeError, TypeError):
        pass


def bindStyleSheet(widget: QWidget, builder: Callable[[], str]) -> None:
    """``widget.setStyleSheet(builder())`` now and on every theme change."""
    onThemeChanged(widget, lambda: widget.setStyleSheet(builder()))


def _setProperty(widget: QWidget, name: str, value: str) -> None:
    widget.setProperty(name, value)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def setRole(widget: QWidget, role: str) -> None:
    """Tag ``widget`` with a QSS role (``QLabel[role="muted"]`` and friends in
    base.qss.tmpl), so the colour comes from the global sheet and follows the
    theme with no per-widget code."""
    _setProperty(widget, 'role', role)


def setTone(widget: QWidget, tone: str) -> None:
    """Colour a QLabel by meaning: 'success' | 'warning' | 'danger' | 'muted'
    (``QLabel[tone=...]`` in base.qss.tmpl). Safe to call again to change it."""
    _setProperty(widget, 'tone', tone)
