# -*- coding: utf-8 -*-
"""Result of the zone preview: zone sizes, buffer thickness and the rule results."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHeaderView, QLabel, QListWidget, QListWidgetItem,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from foamflow.services.dynamic_mesh.remesh.case_zones import ZonePreview

_KINDS = (('cellZones', 'Cell zone', 'cells'),
          ('faceZones', 'Face zone', 'faces'),
          ('pointZones', 'Point zone', 'points'))


class RemeshZonePreviewDialog(QDialog):
    def __init__(self, preview: ZonePreview, parent=None, zonesRefreshed: bool = False, bandWarnings=(), bands=None):
        super().__init__(parent)
        self.setObjectName('remeshZonePreviewDialog')
        self.setWindowTitle(self.tr('Remesh zone preview'))
        self.resize(720, 780)
        plan, zones = preview.plan, preview.plan.zones
        ok = plan.ok

        layout = QVBoxLayout(self)

        self._summary = QLabel(self)
        self._summary.setObjectName('remeshZonePreviewSummaryLabel')
        self._summary.setWordWrap(True)
        self._summary.setText(
            self.tr('The zones are ELIGIBLE: the case can be generated.') if ok else
            self.tr('The zones are INELIGIBLE: case generation will refuse until the failing '
                    'rules below are resolved.'))
        layout.addWidget(self._summary)

        self._help = QLabel(self.tr(
            'How to read the map: the protected zone moves with the body and is never rebuilt; the buffer around it '
            'is the next window, the cells the next remesh event rebuilds; the morph band is where the mesh is '
            'stretched smoothly between events; everything else is retained and never touched.'), self)
        self._help.setObjectName('remeshZonePreviewHelpLabel')
        self._help.setWordWrap(True)
        layout.addWidget(self._help)

        self._thickness = QLabel(self)
        self._thickness.setObjectName('remeshZonePreviewThicknessLabel')
        self._thickness.setWordWrap(True)
        self._thickness.setText(
            self.tr('Minimum buffer thickness: {t:.6g} m. outerDistance cap (thickness minus one '
                    'local cell, {m:.6g} m): {c:.6g} m.').format(
                t=zones.min_buffer_thickness, m=plan.margin, c=plan.cap))
        layout.addWidget(self._thickness)

        self._band = QLabel(self)
        self._band.setObjectName('remeshZonePreviewBandLabel')
        self._band.setWordWrap(True)
        self._band.setText('\n'.join(bandWarnings))
        self._band.setVisible(bool(bandWarnings))
        layout.addWidget(self._band)

        self._map = None
        try:
            from foamflow.services.dynamic_mesh.remesh import zone_map
            from foamflow.view.setup.dynamic_mesh.remesh_zone_map_widget import ZoneLegend, ZoneMapWidget
            zoneLayers = zone_map.build_layers(plan, bands)
            self._map = ZoneMapWidget(zoneLayers, self)
            layout.addWidget(self._map, 2)
            layout.addWidget(ZoneLegend(zoneLayers, self))
        except Exception:
            import logging
            logging.getLogger(__name__).debug('Remesh zone map not drawn', exc_info=True)

        self._layers = QLabel(self)
        self._layers.setObjectName('remeshZonePreviewLayersLabel')
        self._layers.setWordWrap(True)
        if plan.layer_source == 'recorded':
            layer_text = self.tr('Layer cells: taken from the FoamMesh record (recorded per-cell membership).')
        else:
            layer_text = self.tr('Layer cells: reconstructed from mesh shape.')
        if plan.layer_warning:
            layer_text += ' ' + plan.layer_warning
        self._layers.setText(layer_text)
        layout.addWidget(self._layers)

        self._table = QTableWidget(0, 3, self)
        self._table.setObjectName('remeshZonePreviewTable')
        self._table.setHorizontalHeaderLabels([self.tr('Type'), self.tr('Name'), self.tr('Count')])
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for key, label, unit in _KINDS:
            for name, n in sorted(preview.counts.get(key, {}).items()):
                row = self._table.rowCount()
                self._table.insertRow(row)
                self._table.setItem(row, 0, QTableWidgetItem(label))
                self._table.setItem(row, 1, QTableWidgetItem(name))
                self._table.setItem(row, 2, QTableWidgetItem(f'{n} {unit}'))
        layout.addWidget(self._table, 1)

        self._rules = QListWidget(self)
        self._rules.setObjectName('remeshZonePreviewRulesList')
        for rule in sorted(zones.report.rules, key=lambda r: r.passed):
            item = QListWidgetItem(('[PASS] ' if rule.passed else '[FAIL] ') + rule.rule
                                   + (f': {rule.detail}' if rule.detail else ''))
            item.setData(Qt.ItemDataRole.UserRole, rule.passed)
            self._rules.addItem(item)
        layout.addWidget(self._rules, 1)

        self._note = QLabel(self)
        self._note.setObjectName('remeshZonePreviewNoteLabel')
        self._note.setWordWrap(True)
        if zonesRefreshed:
            noteText = self.tr(
                'The zones were written into constant/polyMesh (cellZones, faceZones, pointZones); '
                'existing zones were kept. The cell zones are now listed in the mesh view and the '
                'zone lists; regions and boundary conditions were not changed.')
        else:
            noteText = self.tr(
                'The zones were written into constant/polyMesh (cellZones, faceZones, pointZones); '
                'existing zones were kept. The mesh view could not be refreshed in place (no mesh is '
                'loaded, or the mesh on disk differs from the loaded one); reload the mesh to list the '
                'cell zones.')
        self._note.setText(noteText)
        layout.addWidget(self._note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.setObjectName('remeshZonePreviewButtons')
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
