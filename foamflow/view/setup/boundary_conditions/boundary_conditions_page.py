#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

import qasync
from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt
from PySide6.QtWidgets import QMessageBox, QTreeWidgetItem

from widgets.async_message_box import AsyncMessageBox

from foamflow.app import app
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryType, BoundaryDB, GeometricalType
from foamflow.coredb.project import Project
from foamflow.coredb.region_db import DEFAULT_REGION_NAME
from foamflow.openfoam import parallel
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.view.widgets.content_page import ContentPage; from foamflow.view.widgets.tree_rows import expandAllRows
from foamflow.view.widgets.dialog_helper import (
    DialogManagerMixin, mayOpenEditor, showModelessEditor)
from .ABL_inlet_dialog import ABLInletDialog
from .boundary_conditions_page_ui import Ui_BoundaryConditionsPage
from .boundary_type_picker import BoundaryTypePicker
from .boundary_widget import BoundaryWidget
from .copy_dialog import CopyDialog
from .cyclic_dialog import CyclicDialog

from .nonconformal_cyclic_dialog import NonConformalCyclicDialog
from .exhaust_fan_dialog import ExhaustFanDialog
from .fan_dialog import FanDialog
from .flow_rate_inlet_dialog import FlowRateInletDialog
from .flow_rate_outlet_dialog import FlowRateOutletDialog
from .supersonic_inflow_dialog import SupersonicInflowDialog; from .supersonic_freestream_dialog import SupersonicFreestreamDialog
from .velocity_outlet_dialog import VelocityOutletDialog
from .outflow_dialog import OutflowDialog
from .free_stream_dialog import FreeStreamDialog
from .interface_dialog import InterfaceDialog
from .open_channel_inlet_dialog import OpenChannelInletDialog
from .open_channel_outlet_dialog import OpenChannelOutletDialog
from .porous_jump_dialog import PorousJumpDialog
from .pressure_inlet_dialog import PressureInletDialog
from .pressure_outlet_dialog import PressureOutletDialog
from .plenum_dialog import PlenumDialog
from .intake_fan_dialog import IntakeFanDialog
from .thermo_coupled_wall_dialog import ThermoCoupledWallDialog
from .velocity_inlet_dialog import VelocityInletDialog
from .mapped_dialog import MappedDialog
from .wall_dialog import WallDialog
from .wave_dialog import WaveDialog
from .custom_bc_dialog import CustomBCDialog

logger = logging.getLogger(__name__)


DIALOGS = {
    BoundaryType.VELOCITY_INLET: VelocityInletDialog,
    BoundaryType.MAPPED: MappedDialog,  # GG-876
    BoundaryType.FLOW_RATE_INLET: FlowRateInletDialog,
    BoundaryType.PRESSURE_INLET: PressureInletDialog,
    BoundaryType.INTAKE_FAN: IntakeFanDialog,
    BoundaryType.ABL_INLET: ABLInletDialog,
    BoundaryType.OPEN_CHANNEL_INLET: OpenChannelInletDialog,
    BoundaryType.FREE_STREAM: FreeStreamDialog,
    BoundaryType.SUPERSONIC_INFLOW: SupersonicInflowDialog,
    BoundaryType.SUPERSONIC_FREESTREAM: SupersonicFreestreamDialog,
    BoundaryType.PLENUM: PlenumDialog,  # FA-RF2-7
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

    BoundaryType.NON_CONFORMAL_CYCLIC: NonConformalCyclicDialog,
    BoundaryType.WEDGE: None,
    # GG-316: the wave train is constant/waveProperties. D9 GAP-V03-58: the patch
    # sets its phase fractions / scalars above and below the wave (waveInletOutlet).
    BoundaryType.WAVE: WaveDialog,
}


def _dialogFor(bctype, bcid):
    """D9 GAP-V03-58: the dialog class of a boundary, or None when it has nothing to set."""
    dialogClass = DIALOGS.get(bctype)
    has = getattr(dialogClass, 'hasContent', None)
    if dialogClass is not None and has is not None:
        try:
            return dialogClass if has(str(bcid)) else None
        except Exception:
            return None
    return dialogClass


class BoundaryItem(QTreeWidgetItem):
    """One boundary row.

    FRZ-15: the row's card (BoundaryWidget) is built only when the row first
    comes into view. A case with thousands of patches used to build one widget
    per patch on the GUI thread when the page opened. The row keeps the
    boundary's name and type itself, so filtering, sorting and
    the page's own lookups never need the widget.
    """

    def __init__(self, parent, rname, bcid, bcname, bctype: BoundaryType, rightClicked=None, rowHeight=0):
        super().__init__(bcid)

        self._rname = rname
        self._bcid = bcid
        self._bcname = bcname
        self._bctype = bctype
        self._rightClicked = rightClicked
        self._rowWidget = None

        # Size and flags are set before the row joins the tree: in the tree each
        # would emit itemChanged while the eye is still unchecked.
        if rowHeight:
            # A row without its card yet keeps the card's height, so the list
            # does not move when the card is built.
            self.setSizeHint(1, QSize(0, rowHeight))
        self.setFlags(self.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        parent.addChild(self)

        self.setCheckState(0, Qt.CheckState.Checked)

    def __lt__(self, other):
        return self.bcname().lower() < other.bcname().lower()

    @property
    def rname(self):
        return self._rname

    @property
    def bcid(self):
        return self._bcid

    def bcname(self):
        return self._bcname

    def bctype(self):
        return self._bctype

    def hasWidget(self) -> bool:
        return self._rowWidget is not None

    def widget(self) -> BoundaryWidget:
        """The row's card, built and placed in the tree on first use."""
        if self._rowWidget is None:
            widget = BoundaryWidget(self._rname, self._bcid, self._bcname, self._bctype)
            if self._rightClicked is not None:
                widget.rightClicked.connect(self._rightClicked)
            self._rowWidget = widget
            self.treeWidget().setItemWidget(self, 1, widget)
        return self._rowWidget

    @property
    def _widget(self):
        return self.widget()

    def reloadType(self):
        self._bctype = BoundaryDB.getBoundaryType(self.type())
        if self._rowWidget is not None:
            self._rowWidget.setType(self._bctype)


class _ViewportWatcher(QObject):
    """Calls `callback` when the boundary list's viewport is shown or resized."""

    def __init__(self, viewport, callback):
        super().__init__(viewport)
        self._callback = callback
        viewport.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._callback()
        return False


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

        self._rowHeight = 0
        self._viewportWatcher = _ViewportWatcher(self._ui.boundaries.viewport(), self._buildVisibleRows)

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
        self._ui.boundaries.verticalScrollBar().valueChanged.connect(self._buildVisibleRows)
        self._ui.boundaries.verticalScrollBar().rangeChanged.connect(self._buildVisibleRows)
        self._ui.boundaries.itemExpanded.connect(self._buildVisibleRows)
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
        tree = self._ui.boundaries
        self._rowHeight = self._boundaryRowHeight()
        # FRZ-15: with sorting on, every added row re-sorts the list. Sort once,
        # after the build.
        tree.setSortingEnabled(False)
        tree.setUpdatesEnabled(False)
        try:
            tree.clear()
            self._boundaries.clear()
            db = coredb.CoreDB()
            regions = db.getRegions()
            if len(regions) == 1 and not regions[0]:
                item = QTreeWidgetItem(tree, [DEFAULT_REGION_NAME], 0)
                item.setFirstColumnSpanned(True)
                self._addBoundaryItems(item, '')
            else:
                for rname in regions:
                    item = QTreeWidgetItem(tree, [rname], 0)
                    item.setFirstColumnSpanned(True)
                    self._addBoundaryItems(item, rname)

            tree.setSortingEnabled(True)
            tree.sortByColumn(0, Qt.SortOrder.AscendingOrder)
            expandAllRows(tree)   # the rows are built below, never from inside the layout
            tree.resizeColumnToContents(0)
        finally:
            tree.setUpdatesEnabled(True)
        self._buildVisibleRows()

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
                self.tr('{0} boundary(ies) with custom field conditions were '
                        'migrated to the new custom-BC system and are now shown '
                        'as Custom on their fields.').format(count))
        except Exception:
            logger.debug('Custom BC migration notice skipped', exc_info=True)

    def _updateCopyEnabled(self):
        item = self._ui.boundaries.currentItem()
        # Copy acts on a boundary row; the region row (top level) has no boundary to copy.
        self._ui.copy.setEnabled(not WorkflowAPIFacade.instance().is_solver_active() and item is not None
                                 and self._ui.boundaries.indexOfTopLevelItem(item) == -1)

    def _updateEditEnabled(self):
        item = self._ui.boundaries.currentItem()
        index = self._ui.boundaries.indexOfTopLevelItem(item)

        if index == -1 and item is not None:  # Not Top level item
            bctype = item.bctype()
            self._ui.changeType.setEnabled(True)
            if bctype and _dialogFor(bctype, item.type()):  # D9 GAP-V03-58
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
                childItem.setHidden(filterText not in childItem.bcname().lower())

        self._buildVisibleRows()

    def _addBoundaryItems(self, parent, rname):
        db = coredb.CoreDB()
        boundaries = db.getBoundaryConditions(rname)
        for bcid, bcname, bctype in boundaries:
            item = BoundaryItem(parent, rname, bcid, bcname, BoundaryType(bctype),
                                self._showTypePicker, self._rowHeight)
            self._boundaries[str(bcid)] = item

    def _boundaryRowHeight(self) -> int:
        """Height of one boundary card, measured on a throwaway card."""
        probe = BoundaryWidget('', 0, '', BoundaryType.WALL)
        try:
            return probe.sizeHint().height()
        finally:
            probe.deleteLater()

    def _buildVisibleRows(self, *_):
        """Build the cards of the rows now in view (FRZ-15)."""
        tree = self._ui.boundaries
        bottom = tree.viewport().height()
        item = tree.itemAt(QPoint(0, 0))
        while item is not None:
            if tree.visualItemRect(item).top() > bottom:
                break
            if isinstance(item, BoundaryItem) and not item.hasWidget():
                item.widget()
            item = tree.itemBelow(item)

    def _itemChanged(self, item, column):
        bcid = item.type()
        if bcid and self._meshModelForEye(item, column):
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
        from foamflow.commands.session import session
        if oldType != bctype:  # boundary.type.set: one transaction, couple rule
            session().call('boundary.type.set', {'bcid': int(bcid), 'type': bctype.value})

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

            if not mayOpenEditor(self, ('copy', bcid), self._dialog):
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
                dialogClass = _dialogFor(bctype, bcid)  # D9 GAP-V03-58
                if dialogClass:
                    if not mayOpenEditor(self, ('type', str(bcid)), self._dialog):
                        return
                    self._dialog = dialogClass(self, str(bcid))
                    self._attachFieldBCOverrides(self._dialog, str(bcid))
                    if BoundaryDB.needsCoupledBoundary(bctype):
                        self._dialog.accepted.connect(self._onCouplingBoundaryEdited)
                    showModelessEditor(
                        self, self._dialog, f'boundary.{bctype.value}', ('type', str(bcid)))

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
            elif not _insertAboveButtons(dialog, widget):  # R2-fix C LWB-035/126
                return

            dialog._fieldBCOverrideWidget = widget
            dialog.accepted.connect(widget.save)
        except Exception:
            logger.debug('Could not attach Field BC override widget', exc_info=True)

    def _makeTypePicker(self):
        # A2-09 P3: one picker per page; open() re-reads the boundary each time
        if self._typePicker is not None:
            return self._typePicker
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
            from foamflow.commands.session import session
            # boundary.presets.apply: link the preset, save the case's custom-BC
            # file, reset the generator's cached custom-BC store.
            session().call('boundary.presets.apply', {'bcid': int(bcid), 'name': name})
        except Exception as e:  # FF-0854 (1): shown, not only logged
            logger.exception('Failed to apply custom preset "%s" to %s', name, bcid)
            QMessageBox.warning(self, self.tr('Custom Boundary Preset'),
                                getattr(e, 'message', None) or str(e))

    def _openManageCustomTypes(self):
        from .manage_custom_types_dialog import ManageCustomTypesDialog
        caseRoot = WorkflowAPIFacade.caseRoot()
        if not mayOpenEditor(self, ('customTypes',), self._dialog):
            return
        self._dialog = ManageCustomTypesDialog(self, caseRoot)
        showModelessEditor(self, self._dialog, 'boundary.customTypes', ('customTypes',))

    def _onSelectedBoundaryChanged(self, current):
        self._updateEditEnabled()
        self._updateCopyEnabled()

        if self._ui.boundaries.currentItem() is not None and app.meshModelLoaded():
            app.meshModel().setCurrentId(current.type())
        elif self._ui.boundaries.currentItem() is not None and current.type():
            # No display mesh (its load was cancelled or failed): nothing to highlight,
            # but the boundary's conditions stay editable. Say so, once a visit.
            self._tellNoMesh()

    def _selectPickedBoundary(self):
        if app.meshModel().currentId():
            # A2-09 P3: a picked id the tree does not list selects nothing
            self._ui.boundaries.setCurrentItem(self._boundaries.get(str(app.meshModel().currentId())))
        else:
            self._ui.boundaries.setCurrentItem(None)

    def _refresh(self, boundaries):
        for bcid in boundaries:
            self._boundaries[str(bcid)].reloadType()

    def _editCustomBC(self):
        if item := self._ui.boundaries.currentItem():
            bcid = str(item.type())
            if bcid:
                if not mayOpenEditor(self, ('custom', bcid), self._dialog):
                    return
                try:
                    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
                    caseRoot = WorkflowAPIFacade.caseRoot()
                    self._dialog = CustomBCDialog(self, bcid, caseRoot)
                    showModelessEditor(self, self._dialog, 'boundary.custom', ('custom', bcid))
                except Exception:
                    logger.exception('Failed to open Custom BC editor with case root; falling back to no case root')
                    self._dialog = CustomBCDialog(self, bcid, None)
                    showModelessEditor(self, self._dialog, 'boundary.custom', ('custom', bcid))

    def hideEvent(self, ev):
        self._noMeshTold = False
        return super().hideEvent(ev)

    def _meshModelForEye(self, item, column):
        """True when the boundary eye can act on the display mesh.

        With no mesh model loaded there is no actor to show or hide. The page's own
        load checks every boundary (BoundaryItem), which is silent; a user's uncheck
        is turned back on (so the eye never claims a hidden boundary) and told.
        """
        if app.meshModelLoaded():
            return True
        if item.checkState(column) != Qt.CheckState.Checked:
            blocked = self._ui.boundaries.blockSignals(True)
            try:
                item.setCheckState(column, Qt.CheckState.Checked)
            finally:
                self._ui.boundaries.blockSignals(blocked)
            self._noMeshTold = False
            self._tellNoMesh()
        return False

    def _tellNoMesh(self):
        if not getattr(self, '_noMeshTold', False):
            self._noMeshTold = True
            QMessageBox.information(self, self.tr('Boundary Conditions'),
                                    self.tr('No mesh loaded. Open or load a mesh first.'))


def _insertAboveButtons(dialog, widget) -> bool:
    """Place the Field Overrides widget in a code-built dialog's own layout.

    R2-fix C (LWB-035, LWB-126): Supersonic Inflow and Outflow build their
    QVBoxLayout in code (no `_ui.dialogContents`, no `bodyLayout`). The widget,
    already parented to the dialog, was drawn but never laid out and its save
    was never connected, so the override chosen there was discarded on OK.
    The widget goes above the button box (the layout's last item).
    """
    from PySide6.QtWidgets import QBoxLayout, QDialogButtonBox
    layout = dialog.layout()
    if not isinstance(layout, QBoxLayout):
        return False
    index = layout.count()
    from foamflow.view.widgets.layout_items import layoutEntries   # no itemAt() wrappers
    for i, (w, _sub) in enumerate(layoutEntries(layout)):
        if isinstance(w, QDialogButtonBox):
            index = i
            break
    layout.insertWidget(index, widget)
    return True


# FF-0325: after a copy the region cache is reloaded for every target, so the
# page's later reads (_changeBoundaryType's old type, the couple) see the copied
# condition, not the one before.
def _BoundaryConditionsPage_refresh(self, boundaries):
    from foamflow.services.region.region_service import RegionService
    for bcid in boundaries:
        RegionService.reloadBoundary(str(bcid))
        self._boundaries[str(bcid)].reloadType()


BoundaryConditionsPage._refresh = _BoundaryConditionsPage_refresh


# BND2 Q3 (owner, 2026-11-19): boundary.type.set refuses a change that drops the couple of a pair
# unless the partner's new type is given (partner_type), and refuses a type a FoamMesh constraint
# patch does not take. The page shows such a refusal with its reason (before, the CommandError was
# lost in the async slot), and for an orphaned partner asks for the partner's new type; on yes both
# halves change in the one boundary.type.set call (all or nothing).
# B2 (owner, 2026-11-19): the partner keeps the same new type only where OpenFOAM 13 accepts that
# type on the partner patch (the refusal's partner_choices: type_ops.partner_choices, which cites the
# v13 rules); otherwise the user picks from those types. No FoamFlow default (the wall fallback went).
def _partnerOfRefusal(err):
    """The partner bcid when ``err`` is boundary.type.set's partner_type refusal, else None."""
    return _partnerAndChoicesOfRefusal(err)[0]


def _partnerAndChoicesOfRefusal(err):
    """``(partner bcid, [types OpenFOAM 13 accepts on it])`` from the partner_type refusal, else (None, [])."""
    for e in getattr(err, 'errors', None) or []:
        if e.get('field') == 'partner_type' and e.get('code') == 'missing' and e.get('partner') is not None:
            return str(e['partner']), list(e.get('partner_choices') or [])
    return None, []


def _partnerTypeFor(partner: str, bctype: BoundaryType, choices=None):
    """The same type when OpenFOAM 13 accepts it on the partner patch, else None (the user picks)."""
    if choices is None:
        from foamflow.coredb import coredb
        from foamflow.commands.boundary import applies, type_ops
        choices = type_ops.partner_choices(applies.context(coredb.CoreDB(), partner))
    return bctype if bctype.value in choices else None


def _pickPartnerType(parent, title, label, choices):
    """The type the user picks for the orphaned partner from ``choices`` (values), or None."""
    from PySide6.QtWidgets import QInputDialog
    texts = [BoundaryDB.dbBoundaryTypeToText(BoundaryType(t)) for t in choices]
    text, ok = QInputDialog.getItem(parent, title, label, texts, 0, False)
    return BoundaryType(choices[texts.index(text)]) if ok and text in texts else None


async def _BoundaryConditionsPage_changeBoundaryTypeWithPartner(self, bcid, bctype: BoundaryType):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    oldType = BoundaryService.getBoundary(bcid).bctype
    if oldType == bctype:
        return
    params = {'bcid': int(bcid), 'type': bctype.value}
    title = self.tr('Boundary Type')
    partner = None
    try:
        session().call('boundary.type.set', params)  # one transaction, couple rule
    except CommandError as err:
        partner, choices = _partnerAndChoicesOfRefusal(err)
        if partner is None or not choices:
            await AsyncMessageBox().information(self, title, window_save.refusal_text(err))
            return
        pname = BoundaryDB.getBoundaryText(partner)
        ptype = _partnerTypeFor(partner, bctype, choices)
        if ptype is not None:
            question = self.tr('{0} is paired with {1}. Changing {0} to {2} alone would leave {1} without its '
                               'partner.\n\nChange {1} to {3} as well?').format(
                BoundaryDB.getBoundaryText(bcid), pname, BoundaryDB.dbBoundaryTypeToText(bctype),
                BoundaryDB.dbBoundaryTypeToText(ptype))
            if not await AsyncMessageBox().confirm(self, title, question):
                return
        else:
            label = self.tr('{0} is paired with {1}. Changing {0} to {2} leaves {1} without its partner, and '
                            'OpenFOAM 13 does not accept {2} there.\n\nNew type of {1}:').format(
                BoundaryDB.getBoundaryText(bcid), pname, BoundaryDB.dbBoundaryTypeToText(bctype))
            ptype = _pickPartnerType(self, title, label, choices)
            if ptype is None:
                return
        params['partner_type'] = ptype.value
        try:
            session().call('boundary.type.set', params)
        except CommandError as err2:
            await AsyncMessageBox().information(self, title, window_save.refusal_text(err2))
            return

    boundary = BoundaryService.getBoundary(bcid).boundary
    self._boundaries[bcid].reloadType()
    if partner is not None and partner in self._boundaries:
        self._boundaries[partner].reloadType()
    self._updateEditEnabled()

    if boundary.coupledBoundary != '0':
        self._boundaries[boundary.coupledBoundary].reloadType()
    elif BoundaryDB.needsCoupledBoundary(bctype):
        if parallel.getNP() > 1 and BoundaryDB.getGeometryType(bctype) in [
                GeometricalType.CYCLIC, GeometricalType.CYCLIC_AMI, GeometricalType.NON_CONFORMAL_CYCLIC]:
            message = self.tr('1. This boundary type requires a coupled boundary. It is configured in the next dialog.\n\n'
                              '2. The current decomposed mesh could potentially be incompatible with this boundary type change.'
                              ' It is recommended to work in serial mode (single processor) when making this change.')
        else:
            message = self.tr('This boundary type requires a coupled boundary.\nIt is configured in the next dialog.')

        await AsyncMessageBox().information(self, self.tr('Warning for ') + BoundaryDB.dbBoundaryTypeToText(bctype),
                                            message)

    self._edit()


_changeBoundaryType_oneHalf = BoundaryConditionsPage._changeBoundaryType
BoundaryConditionsPage._changeBoundaryType = BoundaryConditionsPage._BoundaryConditionsPage_changeBoundaryTypeWithPartner = qasync.asyncSlot()(_BoundaryConditionsPage_changeBoundaryTypeWithPartner)


# BND2 Q4 (owner, 2026-11-19): boundary.copy refuses a source that is one half of a thermal baffle
# pair (commands/boundary/copy.py tail); the Copy button says so before the dialog opens, with the
# operation's own reason, as it does for a coupled type.
async def _BoundaryConditionsPage_copyRefusingBafflePairs(self):
    from foamflow.commands.boundary import copy as copy_op
    from foamflow.commands.boundary import applies
    from foamflow.commands.errors import CommandError
    if item := self._ui.boundaries.currentItem():
        try:
            db = coredb.CoreDB()
            copy_op._pair_refusal(db, applies.context(db, str(item.type())), [])
        except CommandError as err:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(getattr(err, 'message', err)))
            return
    await _copy_anySource(self)


import inspect as _inspect  # noqa: E402 - module tail

_copy_anySource = _inspect.unwrap(BoundaryConditionsPage._copy)
# (no __wrapped__: inspect.unwrap of the slot must reach this coroutine, not the one it replaces)
BoundaryConditionsPage._copy = BoundaryConditionsPage._BoundaryConditionsPage_copyRefusingBafflePairs = qasync.asyncSlot()(_BoundaryConditionsPage_copyRefusingBafflePairs)


# ------------------------------------------------- HO3 wave 2 (plan part 3, G4/G5; module tail)
# 1. The reset arrow beside a boundary type filled from the FoamMesh file and since changed: the row's
#    card shows it while the type differs from the file's (the record of filled values,
#    base/boundary/handoff_values.py); a click restores the file's type through boundary.type.reset,
#    the operation the API calls too.
# 2. The dimensionality offer: a 2D or wedge mesh (the file's ``export``) offers its front/back or wedge
#    patches the type Empty or Wedge. A banner above the list; the person applies it (boundary.type.set
#    per patch); nothing is set by the import.
def _pageOfItem(item):
    tree = item.treeWidget()
    w = tree.parentWidget() if tree is not None else None
    while w is not None and not isinstance(w, BoundaryConditionsPage):
        w = w.parentWidget()
    return w


def _typeArrowState(record, rname, bcname, current: str):
    """(changed, file type value) of a boundary's type against the record."""
    from foamflow.base.boundary import handoff_values
    sid = handoff_values.boundary_type_entry(record, rname, bcname)
    if sid is None:
        return False, None
    fileType = record.file_value(sid, handoff_values.FIELD_BOUNDARY_TYPE)
    return current != fileType, fileType


def _BoundaryItem_showTypeArrow(self):
    if self._rowWidget is None:
        return
    page = _pageOfItem(self)
    record = getattr(page, '_handoffRecord', None) if page is not None else None
    if record is None:
        self._rowWidget.setTypeChanged(False)
        return
    changed, fileType = _typeArrowState(record, self._rname, self._bcname, self._bctype.value)
    self._rowWidget.setTypeChanged(changed, fileType)
    if changed and page is not None:
        self._rowWidget.setResetHandler(page._resetBoundaryType)


_BoundaryItem_widget_noArrow = BoundaryItem.widget
_BoundaryItem_reloadType_noArrow = BoundaryItem.reloadType


def _BoundaryItem_widget(self) -> BoundaryWidget:
    built = self._rowWidget is None
    widget = _BoundaryItem_widget_noArrow(self)
    if built:
        _BoundaryItem_showTypeArrow(self)
    return widget


def _BoundaryItem_reloadType(self):
    _BoundaryItem_reloadType_noArrow(self)
    _BoundaryItem_showTypeArrow(self)


_BoundaryItem_widget.__wrapped__ = _BoundaryItem_widget_noArrow
_BoundaryItem_reloadType.__wrapped__ = _BoundaryItem_reloadType_noArrow
BoundaryItem.widget = _BoundaryItem_widget
BoundaryItem.reloadType = _BoundaryItem_reloadType
BoundaryItem.showTypeArrow = _BoundaryItem_showTypeArrow


def _BoundaryConditionsPage_loadHandoffRecord(self):
    from foamflow.base.boundary import handoff_values
    self._handoffRecord = handoff_values.for_case()


_BoundaryConditionsPage_load_noRecord = BoundaryConditionsPage._load


def _BoundaryConditionsPage_load(self):
    _BoundaryConditionsPage_loadHandoffRecord(self)
    _BoundaryConditionsPage_load_noRecord(self)
    _BoundaryConditionsPage_showDimensionalityOffer(self)


_BoundaryConditionsPage_load.__wrapped__ = _BoundaryConditionsPage_load_noRecord
BoundaryConditionsPage._load = _BoundaryConditionsPage_load


async def _BoundaryConditionsPage_resetBoundaryType(self, bcid):
    """The reset arrow: the type the FoamMesh file gave, through boundary.type.reset."""
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    title = self.tr('Boundary Type')
    try:
        result = session().call('boundary.type.reset', {'bcid': int(bcid)})
    except CommandError as err:
        await AsyncMessageBox().information(self, title, window_save.refusal_text(err))
        return
    _BoundaryConditionsPage_loadHandoffRecord(self)
    for b in [str(bcid)] + [str(r) for r in (result or {}).get('reloaded') or []]:
        if b in self._boundaries:
            self._boundaries[b].reloadType()
    self._updateEditEnabled()
    _BoundaryConditionsPage_showDimensionalityOffer(self)
    if (result or {}).get('needs_couple'):
        await AsyncMessageBox().information(
            self, title, self.tr('This boundary type requires a coupled boundary.\nIt is configured in the next '
                                 'dialog.'))
        self._edit()


BoundaryConditionsPage._resetBoundaryType = BoundaryConditionsPage._BoundaryConditionsPage_resetBoundaryType = qasync.asyncSlot(int)(_BoundaryConditionsPage_resetBoundaryType)


def _BoundaryConditionsPage_dimensionalityBanner(self):
    banner = getattr(self, '_dimensionalityBanner', None)
    if banner is None:
        from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget
        banner = QWidget(self)
        banner.setObjectName('dimensionalityOffer')
        row = QHBoxLayout(banner)
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel(banner)
        label.setObjectName('dimensionalityOfferText')
        label.setWordWrap(True)
        button = QPushButton(banner)
        button.setObjectName('applyDimensionalityOffer')
        row.addWidget(label, 1)
        row.addWidget(button)
        button.clicked.connect(self._applyDimensionalityOffer)
        layout = self.layout()
        layout.insertWidget(min(2, layout.count()), banner)
        banner._label, banner._button = label, button
        banner.hide()
        self._dimensionalityBanner = banner
    return banner


def _BoundaryConditionsPage_showDimensionalityOffer(self):
    from foamflow.base.boundary import handoff_offers
    try:
        offer = handoff_offers.dimensionality_offer()
    except Exception:  # noqa: BLE001 - no offer when it cannot be worked out
        logger.warning('dimensionality offer not worked out', exc_info=True)
        offer = None
    self._dimensionalityOffer = offer
    if offer is None or not offer['pending']:
        if getattr(self, '_dimensionalityBanner', None) is not None:
            self._dimensionalityBanner.hide()
        return
    banner = _BoundaryConditionsPage_dimensionalityBanner(self)
    names = ', '.join(p['name'] for p in offer['patches'] if p['bcid'] in offer['pending'])
    banner._label.setText(self.tr('{0} Not set yet: {1}.').format(offer['text'], names))
    banner._button.setText(self.tr('Set them to {0}').format(
        BoundaryDB.dbBoundaryTypeToText(BoundaryType(offer['type']))))
    banner.show()


async def _BoundaryConditionsPage_applyDimensionalityOffer(self):
    """Apply the offer: each pending patch through boundary.type.set (the picker's path)."""
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    offer = getattr(self, '_dimensionalityOffer', None)
    if not offer:
        return
    for bcid in offer['pending']:
        try:
            result = session().call('boundary.type.set', {'bcid': int(bcid), 'type': offer['type']})
        except CommandError as err:
            await AsyncMessageBox().information(self, self.tr('Boundary Type'), window_save.refusal_text(err))
            break
        for b in [str(bcid)] + [str(r) for r in (result or {}).get('reloaded') or []]:
            if b in self._boundaries:
                self._boundaries[b].reloadType()
    _BoundaryConditionsPage_loadHandoffRecord(self)
    for item in self._boundaries.values():
        item.showTypeArrow()
    self._updateEditEnabled()
    _BoundaryConditionsPage_showDimensionalityOffer(self)


BoundaryConditionsPage._applyDimensionalityOffer = BoundaryConditionsPage._BoundaryConditionsPage_applyDimensionalityOffer = qasync.asyncSlot()(_BoundaryConditionsPage_applyDimensionalityOffer)


# ------------------------------------------------- HO3 wave 4 lane W4B (module tail)
# The 2D / wedge banner applies through mesh.handoff.dimensionality.apply: each pending patch through
# boundary.type.set (as before), and every patch of the offer recorded as filled from the file, so the
# reset arrow (boundary.type.reset) restores Empty / Wedge after the person changes it. One code path
# for the person and the API. Appended so no cited line moves (FF-H712).
async def _BoundaryConditionsPage_applyDimensionalityOffer_W4B(self):
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    if not getattr(self, '_dimensionalityOffer', None):
        return
    try:
        result = session().call('mesh.handoff.dimensionality.apply', {})
    except CommandError as err:
        await AsyncMessageBox().information(self, self.tr('Boundary Type'), window_save.refusal_text(err))
        result = None
    for b in [str(x) for x in (result or {}).get('applied', []) + (result or {}).get('reloaded', [])]:
        if b in self._boundaries:
            self._boundaries[b].reloadType()
    _BoundaryConditionsPage_loadHandoffRecord(self)
    for item in self._boundaries.values():
        item.showTypeArrow()
    self._updateEditEnabled()
    _BoundaryConditionsPage_showDimensionalityOffer(self)


_BoundaryConditionsPage_applyDimensionalityOffer_W4B.__wrapped__ = _BoundaryConditionsPage_applyDimensionalityOffer
BoundaryConditionsPage._applyDimensionalityOffer = BoundaryConditionsPage._BoundaryConditionsPage_applyDimensionalityOffer_W4B = qasync.asyncSlot()(_BoundaryConditionsPage_applyDimensionalityOffer_W4B)
