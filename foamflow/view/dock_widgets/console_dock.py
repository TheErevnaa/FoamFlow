#!/usr/bin/env python
# -*- coding: utf-8 -*-

from typing import Optional
import asyncio
import qasync
from pathlib import Path

from PySide6.QtWidgets import QVBoxLayout, QWidget, QPlainTextEdit, QCheckBox
from PySide6.QtCore import Qt, QMargins, QEvent, QCoreApplication
from PySide6.QtGui import QFontDatabase
from PySide6QtAds import CDockWidget

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.project import Project, SolverStatus


class ConsoleView(QWidget):
    def __init__(self):
        super().__init__()

        self.stopReading = False
        self.readTask: Optional[asyncio.Task] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(QMargins(0, 0, 0, 0))

        self._textView = QPlainTextEdit()
        self._textView.setReadOnly(True)
        # small case may print 2,000 lines per second
        self._textView.setMaximumBlockCount(100000)
        self._textView.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self._textView.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._textView.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._textView.verticalScrollBar().setTracking(True)
        charFormat = self._textView.currentCharFormat()
        fixedFont = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        charFormat.setFont(fixedFont)
        self._textView.setCurrentCharFormat(charFormat)

        layout.addWidget(self._textView)

        self._lineWrap = QCheckBox()
        self._lineWrap.setObjectName('lineWrap')
        self._lineWrap.setChecked(False)
        self._lineWrap.stateChanged.connect(self._lineWrapStateChanged)

        layout.addWidget(self._lineWrap)

        self._project = Project.instance()

        self._connectSignalsSlots()

        self.translate()

    def _connectSignalsSlots(self):
        self._project.projectClosed.connect(self._projectClosed)
        self._project.solverStatusChanged.connect(self._solverStatusChanged)
        WorkflowAPIFacade.instance().case_loaded.connect(self._caseLoaded)
        WorkflowAPIFacade.instance().case_cleared.connect(self._clear)
        WorkflowAPIFacade.instance().result_cleared.connect(self._clear)

    def _disconnectSignalsSlots(self):
        self._project.projectClosed.disconnect(self._projectClosed)
        self._project.solverStatusChanged.disconnect(self._solverStatusChanged)
        WorkflowAPIFacade.instance().case_loaded.disconnect(self._caseLoaded)
        WorkflowAPIFacade.instance().case_cleared.disconnect(self._clear)
        WorkflowAPIFacade.instance().result_cleared.disconnect(self._clear)

    def startCollecting(self):
        if self.readTask is None:
            self.stopReading = False
            self.readTask = asyncio.create_task(self.readLogForever())

    def stopCollecting(self):
        self.stopReading = True

    def translate(self):
        self._lineWrap.setText(self.tr('Line-Wrap'))

    def _lineWrapStateChanged(self):
        if self._lineWrap.isChecked():
            self._textView.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        else:
            self._textView.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

    async def readLogForever(self):
        root = WorkflowAPIFacade.caseRoot()
        stdoutPath = Path(root) / 'stdout.log'
        stderrPath = Path(root) / 'stderr.log'

        stdout = None
        stderr = None

        try:
            waitCount = 0
            while not (stdoutPath.exists() and stderrPath.exists()):
                if self.stopReading and waitCount > 2:
                    return
                await asyncio.sleep(0.2)
                waitCount += 1

            stdout = stdoutPath.open('r', encoding='utf-8', errors='ignore')
            stderr = stderrPath.open('r', encoding='utf-8', errors='ignore')

            idleCount = 0
            while True:
                hasOutput = False
                while lines := stdout.readlines():
                    self._textView.appendPlainText(''.join(lines).rstrip())
                    hasOutput = True
                while lines := stderr.readlines():
                    self._textView.appendPlainText(''.join(lines).rstrip())
                    hasOutput = True
                if hasOutput:
                    await asyncio.sleep(0.1)
                    idleCount = 0
                    continue
                else:
                    await asyncio.sleep(0.5)
                    idleCount += 1
                    # Last message from the solver can be flushed late
                    if idleCount > 2 and self.stopReading:
                        break

        except asyncio.CancelledError:
            print('cancel console reading')
        finally:
            if stdout:
                stdout.close()
            if stderr:
                stderr.close()
            self.readTask = None

    def append(self, text):
        self._textView.appendPlainText(text)

    @qasync.asyncSlot()
    async def _caseLoaded(self):
        if self.readTask is not None:
            self.readTask.cancel()
        self._textView.clear()

        if WorkflowAPIFacade.instance().is_solver_running():
            self.startCollecting()
        elif WorkflowAPIFacade.instance().is_solver_ended():
            await self._readAllLog()

    @qasync.asyncSlot()
    async def _clear(self):
        if self.readTask is not None:
            self.readTask.cancel()
        if self._textView is not None:
            self._textView.clear()

    def _projectClosed(self):
        if self.readTask is not None:
            self.readTask.cancel()

    @qasync.asyncSlot()
    async def _solverStatusChanged(self, status, name, liveStatusChanged):
        if status == SolverStatus.NONE:
            self._textView.clear()
        elif status == SolverStatus.RUNNING:
            self.startCollecting()
        else:
            self.stopCollecting()

    async def _readAllLog(self):
        async def _readLog(path):
            if path.is_file():
                with path.open(encoding='utf-8', errors='ignore') as file:
                    self._textView.appendPlainText(file.read())
                    self._textView.verticalScrollBar().setValue(self._textView.verticalScrollBar().maximum())

        root = WorkflowAPIFacade.caseRoot()
        await _readLog(root / 'stdout.log')
        await _readLog(root / 'stderr.log')

    def closeEvent(self, event):
        self._textView = None
        self._disconnectSignalsSlots()

        super().closeEvent(event)

class ConsoleDock(CDockWidget):
    def __init__(self):
        super().__init__(self._title())
        self.setObjectName('regionC.console')

        self._widget = ConsoleView()
        self.setWidget(self._widget)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.setWindowTitle(self._title())
            self._widget.translate()

        super().changeEvent(event)

    def _title(self):
        return QCoreApplication.translate('ConsoleDock', 'Console')
