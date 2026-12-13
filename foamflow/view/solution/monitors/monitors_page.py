#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QMenu, QListWidgetItem

from widgets.async_message_box import AsyncMessageBox
from foamflow.commands.monitors import rules

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.monitor_db import MonitorDB
from foamflow.coredb.project import Project
from foamflow.view.widgets.content_page import ContentPage
from .monitors_page_ui import Ui_MonitorsPage
from .force_dialog import ForceDialog
from .point_dialog import PointDialog
from .surface_dialog import SurfaceDialog
from .volume_dialog import VolumeDialog
from .function_object_dialog import FunctionObjectDialog
from .monitor_widget import ForceMonitorWidget, PointMonitorWidget, SurfaceMonitorWidget, VolumeMonitorWidget
from .monitor_widget import FunctionObjectMonitorWidget

_WIDGETS = {'force': ForceMonitorWidget, 'point': PointMonitorWidget, 'surface': SurfaceMonitorWidget,
            'volume': VolumeMonitorWidget, 'function_object': FunctionObjectMonitorWidget}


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

        for kind, data in rules.monitors():
            self._addItem(_WIDGETS[kind](data))

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)

        self._ui.list.currentItemChanged.connect(self._itemSelected)
        self._ui.list.itemDoubleClicked.connect(self._edit)
        self._ui.edit.clicked.connect(self._edit)
        self._ui.delete_.clicked.connect(self._delete)

        MonitorDB.signals.monitorChanged.connect(self._load)

    def _buildAddMenu(self):
        self._offered = []  # FA-A29-4 / FA-RH-9: (group menu, key, action) hidden where v13 cannot run the key
        opens = {'force': self._openForcesAddDialog, 'point': self._openPointsAddDialog,
                 'surface': self._openSurfacesAddDialog, 'volume': self._openVolumesAddDialog}
        action_refs = {}

        for group in rules.add_menu():  # commands/monitors/rules.py add_menu
            group_menu = self._menu.addMenu(self.tr(group['group']))
            for entry in group['actions']:
                action = group_menu.addAction(self.tr(entry['text']))
                action.setToolTip(entry['tooltip'])
                if entry['kind'] in opens:
                    action.triggered.connect(opens[entry['kind']])
                    action_refs[entry['kind']] = action
                elif entry['kind'] == 'function_object':
                    action.triggered.connect(lambda checked=False, key=entry['key']: self._openFunctionObjectAddDialog(key))
                    if entry['key'] == 'rigidBodyForces':  # GG-265: only with Rigid Body Dynamics mesh motion
                        group_menu.aboutToShow.connect(lambda a=action: a.setEnabled(rules.any_rigid_bodies()))
                    self._offered.append((group_menu, entry['key'], action))
                else:
                    action.setEnabled(False)

        self._menu.aboutToShow.connect(self._refreshOffers)
        self._forcesAdd = action_refs.get('force')
        self._pointsAdd = action_refs.get('point')
        self._surfacesAdd = action_refs.get('surface')
        self._volumesAdd = action_refs.get('volume')

    def _refreshOffers(self):
        for _menu, key, action in self._offered:
            action.setVisible(rules.is_offered(key))
        for menu in {m for m, _k, _a in self._offered}:
            menu.menuAction().setVisible(any(a.isVisible() for a in menu.actions()))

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
        self._addItem(ForceMonitorWidget(rules.stored('force', self._dialog.getID())))

    def _addPointsMonitor(self):
        self._addItem(PointMonitorWidget(rules.stored('point', self._dialog.getID())))

    def _addSurfacesMonitor(self):
        self._addItem(SurfaceMonitorWidget(rules.stored('surface', self._dialog.getID())))

    def _addVolumesMonitor(self):
        self._addItem(VolumeMonitorWidget(rules.stored('volume', self._dialog.getID())))

    def _addFunctionObjectMonitor(self):
        _addOrReload(self, lambda: FunctionObjectMonitorWidget(rules.stored('function_object', self._dialog.getID())))

    def _addItem(self, widget):
        item = QListWidgetItem()
        item.setSizeHint(widget.size())
        self._ui.list.addItem(item)
        self._ui.list.setItemWidget(item, widget)

    def _removeItem(self, row):
        self._ui.list.takeItem(row)

    def _itemSelected(self):
        self._ui.edit.setEnabled(self._ui.list.currentItem() is not None)
        self._ui.delete_.setEnabled(self._ui.list.currentItem() is not None)

    def _edit(self):
        if not WorkflowAPIFacade.instance().is_batch_running():
            self._currentWidget().edit()

    @qasync.asyncSlot()
    async def _delete(self):
        widget = self._currentWidget()
        if await AsyncMessageBox().confirm(self, self.tr("Remove monitor item"),
                                           self.tr(rules.remove_question(widget.name))):
            refusal = widget.delete()  # monitors.remove; its refusal (e.g. the solver runs) is shown
            if refusal:
                await AsyncMessageBox().information(self, self.tr("Remove monitor item"), refusal)
                return
            self._ui.list.takeItem(self._ui.list.currentRow())

    def _currentWidget(self):
        return self._ui.list.itemWidget(self._ui.list.currentItem())


# LWB-090 (t110): adding a Residuals monitor raised LookupError here (the
# uuid was not found after OK although the monitor was saved and written) and
# the list stayed stale until the page reloaded. A monitor that cannot be read
# back by the dialog's id is now picked up by reloading the list from the DB.
def _addOrReload(page, makeWidget) -> None:
    try:
        page._addItem(makeWidget())
    except LookupError:
        page._load()
