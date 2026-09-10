# -*- coding: utf-8 -*-
"""Shared report export helpers for Results report dialogs."""
from __future__ import annotations

import csv
import io
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QSpinBox,
                               QVBoxLayout)


def rowsToCsv(headers, rows) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows(rows)
    return buf.getvalue()


def rowsToMarkdown(headers, rows) -> str:
    lines = [
        '| ' + ' | '.join(str(h) for h in headers) + ' |',
        '| ' + ' | '.join('---' for _ in headers) + ' |',
    ]
    for row in rows:
        lines.append('| ' + ' | '.join(str(c) for c in row) + ' |')
    return '\n'.join(lines)


def _formatCell(value, precision: int):
    if isinstance(value, float):
        return f'{value:.{precision}g}'
    return value


def _formatRows(rows, precision: int):
    return [[_formatCell(cell, precision) for cell in row] for row in rows]


def _unitsFromHeaders(headers):
    units = []
    for header in headers:
        text = str(header)
        if '(' in text and ')' in text and text.rfind(')') > text.rfind('('):
            units.append(text[text.rfind('(') + 1:text.rfind(')')])
        else:
            units.append('')
    return units


def _selectColumns(headers, rows, columns):
    headers = [headers[i] for i in columns if 0 <= i < len(headers)]
    selectedRows = []
    for row in rows:
        selectedRows.append([row[i] if i < len(row) else '' for i in columns])
    return headers, selectedRows


def _selectRows(rows, options):
    scope = options.get('rowScope', 'all')
    if scope == 'nonempty':
        return [row for row in rows if any(str(cell).strip() for cell in row)]
    if scope == 'range':
        start = min(options.get('rowStart', 0), options.get('rowEnd', 0))
        end = max(options.get('rowStart', 0), options.get('rowEnd', 0))
        return rows[max(0, start):max(0, end) + 1]
    return rows


def copyRows(headers, rows, sep='\t'):
    lines = [sep.join(str(h) for h in headers)]
    lines.extend(sep.join(str(c) for c in row) for row in rows)
    QApplication.clipboard().setText('\n'.join(lines))


class ReportExportDialog(QDialog):
    FORMATS = (
        ('CSV', 'csv', '.csv'),
        ('Markdown', 'md', '.md'),
        ('Text', 'txt', '.txt'),
    )

    def __init__(self, parent, title, headers, rowCount: int,
                 defaultKind='csv'):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._rowCount = max(0, int(rowCount))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        pathRow = QHBoxLayout()
        self._path = QLineEdit()
        self._path.setObjectName('path')
        pathRow.addWidget(self._path, 1)
        browse = QPushButton(self.tr('Browse...'))
        browse.setObjectName('initBrowse')
        browse.clicked.connect(self._browse)
        pathRow.addWidget(browse)
        form.addRow(self.tr('Destination'), pathRow)
        self._format = QComboBox()
        self._format.setObjectName('format')
        for label, kind, suffix in self.FORMATS:
            self._format.addItem(label, (kind, suffix))
        index = next((i for i, item in enumerate(self.FORMATS)
                      if item[1] == defaultKind), 0)
        self._format.setCurrentIndex(index)
        self._format.currentIndexChanged.connect(self._formatChanged)
        form.addRow(self.tr('Format'), self._format)
        self._headers = QCheckBox(self.tr('Include headers'))
        self._headers.setObjectName('headers')
        self._headers.setChecked(True)
        form.addRow('', self._headers)
        self._units = QCheckBox(self.tr('Include units row when detected'))
        self._units.setObjectName('units')
        self._units.setChecked(False)
        form.addRow('', self._units)
        self._columns = QListWidget()
        self._columns.setObjectName('columns')
        self._columns.setMinimumHeight(90)
        for index, header in enumerate(headers):
            item = QListWidgetItem(str(header))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, index)
            self._columns.addItem(item)
        form.addRow(self.tr('Columns'), self._columns)
        self._rowScope = QComboBox()
        self._rowScope.setObjectName('rowScope')
        self._rowScope.addItem(self.tr('All rows'), 'all')
        self._rowScope.addItem(self.tr('Non-empty rows'), 'nonempty')
        self._rowScope.addItem(self.tr('Row range'), 'range')
        self._rowScope.currentIndexChanged.connect(self._rowScopeChanged)
        form.addRow(self.tr('Rows'), self._rowScope)
        rowRange = QHBoxLayout()
        self._rowStart = QSpinBox(minimum=1, maximum=max(1, self._rowCount))
        self._rowStart.setObjectName('rowStart')
        self._rowEnd = QSpinBox(minimum=1, maximum=max(1, self._rowCount))
        self._rowEnd.setObjectName('rowEnd')
        self._rowEnd.setValue(max(1, self._rowCount))
        rowRange.addWidget(QLabel(self.tr('from')))
        rowRange.addWidget(self._rowStart)
        rowRange.addWidget(QLabel(self.tr('to')))
        rowRange.addWidget(self._rowEnd)
        form.addRow('', rowRange)
        self._append = QCheckBox(self.tr('Append if file exists'))
        self._append.setObjectName('append')
        form.addRow('', self._append)
        self._delimiter = QLineEdit(',')
        self._delimiter.setObjectName('delimiter')
        self._delimiter.setMaxLength(4)
        form.addRow(self.tr('CSV delimiter'), self._delimiter)
        self._precision = QSpinBox(minimum=1, maximum=16)
        self._precision.setObjectName('precision')
        self._precision.setValue(9)
        form.addRow(self.tr('Numeric precision'), self._precision)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._rowScopeChanged()

    def _browse(self):
        kind, suffix = self._format.currentData()
        fileName, _ = QFileDialog.getSaveFileName(
            self, self.tr('Export Report'), self._path.text(),
            'CSV (*.csv);;Markdown (*.md);;Text (*.txt)')
        if fileName:
            self._path.setText(str(Path(fileName).with_suffix(suffix)))

    def _formatChanged(self):
        text = self._path.text().strip()
        kind, suffix = self._format.currentData()
        self._delimiter.setEnabled(kind == 'csv')
        if text:
            self._path.setText(str(Path(text).with_suffix(suffix)))

    def options(self):
        kind, suffix = self._format.currentData()
        text = self._path.text().strip()
        path = Path(text).with_suffix(suffix) if text else None
        columns = []
        for index in range(self._columns.count()):
            item = self._columns.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                columns.append(int(item.data(Qt.ItemDataRole.UserRole)))
        if not columns:
            columns = list(range(self._columns.count()))
        return {
            'path': path,
            'kind': kind,
            'headers': self._headers.isChecked(),
            'units': self._units.isChecked(),
            'columns': columns,
            'rowScope': self._rowScope.currentData(),
            'rowStart': self._rowStart.value() - 1,
            'rowEnd': self._rowEnd.value() - 1,
            'append': self._append.isChecked(),
            'delimiter': self._delimiter.text() or ',',
            'precision': self._precision.value(),
        }

    def _rowScopeChanged(self):
        enabled = self._rowScope.currentData() == 'range'
        self._rowStart.setEnabled(enabled)
        self._rowEnd.setEnabled(enabled)


def exportRows(parent, title, headers, rows, kind):
    dialog = ReportExportDialog(parent, title, headers, len(rows), kind)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    options = dialog.options()
    path = options['path']
    if path is None:
        return
    headers, rows = _selectColumns(headers, rows, options['columns'])
    rows = _selectRows(rows, options)
    rows = _formatRows(rows, options['precision'])
    unitRow = _unitsFromHeaders(headers) if options['units'] else None
    mode = 'a' if options['append'] else 'w'
    if options['kind'] == 'csv':
        with path.open(mode, newline='', encoding='utf-8') as f:
            writer = csv.writer(f, delimiter=options['delimiter'])
            if options['headers']:
                writer.writerow(headers)
            if unitRow is not None:
                writer.writerow(unitRow)
            writer.writerows(rows)
    elif options['kind'] == 'txt':
        lines = []
        if options['headers']:
            lines.append('\t'.join(str(h) for h in headers))
        if unitRow is not None:
            lines.append('\t'.join(str(u) for u in unitRow))
        lines.extend('\t'.join(str(c) for c in row) for row in rows)
        with path.open(mode, encoding='utf-8') as f:
            if options['append'] and path.exists() and path.stat().st_size:
                f.write('\n')
            f.write('\n'.join(lines))
    else:
        markdownRows = rows
        if unitRow is not None:
            markdownRows = [unitRow] + markdownRows
        with path.open(mode, encoding='utf-8') as f:
            if options['append'] and path.exists() and path.stat().st_size:
                f.write('\n\n')
            f.write(rowsToMarkdown(headers if options['headers'] else [''] * len(headers),
                                   markdownRows))


def attachExportButtons(parent, layout, title, headersProvider, rowsProvider,
                        insertIndex: int = 1):
    """Attach Copy/CSV/Markdown buttons to an existing dialog button row."""
    copy = QPushButton(parent.tr('Copy'), parent)
    copy.setObjectName('attachExportButtonsCopy')
    csv = QPushButton(parent.tr('Export CSV'), parent)
    csv.setObjectName('attachExportButtonsCsv')
    md = QPushButton(parent.tr('Export Markdown'), parent)
    md.setObjectName('attachExportButtonsMd')

    copy.clicked.connect(lambda: copyRows(headersProvider(), rowsProvider()))
    csv.clicked.connect(lambda: exportRows(parent, title, headersProvider(),
                                           rowsProvider(), 'csv'))
    md.clicked.connect(lambda: exportRows(parent, title, headersProvider(),
                                          rowsProvider(), 'md'))

    for offset, button in enumerate((copy, csv, md)):
        layout.insertWidget(insertIndex + offset, button)
    return copy, csv, md
