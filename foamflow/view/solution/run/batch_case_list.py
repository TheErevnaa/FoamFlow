#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import IntEnum, auto

import pandas as pd
import qasync
from PySide6.QtCore import QObject, Signal, QSize
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QHeaderView, QMenu, QMessageBox
from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel

from widgets.async_message_box import AsyncMessageBox, showWarning
from widgets.progress_dialog import ProgressDialog

from foamflow.case_manager import BatchCase
from foamflow.commands.run import batch as _batch
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.project import Project
from foamflow.solver_status import SolverStatus


class Column(IntEnum):
    LOADED_ICON = 0
    CASE_NAME = auto()
    CALCULATION = auto()
    RESULT = auto()

    PARAMETER_START = auto()


class StatusWidget(QWidget):
    def __init__(self):
        super().__init__()

        self._circle = QLabel()

        self._setup()

    def setStatus(self, status):
        if status == SolverStatus.ENDED:
            color = 'green'
        elif status == SolverStatus.ERROR:
            color = 'red'
        else:
            self.setVisible(False)
            return

        self.setVisible(True)
        self._circle.setStyleSheet(f'background-color: {color}; border: 1px solid LightGrey; border-radius: 8px;')

    def _setup(self):
        layout = QHBoxLayout()
        layout.addStretch()
        layout.addWidget(self._circle)
        layout.addStretch()
        layout.setContentsMargins(9, 1, 9, 1)
        self.setLayout(layout)
        self._circle.setMinimumSize(16, 16)
        self._circle.setMaximumSize(16, 16)


class CaseItem(QTreeWidgetItem):
    emptyIcon = QIcon()
    checkIcon = QIcon(':/icons/checkmark.svg')
    currentIcon = QIcon(':/icons/arrow-forward.svg')
    runningIcon = QIcon(':/icons/ellipsis-horizontal-circle.svg')
    doneIcon = QIcon(':/icons/checkmark-circle-outline.svg')
    errorIcon = QIcon(':/icons/alert-circle-outline.svg')

    def __init__(self, parent, name):
        super().__init__(parent)

        self._scheduled = False
        self._status = None
        self._loaded = False
        self._statusWidget = StatusWidget()

        self.setText(Column.CASE_NAME, name)
        parent.setItemWidget(self, Column.RESULT, self._statusWidget)

    def name(self):
        return self.text(Column.CASE_NAME)

    def isScheduled(self):
        return self._scheduled

    def status(self):
        return self._status

    def isLoaded(self):
        return self._loaded

    def setLoaded(self, loaded):
        self._loaded = loaded
        self.setIcon(Column.LOADED_ICON, self.currentIcon if loaded else self.emptyIcon)

    def scheduleCalculation(self):
        self._scheduled = True
        self.setIcon(Column.CALCULATION, self.checkIcon)

    def cancelSchedule(self):
        self._scheduled = False
        self.setIcon(Column.CALCULATION, self.emptyIcon)

    def setStatus(self, status):
        self._status = status
        self._statusWidget.setStatus(status)


class ContextMenu(QMenu):
    loadActionTriggered = Signal(CaseItem)
    scheduleActionTriggered = Signal(list)
    cancelScheduleActionTriggered = Signal(list)
    deleteActionTriggered = Signal(list)
    initializeActionTriggered = Signal(CaseItem)

    def __init__(self, parent):
        super().__init__(parent)

        self._targets = None

        self._loadAction = self.addAction(
            self.tr('Load'), lambda: self.loadActionTriggered.emit(self._targets[0]))
        self._scheduleAction = self.addAction(
            self.tr('Schedule Calculation'), lambda: self.scheduleActionTriggered.emit(self._targets))
        self._cancelScheduleAction = self.addAction(
            self.tr('Cancel Schedule'), lambda: self.cancelScheduleActionTriggered.emit(self._targets))
        self._initializeAction = self.addAction(
            self.tr('Initialize Case'), lambda: self.initializeActionTriggered.emit(self._targets[0]))
        self._deleteAction = self.addAction(
            self.tr('Delete'), lambda: self.deleteActionTriggered.emit(self._targets))

    def execute(self, pos, items):
        self._targets = items

        if len(items) == 1:
            self._loadAction.setVisible(True)
            self._initializeAction.setVisible(True)
        else:
            self._loadAction.setVisible(False)
            self._initializeAction.setVisible(False)

        self.exec(pos)


class BatchCaseList(QObject):
    designRecordChanged = Signal(object)   # AK FU2: the stored design record, or None

    def __init__(self, parent, tree: QTreeWidget):
        super().__init__()

        self._parent = parent
        self._list = tree
        self._header = self._list.headerItem()
        self._cases = {}
        self._items = {}
        self._parameters = None
        self._menu = ContextMenu(self._list)
        self._currentCase = None
        self._project = Project.instance()

        self._list.setColumnWidth(Column.LOADED_ICON, 20)
        self._list.header().setSectionResizeMode(Column.CASE_NAME, QHeaderView.ResizeMode.ResizeToContents)
        self._list.header().setSectionResizeMode(Column.CALCULATION, QHeaderView.ResizeMode.ResizeToContents)
        self._list.header().setSectionResizeMode(Column.RESULT, QHeaderView.ResizeMode.ResizeToContents)

        self._connectSignalsSlots()

    def close(self):
        self._disconnectSignalsSlots()

    def _connectSignalsSlots(self):
        self._list.customContextMenuRequested.connect(self._showContextMenu)
        self._menu.loadActionTriggered.connect(self._loadCase)
        self._menu.scheduleActionTriggered.connect(self._scheduleCalculation)
        self._menu.cancelScheduleActionTriggered.connect(self._cancelSchedule)
        self._menu.initializeActionTriggered.connect(self._initialize)
        self._menu.deleteActionTriggered.connect(self._delete)

        WorkflowAPIFacade.instance().batch_cleared.connect(self._clearStatuses)

    def _disconnectSignalsSlots(self):
        print('Disconnecting signals in BatchCaseList')
        WorkflowAPIFacade.instance().batch_cleared.disconnect(self._clearStatuses)

    def parameters(self):
        return self._parameters

    def clear(self):
        self._list.clear()
        self._list.setColumnCount(3)
        self._parameters = None
        self._cases = {}
        self._items = {}

    def importFromDataFrame(self, df, loading=False):
        if df is None:
            return

        if not loading:
            # AJ BA P0-02: plan the whole import first; unchanged cases keep their results
            self.applyImportPlanLocal(self.planImport(df, False))
            return

        if self._parameters is None or self._parameters.empty:
            self._parameters = df.columns

            i = Column.PARAMETER_START
            for p in self._parameters:
                self._header.setText(i, p)
                self._list.header().setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
                i += 1

        # S4-6: the stored statuses as a load shows them (RUNNING read as ENDED), stored
        # back; folders of names not in the table removed (rules of commands/run/batch.py)
        cases = df.to_dict(orient='index')
        statuses = _batch.loaded_statuses(self._project, cases.keys())
        for name, case in cases.items():
            self._setCase(name, case, statuses[name])

        self._listChanged(not loading)

        _batch.store_statuses(self._project, {name: item.status() for name, item in self._items.items()})

        showWarning(self._list, self.tr('Batch Cases'),
                    _batch.failure_text(_batch.remove_invalid_folders(WorkflowAPIFacade.instance(), self._cases.keys())))

    def exportAsDataFrame(self):
        return pd.DataFrame.from_dict(self._cases, orient='index')

    def load(self):
        self.importFromDataFrame(_batch.stored_table(self._project), True)
        self._loadDesignRecord()

    def batchSchedule(self):
        return [(name, self._cases[name]) for name, item in self._items.items() if item.isScheduled()]

    def setCurrentCase(self, name):
        if self._currentCase in self._items:
            self._items[self._currentCase].setLoaded(False)

        self._currentCase = name

        if self._currentCase in self._items:
            self._items[self._currentCase].setLoaded(True)

    def updateStatus(self, status, name):
        if name in self._items:
            self._items[name].setStatus(status)

    def _adjustSize(self):
        if self._cases:
            rowHeight = self._list.rowHeight(self._list.model().index(0, 0, self._list.rootIndex()))
            # UI2 PKG-03: about 8 rows show; more rows scroll inside the tree
            height = rowHeight * min(len(self._items) + 1, 8) + 10

            iconSize = rowHeight - 6
            self._list.setIconSize(QSize(iconSize, iconSize))
        else:
            height = 100

        # the panel is a fixed 420 px: the tree no longer sets its own width, a
        # wide parameter table scrolls sideways inside the tree
        self._list.setMinimumWidth(0)
        self._list.setMaximumWidth(16777215)
        self._list.setMinimumHeight(height)
        self._list.setMaximumHeight(height)

    def _setCase(self, name, case, status):
        if name not in self._items:
            self._items[name] = CaseItem(self._list, name)

        self._cases[name] = case

        i = Column.PARAMETER_START
        for p in self._parameters:
            self._items[name].setText(i, case[p])
            i += 1

        self._items[name].setStatus(status)

    def _showContextMenu(self, pos):
        items = self._list.selectedItems()

        if not items:
            return

        self._menu.execute(self._list.mapToGlobal(pos), items)

    @qasync.asyncSlot()
    async def _loadCase(self, item):
        progressDialog = ProgressDialog(self._parent, self.tr('Case Loading'))
        progressDialog.setLabelText(self.tr('Loading Batch Case...'))
        WorkflowAPIFacade.instance().progress.connect(progressDialog.setLabelText)
        progressDialog.open()
        try:
            # S4-6: run.batch.case.load (rules.load_case: the case, the reader, the mesh graphics)
            await _batch.load_case(WorkflowAPIFacade.instance(), BatchCase(item.name(), self._cases[item.name()]))
        finally:
            WorkflowAPIFacade.instance().progress.disconnect(progressDialog.setLabelText)
            progressDialog.close()

    def _scheduleCalculation(self, items):
        for i in items:
            i.scheduleCalculation()

    def _cancelSchedule(self, items):
        for i in items:
            i.cancelSchedule()

    @qasync.asyncSlot()
    async def _initialize(self, item):
        progressDialog = ProgressDialog(self._parent, self.tr('Case Initializing'))
        progressDialog.setLabelText(self.tr('Initializing Batch Case...'))
        WorkflowAPIFacade.instance().progress.connect(progressDialog.setLabelText)
        progressDialog.open()

        # S4-6: run.batch.case.initialize (rules.load_case with initialize)
        await _batch.load_case(WorkflowAPIFacade.instance(), BatchCase(item.name(), self._cases[item.name()]),
                               initialize=True)

        WorkflowAPIFacade.instance().progress.disconnect(progressDialog.setLabelText)
        progressDialog.close()

    @qasync.asyncSlot()
    async def _delete(self, items):
        confirm = await AsyncMessageBox().question(
            self._parent, self.tr('Delete Case'), self.tr('Are you sure you want to delete the selected cases?'))
        if confirm != QMessageBox.StandardButton.Yes:
            return

        # S4-6: run.batch.cases.delete (rules.delete_cases: the live case first when the
        # loaded case is deleted, then each case's status and folder; the table below)
        failures = await _batch.delete_cases(self._project, WorkflowAPIFacade.instance(), self._cases,
                                             [i.name() for i in items], self._currentCase)
        for i in items:
            self._list.takeTopLevelItem(self._list.indexOfTopLevelItem(i))
            del self._items[i.name()]
        showWarning(self._list, self.tr('Delete'), _batch.failure_text(failures))  # FA-A64-7

        self._listChanged()

    def _clearStatuses(self):
        for name, item in self._items.items():
            item.setStatus(SolverStatus.NONE)

    def _listChanged(self, save=True):
        self._adjustSize()
        if save:
            # Q-KRW-2 (owner 2026-11-20): the table save of the old Delete (_deleteLocal) is
            # _saveTableLocal (module tail); with no project open it is refused, nothing written
            self._saveTableLocal()

    def planImport(self, df, replace):
        """AJ BA: validate a whole import against the current list; changes nothing."""
        parameters = None if self._parameters is None else list(self._parameters)
        return _batch.build_import_plan(parameters, self._cases, df, replace)

    def applyImportPlanLocal(self, plan):
        """AJ BA P0-02: commit a planned import. The table is saved first; if that fails
        nothing else changes. Unchanged cases keep status, schedule and results; only new,
        changed and dropped cases have their directories removed, after the save."""
        # S4-6: the store side is rules.apply_import_store (run.doe.import / run.batch.file.import):
        # the table, its design record (AK FU2), the kept statuses, then the case folders
        record, kept, failures = _batch.apply_import_store(
            self._project, WorkflowAPIFacade.instance(), plan, bool(self._cases),
            {name: item.status() for name, item in self._items.items()})
        self._designRecord = record
        keep = {name: (kept[name], self._items[name].isScheduled()) for name in kept if name in self._items}
        current = self._currentCase

        self.clear()
        self._parameters = pd.Index(plan.parameters)
        i = Column.PARAMETER_START
        for p in self._parameters:
            self._header.setText(i, p)
            self._list.header().setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
            i += 1

        for name, case in plan.cases.items():
            status, scheduled = keep.get(name, (None, False))
            self._setCase(name, case, status)
            if scheduled:
                self._items[name].scheduleCalculation()

        self._currentCase = None
        self.setCurrentCase(current)

        showWarning(self._list, self.tr('Batch Cases'), _batch.failure_text(failures))  # FA-A64-7

        self._adjustSize()
        self.designRecordChanged.emit(self.designRecord())   # AK FU2: after the list is rebuilt

    # ---- AK FU2: the design record stored with the batch table ----------------

    def designRecord(self):
        """How the current table was generated (method, seed, samples), or None."""
        return getattr(self, '_designRecord', None)

    def _readDesignRecord(self):
        return _batch.design_record(self._project)

    def _loadDesignRecord(self):
        self._designRecord = self._readDesignRecord() if self._cases else None
        self.designRecordChanged.emit(self._designRecord)

    def _storeDesignRecord(self, record, emit=True):
        self._designRecord = record = _batch.store_record(self._project, record)
        if emit:
            self.designRecordChanged.emit(record)

    @staticmethod
    def _editedRecord(record):
        from .batch_design_record import edited
        return edited(record)

    @staticmethod
    def _recordAfterImport(oldRecord, plan, hadCases):
        from .batch_design_record import recordAfterImport
        return recordAfterImport(oldRecord, plan, getattr(plan, 'design', None), hadCases)


# ---- VF3: the case menu goes through the run.batch.* operations -----------------------------------
# Load -> run.batch.case.load, Initialize Case -> run.batch.case.initialize, Delete (after the
# window's question, which is the operation's confirm) -> run.batch.cases.delete; the operation
# writes the table and its design record, the list follows its result. The old slots are kept
# as BatchCaseList._loadCaseLocal / _initializeLocal / _deleteLocal (used only when no project
# is open).
def _vf3AsyncCall(fn):
    """Run the coroutine ``fn`` as a task when called (as qasync.asyncSlot does), without a Qt Slot
    declaration: a Slot-decorated function rebound onto the class after its creation fails to
    connect (PySide MetaFunction has no im_func). ``__wrapped__`` is ``fn``."""
    import functools
    import sys
    from foamflow.core_utils import tasks

    def _done(task):
        try:
            task.result()
        except Exception:  # noqa: BLE001 - as qasync.asyncSlot: to the excepthook
            sys.excepthook(*sys.exc_info())

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        task = tasks.spawn(fn(*args, **kwargs), report=False)   # GH-S8: held until done; _done reports
        task.add_done_callback(_done)
        return task
    return wrapper


def _projectOpen():
    from foamflow.coredb import coredb
    return coredb.loaded()


import logging  # noqa: E402

logger = logging.getLogger(__name__)


def _failureText(exc) -> str:
    """FF-0359 / FF-0360: what the box says for a failed load or initialize (the
    command's message; a refusal of batch.load_case names the case)."""
    return getattr(exc, 'message', None) or str(exc) or type(exc).__name__


async def _loadWithProgress(self, title, label, failedTitle, call):
    """The progress dialog around ``call()`` (a coroutine function): it always
    closes (FF-0359), and a failure is shown to the user (FF-0360)."""
    progressDialog = ProgressDialog(self._parent, title)
    progressDialog.setLabelText(label)
    WorkflowAPIFacade.instance().progress.connect(progressDialog.setLabelText)
    progressDialog.open()
    failure = None
    try:
        await call()
    except Exception as e:  # noqa: BLE001 - shown in a box, as the user's answer
        logger.warning('%s failed', failedTitle, exc_info=True)
        failure = _failureText(e)
    finally:
        WorkflowAPIFacade.instance().progress.disconnect(progressDialog.setLabelText)
        progressDialog.close()
    if failure is not None:
        await AsyncMessageBox().information(self._parent, failedTitle, failure)
    return failure is None


@_vf3AsyncCall
async def _BatchCaseList_loadCase_routed(self, item):
    if not _projectOpen():
        return await self._loadCaseLocal.__wrapped__(self, item)
    from foamflow.commands import session
    await _loadWithProgress(self, self.tr('Case Loading'), self.tr('Loading Batch Case...'), self.tr('Load Case'),
                            lambda: session().call_async('run.batch.case.load', {'name': item.name()}))


@_vf3AsyncCall
async def _BatchCaseList_initialize_routed(self, item):
    if not _projectOpen():
        return await self._initializeLocal.__wrapped__(self, item)
    from foamflow.commands import session
    # the menu entry is the user's word: the operation's confirm
    await _loadWithProgress(
        self, self.tr('Case Initializing'), self.tr('Initializing Batch Case...'), self.tr('Initialize Case'),
        lambda: session().call_async('run.batch.case.initialize', {'name': item.name(), 'confirm': True}))


@_vf3AsyncCall
async def _BatchCaseList_delete_routed(self, items):
    if not _projectOpen():   # Q-KRW-2: refused; nothing deleted or written (_deleteLocal is kept, not run)
        return _refuseNoProject('run.batch.cases.delete')
    confirm = await AsyncMessageBox().question(
        self._parent, self.tr('Delete Case'), self.tr('Are you sure you want to delete the selected cases?'))
    if confirm != QMessageBox.StandardButton.Yes:
        return

    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        result = await session().call_async('run.batch.cases.delete',
                                            {'names': [i.name() for i in items], 'confirm': True})
    except CommandError as e:   # FF-0839: refused, nothing deleted (one transaction): say why
        await AsyncMessageBox().warning(self._parent, self.tr('Delete Case'), e.message)
        return
    for i in items:
        self._list.takeTopLevelItem(self._list.indexOfTopLevelItem(i))
        del self._items[i.name()]
        self._cases.pop(i.name(), None)
    showWarning(self._list, self.tr('Delete'), result['warning'])  # FA-A64-7, FF-0870

    # the table and its design record were written by the operation: the list follows
    self._listChanged(False)
    self._designRecord = result['list']['design']
    self.designRecordChanged.emit(self._designRecord)


# FF-0359 / FF-0360: with no project open the same progress dialog and message box run around
# rules.load_case (the class's slots above keep their place: lines cited by the register).
async def _BatchCaseList_loadCaseLocal(self, item):
    await _loadWithProgress(
        self, self.tr('Case Loading'), self.tr('Loading Batch Case...'), self.tr('Load Case'),
        lambda: _batch.load_case(WorkflowAPIFacade.instance(), BatchCase(item.name(), self._cases[item.name()])))


async def _BatchCaseList_initializeLocal(self, item):
    await _loadWithProgress(
        self, self.tr('Case Initializing'), self.tr('Initializing Batch Case...'), self.tr('Initialize Case'),
        lambda: _batch.load_case(WorkflowAPIFacade.instance(), BatchCase(item.name(), self._cases[item.name()]),
                                 initialize=True))


_BatchCaseList_loadCase_unguarded = BatchCaseList._loadCase
_BatchCaseList_initialize_unguarded = BatchCaseList._initialize
BatchCaseList._loadCaseLocal = _vf3AsyncCall(_BatchCaseList_loadCaseLocal)
BatchCaseList._loadCase = _BatchCaseList_loadCase_routed
BatchCaseList._initializeLocal = _vf3AsyncCall(_BatchCaseList_initializeLocal)
BatchCaseList._initialize = _BatchCaseList_initialize_routed
BatchCaseList._deleteLocal = BatchCaseList._delete
BatchCaseList._delete = _BatchCaseList_delete_routed


# ---- VF3: the list's load and the import go through the run.batch.* operations --------------------
# Opening the list (load -> importFromDataFrame(stored table, loading=True)) runs run.batch.list.open:
# the stored statuses stored back and the folders of names not in the table removed; the list shows
# the statuses the operation stored. A stored table with no case calls nothing (the operation refuses
# it: an empty list would remove every case folder, D-P13-7). An import (batch_import_plan's
# importBatchCases, routed there) is applied by run.batch.file.import / run.doe.import; the list then
# shows the plan with the statuses the operation kept (_showImported). The old body is kept as
# importFromDataFrameLocal (no project open, or an import of a frame, loading=False).
def _statusOf(name):
    return SolverStatus[name] if name else None


def _BatchCaseList_setParameters(self, columns):
    if self._parameters is None or self._parameters.empty:
        self._parameters = columns

        i = Column.PARAMETER_START
        for p in self._parameters:
            self._header.setText(i, p)
            self._list.header().setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
            i += 1


def _BatchCaseList_importFromDataFrame_routed(self, df, loading=False):
    if df is None or not loading or not _projectOpen():
        return self.importFromDataFrameLocal(df, loading)

    _BatchCaseList_setParameters(self, df.columns)
    cases = df.to_dict(orient='index')
    if not cases:
        self._listChanged(False)
        return

    from foamflow.commands import session
    result = session().call('run.batch.list.open', {'confirm': True})
    statuses = {c['name']: _statusOf(c['status']) for c in result['list']['cases']}
    for name, case in cases.items():
        self._setCase(name, case, statuses.get(str(name)))

    self._listChanged(False)

    showWarning(self._list, self.tr('Batch Cases'), result['warning'])  # FA-A64-7, FF-0870


def _BatchCaseList_showImported(self, plan, result):
    """The list side of an import the operation applied: the plan's table with the statuses the
    operation kept, the schedule of kept cases, the failures, the design record (as applyImportPlan)."""
    stored = {c['name']: _statusOf(c['status']) for c in result['list']['cases']}
    keep = {name: (stored.get(str(name)), self._items[name].isScheduled())
            for name in plan.cases if name in self._items and name not in plan.changed and name not in plan.added}
    self._designRecord = result['list']['design']
    current = self._currentCase

    self.clear()
    self._parameters = pd.Index(plan.parameters)
    i = Column.PARAMETER_START
    for p in self._parameters:
        self._header.setText(i, p)
        self._list.header().setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        i += 1

    for name, case in plan.cases.items():
        status, scheduled = keep.get(name, (None, False))
        self._setCase(name, case, status)
        if scheduled:
            self._items[name].scheduleCalculation()

    self._currentCase = None
    self.setCurrentCase(current)

    showWarning(self._list, self.tr('Batch Cases'), result['warning'])  # FA-A64-7, FF-0870

    self._adjustSize()
    self.designRecordChanged.emit(self.designRecord())


BatchCaseList.importFromDataFrameLocal = BatchCaseList.importFromDataFrame
_BatchCaseList_importFromDataFrame_routed.__wrapped__ = BatchCaseList.importFromDataFrame
BatchCaseList.importFromDataFrame = _BatchCaseList_importFromDataFrame_routed
BatchCaseList.showImported = _BatchCaseList_showImported
# R-SOL (one code path, 2026-11-18): the old import's store side is applyImportPlanLocal, reached only
# from importFromDataFrameLocal and importBatchCasesLocal; Import and Generate Samples go through
# run.batch.file.import / run.doe.import (batch_import_plan._importBatchCases_routed).
BatchCaseList.applyImportPlan = BatchCaseList.applyImportPlanLocal


# ---- Q-KRW-2 (owner 2026-11-20, FF-0462): no project open, no batch write ------------------------
# Batch cases are saved in the project. With no project open, Delete is refused with the reason and
# what makes it accepted (the window's refusal notice, commands.shell.host.refused); nothing is
# deleted or written. The old Delete is kept as _deleteLocal (not removed, not reached from the menu),
# and the table save it ends with is _saveTableLocal, refused the same way when no project is open.
NO_PROJECT_REASON = 'open or create a project first; batch cases are saved in the project'


def _refuseNoProject(op):
    from foamflow.commands.shell import host
    error = {'code': 'no_case', 'message': NO_PROJECT_REASON, 'details': {'reason': 'no_project'}}
    if not host.refused(op, error, logger):
        logger.warning('%s refused: %s', op, NO_PROJECT_REASON)
    return None


def _BatchCaseList_saveTableLocal(self):
    """The table save of a list change that no operation made (the old Delete, _deleteLocal): rules.save_table
    (AK FU2: a hand edit marks the record; an empty list has none). No project open: refused, nothing written."""
    if not _projectOpen():
        return _refuseNoProject('run.batch.cases.delete')
    self._designRecord = _batch.save_table(self._project, self._cases)
    self.designRecordChanged.emit(self._designRecord)


BatchCaseList._saveTableLocal = _BatchCaseList_saveTableLocal
