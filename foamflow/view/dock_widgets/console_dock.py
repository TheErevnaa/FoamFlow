#!/usr/bin/env python
# -*- coding: utf-8 -*-

from collections import deque
from itertools import islice
from typing import Optional
import asyncio
import codecs
import io
import logging
import os
import re
import threading
import qasync
from pathlib import Path

from PySide6.QtWidgets import (
    QVBoxLayout, QWidget, QPlainTextEdit, QCheckBox, QComboBox, QLineEdit, QToolButton, QTextEdit)
from PySide6.QtCore import Qt, QMargins, QEvent, QCoreApplication, QTimer
from PySide6.QtGui import QTextDocument, QTextCursor, QColor
from PySide6QtAds import CDockWidget

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.project import Project, SolverStatus
from foamflow.view.theming import themeManager
from foamflow.view.theming.fonts import monoFont
from foamflow.view.widgets.narrow_widgets import WrapRowLayout

# Console tools (N-08).
MAX_LINES = 100000            # same cap as the text view's maximumBlockCount
MAX_HIGHLIGHTS = 500          # extra selections cost per match; cap them
_PROBLEM = re.compile(r'warning|error|fatal|exception|\bFOAM exiting\b', re.IGNORECASE)
_STEP = re.compile(r'^Time = ')

FILTER_ALL = 'all'
FILTER_PROBLEMS = 'problems'

# Log reading (FRZ-06). An existing log is read from its last TAIL_BYTES only
# (from a line start); "Load full log" reads the rest on demand. Reading runs
# in a worker thread in READ_CHUNK pieces, and the lines reach the view
# INGEST_LINES at a time so the GUI keeps breathing. Live tailing reads at
# most TICK_BYTES per file per tick.
TAIL_BYTES = 20 * 1024 * 1024
READ_CHUNK = 4 * 1024 * 1024
TICK_BYTES = 1024 * 1024
INGEST_LINES = 5000

logger = logging.getLogger(__name__)

# per-line flags kept beside the line model (FRZ-14)
_F_PROBLEM = 1
_F_STEP = 2


def _lineFlags(t):
    return (_F_PROBLEM if _PROBLEM.search(t) else 0) | (_F_STEP if _STEP.match(t) else 0)


def _newDecoder():
    # the decoding a text-mode open(encoding='utf-8', errors='ignore') does
    return io.IncrementalNewlineDecoder(codecs.getincrementaldecoder('utf-8')(errors='ignore'), translate=True)


def readLogText(path, limit=TAIL_BYTES, cancel=None, opener=open, maxLines=MAX_LINES, chunk=READ_CHUNK):
    """Read `path` for the console, off the GUI thread (FRZ-06).

    With `limit` (bytes) only the last `limit` bytes are read, from the first
    line start inside them; `limit=None` reads the whole file. Only the last
    `maxLines` lines are kept -- the view holds no more -- so memory stays
    bounded however large the file is. Returns (text, skippedBytes, endOffset),
    or None when `cancel` (a threading.Event) was set.
    """
    with opener(path, 'rb') as f:
        size = os.fstat(f.fileno()).st_size
        start = 0
        if limit is not None and size > limit:
            f.seek(size - limit - 1)
            f.readline()                    # up to and including a newline
            start = f.tell()
        decoder = _newDecoder()
        lines = deque(maxlen=maxLines)
        partial = ''
        while True:
            if cancel is not None and cancel.is_set():
                return None
            data = f.read(chunk)
            if not data:
                break
            parts = (partial + decoder.decode(data)).split('\n')
            partial = parts.pop()
            lines.extend(parts)
        lines.append(partial + decoder.decode(b'', final=True))
        return '\n'.join(lines), start, f.tell()


class _LogFollower:
    """Live tail of one log from a byte offset, at most TICK_BYTES a read."""

    def __init__(self, path, offset):
        self._f = open(path, 'rb')
        self._f.seek(offset)
        self._decoder = _newDecoder()
        self._held = ''

    def read(self, limit=TICK_BYTES):
        data = self._f.read(limit)
        if not data:
            return ''
        text = self._held + self._decoder.decode(data)
        self._held = ''
        if len(data) == limit:
            # cut by the limit, not by the end of the file: keep the partial
            # last line for the next read so a line is never split in two
            cut = text.rfind('\n')
            if cut >= 0:
                text, self._held = text[:cut + 1], text[cut + 1:]
        return text

    def close(self):
        self._f.close()


class ConsoleView(QWidget):
    def __init__(self):
        super().__init__()

        self.stopReading = False
        self.readTask: Optional[asyncio.Task] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(QMargins(0, 0, 0, 0))

        self._textView = QPlainTextEdit()
        self._textView.setReadOnly(True)
        self._textView.setUndoRedoEnabled(False)     # read-only: keep no edit history
        # small case may print 2,000 lines per second
        self._textView.setMaximumBlockCount(100000)
        self._textView.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self._textView.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._textView.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._textView.verticalScrollBar().setTracking(True)
        charFormat = self._textView.currentCharFormat()
        fixedFont = _consoleFont()
        charFormat.setFont(fixedFont)
        self._textView.setCurrentCharFormat(charFormat)

        # Console tools (N-08). The line model is the source of truth for
        # filter / fold / search; the text view is only its rendering, so a
        # filter change is ONE setPlainText and never per-line widget work.
        self._lines = deque(maxlen=MAX_LINES)
        self._flags = deque(maxlen=MAX_LINES)    # FRZ-14: _F_* of each line
        self._problems = 0
        self._shown = None          # what the view shows when filtered or folded
        self._truncated = False     # FRZ-06: an earlier part of a log is not shown
        self._fullLog = False
        self._readCancel = threading.Event()
        self._readGeneration = 0
        self._loadTask: Optional[asyncio.Task] = None
        self._filterMode = FILTER_ALL
        self._fold = False
        self._following = True
        self._searchText = ''
        self._rebuildTimer = QTimer(self)
        self._rebuildTimer.setSingleShot(True)
        self._rebuildTimer.setInterval(120)
        self._rebuildTimer.timeout.connect(self._refreshView)
        self._buildToolRow(layout)

        self._textView.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._textView.customContextMenuRequested.connect(self._showContextMenu)

        layout.addWidget(self._textView)

        self._lineWrap = QCheckBox()
        self._lineWrap.setObjectName('lineWrap')
        self._lineWrap.setChecked(False)
        self._lineWrap.stateChanged.connect(self._lineWrapStateChanged)

        layout.addWidget(self._lineWrap); self._lineWrap.setVisible(False)  # noqa: E702  FA-A15-12: the tool-row Wrap button shows this setting

        # The tool-row Wrap button drives the existing checkbox (I-03).
        self._wrapButton.toggled.connect(self._lineWrap.setChecked)
        self._lineWrap.toggled.connect(self._wrapButton.setChecked)

        self._project = Project.instance()

        self._connectSignalsSlots()

        themeManager.themeChanged.connect(self._applyThemeColors)
        self._applyThemeColors()

        self.translate()

    # ---- N-08 tool row -------------------------------------------------

    def _buildToolRow(self, layout):
        self._toolRow = QWidget()
        self._toolRow.setObjectName('shell.console.tools')
        row = WrapRowLayout(self._toolRow, 4)     # RG-80: a narrow panel gets a second line, no cut buttons
        row.setContentsMargins(4, 2, 4, 2)
        self._toolRow.setMinimumWidth(0)

        self._filterCombo = QComboBox()
        self._filterCombo.setObjectName('shell.console.filter')
        self._filterCombo.addItem('', FILTER_ALL)
        self._filterCombo.addItem('', FILTER_PROBLEMS)
        self._filterCombo.currentIndexChanged.connect(
            lambda _i: self.setFilterMode(self._filterCombo.currentData()))
        row.addWidget(self._filterCombo)

        self._searchEdit = QLineEdit()
        self._searchEdit.setObjectName('shell.console.search')
        self._searchEdit.setClearButtonEnabled(True)
        self._searchEdit.textChanged.connect(self.setSearchText)
        self._searchEdit.returnPressed.connect(self.findNext)
        self._searchEdit.setMinimumWidth(110)
        row.addWidget(self._searchEdit)

        self._prevButton = QToolButton()
        self._prevButton.setObjectName('shell.console.findPrev')
        self._prevButton.setText('↑')
        self._prevButton.clicked.connect(self.findPrevious)
        row.addWidget(self._prevButton)

        self._nextButton = QToolButton()
        self._nextButton.setObjectName('shell.console.findNext')
        self._nextButton.setText('↓')
        self._nextButton.clicked.connect(self.findNext)
        row.addWidget(self._nextButton)

        self._foldButton = self._toggleButton('shell.console.fold', False, self.setFold)
        self._followButton = self._toggleButton('shell.console.follow', True, self.setFollowing)
        self._wrapButton = self._toggleButton('shell.console.wrap', False, None)
        for b in (self._foldButton, self._followButton, self._wrapButton):
            row.addWidget(b)

        self._warnLabel = QToolButton()
        self._warnLabel.setObjectName('shell.console.warnCount')
        self._warnLabel.setAutoRaise(True)
        self._warnLabel.clicked.connect(self.jumpToLastProblem)
        self._warnLabel.setVisible(False)
        row.addWidget(self._warnLabel)

        self._loadFullButton = QToolButton()
        self._loadFullButton.setObjectName('shell.console.loadFull')
        self._loadFullButton.clicked.connect(self._loadFullLog)
        self._loadFullButton.setVisible(False)
        row.addWidget(self._loadFullButton)

        layout.addWidget(self._toolRow)

    @staticmethod
    def _toggleButton(name, checked, slot):
        b = QToolButton()
        b.setObjectName(name)
        b.setCheckable(True)
        b.setChecked(checked)
        if slot is not None:
            b.toggled.connect(slot)
        return b

    def _applyThemeColors(self, *_):
        self._warnLabel.setStyleSheet(f'color: {themeManager.colorHex("status.warning.text")};')
        if self._textView is not None:
            self._refreshHighlights()

    # ---- N-08 model ----------------------------------------------------

    def lineCount(self):
        """Lines held by the model (not what the view currently shows)."""
        return len(self._lines)

    def visibleLineCount(self):
        return self._textView.document().blockCount() if self._textView is not None else 0

    def problemCount(self):
        return self._problems

    def _plainRendering(self):
        return self._filterMode == FILTER_ALL and not self._fold

    def _ingest(self, text):
        """Record `text` (any number of lines) and show what passes the view."""
        if self._textView is None:
            return
        new = text.split('\n')
        if len(new) > MAX_LINES:
            new = new[-MAX_LINES:]
        flags = [_lineFlags(t) for t in new]
        # FRZ-14: a running count. Lines about to fall off the deque take
        # their count with them; nothing is re-scanned.
        overflow = len(self._lines) + len(new) - MAX_LINES
        if overflow > 0:
            self._problems -= sum(f & _F_PROBLEM for f in islice(self._flags, overflow))
        self._problems += sum(f & _F_PROBLEM for f in flags)
        self._lines.extend(new)
        self._flags.extend(flags)
        self._updateWarnLabel()
        if self._plainRendering():
            self._appendToView(text)
        else:
            self._scheduleRebuild()

    def _appendToView(self, text):
        bar = self._textView.verticalScrollBar()
        keep = bar.value()
        self._textView.appendPlainText(text)
        if self._following:
            bar.setValue(bar.maximum())
        else:
            bar.setValue(keep)
        if self._searchText:
            self._scheduleRebuild()     # highlights only; the text is already right

    def _scheduleRebuild(self):
        # Coalesce: a solver can print 2,000 lines/s; one rebuild per 120 ms.
        if not self._rebuildTimer.isActive():
            self._rebuildTimer.start()

    def _visibleLines(self):
        lines = self._lines
        problems = self._filterMode == FILTER_PROBLEMS
        if not self._fold:
            return [t for t, f in zip(lines, self._flags) if f & _F_PROBLEM] if problems else list(lines)

        # Fold: every time step but the newest collapses to its header line.
        steps = []                     # [header, [lines], header is a problem, [problem lines]]
        for t, f in zip(lines, self._flags):
            if f & _F_STEP or not steps:
                steps.append([t, [], f & _F_PROBLEM, []])
            else:
                steps[-1][1].append(t)
                if f & _F_PROBLEM:
                    steps[-1][3].append(t)
        out = []
        last = len(steps) - 1
        for i, (head, body, headProblem, hits) in enumerate(steps):
            if problems and not hits and not headProblem:
                continue
            if i == last:
                out.append(head)
                out.extend(hits if problems else body)
            else:
                mark = '  [!%d]' % len(hits) if hits else ''
                out.append('▸ %s  (%d lines)%s' % (head, len(body), mark))
        return out

    def _rebuild(self):
        if self._textView is None:
            return
        self._rebuildTimer.stop()
        bar = self._textView.verticalScrollBar()
        keep = bar.value()
        self._textView.setUpdatesEnabled(False)
        try:
            visible = self._visibleLines()
            self._textView.setPlainText('\n'.join(visible))
            self._shown = None if self._plainRendering() else visible
            if self._following:
                bar.setValue(bar.maximum())
            else:
                bar.setValue(keep)
        finally:
            self._textView.setUpdatesEnabled(True)
        self._refreshHighlights()

    def _refreshView(self):
        """The coalesced update after new lines (FRZ-14). Plain view: the text
        is already appended, only the highlights follow. Filtered or folded:
        edit only the blocks that changed, never re-set the whole text."""
        if self._textView is None:
            return
        self._rebuildTimer.stop()
        if self._plainRendering():
            self._refreshHighlights()
            return
        if self._shown is None:
            self._rebuild()
            return
        old, new = self._shown, self._visibleLines()
        bar = self._textView.verticalScrollBar()
        keep = bar.value()
        self._textView.setUpdatesEnabled(False)
        try:
            if not _patchDocument(self._textView, old, new):
                self._textView.setPlainText('\n'.join(new))
            self._shown = new
            if self._following:
                bar.setValue(bar.maximum())
            else:
                bar.setValue(keep)
        finally:
            self._textView.setUpdatesEnabled(True)
        self._refreshHighlights()

    def _updateWarnLabel(self):
        n = self.problemCount()
        self._warnLabel.setText('⚠ %d' % n)
        self._warnLabel.setVisible(n > 0)

    def setFilterMode(self, mode):
        if mode not in (FILTER_ALL, FILTER_PROBLEMS):
            return
        self._filterMode = mode
        idx = self._filterCombo.findData(mode)
        if idx != self._filterCombo.currentIndex():
            self._filterCombo.setCurrentIndex(idx)   # its signal re-enters once
            return
        self._rebuild()

    def filterMode(self):
        return self._filterMode

    def setFold(self, on):
        self._fold = bool(on)
        if self._foldButton.isChecked() != self._fold:
            self._foldButton.setChecked(self._fold)
            return
        self._rebuild()

    def setFollowing(self, on):
        self._following = bool(on)
        if self._followButton.isChecked() != self._following:
            self._followButton.setChecked(self._following)
            return
        if self._following and self._textView is not None:
            bar = self._textView.verticalScrollBar()
            bar.setValue(bar.maximum())

    def isFollowing(self):
        return self._following

    def setSearchText(self, text):
        self._searchText = text
        if self._searchEdit.text() != text:
            self._searchEdit.setText(text)
            return
        self._refreshHighlights()

    def _refreshHighlights(self):
        if self._textView is None:
            return
        if not self._searchText:
            self._textView.setExtraSelections([])
            return
        doc = self._textView.document()
        needle = self._searchText.lower()
        hay = doc.toPlainText().lower()
        bg = QColor(themeManager.colorHex('selection.bg'))
        fg = QColor(themeManager.colorHex('selection.text'))
        selections = []
        n = len(needle)
        pos = hay.find(needle)
        while pos >= 0 and len(selections) < MAX_HIGHLIGHTS:
            sel = QTextEdit.ExtraSelection()
            cur = QTextCursor(doc)
            cur.setPosition(pos)
            cur.setPosition(pos + n, QTextCursor.MoveMode.KeepAnchor)
            sel.cursor = cur
            sel.format.setBackground(bg)
            sel.format.setForeground(fg)
            selections.append(sel)
            pos = hay.find(needle, pos + n)
        self._textView.setExtraSelections(selections)

    def matchCount(self):
        return len(self._textView.extraSelections()) if self._textView is not None else 0

    def _find(self, backward):
        if self._textView is None or not self._searchText:
            return False
        flags = QTextDocument.FindFlag.FindBackward if backward else QTextDocument.FindFlag(0)
        if self._textView.find(self._searchText, flags):
            return True
        # wrap around
        cur = self._textView.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End if backward else QTextCursor.MoveOperation.Start)
        self._textView.setTextCursor(cur)
        return self._textView.find(self._searchText, flags)

    def findNext(self):
        return self._find(False)

    def findPrevious(self):
        return self._find(True)

    def jumpToLastProblem(self):
        if self._textView is None:
            return
        block = self._textView.document().lastBlock()
        while block.isValid():
            if _PROBLEM.search(block.text()):
                self.setFollowing(False)
                self._textView.setTextCursor(QTextCursor(block))
                self._textView.centerCursor()
                return
            block = block.previous()

    def _clearAll(self):
        self._lines.clear()
        self._flags.clear()
        self._problems = 0
        self._shown = None if self._plainRendering() else []
        self._setTruncated(False)
        self._rebuildTimer.stop()
        if self._textView is not None:
            self._textView.clear()
        self._updateWarnLabel()

    def _setTruncated(self, on):
        self._truncated = bool(on)
        self._loadFullButton.setVisible(self._truncated)

    def isTruncated(self):
        return self._truncated

    def _cancelReads(self):
        """Stop every log read in flight and drop what it would still deliver."""
        self._readCancel.set()
        self._readCancel = threading.Event()
        self._readGeneration += 1
        if self.readTask is not None:
            self.readTask.cancel()
            self.readTask = None        # a cancelled tail no longer blocks a new one
        if self._loadTask is not None and self._loadTask is not asyncio.current_task():
            self._loadTask.cancel()

    def _showContextMenu(self, pos):
        menu = self._textView.createStandardContextMenu()
        menu.addSeparator()
        action = menu.addAction(self.tr('Load full log'))
        action.setEnabled(self._truncated)
        action.triggered.connect(self._loadFullLog)
        menu.exec(self._textView.mapToGlobal(pos))
        menu.deleteLater()

    @qasync.asyncSlot()
    async def _loadFullLog(self):
        """Read the whole log again, in chunks off the GUI thread (FRZ-06)."""
        if not self._truncated:
            return
        task = self.readTask
        stopReading = self.stopReading
        self._cancelReads()
        self._loadTask = asyncio.current_task()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        self._fullLog = True
        self._clearAll()
        if task is not None:
            self.startCollecting()
            self.stopReading = stopReading      # a run that ended still ends the tail
        else:
            await self._readAllLog()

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
        self._filterCombo.setItemText(0, self.tr('All lines'))
        self._filterCombo.setItemText(1, self.tr('Warnings and errors'))
        self._searchEdit.setPlaceholderText(self.tr('Find'))
        self._foldButton.setText(self.tr('Fold'))
        self._foldButton.setToolTip(self.tr('Fold each time step to one line'))
        self._followButton.setText(self.tr('Follow'))
        self._followButton.setToolTip(self.tr('Keep scrolling to the newest line'))
        self._wrapButton.setText(self.tr('Wrap'))
        self._wrapButton.setToolTip(self.tr('Line-Wrap'))
        self._warnLabel.setToolTip(self.tr('Jump to the last warning or error'))
        self._loadFullButton.setText(self.tr('Load full log'))
        self._loadFullButton.setToolTip(self.tr('Show the earlier output of the log too'))
        self._prevButton.setToolTip(self.tr('Previous match'))
        self._nextButton.setToolTip(self.tr('Next match'))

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

            # FRZ-06: what the logs already hold is read off the GUI thread
            # (the tail only, unless the full log was asked for); after that
            # each tick reads at most TICK_BYTES per file.
            offsets = []
            for path in (stdoutPath, stderrPath):
                offset = await self._ingestExisting(path, strip=True)
                if offset is None:
                    return
                offsets.append(offset)
            stdout = _LogFollower(stdoutPath, offsets[0])
            stderr = _LogFollower(stderrPath, offsets[1])

            idleCount = 0
            while True:
                hasOutput = False
                for follower in (stdout, stderr):
                    if text := follower.read():
                        hasOutput = True
                        if text := text.rstrip():
                            self._ingest(text)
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
            if self.readTask is asyncio.current_task():
                self.readTask = None

    async def _ingestExisting(self, path, strip=False):
        """Show what `path` holds now; return the byte offset read to, or None
        when the read was cancelled or superseded (FRZ-06)."""
        generation = self._readGeneration
        limit = None if self._fullLog else TAIL_BYTES
        try:
            result = await asyncio.to_thread(readLogText, path, limit, self._readCancel)
        except OSError:
            logger.warning('Reading %s failed', path, exc_info=True)
            return 0
        if result is None or generation != self._readGeneration or self._textView is None:
            return None
        text, skipped, end = result
        if skipped:
            self._setTruncated(True)
            self._ingest(self.tr('[earlier output not shown: {0:.1f} MB. Load full log]')
                         .format(skipped / (1024 * 1024)))
        if strip:
            text = text.rstrip()
        if text or not strip:
            await self._ingestChunked(text, generation)
        return end if generation == self._readGeneration else None

    async def _ingestChunked(self, text, generation):
        """_ingest(text), INGEST_LINES at a time with the event loop running between."""
        if text.count('\n') < INGEST_LINES:
            self._ingest(text)
            return
        lines = text.split('\n')
        for i in range(0, len(lines), INGEST_LINES):
            if generation != self._readGeneration or self._textView is None:
                return
            self._ingest('\n'.join(lines[i:i + INGEST_LINES]))
            await asyncio.sleep(0)

    def append(self, text):
        self._ingest(text)

    @qasync.asyncSlot()
    async def _caseLoaded(self):
        self._cancelReads()
        self._fullLog = False
        self._clearAll()

        if WorkflowAPIFacade.instance().is_solver_running():
            self.startCollecting()
        elif WorkflowAPIFacade.instance().is_solver_ended():
            await self._readAllLog()

    @qasync.asyncSlot()
    async def _clear(self):
        self._cancelReads()
        self._fullLog = False
        self._clearAll()

    def _projectClosed(self):
        self._cancelReads()

    @qasync.asyncSlot()
    async def _solverStatusChanged(self, status, name, liveStatusChanged):
        if status == SolverStatus.NONE:
            self._clearAll()
        elif status == SolverStatus.RUNNING:
            self.startCollecting()
        else:
            self.stopCollecting()

    async def _readAllLog(self):
        async def _readLog(path):
            if path.is_file():
                if await self._ingestExisting(path) is None:
                    return False
                if self._following and self._textView is not None:
                    self._textView.verticalScrollBar().setValue(self._textView.verticalScrollBar().maximum())
            return True

        root = WorkflowAPIFacade.caseRoot()
        if await _readLog(root / 'stdout.log'):
            await _readLog(root / 'stderr.log')

    def closeEvent(self, event):
        self._cancelReads()
        self._rebuildTimer.stop()
        themeManager.themeChanged.disconnect(self._applyThemeColors)
        self._textView = None
        self._disconnectSignalsSlots()

        super().closeEvent(event)

class ConsoleDock(CDockWidget):
    def __init__(self, dockManager=None):
        super().__init__(*(() if dockManager is None else (dockManager,)), self._title())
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


def _consoleFont():
    """The console face: the theme's monospace token (LOOK-20), the same one
    the stylesheet's console rule reads, then the system fixed font."""
    return monoFont()


def _patchDocument(view, old, new):
    """Turn the view showing lines `old` into lines `new` by editing only the
    blocks that differ (FRZ-14). Lines gone at the front (the buffer
    overflowed, or the first step lost its head) and lines changed or added
    at the end (new output, a step folded) are edited; the run in between,
    checked equal in both, is left alone. False when there is no such run;
    the caller then sets the whole text."""
    if not old or not new:
        return False
    a, b = _alignFront(old, new)
    if a is None:
        return False
    # the longest run old[a:] and new[b:] share from their start
    lo, hi = 0, min(len(old) - a, len(new) - b)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if old[a:a + mid] == new[b:b + mid]:
            lo = mid
        else:
            hi = mid - 1
    m = lo
    if m == 0:
        return False
    doc = view.document()
    cur = QTextCursor(doc)
    cur.beginEditBlock()
    try:
        # the end first, so the block numbers of the front stay valid
        if a + m < len(old):
            keepLast = doc.findBlockByNumber(a + m - 1)
            cur.setPosition(keepLast.position() + keepLast.length() - 1)
            cur.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
            cur.removeSelectedText()
        if b + m < len(new):
            cur.movePosition(QTextCursor.MoveOperation.End)
            cur.insertText('\n' + '\n'.join(new[b + m:]))
        if a:
            cur.setPosition(0)
            cur.setPosition(doc.findBlockByNumber(a).position(), QTextCursor.MoveMode.KeepAnchor)
            cur.removeSelectedText()
        if b:
            cur.setPosition(0)
            cur.insertText('\n'.join(new[:b]) + '\n')
    finally:
        cur.endEditBlock()
    return True


_ALIGN_PROBE = 8
_ALIGN_TRIES = 64


def _alignFront(old, new):
    """(a, b) with old[a:] and new[b:] starting alike for a few lines: b is 0
    or 1 (the first visible line may be re-rendered), a is how many old
    lines went. (None, None) if none is found quickly."""
    for b in (0, 1):
        if b >= len(new):
            break
        k = min(_ALIGN_PROBE, len(new) - b)
        start = 0
        for _ in range(_ALIGN_TRIES):
            try:
                a = old.index(new[b], start)
            except ValueError:
                break
            n = min(k, len(old) - a)
            if old[a:a + n] == new[b:b + n]:
                return a, b
            start = a + 1
    return None, None


# --------------------------------------------------------------------------- command layer
# App API (S6-8): every console control runs as an operation of the console
# family (foamflow/commands/console). The provider below is what those
# operations call; the ``...Local`` methods hold the bodies the slots had.
# (Appended at the end of the file: the defect register cites lines above.)

def _consoleProblem(reason, message):
    from foamflow.commands import PreconditionFailed
    return PreconditionFailed(message, reason=reason)


class ConsoleCommandHost:
    """The console of one window, for the console operations. Plain values in
    and out; refusals are command errors."""

    def __init__(self, view: 'ConsoleView'):
        self._view = view

    def alive(self) -> bool:
        try:
            import shiboken6
            return shiboken6.isValid(self._view) and self._view._textView is not None
        except Exception:  # noqa: BLE001 - not a Qt object: alive while referenced
            return self._view._textView is not None

    def owns(self, obj) -> bool:
        return obj is self._view

    def _tv(self):
        tv = self._view._textView
        if tv is None:
            raise _consoleProblem('no_console', 'the console is closed')
        return tv

    # -- reads ----------------------------------------------------------------
    def state(self) -> dict:
        v = self._view
        cur = self._tv().textCursor()
        return {'filter': v.filterMode(), 'fold': v._fold, 'follow': v.isFollowing(),
                'wrap': v._lineWrap.isChecked(), 'search': v._searchText, 'matches': v.matchCount(),
                'line_count': v.lineCount(), 'shown_line_count': v.visibleLineCount(),
                'problems': v.problemCount(), 'truncated': v.isTruncated(), 'full_log': v._fullLog,
                'reading': v.readTask is not None, 'cursor_line': cur.blockNumber(),
                'selected_text': cur.selectedText(), 'filters': [FILTER_ALL, FILTER_PROBLEMS]}

    def shownLines(self, from_line=0, max_lines=500) -> dict:
        from foamflow.commands.shell import kit
        text = self._tv().toPlainText()
        return kit.text_lines(text.split('\n') if text else [], from_line, max_lines)

    def heldLines(self, from_line=0, max_lines=500) -> dict:
        from foamflow.commands.shell import kit
        self._tv()
        return kit.text_lines(list(self._view._lines), from_line, max_lines, getattr(self._view, '_linesDropped', 0))

    # -- actions --------------------------------------------------------------
    def setFilter(self, mode) -> dict:
        self._tv()
        self._view.setFilterModeLocal(mode)
        return self.state()

    def setSearch(self, text) -> dict:
        self._tv()
        self._view.setSearchTextLocal(text)
        return self.state()

    def find(self, backward=False) -> dict:
        self._tv()
        if not self._view._searchText:
            raise _consoleProblem('no_search_text', 'nothing to find: the Find text is empty')
        found = self._view._findLocal(bool(backward))
        return dict(self.state(), found=bool(found))

    def setFold(self, on) -> dict:
        self._tv()
        self._view.setFoldLocal(on)
        return self.state()

    def setFollow(self, on) -> dict:
        self._tv()
        self._view.setFollowingLocal(on)
        return self.state()

    def setWrap(self, on) -> dict:
        v = self._view
        self._tv()
        if v._lineWrap.isChecked() != bool(on):
            v._lineWrap.setChecked(bool(on))      # its signal applies the wrap mode (and syncs Wrap)
        else:
            v._lineWrapStateChangedLocal()
        return self.state()

    def jumpToProblem(self) -> dict:
        self._tv()
        if not self._view.problemCount():
            raise _consoleProblem('no_problem', 'the console shows no warning or error')
        self._view.jumpToLastProblemLocal()
        return self.state()

    def loadFullLog(self) -> dict:
        self._tv()
        if not self._view.isTruncated():
            raise _consoleProblem('not_truncated', 'the whole log is already shown')
        self._view._loadFullLogLocal()           # an asyncSlot: the read runs on the event loop
        return {'started': True}


def _viaConsole(self, op, params, local):
    from foamflow.commands.shell import host
    return host.via('console', op, params, local, owner=self, log=logger)


def _initConsole(self, *args, **kwargs):
    _consoleInit(self, *args, **kwargs)
    from foamflow.commands.shell import host
    self._commandHost = ConsoleCommandHost(self)
    host.attach('console', self._commandHost)


def _setFilterMode(self, mode):
    if mode not in (FILTER_ALL, FILTER_PROBLEMS):
        return None
    return _viaConsole(self, 'console.filter.set', {'mode': mode}, lambda: self.setFilterModeLocal(mode))


def _setSearchText(self, text):
    return _viaConsole(self, 'console.search.set', {'text': text}, lambda: self.setSearchTextLocal(text))


def _viaFind(self, backward):
    if self._textView is None or not self._searchText:
        return False
    res = _viaConsole(self, 'console.find', {'backward': backward},
                      lambda: {'found': self._findLocal(backward)})
    return bool(res and res.get('found'))


def _findNext(self):
    return _viaFind(self, False)


def _findPrevious(self):
    return _viaFind(self, True)


def _setFold(self, on):
    return _viaConsole(self, 'console.fold.set', {'on': bool(on)}, lambda: self.setFoldLocal(on))


def _setFollowing(self, on):
    return _viaConsole(self, 'console.follow.set', {'on': bool(on)}, lambda: self.setFollowingLocal(on))


def _lineWrapStateChanged(self, *_):
    return _viaConsole(self, 'console.wrap.set', {'on': self._lineWrap.isChecked()},
                       self._lineWrapStateChangedLocal)


def _jumpToLastProblem(self):
    return _viaConsole(self, 'console.jump_to_problem', {}, self.jumpToLastProblemLocal)


def _loadFullLog(self, *_):
    if not self._truncated:
        return None
    return _viaConsole(self, 'console.load_full_log', {}, self._loadFullLogLocal)


_consoleInit = ConsoleView.__init__
for _slot, _new in (('setFilterMode', _setFilterMode), ('setSearchText', _setSearchText), ('_find', None),
                    ('findNext', _findNext), ('findPrevious', _findPrevious), ('setFold', _setFold),
                    ('setFollowing', _setFollowing), ('_lineWrapStateChanged', _lineWrapStateChanged),
                    ('jumpToLastProblem', _jumpToLastProblem), ('_loadFullLog', _loadFullLog)):
    setattr(ConsoleView, _slot + 'Local', getattr(ConsoleView, _slot))
    if _new is not None:
        _new.__name__ = _slot
        _new.__qualname__ = 'ConsoleView.' + _slot
        setattr(ConsoleView, _slot, _new)
_initConsole.__name__ = '__init__'
_initConsole.__qualname__ = 'ConsoleView.__init__'
_initConsole.__wrapped__ = _consoleInit
ConsoleView.__init__ = _initConsole
del _slot, _new


# console.lines numbering: count the lines that fell off the held deque, so a
# page's line numbers stay absolute past MAX_LINES (heldLines passes first_line)
def _countDropped(self, text):
    if self._textView is None:
        return _ingestUncounted(self, text)
    before = len(self._lines)
    out = _ingestUncounted(self, text)
    self._linesDropped = getattr(self, '_linesDropped', 0) + max(0, before + text.count('\n') + 1 - len(self._lines))
    return out


def _clearCounted(self):
    self._linesDropped = 0
    return _clearUncounted(self)


_ingestUncounted, _clearUncounted = ConsoleView._ingest, ConsoleView._clearAll
_countDropped.__name__, _clearCounted.__name__ = '_ingest', '_clearAll'
_countDropped.__wrapped__, _clearCounted.__wrapped__ = _ingestUncounted, _clearUncounted
ConsoleView._ingest, ConsoleView._clearAll = _countDropped, _clearCounted
