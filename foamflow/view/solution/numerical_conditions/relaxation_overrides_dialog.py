#!/usr/bin/env python
# -*- coding: utf-8 -*-

from xml.sax.saxutils import escape, quoteattr

from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
)

from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.numerical_db import NumericalDB


class RelaxationOverridesDialog(QDialog):
    _targets = {
        'auto': 'Auto',
        'fields': 'fields',
        'equations': 'equations',
    }
    _fields = [
        'p',
        'p_rgh',
        'rho',
        'U',
        'h',
        'e',
        'k',
        'epsilon',
        'omega',
        'nuTilda',
        'gammaInt',
        'ReThetat',
        'scalar',
        'age',
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Relaxation Factor Overrides'))
        self.resize(620, 340)

        self._validator = QDoubleValidator(0.0, 1.0, 10, self)
        self._validator.setNotation(QDoubleValidator.Notation.ScientificNotation)

        self._table = QTableWidget(0, 4, self)
        self._table.setHorizontalHeaderLabels([
            self.tr('Field'),
            self.tr('Target'),
            self.tr('Factor'),
            self.tr('Final Factor'),
        ])
        self._table.horizontalHeader().setStretchLastSection(True)

        addButton = QPushButton(self.tr('Add'), self)
        addButton.setObjectName('initAddButton')
        removeButton = QPushButton(self.tr('Remove'), self)
        removeButton.setObjectName('initRemoveButton')
        addButton.clicked.connect(self._addEmptyRow)
        removeButton.clicked.connect(self._removeSelectedRows)

        actions = QHBoxLayout()
        actions.addWidget(addButton)
        actions.addWidget(removeButton)
        actions.addStretch()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self._table)
        layout.addLayout(actions)
        layout.addWidget(buttons)

        self._load()

    def _load(self):
        db = coredb.CoreDB()
        for override in NumericalDB.iterRelaxationOverrides(db):
            self._addRow(
                override['field'],
                override['target'],
                override['factor'],
                override['finalFactor'],
            )

    def _addEmptyRow(self):
        self._addRow('', 'auto', '', '')

    def _addRow(self, field, target, factor, finalFactor):
        row = self._table.rowCount()
        self._table.insertRow(row)

        fieldCombo = QComboBox(self)
        fieldCombo.setObjectName('addRowFieldCombo')
        fieldCombo.setEditable(True)
        fieldCombo.addItems(self._fields)
        fieldCombo.setEditText(field)
        self._table.setCellWidget(row, 0, fieldCombo)

        targetCombo = QComboBox(self)
        targetCombo.setObjectName('addRowTargetCombo')
        for value, label in self._targets.items():
            targetCombo.addItem(label, value)
        targetCombo.setCurrentIndex(max(0, targetCombo.findData(target)))
        self._table.setCellWidget(row, 1, targetCombo)

        factorEdit = QLineEdit(factor, self)
        factorEdit.setObjectName('addRowFactorEdit')
        factorEdit.setValidator(self._validator)
        self._table.setCellWidget(row, 2, factorEdit)

        finalFactorEdit = QLineEdit(finalFactor, self)
        finalFactorEdit.setObjectName('addRowFinalFactorEdit')
        finalFactorEdit.setValidator(self._validator)
        self._table.setCellWidget(row, 3, finalFactorEdit)

    def _removeSelectedRows(self):
        for row in sorted({index.row() for index in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(row)

    def accept(self):
        rows = []
        for row in range(self._table.rowCount()):
            field = self._table.cellWidget(row, 0).currentText().strip()
            target = self._table.cellWidget(row, 1).currentData()
            factor = self._table.cellWidget(row, 2).text().strip()
            finalFactor = self._table.cellWidget(row, 3).text().strip()
            if field and (factor or finalFactor):
                rows.append((field, target, factor, finalFactor))

        writer = CoreDBWriter()
        db = coredb.CoreDB()
        if db.exists(NumericalDB.RELAXATION_OVERRIDES_XPATH):
            writer.removeElement(NumericalDB.RELAXATION_OVERRIDES_XPATH)
        if rows:
            overrides = []
            for field, target, factor, finalFactor in rows:
                children = []
                if factor:
                    children.append(f'<factor>{escape(factor)}</factor>')
                if finalFactor:
                    children.append(f'<finalFactor>{escape(finalFactor)}</finalFactor>')
                children.append(f'<target>{escape(target or "auto")}</target>')
                overrides.append(
                    f'<override field={quoteattr(field)}>{"".join(children)}</override>')
            writer.addElement(
                NumericalDB.NUMERICAL_CONDITIONS_XPATH,
                '<relaxationOverrides xmlns="https://foamflow.org">'
                + ''.join(overrides)
                + '</relaxationOverrides>',
                self.tr('Relaxation overrides'),
            )
        errorCount = writer.write()
        if errorCount:
            QMessageBox.critical(self, self.tr('Input Error'), writer.firstError().toMessage())
            return
        super().accept()
