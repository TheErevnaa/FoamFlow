#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path
import asyncio

import pandas as pd
import qasync
from PySide6.QtCore import QMargins, QCoreApplication, QEvent
from PySide6.QtWidgets import QWidget, QVBoxLayout
from PySide6QtAds import CDockWidget

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.project import Project, SolverStatus
from foamflow.coredb.run_calculation_db import RunCalculationDB, TimeSteppingMethod
from foamflow.openfoam.solver_info_manager import SolverInfoManager, readExistingResiduals
from foamflow.view.widgets.chart_wigdet import ChartWidget
from foamflow.view.theming import themeManager


class ChartView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)

        self._solverInfoManager = SolverInfoManager()
        self._project = Project.instance()

        self._connectSignalsSlots()

        if GeneralDB.isTimeTransient():
            timeSteppingMethod = coredb.CoreDB().getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/timeSteppingMethod')
            if timeSteppingMethod == TimeSteppingMethod.FIXED.value:
                # 50 Residual points
                timeStep = float(
                    coredb.CoreDB().getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/timeStepSize'))
                self._width = timeStep * 50
            else:
                # 10% of total case time
                endTime = float(
                    coredb.CoreDB().getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/endTime'))
                self._width = endTime / 10
        else:
            # 50 Residual points
            self._width = 50

        self._chart = ChartWidget(self._width)
        self._chart.setTitle('Residuals')
        self._chart.logScaleOn()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(QMargins(40, 40, 40, 40))
        layout.addWidget(self._chart)

        self._applyThemeBackground()
        themeManager.themeChanged.connect(self._applyThemeBackground)

    def _applyThemeBackground(self, *_):
        # Match the chart plot background so the 40px margin blends in.
        self.setStyleSheet(f'background-color: {themeManager.colorHex("chart.bg")};')

    def _connectSignalsSlots(self):
        self._solverInfoManager.residualsUpdated.connect(self._updated)
        self._solverInfoManager.flushed.connect(self._flushed)

        self._project.projectClosed.connect(self._projectClosed)
        self._project.solverStatusChanged.connect(self._solverStatusChanged)

        WorkflowAPIFacade.instance().case_loaded.connect(self._caseLoaded)
        WorkflowAPIFacade.instance().case_cleared.connect(self._clear)
        WorkflowAPIFacade.instance().result_cleared.connect(self._clear)

    def _disconnectSignalsSlots(self):
        self._solverInfoManager.residualsUpdated.disconnect(self._updated)
        self._solverInfoManager.flushed.disconnect(self._flushed)

        self._project.projectClosed.disconnect(self._projectClosed)
        self._project.solverStatusChanged.disconnect(self._solverStatusChanged)

        WorkflowAPIFacade.instance().case_loaded.disconnect(self._caseLoaded)
        WorkflowAPIFacade.instance().case_cleared.disconnect(self._clear)
        WorkflowAPIFacade.instance().result_cleared.disconnect(self._clear)

    def startDrawing(self):
        self._solverInfoManager.startCollecting(Path(WorkflowAPIFacade.caseRoot()).resolve(), coredb.CoreDB().getRegions())

    def stopDrawing(self):
        self._solverInfoManager.stopCollecting()

    def loadExistingDrawing(self):
        case_root = WorkflowAPIFacade.caseRoot()
        if not case_root:
            return

        data = readExistingResiduals(Path(case_root).resolve(), coredb.CoreDB().getRegions())
        if data is None or data.empty:
            return

        self._chart.dataUpdated(data)
        self._chart.fitChart()

    @qasync.asyncSlot()
    async def _caseLoaded(self):
        self._chart.clear()
        if WorkflowAPIFacade.instance().is_solver_running():
            self.startDrawing()
        elif WorkflowAPIFacade.instance().is_solver_ended():
            self.loadExistingDrawing()

    def _clear(self):
        self._chart.clear()

    def _projectClosed(self):
        self.stopDrawing()

    @qasync.asyncSlot()
    async def _solverStatusChanged(self, status, name, liveStatusChanged):
        if status == SolverStatus.NONE:
            self._chart.clear()
        elif status == SolverStatus.RUNNING:
            self.startDrawing()
        else:
            self.stopDrawing()
            if status in (SolverStatus.ENDED, SolverStatus.ERROR):
                await asyncio.sleep(0.3)
                self.loadExistingDrawing()

    def _updated(self, data: pd.DataFrame):
        self._chart.dataUpdated(data)

    def _flushed(self):
        self._chart.fitChart()

    def closeEvent(self, event):
        self._disconnectSignalsSlots()

        super().closeEvent(event)


class ChartDock(CDockWidget):
    def __init__(self):
        super().__init__(self._title())
        self.setObjectName('regionC.residuals')

        self._widget = ChartView()
        self.setWidget(self._widget)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.setWindowTitle(self._title())

        super().changeEvent(event)

    def _title(self):
        return QCoreApplication.translate('ChartDock', 'Residuals')
