#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication

logger = logging.getLogger(__name__)


def closeDialog(dialog):
    """Safely closes and schedules deletion for a dialog to prevent memory leaks."""
    if dialog is not None:
        try:
            if hasattr(dialog, 'close'):
                dialog.close()
        except Exception as e:
            logger.debug(f"Error closing dialog: {e}")

        try:
            if hasattr(dialog, 'deleteLater'):
                dialog.deleteLater()
        except Exception as e:
            logger.debug(f"Error calling deleteLater on dialog: {e}")


def showModelessEditor(owner, dialog, key=None):
    """Show a retained, recoverable editor without blocking the Mesh tab."""
    dialog.setWindowModality(Qt.WindowModality.NonModal)
    dialog.setModal(False)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    editors = getattr(owner, '_modelessEditors', None)
    if editors is None:
        editors = set()
        owner._modelessEditors = editors
    editors.add(dialog)

    geometry_key = key or type(dialog).__name__
    restored = False
    try:
        from foamflow.coredb.app_settings import AppSettings
        values = AppSettings.getEditorGeometries().get(geometry_key)
        if (isinstance(values, (list, tuple)) and len(values) == 4
                and all(isinstance(value, int) for value in values)):
            geometry = QRect(*values)
            if geometry.isValid() and any(
                    screen.availableGeometry().intersects(geometry)
                    for screen in QApplication.screens()):
                dialog.setGeometry(geometry)
                restored = True
    except Exception:
        logger.debug('Editor geometry restore skipped', exc_info=True)

    if not restored:
        screen = (owner.screen() if hasattr(owner, 'screen') else None) \
            or QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            hint = dialog.sizeHint()
            width = min(max(480, hint.width()), max(480, available.width() - 320))
            height = min(max(420, hint.height()), max(420, available.height() - 80))
            dialog.setGeometry(available.left() + 20, available.top() + 40,
                               width, height)

    def remember(*_):
        editors.discard(dialog)
        try:
            from foamflow.coredb.app_settings import AppSettings
            values = AppSettings.getEditorGeometries()
            geometry = dialog.geometry()
            values[geometry_key] = [
                geometry.x(), geometry.y(), geometry.width(), geometry.height()]
            AppSettings.setEditorGeometries(values)
        except Exception:
            logger.debug('Editor geometry save skipped', exc_info=True)

    dialog.finished.connect(remember)
    dialog.destroyed.connect(lambda *_: editors.discard(dialog))
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


class DialogManagerMixin:
    """Mixin to manage dialog references and clean them up safely when overwritten or closed."""

    @property
    def _dialog(self):
        return getattr(self, '_DialogManagerMixin__dialog', None)

    @_dialog.setter
    def _dialog(self, value):
        old_dialog = getattr(self, '_DialogManagerMixin__dialog', None)
        if old_dialog is not None and old_dialog is not value:
            closeDialog(old_dialog)
        self._DialogManagerMixin__dialog = value

    @property
    def _addDialog(self):
        return getattr(self, '_DialogManagerMixin__addDialog', None)

    @_addDialog.setter
    def _addDialog(self, value):
        old_dialog = getattr(self, '_DialogManagerMixin__addDialog', None)
        if old_dialog is not None and old_dialog is not value:
            closeDialog(old_dialog)
        self._DialogManagerMixin__addDialog = value
