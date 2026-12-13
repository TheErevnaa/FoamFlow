#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging

import qasync
from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QTreeWidgetItem
from vtkmodules.vtkCommonColor import vtkNamedColors

from widgets.async_message_box import AsyncMessageBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.app import app
from foamflow.core_utils import tasks
from foamflow.coredb import coredb
from foamflow.coredb.cell_zone_db import CellZoneDB
from foamflow.coredb.project import Project
from foamflow.mesh.mesh_model import pendingCellZoneInfo
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.content_page import ContentPage; from foamflow.view.widgets.tree_rows import expandAllRows
from foamflow.view.widgets.dialog_helper import mayOpenEditor, showModelessEditor
from .cell_zone_conditions_page_ui import Ui_CellZoneConditionsPage
from .cell_zone_condition_dialog import CellZoneConditionDialog
from .cell_zone_widget import CellZoneWidget, RegionWidget
from .copy_dialog import CopyDialog, CopyMode


logger = logging.getLogger(__name__)

#: a page with at most this many zones builds every row card at once (unchanged)
LAZY_ZONE_THRESHOLD = 40


class ListItem(QTreeWidgetItem):
    """A row of the zone list.  Its card (``CellZoneWidget`` / ``RegionWidget``) is
    built when the row is first in view (FRZ-15, S15-3); id and name are kept on
    the item, so sorting, selection and editing never need the card."""

    def __init__(self, parent, isRegion=False):
        super().__init__(parent)

        self._widget = None
        self._isRegion = isRegion
        self._czid = None
        self._name = ''

    def czid(self):
        return self._czid

    def isRegion(self):
        return self._isRegion

    def hasWidget(self):
        return self._widget is not None

    def widget(self):
        if self._widget is None:
            self._widget = self._makeWidget()
            tree = self.treeWidget()
            if tree is not None:
                tree.setItemWidget(self, 0, self._widget)
        return self._widget

    def update(self):
        if self._widget is not None:
            self._widget.load()

    def _setData(self, czid, name):
        self._czid = czid
        self._name = name
        self.setFirstColumnSpanned(True)

    def _makeWidget(self):
        raise NotImplementedError


class RegionItem(ListItem):
    def __init__(self, parent):
        super().__init__(parent, True)

    def __lt__(self, other):
        return (self._name or '').lower() < (other._name or '').lower()

    def rname(self):
        return self._name

    def setRegion(self, czid, rname):
        self._setData(czid, rname)

    def _makeWidget(self):
        return RegionWidget(self._czid, self._name)


class CellZoneItem(ListItem):
    def __init__(self, parent):
        super().__init__(parent)

    def __lt__(self, other):
        return (self._name or '').lower() < (other._name or '').lower()

    def rname(self):
        return self.parent().rname()

    def czname(self):
        return self._name

    def setCellZone(self, czid, czname):
        self._setData(czid, czname)

    def _makeWidget(self):
        return CellZoneWidget(self._czid, self._name)


class _ViewportWatcher(QObject):
    """Calls ``callback`` when the zone list's viewport is shown or resized."""

    def __init__(self, viewport, callback):
        super().__init__(viewport)
        self._callback = callback
        viewport.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._callback()
        return False


class CellZoneConditionsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_CellZoneConditionsPage()
        self._ui.setupUi(self)

        self._items = {}
        self._actor = None
        self._zoneRequest = 0     # a zone surface still being built shows only if still selected
        self._noMeshTold = False

        self._ui.cellZones.setSortingEnabled(True)
        self._ui.cellZones.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self._viewportWatcher = _ViewportWatcher(self._ui.cellZones.viewport(), self._buildVisibleRows)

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
            self._zoneRequest += 1

            self._noMeshTold = False

        return super().hideEvent(ev)

    def closeEvent(self, event):
        self._disconnectSignalsSlots()

        super().closeEvent(event)

    def _connectSignalsSlots(self):
        self._ui.cellZones.itemDoubleClicked.connect(self._edit)
        self._ui.cellZones.verticalScrollBar().valueChanged.connect(self._buildVisibleRows)
        self._ui.cellZones.verticalScrollBar().rangeChanged.connect(self._buildVisibleRows)
        self._ui.cellZones.itemExpanded.connect(self._buildVisibleRows)
        self._ui.cellZones.currentItemChanged.connect(self._onSelectedCellZoneChanged)
        self._ui.copy.clicked.connect(self._copy)
        self._ui.edit.clicked.connect(self._edit)
        self._rotorDiskButton.clicked.connect(self._openRotorDisk)

        Project.instance().solverStatusChanged.connect(self._updateCopyEnabled)

    def _disconnectSignalsSlots(self):
        Project.instance().solverStatusChanged.disconnect(self._updateCopyEnabled)

    def _load(self):
        tree = self._ui.cellZones
        tree.setSortingEnabled(False)          # sorted once, after the build
        tree.setUpdatesEnabled(False)
        try:
            regions = coredb.CoreDB().getRegions()
            if len(regions) == 1 and not regions[0]:
                self._addRegion('')
            else:
                for rname in regions:
                    self._addRegion(rname)
        finally:
            tree.setSortingEnabled(True)
            tree.sortByColumn(0, Qt.SortOrder.AscendingOrder)
            tree.setUpdatesEnabled(True)

        expandAllRows(tree)   # the rows are built below, never from inside the layout
        items = list(self._items.values())
        if len(items) <= LAZY_ZONE_THRESHOLD:
            for item in items:
                item.widget()
        else:
            # rows not built yet keep a card's height, so the list does not jump on scroll
            height = items[0].widget().sizeHint().height()
            for item in items:
                if height > 0:
                    item.setSizeHint(0, QSize(0, height))
        self._buildVisibleRows()

    def _buildVisibleRows(self, *_):
        """Build the cards of the rows now in view (FRZ-15, S15-3)."""
        tree = self._ui.cellZones
        bottom = tree.viewport().height()
        item = tree.itemAt(QPoint(0, 0))
        while item is not None:
            if tree.visualItemRect(item).top() > bottom:
                break
            if isinstance(item, ListItem) and not item.hasWidget():
                item.widget()
            item = tree.itemBelow(item)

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
            # A2-05: one editor per zone; a second request brings it to the front.
            if not mayOpenEditor(self, ('zone', item.czid())):
                return
            self._dialog = CellZoneConditionDialog(self, item.czid(), item.rname())
            self._dialog.accepted.connect(item.update)
            showModelessEditor(self, self._dialog, 'cellZone.conditions', ('zone', item.czid()))

    def _onSelectedCellZoneChanged(self, item):
        view = app.renderingView
        if self._actor:
            view.removeActor(self._actor)

        self._actor = None
        self._zoneRequest += 1
        if not item.isRegion() and not app.cellZoneActorsLoaded():
            # No display mesh (its load was cancelled or failed): there is no actor to
            # highlight, but the zone's conditions stay editable. Say so, once a visit.
            self._tellNoMesh()
        elif not item.isRegion():
            # FRZ-01: a zone's surface is built on first request, off the GUI thread.
            pending = pendingCellZoneInfo(item.czid())
            if pending is not None:
                tasks.spawn(self._showZoneWhenBuilt(pending, self._zoneRequest), owner=self,
                            name='cell zone surface')
            else:
                self._showZoneActor(app.cellZoneActor(item.czid()))

        view.refresh()

        self._ui.edit.setEnabled(True)
        self._updateCopyEnabled()

    def _showZoneActor(self, actor):
        self._actor = actor
        self._actor.GetProperty().SetColor(vtkNamedColors().GetColor3d('White'))
        self._actor.GetProperty().SetEdgeColor(vtkNamedColors().GetColor3d('Red'))
        self._actor.GetProperty().EdgeVisibilityOn()
        self._actor.GetProperty().SetRepresentationToSurface()
        self._actor.GetProperty().SetLineWidth(2)
        app.renderingView.addActor(self._actor)

    async def _showZoneWhenBuilt(self, info, request):
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
        try:
            actor = await info.faceAsync()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning('cell zone surface not built', exc_info=True)
            return
        finally:
            QApplication.restoreOverrideCursor()
        view = app.renderingView
        if request != self._zoneRequest or view is None or actor is None:
            return      # another item was selected, or the page was left, meanwhile
        self._showZoneActor(actor)
        view.refresh()

    def _tellNoMesh(self):
        if not self._noMeshTold:
            self._noMeshTold = True
            QMessageBox.information(self, self.tr('Cell Zone Conditions'),
                                    self.tr('No mesh loaded. Open or load a mesh first.'))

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
            self._items[int(czid)].update()      # a card not built yet loads when it is


# ------------------------------------------------- HO3 wave 2 (plan part 3, G5; module tail)
# The zone picker shows what the FoamMesh file measured for a region and each cell zone (volume and
# bounding box) as the row's tooltip, while the mesh is the one FoamMesh measured. Display only.
def _zoneTooltipOf(item) -> str:
    tree = item.treeWidget()
    page = tree.parentWidget() if tree is not None else None
    while page is not None and not isinstance(page, CellZoneConditionsPage):
        page = page.parentWidget()
    tips = getattr(page, '_handoffTooltips', None) if page is not None else None
    if not tips:
        return ''
    if isinstance(item, RegionItem):
        return tips.get((item.rname(), None), '')
    if isinstance(item, CellZoneItem):
        return tips.get((item.rname(), item.czname()), '')
    return ''


_ListItem_widget_noTooltip = ListItem.widget


def _ListItem_widget(self):
    built = self._widget is None
    widget = _ListItem_widget_noTooltip(self)
    if built and widget is not None:
        text = _zoneTooltipOf(self)
        if text:
            widget.setToolTip(text)
            self.setToolTip(0, text)
    return widget


_ListItem_widget.__wrapped__ = _ListItem_widget_noTooltip
ListItem.widget = _ListItem_widget

_CellZoneConditionsPage_load_noTooltips = CellZoneConditionsPage._load


def _CellZoneConditionsPage_load(self):
    from foamflow.base.boundary import handoff_offers
    try:
        self._handoffTooltips = handoff_offers.picker_tooltips()
    except Exception:  # noqa: BLE001 - no tooltip when the file cannot be read
        self._handoffTooltips = {}
    _CellZoneConditionsPage_load_noTooltips(self)


_CellZoneConditionsPage_load.__wrapped__ = _CellZoneConditionsPage_load_noTooltips
CellZoneConditionsPage._load = _CellZoneConditionsPage_load


# ------------------------------------------------- HO3 wave 4 lane W4B (axis arrows; module tail)
# While the page shows, the 3D view draws one arrow per rotating part of the .foammesh set-up, through the
# part's centre along its axis (base/render/rotation_axes.py). Display only: nothing is filled or switched
# on; the arrow goes when the page hides. Appended so no cited line moves (FF-H712).
_CellZoneConditionsPage_showEvent_noW4B = CellZoneConditionsPage.showEvent
_CellZoneConditionsPage_hideEvent_noW4B = CellZoneConditionsPage.hideEvent


def _CellZoneConditionsPage_removeAxisArrows(self):
    actor = getattr(self, '_axisArrowsActor', None)
    self._axisArrowsActor = None
    view = app.renderingView
    if actor is not None and view is not None:
        view.removeActor(actor)
        view.refresh()


def _CellZoneConditionsPage_showEvent_W4B(self, ev):
    result = _CellZoneConditionsPage_showEvent_noW4B(self, ev)
    if not ev.spontaneous():
        try:
            from foamflow.base.render import rotation_axes
            _CellZoneConditionsPage_removeAxisArrows(self)
            view = app.renderingView
            actor = rotation_axes.axisActor() if view is not None else None
            if actor is not None:
                self._axisArrowsActor = actor
                view.addActor(actor)
                view.refresh()
        except Exception:  # noqa: BLE001 - display only: the page works without the arrows
            logger.warning('rotating-part axis arrows not drawn', exc_info=True)
    return result


def _CellZoneConditionsPage_hideEvent_W4B(self, ev):
    if not ev.spontaneous():
        try:
            _CellZoneConditionsPage_removeAxisArrows(self)
        except Exception:  # noqa: BLE001 - display only
            logger.warning('rotating-part axis arrows not removed', exc_info=True)
    return _CellZoneConditionsPage_hideEvent_noW4B(self, ev)


_CellZoneConditionsPage_showEvent_W4B.__wrapped__ = _CellZoneConditionsPage_showEvent_noW4B
_CellZoneConditionsPage_hideEvent_W4B.__wrapped__ = _CellZoneConditionsPage_hideEvent_noW4B
CellZoneConditionsPage.showEvent = _CellZoneConditionsPage_showEvent_W4B
CellZoneConditionsPage.hideEvent = _CellZoneConditionsPage_hideEvent_W4B


# ------------------------------------------------- GW.6 lane A (widget audit out_D1 pages_setup/04_cell_zone_conditions,
# owner decision 2026-12-07; module tail). The zone list is a small table, Zone | Material | Set: the row's card
# stays in the Zone column (its type line moves to the other columns), Material names the region's material and
# Set says what is active on the zone (zone type, sources, fixed values, fvModels; an em dash when nothing),
# read by the same reader cell_zones.condition.get answers with. Copy and Edit stay under the list; Rotor Disk
# moves out of that row into a "Case-wide models" block below it. Display only: nothing is written.
from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QHeaderView  # noqa: E402

_ZONE_COL, _MATERIAL_COL, _SET_COL = 0, 1, 2


def _anyEnabled(value) -> bool:
    if isinstance(value, dict):
        if value.get('enabled') is True:
            return True
        return any(_anyEnabled(v) for k, v in value.items() if k != 'enabled')
    if isinstance(value, (list, tuple)):
        return any(_anyEnabled(v) for v in value)
    return False


def _zoneSetText(item) -> str:
    from foamflow.commands.cell_zones import condition
    tr = lambda s: QApplication.translate('CellZoneConditionsPage', s)  # noqa: E731
    try:
        state = condition.read(coredb.CoreDB(), item.czid())
    except Exception:  # noqa: BLE001 - display only
        logger.debug('zone set column not read', exc_info=True)
        return ''
    parts = []
    zone_type = {'mrf': tr('MRF'), 'porous': tr('Porous'), 'actuatorDisk': tr('Actuator disk')}.get(
        state.get('zone_type') or 'none')
    if zone_type:
        parts.append(zone_type)
    if _anyEnabled(state.get('sources')):
        parts.append(tr('Sources'))
    if _anyEnabled(state.get('fixed_values')):
        parts.append(tr('Fixed values'))
    names = {'volume_blockage': tr('Volume blockage'), 'solid_blockage': tr('Solid blockage'),
             'solid_thermal_equilibrium': tr('Solid thermal equilibrium'), 'volume_source': tr('Volume source'),
             'mass_source': tr('Mass source'), 'acceleration': tr('Acceleration')}
    for key, model in (state.get('fv_models') or {}).items():
        if isinstance(model, dict) and model.get('enabled'):
            parts.append(names.get(key, key))
    return ', '.join(parts) or '\u2014'


def _zoneMaterialText(item) -> str:
    if not item.isRegion():
        return ''
    try:
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        return MaterialDB.getName(RegionDB.getMaterial(item.rname()))
    except Exception:  # noqa: BLE001 - display only
        return ''


def _fillZoneColumns(item):
    item.setText(_MATERIAL_COL, _zoneMaterialText(item))
    text = _zoneSetText(item)
    item.setText(_SET_COL, text)
    item.setToolTip(_SET_COL, text)
    card = item._widget
    if card is not None:
        card._ui.type.hide()       # its words are in the Material / Set columns


_ListItem_setData_noColumns = ListItem._setData


def _ListItem_setData_gw6(self, czid, name):
    _ListItem_setData_noColumns(self, czid, name)
    self.setFirstColumnSpanned(False)


ListItem._setData = _ListItem_setData_gw6

_ListItem_widget_noColumns = ListItem.widget


def _ListItem_widget_gw6(self):
    built = self._widget is None
    widget = _ListItem_widget_noColumns(self)
    if built and widget is not None:
        try:
            _fillZoneColumns(self)
        except Exception:  # noqa: BLE001 - display only
            logger.debug('zone columns not filled', exc_info=True)
    return widget


_ListItem_widget_gw6.__wrapped__ = _ListItem_widget_noColumns
ListItem.widget = _ListItem_widget_gw6

_ListItem_update_noColumns = ListItem.update


def _ListItem_update_gw6(self):
    _ListItem_update_noColumns(self)
    if self._widget is not None:
        try:
            _fillZoneColumns(self)
        except Exception:  # noqa: BLE001 - display only
            logger.debug('zone columns not refreshed', exc_info=True)


_ListItem_update_gw6.__wrapped__ = _ListItem_update_noColumns
ListItem.update = _ListItem_update_gw6

_CellZoneConditionsPage_init_noTable = CellZoneConditionsPage.__init__


def _CellZoneConditionsPage_init_gw6(self, parent):
    _CellZoneConditionsPage_init_noTable(self, parent)
    try:
        _regroupCellZones(self)
    except Exception:  # noqa: BLE001 - the page keeps its old layout rather than failing to open
        logger.warning('GW.6 Cell Zone Conditions regroup not applied', exc_info=True)


def _regroupCellZones(self):
    tree = self._ui.cellZones
    tree.setHeaderLabels([self.tr('Zone'), self.tr('Material'), self.tr('Set')])
    tree.header().setVisible(True)
    tree.header().setStretchLastSection(True)
    tree.header().setSectionResizeMode(_ZONE_COL, QHeaderView.ResizeMode.Interactive)
    tree.header().setSectionResizeMode(_MATERIAL_COL, QHeaderView.ResizeMode.Interactive)
    tree.setColumnWidth(_ZONE_COL, 150)
    tree.setColumnWidth(_MATERIAL_COL, 90)
    for item in self._items.values():
        item.setFirstColumnSpanned(False)

    # Rotor Disk: out of the Copy / Edit row into its own block under it
    self._ui.horizontalLayout_4.removeWidget(self._rotorDiskButton)
    block = QGroupBox(self.tr('Case-wide models'), self)
    block.setObjectName('caseWideModelsGroup')
    lay = QHBoxLayout(block)
    lay.addWidget(self._rotorDiskButton)
    lay.addStretch(1)
    layout = self._ui.verticalLayout
    layout.insertWidget(layout.indexOf(self._ui.widget_5) + 1, block)
    self._caseWideModelsGroup = block


_CellZoneConditionsPage_init_gw6.__wrapped__ = _CellZoneConditionsPage_init_noTable
CellZoneConditionsPage.__init__ = _CellZoneConditionsPage_init_gw6
