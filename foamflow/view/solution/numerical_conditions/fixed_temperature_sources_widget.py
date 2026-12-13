# -*- coding: utf-8 -*-
"""Editor for /models/fvModels/fixedTemperatureSources (GG-542..550).

One row per system/fvConstraints `fixedTemperature` source: a name, a zone
(a named cell zone, or a sphere, box or cylinder zoneGenerator), a temperature and
no time window (v13 has none, FA-A23-2). v13 multicomponentFluid/
simplifiedSiwek `source1` is the reference; fixedTemperature.C readCoeffs reads
`mode` and `temperature`. The stored text is the YAML list FvConstraints reads.
Keys a row cannot show (mode lookup, T, phase) ride along untouched.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)
from foamflow.view.setup.models.dialog_fit import fitTable, refitTable
# S4-unlisted: rows <-> the stored YAML text are the rules of
# foamflow/commands/numerics/fixed_temperature.py (operations
# numerics.fixed_temperature_sources.parse / .format).
from foamflow.commands.numerics import fixed_temperature as _ft
from foamflow.commands.numerics.advanced_rules import fixed_text_kept as _fixedTextKept  # FF-0404

# FA-A23-2: fixedTemperature.C:65-105 reads mode and temperature only; no
# fvConstraint has a time window, so Start time / Duration are not offered.
# GAP-V04-15: generatedCellZone.C:95-118 takes any zoneGenerator dict; box.C:69-73
# reads `box (min) (max)`, cylinder.C:72-74 point1 / point2 / radius (reverseBurner).
_COLUMNS = ('Name', 'Zone',
            'Zone name / sphere centre (x y z) / box min max or cylinder point1 point2 (6 numbers)',
            'Radius [m] (sphere, cylinder)', 'Temperature [K]')
_NAMED, _SPHERE, _BOX, _CYLINDER = _ft.NAMED, _ft.SPHERE, _ft.BOX, _ft.CYLINDER
_ZONE_KEYS = _ft.ZONE_KEYS
_SHOWN = _ft.SHOWN  # the last two are dropped on load
_num = _ft.num


class FixedTemperatureSourcesWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('fixedTemperatureSources')
        self._table = QTableWidget(0, len(_COLUMNS), self)
        self._table.setObjectName('fixedTemperatureSourcesTable')
        self._table.setHorizontalHeaderLabels([self.tr(c) for c in _COLUMNS])
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setMinimumHeight(110)
        fitTable(self._table)     # UI-A-001/002: every column to its content, last stretches
        self._add = QPushButton(self.tr('Add'), self)
        self._add.setObjectName('fixedTemperatureSourcesAdd')
        self._remove = QPushButton(self.tr('Remove'), self)
        self._remove.setObjectName('fixedTemperatureSourcesRemove')
        self._offerRegions(); self._add.clicked.connect(lambda: self.addRow())  # GW.7 PF-41
        self._remove.clicked.connect(self._removeSelected)
        buttons = QHBoxLayout()
        buttons.addWidget(self._add)
        buttons.addWidget(self._remove)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._table)
        layout.addLayout(buttons)
        self.setToolTip(self.tr(
            'Temperature held over a cell zone or a sphere during a time window '
            '(e.g. an ignition kernel). Written to system/fvConstraints as a '
            'fixedTemperature constraint.'))

    # -- rows -------------------------------------------------------------
    def addRow(self, entry=None):
        row = self._table.rowCount()
        self.showRow(_ft.row_from_entry(entry, row))

    def showRow(self, values: dict):
        """Append one row given as the plain dict of the rules (cell texts)."""
        row = self._table.rowCount()
        self._table.insertRow(row)
        extra = dict(values.get('extra') or {}); self._showRegion(row, values.get('region') or '', extra)
        combo = QComboBox(self._table)
        for kind in _ft.ZONES:
            combo.addItem(self.tr(kind), kind)
        self._table.setCellWidget(row, 1, combo)
        combo.setCurrentIndex(max(0, combo.findData(values['zone'])))
        if values['zone'] != _NAMED:
            extra = dict(extra, _zoneExtra=dict(values.get('zone_extra') or {}))
        self._table.setItem(row, 2, QTableWidgetItem(values['zone_text']))
        self._table.setItem(row, 3, QTableWidgetItem(values['radius']))
        name = QTableWidgetItem(values['name'])
        name.setData(Qt.UserRole, extra)
        self._table.setItem(row, 0, name)
        self._table.setItem(row, 4, QTableWidgetItem(values['temperature']))
        refitTable(self._table)

    def _removeSelected(self):
        rows = sorted({i.row() for i in self._table.selectedIndexes()}, reverse=True)
        if not rows and self._table.currentRow() >= 0:
            rows = [self._table.currentRow()]
        for row in rows:
            self._table.removeRow(row)

    def _cell(self, row, col):
        item = self._table.item(row, col)
        return item.text().strip() if item else ''

    def rows(self) -> list:
        """The table as the plain row dicts of the rules."""
        out = []
        for row in range(self._table.rowCount()):
            extra = dict(self._table.item(row, 0).data(Qt.UserRole) or {})
            out.append({'name': self._cell(row, 0), 'zone': self._table.cellWidget(row, 1).currentData(),
                        'zone_text': self._cell(row, 2), 'radius': self._cell(row, 3),
                        'temperature': self._cell(row, 4), 'zone_extra': extra.pop('_zoneExtra', {}),
                        'extra': extra, **self._regionOf(row)})
        return out

    # -- text interface used by AdvancedDialog (like the QLineEdits) --------
    # FF-0404: the text set last is given back as it was while the rows still
    # format to what they formatted to then (no edit), so an unedited stored
    # block is not re-formatted on OK; any edit gives the formatted rows.
    _setText = None
    _setFormatted = None

    def text(self):
        formatted = _ft.rows_to_text(self.rows())  # numerics.fixed_temperature_sources.format
        if self._setText is not None and formatted == self._setFormatted:
            return self._setText
        return formatted

    def setText(self, text):
        self._table.setRowCount(0); self._offerRegions()
        for values in _ft.text_to_rows(text):  # numerics.fixed_temperature_sources.parse
            self.showRow(values)
        self._setText = text or ''
        self._setFormatted = _ft.rows_to_text(self.rows())
        if not _fixedTextKept(self._setText, self._setFormatted):
            # the rows dropped something the stored text holds (a key no fvConstraint
            # reads, such as timeStart/duration, or an entry that is not a mapping):
            # the formatted rows are given back, as before FF-0404
            self._setText = None

    def clear(self):
        self._table.setRowCount(0)
        self._setText = self._setFormatted = None


    # -- GW.7 PF-41: the region of a source (a case with several regions only) --
    _REGION_COLUMN = len(_COLUMNS)

    def _offerRegions(self):
        """The Region column is there when the case has several regions."""
        self._regions = _ft.case_regions()
        self._table.setColumnCount(len(_COLUMNS) + (1 if self._regions else 0))
        if self._regions:
            header = QTableWidgetItem(self.tr('Region'))
            header.setToolTip(self.tr('The region the source acts in. It is written to system/<region>/fvConstraints '
                                      'of this region only.'))
            self._table.setHorizontalHeaderItem(self._REGION_COLUMN, header)

    def _showRegion(self, row, region, extra):
        if not self._regions:
            if region:      # no column to show it in: it rides along
                extra['region'] = region
            return
        regionCombo = QComboBox(self._table)
        regionCombo.setObjectName(f'fixedTemperatureSourceRegion_{row}')
        regionCombo.addItem(self.tr('Choose...'), '')
        for name in self._regions:
            regionCombo.addItem(name, name)
        if region and region not in self._regions:      # a region the case no longer has: shown, refused on OK
            regionCombo.addItem(self.tr('{0} (not in the case)').format(region), region)
        regionCombo.setCurrentIndex(regionCombo.findData(region))
        self._table.setCellWidget(row, self._REGION_COLUMN, regionCombo)

    def _regionOf(self, row) -> dict:
        return {'region': self._table.cellWidget(row, self._REGION_COLUMN).currentData()} if self._regions else {}
