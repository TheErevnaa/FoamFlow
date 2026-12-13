#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Reusable multi-select patch picker (R3).

Populated from the current project's boundary conditions, optionally filtered to
a set of BoundaryType values (e.g. walls for radiation). Returns a
space-separated patch-name string compatible with the radiation dialog fields.

The list-filling and the empty-list status are module functions because the
surface-film dialog's private picker uses them too: the two copies diverged
once already (FF-0050), and the half that diverged was this one.
"""
import logging

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QLabel, QListWidget, QListWidgetItem, QDialogButtonBox
)

from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.view.theming import status_colors

logger = logging.getLogger(__name__)

STATUS_OBJECT_NAME = 'patchListStatus'


def parse_patch_names(text: str) -> set:
    """Patch names in a field; commas and whitespace both separate."""
    return {p for p in text.replace(',', ' ').split() if p}


def fill_patch_list(list_widget: QListWidget, current: set, types=None,
                    log: logging.Logger = logger, regions=None):
    """Fill ``list_widget`` from the project's boundaries; select ``current``.

    Returns the exception when the boundaries could not be read, else None.
    The read completes before any row is added, so a failure leaves the list
    empty rather than half-filled.
    """
    try:
        items = BoundaryDB.getBoundarySelectorItems(types=types, regions=regions)
    except Exception as e:
        # Not recoverable here -- the dialog still has to open -- but it must
        # not be SILENT (FF-0050): logged at a level the shipped root logger
        # (INFO) passes, and shown in the dialog by patch_list_status().
        log.exception('could not populate the patch list (types=%r); '
                      'the picker will open empty', types)
        return e

    seen = set()
    for item in items:
        if regions is not None:     # FA-A40-14: one row per patch name when the regions are named
            if item.text in seen:
                continue
            seen.add(item.text)
        litem = QListWidgetItem(item.text)
        list_widget.addItem(litem)
        if item.text in current:
            litem.setSelected(True)
    return None


def patch_list_status(dialog: QDialog, list_widget: QListWidget, error,
                      types=None) -> QLabel:
    """The line that says WHY the list is empty, hidden when it is not.

    [[FF-0050]] A failed read and a mesh with no matching patches both leave
    the list empty; without this line the user reads the first as the second
    and has nothing to act on.
    """
    label = QLabel()
    label.setObjectName(STATUS_OBJECT_NAME)
    label.setWordWrap(True)
    if error is not None:
        detail = type(error).__name__
        if str(error):
            detail = f'{detail}: {error}'
        label.setText(dialog.tr(
            'Could not read the boundary patches from the project ({0}). The '
            'empty list is that failure, not a mesh without patches. Nothing '
            'can be picked here; press Cancel. Details are in the log.'
        ).format(detail))
        label.setStyleSheet(f'color:{status_colors.danger()};')
    elif list_widget.count() == 0:
        if types is None:
            label.setText(dialog.tr('This mesh has no boundary patches.'))
        else:
            label.setText(dialog.tr(
                'This mesh has no boundary patches of the type this field '
                'accepts.'))
        label.setStyleSheet(f'color:{status_colors.muted()};')
    else:
        label.setVisible(False)
    return label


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

        error = fill_patch_list(self._list, parse_patch_names(current_text),
                                types)

        layout.addWidget(self._list)
        layout.addWidget(patch_list_status(self, self._list, error, types))

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        # FF-0050: OK on a failed read would return '' and the caller would
        # write it over the field the user already had.
        bb.button(QDialogButtonBox.Ok).setEnabled(error is None)
        layout.addWidget(bb)

    def selected_patches(self) -> str:
        return self._separator.join(i.text() for i in self._list.selectedItems())
