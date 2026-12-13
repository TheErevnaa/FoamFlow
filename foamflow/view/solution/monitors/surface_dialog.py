#!/usr/bin/env python
# -*- coding: utf-8 -*-

from types import SimpleNamespace

import qasync
from PySide6.QtWidgets import QDialog

from widgets.async_message_box import AsyncMessageBox
from widgets.selector_dialog import SelectorDialog

from foamflow.commands.monitors import rules
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType, offeredSurfaceReportTypes, surfaceReportTypeText  # noqa: E501 AH MON P1-08
from foamflow.view.widgets.post_field_selector import loadFieldsComboBox
from .monitor_options import addMonitorOptions
from .write_control import addFullVectorItem, addWriteControlRow, loadWriteControl, readWriteControl
from .surface_dialog_ui import Ui_SurfaceDialog


_REPORT_TYPE = SurfaceReportType


class SurfaceDialog(QDialog):
    def __init__(self, parent, uuid=None):
        """Constructs surface monitor setup dialog.

        Args:
            name: Force Monitor name. If None, create a new monitor.
        """
        super().__init__(parent)
        self._ui = Ui_SurfaceDialog()
        self._ui.setupUi(self)
        self._writeControl = addWriteControlRow(self._ui)  # GG-688
        self._advanced = addMonitorOptions(self._ui, 'surface', self._writeControl)  # R2-fix5 GFOS
        addFullVectorItem(self._ui.fieldComponent)  # GG-077/GG-640

        self._uuid = uuid
        self._base = None
        self._isNew = False

        self._surface = None

        for t in offeredSurfaceReportTypes():  # AH MON P1-08: storable types, honest weighting names
            self._ui.reportType.addItem(surfaceReportTypeText(t), t)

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
        self._ui.select.clicked.connect(self._selectSurface)
        self._ui.reportType.currentIndexChanged.connect(self._updateInputFields)
        self._ui.field.currentIndexChanged.connect(self._updateInputFields)
        self._ui.ok.clicked.connect(self._accept)

    def _load(self):
        if self._uuid is None:
            self._isNew = True
            data = rules.new('surface')
        else:
            data = rules.stored('surface', self._uuid)
            self._ui.nameWidget.hide()
            self._ui.monitor.setTitle(data.monitorBase.name)

        self._base = data.monitorBase
        self._setValues(rules.values_of('surface', data))
        self._updateInputFields()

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
        if v['surface']:
            self._setSurface(v['surface'])

    def _values(self) -> dict:
        """The dialog's values in the command's shape."""
        component = self._ui.fieldComponent.currentData()
        return {'name': self._ui.name.text(), 'write_interval': self._ui.writeInterval.text(),
                'write_control': readWriteControl(self._writeControl), 'advanced': self._advanced.values(),
                'report_type': self._ui.reportType.currentData().value,
                'field': rules.field_id(self._ui.field.currentData()),
                'field_component': 'magnitude' if component is None else rules.component_name(component),
                'surface': self._surface}

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            monitor_routes.save('surface', self._values(), self._base, self._isNew)  # monitors.surface.*
        except rules.Refused as e:
            await AsyncMessageBox().information(self, self.tr(e.title), str(e))
            return

        self.accept()

    def _setSurface(self, surface):
        self._surface = surface
        self._ui.surface.setText(BoundaryDB.getBoundaryText(surface))

    def _selectSurface(self):
        self._dialog = SelectorDialog(self, self.tr("Select Boundary"), self.tr("Select Boundary"),
                                      BoundaryDB.getBoundarySelectorItems())
        self._dialog.accepted.connect(self._surfaceChanged)
        self._dialog.open()

    def _surfaceChanged(self):
        self._setSurface(self._dialog.selectedItem())

    def _updateInputFields(self):
        reportType: SurfaceReportType = self._ui.reportType.currentData()
        component = self._ui.fieldComponent.currentData()
        fid, fieldOn, componentName, componentOn = rules.surface_field_rule(
            reportType, rules.field_id(self._ui.field.currentData()),
            'magnitude' if component is None else rules.component_name(component))
        self._ui.field.setEnabled(fieldOn)
        if fid != rules.field_id(self._ui.field.currentData()):
            self._ui.field.setCurrentIndex(_fieldIndex(self._ui.field, fid))
        if not componentOn:
            self._ui.fieldComponent.setCurrentIndex(
                self._ui.fieldComponent.findData(rules.component_of(componentName)))
        self._ui.fieldComponent.setEnabled(componentOn)

        self._showWeightField(reportType)

    # ---- AH MON P1-08: the actual weight field of a weighted report type ------------------- #
    def _showWeightField(self, reportType):
        from PySide6.QtWidgets import QLabel
        from foamflow.openfoam.function_objects.flux_basis import weightFieldText
        label = getattr(self, '_weightField', None)
        if label is None:
            label = self._weightField = QLabel(self)
            label.setObjectName('surfaceWeightField')
            label.setWordWrap(True)
            self._weightFieldCaption = QLabel(self.tr('Weight field'), self)
            layout = self._ui.reportType.parentWidget().layout()
            row, _role = layout.getWidgetPosition(self._ui.reportType)
            layout.insertRow(row + 1, self._weightFieldCaption, label)
            self._advanced._weights.textChanged.connect(lambda *_: self._showWeightField(
                self._ui.reportType.currentData()))
        try:
            rname = BoundaryDB.getBoundaryRegion(self._surface) if self._surface else ''
        except Exception:   # noqa: BLE001 - a deleted boundary: the default region
            rname = ''
        options = {'weightFields': self._advanced._weights.text().split()}
        try:
            text = weightFieldText(reportType, rname, options)
        except Exception:   # noqa: BLE001 - never blocks the dialog
            text = ''
        label.setText(text)
        label.setVisible(bool(text))
        self._weightFieldCaption.setVisible(bool(text))
        # AK P303: a flow sum takes no weight field, so Advanced > Weight fields is not offered for it
        self._advanced._weights.setEnabled(reportType != SurfaceReportType.FLOW_SPLIT)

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


# OPC (one code path): OK stores through monitors.surface.create / .edit (monitor_routes.save)
from . import monitor_routes  # noqa: E402
