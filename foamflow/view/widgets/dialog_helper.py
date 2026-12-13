#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtCore import QCoreApplication, QRect, Qt
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QApplication, QComboBox, QLineEdit,
                               QMessageBox, QPlainTextEdit, QTableWidget, QTextEdit)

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


def showModelessEditor(owner, dialog, key=None, item=None):
    """Show a retained, recoverable editor without blocking the Mesh tab.

    ``item`` names what the editor edits (a boundary, a zone, a model): an
    open editor of the same item is brought to the front instead of a second
    one being opened (A2-04, A2-05; see ``mayOpenEditor``)."""
    dialog._editorItem = item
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
    markEditorClean(dialog)
    return dialog


def _editorState(dialog) -> list:
    """What the user can change in an editor, as comparable values."""
    state = []
    for w in dialog.findChildren(QLineEdit):
        if not isinstance(w.parent(), (QComboBox, QAbstractSpinBox)):
            state.append(('line', w.objectName(), w.text()))
    for w in dialog.findChildren(QPlainTextEdit):
        state.append(('plain', w.objectName(), w.toPlainText()))
    for w in dialog.findChildren(QTextEdit):
        if not w.isReadOnly():
            state.append(('text', w.objectName(), w.toPlainText()))
    for w in dialog.findChildren(QComboBox):
        state.append(('combo', w.objectName(), w.currentIndex(), w.currentText()))
    for w in dialog.findChildren(QAbstractButton):
        if w.isCheckable():
            state.append(('check', w.objectName(), w.isChecked()))
    for w in dialog.findChildren(QAbstractSpinBox):
        state.append(('spin', w.objectName(), w.text()))
    for w in dialog.findChildren(QTableWidget):
        cells = [(r, c, w.item(r, c).text() if w.item(r, c) is not None else None)
                 for r in range(w.rowCount()) for c in range(w.columnCount())]
        state.append(('table', w.objectName(), w.rowCount(), cells))
    return state


def markEditorClean(dialog):
    """Remember what the editor shows now; ``editorHasEdits`` compares against it."""
    try:
        dialog._editorSnapshot = _editorState(dialog)
    except RuntimeError:            # the C++ dialog is already gone
        pass


def editorHasEdits(dialog) -> bool:
    """True when the user changed something in the editor since it was shown."""
    snapshot = getattr(dialog, '_editorSnapshot', None)
    if snapshot is None:
        return False
    try:
        return _editorState(dialog) != snapshot
    except RuntimeError:
        return False


def _isOpen(dialog) -> bool:
    try:
        return dialog is not None and dialog.isVisible()
    except RuntimeError:            # deleted on the C++ side
        return False


def _bringToFront(dialog):
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


def findOpenEditor(owner, item):
    """The open editor of ``item`` among the owner's modeless editors, if any."""
    if item is None:
        return None
    for dialog in list(getattr(owner, '_modelessEditors', ()) or ()):
        if _isOpen(dialog) and getattr(dialog, '_editorItem', None) == item:
            return dialog
    return None


def mayOpenEditor(owner, item, current=None) -> bool:
    """May the owner open an editor of ``item`` now? (A2-04, A2-05)

    - An open editor of the same item is brought to the front: False.
    - ``current`` is the editor that opening a new one would close (the
      DialogManagerMixin slot). With unsaved edits the user is asked
      "Discard changes in <name>?"; No brings it to the front: False.
    Edits are never dropped without that question.
    """
    existing = findOpenEditor(owner, item)
    if existing is not None:
        _bringToFront(existing)
        return False
    if not _isOpen(current) or not editorHasEdits(current):
        return True
    name = current.windowTitle() or QCoreApplication.translate('DialogHelper', 'the open editor')
    answer = QMessageBox.question(
        owner, QCoreApplication.translate('DialogHelper', 'Unsaved changes'),
        QCoreApplication.translate('DialogHelper', 'Discard changes in {0}?').format(name),
        QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel)
    if answer == QMessageBox.StandardButton.Discard:
        return True
    _bringToFront(current)
    return False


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
