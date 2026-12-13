#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Initial-field diagnostics on the Initialization page (AK P302, audit P3-02).

After Initialize has finished the page shows, for the initial field of one
region: the volume-weighted speed percentiles P50 / P95 / P99, the peak speed
and its location, the volume above a speed threshold the user sets, the flux
through each patch and the net flux, and the maximum Courant number at the
planned time step. After a Hybrid initialization the Standard field (kept by
``HybridInitGuard``) and the Hybrid field stand side by side.

The diagnostics read mesh and field files, so they run on a worker thread.
Every run carries a generation number; a newer Initialize, a region or
threshold change, leaving the page or closing the project raises the number
and cancels queued work, and a result whose number is not current is dropped,
so a stale result is never shown for a newer field.
"""
import logging
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QLocale, QObject, Signal
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QGroupBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from foamflow.services.initialization.init_diagnostics_run import (
    DEFAULT_SPEED_THRESHOLD, DiagnosticsCancelled, removeStandardCopy)
# S4-unlisted: the request, the run and the table texts are the rules of
# foamflow/commands/initialization/rules.py (operation initialization.diagnostics.run).
from foamflow.commands.initialization import rules as _init

logger = logging.getLogger(__name__)

requestFromCase = _init.diagnostics_request
runDiagnostics = _init.run_diagnostics
formatValue = _init.formatValue
formatLocation = _init.formatLocation
tableRows = _init.tableRows


class _Bridge(QObject):
    """Carries a worker's result to the GUI thread (queued signal)."""
    finished = Signal(int, object, str)


class _Runner:
    """Generation and the running task; plain Python so clean-up works without
    the widget. Each run gets its own one-thread executor that is shut down at
    once, so its thread ends when the run returns and no idle thread stays."""

    def __init__(self):
        self.generation = 0
        self.future = None

    def submit(self, fn):
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='initDiagnostics')
        try:
            self.future = executor.submit(fn)
        finally:
            executor.shutdown(wait=False)
        return self.future

    def running(self) -> bool:
        return self.future is not None and not self.future.done()

    def cancel(self):
        """Supersede whatever runs: a result in flight is discarded, and the
        worker thread ends as soon as its current read returns."""
        self.generation += 1
        future, self.future = self.future, None
        if future is not None:
            future.cancel()


class InitDiagnosticsPanel(QGroupBox):
    resultShown = Signal()

    def __init__(self, parent=None):
        super().__init__(self.tr('Initial Field Diagnostics'), parent)
        self.setObjectName('initDiagnosticsPanel')
        self._runner = _Runner()
        self._bridge = _Bridge(self)
        self._bridge.finished.connect(self._finished)
        self._hybrid = None
        self._result = None
        self._resumeOnShow = False
        self._lastRequest = None
        self._threshold = DEFAULT_SPEED_THRESHOLD

        layout = QVBoxLayout(self)
        top = QWidget(self)
        row = QHBoxLayout(top)
        row.setContentsMargins(0, 0, 0, 0)

        self._regionLabel = QLabel(self.tr('Region'), self)
        self._region = QComboBox(self)
        self._region.setObjectName('initDiagnosticsRegion')
        row.addWidget(self._regionLabel)
        row.addWidget(self._region)

        row.addWidget(QLabel(self.tr('Speed threshold'), self))
        self._thresholdEdit = QLineEdit(self)
        self._thresholdEdit.setObjectName('initDiagnosticsThreshold')
        validator = QDoubleValidator(0.0, 1e12, 6, self)
        validator.setLocale(QLocale.c())
        self._thresholdEdit.setValidator(validator)
        self._thresholdEdit.setText(f'{DEFAULT_SPEED_THRESHOLD:g}')
        self._thresholdEdit.setToolTip(self.tr(
            'The volume where the speed |U| is above this value is reported.'))
        row.addWidget(self._thresholdEdit)
        self._thresholdUnit = QLabel('m/s', self)
        self._thresholdUnit.setObjectName('initDiagnosticsThresholdUnit')
        row.addWidget(self._thresholdUnit)
        row.addStretch(1)
        layout.addWidget(top)

        self._status = QLabel('', self)
        self._status.setObjectName('initDiagnosticsStatus')
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        self._table = QTableWidget(0, 2, self)
        self._table.setObjectName('initDiagnosticsTable')
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table)

        self._setRegionChoices([''])
        self._region.currentIndexChanged.connect(self._rerun)
        self._thresholdEdit.editingFinished.connect(self._thresholdChanged)

        runner = self._runner
        self.destroyed.connect(lambda *_: runner.cancel())
        try:
            from foamflow.coredb.project import Project
            if Project.loaded():
                Project.instance().projectClosed.connect(self._projectClosed)
        except Exception:
            logger.debug('no project to follow', exc_info=True)

    # -- public ------------------------------------------------------------
    def start(self, region=None, hybrid=None):
        """Diagnose the field Initialize has just written."""
        from foamflow.coredb import coredb
        self._hybrid = hybrid
        regions = coredb.CoreDB().getRegions() or ['']
        self._setRegionChoices(regions, region)
        self.setVisible(True)
        self._run(fresh=True)

    def cancel(self):
        self._runner.cancel()
        self._resumeOnShow = False

    def clearResults(self):
        self.cancel()
        self._result = None
        self._table.setRowCount(0)
        self._status.setText('')

    def isRunning(self) -> bool:
        return self._runner.running()

    def result(self):
        return self._result

    def table(self) -> QTableWidget:
        return self._table

    def speedThreshold(self) -> float:
        return self._threshold

    # -- running -----------------------------------------------------------
    def _setRegionChoices(self, regions, current=None):
        self._region.blockSignals(True)
        self._region.clear()
        for r in regions:
            self._region.addItem(r or '', r)
        if current is not None and (i := self._region.findData(current)) >= 0:
            self._region.setCurrentIndex(i)
        self._region.blockSignals(False)
        multi = len([r for r in regions if r]) > 1
        self._region.setVisible(multi)
        self._regionLabel.setVisible(multi)

    def _run(self, fresh=False):
        region = self._region.currentData() or ''
        try:
            request = requestFromCase(region, self._threshold, None if fresh else self._hybrid)
        except Exception as e:
            logger.exception('Initialization diagnostics: cannot read the case')
            self._runner.cancel()
            self._status.setText(self.tr('Diagnostics not available: ') + str(e))
            return
        if fresh:
            self._hybrid = request.hybrid
        self.runRequest(request)

    def runRequest(self, request):
        """Start ``request`` on the worker; any earlier run is superseded."""
        self._runner.cancel()
        self._resumeOnShow = False
        self._lastRequest = request
        gen = self._runner.generation
        runner, bridge = self._runner, self._bridge
        self._status.setText(self.tr('Computing the diagnostics of the initial field...'))

        def work():
            return runDiagnostics(request, lambda: runner.generation != gen)

        def done(future):
            if future.cancelled():
                return
            try:
                result, error = future.result(), ''
            except DiagnosticsCancelled:
                return
            except Exception as e:                      # noqa: BLE001 - shown, not raised
                logger.exception('Initialization diagnostics failed')
                result, error = None, str(e) or type(e).__name__
            try:
                bridge.finished.emit(gen, result, error)
            except RuntimeError:
                pass                                    # the panel is gone

        self._runner.submit(work).add_done_callback(done)

    def _finished(self, gen, result, error):
        if gen != self._runner.generation:
            return                                      # a newer field or request
        self._runner.future = None
        if result is None:
            self._result = None
            self._table.setRowCount(0)
            self._status.setText(self.tr('Diagnostics failed: ') + error)
            return
        self._result = result
        self._show(result)
        self.resultShown.emit()

    def _show(self, result):
        headers = [self.tr(h) for h in _init.diagnostics_headers(result)]
        rows = tableRows(result)
        self._table.clear()
        self._table.setColumnCount(len(headers))
        self._table.setHorizontalHeaderLabels(headers)
        self._table.setRowCount(len(rows))
        for r, (label, cells, tips) in enumerate(rows):
            self._table.setItem(r, 0, QTableWidgetItem(label))
            for c, (text, tip) in enumerate(zip(cells, tips), start=1):
                item = QTableWidgetItem(text)
                if tip:
                    item.setToolTip(tip)
                self._table.setItem(r, c, item)
        self._status.setText(_init.diagnostics_status(result))

    # -- reactions -----------------------------------------------------------
    def _rerun(self, *_):
        if not self.isHidden() and self._lastRequest is not None:
            self._run()

    def _thresholdChanged(self):
        value, changed, reset = _init.parse_threshold(self._thresholdEdit.text(), self._threshold)
        if reset is not None:
            self._thresholdEdit.setText(reset)
        if not changed:
            return
        self._threshold = value
        self._rerun()

    def _projectClosed(self):
        self.clearResults()
        self._lastRequest = None
        self.setVisible(False)

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._resumeOnShow and self._lastRequest is not None:
            self.runRequest(self._lastRequest)

    def hideEvent(self, ev):
        if self.isRunning():
            self._runner.cancel()
            self._resumeOnShow = True
            self._status.setText('')
        super().hideEvent(ev)


# ---------------------------------------------------------------------------
# Hooks the Initialization page calls around Initialize
# ---------------------------------------------------------------------------


def beforeInitialize(page):
    """A new initialization starts: stop and clear the diagnostics, and delete
    the Standard field kept from an earlier Hybrid run."""
    panel = getattr(page, '_initDiagnosticsPanel', None)
    if panel is not None:
        panel.clearResults()
        panel.setVisible(False)
    try:
        from foamflow.openfoam.file_system import FileSystem
        root = FileSystem.caseRoot()
        if root is not None:
            removeStandardCopy(root)
    except Exception:
        logger.exception('Could not remove the kept Standard field')


def afterInitialize(page):
    """Initialize has finished: diagnose the new field below the page."""
    if not isinstance(page, QWidget):
        return None
    try:
        panel = getattr(page, '_initDiagnosticsPanel', None)
        if panel is None:
            panel = InitDiagnosticsPanel(page)
            page.layout().addWidget(panel)
            page._initDiagnosticsPanel = panel
        region = None
        tabs = getattr(getattr(page, '_ui', None), 'tabWidget', None)
        if tabs is not None and tabs.currentWidget() is not None:
            region = getattr(tabs.currentWidget(), '_rname', None)
        panel.start(region)
        return panel
    except Exception:
        logger.exception('Initialization diagnostics could not start')
        return None
