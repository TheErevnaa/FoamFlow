#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Blade + airfoil-profile table editor for the v13 rotorDisk fvModel (Phase 5 F).

rotorDisk needs two nested tables that a plain form cannot express:

  blade.data : (profile (radius twist chord)) rows
  profiles   : name -> { type; data ( (angle Cd Cl) ... ) }

This widget edits both and round-trips them as JSON via ``bladeData`` /
``profilesData`` (the writer converts to the OpenFOAM nested-list shape). Keeping
the storage JSON avoids a schema change to the raw-text ``blade``/``profiles``
fields.
"""
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget
)


def _num(text, default=0.0):
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


class RotorDiskTablesWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        layout.addWidget(QLabel(self.tr('Blade (profile, radius, twist, chord)')))
        self._blade = QTableWidget(0, 4)
        self._blade.setHorizontalHeaderLabels(['Profile', 'Radius', 'Twist', 'Chord'])
        self._blade.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self._blade)
        layout.addLayout(self._rowButtons(self._blade, 4))

        layout.addWidget(QLabel(self.tr(
            'Profiles (name, type; lookup: "angle Cd Cl" per line; series: CdCoeffs and ClCoeffs)')))
        self._profiles = QTableWidget(0, 5)
        self._profiles.setObjectName('rotorProfilesTable')
        self._profiles.setHorizontalHeaderLabels(
            ['Name', 'Type', 'Lookup', 'CdCoeffs (series)', 'ClCoeffs (series)'])
        self._profiles.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self._profiles)
        layout.addLayout(self._rowButtons(self._profiles, 5, default={1: 'lookup'}))

    def _rowButtons(self, table, ncols, default=None):
        row = QHBoxLayout()
        add = QPushButton(self.tr('Add Row'))
        add.setObjectName('rowButtonsAdd')
        remove = QPushButton(self.tr('Remove Row'))
        remove.setObjectName('rowButtonsRemove')
        add.clicked.connect(lambda: self._addRow(table, ncols, default or {}))
        remove.clicked.connect(lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None)
        row.addStretch()
        row.addWidget(add)
        row.addWidget(remove)
        return row

    @staticmethod
    def _addRow(table, ncols, default):
        r = table.rowCount()
        table.insertRow(r)
        for c in range(ncols):
            if ncols == 5 and c == 1:
                # AUD-120: profile type is one of the two v13 profile models.
                combo = QComboBox()
                combo.setObjectName('rotorProfileType')
                combo.addItems(['lookup', 'series'])
                combo.setCurrentText(default.get(c) or 'lookup')
                table.setCellWidget(r, c, combo)
                continue
            table.setItem(r, c, QTableWidgetItem(default.get(c, '')))

    @staticmethod
    def _cell(table, r, c):
        widget = table.cellWidget(r, c)
        if isinstance(widget, QComboBox):
            return widget.currentText()
        item = table.item(r, c)
        return item.text() if item is not None else ''

    # -- data round-trip ------------------------------------------------
    def setData(self, blade, profiles):
        self._blade.setRowCount(0)
        for entry in (blade or []):
            # entry = [profileName, [radius, twist, chord]]
            name = entry[0]
            r, t, c = (entry[1] + [0, 0, 0])[:3]
            self._addRow(self._blade, 4, {0: str(name), 1: str(r), 2: str(t), 3: str(c)})

        self._profiles.setRowCount(0)
        for name, spec in (profiles or {}).items():
            lookup = '\n'.join(' '.join(str(v) for v in row) for row in spec.get('data', []))
            self._addRow(self._profiles, 5, {
                0: str(name), 1: spec.get('type', 'lookup'), 2: lookup,
                3: ' '.join(str(v) for v in spec.get('CdCoeffs', [])),
                4: ' '.join(str(v) for v in spec.get('ClCoeffs', []))})

    def bladeData(self):
        out = []
        for r in range(self._blade.rowCount()):
            name = self._cell(self._blade, r, 0).strip()
            if not name:
                continue
            out.append([name, [_num(self._cell(self._blade, r, 1)),
                               _num(self._cell(self._blade, r, 2)),
                               _num(self._cell(self._blade, r, 3))]])
        return out

    def profilesData(self):
        out = {}
        for r in range(self._profiles.rowCount()):
            name = self._cell(self._profiles, r, 0).strip()
            if not name:
                continue
            ptype = self._cell(self._profiles, r, 1).strip() or 'lookup'
            if ptype == 'series':
                # seriesProfile.C:96-97: CdCoeffs and ClCoeffs are the whole model.
                out[name] = {
                    'type': 'series',
                    'CdCoeffs': [_num(v) for v in self._cell(self._profiles, r, 3).split()],
                    'ClCoeffs': [_num(v) for v in self._cell(self._profiles, r, 4).split()]}
                continue
            data = []
            for line in self._cell(self._profiles, r, 2).splitlines():
                parts = line.split()
                if len(parts) >= 3:
                    data.append([_num(parts[0]), _num(parts[1]), _num(parts[2])])
            out[name] = {'type': ptype, 'data': data}
        return out
