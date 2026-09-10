#!/usr/bin/env python
# -*- coding: utf-8 -*-

from uuid import uuid4
import qasync

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QListWidgetItem, QMessageBox

from foamflow.base.scaffold.boundary_scaffold import BoundaryScaffold
from foamflow.base.scaffold.disk_scaffold import DiskScaffold
from foamflow.base.scaffold.iso_surface import IsoSurface
from foamflow.base.scaffold.iso_clip import IsoClipScaffold
from foamflow.base.scaffold.line_scaffold import LineScaffold
from foamflow.base.scaffold.point_scaffold import PointScaffold
from foamflow.base.scaffold.parallelogram import Parallelogram
from foamflow.base.scaffold.plane_scaffold import PlaneScaffold
from foamflow.base.scaffold.rake_scaffold import RakeScaffold
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.base.scaffold.sphere_scaffold import SphereScaffold
from foamflow.base.graphic.graphics_db import GraphicsDB
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.view.results.scaffolds.boundary_scaffold_dialog import BoundaryScaffoldDialog
from foamflow.view.results.scaffolds.disk_scaffold_dialog import DiskScaffoldDialog
from foamflow.view.results.scaffolds.iso_clip_dialog import IsoClipDialog
from foamflow.view.results.scaffolds.iso_surface_dialog import IsoSurfaceDialog
from foamflow.view.results.scaffolds.point_scaffold_dialog import PointScaffoldDialog
from foamflow.view.results.scaffolds.line_scaffold_dialog import LineScaffoldDialog
from foamflow.view.results.scaffolds.parallelogram_dialog import ParallelogramDialog
from foamflow.view.results.scaffolds.plane_scaffold_dialog import PlaneScaffoldDialog
from foamflow.view.results.scaffolds.rake_scaffold_dialog import RakeScaffoldDialog
from foamflow.view.results.scaffolds.scaffold_widget import BoundaryScaffoldWidget, DiskScaffoldWidget, IsoSurfaceWidget, LineScaffoldWidget, ParallelogramWidget, PlaneScaffoldWidget, ScaffoldWidget, SphereScaffoldWidget, PointScaffoldWidget, IsoClipWidget, RakeScaffoldWidget
from foamflow.view.results.scaffolds.sphere_scaffold_dialog import SphereScaffoldDialog
from foamflow.view.widgets.content_page import ContentPage

from widgets.async_message_box import AsyncMessageBox

from .scaffolds_page_ui import Ui_ScaffoldsPage


class ScaffoldsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_ScaffoldsPage()
        self._ui.setupUi(self)

        self._menu = QMenu()

        self._addBoundaryScaffoldMenu: QAction   = self._menu.addAction(self.tr('&Boundary'))
        self._addDIskScaffoldMenu: QAction       = self._menu.addAction(self.tr('&Disk'))
        self._addIsoSurfaceMenu: QAction         = self._menu.addAction(self.tr('&Iso Surface'))
        self._addLineScaffoldMenu: QAction       = self._menu.addAction(self.tr('&Line'))
        self._addRakeScaffoldMenu: QAction       = self._menu.addAction(self.tr('&Rake'))
        self._addParallelogramMenu: QAction      = self._menu.addAction(self.tr('&Parallelogram'))
        self._addPlaneMenu: QAction              = self._menu.addAction(self.tr('&Plane'))
        self._addSphereScaffoldMenu: QAction     = self._menu.addAction(self.tr('&Sphere'))
        self._addPointScaffoldMenu: QAction      = self._menu.addAction(self.tr('Poin&t'))
        self._addIsoClipMenu: QAction            = self._menu.addAction(self.tr('Iso-&Clip'))

        self._ui.add.setMenu(self._menu)

        self._scaffold = None
        self._dialog = None

        self._connectSignalsSlots()

        self._load()

    def _connectSignalsSlots(self):
        self._addBoundaryScaffoldMenu.triggered.connect(self._openAddBoundaryScaffoldDialog)
        self._addDIskScaffoldMenu.triggered.connect(self._openDiskScaffoldDialog)
        self._addIsoSurfaceMenu.triggered.connect(self._openAddIsoSurfaceDialog)
        self._addLineScaffoldMenu.triggered.connect(self._openLineScaffoldDialog)
        self._addRakeScaffoldMenu.triggered.connect(self._openRakeScaffoldDialog)
        self._addParallelogramMenu.triggered.connect(self._openParallelogramDialog)
        self._addPlaneMenu.triggered.connect(self._openAddPlaneDialog)
        self._addSphereScaffoldMenu.triggered.connect(self._openSphereScaffoldDialog)
        self._addPointScaffoldMenu.triggered.connect(self._openPointScaffoldDialog)
        self._addIsoClipMenu.triggered.connect(self._openIsoClipDialog)

        self._ui.list.currentItemChanged.connect(self._itemSelected)
        self._ui.list.itemDoubleClicked.connect(self._edit)
        self._ui.edit.clicked.connect(self._edit)
        self._ui.delete_.clicked.connect(self._delete)

    def _load(self):
        self._ui.list.clear()

        for s in ScaffoldsDB().getScaffolds().values():
            if isinstance(s, BoundaryScaffold):
                self._addItem(BoundaryScaffoldWidget(s))
            elif isinstance(s, DiskScaffold):
                self._addItem(DiskScaffoldWidget(s))
            elif isinstance(s, IsoSurface):
                self._addItem(IsoSurfaceWidget(s))
            elif isinstance(s, RakeScaffold):
                self._addItem(RakeScaffoldWidget(s))
            elif isinstance(s, LineScaffold):
                self._addItem(LineScaffoldWidget(s))
            elif isinstance(s, Parallelogram):
                self._addItem(ParallelogramWidget(s))
            elif isinstance(s, PlaneScaffold):
                self._addItem(PlaneScaffoldWidget(s))
            elif isinstance(s, SphereScaffold):
                self._addItem(SphereScaffoldWidget(s))
            elif isinstance(s, PointScaffold):
                self._addItem(PointScaffoldWidget(s))
            elif isinstance(s, IsoClipScaffold):
                self._addItem(IsoClipWidget(s))

    def _openAddBoundaryScaffoldDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewBoundaryScaffoldName()
        self._scaffold = BoundaryScaffold(uuid=uuid, name=name, boundaries=[])
        self._dialog = BoundaryScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._addBoundaryScaffold)
        self._dialog.open()

    def _openDiskScaffoldDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewDiskName()
        self._scaffold = DiskScaffold(uuid=uuid, name=name)
        self._dialog = DiskScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._addDiskScaffold)
        self._dialog.open()

    def _openAddIsoSurfaceDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewIsoSurfaceName()
        self._scaffold = IsoSurface(uuid=uuid, name=name)
        self._dialog = IsoSurfaceDialog(self, self._scaffold, WorkflowAPIFacade.instance().get_times())
        self._dialog.accepted.connect(self._addIsoSurface)
        self._dialog.open()

    def _openLineScaffoldDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewLineName()
        self._scaffold = LineScaffold(uuid=uuid, name=name)
        self._dialog = LineScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._addLineScaffold)
        self._dialog.open()

    def _openRakeScaffoldDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewRakeName()
        self._scaffold = RakeScaffold(uuid=uuid, name=name)
        self._dialog = RakeScaffoldDialog(self, self._scaffold, isNew=True)
        self._dialog.accepted.connect(self._addRakeScaffold)
        self._dialog.open()

    def _openParallelogramDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewParallelogramName()
        self._scaffold = Parallelogram(uuid=uuid, name=name)
        self._dialog = ParallelogramDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._addParallelogram)
        self._dialog.open()

    def _openAddPlaneDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewPlaneName()
        self._scaffold = PlaneScaffold(uuid=uuid, name=name)
        self._dialog = PlaneScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._addPlaneScaffold)
        self._dialog.open()

    def _openPointScaffoldDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewPointName()
        self._scaffold = PointScaffold(uuid=uuid, name=name)
        self._dialog = PointScaffoldDialog(self, self._scaffold, isNew=True)
        self._dialog.accepted.connect(self._addPointScaffold)
        self._dialog.open()

    def _openIsoClipDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewIsoClipName()
        self._scaffold = IsoClipScaffold(uuid=uuid, name=name)
        self._dialog = IsoClipDialog(self, self._scaffold, isNew=True)
        self._dialog.accepted.connect(self._addIsoClip)
        self._dialog.open()

    def _openSphereScaffoldDialog(self):
        uuid = uuid4()
        name = ScaffoldsDB().getNewSphereName()
        self._scaffold = SphereScaffold(uuid=uuid, name=name)
        self._dialog = SphereScaffoldDialog(self, self._scaffold)
        self._dialog.accepted.connect(self._addSphereScaffold)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _addPointScaffold(self):
        await ScaffoldsDB().addScaffold(self._scaffold)
        self._addItem(PointScaffoldWidget(self._scaffold))
        self._scaffold = None
        self._dialog = None

    @qasync.asyncSlot()
    async def _addIsoClip(self):
        await ScaffoldsDB().addScaffold(self._scaffold)
        self._addItem(IsoClipWidget(self._scaffold))
        self._scaffold = None
        self._dialog = None

    @qasync.asyncSlot()
    async def _addBoundaryScaffold(self):
        await ScaffoldsDB().addScaffold(self._scaffold)

        self._addItem(BoundaryScaffoldWidget(self._scaffold))

        self._scaffold = None
        self._dialog = None

    @qasync.asyncSlot()
    async def _addDiskScaffold(self):
        await ScaffoldsDB().addScaffold(self._scaffold)

        self._addItem(DiskScaffoldWidget(self._scaffold))

        self._scaffold = None
        self._dialog = None

    @qasync.asyncSlot()
    async def _addIsoSurface(self):
        await ScaffoldsDB().addScaffold(self._scaffold)

        self._addItem(IsoSurfaceWidget(self._scaffold))

        self._scaffold = None
        self._dialog = None

    @qasync.asyncSlot()
    async def _addLineScaffold(self):
        await ScaffoldsDB().addScaffold(self._scaffold)

        self._addItem(LineScaffoldWidget(self._scaffold))

        self._scaffold = None
        self._dialog = None

    @qasync.asyncSlot()
    async def _addRakeScaffold(self):
        await ScaffoldsDB().addScaffold(self._scaffold)

        self._addItem(RakeScaffoldWidget(self._scaffold))

        self._scaffold = None
        self._dialog = None

    @qasync.asyncSlot()
    async def _addParallelogram(self):
        await ScaffoldsDB().addScaffold(self._scaffold)

        self._addItem(ParallelogramWidget(self._scaffold))

        self._scaffold = None
        self._dialog = None

    @qasync.asyncSlot()
    async def _addPlaneScaffold(self):
        await ScaffoldsDB().addScaffold(self._scaffold)

        self._addItem(PlaneScaffoldWidget(self._scaffold))

        self._scaffold = None
        self._dialog = None

    @qasync.asyncSlot()
    async def _addSphereScaffold(self):
        await ScaffoldsDB().addScaffold(self._scaffold)

        self._addItem(SphereScaffoldWidget(self._scaffold))

        self._scaffold = None
        self._dialog = None

    def _addItem(self, widget):
        item = QListWidgetItem()
        item.setSizeHint(widget.size())
        self._ui.list.addItem(item)
        self._ui.list.setItemWidget(item, widget)

    def _itemSelected(self):
        self._ui.edit.setEnabled(True)
        self._ui.delete_.setEnabled(True)

    def _edit(self):
        widget: ScaffoldWidget = self._currentWidget()
        widget.edit()

    @qasync.asyncSlot()
    async def _delete(self):
        widget: ScaffoldWidget = self._currentWidget()

        if GraphicsDB().isScaffoldUsed(widget.scaffold.uuid):
            await AsyncMessageBox().warning(self, self.tr('Warning'),
                                            self.tr('Scaffold cannot be deleted.\nIt is being used in Graphics report'))
            return

        confirm = await AsyncMessageBox().question(self, self.tr("Remove Scaffold item"),
                                                   self.tr('Remove "{}"?'.format(widget.name)))
        if confirm == QMessageBox.StandardButton.Yes:
            await widget.delete()
            self._ui.list.takeItem(self._ui.list.currentRow())
            if self._ui.list.count() < 1:
                self._ui.edit.setEnabled(False)
                self._ui.delete_.setEnabled(False)

    def _currentWidget(self):
        return self._ui.list.itemWidget(self._ui.list.currentItem())
