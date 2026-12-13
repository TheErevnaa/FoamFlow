#!/usr/bin/env python
# -*- coding: utf-8 -*-


from PySide6.QtWidgets import QWidget

from foamflow.commands.monitors import rules
from .force_dialog import ForceDialog
from .function_object_dialog import FunctionObjectDialog
from .point_dialog import PointDialog
from .surface_dialog import SurfaceDialog
from .volume_dialog import VolumeDialog
from .monitor_widget_ui import Ui_MonitorWidget


class MonitorWidget(QWidget):
    def __init__(self, data):
        super().__init__()
        self._ui = Ui_MonitorWidget()
        self._ui.setupUi(self)

        self._uuid = None
        self._name = None
        self._dialog = None

        self.load(data)

    @property
    def name(self):
        return self._name

    @property
    def uuid(self):
        return self._uuid

    KIND = ''

    def load(self, data=None):
        """Show the monitor's row (commands/monitors/rules.py row); ``data`` None: read it again."""
        if data is None:
            data = rules.stored(self.KIND, self._uuid)
        else:
            self._uuid = data.monitorBase.uuid
            self._name = data.monitorBase.name
        row = rules.row(self.KIND, data)
        self._ui.name.setText(row['label'])
        self._ui.type.setText(row['text'])

    def delete(self):
        return monitor_routes.remove(self._uuid)  # monitors.remove (OPC: one code path); its refusal or ''


class ForceMonitorWidget(MonitorWidget):
    KIND = 'force'

    def edit(self):
        self._dialog = ForceDialog(self, self._uuid)
        self._dialog.accepted.connect(self.load)
        self._dialog.open()


class PointMonitorWidget(MonitorWidget):
    KIND = 'point'

    def edit(self):
        self._dialog = PointDialog(self, self._uuid)
        self._dialog.accepted.connect(self.load)
        self._dialog.open()


class SurfaceMonitorWidget(MonitorWidget):
    KIND = 'surface'

    def edit(self):
        self._dialog = SurfaceDialog(self, self._uuid)
        self._dialog.accepted.connect(self.load)
        self._dialog.open()


class VolumeMonitorWidget(MonitorWidget):
    KIND = 'volume'

    def edit(self):
        self._dialog = VolumeDialog(self, self._uuid)
        self._dialog.accepted.connect(self.load)
        self._dialog.open()


class FunctionObjectMonitorWidget(MonitorWidget):
    KIND = 'function_object'

    def edit(self):
        self._dialog = FunctionObjectDialog(self, uuid=self._uuid)
        self._dialog.accepted.connect(self.load)
        self._dialog.open()


# --------------------------------------------------------------------------- #
# Gate 4 A5 (journey 4, P-A5C-1): a monitor could not be disabled from the GUI.
# MON-11 (MonitorManager.setEnabled / results().monitors.set_enabled) persists
# `enabled` and ControlDict skips a disabled monitor, but no monitor page widget
# offered it, so the spec step "disable it and prove it stops executing" had no
# GUI path.  Every monitor row gets an "Enabled" check box bound to that leaf.
# EOF override: no line above moves (FF-H712).
# --------------------------------------------------------------------------- #
def _ffA5cEnabledToggle(self, checked):
    if self._uuid is None:
        return
    refusal, stored = monitor_routes.set_enabled(self._uuid, bool(checked))  # monitors.set_enabled
    if refusal:  # store refused (e.g. a typed kind on schema v63): show the stored state
        box = self._ffEnabled
        blocked = box.blockSignals(True)
        box.setChecked(stored)
        box.blockSignals(blocked)
        box.setToolTip(refusal)
        return
    self._ffEnabled.setToolTip('')


def _ffA5cMonitorWidgetInit(self, data, _init=MonitorWidget.__init__):
    _init(self, data)
    from PySide6.QtWidgets import QCheckBox
    box = QCheckBox(self.tr('Enabled'), self)
    box.setObjectName('monitorEnabled')
    box.setToolTip('')
    box.setChecked(rules.is_enabled(self._uuid))
    self._ui.horizontalLayout_2.addWidget(box)
    self._ffEnabled = box
    box.toggled.connect(lambda checked: _ffA5cEnabledToggle(self, checked))


MonitorWidget.__init__ = _ffA5cMonitorWidgetInit

# OPC (one code path): Delete and Enabled go through monitors.remove / monitors.set_enabled
from . import monitor_routes  # noqa: E402
