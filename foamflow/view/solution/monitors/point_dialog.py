#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

logger = logging.getLogger(__name__)

from types import SimpleNamespace

from PySide6.QtWidgets import QDialog

from foamflow_core.mesh import Bounds
from widgets.async_message_box import AsyncMessageBox
from widgets.rendering.point_widget import PointWidget
from widgets.selector_dialog import SelectorDialog

from foamflow.app import app
from foamflow.commands.monitors import rules
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.mesh import volume_locate
from foamflow.view.widgets.post_field_selector import loadFieldsComboBox, connectFieldsToComponents
from .monitor_options import addMonitorOptions
from .write_control import addFullVectorItem, addProbeRows, addWriteControlRow, loadWriteControl, readWriteControl
from .point_dialog_ui import Ui_PointDialog
from foamflow.core_utils import tasks


def regionForTypedPoint(regions):
    """The region of a point typed by coordinate when no mesh is loaded to locate it (GG-511;
    the rule: commands/monitors/rules.py point_region_without_mesh)."""
    return rules.point_region_without_mesh(regions)


def _fieldIndex(combo, fid) -> int:
    """The row of the field with id ``fid`` (-1: none)."""
    for i in range(combo.count()):
        if fid is not None and rules.field_id(combo.itemData(i)) == fid:
            return i
    return -1


class PointDialog(QDialog):
    TEXT_FOR_NONE_BOUNDARY = 'None'

    def __init__(self, parent, uuid=None):
        """Constructs point monitor setup dialog.

        Args:
            name: Force Monitor name. If None, create a new monitor.
        """
        super().__init__(parent)
        self._ui = Ui_PointDialog()
        self._ui.setupUi(self)
        self._writeControl = addWriteControlRow(self._ui)  # GG-688
        self._advanced = addMonitorOptions(self._ui, 'point', self._writeControl)  # R2-fix5 GFOS
        self._fixedLocations, self._interpolationScheme = addProbeRows(self._ui)  # MA-034
        addFullVectorItem(self._ui.fieldComponent)  # GG-077/GG-640

        self._uuid = uuid
        self._base = None
        self._isNew = False
        self._snapOntoBoundary = None

        self._renderingView = app.renderingView.view()
        self._bounds = Bounds(*self._renderingView.getBounds())
        self._pointWidget = PointWidget(self._renderingView)

        loadFieldsComboBox(self._ui.field)

        self._pointWidget.outlineOff()
        self._pointWidget.setBounds(self._bounds)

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

    def done(self, result):
        self._pointWidget.off()

        super().done(result)

    def _connectSignalsSlots(self):
        self._ui.select.clicked.connect(self._selectSnapOntoBoundary)
        self._ui.coordinateX.editingFinished.connect(self._movePointWidget)
        self._ui.coordinateY.editingFinished.connect(self._movePointWidget)
        self._ui.coordinateZ.editingFinished.connect(self._movePointWidget)
        self._ui.ok.clicked.connect(self._accept)

        connectFieldsToComponents(self._ui.field, self._ui.fieldComponent)

    def _load(self):
        if self._uuid is None:
            self._isNew = True
            data = rules.new('point')
        else:
            data = rules.stored('point', self._uuid)
            self._ui.nameWidget.hide()
            self._ui.monitor.setTitle(data.monitorBase.name)

        self._base = data.monitorBase
        self._setValues(rules.values_of('point', data))
        self._movePointWidget()
        self._pointWidget.on()

    def _setValues(self, v: dict):
        """Show a monitor in the command's shape (commands/monitors/rules.py values_of)."""
        self._ui.name.setText(v['name'])
        self._ui.writeInterval.setText(v['write_interval'])
        loadWriteControl(self._writeControl, SimpleNamespace(writeControl=v['write_control']))
        self._advanced.setValues(v['advanced'])
        self._fixedLocations.setChecked(v['fixed_locations'])  # MA-034
        self._interpolationScheme.setCurrentIndex(max(0, self._interpolationScheme.findData(v['interpolation_scheme'])))
        self._ui.field.setCurrentIndex(_fieldIndex(self._ui.field, v['field']))
        self._ui.fieldComponent.setCurrentIndex(
            self._ui.fieldComponent.findData(rules.component_of(v['field_component'])))
        for edit, text in zip((self._ui.coordinateX, self._ui.coordinateY, self._ui.coordinateZ), v['coordinate']):
            edit.setText(text)
        self._setSnapOntoBoundary(v['snap_onto_boundary'])

    def _values(self) -> dict:  # the dialog's values in the command's shape
        component = self._ui.fieldComponent.currentData()
        return {'name': self._ui.name.text(), 'write_interval': self._ui.writeInterval.text(),
                'write_control': readWriteControl(self._writeControl), 'advanced': self._advanced.values(),
                'fixed_locations': self._fixedLocations.isChecked(),
                'interpolation_scheme': self._interpolationScheme.currentData() or 'cell',
                'field': rules.field_id(self._ui.field.currentData()),
                'field_component': 'magnitude' if component is None else rules.component_name(component),
                'coordinate': [self._ui.coordinateX.text(), self._ui.coordinateY.text(), self._ui.coordinateZ.text()],
                'snap_onto_boundary': self._snapOntoBoundary}

    @tasks.guardedAsyncSlot()
    async def _accept(self):
        values = self._values()
        try:
            rules.head('point', values, self._base.name)  # name, then the field
        except rules.Refused as e:
            await AsyncMessageBox().information(self, self.tr(e.title), str(e))
            return

        regions = coredb.CoreDB().getRegions()
        region = None
        if self._snapOntoBoundary != '0':
            region = rules.region_of('point', values)
        else:
            coordinate = (float(self._ui.coordinateX.text()),
                          float(self._ui.coordinateY.text()),
                          float(self._ui.coordinateZ.text()))
            if app.internalMeshActorsLoaded():
                # FRZ-01 / R11.14 A2.4 P4: locate.point where the mesh is held
                region = await volume_locate.regionForPoint(coordinate, regions)
            else:
                region = regionForTypedPoint(regions)  # GG-511

        if region is None:
            await AsyncMessageBox().information(self, self.tr('Input Erropr'), self._noRegionMessage())
            return

        try:
            monitor_routes.save('point', values, self._base, self._isNew, region)  # monitors.point.create/edit
        except rules.Refused as e:
            await AsyncMessageBox().information(self, self.tr(e.title), str(e))
            return

        self.accept()

    def _setSnapOntoBoundary(self, bcid):
        if bcid is None or bcid == '0':
            self._ui.snapOntoBoundary.setText(self.TEXT_FOR_NONE_BOUNDARY)
            self._snapOntoBoundary = '0'
        else:
            self._ui.snapOntoBoundary.setText(BoundaryDB.getBoundaryText(bcid))
            self._snapOntoBoundary = bcid

    def _selectSnapOntoBoundary(self):
        self._dialog = SelectorDialog(self, self.tr("Select Boundary"), self.tr("Select Boundary"),
                                      BoundaryDB.getBoundarySelectorItems(), self.TEXT_FOR_NONE_BOUNDARY)
        self._dialog.accepted.connect(self._snapOntoBoundaryChanged)
        self._dialog.open()

    def _snapOntoBoundaryChanged(self):
        self._setSnapOntoBoundary(self._dialog.selectedItem())

    def _movePointWidget(self):
        try:
            point = (
                float(self._ui.coordinateX.text()),
                float(self._ui.coordinateY.text()),
                float(self._ui.coordinateZ.text())
            )

            if self._bounds.includes(point):
                self._pointWidget.setPosition(*point)
                self._pointWidget.on()
            else:
                self._pointWidget.off()
        except Exception:
            logger.exception('Failed to parse point coordinates for point widget')
            self._pointWidget.off()

    def _noRegionMessage(self):
        # A point located by coordinate needs the mesh actors; with none loaded the
        # region search above walks nothing, and the user is told why (FF-H1047).
        if self._snapOntoBoundary == '0' and not app.internalMeshActorsLoaded():
            return self.tr('No mesh loaded. Open or load a mesh first.')
        return self.tr('Select Point in a region')


# W4 MON-EXPR P-RMEX-23 (REP D-1, monitor side): the field list offers static
# pressure p ("Static Pressure (p)") beside PRESSURE ("Pressure (p_rgh)") on a
# p_rgh module; a saved 'basic:pressure:' keeps its meaning (the solved pressure).
from foamflow.view.widgets.post_field_selector import loadReportFieldsComboBox as loadFieldsComboBox  # noqa: E402,F811

# OPC (one code path): OK stores through monitors.point.create / .edit (monitor_routes.save)
from . import monitor_routes  # noqa: E402


# FF-0372 / FF-0373: OK reads the coordinate inside a check (a text that is not a
# number, or an unknown $parameter, is refused with an Input Error box naming the
# box, as the command's build names it) and the no-region box is titled
# 'Input Error'. PointDialog._accept keeps its place (lines cited by the register);
# this one replaces it before any dialog is made.
_acceptUncheckedCoordinate = PointDialog._accept


def _coordinateOf(dialog) -> tuple:
    """The typed coordinate as floats (ValueError naming the box, from PFloat)."""
    from foamflow_core.pfloat import PFloat
    ui = dialog._ui
    return tuple(float(PFloat(edit.text(), name=name)) for edit, name in (
        (ui.coordinateX, 'Coordinate X'), (ui.coordinateY, 'Coordinate Y'), (ui.coordinateZ, 'Coordinate Z')))


async def _acceptCheckedCoordinate(self):
    values = self._values()
    try:
        rules.head('point', values, self._base.name)  # name, then the field
    except rules.Refused as e:
        await AsyncMessageBox().information(self, self.tr(e.title), str(e))
        return

    regions = coredb.CoreDB().getRegions()
    region = None
    if self._snapOntoBoundary != '0':
        region = rules.region_of('point', values)
    else:
        try:
            coordinate = _coordinateOf(self)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return
        if app.internalMeshActorsLoaded():
            # FRZ-01 / R11.14 A2.4 P4: locate.point where the mesh is held
            region = await volume_locate.regionForPoint(coordinate, regions)
        else:
            region = regionForTypedPoint(regions)  # GG-511

    if region is None:
        await AsyncMessageBox().information(self, self.tr('Input Error'), self._noRegionMessage())
        return

    try:
        monitor_routes.save('point', values, self._base, self._isNew, region)  # monitors.point.create/edit
    except rules.Refused as e:
        await AsyncMessageBox().information(self, self.tr(e.title), str(e))
        return

    self.accept()


def _installCheckedCoordinate(cls):
    """Bind the checked OK on the view's own class (no store write)."""
    cls._accept = cls._acceptCheckedCoordinate = tasks.guardedAsyncSlot()(_acceptCheckedCoordinate)


_installCheckedCoordinate(PointDialog)


# ---------------------------------------------------------------------------------------------- W3B
# HO3 wave 3 lane W3B (plan G5 datums): an imported datum point fills the coordinate fields; OK
# stores them through the monitor's own operation. Hidden without a .foammesh datum point.
def _addDatumPicker(self):
    from foamflow.view.widgets.datum_picker import DatumPicker, setVector
    ui = self._ui
    edits = (ui.coordinateX, ui.coordinateY, ui.coordinateZ)

    def fill(d):
        setVector(edits, d.point)
        self._movePointWidget()

    self._datumPicker = DatumPicker(self, ['point'], fill, 'pointDatumPicker')
    ui.formLayout_2.addRow(self._datumPicker)


def _installW3B():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(PointDialog, _addDatumPicker, 'imported datum picker')


_installW3B()


# ==== R11.14 win tail block: "cells still loading" instead of a read in the window ==================
# Appended so no register-cited line moves.  Server mode: while the data server still reads the cells
# and no volume is held for the region, ``volume_locate.regionForPoint`` answers None and records why;
# the "no region" message then says to try again (nothing reads the cells here).
_noRegionMessageNoLoading = PointDialog._noRegionMessage


def _noRegionMessageWithLoading(self):
    from foamflow.mesh import volume_locate as _vl
    if _vl.takeStillLoading():
        return self.tr(_vl.STILL_LOADING_TEXT)
    return _noRegionMessageNoLoading(self)


_noRegionMessageWithLoading.__name__ = '_noRegionMessage'
_noRegionMessageWithLoading.__wrapped__ = _noRegionMessageNoLoading
PointDialog._noRegionMessage = _noRegionMessageWithLoading
# ==== end of the R11.14 win tail block ==============================================================
