# -*- coding: utf-8 -*-
"""Progressive-disclosure helpers for the Results dialogs, panels and editors.

GW.6 lane E (widget audit 2026-12-07, owner approved all decisions): a field
whose setting depends on a switch in the same widget is HIDDEN until that
switch turns it on, not shown greyed out.  Most Results widgets already drive
such rows with ``setEnabled(...)`` from the same state the save / apply path
reads.  ``hideWhenDisabled`` keeps that one code path: the existing enable
logic stays the single source of truth, and the row's visibility follows the
widget's OWN enabled flag (``WA_ForceDisabled``), never the inherited one, so
a dialog that disables itself while it computes does not hide its rows.

Nothing here reads or writes a value: a hidden field keeps its value, loads,
saves and round-trips exactly as before.
"""
from __future__ import annotations

from typing import Iterable, Optional; from foamflow.view.widgets.layout_items import layoutEntries, layoutAt  # noqa: E702

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (QAbstractButton, QDialog, QFormLayout, QGridLayout, QLabel, QLayout,
                               QPushButton, QWidget)


def _containingLayout(widget: QWidget) -> Optional[QLayout]:
    parent = widget.parentWidget()
    if parent is None or parent.layout() is None:
        return None
    stack = [parent.layout()]
    while stack:
        layout = stack.pop()
        if layout.indexOf(widget) >= 0:
            return layout
        for i in range(layout.count()):
            child = layoutAt(layout, i)
            if child is not None:
                stack.append(child)
    return None


def _formRowOf(layout: QFormLayout, widget: QWidget) -> int:
    index = layout.indexOf(widget)
    if index < 0:
        return -1
    row, _role = layout.getItemPosition(index)
    return row


def setRowVisible(widget: QWidget, visible: bool) -> None:
    """Show or hide the whole row that holds *widget*: its label and its field.

    QFormLayout rows are hidden with ``setRowVisible`` (label included); a
    QGridLayout row hides every widget on that grid row; any other layout hides
    the widget and its buddy label.
    """
    from foamflow.view.widgets.xyz_boxes import rowWidget; widget = rowWidget(widget)  # noqa: E702 - its X, Y, Z boxes
    layout = _containingLayout(widget)
    if isinstance(layout, QFormLayout):
        row = _formRowOf(layout, widget)
        if row >= 0:
            layout.setRowVisible(row, visible)
            return
    if isinstance(layout, QGridLayout):
        index = layout.indexOf(widget)
        row = layout.getItemPosition(index)[0]
        for col in range(layout.columnCount()):
            w, s = next(((w, s) for w, s in layoutEntries(layout) if (w if w is not None else s) is not None
                         and layout.getItemPosition(layout.indexOf(w if w is not None else s))[:2] == (row, col)), (None, None))
            if w is not None:
                w.setVisible(visible)
            elif s is not None: _setLayoutVisible(s, visible)  # noqa: E701 (layout_items, no wrapped QLayoutItem)
        return
    widget.setVisible(visible)
    buddy = buddyLabel(widget)
    if buddy is not None:
        buddy.setVisible(visible)


def _setLayoutVisible(layout: QLayout, visible: bool) -> None:
    for w, s in layoutEntries(layout):  # layout_items: no wrapped QLayoutItem
        if w is not None:
            w.setVisible(visible)
        elif s is not None:
            _setLayoutVisible(s, visible)
    return


def buddyLabel(widget: QWidget) -> Optional[QLabel]:
    parent = widget.parentWidget()
    if parent is None:
        return None
    for label in parent.findChildren(QLabel):
        if label.buddy() is widget:
            return label
    return None


def ownEnabled(widget: QWidget) -> bool:
    """The widget's own enabled flag, ignoring a disabled ancestor."""
    return not widget.testAttribute(Qt.WidgetAttribute.WA_ForceDisabled)


class _HideWhenDisabled(QObject):
    def __init__(self, widget: QWidget, rows: bool, also: Iterable[QWidget]):
        super().__init__(widget)
        self._widget = widget
        self._rows = rows
        self._also = list(also)
        self.setObjectName(f'{widget.objectName() or "widget"}_hideWhenDisabled')
        widget.installEventFilter(self)
        self.sync()

    def sync(self):
        shown = ownEnabled(self._widget)
        if self._rows:
            setRowVisible(self._widget, shown)
        else:
            self._widget.setVisible(shown)
        for other in self._also:
            other.setVisible(shown)

    def eventFilter(self, watched, event):
        if watched is self._widget and event.type() == QEvent.Type.EnabledChange:
            self.sync()
        return False


def hideWhenDisabled(widget: QWidget, *, row: bool = True, also: Iterable[QWidget] = ()) -> None:
    """Make *widget* (and its form row) hidden whenever its own logic disables it.

    The widget's existing ``setEnabled`` logic is unchanged and stays the one
    rule; this only turns "greyed" into "hidden".  *also* lists extra widgets
    (a caption, a unit label) that follow the same visibility.
    """
    if widget is None:
        return
    _HideWhenDisabled(widget, row, also)


def makeDefaultButton(dialog: QDialog, primary: QPushButton, others: Iterable[QAbstractButton] = ()) -> None:
    """Make *primary* the dialog's default (Enter) button; no other button is."""
    for button in dialog.findChildren(QPushButton):
        if button is not primary:
            button.setDefault(False)
            button.setAutoDefault(False)
    for button in others:
        if isinstance(button, QPushButton):
            button.setDefault(False)
            button.setAutoDefault(False)
    primary.setAutoDefault(True)
    primary.setDefault(True)


def reorderButtons(layout: QLayout, buttons: Iterable[QWidget], *, stretchFirst: bool = True) -> None:
    """Put *buttons* at the end of a horizontal button row, in the given order."""
    buttons = [b for b in buttons if b is not None]
    for b in buttons:
        layout.removeWidget(b)
    for b in buttons:
        layout.addWidget(b)


class _FollowEnabled(QObject):
    def __init__(self, source: QWidget, callback):
        super().__init__(source)
        self._source = source
        self._callback = callback
        source.installEventFilter(self)
        callback(ownEnabled(source))

    def eventFilter(self, watched, event):
        if watched is self._source and event.type() == QEvent.Type.EnabledChange:
            self._callback(ownEnabled(self._source))
        return False


def followEnabled(source: QWidget, callback) -> None:
    """Call ``callback(shown)`` now and whenever *source*'s own enabled flag changes."""
    if source is not None:
        _FollowEnabled(source, callback)
