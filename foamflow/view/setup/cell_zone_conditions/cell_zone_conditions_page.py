#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QTreeWidgetItem
from vtkmodules.vtkCommonColor import vtkNamedColors

from widgets.async_message_box import AsyncMessageBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.app import app
from foamflow.coredb import coredb
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.project import Project
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.dialog_helper import showModelessEditor
from .cell_zone_conditions_page_ui import Ui_CellZoneConditionsPage
from .cell_zone_condition_dialog import CellZoneConditionDialog
from .cell_zone_widget import CellZoneWidget, RegionWidget
from .copy_dialog import CopyDialog, CopyMode


class ListItem(QTreeWidgetItem):
    def __init__(self, parent, isRegion=False):
        super().__init__(parent)

        self._widget = None
        self._isRegion = isRegion

    def czid(self):
        return self._widget.czid()

    def isRegion(self):
        return self._isRegion

    def update(self):
        self._widget.load()

    def _setWidget(self, widget):
        self._widget = widget
        self.treeWidget().setItemWidget(self, 0, self._widget)
        self.setFirstColumnSpanned(True)


class RegionItem(ListItem):
    def __init__(self, parent):
        super().__init__(parent, True)

    def __lt__(self, other):
        return self._widget.rname().lower() < other._widget.rname().lower()

    def rname(self):
        return self._widget.rname()

    def setRegion(self, czid, rname):
        self._setWidget(RegionWidget(czid, rname))


class CellZoneItem(ListItem):
    def __init__(self, parent):
        super().__init__(parent)

    def __lt__(self, other):
        return self._widget.czname().lower() < other._widget.czname().lower()

    def rname(self):
        return self.parent().rname()

    def setCellZone(self, czid, czname):
        self._setWidget(CellZoneWidget(czid, czname))


class CellZoneConditionsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_CellZoneConditionsPage()
        self._ui.setupUi(self)

        self._items = {}
        self._actor = None

        self._ui.cellZones.setSortingEnabled(True)
        self._ui.cellZones.sortByColumn(0, Qt.SortOrder.AscendingOrder)

        self._ui.edit.setEnabled(False)

        self._rotorDiskButton = QPushButton(
            self.tr('Rotor Disk (Rotating Machinery)…'), self)
        self._rotorDiskButton.setObjectName('openRotorDisk')
        self._rotorDiskButton.setToolTip(self.tr(
            'Configure the one global rotorDisk fvModel and select its cell zone.'))
        self._ui.horizontalLayout_4.insertWidget(1, self._rotorDiskButton)

        self._connectSignalsSlots()
        self._updateCopyEnabled()
        self._load()

    def hideEvent(self, ev):
        if not ev.spontaneous():
            if self._actor:
                view = app.renderingView
                if view is not None:
                    view.removeActor(self._actor)
                    view.refresh()

                self._ui.cellZones.clearSelection()
                self._actor = None

        return super().hideEvent(ev)

    def closeEvent(self, event):
        self._disconnectSignalsSlots()

        super().closeEvent(event)

    def _connectSignalsSlots(self):
        self._ui.cellZones.itemDoubleClicked.connect(self._edit)
        self._ui.cellZones.currentItemChanged.connect(self._onSelectedCellZoneChanged)
        self._ui.copy.clicked.connect(self._copy)
        self._ui.edit.clicked.connect(self._edit)
        self._rotorDiskButton.clicked.connect(self._openRotorDisk)

        Project.instance().solverStatusChanged.connect(self._updateCopyEnabled)

    def _disconnectSignalsSlots(self):
        Project.instance().solverStatusChanged.disconnect(self._updateCopyEnabled)

    def _load(self):
        regions = coredb.CoreDB().getRegions()
        if len(regions) == 1 and not regions[0]:
            self._addRegion('')
        else:
            for rname in regions:
                self._addRegion(rname)

        self._ui.cellZones.expandAll()

    def _updateCopyEnabled(self):
        item = self._ui.cellZones.currentItem()
        self._ui.copy.setEnabled(not WorkflowAPIFacade.instance().is_solver_active()
                                 and item is not None
                                 and (not item.isRegion() or RegionService.isMultiRegion()))
        from foamflow.openfoam.feature_availability import FeatureAvailability
        self._rotorDiskButton.setEnabled(
            not WorkflowAPIFacade.instance().is_solver_active()
            and FeatureAvailability.from_db().supports_rotor_disk())

    def _openRotorDisk(self):
        from .rotor_disk_dialog import RotorDiskDialog
        self._dialog = RotorDiskDialog(self)
        showModelessEditor(self, self._dialog, 'cellZone.rotorDisk')

    def _edit(self):
        if item := self._ui.cellZones.currentItem():
            self._dialog = CellZoneConditionDialog(self, item.czid(), item.rname())
            self._dialog.accepted.connect(item.update)
            showModelessEditor(self, self._dialog, 'cellZone.conditions')

    def _onSelectedCellZoneChanged(self, item):
        view = app.renderingView
        if self._actor:
            view.removeActor(self._actor)

        if not item.isRegion():
            self._actor = app.cellZoneActor(item.czid())
            self._actor.GetProperty().SetColor(vtkNamedColors().GetColor3d('White'))
            self._actor.GetProperty().SetEdgeColor(vtkNamedColors().GetColor3d('Red'))
            self._actor.GetProperty().EdgeVisibilityOn()
            self._actor.GetProperty().SetRepresentationToSurface()
            self._actor.GetProperty().SetLineWidth(2)
            view.addActor(self._actor)

        view.refresh()

        self._ui.edit.setEnabled(True)
        self._updateCopyEnabled()

    @qasync.asyncSlot()
    async def _copy(self):
        if item := self._ui.cellZones.currentItem():
            self._dialog = CopyDialog(
                self, str(item.czid()), CopyMode.REGION if item.isRegion() else CopyMode.CELL_ZONE)
            self._dialog.cellZonesCopied.connect(self._refresh)
            self._dialog.open()
        else:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'), self.tr('Select a source region or cell zone to copy its conditions'))

    def _addRegion(self, rname=''):
        item = RegionItem(self._ui.cellZones)

        cellZones = coredb.CoreDB().getCellZones(rname)
        for czid, czname in cellZones:
            if CellZoneDB.isRegion(czname):
                item.setRegion(czid, rname)
                self._items[czid] = item
            else:
                child = CellZoneItem(item)
                child.setCellZone(czid, czname)
                self._items[czid] = child

    def _refresh(self, cellZones):
        for czid in cellZones:
            self._items[int(czid)].update()
