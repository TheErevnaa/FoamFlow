# -*- coding: utf-8 -*-
"""Re-layout helpers for the Results graphics dialogs (GW.6 lane E, 2026-12-07).

The owner-approved widget decisions regroup several dialogs whose build code
sits above lines the defect register cites.  Those dialogs are re-laid out
AFTER they are built (an EOF block wraps ``__init__``), so no cited line
moves.  These helpers move WIDGETS only: a widget keeps its objectName, its
value and its signal connections; nothing here reads or writes a setting.

Layout items are never wrapped (no ``itemAt`` / ``takeRow``): PySide 6.11
crashes on a stale QLayoutItem wrapper once Qt re-houses the row
(narrow_widgets.fitFormsAndCombos, dep-segv 2026-11-06).
"""
from __future__ import annotations

from typing import Iterable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLayout, QWidget)


def containingLayout(widget: QWidget) -> Optional[QLayout]:
    parent = widget.parentWidget()
    if parent is None or parent.layout() is None:
        return None
    root = parent.layout()
    for layout in [root, *root.findChildren(QLayout)]:
        if layout.indexOf(widget) >= 0:
            return layout
    return None


def dropLabel(widget: QWidget) -> None:
    """Delete the form label of *widget* (the widget itself stays)."""
    layout = containingLayout(widget)
    if isinstance(layout, QFormLayout):
        label = layout.labelForField(widget)
        if isinstance(label, QWidget):
            label.hide()
            label.deleteLater()


def labelOf(widget: QWidget) -> Optional[QLabel]:
    layout = containingLayout(widget)
    if isinstance(layout, QFormLayout):
        label = layout.labelForField(widget)
        if isinstance(label, QLabel):
            return label
    return None


def moveRow(form: QFormLayout, label, widget: QWidget) -> None:
    """Move *widget* (and drop its old label) to a new row of *form*."""
    dropLabel(widget)
    if label is None:
        form.addRow(widget)
    else:
        form.addRow(label, widget)


def box(title: str, name: str, parent=None):
    group = QGroupBox(title, parent)
    group.setObjectName(name)
    return group, QFormLayout(group)


def caption(text: str, name: str, parent=None) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setProperty('role', 'caption')
    label.setWordWrap(True)
    return label


def row(widgets: Iterable, name: str = '', parent=None) -> QWidget:
    """Several widgets (or caption strings) side by side in one holder."""
    holder = QWidget(parent)
    if name:
        holder.setObjectName(name)
    lay = QHBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    for item in widgets:
        if isinstance(item, str):
            lay.addWidget(QLabel(item, holder))
        elif item is None:
            lay.addStretch(1)
        else:
            dropLabel(item)
            lay.addWidget(item)
    return holder


def applyFirst(buttons: QDialogButtonBox, primary=QDialogButtonBox.StandardButton.Apply) -> None:
    """Apply first and the default (Enter) button: ``Apply, Close``.

    The platform order of a QDialogButtonBox puts Close (RejectRole) left of
    Apply (ApplyRole).  The box keeps both buttons and their roles (so
    ``button(Apply)`` and the box's signals are unchanged); its layout
    direction is flipped and it is pushed right with a stretch.
    """
    apply = buttons.button(primary)
    for button in buttons.buttons():
        button.setAutoDefault(False)
        button.setDefault(False)
    if apply is not None:
        apply.setAutoDefault(True)
        apply.setDefault(True)
    buttons.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    parentLayout = containingLayout(buttons)
    if parentLayout is not None and hasattr(parentLayout, 'insertLayout'):
        index = parentLayout.indexOf(buttons)
        parentLayout.removeWidget(buttons)
        holder = QHBoxLayout()
        holder.setObjectName(f'{buttons.objectName() or "buttons"}_row')
        holder.addStretch(1)
        parentLayout.insertLayout(index, holder)
        holder.addWidget(buttons)      # leaves the old slot


def wrapInit(cls, after) -> None:
    """Run ``after(self)`` once ``cls.__init__`` has built the widget."""
    original = cls.__init__

    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        after(self)

    __init__.__name__ = '__init__'
    __init__.__qualname__ = f'{cls.__name__}.__init__'
    __init__.__wrapped__ = original
    from functools import update_wrapper; update_wrapper(__init__, original)   # keep annotations (FF-0770)
    cls.__init__ = __init__
