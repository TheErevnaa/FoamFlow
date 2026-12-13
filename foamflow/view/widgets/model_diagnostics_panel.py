#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGroupBox,
                               QLabel, QComboBox, QTextEdit, QListWidget, QListWidgetItem, QSplitter)

class ModelDiagnosticsPanel(QWidget):
    """Reusable panel for model setup diagnostics, validation checks, and dictionary previews."""

    def __init__(self, parent=None, **qt_properties):
        super().__init__(parent, **qt_properties)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        splitter = QSplitter(Qt.Vertical)
        layout.addWidget(splitter)

        # 1. Validation Status Group
        self.validation_group = QGroupBox(self.tr("Validation Status"))
        val_layout = QVBoxLayout(self.validation_group)
        val_layout.setContentsMargins(6, 8, 6, 6)
        self.validation_list = QListWidget()
        self.validation_list.setObjectName('validation_list')
        val_layout.addWidget(self.validation_list)
        splitter.addWidget(self.validation_group)

        # 2. Dictionary Preview Group
        self.preview_group = QGroupBox(self.tr("Dictionary Preview"))
        prev_layout = QVBoxLayout(self.preview_group)
        prev_layout.setContentsMargins(6, 8, 6, 6)

        top_layout = QHBoxLayout()
        top_layout.addWidget(QLabel(self.tr("Select File Target:")))
        self.target_combo = QComboBox()
        self.target_combo.setObjectName('target_combo')
        top_layout.addWidget(self.target_combo)
        top_layout.addStretch()
        prev_layout.addLayout(top_layout)

        self.preview_text = QTextEdit()
        self.preview_text.setReadOnly(True)
        self.preview_text.setFontFamily("Courier New")
        prev_layout.addWidget(self.preview_text)
        splitter.addWidget(self.preview_group)

        # Set initial sizes for splitter (e.g. 150px top, 350px bottom)
        splitter.setSizes([150, 350])

    def clearValidation(self):
        self.validation_list.clear()

    def addValidationError(self, text: str):
        item = QListWidgetItem(text)
        item.setForeground(Qt.red)
        self.validation_list.addItem(item)

    def addValidationWarning(self, text: str):
        item = QListWidgetItem(text)
        # Use dark yellow/orange for readability
        item.setForeground(Qt.darkYellow)
        self.validation_list.addItem(item)

    def addValidationSuccess(self, text: str):
        item = QListWidgetItem(text)
        item.setForeground(Qt.darkGreen)
        self.validation_list.addItem(item)

    def setPreviewText(self, text: str):
        self.preview_text.setPlainText(text)
