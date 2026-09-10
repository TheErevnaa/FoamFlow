#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
                               QLineEdit, QCheckBox, QComboBox, QTableWidget,
                               QTableWidgetItem, QPushButton, QDialogButtonBox,
                               QGroupBox, QLabel)

from foamflow.coredb import coredb


class WaveConditionsDialog(QDialog):
    """Authors constant/waveProperties (Foundation waves library) for marine VoF
    cases (DTCHullWave, floatingObjectWaves, wave3D). The incident-wave list is a
    structured table (theory + length/amplitude/phase/angle per row) that the
    dialog assembles into the `waves` body the writer consumes — no raw-dict typing.
    """

    XPATH = '/models/multiphaseModels/waveConditions'
    WAVE_MODELS = ['Airy', 'Stokes1', 'Stokes2', 'Stokes5', 'cnoidal', 'solitary']
    # `depth` is the finite water depth. Optional in OpenFOAM 13 (Airy.C:
    # `depth_(dict.lookupOrDefault<scalar>("depth", great))`) and it feeds
    # readLength, so leaving it out does not leave the wave unchanged — it
    # makes it a DEEP-WATER wave. floatingObjectWaves states depth 0.5, and
    # the table silently dropped it because the key was not modelled.
    PARAM_KEYS = ['length', 'amplitude', 'depth', 'phase', 'angle']

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Wave Conditions (waveProperties)'))
        self.resize(560, 460)

        layout = QVBoxLayout(self)

        self._enable = QCheckBox(self.tr('Enable wave boundary conditions'))
        self._enable.setObjectName('enable')
        layout.addWidget(self._enable)

        form = QFormLayout()
        self._origin = QLineEdit('(0 0 0)')
        self._origin.setObjectName('origin')
        self._direction = QLineEdit('(1 0 0)')
        self._direction.setObjectName('direction')
        self._uMean = QLineEdit('(0 0 0)')
        self._uMean.setObjectName('uMean')
        self._scale = QLineEdit()
        self._scale.setObjectName('scale')
        self._scale.setPlaceholderText('table ((4 1) (12 0))')
        form.addRow(self.tr('Origin'), self._origin)
        form.addRow(self.tr('Direction'), self._direction)
        form.addRow(self.tr('Mean Velocity (UMean)'), self._uMean)
        form.addRow(self.tr('Scale (optional)'), self._scale)
        layout.addLayout(form)

        group = QGroupBox(self.tr('Wave Models'))
        gl = QVBoxLayout(group)
        self._table = QTableWidget(0, 1 + len(self.PARAM_KEYS))
        self._table.setHorizontalHeaderLabels(['Model'] + [k.capitalize() for k in self.PARAM_KEYS])
        gl.addWidget(self._table)
        btnRow = QHBoxLayout()
        addBtn = QPushButton(self.tr('Add'))
        addBtn.setObjectName('initAddBtn')
        removeBtn = QPushButton(self.tr('Remove'))
        removeBtn.setObjectName('initRemoveBtn')
        addBtn.clicked.connect(lambda: self._addRow())
        removeBtn.clicked.connect(self._removeRow)
        btnRow.addWidget(addBtn)
        btnRow.addWidget(removeBtn)
        btnRow.addStretch()
        gl.addLayout(btnRow)
        layout.addWidget(group)

        hint = QLabel(self.tr('Written to: constant/waveProperties'))
        hint.setStyleSheet('font-size: 11px; font-style: italic;')
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load()

    def _addRow(self, model='Stokes2', vals=None):
        row = self._table.rowCount()
        self._table.insertRow(row)
        combo = QComboBox()
        combo.setObjectName('addRowCombo')
        combo.addItems(self.WAVE_MODELS)
        combo.setCurrentText(model if model in self.WAVE_MODELS else self.WAVE_MODELS[0])
        self._table.setCellWidget(row, 0, combo)
        for i, k in enumerate(self.PARAM_KEYS):
            self._table.setItem(row, i + 1, QTableWidgetItem((vals or {}).get(k, '')))

    def _removeRow(self):
        row = self._table.currentRow()
        if row >= 0:
            self._table.removeRow(row)

    def _assembleWaves(self):
        blocks = []
        for row in range(self._table.rowCount()):
            model = self._table.cellWidget(row, 0).currentText()
            lines = [model, '{']
            for i, k in enumerate(self.PARAM_KEYS):
                item = self._table.item(row, i + 1)
                v = item.text().strip() if item is not None else ''
                if v:
                    lines.append(f'    {k}      {v};')
            lines.append('}')
            blocks.append('\n'.join(lines))
        return '\n'.join(blocks)

    def _parseWaves(self, text):
        for m in re.finditer(r'(\w+)\s*\{([^}]*)\}', text or ''):
            vals = {km.group(1): km.group(2).strip()
                    for km in re.finditer(r'(\w+)\s+([^;]+);', m.group(2))}
            self._addRow(m.group(1), vals)

    def _load(self):
        db = coredb.CoreDB()
        if not db.exists(self.XPATH):
            return
        self._enable.setChecked(db.getAttribute(self.XPATH, 'disabled') != 'true')
        self._origin.setText(db.getValue(self.XPATH + '/origin'))
        self._direction.setText(db.getValue(self.XPATH + '/direction'))
        self._uMean.setText(db.getValue(self.XPATH + '/UMean'))
        if db.exists(self.XPATH + '/scale'):
            self._scale.setText(db.getValue(self.XPATH + '/scale') or '')
        if db.exists(self.XPATH + '/waves'):
            self._parseWaves(db.getValue(self.XPATH + '/waves'))

    def _accept(self):
        with coredb.CoreDB() as db:
            if not db.exists(self.XPATH):
                # waveConditions is the last child of multiphaseModels, so an
                # append-at-end insertion is schema-valid.
                db.addElementFromString(
                    '/models/multiphaseModels',
                    '<waveConditions xmlns="https://foamflow.org" disabled="true">'
                    '<origin>(0 0 0)</origin><direction>(1 0 0)</direction>'
                    '<waves></waves><UMean>(0 0 0)</UMean>'
                    '<scale></scale></waveConditions>')
            db.setAttribute(self.XPATH, 'disabled',
                            'false' if self._enable.isChecked() else 'true')
            db.setValue(self.XPATH + '/origin', self._origin.text().strip() or '(0 0 0)')
            db.setValue(self.XPATH + '/direction', self._direction.text().strip() or '(1 0 0)')
            db.setValue(self.XPATH + '/UMean', self._uMean.text().strip() or '(0 0 0)')
            db.setValue(self.XPATH + '/waves', self._assembleWaves())
            if db.exists(self.XPATH + '/scale'):
                db.setValue(self.XPATH + '/scale', self._scale.text().strip())
        self.accept()
