#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Editor for tabulated (p, T) material properties (GG-849, GG-1000).

One group on the Material dialog: an on/off switch, hf and sf, and one row per
v13 table (rho, hs, Cp, Cv, mu, kappa) with its shape and range, a CSV import
and a preview. "Import OpenFOAM file" reads every table of a v13 thermoData
dictionary at once (e.g. tutorials/resources/thermoData/wallBoiling-vapour).
Imports are validated before they replace anything (foamflow.base.material.
tabulated); the data model and the storage live there too.
"""

from __future__ import annotations


from PySide6.QtCore import Qt
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget)

from foamflow.base.material import tabulated


def _table2d(table: dict) -> tabulated.Table2D:
    """A table in the command layer's form, as the group holds it."""
    return tabulated.Table2D(table['pLow'], table['pHigh'], table['TLow'], table['THigh'],
                             [list(r) for r in table['values']])


class TabulatedPropertiesWidget(QGroupBox):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('tabulatedPropertiesGroup')
        self.setTitle(self.tr('Tabulated Properties (p, T)'))
        self._tables: dict[str, tabulated.Table2D] = {}
        self._status: dict[str, QLabel] = {}
        self._preview = {}

        layout = QVBoxLayout(self)
        self._enabled = QCheckBox(self.tr('Use tabulated properties (rhoTabulated, hTabulated, tabulated transport)'))
        self._enabled.setObjectName('tabulatedEnabled')
        self._enabled.setToolTip(self.tr(
            'Write density, enthalpy, Cp, Cv, viscosity and conductivity as uniform '
            'pressure-temperature tables. When on, these replace the density, specific '
            'heat and transport settings above; energy is sensibleEnthalpy and the '
            'thermo type heRhoThermo (the one combination OpenFOAM v13 builds).'))
        layout.addWidget(self._enabled)
        self._switchTip = self._enabled.toolTip()

        self._body = QWidget(self)
        body = QVBoxLayout(self._body)
        body.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._body)

        form = QFormLayout()
        self._hf = QLineEdit(self)
        self._hf.setObjectName('tabulatedHf')
        self._sf = QLineEdit(self)
        self._sf.setObjectName('tabulatedSf')
        for edit, tip in ((self._hf, self.tr('Heat of formation hf (J/kg)')),
                          (self._sf, self.tr('Standard entropy sf (J/(kg·K))'))):
            edit.setValidator(QDoubleValidator(-1e30, 1e30, 12, self))
            edit.setToolTip(tip)
        form.addRow(self.tr('hf [J/kg]'), self._hf)
        form.addRow(self.tr('sf [J/(kg·K)]'), self._sf)
        body.addLayout(form)

        grid = QGridLayout()
        for row, prop in enumerate(tabulated.TABLE_PROPERTIES):
            grid.addWidget(QLabel(f'{prop.label} [{prop.unit}]'), row, 0)
            status = QLabel(self)
            status.setObjectName(f'tabulatedStatus_{prop.key}')
            self._status[prop.key] = status
            grid.addWidget(status, row, 1)
            importButton = QPushButton(self.tr('Import CSV...'), self)
            importButton.setObjectName(f'tabulatedImport_{prop.key}')
            importButton.setToolTip(self.tr(
                'CSV grid: temperatures [K] across the first row, pressures [Pa] down the '
                'first column, both uniformly spaced; the corner cell is ignored.'))
            importButton.clicked.connect(lambda _=False, k=prop.key: self._importCsvClicked(k))
            grid.addWidget(importButton, row, 2)
            previewButton = QPushButton(self.tr('Preview'), self)
            previewButton.setObjectName(f'tabulatedPreview_{prop.key}')
            previewButton.clicked.connect(lambda _=False, k=prop.key: self._previewClicked(k))
            self._preview[prop.key] = previewButton
            grid.addWidget(previewButton, row, 3)
        grid.setColumnStretch(1, 1)
        body.addLayout(grid)

        # v70: the (p, T) box every table can evaluate. v13 stops at or over a
        # table's upper bound (UniformTable2.C checkRange), so the box is
        # half-open: low <= x < high.
        self._window = QLabel(self)
        self._window.setObjectName('tabulatedWindow')
        self._window.setWordWrap(True)
        body.addWidget(self._window)

        buttons = QHBoxLayout()
        foamButton = QPushButton(self.tr('Import OpenFOAM File...'), self)
        foamButton.setObjectName('tabulatedImportFoam')
        foamButton.setToolTip(self.tr('Read every table (and hf, sf) from an OpenFOAM v13 '
                                      'thermo dictionary such as thermoData/wallBoiling-vapour.'))
        foamButton.clicked.connect(self._importFoamClicked)
        buttons.addWidget(foamButton)
        buttons.addStretch()
        body.addLayout(buttons)

        self._enabled.toggled.connect(self._body.setEnabled)
        self._specTable = False
        self._userEnabled = False
        self.setData(tabulated.TabulatedThermo())

    @classmethod
    def attach(cls, dialog, layout, shown: bool) -> 'TabulatedPropertiesWidget':
        """Build the group into the Material dialog's contents (non-solid,
        non-mixture materials with energy on)."""
        widget = cls(dialog)
        layout.addWidget(widget)
        widget.setVisible(shown)
        return widget

    # ------------------------------------------------------------ data

    def setData(self, data: tabulated.TabulatedThermo):
        self._tables = dict(data.tables)
        self._userEnabled = data.enabled
        self._enabled.setChecked(data.enabled or self._specTable)
        self._body.setEnabled(data.enabled or self._specTable)
        self._hf.setText(data.hf)
        self._sf.setText(data.sf)
        for key in tabulated.TABLE_KEYS:
            self._refresh(key)

    def setSpecTable(self, on: bool):
        """v70: density, specific heat and transport are all `Table`. The
        tables are then written without the switch, so it is shown on and
        locked; turning the specifications away restores the user's choice."""
        on = bool(on)
        if on == self._specTable:
            return
        if on:
            self._userEnabled = self._enabled.isChecked()
        self._specTable = on
        self._enabled.setChecked(True if on else self._userEnabled)
        self._enabled.setEnabled(not on)
        self._enabled.setToolTip(self.tr(
            'Density, specific heat and transport are set to Table, which writes these '
            'tables; the switch is not needed.') if on else self._switchTip)
        self._body.setEnabled(self._enabled.isChecked())

    def isSpecTable(self) -> bool:
        return self._specTable

    def window(self):
        return tabulated.window(self.data())

    def data(self) -> tabulated.TabulatedThermo:
        return tabulated.TabulatedThermo(
            enabled=self._enabled.isChecked() or self._specTable,
            hf=self._hf.text().strip() or '0',
            sf=self._sf.text().strip() or '0',
            tables=dict(self._tables))

    def problem(self) -> str | None:
        return self.data().problem()

    def load(self, db, materialXPath: str):
        self.setData(tabulated.load(db, materialXPath))

    def storeLocal(self, db, materialXPath: str):
        # S3-1: the Material dialog's OK sends data() to materials.material.set; the write is the command's
        from foamflow.commands.materials.properties import write_tabulated
        write_tabulated(db, materialXPath, self.data())

    def storeIfShown(self, db, materialXPath: str):
        """Store inside the dialog's transaction. An enabled set that cannot be
        written raises ConfigurationException, which the dialog reports and
        which rolls the whole save back. A hidden group (energy off, solid,
        mixture) leaves what is stored alone."""
        if self.isHidden():
            return
        if (problem := self.problem()) is not None:
            from foamflow.coredb.configurations import ConfigurationException
            raise ConfigurationException(problem)
        self.storeLocal(db, materialXPath)

    # ---------------------------------------------------------- imports

    def importCsvFile(self, key: str, path: str) -> str | None:
        """Replace one table from a CSV file; the refusal text, or None
        (materials.material.read_table reads it)."""
        from foamflow.commands import session
        from foamflow.commands.errors import ValidationFailed
        try:
            table = session().call('materials.material.read_table', {'key': key, 'path': str(path)})
        except ValidationFailed as refusal:
            return refusal.message
        self._tables[key] = _table2d(table)
        self._refresh(key)
        return None

    def importFoamFile(self, path: str) -> str | None:
        """Replace every table the file holds (and hf, sf); the refusal text, or None."""
        from foamflow.commands import session
        from foamflow.commands.errors import ValidationFailed
        message = 'No rho, hs, Cp, Cv, mu or kappa table was found in the file.'
        try:
            read = session().call('materials.material.read_thermo_file',
                                  {'path': str(path), 'labels': {message: self.tr(message)}})
        except ValidationFailed as refusal:
            return refusal.message
        tables = {k: _table2d(t) for k, t in read['tables'].items()}
        scalars = {k: read[k] for k in ('hf', 'sf') if k in read}
        self._tables.update(tables)
        self._hf.setText(scalars.get('hf', self._hf.text()))
        self._sf.setText(scalars.get('sf', self._sf.text()))
        for key in tabulated.TABLE_KEYS:
            self._refresh(key)
        return None

    def previewTable(self, key: str) -> QTableWidget:
        table = self._tables[key]
        view = QTableWidget(table.rows, table.columns)
        view.setObjectName(f'tabulatedPreviewTable_{key}')
        view.setVerticalHeaderLabels([f'{p:g}' for p in table.pAxis()])
        view.setHorizontalHeaderLabels([f'{t:g}' for t in table.TAxis()])
        for i, row in enumerate(table.values):
            for j, value in enumerate(row):
                item = QTableWidgetItem(value)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                view.setItem(i, j, item)
        return view

    # -------------------------------------------------------------- slots

    def _refresh(self, key):
        table = self._tables.get(key)
        self._status[key].setText(table.summary() if table else self.tr('(not set)'))
        self._preview[key].setEnabled(table is not None)
        self._refreshWindow()

    def _refreshWindow(self):
        if not self._tables:
            self._window.setText('')
            return
        w = tabulated.window(tabulated.TabulatedThermo(tables=dict(self._tables)))
        self._window.setText(
            self.tr('Valid range (all tables): {0}. Every case pressure and temperature '
                    'must lie inside it, below the upper bounds.').format(w.summary()) if w else
            self.tr('The tables share no common pressure-temperature range.'))

    def _importCsvClicked(self, key):
        path, _ = QFileDialog.getOpenFileName(self, self.tr('Import Table'), '',
                                              self.tr('CSV (*.csv *.txt *.dat);;All files (*)'))
        if path:
            self._report(self.importCsvFile(key, path))

    def _importFoamClicked(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr('Import OpenFOAM Thermo Data'), '',
                                              self.tr('All files (*)'))
        if path:
            self._report(self.importFoamFile(path))

    def _report(self, error):
        if error:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, self.tr('Table Not Imported'), error)

    def _previewClicked(self, key):
        if key not in self._tables:
            return
        prop = next(p for p in tabulated.TABLE_PROPERTIES if p.key == key)
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('{0} [{1}]: rows p [Pa], columns T [K]').format(prop.label, prop.unit))
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(self._tables[key].summary()))
        layout.addWidget(self.previewTable(key))
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(dialog.reject)
        layout.addWidget(box)
        dialog.resize(800, 500)
        dialog.open()
# R-SOL (one code path, 2026-11-18): the group's store is storeLocal, an old write path: the
# Material dialog's OK sends this group with the whole dialog to 'materials.material.set' (the
# group's write depends on the dialog's specification choices, so it is not sent alone).
TabulatedPropertiesWidget.store = TabulatedPropertiesWidget.storeLocal
