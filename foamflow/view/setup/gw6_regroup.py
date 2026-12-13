# -*- coding: utf-8 -*-
"""GW.6 lane A (owner decision 2026-12-07, widget audit out_D1): small helpers that regroup a page built by
its .ui without renaming or recreating any control. A row is taken out of its QFormLayout with its label
(QFormLayout.takeRow keeps both widgets alive) and put into a titled group; the controls keep their
objectNames, signals, loaders and savers, so the save path and the app_api do not see a difference.
"""
from __future__ import annotations

from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QWidget


def take_row(form: QFormLayout, field: QWidget):
    """Take the row holding ``field`` (or the widget that holds it) out of ``form``.

    Returns (label widget or None, field widget) or None when ``field`` is not in ``form``.
    """
    w = field
    while w is not None:
        row, _role = form.getWidgetPosition(w)
        if row >= 0:
            result = form.takeRow(row)
            label = result.labelItem.widget() if result.labelItem is not None else None
            fld = result.fieldItem.widget() if result.fieldItem is not None else None
            return label, fld
        w = w.parentWidget()
    return None


def group(parent: QWidget, title: str, object_name: str) -> tuple[QGroupBox, QFormLayout]:
    box = QGroupBox(title, parent)
    box.setObjectName(object_name)
    form = QFormLayout(box)
    form.setObjectName(object_name + 'Form')
    return box, form


def add_row(form: QFormLayout, taken, label_text: str | None = None) -> None:
    """Add a row taken by take_row; ``label_text`` replaces the label's text when given."""
    if not taken:
        return
    label, fld = taken
    if label is not None:
        if label_text is not None and isinstance(label, QLabel):
            label.setText(label_text)
        form.addRow(label, fld)
    elif label_text is not None:
        form.addRow(label_text, fld)
    else:
        form.addRow(fld)


def caption(parent: QWidget, text: str, object_name: str) -> QLabel:
    lbl = QLabel(text, parent)
    lbl.setObjectName(object_name)
    lbl.setWordWrap(True)
    lbl.setProperty('role', 'caption')
    return lbl


def wrap_method(cls, name: str, after) -> None:
    """Run ``after(self)`` once ``cls.<name>`` has returned (the regroup runs after the page's own build or
    refresh). A failure in ``after`` is logged and never breaks the page; ``__wrapped__`` keeps the original.
    This is view wiring only: nothing here reads or writes the case."""
    import functools
    import logging
    original = getattr(cls, name)

    @functools.wraps(original)
    def wrapper(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        try:
            after(self)
        except Exception:  # noqa: BLE001 - a regroup must never stop the page from opening
            logging.getLogger(cls.__module__).warning('GW.6 regroup of %s.%s failed', cls.__name__, name,
                                                      exc_info=True)
        return result

    setattr(cls, name, wrapper)
