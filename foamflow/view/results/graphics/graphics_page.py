#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
from pathlib import Path
from uuid import uuid4
import qasync

from PySide6.QtWidgets import QListWidgetItem, QMessageBox

from foamflow.base.graphic.graphic import Graphic
from foamflow.base.scaffold.scaffolds_db import ScaffoldsDB
from foamflow.base.graphic.graphics_db import GraphicsDB
from foamflow.coredb.project import Project
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.openfoam.openfoam_reader import OpenFOAMReader
from foamflow.solver_status import SolverStatus
from foamflow.view.results.graphics.graphic_dialog import GraphicDialog
from foamflow.view.results.graphics.graphic_widget import GraphicWidget
from foamflow.view.widgets.content_page import ContentPage

from widgets.async_message_box import AsyncMessageBox

from .graphics_page_ui import Ui_GraphicsPage


class GraphicsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)

        self._ui = Ui_GraphicsPage()
        self._ui.setupUi(self)

        self._project = Project.instance()

        self._report = None
        self._dialog = None

        self._background_tasks = set()

        self._connectSignalsSlots()

        self._load()

    def _connectSignalsSlots(self):
        self._ui.add.clicked.connect(self._openAddGraphicDialog)

        self._ui.list.currentItemChanged.connect(self._itemSelected)
        self._ui.list.itemDoubleClicked.connect(self._edit)
        self._ui.edit.clicked.connect(self._edit)
        self._ui.delete_.clicked.connect(self._delete)

        self._project.solverStatusChanged.connect(self._solverStatusChanged)

    def _disconnectSignalsSlots(self):
        self._project.solverStatusChanged.disconnect(self._solverStatusChanged)

    def closeEvent(self, event):
        self._disconnectSignalsSlots()

        super().closeEvent(event)

    @qasync.asyncSlot()
    async def _solverStatusChanged(self, status, name, liveStatusChanged):
        if status in [SolverStatus.ENDED, SolverStatus.ERROR]:
            await self.refreshReader()

    def _checkDecomposedOnly(self):
        """R4-T7: a decomposed-only case would otherwise show an empty
        scene — give the user a clear path (reconstructPar)."""
        from foamflow.openfoam.file_system import FileSystem
        try:
            root = FileSystem.caseRoot()
        except Exception:
            return
        if root is None or not Path(root).is_dir():
            return
        root = Path(root)
        hasProcessor = any(root.glob('processor*'))
        reconstructedTimes = [d for d in root.iterdir() if d.is_dir()
                              and d.name not in ('0',)
                              and d.name.replace('.', '', 1).replace('-', '', 1)
                              .replace('e', '', 1).isdigit()]
        if hasProcessor and not reconstructedTimes:
            QMessageBox.information(
                self, self.tr('Decomposed Case'),
                self.tr('Only decomposed (processor*) results were found.\n'
                        'Open Parallel Environment and use Reconstruct Latest or '
                        'Reconstruct All before loading processor-only results.'))

    def _load(self):
        self._ui.list.clear()

        self._checkDecomposedOnly()

        task = asyncio.create_task(self.refreshReader())
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

        for s in GraphicsDB().getVisualReports().values():
            if isinstance(s, Graphic):
                self._addItem(GraphicWidget(s))

    async def refreshReader(self):
        async with OpenFOAMReader() as reader:
            await reader.refresh()

    @qasync.asyncSlot()
    async def _openAddGraphicDialog(self):
        if len(ScaffoldsDB().getScaffolds()) == 0:
            await AsyncMessageBox().warning(self, self.tr('Warning'),
                                            self.tr('There is no Surface.\nAt least one surface is required to configure a Graphics object.'))
            return

        times = WorkflowAPIFacade.instance().get_times()
        if len(times) == 0:
            await AsyncMessageBox().warning(self, self.tr('Warning'),
                                            self.tr('There is no calculation result.\nInitialize and start calculation for the result.'))
            return

        uuid = uuid4()
        name = GraphicsDB().getNewGraphicName()
        self._report = Graphic(uuid=uuid, name=name)
        self._report.time = times[-1]
        self._dialog = GraphicDialog(self, self._report, times)
        self._dialog.accepted.connect(self._addGraphic)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _addGraphic(self):
        await GraphicsDB().addVisualReport(self._report)

        self._addItem(GraphicWidget(self._report))

        self._report = None
        self._dialog = None

    def _addItem(self, widget: GraphicWidget):
        item = QListWidgetItem()
        item.setSizeHint(widget.size())
        self._ui.list.addItem(item)
        self._ui.list.setItemWidget(item, widget)

    def _itemSelected(self):
        self._ui.edit.setEnabled(True)
        self._ui.delete_.setEnabled(True)

    @qasync.asyncSlot()
    async def _edit(self):
        await self._currentWidget().edit()

    @qasync.asyncSlot()
    async def _delete(self):
        widget = self._currentWidget()
        confirm = await AsyncMessageBox().question(self, self.tr("Remove Visual Report item"),
                                                   self.tr('Remove "{}"?'.format(widget.name)))
        if confirm == QMessageBox.StandardButton.Yes:
            await widget.delete()
            self._ui.list.takeItem(self._ui.list.currentRow())
            if self._ui.list.count() < 1:
                self._ui.edit.setEnabled(False)
                self._ui.delete_.setEnabled(False)

    def _currentWidget(self) -> GraphicWidget:
        return self._ui.list.itemWidget(self._ui.list.currentItem())

