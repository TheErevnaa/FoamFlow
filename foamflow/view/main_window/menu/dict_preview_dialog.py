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
from foamflow.commands.case_tools import rules as caseTools
from foamflow.view.setup.models.themed_style import themedStyle
from foamflow.view.theming import status_colors, themeManager


class OpenFOAMDictHighlighter(QSyntaxHighlighter):
    """Syntax highlighter for OpenFOAM dictionary files (colours follow the theme)."""

    def __init__(self, document):
        super().__init__(document)
        themeManager.themeChanged.connect(self._onTheme)

    def _onTheme(self, *_):
        self.rehighlight()

    def highlightBlock(self, text):
        stripped = text.strip()
        if stripped.startswith('//'):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(status_colors.success()))
            self.setFormat(0, len(text), fmt)
        elif stripped.startswith('/*') or stripped.startswith('*'):
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(status_colors.success()))
            self.setFormat(0, len(text), fmt)
        else:
            keywords = ['FoamFile', 'version', 'format', 'class', 'object',
                        'application', 'solver', 'type', 'value', 'uniform',
                        'internalField', 'boundaryField', 'dimensions']
            for kw in keywords:
                idx = text.find(kw)
                if idx >= 0:
                    fmt = QTextCharFormat()
                    fmt.setForeground(QColor(status_colors.warning()))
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
        themedStyle(info, lambda: f'color: {status_colors.muted()}; padding: 4px;')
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
        themeManager.themeChanged.connect(self._recolourMissing)

    def _recolourMissing(self, *_):
        for i in range(self._tree.topLevelItemCount()):
            item = self._tree.topLevelItem(i)
            if item.text(0).endswith('(missing)'):
                item.setForeground(0, QColor(status_colors.muted()))

    def _buildTree(self):
        if self._caseRoot is None or not self._caseRoot.exists():
            QTreeWidgetItem(self._tree, ['No case directory found'])
            return

        for node in caseTools.preview_tree(self._caseRoot):
            dirItem = QTreeWidgetItem(self._tree, [node['name']])
            if node['kind'] == 'missing':
                dirItem.setForeground(0, QColor(status_colors.muted()))
            else:
                dirItem.setData(0, Qt.ItemDataRole.UserRole, str(self._caseRoot / node['path']))
                self._addChildren(dirItem, node['children'])

        self._tree.expandAll()

    def _addChildren(self, parentItem, children):
        for node in children:
            item = QTreeWidgetItem(parentItem, [node['name']])
            item.setData(0, Qt.ItemDataRole.UserRole, str(self._caseRoot / node['path']))
            self._addChildren(item, node['children'])

    def _onFileSelected(self, current, previous):
        if current is None:
            return
        filepath = current.data(0, Qt.ItemDataRole.UserRole)
        if filepath is None:
            return

        self._onDiskEditor.setPlainText(caseTools.preview_text(Path(filepath)))
