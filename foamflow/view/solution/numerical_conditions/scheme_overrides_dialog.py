#!/usr/bin/env python
# -*- coding: utf-8 -*-

from xml.sax.saxutils import escape, quoteattr

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
)

from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.numerical_db import NumericalDB


class SchemeOverridesDialog(QDialog):
    _families = {
        'div': 'div',
        'grad': 'grad',
        'laplacian': 'laplacian',
        'snGrad': 'snGrad',
        'interpolation': 'interpolation',
        'ddt': 'ddt',
    }
    # Per-family scheme suggestions. The combos stay editable, so these are a
    # shortlist of what the OpenFOAM 13 tutorials actually use, not a limit.
    _familySchemes = {
        'snGrad': [
            'corrected',
            'uncorrected',
            'orthogonal',
            'limited corrected 0.33',
            'limited corrected 0.5',
            'limited 0.5',
        ],
        'interpolation': [
            'linear',
            'pointLinear',
            'midPoint',
        ],
        'ddt': [
            'Euler',
            'backward',
            'CrankNicolson 0.9',
            'steadyState',
            'localEuler',
        ],
    }
    _keys = {
        'div': [
            'default',
            'div(phi,U)',
            'div(rhoPhi,U)',
            'div(phi,h)',
            'div(phi,e)',
            'div(phi,K)',
            'div(phi,k)',
            'div(phi,epsilon)',
            'div(phi,omega)',
            'div(phi,scalar)',
            'div(phi,age)',
            'div(phi,alpha)',
        ],
        'grad': [
            'default',
            'momentumReconGrad',
            'energyReconGrad',
            'turbulenceReconGrad',
            'grad(U)',
            'grad(p)',
            'grad(p_rgh)',
        ],
        'laplacian': [
            'default',
            'laplacian(nuEff,U)',
            'laplacian(alphaEff,h)',
            'laplacian(alphaEff,e)',
            'laplacian(rAU,p)',
            'laplacian(rAU,p_rgh)',
        ],
        # These three carry a single 'default' in practice; the combo stays
        # editable so a per-term entry can still be typed.
        'snGrad': [
            'default',
        ],
        'interpolation': [
            'default',
            'interpolate(U)',
            'interpolate(HbyA)',
        ],
        'ddt': [
            'default',
            'ddt(U)',
            'ddt(alpha)',
        ],
    }
    _schemes = [
        'Gauss upwind',
        'Gauss linear',
        'Gauss linear corrected',
        'Gauss linear limited corrected 0.5',
        'Gauss linearUpwind momentumReconGrad',
        'Gauss linearUpwind energyReconGrad',
        'Gauss linearUpwind turbulenceReconGrad',
        'Gauss limitedLinear 1',
        'Gauss vanLeer',
        'Gauss vanLeerV',
        'bounded Gauss upwind',
        'bounded Gauss vanLeer',
        'bounded Gauss vanLeerV',
        'cellLimited Gauss linear 1.0',
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Advanced Scheme Overrides'))
        self.resize(760, 360)

        self.setObjectName('schemeOverridesDialog')

        self._table = QTableWidget(0, 3, self)
        self._table.setObjectName('schemeOverridesTable')
        self._table.setHorizontalHeaderLabels([
            self.tr('Family'),
            self.tr('Term'),
            self.tr('Scheme'),
        ])
        self._table.horizontalHeader().setStretchLastSection(True)

        addButton = QPushButton(self.tr('Add'), self)
        addButton.setObjectName('addSchemeOverride')
        removeButton = QPushButton(self.tr('Remove'), self)
        removeButton.setObjectName('removeSchemeOverride')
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
        for override in NumericalDB.iterSchemeOverrides(db):
            self._addRow(override['family'], override['key'], override['scheme'])

    def _addEmptyRow(self):
        self._addRow('div', '', '')

    def _addRow(self, family, key, scheme):
        row = self._table.rowCount()
        self._table.insertRow(row)

        familyCombo = QComboBox(self)
        # Row-indexed object names so a test/automation harness can drive the
        # table through the real controls rather than writing CoreDB directly.
        familyCombo.setObjectName(f'schemeOverrideFamily_{row}')
        for value, label in self._families.items():
            familyCombo.addItem(label, value)
        familyCombo.setCurrentIndex(max(0, familyCombo.findData(family)))
        familyCombo.currentIndexChanged.connect(lambda _idx, row=row: self._refreshKeyCombo(row))
        self._table.setCellWidget(row, 0, familyCombo)

        keyCombo = QComboBox(self)
        keyCombo.setObjectName(f'schemeOverrideKey_{row}')
        keyCombo.setEditable(True)
        self._table.setCellWidget(row, 1, keyCombo)

        schemeCombo = QComboBox(self)
        schemeCombo.setObjectName(f'schemeOverrideScheme_{row}')
        schemeCombo.setEditable(True)
        self._table.setCellWidget(row, 2, schemeCombo)

        # Populate both combos from the family, then restore the stored text.
        self._refreshKeyCombo(row)
        keyCombo.setEditText(key)
        schemeCombo.setEditText(scheme)

    def _refreshKeyCombo(self, row):
        familyCombo = self._table.cellWidget(row, 0)
        keyCombo = self._table.cellWidget(row, 1)
        schemeCombo = self._table.cellWidget(row, 2)
        if familyCombo is None or keyCombo is None:
            return
        family = familyCombo.currentData()

        current = keyCombo.currentText()
        keyCombo.clear()
        keyCombo.addItems(self._keys.get(family, []))
        keyCombo.setEditText(current)

        # snGrad/interpolation/ddt take a different vocabulary from the
        # div/grad/laplacian one -- offering 'Gauss upwind' as an snGrad scheme
        # would just invite an invalid entry.
        if schemeCombo is not None:
            currentScheme = schemeCombo.currentText()
            schemeCombo.clear()
            schemeCombo.addItems(self._familySchemes.get(family, self._schemes))
            schemeCombo.setEditText(currentScheme)

    def _removeSelectedRows(self):
        for row in sorted({index.row() for index in self._table.selectedIndexes()}, reverse=True):
            self._table.removeRow(row)

    def accept(self):
        rows = []
        for row in range(self._table.rowCount()):
            family = self._table.cellWidget(row, 0).currentData()
            key = self._table.cellWidget(row, 1).currentText().strip()
            scheme = self._table.cellWidget(row, 2).currentText().strip()
            if family and key and scheme:
                rows.append((family, key, scheme))

        writer = CoreDBWriter()
        db = coredb.CoreDB()
        if db.exists(NumericalDB.SCHEME_OVERRIDES_XPATH):
            writer.removeElement(NumericalDB.SCHEME_OVERRIDES_XPATH)
        if rows:
            overrides = ''.join(
                f'<override family={quoteattr(family)} key={quoteattr(key)}>'
                f'<scheme>{escape(scheme)}</scheme></override>'
                for family, key, scheme in rows
            )
            writer.addElement(
                NumericalDB.NUMERICAL_CONDITIONS_XPATH,
                f'<schemeOverrides xmlns="https://foamflow.org">{overrides}</schemeOverrides>',
                self.tr('Scheme overrides'),
            )
        errorCount = writer.write()
        if errorCount:
            QMessageBox.critical(self, self.tr('Input Error'), writer.firstError().toMessage())
            return
        super().accept()
