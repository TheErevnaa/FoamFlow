#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Zone Surfaces dialog (G1-T1): list cellZones/faceZones of the case,
checked zones become scene items with distinct categorical colors.
Persisted in Graphic.renderOptions['zones.visible'] (comma list).
"""
import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QListWidget,
                               QListWidgetItem, QVBoxLayout)

from foamflow.base.render.zones_core import discoverAllRegionZones
from foamflow.openfoam.file_system import FileSystem

logger = logging.getLogger(__name__)

ZONE_PALETTE = [(0.84, 0.37, 0.37), (0.37, 0.62, 0.84), (0.45, 0.77, 0.45),
                (0.85, 0.71, 0.34), (0.66, 0.49, 0.78), (0.50, 0.78, 0.78),
                (0.80, 0.55, 0.35), (0.55, 0.55, 0.80)]


class ZonesPanel(QDialog):
    def __init__(self, parent, graphic, sceneManager):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Zone Surfaces'))
        self._graphic = graphic
        self._scene = sceneManager

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr('Check zones to display as colored shells:')))
        self._list = QListWidget()
        self._list.setObjectName('list')
        layout.addWidget(self._list)

        visible = set((graphic.renderOptions.get('zones.visible') or '').split(','))
        zones = discoverAllRegionZones(FileSystem.caseRoot())
        for region, groups in sorted(zones.items()):
            prefix = f'{region}:' if region else ''
            for groupName, names in (('cellZones', groups['cellZones']),
                                     ('faceZones', groups['faceZones'])):
                for zoneName in names:
                    key = f'{prefix}{zoneName}'
                    item = QListWidgetItem(f'{key}  ({groupName[:-1]})')
                    item.setData(Qt.ItemDataRole.UserRole, key)
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked if key in visible
                                       else Qt.CheckState.Unchecked)
                    self._list.addItem(item)

        if self._list.count() == 0:
            layout.addWidget(QLabel(self.tr('No cellZones / faceZones found in this case.')))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply
                                   | QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _apply(self):
        checked = []
        for i in range(self._list.count()):
            item = self._list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                checked.append(item.data(Qt.ItemDataRole.UserRole))
        self._graphic.renderOptions['zones.visible'] = ','.join(checked)
        self._graphic.saveToCoreDB()
        applyZoneOptions(self._graphic, self._scene)


def applyZoneOptions(graphic, sceneManager):
    """(Re)build zone items from renderOptions (also called on restore)."""
    from foamflow.base.render.zone_source import ZoneSource

    wanted = [z for z in (graphic.renderOptions.get('zones.visible') or '').split(',') if z]

    # remove stale zone items
    for key in list(sceneManager.items()):
        if key.startswith('zone:') and key[5:] not in wanted:
            sceneManager.removeItem(key)

    for i, zoneKey in enumerate(wanted):
        key = f'zone:{zoneKey}'
        if sceneManager.item(key) is not None:
            continue
        zoneName = zoneKey.split(':', 1)[-1]
        try:
            item = ZoneSource(graphic.polyMesh, zoneName, name=key)
            sceneManager.addItem(key, item)
            item.setSolidColor(*ZONE_PALETTE[i % len(ZONE_PALETTE)])
            item.setOpacity(0.8)
        except Exception:
            logger.exception('zone item %s failed', zoneKey)
