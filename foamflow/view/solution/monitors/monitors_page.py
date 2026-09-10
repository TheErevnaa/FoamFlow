#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QMenu, QListWidgetItem

from foamflow.base.monitor.monitor import MonitorManager
from widgets.async_message_box import AsyncMessageBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.monitor_db import MonitorDB
from foamflow.coredb.project import Project
from foamflow.openfoam.function_objects.registry import get_function_object_registry
from foamflow.view.widgets.content_page import ContentPage
from .monitors_page_ui import Ui_MonitorsPage
from .force_dialog import ForceDialog
from .point_dialog import PointDialog
from .surface_dialog import SurfaceDialog
from .volume_dialog import VolumeDialog
from .function_object_dialog import FunctionObjectDialog
from .monitor_widget import ForceMonitorWidget, PointMonitorWidget, SurfaceMonitorWidget, VolumeMonitorWidget
from .monitor_widget import FunctionObjectMonitorWidget


class MonitorsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_MonitorsPage()
        self._ui.setupUi(self)

        self._menu = QMenu()
        self._forcesAdd = None
        self._pointsAdd = None
        self._surfacesAdd = None
        self._volumesAdd = None
        self._buildAddMenu()
        self._ui.add.setMenu(self._menu)

        self._dialog = None

        self._connectSignalsSlots()
        self._updateEnabled()
        self._load()

    def _load(self):
        self._ui.list.clear()

        for m in MonitorManager.getForceMonitors():
            self._addItem(ForceMonitorWidget(m))
        for m in MonitorManager.getPointMonitors():
            self._addItem(PointMonitorWidget(m))
        for m in MonitorManager.getSurfaceMonitors():
            self._addItem(SurfaceMonitorWidget(m))
        for m in MonitorManager.getVolumeMonitors():
            self._addItem(VolumeMonitorWidget(m))
        for m in MonitorManager.getFunctionObjectMonitors():
            self._addItem(FunctionObjectMonitorWidget(m))

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)

        self._ui.list.currentItemChanged.connect(self._itemSelected)
        self._ui.list.itemDoubleClicked.connect(self._edit)
        self._ui.edit.clicked.connect(self._edit)
        self._ui.delete_.clicked.connect(self._delete)

        MonitorDB.signals.monitorChanged.connect(self._load)

    def _buildAddMenu(self):
        registry = get_function_object_registry()
        action_slots = {
            'Forces': self._openForcesAddDialog,
            'Points': self._openPointsAddDialog,
            'Surfaces': self._openSurfacesAddDialog,
            'Volumes': self._openVolumesAddDialog,
        }
        action_refs = {}

        for group_name, specs in registry.monitor_groups().items():
            group_menu = self._menu.addMenu(self.tr(group_name))
            added_actions = set()

            for spec in specs:
                action_name = spec.gui.monitor_action
                if action_name and action_name in action_slots:
                    if action_name in added_actions:
                        continue
                    action = group_menu.addAction(self.tr(action_name))
                    action.setToolTip(self._monitorActionTooltip(specs, action_name))
                    action.triggered.connect(action_slots[action_name])
                    action_refs[action_name] = action
                    added_actions.add(action_name)
                elif spec.writer_functions.get('monitor'):
                    action = group_menu.addAction(self.tr(spec.display_name))
                    action.setToolTip(spec.description)
                    action.triggered.connect(lambda checked=False, key=spec.key: self._openFunctionObjectAddDialog(key))
                else:
                    action = group_menu.addAction(self.tr(spec.display_name))
                    action.setEnabled(False)
                    action.setToolTip(self.tr('Registry-backed function object. GUI editor is not wired yet.'))

        self._forcesAdd = action_refs.get('Forces')
        self._pointsAdd = action_refs.get('Points')
        self._surfacesAdd = action_refs.get('Surfaces')
        self._volumesAdd = action_refs.get('Volumes')

    def _monitorActionTooltip(self, specs, action_name: str):
        names = sorted(
            spec.display_name
            for spec in specs
            if spec.gui.monitor_action == action_name
        )
        return self.tr('Creates monitor function objects: {0}').format(', '.join(names))

    def _updateEnabled(self):
        self.setEnabled(not WorkflowAPIFacade.instance().is_batch_running())

    def _openForcesAddDialog(self):
        self._dialog = ForceDialog(self)
        self._dialog.accepted.connect(self._addForcesMonitor)
        self._dialog.open()

    def _openPointsAddDialog(self):
        self._dialog = PointDialog(self)
        self._dialog.accepted.connect(self._addPointsMonitor)
        self._dialog.open()

    def _openSurfacesAddDialog(self):
        self._dialog = SurfaceDialog(self)
        self._dialog.accepted.connect(self._addSurfacesMonitor)
        self._dialog.open()

    def _openVolumesAddDialog(self):
        self._dialog = VolumeDialog(self)
        self._dialog.accepted.connect(self._addVolumesMonitor)
        self._dialog.open()

    def _openFunctionObjectAddDialog(self, key: str):
        self._dialog = FunctionObjectDialog(self, key)
        self._dialog.accepted.connect(self._addFunctionObjectMonitor)
        self._dialog.open()

    def _addForcesMonitor(self):
        self._addItem(ForceMonitorWidget(MonitorManager.getForceMonitor(self._dialog.getID())))

    def _addPointsMonitor(self):
        self._addItem(PointMonitorWidget(MonitorManager.getPointMonitor(self._dialog.getID())))

    def _addSurfacesMonitor(self):
        self._addItem(SurfaceMonitorWidget(MonitorManager.getSurfaceMonitor(self._dialog.getID())))

    def _addVolumesMonitor(self):
        self._addItem(VolumeMonitorWidget(MonitorManager.getVolumeMonitor(self._dialog.getID())))

    def _addFunctionObjectMonitor(self):
        self._addItem(FunctionObjectMonitorWidget(MonitorManager.getFunctionObjectMonitor(self._dialog.getID())))

    def _addItem(self, widget):
        item = QListWidgetItem()
        item.setSizeHint(widget.size())
        self._ui.list.addItem(item)
        self._ui.list.setItemWidget(item, widget)

    def _removeItem(self, row):
        self._ui.list.takeItem(row)

    def _itemSelected(self):
        self._ui.edit.setEnabled(True)
        self._ui.delete_.setEnabled(True)

    def _edit(self):
        if not WorkflowAPIFacade.instance().is_batch_running():
            self._currentWidget().edit()

    @qasync.asyncSlot()
    async def _delete(self):
        widget = self._currentWidget()
        if await AsyncMessageBox().confirm(self, self.tr("Remove monitor item"),
                                           self.tr('Remove "{}"?'.format(widget.name))):
            widget.delete()
            self._ui.list.takeItem(self._ui.list.currentRow())

    def _currentWidget(self):
        return self._ui.list.itemWidget(self._ui.list.currentItem())
