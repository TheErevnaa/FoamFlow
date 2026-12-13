#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Injected-fluid field values of a massSource fvModel (GG-427).

One row per field the injected fluid carries (T, U, a species, k, epsilon): the
fvFieldSource type and its value. A field without a row keeps the v13 `internal`
source (the local value), the behaviour before this widget existed. Stored as
repeated ``massSource/fieldSource[@field][@type]`` elements; the key each type reads
(uniformInletValue, uniformValue, intensity, mixingLength) is chosen by the writer
(multicomponentFluid/filter 0/T, 0/U, 0/k, 0/epsilon).
"""
from PySide6.QtWidgets import (QComboBox, QHeaderView, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from foamflow.view.widgets.narrow_widgets import wrapRow

SOURCE_TYPES = ('uniformInletOutlet', 'uniformFixedValue',
                'turbulentIntensityKineticEnergy', 'turbulentMixingLengthDissipationRate')
_COLS = ('Field', 'Source type', 'Value')


class MassSourceFieldValuesWidget(QWidget):
    def __init__(self, parent=None, prefix='massSource'):
        super().__init__(parent)
        self.setObjectName(prefix + 'FieldValues')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._table = QTableWidget(0, len(_COLS), self)
        self._table.setObjectName(prefix + 'FieldValuesTable')
        self._table.setHorizontalHeaderLabels([self.tr(c) for c in _COLS])
        header = self._table.horizontalHeader()
        header.setMinimumSectionSize(40)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(_COLS) - 1, QHeaderView.ResizeMode.Stretch)
        self._table.setMaximumHeight(140)
        self._table.setToolTip(self.tr(
            'Values of the injected fluid, per field (for example T 450, U (0 50 0), a species fraction). '
            'A field without a row uses the local value (source type internal).'))
        lay.addWidget(self._table)
        add = QPushButton(self.tr('Add Field'), self)
        add.setObjectName(prefix + 'FieldValueAdd')
        add.clicked.connect(lambda: self.addRow('', SOURCE_TYPES[0], ''))
        rm = QPushButton(self.tr('Remove Selected'), self)
        rm.setObjectName(prefix + 'FieldValueRemove')
        rm.clicked.connect(self._removeSelected)
        lay.addWidget(wrapRow([add, rm], parent=self))  # button row wraps when narrow

    def addRow(self, field, stype, value):
        r = self._table.rowCount()
        self._table.insertRow(r)
        self._table.setItem(r, 0, QTableWidgetItem(str(field)))
        combo = QComboBox(self._table)
        combo.addItems(SOURCE_TYPES)
        if stype not in SOURCE_TYPES:
            combo.addItem(stype)
        combo.setCurrentText(stype)
        self._table.setCellWidget(r, 1, combo)
        self._table.setItem(r, 2, QTableWidgetItem(str(value)))

    def _removeSelected(self):
        for r in sorted({i.row() for i in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(r)

    def load(self, entries):
        self._table.setRowCount(0)
        for e in entries or ():
            self.addRow(e['field'], e['type'], e['value'])

    def entries(self):
        out = []
        for r in range(self._table.rowCount()):
            f, v = self._table.item(r, 0), self._table.item(r, 2)
            field = f.text().strip() if f else ''
            if field:
                out.append({'field': field, 'type': self._table.cellWidget(r, 1).currentText(),
                            'value': v.text().strip() if v else ''})
        return out

    def values(self):
        """The field_values settings of cell_zones.condition.set (rows with a field)."""
        return self.entries()
