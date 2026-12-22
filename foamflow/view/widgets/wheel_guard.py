#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The mouse wheel scrolls a form; it does not change a list or number box the pointer
happens to pass over (R11.26, RG-204).

Before, turning the wheel to scroll a long form (the Plots page, the setup pages) changed
every drop-down list and number box that came under the pointer, silently: "X numbers"
became "Fixed (0.123)" while the user only scrolled.  Now a list or number box inside a
scrolled form takes the wheel only once it has been clicked (it has the keyboard focus);
otherwise the wheel scrolls the form, as everywhere else.  A box outside a scrolled form
(a toolbar, a dialog with no scroll bar) keeps the wheel as before.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox

_installed = []


def _scrollAreaOf(widget):
    """The scrolled form ``widget`` lies in, or None."""
    parent = widget.parentWidget()
    while parent is not None:
        if isinstance(parent, QAbstractScrollArea) and not isinstance(parent, QComboBox):
            return parent
        if parent.isWindow():
            return None
        parent = parent.parentWidget()
    return None


def isGuarded(widget) -> bool:
    """True when a wheel turn over ``widget`` scrolls its form instead of changing it."""
    if not isinstance(widget, (QComboBox, QAbstractSpinBox)) or widget.hasFocus():
        return False
    if isinstance(widget, QComboBox) and widget.view().isVisible():
        return False
    return _scrollAreaOf(widget) is not None


class _WheelGuard(QObject):
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and isGuarded(obj):
            area = _scrollAreaOf(obj)
            QApplication.sendEvent(area.viewport(), event)
            return True
        if event.type() in (QEvent.Type.Polish, QEvent.Type.Show) \
                and isinstance(obj, (QComboBox, QAbstractSpinBox)) \
                and obj.focusPolicy() == Qt.FocusPolicy.WheelFocus:
            # A wheel turn alone no longer gives the box the keyboard (and so the wheel).
            obj.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        return False


def install(application=None) -> None:
    """Install the guard on the application once (its main start calls this)."""
    application = application or QApplication.instance()
    if application is None or _installed:
        return
    guard = _WheelGuard(application)
    application.installEventFilter(guard)
    _installed.append(guard)
