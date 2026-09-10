#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Reusable multi-select patch picker (R3).

Populated from the current project's boundary conditions, optionally filtered to
a set of BoundaryType values (e.g. walls for radiation). Returns a
space-separated patch-name string compatible with the radiation dialog fields.
"""
import logging

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QLabel, QListWidget, QListWidgetItem, QDialogButtonBox
)

from foamflow.coredb.boundary_db import BoundaryDB

logger = logging.getLogger(__name__)


class PatchPickerDialog(QDialog):
    """Multi-select patch picker. ``separator`` controls the returned join token."""

    def __init__(self, title: str, current_text: str = '', parent=None,
                 types=None, separator: str = ' '):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(320, 400)
        self._separator = separator

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr("Available patches (multi-select):")))

        self._list = QListWidget()
        self._list.setObjectName('list')
        self._list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)

        current = {p.strip() for p in current_text.replace(',', ' ').split() if p.strip()}
        try:
            for item in BoundaryDB.getBoundarySelectorItems(types=types):
                litem = QListWidgetItem(item.text)
                self._list.addItem(litem)
                if item.text in current:
                    litem.setSelected(True)
        except Exception:
            # Not recoverable here -- the dialog still has to open -- but it must
            # not be SILENT: an empty list is indistinguishable from a mesh that
            # genuinely has no matching patches, so the user sees "no patches"
            # and has nothing to act on.
            logger.exception('could not populate the patch list (types=%r); '
                             'the picker will open empty', types)

        layout.addWidget(self._list)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        layout.addWidget(bb)

    def selected_patches(self) -> str:
        return self._separator.join(i.text() for i in self._list.selectedItems())
