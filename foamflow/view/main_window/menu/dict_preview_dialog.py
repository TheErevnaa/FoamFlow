#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QSplitter,
    QTreeWidget, QTreeWidgetItem, QTextEdit, QTabWidget,
    QPushButton, QLabel
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QColor, QTextCharFormat, QSyntaxHighlighter
from foamflow.view.theming import status_colors


class OpenFOAMDictHighlighter(QSyntaxHighlighter):
    """Syntax highlighter for OpenFOAM dictionary files."""

    def highlightBlock(self, text):
        stripped = text.strip()
        if stripped.startswith('//'):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor('#6A8759'))
            self.setFormat(0, len(text), fmt)
        elif stripped.startswith('/*') or stripped.startswith('*'):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor('#6A8759'))
            self.setFormat(0, len(text), fmt)
        else:
            keywords = ['FoamFile', 'version', 'format', 'class', 'object',
                        'application', 'solver', 'type', 'value', 'uniform',
                        'internalField', 'boundaryField', 'dimensions']
            for kw in keywords:
                idx = text.find(kw)
                if idx >= 0:
                    fmt = QTextCharFormat()
                    fmt.setForeground(QColor('#CC7832'))
                    fmt.setFontWeight(QFont.Weight.Bold)
                    self.setFormat(idx, len(kw), fmt)


class DictPreviewDialog(QDialog):
    """Preview the current on-disk OpenFOAM dictionary files."""

    def __init__(self, parent, caseRoot: Path):
        super().__init__(parent)
        self._caseRoot = caseRoot
        self.setWindowTitle('Preview Generated OpenFOAM Files')
        self.resize(900, 600)

        layout = QVBoxLayout(self)

        info = QLabel('Browse the OpenFOAM case directory structure and inspect file contents.')
        info.setStyleSheet(f'color: {status_colors.muted()}; padding: 4px;')
        layout.addWidget(info)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self._tree = QTreeWidget()
        self._tree.setHeaderLabel('Case Files')
        self._tree.setMinimumWidth(250)
        self._tree.currentItemChanged.connect(self._onFileSelected)
        splitter.addWidget(self._tree)

        self._tabs = QTabWidget()
        self._tabs.setObjectName('tabs')

        self._onDiskEditor = QTextEdit()
        self._onDiskEditor.setReadOnly(True)
        self._onDiskEditor.setFont(QFont('Consolas', 10))
        self._onDiskHighlighter = OpenFOAMDictHighlighter(self._onDiskEditor.document())
        self._tabs.addTab(self._onDiskEditor, 'On Disk')

        splitter.addWidget(self._tabs)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)

        layout.addWidget(splitter)

        btnLayout = QHBoxLayout()
        btnLayout.addStretch()
        closeBtn = QPushButton('Close')
        closeBtn.setObjectName('initCloseBtn')
        closeBtn.clicked.connect(self.close)
        btnLayout.addWidget(closeBtn)
        layout.addLayout(btnLayout)

        self._buildTree()

    def _buildTree(self):
        if self._caseRoot is None or not self._caseRoot.exists():
            QTreeWidgetItem(self._tree, ['No case directory found'])
            return

        dirs_to_scan = ['0', 'constant', 'system']

        for dirname in dirs_to_scan:
            dirpath = self._caseRoot / dirname
            if dirpath.exists() and dirpath.is_dir():
                dirItem = QTreeWidgetItem(self._tree, [dirname + '/'])
                dirItem.setData(0, Qt.ItemDataRole.UserRole, str(dirpath))
                self._addChildren(dirItem, dirpath, depth=0)
            else:
                dirItem = QTreeWidgetItem(self._tree, [f'{dirname}/ (missing)'])
                dirItem.setForeground(0, QColor('#999'))

        self._tree.expandAll()

    def _addChildren(self, parentItem, dirpath, depth):
        if depth > 2:
            return
        try:
            entries = sorted(dirpath.iterdir(), key=lambda p: (p.is_file(), p.name))
            for entry in entries:
                if entry.name.startswith('.') or entry.name == '__pycache__':
                    continue
                if entry.is_file():
                    item = QTreeWidgetItem(parentItem, [entry.name])
                    item.setData(0, Qt.ItemDataRole.UserRole, str(entry))
                elif entry.is_dir():
                    item = QTreeWidgetItem(parentItem, [entry.name + '/'])
                    item.setData(0, Qt.ItemDataRole.UserRole, str(entry))
                    self._addChildren(item, entry, depth + 1)
        except PermissionError:
            pass

    def _onFileSelected(self, current, previous):
        if current is None:
            return
        filepath = current.data(0, Qt.ItemDataRole.UserRole)
        if filepath is None:
            return

        path = Path(filepath)
        if path.is_file():
            try:
                content = path.read_text(errors='replace')
                self._onDiskEditor.setPlainText(content)
            except Exception as e:
                self._onDiskEditor.setPlainText(f'Error reading file: {e}')
        else:
            self._onDiskEditor.setPlainText(f'Directory: {filepath}')
