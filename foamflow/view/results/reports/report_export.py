# -*- coding: utf-8 -*-
"""Shared report export helpers for Results report dialogs."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)


# S6A (S6-1): the table-as-text rules live in the command layer
# (foamflow/commands/results_reports/rows.py); these names stay importable here.
from foamflow.commands.results_reports.rows import (  # noqa: F401
    _formatCell, _formatRows, _mdCell, _selectColumns, _selectRows, _unitsFromHeaders, renderExport,
    rowsToCsv, rowsToMarkdown, writeExport)


def _command(op_id, params):
    from foamflow.commands import session
    return session().call(op_id, params)


def copyRows(headers, rows, sep='\t'):
    """Copy: the text comes from results.reports.rows_text."""
    QApplication.clipboard().setText(_command('results.reports.rows_text',
                                              {'headers': list(headers), 'rows': [list(r) for r in rows], 'sep': sep}))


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
        # GW.6 results/09 (widget audit 2026-12-07, owner approved): two boxes, File then
        # Content; CSV delimiter shown only for CSV and from / to only for a row range
        # (hidden, not greyed); precision states its unit.  Every widget and option kept.
        fileBox = QGroupBox(self.tr('File'))
        fileBox.setObjectName('fileBox')
        form = QFormLayout(fileBox)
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
        self._delimiter = QLineEdit(',')
        self._delimiter.setObjectName('delimiter')
        # csv.writer accepts a one-character delimiter only.
        self._delimiter.setMaxLength(1)
        self._delimiter.setMaximumWidth(60)
        form.addRow(self.tr('CSV delimiter'), self._delimiter)
        self._fileForm = form
        self._append = QCheckBox(self.tr('Append if file exists'))
        self._append.setObjectName('append')
        form.addRow('', self._append)
        layout.addWidget(fileBox)

        contentBox = QGroupBox(self.tr('Content'))
        contentBox.setObjectName('contentBox')
        form = QFormLayout(contentBox)
        self._columns = QListWidget()
        self._columns.setObjectName('columns')
        for index, header in enumerate(headers):
            item = QListWidgetItem(str(header))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, index)
            self._columns.addItem(item)
        # the list fits the report's column count (at most 8 rows before it scrolls)
        rowHeight = max(16, self._columns.sizeHintForRow(0)) if len(headers) else 18
        self._columns.setFixedHeight(min(8, max(2, len(headers))) * rowHeight + 6)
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
        rowRange.addStretch()
        self._rowRangeWidget = QWidget()
        self._rowRangeWidget.setObjectName('rowRange')
        self._rowRangeWidget.setLayout(rowRange)
        rowRange.setContentsMargins(0, 0, 0, 0)
        form.addRow('', self._rowRangeWidget)
        self._contentForm = form
        self._headers = QCheckBox(self.tr('Include headers'))
        self._headers.setObjectName('headers')
        self._headers.setChecked(True)
        form.addRow('', self._headers)
        self._units = QCheckBox(self.tr('Include units row when detected'))
        self._units.setObjectName('units')
        self._units.setChecked(False)
        form.addRow('', self._units)
        self._precision = QSpinBox(minimum=1, maximum=16)
        self._precision.setObjectName('precision')
        self._precision.setValue(9)
        self._precision.setSuffix(self.tr(' significant digits'))
        form.addRow(self.tr('Numeric precision'), self._precision)
        layout.addWidget(contentBox)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._rowScopeChanged()
        self._formatChanged()

    def _browse(self):
        kind, suffix = self._format.currentData()
        fileName, _ = QFileDialog.getSaveFileName(
            self, self.tr('Export Report'), self._path.text(),
            'CSV (*.csv);;Markdown (*.md);;Text (*.txt)')
        if fileName:
            # FA-RL3-4: the suffix the user typed or the filter they chose selects the format
            chosen = Path(fileName).suffix.lower()
            for index in range(self._format.count()):
                if self._format.itemData(index)[1] == chosen:
                    self._format.setCurrentIndex(index)
                    kind, suffix = self._format.currentData()
                    break
            self._path.setText(str(Path(fileName).with_suffix(suffix)))

    def _formatChanged(self):
        text = self._path.text().strip()
        kind, suffix = self._format.currentData()
        self._delimiter.setEnabled(kind == 'csv')
        self._fileForm.setRowVisible(self._delimiter, kind == 'csv')   # GW.6 results/09: hidden unless CSV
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
        self._contentForm.setRowVisible(self._rowRangeWidget, enabled)   # GW.6 results/09: only for a row range


def exportRows(parent, title, headers, rows, kind):
    dialog = ReportExportDialog(parent, title, headers, len(rows), kind)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    options = dialog.options()
    path = options.pop('path')
    if path is None:
        return
    from foamflow.commands import CommandError
    try:     # S6A: results.reports.rows_export (the file picker's answer is its path parameter)
        _command('results.reports.rows_export', {'path': str(path), 'headers': list(headers),
                                                 'rows': [list(r) for r in rows], 'options': options})
    except CommandError as err:
        exc = err.cause or err
        if not isinstance(exc, (OSError, ValueError)):
            raise exc from None
        QMessageBox.warning(parent, title, f'The export was not written:\n{exc}')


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
