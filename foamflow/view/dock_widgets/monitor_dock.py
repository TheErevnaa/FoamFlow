#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtCore import Qt, QCoreApplication, QEvent, QMargins
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QWidget, QScrollArea, QVBoxLayout
from PySide6QtAds import CDockWidget

from foamflow.base.monitor.monitor import MonitorManager
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.project import Project, SolverStatus
from foamflow.view.widgets.flow_layout import FlowLayout
from foamflow.view.theming import themeManager
from foamflow.view.widgets.chart_wigdet import ChartWidget
from foamflow.openfoam.post_processing.monitor import ForceMonitor, PointMonitor, SurfaceMonitor, VolumeMonitor, calculateMaxX


def applyChartPalette(chart):
    """The chart's own margin follows the theme: the chart background token
    (white in the light theme, dark in the dark one), re-read on a theme switch
    by MonitorView."""
    tokens = themeManager.tokens()
    bg = tokens.color('chart.bg') if tokens else 'white'
    fg = tokens.color('chart.fg') if tokens else '#5f5f5f'
    pal = chart.palette()
    pal.setColor(QPalette.ColorRole.Window, QColor(bg))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(fg))
    chart.setAutoFillBackground(True)
    chart.setPalette(pal)


class MonitorView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._setupUi()

        self._project = Project.instance()
        self._monitors = {}
        self._charts = []
        self._deletedMonitors = None

        self._connectSignalsSlots()

    def _setupUi(self):
        self._layout = QVBoxLayout(self)
        self._scrollArea = QScrollArea(self)
        self._scrollArea.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scrollArea.setWidgetResizable(True)

        self._chartsWidget = QWidget()
        self._chartsLayout = FlowLayout(self._chartsWidget)

        self._scrollArea.setWidget(self._chartsWidget)
        self._layout.addWidget(self._scrollArea)

    def _connectSignalsSlots(self):
        self._project.projectClosed.connect(self._projectClosed)
        self._project.solverStatusChanged.connect(self._solverStatusChanged)
        themeManager.themeChanged.connect(self._onThemeChanged)
        WorkflowAPIFacade.instance().case_loaded.connect(self._caseLoaded)
        WorkflowAPIFacade.instance().case_cleared.connect(self._clear)
        WorkflowAPIFacade.instance().result_cleared.connect(self._clear)

    def _onThemeChanged(self, *_):
        for chart in list(self._charts):
            try:
                applyChartPalette(chart)
            except RuntimeError:        # the chart's widget is already deleted
                self._charts.remove(chart)

    def _disconnectSignalsSlots(self):
        themeManager.themeChanged.disconnect(self._onThemeChanged)
        self._project.projectClosed.disconnect(self._projectClosed)
        self._project.solverStatusChanged.disconnect(self._solverStatusChanged)
        WorkflowAPIFacade.instance().case_loaded.disconnect(self._caseLoaded)
        WorkflowAPIFacade.instance().case_cleared.disconnect(self._clear)
        WorkflowAPIFacade.instance().result_cleared.disconnect(self._clear)

    @qasync.asyncSlot()
    async def _caseLoaded(self):
        self._clear()
        self._startMonitor()

    def _projectClosed(self):
        self._stopMonitor()
        self._clear()

    @qasync.asyncSlot()
    async def _solverStatusChanged(self, status, name, liveStatusChanged):
        if status == SolverStatus.NONE:
            self._deletedMonitors = self._monitors
            self._clear()
        elif status == SolverStatus.RUNNING:
            self._clear()
            self._startMonitor()
        elif status == SolverStatus.ENDED or status == SolverStatus.ERROR:
            self._stopMonitor()

    def _clear(self):
        _stopMonitorsTogether(self._monitors.values())  # AG SO-4: one shared deadline
        for monitor in self._monitors.values():
            monitor.deleteChart()

        self._monitors = {}
        self._charts = []

    def _startMonitor(self):
        maxX = calculateMaxX()

        for configurations in _charted(MonitorManager.getForceMonitors()):
            self._addMonitor(
                ForceMonitor(configurations, self._createChart(maxX), self._createChart(maxX), self._createChart(maxX)))
        for configurations in _charted(MonitorManager.getPointMonitors()):
            self._addMonitor(PointMonitor(configurations, self._createChart(maxX)))
        for configurations in _charted(MonitorManager.getSurfaceMonitors()):
            self._addMonitor(SurfaceMonitor(configurations, self._createChart(maxX)))
        for configurations in _charted(MonitorManager.getVolumeMonitors()):
            self._addMonitor(VolumeMonitor(configurations, self._createChart(maxX)))

    def _stopMonitor(self):
        if self._monitors:
            # AG SO-4: signal every worker, then wait for all under one deadline
            _stopMonitorsTogether(self._monitors.values())

    def _addMonitor(self, monitor):
        self._monitors[monitor.name] = monitor
        monitor.stopped.connect(self._removeMonitor)
        monitor.start()

    def _removeMonitor(self, name):
        if self._deletedMonitors and name in self._deletedMonitors:
            del self._deletedMonitors[name]

    def _createChart(self, maxX):
        chart = ChartWidget(maxX)
        chart.setFixedSize(500, 300)
        chart.layout().setContentsMargins(QMargins(15, 10, 15, 15))

        applyChartPalette(chart)
        self._charts.append(chart)

        self._chartsLayout.addWidget(chart)

        return chart

    def closeEvent(self, event):
        self._disconnectSignalsSlots()

        super().closeEvent(event)

class MonitorDock(CDockWidget):
    def __init__(self, dockManager=None):
        super().__init__(*(() if dockManager is None else (dockManager,)), self._title())
        self.setObjectName('regionC.monitor')

        self._widget = MonitorView()
        self.setWidget(self._widget)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.setWindowTitle(self._title())

        super().changeEvent(event)

    def _title(self):
        return QCoreApplication.translate('MonitorDock', 'Monitor')


# --------------------------------------------------------------------------- #
# AG SO-4: stop all monitors under ONE shared deadline. Monitor.stop() waits up
# to STOP_WAIT_MS for its own worker (FRZ-19 bound), so stopping N monitors one
# by one froze the GUI for up to N x STOP_WAIT_MS. Here every worker is told to
# stop and its thread to quit first; then all threads are waited for under one
# deadline. A monitor whose thread has finished is completed by Monitor.stop()
# (returns at once; runs the final tail read if it was skipped, P-A5C-3). One
# still running is parked exactly as Monitor._joinWorker parks it on timeout:
# flagged, disconnected and kept in monitor._abandoned until its thread ends.
# A QThread that may still run is never dropped.
# --------------------------------------------------------------------------- #
def _stopMonitorsTogether(monitors):
    import time
    from foamflow.openfoam.post_processing import monitor as monitorModule
    running = [m for m in list(monitors) if getattr(m, '_thread', None) is not None]
    for m in running:
        m.stopWorker.emit()
        m._thread.quit()
    deadline = time.monotonic() + monitorModule.STOP_WAIT_MS / 1000
    finished = []
    for m in running:
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        finished.append(m._thread.wait(remaining))
    for m, done in zip(running, finished):
        if done:
            m.stop()
        else:
            _parkMonitorWorker(m, monitorModule)


def _parkMonitorWorker(m, monitorModule):
    """Monitor._joinWorker's timeout branch, without a second wait."""
    monitorModule.logger.warning(
        'Monitor %s: worker thread did not stop within %d ms; abandoning it',
        m.name, monitorModule.STOP_WAIT_MS)
    thread, worker = m._thread, m._worker
    if worker is not None:
        worker._abandoned = True
        for signal in (worker.dataUpdated, worker.stopped, worker.flushed):
            m._disconnectAll(signal)
    for signal in (m.startWorker, m.stopWorker):
        m._disconnectAll(signal)
    monitorModule._abandoned.add((thread, worker))
    m._worker = None
    m._thread = None


def _charted(configurations):
    """FA-RH-5: a monitor saved or set with showChart false gets no chart in the dock."""
    return [c for c in configurations if c.monitorBase.showChart]


# FF-0259 (owner's decision 2026-11-19): each monitor chart is named by its monitor
# (its uuid, kept by the monitor objects below) so it has the same stable id on
# every run and after a reopen; a force monitor's three charts are :1, :2, :3.
def _keyMonitorCharts(monitor) -> None:
    from foamflow.base.plot import chart_ids
    uuid = getattr(monitor, '_configUuid', None)
    if uuid is None:
        return
    charts = [getattr(monitor, f'_chart{i}', None) for i in (1, 2, 3)]
    if any(c is not None for c in charts):
        for i, chart in enumerate(charts, start=1):
            if chart is not None and hasattr(chart, 'setChartKey'):
                chart.setChartKey(chart_ids.monitor_key(uuid, i))
        return
    chart = getattr(monitor, '_chart', None)
    if chart is not None and hasattr(chart, 'setChartKey'):
        chart.setChartKey(chart_ids.monitor_key(uuid))


def _addMonitorKeyed(self, monitor):
    try:
        _keyMonitorCharts(monitor)
    except Exception:   # noqa: BLE001 - the monitor still runs; its chart keeps a fresh id
        import logging
        logging.getLogger(__name__).exception('monitors: the chart id of %s was not set',
                                              getattr(monitor, 'name', monitor))
    return _addMonitorUnkeyed(self, monitor)


_addMonitorUnkeyed = MonitorView._addMonitor
_addMonitorKeyed.__name__ = '_addMonitor'
_addMonitorKeyed.__qualname__ = 'MonitorView._addMonitor'
_addMonitorKeyed.__wrapped__ = _addMonitorUnkeyed
MonitorView._addMonitor = _addMonitorKeyed
