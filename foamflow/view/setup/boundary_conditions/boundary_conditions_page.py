#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

import qasync
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTreeWidgetItem

from widgets.async_message_box import AsyncMessageBox

from foamflow.app import app
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryType, BoundaryDB, GeometricalType
from foamflow.coredb.project import Project
from foamflow.coredb.region_db import DEFAULT_REGION_NAME
from foamflow.openfoam import parallel
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.dialog_helper import (
    DialogManagerMixin, showModelessEditor)
from .ABL_inlet_dialog import ABLInletDialog
from .boundary_conditions_page_ui import Ui_BoundaryConditionsPage
from .boundary_type_picker import BoundaryTypePicker
from .boundary_widget import BoundaryWidget
from .copy_dialog import CopyDialog
from .cyclic_dialog import CyclicDialog
from .cyclicACMI_dialog import CyclicACMIDialog
from .nonconformal_cyclic_dialog import NonConformalCyclicDialog
from .exhaust_fan_dialog import ExhaustFanDialog
from .fan_dialog import FanDialog
from .flow_rate_inlet_dialog import FlowRateInletDialog
from .flow_rate_outlet_dialog import FlowRateOutletDialog
from .supersonic_inflow_dialog import SupersonicInflowDialog
from .velocity_outlet_dialog import VelocityOutletDialog
from .outflow_dialog import OutflowDialog
from .free_stream_dialog import FreeStreamDialog
from .interface_dialog import InterfaceDialog
from .open_channel_inlet_dialog import OpenChannelInletDialog
from .open_channel_outlet_dialog import OpenChannelOutletDialog
from .porous_jump_dialog import PorousJumpDialog
from .pressure_inlet_dialog import PressureInletDialog
from .pressure_outlet_dialog import PressureOutletDialog
from .intake_fan_dialog import IntakeFanDialog
from .thermo_coupled_wall_dialog import ThermoCoupledWallDialog
from .velocity_inlet_dialog import VelocityInletDialog
from .wall_dialog import WallDialog
from .custom_bc_dialog import CustomBCDialog

logger = logging.getLogger(__name__)


DIALOGS = {
    BoundaryType.VELOCITY_INLET: VelocityInletDialog,
    BoundaryType.FLOW_RATE_INLET: FlowRateInletDialog,
    BoundaryType.PRESSURE_INLET: PressureInletDialog,
    BoundaryType.INTAKE_FAN: IntakeFanDialog,
    BoundaryType.ABL_INLET: ABLInletDialog,
    BoundaryType.OPEN_CHANNEL_INLET: OpenChannelInletDialog,
    BoundaryType.FREE_STREAM: FreeStreamDialog,
    BoundaryType.SUPERSONIC_INFLOW: SupersonicInflowDialog,
    BoundaryType.VELOCITY_OUTLET: VelocityOutletDialog,
    BoundaryType.FLOW_RATE_OUTLET: FlowRateOutletDialog,
    BoundaryType.PRESSURE_OUTLET: PressureOutletDialog,
    BoundaryType.EXHAUST_FAN: ExhaustFanDialog,
    BoundaryType.OPEN_CHANNEL_OUTLET: OpenChannelOutletDialog,
    BoundaryType.OUTFLOW: OutflowDialog,
    BoundaryType.WALL: WallDialog,
    BoundaryType.THERMO_COUPLED_WALL: ThermoCoupledWallDialog,
    BoundaryType.POROUS_JUMP: PorousJumpDialog,
    BoundaryType.FAN: FanDialog,
    BoundaryType.SYMMETRY: None,
    BoundaryType.INTERFACE: InterfaceDialog,
    BoundaryType.EMPTY: None,
    BoundaryType.CYCLIC: CyclicDialog,
    BoundaryType.CYCLIC_ACMI: CyclicACMIDialog,
    BoundaryType.NON_CONFORMAL_CYCLIC: NonConformalCyclicDialog,
    BoundaryType.WEDGE: None,
}


class BoundaryItem(QTreeWidgetItem):
    def __init__(self, parent, widget):
        super().__init__(parent, widget.bcid)

        self._widget = widget

        self.setFlags(self.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        self.setCheckState(0, Qt.CheckState.Checked)

        self.treeWidget().setItemWidget(self, 1, widget)

    def __lt__(self, other):
        return self._widget.bcname().lower() < other._widget.bcname().lower()

    def bctype(self):
        return self._widget.type()

    def reloadType(self):
        self._widget.setType(BoundaryDB.getBoundaryType(self.type()))


class BoundaryConditionsPage(ContentPage, DialogManagerMixin):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_BoundaryConditionsPage()
        self._ui.setupUi(self)

        self._boundaries: dict[str: BoundaryItem] = {}

        self._dialog = None
        self._typePicker = None

        self._ui.boundaries.setSortingEnabled(True)
        self._ui.boundaries.sortByColumn(0, Qt.SortOrder.AscendingOrder)

        self._ui.edit.setEnabled(False)

        self._connectSignalsSlots()
        self._updateCopyEnabled()
        self._load()

    def closeEvent(self, event):
        self._disconnectSignalsSlots()

        super().closeEvent(event)

    def _connectSignalsSlots(self):
        self._ui.filter.textChanged.connect(self._filterChanged)
        self._ui.boundaries.itemDoubleClicked.connect(self._doubleClicked)
        self._ui.boundaries.itemChanged.connect(self._itemChanged)
        self._ui.boundaries.currentItemChanged.connect(self._onSelectedBoundaryChanged)
        self._ui.copy.clicked.connect(self._copy)
        self._ui.edit.clicked.connect(self._edit)
        self._ui.changeType.clicked.connect(self._changeTypeClicked)
        self._ui.customBC.clicked.connect(self._editCustomBC)
        # 'Browse boundary condition type' window removed: the v13 catalog is now
        # surfaced inside the Custom BC editor (single type entry point = picker).

        Project.instance().solverStatusChanged.connect(self._updateCopyEnabled)

    def _disconnectSignalsSlots(self):
        Project.instance().solverStatusChanged.disconnect(self._updateCopyEnabled)

    def _load(self):
        self._ui.boundaries.clear()
        self._boundaries.clear()
        db = coredb.CoreDB()
        regions = db.getRegions()
        if len(regions) == 1 and not regions[0]:
            item = QTreeWidgetItem(self._ui.boundaries, [DEFAULT_REGION_NAME], 0)
            item.setFirstColumnSpanned(True)
            self._addBoundaryItems(item, '')
        else:
            for rname in regions:
                item = QTreeWidgetItem(self._ui.boundaries, [rname], 0)
                item.setFirstColumnSpanned(True)
                self._addBoundaryItems(item, rname)

        self._ui.boundaries.expandAll()
        self._ui.boundaries.resizeColumnToContents(0)

        self._notifyCustomBCMigration()

        if app.meshModel():
            self._selectPickedBoundary()
            self._meshUpdated()

    def _notifyCustomBCMigration(self):
        """H7: one-time notice when a legacy custom-BC sidecar was migrated."""
        try:
            from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
            from PySide6.QtWidgets import QMessageBox
            caseRoot = WorkflowAPIFacade.caseRoot()
            if caseRoot is None:
                return
            model = CustomBCModel(caseRoot)
            if not model.was_migrated_from_legacy():
                return
            count = len(model.migrated_boundaries())
            model.save()  # stamp the schema version so this notice fires once
            QMessageBox.information(
                self, self.tr('Custom Boundary Conditions Migrated'),
                self.tr(f'{count} boundary(ies) with custom field conditions were '
                        f'migrated to the new custom-BC system and are now shown '
                        f'as Custom on their fields.'))
        except Exception:
            logger.debug('Custom BC migration notice skipped', exc_info=True)

    def _updateCopyEnabled(self):
        self._ui.copy.setEnabled(not WorkflowAPIFacade.instance().is_solver_active() and self._ui.boundaries.currentItem() is not None)

    def _updateEditEnabled(self):
        item = self._ui.boundaries.currentItem()
        index = self._ui.boundaries.indexOfTopLevelItem(item)

        if index == -1 and item is not None:  # Not Top level item
            bctype = item.bctype()
            self._ui.changeType.setEnabled(True)
            if bctype and DIALOGS.get(bctype):
                self._ui.edit.setEnabled(True)
                self._ui.customBC.setEnabled(True)
                return
            else:
                self._ui.edit.setEnabled(False)
                self._ui.customBC.setEnabled(False)
                return

        self._ui.edit.setEnabled(False)
        self._ui.customBC.setEnabled(False)
        self._ui.changeType.setEnabled(False)

    def _meshUpdated(self):
        app.meshModel().currentActorChanged.connect(self._selectPickedBoundary)

    def _filterChanged(self):
        filterText = self._ui.filter.text().lower()

        rnum = self._ui.boundaries.topLevelItemCount()
        for i in range(0, rnum):
            item = self._ui.boundaries.topLevelItem(i)
            bnum = item.childCount()
            self._ui.boundaries.invisibleRootItem()
            for j in range(0, bnum):
                childItem = item.child(j)
                boundaryWidget = self._ui.boundaries.itemWidget(childItem, 1)
                childItem.setHidden(filterText not in boundaryWidget.bcname().lower())

    def _addBoundaryItems(self, parent, rname):
        db = coredb.CoreDB()
        boundaries = db.getBoundaryConditions(rname)
        for bcid, bcname, bctype in boundaries:
            widget = BoundaryWidget(rname, bcid, bcname, BoundaryType(bctype))
            widget.rightClicked.connect(self._showTypePicker)
            self._boundaries[str(bcid)] = BoundaryItem(parent, widget)

    def _itemChanged(self, item, column):
        bcid = item.type()
        if bcid:
            if item.checkState(column) == Qt.CheckState.Checked:
                app.meshModel().showActor(bcid)
            else:
                app.meshModel().hideActor(bcid)

    def _doubleClicked(self, item, column):
        if column:
            self._edit()

    @qasync.asyncSlot()
    async def _changeBoundaryType(self, bcid, bctype: BoundaryType):
        oldType = BoundaryService.getBoundary(bcid).bctype
        if oldType != bctype:
            BoundaryService.updateBoundaryType(bcid, bctype)

            boundary = BoundaryService.getBoundary(bcid).boundary
            self._boundaries[bcid].reloadType()
            self._updateEditEnabled()

            if boundary.coupledBoundary != '0':
                self._boundaries[boundary.coupledBoundary].reloadType()
            elif BoundaryDB.needsCoupledBoundary(bctype):
                if parallel.getNP() > 1 and BoundaryDB.getGeometryType(bctype) in [GeometricalType.CYCLIC, GeometricalType.CYCLIC_AMI, GeometricalType.NON_CONFORMAL_CYCLIC]:
                    message = self.tr('1. This boundary type requires a coupled boundary. It is configured in the next dialog.\n\n' \
                                      '2. The current decomposed mesh could potentially be incompatible with this boundary type change.' \
                                      ' It is recommended to work in serial mode (single processor) when making this change.')
                else:
                    message = self.tr('This boundary type requires a coupled boundary.\nIt is configured in the next dialog.')

                await AsyncMessageBox().information(self, self.tr('Warning for ')+BoundaryDB.dbBoundaryTypeToText(bctype), message)

            self._edit()

    def _onCouplingBoundaryEdited(self):
        self._boundaries[self._dialog.coupleBoundary()].reloadType()

    @qasync.asyncSlot()
    async def _copy(self):
        if item := self._ui.boundaries.currentItem():
            bcid = str(item.type())
            bctype = self._boundaries[bcid].bctype()
            if BoundaryDB.needsCoupledBoundary(bctype):
                await AsyncMessageBox().information(
                    self, self.tr('Input Error'),
                    self.tr('{} boundary conditions cannot be copied.'.format(BoundaryDB.dbBoundaryTypeToText(bctype))))
                return

            self._dialog = CopyDialog(self, bcid)
            self._dialog.boundariesCopied.connect(self._refresh)
            self._dialog.open()
        else:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'), self.tr('Select a source boundary to copy its conditions'))


    def _edit(self):
        if item := self._ui.boundaries.currentItem():
            bcid = str(item.type())
            if bcid:
                bctype = self._boundaries[bcid].bctype()
                dialogClass = DIALOGS.get(bctype)
                if dialogClass:
                    self._dialog = dialogClass(self, str(bcid))
                    self._attachFieldBCOverrides(self._dialog, str(bcid))
                    if BoundaryDB.needsCoupledBoundary(bctype):
                        self._dialog.accepted.connect(self._onCouplingBoundaryEdited)
                    showModelessEditor(
                        self, self._dialog, f'boundary.{bctype.value}')

    def _attachFieldBCOverrides(self, dialog, bcid):
        """Embed saved Field BC selectors into physical type dialogs (D12/D13)."""
        try:
            from .field_bc_override_widget import FieldBCOverrideWidget
            caseRoot = WorkflowAPIFacade.caseRoot()
            widget = FieldBCOverrideWidget(bcid, caseRoot, dialog)
            if widget.isHidden():   # no editable fields → nothing to attach
                return

            if hasattr(dialog, '_ui') and hasattr(dialog._ui, 'dialogContents'):
                layout = dialog._ui.dialogContents.layout()
                if layout is not None:
                    layout.addWidget(widget)
            elif hasattr(dialog, 'bodyLayout'):
                dialog.bodyLayout.addWidget(widget)
            else:
                return

            dialog._fieldBCOverrideWidget = widget
            dialog.accepted.connect(widget.save)
        except Exception:
            logger.debug('Could not attach Field BC override widget', exc_info=True)

    def _makeTypePicker(self):
        picker = BoundaryTypePicker(self)
        picker.picked.connect(self._changeBoundaryType)
        picker.presetPicked.connect(self._applyPreset)
        picker.manageRequested.connect(self._openManageCustomTypes)
        return picker

    def _showTypePicker(self, bcid, point):
        self._typePicker = self._makeTypePicker()
        self._typePicker.open(str(bcid), point)

    def _changeTypeClicked(self):
        """Handle Change Type button click — show the type picker popup."""
        item = self._ui.boundaries.currentItem()
        if item is not None and item.type() != 0:
            bcid = str(item.type())
            # Show the picker at the button's position
            pos = self._ui.changeType.mapToGlobal(self._ui.changeType.rect().bottomLeft())
            self._typePicker = self._makeTypePicker()
            self._typePicker.open(bcid, pos)

    def _applyPreset(self, bcid, name):
        """Apply a Custom Boundary Preset to the boundary (WS-H3/H4)."""
        try:
            from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
            from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
            caseRoot = WorkflowAPIFacade.caseRoot()
            model = CustomBCModel(caseRoot, include_library=True)
            model.apply_preset(bcid, name)
            model.save()
            BoundaryCondition.reset_custom_bc_store()
        except Exception:
            logger.exception('Failed to apply custom preset "%s" to %s', name, bcid)

    def _openManageCustomTypes(self):
        from .manage_custom_types_dialog import ManageCustomTypesDialog
        caseRoot = WorkflowAPIFacade.caseRoot()
        self._dialog = ManageCustomTypesDialog(self, caseRoot)
        showModelessEditor(self, self._dialog, 'boundary.customTypes')

    def _onSelectedBoundaryChanged(self, current):
        self._updateEditEnabled()
        self._updateCopyEnabled()

        if self._ui.boundaries.currentItem() is not None:
            app.meshModel().setCurrentId(current.type())

    def _selectPickedBoundary(self):
        if app.meshModel().currentId():
            self._ui.boundaries.setCurrentItem(self._boundaries[str(app.meshModel().currentId())])
        else:
            self._ui.boundaries.setCurrentItem(None)

    def _refresh(self, boundaries):
        for bcid in boundaries:
            self._boundaries[str(bcid)].reloadType()

    def _editCustomBC(self):
        if item := self._ui.boundaries.currentItem():
            bcid = str(item.type())
            if bcid:
                try:
                    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
                    caseRoot = WorkflowAPIFacade.caseRoot()
                    self._dialog = CustomBCDialog(self, bcid, caseRoot)
                    showModelessEditor(self, self._dialog, 'boundary.custom')
                except Exception:
                    logger.exception('Failed to open Custom BC editor with case root; falling back to no case root')
                    self._dialog = CustomBCDialog(self, bcid, None)
                    showModelessEditor(self, self._dialog, 'boundary.custom')
