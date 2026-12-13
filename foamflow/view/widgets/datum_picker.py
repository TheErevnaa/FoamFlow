#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The imported-datum picker (plan part 3, G5 datums; HO3 wave 3 lane W3B).

A row "Imported datum: [combo] [Use]" placed in a dialog that takes a point, a direction, a plane
or a coordinate system. The combo lists the open case's imported datums of the kinds the dialog
takes, by name; "Use" hands the picked datum to the dialog's own fill function, which writes the
dialog's fields. Nothing is stored by the picker: the dialog's OK or Save does that through its
operation. The row hides itself when the case's file carries no datum of those kinds.
"""

from __future__ import annotations

from typing import Callable, Iterable, Optional

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QWidget


class DatumPicker(QWidget):
    def __init__(self, parent, kinds: Iterable[str], onPick: Callable, objectName: str = 'datumPicker',
                 datums: Optional[list] = None):
        super().__init__(parent)
        self.setObjectName(objectName)
        from foamflow.base.boundary import handoff_datums
        self._datums = list(datums) if datums is not None else handoff_datums.offeredDatums(list(kinds))
        self._onPick = onPick
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel(self.tr('Imported datum'), self))
        self.combo = QComboBox(self)
        self.combo.setObjectName(objectName + 'Datum')
        for d in self._datums:
            self.combo.addItem(d.label, d.id)
        self.button = QPushButton(self.tr('Use'), self)
        self.button.setObjectName(objectName + 'Use')
        self.button.setToolTip(self.tr('Fill the fields from the datum of the FoamMesh file. OK or Save stores '
                                       'them; nothing is created from a datum by itself.'))
        self.button.clicked.connect(self.pick)
        layout.addWidget(self.combo, 1)
        layout.addWidget(self.button)
        self.setVisible(bool(self._datums))

    def datums(self) -> list:
        return list(self._datums)

    def hasDatums(self) -> bool:
        return bool(self._datums)

    def pick(self, *_args):
        i = self.combo.currentIndex()
        if 0 <= i < len(self._datums):
            self._onPick(self._datums[i])


def setVector(edits, vector) -> None:
    """Write a vector into three line edits (x, y, z)."""
    from foamflow.base.boundary.handoff_datums import fmt
    for edit, value in zip(edits, vector):
        edit.setText(fmt(value))


def wrapInit(cls, attach: Callable, what: str) -> None:
    """Run ``attach(self)`` after ``cls.__init__``; a failure leaves the dialog as it was (logged)."""
    import logging
    original = cls.__init__

    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        try:
            attach(self)
        except Exception:  # noqa: BLE001 - the offer is optional; the dialog works without it
            logging.getLogger(cls.__module__).warning('%s not built', what, exc_info=True)

    __init__.__wrapped__ = original
    from functools import update_wrapper
    update_wrapper(__init__, original)  # keep the constructor annotations (FF-0770): the dialog fixture recipe reads typing.get_type_hints
    cls.__init__ = __init__


def holdBeside(form, widget, extra: QWidget) -> bool:
    """Put ``extra`` to the right of ``widget`` in its QFormLayout cell. False when not in ``form``."""
    row, role = form.getWidgetPosition(widget)
    if row < 0:
        return False
    holder = QWidget(widget.parentWidget())
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    form.removeWidget(widget)
    widget.setParent(holder)
    layout.addWidget(widget, 1)
    extra.setParent(holder)
    layout.addWidget(extra)
    form.setWidget(row, role, holder)
    return True
