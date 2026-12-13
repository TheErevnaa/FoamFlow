#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Small helpers for the Solution table dialogs (GW.6, widget audit 2026-12-07).

emptyHint
    A grey line in the middle of an empty table ("No overrides - press Add"),
    shown while the table has no visible row (decisions solution/09, 10, 12).
bindRemoveButton
    The table's Remove button is enabled only while a row is selected. A row
    whose cell widget (combo, line edit) takes the focus becomes the selected
    row, so editing a row and pressing Remove removes that row.

Both only change what the dialog shows; they read no store and write nothing.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QLabel, QTableWidget, QTreeWidget,
                               QWidget)


def _visibleRows(view) -> int:
    if isinstance(view, QTreeWidget):
        return sum(1 for i in range(view.topLevelItemCount()) if not view.topLevelItem(i).isHidden())
    if isinstance(view, QTableWidget):
        return sum(1 for r in range(view.rowCount()) if not view.isRowHidden(r))
    model = view.model()
    return model.rowCount() if model is not None else 0


class _EmptyHint(QObject):
    def __init__(self, view, text):
        super().__init__(view)
        self._view = view
        self.label = QLabel(text, view.viewport())
        self.label.setObjectName('emptyTableHint')
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setWordWrap(True)
        self.label.setEnabled(False)          # the theme's disabled (grey) text
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        view.viewport().installEventFilter(self)
        model = view.model()
        for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset, model.layoutChanged):
            signal.connect(self.refresh)
        self.refresh()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.label.setGeometry(obj.rect())
        return False

    def refresh(self, *args):
        try:
            self.label.setGeometry(self._view.viewport().rect())
            self.label.setVisible(_visibleRows(self._view) == 0)
        except RuntimeError:      # the view is being destroyed
            pass


def emptyHint(view, text: str) -> _EmptyHint:
    """Show ``text`` in ``view`` while it has no visible row; call ``.refresh()``
    after hiding a row by hand (QTreeWidgetItem.setHidden emits no model signal)."""
    hint = _EmptyHint(view, text)
    view._emptyHint = hint
    return hint


class _RemoveBinding(QObject):
    def __init__(self, view, button, canRemove=None):
        super().__init__(view)
        self._view = view
        self._button = button
        self._canRemove = canRemove
        view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        view.selectionModel().selectionChanged.connect(self.refresh)
        view.model().rowsRemoved.connect(self.refresh)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focusChanged)
        self.refresh()

    def _rowOf(self, widget):
        view = self._view
        if isinstance(view, QTableWidget):
            for r in range(view.rowCount()):
                for c in range(view.columnCount()):
                    cell = view.cellWidget(r, c)
                    if cell is not None and (cell is widget or cell.isAncestorOf(widget)):
                        return view.model().index(r, 0)
        elif isinstance(view, QTreeWidget):
            for i in range(view.topLevelItemCount()):
                item = view.topLevelItem(i)
                for c in range(view.columnCount()):
                    cell = view.itemWidget(item, c)
                    if cell is not None and (cell is widget or cell.isAncestorOf(widget)):
                        return view.indexFromItem(item)
        return None

    def _focusChanged(self, old, new):
        try:
            if new is None or not isinstance(new, QWidget) or not self._view.isAncestorOf(new):
                return
        except RuntimeError:      # the dialog is gone
            return
        index = self._rowOf(new)
        if index is not None and index.isValid():
            self._view.setCurrentIndex(index)
            self._view.selectionModel().select(
                index, self._view.selectionModel().SelectionFlag.ClearAndSelect
                | self._view.selectionModel().SelectionFlag.Rows)

    def refresh(self, *args):
        try:
            if self._canRemove is not None:
                self._button.setEnabled(bool(self._canRemove()))
            else:
                self._button.setEnabled(self._view.selectionModel().hasSelection())
        except RuntimeError:
            pass


def bindRemoveButton(view, button, canRemove=None) -> _RemoveBinding:
    """``canRemove`` (optional) decides the enabled state instead of 'a row is selected'."""
    binding = _RemoveBinding(view, button, canRemove)
    view._removeBinding = binding
    return binding
