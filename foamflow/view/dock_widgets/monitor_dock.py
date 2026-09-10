#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtCore import Qt, QCoreApplication, QEvent, QMargins
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QWidget, QScrollArea, QVBoxLayout
from PySide6QtAds import CDockWidget

from foamflow.base.monitor.monitor import MonitorManager
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb.project import Project, SolverStatus
from foamflow.view.widgets.flow_layout import FlowLayout
from foamflow.view.widgets.chart_wigdet import ChartWidget
from foamflow.openfoam.post_processing.monitor import ForceMonitor, PointMonitor, SurfaceMonitor, VolumeMonitor, calculateMaxX


class MonitorView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._setupUi()

        self._project = Project.instance()
        self._monitors = {}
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
        WorkflowAPIFacade.instance().case_loaded.connect(self._caseLoaded)
        WorkflowAPIFacade.instance().case_cleared.connect(self._clear)
        WorkflowAPIFacade.instance().result_cleared.connect(self._clear)

    def _disconnectSignalsSlots(self):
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
        for monitor in self._monitors.values():
            monitor.stop()
            monitor.deleteChart()

        self._monitors = {}

    def _startMonitor(self):
        maxX = calculateMaxX()

        for configurations in MonitorManager.getForceMonitors():
            self._addMonitor(
                ForceMonitor(configurations, self._createChart(maxX), self._createChart(maxX), self._createChart(maxX)))
        for configurations in MonitorManager.getPointMonitors():
            self._addMonitor(PointMonitor(configurations, self._createChart(maxX)))
        for configurations in MonitorManager.getSurfaceMonitors():
            self._addMonitor(SurfaceMonitor(configurations, self._createChart(maxX)))
        for configurations in MonitorManager.getVolumeMonitors():
            self._addMonitor(VolumeMonitor(configurations, self._createChart(maxX)))

    def _stopMonitor(self):
        if self._monitors:
            for name in self._monitors:
                self._monitors[name].stop()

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

        pal = QPalette()
        pal.setColor(QPalette.Window, Qt.white)
        chart.setAutoFillBackground(True)
        chart.setPalette(pal)

        self._chartsLayout.addWidget(chart)

        return chart

    def closeEvent(self, event):
        self._disconnectSignalsSlots()

        super().closeEvent(event)

class MonitorDock(CDockWidget):
    def __init__(self):
        super().__init__(self._title())
        self.setObjectName('regionC.monitor')

        self._widget = MonitorView()
        self.setWidget(self._widget)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.setWindowTitle(self._title())

        super().changeEvent(event)

    def _title(self):
        return QCoreApplication.translate('MonitorDock', 'Monitor')
