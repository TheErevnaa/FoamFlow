#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Zone Surfaces dialog (G1-T1): list cellZones/faceZones of the case,
checked zones become scene items with distinct categorical colors.
Persisted in Graphic.renderOptions['zones.visible'] (comma list).
"""
import logging
import zlib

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
        layout.addWidget(QLabel(self.tr('Check zones to display as coloured shells:')))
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
        _gfx.save(self._graphic)
        allKeys = [self._list.item(i).data(Qt.ItemDataRole.UserRole)
                   for i in range(self._list.count())]
        applyZoneOptions(self._graphic, self._scene, allKeys)


def caseZoneKeys(caseDir):
    """Every zone key of the case (``region:zone``, or ``zone`` for the default
    region) in the order the panel lists them."""
    keys = []
    for region, groups in sorted(discoverAllRegionZones(caseDir).items()):
        prefix = f'{region}:' if region else ''
        for groupName in ('cellZones', 'faceZones'):
            for zoneName in groups[groupName]:
                if f'{prefix}{zoneName}' not in keys:
                    keys.append(f'{prefix}{zoneName}')
    return keys


def zoneColor(zoneKey, allKeys=None):
    """B-23: a zone's colour follows its identity, never its position among the
    visible zones, so hiding or removing one zone does not recolour the others.
    Zones of the case take palette slots in the case's own order; a key the case
    does not list falls back to a stable hash of the key."""
    if allKeys and zoneKey in allKeys:
        slot = list(allKeys).index(zoneKey)
    else:
        slot = zlib.crc32(zoneKey.encode('utf-8'))
    return ZONE_PALETTE[slot % len(ZONE_PALETTE)]


def splitZoneKey(zoneKey):
    """(region, zone) of a key; the default region is ''."""
    region, _, zoneName = zoneKey.rpartition(':')
    return region, zoneName


def applyZoneOptions(graphic, sceneManager, allKeys=None):
    """(Re)build zone items from renderOptions (also called on restore).
    ``allKeys`` orders the colours (B-23); when absent it is read from the case."""
    from foamflow.base.render.zone_source import ZoneSource

    wanted = [z for z in (graphic.renderOptions.get('zones.visible') or '').split(',') if z]

    # remove stale zone items
    for key in list(sceneManager.items()):
        if key.startswith('zone:') and key[5:] not in wanted:
            sceneManager.removeItem(key)

    if allKeys is None and wanted:
        try:
            from foamflow.services.results import result_files
            allKeys = caseZoneKeys(result_files.case_root())
        except Exception:
            logger.warning('zone discovery for colouring failed', exc_info=True)
            allKeys = []

    for zoneKey in wanted:
        key = f'zone:{zoneKey}'
        if sceneManager.item(key) is not None:
            continue
        region, zoneName = splitZoneKey(zoneKey)
        try:
            item = ZoneSource(graphic.polyMesh, zoneName, name=key, region=region)  # B-17
            sceneManager.addItem(key, item)
            item.setSolidColor(*zoneColor(zoneKey, allKeys))
            item.setOpacity(0.8)
        except Exception:
            logger.exception('zone item %s failed', zoneKey)
    from foamflow.view.results.graphics import graphic_eye
    graphic_eye.syncScene(graphic, sceneManager)


# S6A (S6-3): the graphic's persists go through the command layer
# (results.graphic_edit.*).
from foamflow.commands.results_graphics import client as _gfx  # noqa: E402


# ==== GW.6 lane E tail block (results/28, widget decision 2026-12-07) ================================
# Appended so no register-cited line above moves.  Apply comes first and is the default button
# (Enter applies; it used to close the dialog without applying): "Apply, Close".
def _gw6ApplyFirst(self):
    from PySide6.QtWidgets import QDialogButtonBox as _Box
    from foamflow.view.results.graphics.panel_layout import applyFirst
    buttons = self.findChild(_Box)
    if buttons is not None:
        applyFirst(buttons)


from foamflow.view.results.graphics.panel_layout import wrapInit as _gw6WrapInit  # noqa: E402
_gw6WrapInit(ZonesPanel, _gw6ApplyFirst)
# ==== end of the GW.6 lane E tail block ==============================================================
