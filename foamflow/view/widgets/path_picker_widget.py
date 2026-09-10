#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Reusable path picker widget with Browse/Clear buttons and validation."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QLineEdit, QPushButton, QFileDialog, QSizePolicy
)


class PathPickerWidget(QWidget):
    """A line-edit with Browse and Clear buttons for file path selection.

    Features:
        - Editable/display line for file paths
        - Browse button opens native file dialog
        - Clear button resets to blank
        - Visual validation for non-empty missing paths
        - setPath() / path() API
        - Normalizes DB values: empty string or '""' -> blank display

    Signals:
        pathChanged(str): Emitted when the path changes.
    """

    pathChanged = Signal(str)

    _STYLE_NORMAL = ''
    _STYLE_INVALID = 'QLineEdit { border: 1px solid #cc3333; background-color: #fff0f0; }'

    def __init__(self, parent=None, caption='Select File', filter_='All Files (*)'):
        super().__init__(parent)
        self._caption = caption
        self._filter = filter_

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self._lineEdit = QLineEdit()
        self._lineEdit.setObjectName('lineEdit')
        self._lineEdit.setPlaceholderText(self.tr('No file selected'))
        self._lineEdit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._lineEdit.textChanged.connect(self._onTextChanged)

        self._browseButton = QPushButton(self.tr('Browse…'))
        self._browseButton.setObjectName('browseButton')
        self._browseButton.setFixedWidth(80)
        self._browseButton.clicked.connect(self._onBrowse)

        self._clearButton = QPushButton(self.tr('Clear'))
        self._clearButton.setObjectName('clearButton')
        self._clearButton.setFixedWidth(60)
        self._clearButton.clicked.connect(self._onClear)

        layout.addWidget(self._lineEdit)
        layout.addWidget(self._browseButton)
        layout.addWidget(self._clearButton)

    def path(self) -> str:
        """Return the current normalized path (empty string if blank)."""
        return self._lineEdit.text().strip()

    def setPath(self, value: str):
        """Set the path, normalizing DB values.
        
        Strips surrounding quotes, whitespace, and treats '""' as blank.
        """
        normalized = self._normalize(value)
        self._lineEdit.setText(normalized)

    def setReadOnly(self, readOnly: bool):
        """Set the widget to read-only mode."""
        self._lineEdit.setReadOnly(readOnly)
        self._browseButton.setEnabled(not readOnly)
        self._clearButton.setEnabled(not readOnly)

    def setCaption(self, caption: str):
        """Set the file dialog caption."""
        self._caption = caption

    def setFilter(self, filter_: str):
        """Set the file dialog filter."""
        self._filter = filter_

    @staticmethod
    def _normalize(value: str) -> str:
        """Normalize a DB value for display.
        
        - None -> ''
        - '""' -> ''
        - '"path"' -> 'path'  (strip outer quotes)
        - whitespace-only -> ''
        """
        if value is None:
            return ''
        value = value.strip()
        if value == '""' or value == "''":
            return ''
        # Strip surrounding quotes if present
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        return value

    def _onTextChanged(self, text: str):
        """Update validation style and emit pathChanged."""
        import os
        path = text.strip()
        if path and not os.path.isfile(path):
            self._lineEdit.setStyleSheet(self._STYLE_INVALID)
        else:
            self._lineEdit.setStyleSheet(self._STYLE_NORMAL)
        self.pathChanged.emit(path)

    def _onBrowse(self):
        """Open native file dialog."""
        path, _ = QFileDialog.getOpenFileName(
            self, self._caption, self._lineEdit.text(), self._filter)
        if path:
            self._lineEdit.setText(path)

    def _onClear(self):
        """Clear the path field."""
        self._lineEdit.clear()
