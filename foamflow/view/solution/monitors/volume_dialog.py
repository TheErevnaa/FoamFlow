#!/usr/bin/env python
# -*- coding: utf-8 -*-

from types import SimpleNamespace

import qasync
from PySide6.QtWidgets import QDialog

from widgets.async_message_box import AsyncMessageBox
from widgets.selector_dialog import SelectorDialog

from foamflow.commands.monitors import rules
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.monitor_db import MonitorDB
from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType
from foamflow.view.widgets.post_field_selector import loadFieldsComboBox, connectFieldsToComponents
from .monitor_options import addMonitorOptions
from .write_control import addWriteControlRow, loadWriteControl, readWriteControl
from .volume_dialog_ui import Ui_VolumeDialog


_REPORT_TYPE = VolumeReportType


class VolumeDialog(QDialog):
    def __init__(self, parent, uuid=None):
        """Constructs volume monitor setup dialog.

        Args:
            name: Force Monitor name. If None, create a new monitor.
        """
        super().__init__(parent)
        self._ui = Ui_VolumeDialog()
        self._ui.setupUi(self)
        self._writeControl = addWriteControlRow(self._ui)  # GG-688
        self._advanced = addMonitorOptions(self._ui, 'volume', self._writeControl)  # R2-fix5 GFOS

        self._uuid = uuid
        self._base = None
        self._isNew = False

        self._volume = None

        for t in VolumeReportType:
            self._ui.reportType.addItem(MonitorDB.volumeReportTypeToText(t), t)

        loadFieldsComboBox(self._ui.field)

        self._connectSignalsSlots()
        self._load()

        if WorkflowAPIFacade.instance().is_solver_running():
            self._ui.monitor.setEnabled(False)
            self._ui.ok.hide()
            self._ui.cancel.setText(self.tr('Close'))

    def getID(self):
        return self._base.uuid

    def reject(self):
        super().reject()

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectVolumes)
        self._ui.ok.clicked.connect(self._accept)

        connectFieldsToComponents(self._ui.field, self._ui.fieldComponent)

    def _load(self):
        if self._uuid is None:
            self._isNew = True
            data = rules.new('volume')
        else:
            data = rules.stored('volume', self._uuid)
            self._ui.nameWidget.hide()
            self._ui.monitor.setTitle(data.monitorBase.name)

        self._base = data.monitorBase
        self._setValues(rules.values_of('volume', data))

    def _setValues(self, v: dict):
        """Show a monitor in the command's shape (commands/monitors/rules.py values_of)."""
        self._ui.name.setText(v['name'])
        self._ui.writeInterval.setText(v['write_interval'])
        loadWriteControl(self._writeControl, SimpleNamespace(writeControl=v['write_control']))
        self._advanced.setValues(v['advanced'])
        self._ui.reportType.setCurrentIndex(self._ui.reportType.findData(_REPORT_TYPE(v['report_type'])))
        self._ui.field.setCurrentIndex(_fieldIndex(self._ui.field, v['field']))
        self._ui.fieldComponent.setCurrentIndex(
            self._ui.fieldComponent.findData(rules.component_of(v['field_component'])))
        if v['volume']:
            self._setVolume(v['volume'])

    def _values(self) -> dict:
        """The dialog's values in the command's shape."""
        component = self._ui.fieldComponent.currentData()
        return {'name': self._ui.name.text(), 'write_interval': self._ui.writeInterval.text(),
                'write_control': readWriteControl(self._writeControl), 'advanced': self._advanced.values(),
                'report_type': self._ui.reportType.currentData().value,
                'field': rules.field_id(self._ui.field.currentData()),
                'field_component': 'magnitude' if component is None else rules.component_name(component),
                'volume': self._volume}

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            monitor_routes.save('volume', self._values(), self._base, self._isNew)  # monitors.volume.*
        except rules.Refused as e:
            await AsyncMessageBox().information(self, self.tr(e.title), str(e))
            return

        self.accept()

    def _setVolume(self, volume):
        self._volume = volume
        self._ui.volume.setText(CellZoneDB.getCellZoneText(volume))

    def _selectVolumes(self):
        self._dialog = SelectorDialog(self, self.tr("Select Cell Zone"), self.tr("Select Cell Zone"),
                                      CellZoneDB.getCellZoneSelectorItems())
        self._dialog.open()
        self._dialog.accepted.connect(self._volumeChanged)

    def _volumeChanged(self):
        self._setVolume(self._dialog.selectedItem())

# W4 MON-EXPR P-RMEX-23 (REP D-1, monitor side): the field list offers static
# pressure p ("Static Pressure (p)") beside PRESSURE ("Pressure (p_rgh)") on a
# p_rgh module; a saved 'basic:pressure:' keeps its meaning (the solved pressure).
from foamflow.view.widgets.post_field_selector import loadMonitorFieldsComboBox as loadFieldsComboBox  # noqa: E402,F811  X1a: + saved expressions


def _fieldIndex(combo, fid) -> int:
    """The row of the field with id ``fid`` (-1: none)."""
    for i in range(combo.count()):
        if fid is not None and rules.field_id(combo.itemData(i)) == fid:
            return i
    return -1


# OPC (one code path): OK stores through monitors.volume.create / .edit (monitor_routes.save)
from . import monitor_routes  # noqa: E402


# FF-0375: the selector's accepted is connected before open(), so an accept that
# comes at once is not missed. VolumeDialog._selectVolumes keeps its place (line
# cited by the register); this one replaces it before any dialog is made.
_selectVolumesConnectedLate = VolumeDialog._selectVolumes


def _selectVolumesConnectedFirst(self):
    self._dialog = SelectorDialog(self, self.tr("Select Cell Zone"), self.tr("Select Cell Zone"),
                                  CellZoneDB.getCellZoneSelectorItems())
    self._dialog.accepted.connect(self._volumeChanged)
    self._dialog.open()


def _installConnectedFirst(cls):
    """Bind the selector that connects before it opens on the view's own class
    (no store write); the old body stays reachable as ``__wrapped__``."""
    import functools
    cls._selectVolumes = functools.update_wrapper(
        _selectVolumesConnectedFirst, _selectVolumesConnectedLate, assigned=(), updated=())


_installConnectedFirst(VolumeDialog)
