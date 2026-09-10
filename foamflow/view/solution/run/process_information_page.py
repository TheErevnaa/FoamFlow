#!/usr/bin/env python
# -*- coding: utf-8 -*-

import ctypes
from pathlib import Path
import platform
import time
import qasync
import logging
from enum import Enum, auto

import pandas as pd
import re

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton, QTableWidgetItem


from app_properties import flowAppProperties
from widgets.async_message_box import AsyncMessageBox
from widgets.list_table import ListItem
from widgets.progress_dialog import ProgressDialog

from foamflow.case_manager import BatchCase
from foamflow.coredb import coredb
from foamflow.coredb.project import Project, SolverStatus
from foamflow.openfoam.case_generator import CanceledException
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.services.run_modes import RunMode
from foamflow.openfoam.solver import SolverNotFound
from foamflow.view.widgets.content_page import ContentPage
from .batch_case_list import BatchCaseList
from .batch_cases_import_dialog import BatchCasesImportDialog
from .doe_dialog import DoEDialog
from .process_information_page_ui import Ui_ProcessInformationPage
from .user_parameters_dialog import UserParametersDialog

from foamflow.services.workflow_api_facade import WorkflowAPIFacade


logger = logging.getLogger(__name__)

SOLVER_CHECK_INTERVAL = 3000


class RunningMode(Enum):
    LIVE_RUNNING_MODE = auto()
    BATCH_RUNNING_MODE = auto()


class ProcessInformationPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_ProcessInformationPage()
        self._ui.setupUi(self)

        self._batchCaseList = BatchCaseList(self, self._ui.batchCaseList)

        self._project = Project.instance()

        self._stopDialog = None
        self._dialog = None

        self._runningMode = None
        self._userParameters = None

        self._facade = WorkflowAPIFacade.instance()

        self._ui.calculation.setMinimumWidth(self.parent().width() - 30)
        self._ui.generateAndRun.setDefault(True)

        # Dynamically create and place status table
        from PySide6.QtWidgets import QTableWidget, QAbstractItemView, QHeaderView
        self.statusTable = QTableWidget()
        self.statusTable.setColumnCount(3)
        self.statusTable.setHorizontalHeaderLabels(["Item", "Status", "Details"])
        self.statusTable.horizontalHeader().setStretchLastSection(True)
        self.statusTable.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.statusTable.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.statusTable.setMinimumHeight(180)
        self._ui.verticalLayout_9.insertWidget(1, self.statusTable)

        # Configuration tools remain available below the three declarative run actions.
        self.btn_generate_config = QPushButton(self._ui.groupBox_3)
        self.btn_generate_config.setObjectName('btn_generate_config')
        self.btn_generate_config.setText("Generate Config")
        self.btn_generate_config.setMinimumSize(QSize(0, 40))
        
        self.btn_open_edit_base = QPushButton(self._ui.groupBox_3)
        self.btn_open_edit_base.setObjectName('btn_open_edit_base')
        self.btn_open_edit_base.setText("Open / Edit Base Config")
        self.btn_open_edit_base.setMinimumSize(QSize(0, 40))
        
        self.btn_validate_config = QPushButton(self._ui.groupBox_3)
        self.btn_validate_config.setObjectName('btn_validate_config')
        self.btn_validate_config.setText("Validate Config")
        self.btn_validate_config.setMinimumSize(QSize(0, 40))
        
        # Insert buttons into the UI layout
        self._ui.verticalLayout_6.addWidget(self.btn_generate_config)
        self._ui.verticalLayout_6.addWidget(self.btn_open_edit_base)
        self._ui.verticalLayout_6.addWidget(self.btn_validate_config)

        self._connectSignalsSlots()

        self._setRunningMode(RunningMode.LIVE_RUNNING_MODE)

    def showEvent(self, ev):
        if not ev.spontaneous():
            self._load()

        return super().showEvent(ev)

    def _load(self):
        self._batchCaseList.clear()
        self._batchCaseList.load()
        name = self._facade.get_current_case_name()
        if name:
            self._batchCaseList.setCurrentCase(name)

        self._statusChanged(self._facade.get_case_status(), None, False)
        self._updateUserParameters()
        self._updateStatusTable()


    def _connectSignalsSlots(self):
        self._ui.generateAndRun.clicked.connect(self._startCalculationClicked)
        self._ui.startBatchCalculation.clicked.connect(self._startCalculationClicked)
        self._ui.runSolverOnly.clicked.connect(self._runSolverOnlyClicked)
        self._ui.continueFromLatest.clicked.connect(self._continueSimulationClicked)
        self._ui.cancelCalculation.clicked.connect(self._cancelCalculationClicked)
        self._ui.saveAndStopCalculation.clicked.connect(self._saveAndStopCalculationClicked)
        self._ui.userParametersGroup.toggled.connect(self._toggleUserParameters)
        self._ui.editUserParametrer.clicked.connect(self._editUserParameters)
        self._ui.toLiveMode.clicked.connect(self._toLiveMode)
        self._ui.toBatchMode.clicked.connect(self._toBatchMode)
        self._ui.generateSamples.clicked.connect(self._openDoEDialog)
        self._ui.exportBatchCase.clicked.connect(self._openExportDialog)
        self._ui.importBatchCases.clicked.connect(self._openImportDialog)

        self.btn_generate_config.clicked.connect(self._generateConfigClicked)
        self.btn_open_edit_base.clicked.connect(self._openEditBaseClicked)
        self.btn_validate_config.clicked.connect(self._validateConfigClicked)

        self._project.solverStatusChanged.connect(self._statusChanged)
        self._facade.case_loaded.connect(self._caseLoaded)

    def _disconnectSignalsSlots(self):
        try:
            self._ui.runSolverOnly.clicked.disconnect(self._runSolverOnlyClicked)
            self._ui.continueFromLatest.clicked.disconnect(self._continueSimulationClicked)
            self.btn_generate_config.clicked.disconnect(self._generateConfigClicked)
            self.btn_open_edit_base.clicked.disconnect(self._openEditBaseClicked)
            self.btn_validate_config.clicked.disconnect(self._validateConfigClicked)
        except Exception as e:
            logger.debug('Failed to disconnect configuration buttons signals: %s', e)
        self._project.solverStatusChanged.disconnect(self._statusChanged)
        self._facade.case_loaded.disconnect(self._caseLoaded)

    def _setRunningMode(self, mode):
        if mode == RunningMode.LIVE_RUNNING_MODE:
            self._ui.generateAndRun.show()
            self._ui.runSolverOnly.show()
            self._ui.continueFromLatest.show()
            self._ui.runSolverOnlyFootnote.show()
            self._ui.batchCases.hide()
            self._ui.toBatchMode.show()
            self._ui.toLiveMode.hide()

        else:
            self._ui.generateAndRun.hide()
            self._ui.runSolverOnly.hide()
            self._ui.continueFromLatest.hide()
            self._ui.runSolverOnlyFootnote.hide()
            self._ui.batchCases.show()
            self._ui.toBatchMode.hide()
            self._ui.toLiveMode.show()

        self._runningMode = mode

    @qasync.asyncSlot()
    async def _startCalculationClicked(self):
        if not await self._ensureProjectSaved():
            return

        if self._runningMode == RunningMode.LIVE_RUNNING_MODE:
            if not await self._confirmFreshRunRisks():
                return

        progressDialog = ProgressDialog(self, self.tr('Calculation Run.'), cancelable=True)
        self._facade.progress.connect(progressDialog.setLabelText)
        progressDialog.cancelClicked.connect(self._facade.cancel_operation)
        progressDialog.open()

        try:
            if self._runningMode == RunningMode.LIVE_RUNNING_MODE:
                res = await self._facade.run_solver(RunMode.GENERATE_AND_RUN)
            else:
                cases = self._batchCaseList.batchSchedule()
                if not cases:
                    await AsyncMessageBox().information(self, self.tr('Batch Calculation'),
                                                        self.tr('No case is scheduled.'))
                    return
                res = await self._facade.run_batch(
                    [BatchCase(name, parameters) for name, parameters in cases])

            if res.success:
                progressDialog.finish(self.tr('Calculation started'))
            else:
                progressDialog.finish(res.message)
        except SolverNotFound as e:
            progressDialog.finish(self.tr('Case generating fail. - ') + str(e))
        except CanceledException:
            progressDialog.finish(self.tr('Calculation cancelled'))
        except RuntimeError as r:
            progressDialog.finish(str(r))
        finally:
            try:
                self._facade.progress.disconnect(progressDialog.setLabelText)
            except Exception as e:
                logger.debug('Failed to disconnect progress dialog: %s', e)
            self._updateStatusTable()

    async def _ensureProjectSaved(self) -> bool:
        project = Project.instance()
        if not project.isTempProject:
            return True

        from PySide6.QtWidgets import QApplication, QMessageBox
        result = await AsyncMessageBox().question(
            self,
            self.tr('Save Required'),
            self.tr(
                'The project must be saved before running the solver.\n'
                'Would you like to save now?'
            ),
            QMessageBox.Yes | QMessageBox.Cancel
        )
        if result != QMessageBox.Yes:
            return False

        main_window = QApplication.activeWindow()
        if main_window and hasattr(main_window, '_saveProjectAs'):
            return bool(await main_window._saveProjectAs())
        return False

    @qasync.asyncSlot()
    async def _continueSimulationClicked(self):
        if not self._facade.has_restart_time():
            await AsyncMessageBox().information(
                self,
                self.tr("Continue Simulation"),
                self.tr("No restartable solver time is available."))
            return
        if not await self._ensureProjectSaved():
            return
        if not await self._confirmContinueWithInitialFieldEdits():
            return

        progressDialog = ProgressDialog(self, self.tr('Continue Simulation.'), cancelable=True)
        self._facade.progress.connect(progressDialog.setLabelText)
        progressDialog.cancelClicked.connect(self._facade.cancel_operation)
        progressDialog.open()

        try:
            res = await self._facade.run_solver(RunMode.CONTINUE_LATEST)
            if res.success:
                progressDialog.finish(self.tr('Calculation started'))
            else:
                progressDialog.finish(res.message)
        except SolverNotFound as e:
            progressDialog.finish(self.tr('Case run failed. - ') + str(e))
        except CanceledException:
            progressDialog.finish(self.tr('Calculation cancelled'))
        except RuntimeError as r:
            progressDialog.finish(str(r))
        finally:
            try:
                self._facade.progress.disconnect(progressDialog.setLabelText)
            except Exception as e:
                logger.debug('Failed to disconnect progress dialog: %s', e)
            self._updateStatusTable()

    async def _confirmFreshRunRisks(self) -> bool:
        """Confirm the two destructive risks that remain for a fresh run."""
        self._facade.detect_manual_edits()
        if self._facade.has_manual_edits():
            result = await AsyncMessageBox().question(
                self, self.tr("Overwrite Manual Edits?"),
                self.tr("External manual edits have been detected or approved.\n"
                        "Generate & Run will overwrite these changes. Continue?"),
                QMessageBox.Yes | QMessageBox.No)
            if result != QMessageBox.Yes:
                return False
        times = self._facade.existing_result_times()
        if not times:
            return True
        box = QMessageBox(self)
        box.setWindowTitle(self.tr("Existing Results Detected"))
        box.setText(self.tr(
            f"Existing result times: {', '.join(times)}\n"
            f"This fresh run starts at {self._facade.generated_start_time()}. "
            "Matching times may be overwritten, and later old results may remain "
            "if the new run ends early.\n\nContinue?"))
        start_button = box.addButton(
            self.tr("Start Fresh Run"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(start_button)
        box.exec()
        return box.clickedButton() is start_button

    async def _confirmContinueWithInitialFieldEdits(self) -> bool:
        """Explain why edits confined to 0/ do not affect continuation."""
        edits = self._facade.detect_manual_edits()
        classified = tuple(getattr(edits, "classified", ()))
        changed_initial = [
            item.path for item in classified
            if item.path == "0" or item.path.startswith("0/")
        ]
        if not changed_initial or len(changed_initial) != len(classified):
            return True
        answer = await AsyncMessageBox().question(
            self, self.tr("Initial-Field Edits Detected"),
            self.tr("Your changes to initial fields (0/) do not affect a continued run; "
                    "they apply only when starting from time 0.\n\n"
                    f"Edited files: {', '.join(changed_initial)}\n\nContinue anyway?"),
            QMessageBox.Yes | QMessageBox.Cancel)
        return answer == QMessageBox.Yes

    @qasync.asyncSlot()
    async def _runSolverOnlyClicked(self):
        if not await self._ensureProjectSaved():
            return
        progress = ProgressDialog(self, self.tr("Run Existing OpenFOAM Case"), cancelable=True)
        self._facade.progress.connect(progress.setLabelText)
        progress.cancelClicked.connect(self._facade.cancel_operation)
        progress.open()
        try:
            result = await self._facade.run_solver(RunMode.RUN_EXISTING_CASE)
            progress.finish(self.tr("Calculation started") if result.success else result.message)
        finally:
            try:
                self._facade.progress.disconnect(progress.setLabelText)
            except Exception:
                logger.debug("Failed to disconnect Run Solver Only progress", exc_info=True)
            self._updateStatusTable()

    @qasync.asyncSlot()
    async def _cancelCalculationClicked(self):
        await self._facade.stop_solver(write_now=False)

        if self._runningMode == RunningMode.BATCH_RUNNING_MODE:
            self._facade.stop_batch_run()

        self._waitingStop()

    @qasync.asyncSlot()
    async def _saveAndStopCalculationClicked(self):
        await self._facade.stop_solver(write_now=True)

        if self._runningMode == RunningMode.BATCH_RUNNING_MODE:
            self._facade.stop_batch_run()

        self._waitingStop()

    def _waitingStop(self):
        self._stopDialog = ProgressDialog(self, self.tr('Calculation Canceling'))
        self._stopDialog.open()

        self._stopDialog.setLabelText(
            self.tr('Waiting for the solver to stop after final calculation. You can "Force Stop",\n'
                    'yet it could corrupt the final iteration result.'))
        self._stopDialog.showCancelButton(self.tr('Force Stop'))
        self._stopDialog.cancelClicked.connect(self._forceStop)

    def _forceStop(self):
        self._facade.force_kill_solver()

    def _toggleUserParameters(self, checked):
        self._ui.userParameters.setVisible(checked)

    def _editUserParameters(self):
        self._dialog = UserParametersDialog(self, self._userParameters)
        self._dialog.accepted.connect(self._updateUserParameters)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _toLiveMode(self):
        self._setRunningMode(RunningMode.LIVE_RUNNING_MODE)

        progressDialog = ProgressDialog(self, self.tr('Case Loading'))
        progressDialog.setLabelText(self.tr('Loading Live Case...'))
        progressDialog.open()

        await self._facade.load_live_case()

        progressDialog.close()

    @qasync.asyncSlot()
    async def _toBatchMode(self):
        if platform.system() == 'Windows' and not ctypes.windll.shell32.IsUserAnAdmin():
            # Symbolic link requires administrator permission on Windows platform
            await AsyncMessageBox().warning(
                self, self.tr('Permission Error'),
                self.tr('Run {0} as administrator to enter batch mode').format(flowAppProperties.fullName))
            return

        self._setRunningMode(RunningMode.BATCH_RUNNING_MODE)

    @qasync.asyncSlot()
    async def _openDoEDialog(self):
        if not self._userParameters:
            await AsyncMessageBox().information(self, self.tr('Generate Samples'),
                                                self.tr('No batch parameter is defined.'))
            return

        maxDoeIndex = -1
        if self._batchCaseList is not None:
            for name in self._batchCaseList._cases.keys():
                m = re.match(r"case_(\d+)$", str(name))
                if not m:
                    continue
                idx = int(m.group(1))
                if idx > maxDoeIndex:
                    maxDoeIndex = idx

        self._dialog = DoEDialog(self, self._userParameters, maxDoeIndex)
        self._dialog.samplesGenerated.connect(self._onSamplesGenerated)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _openExportDialog(self):
        if not self._userParameters:
            await AsyncMessageBox().information(
                self, self.tr('Export Batch Cases'), self.tr('No batch parameter is defined.'))
            return

        self._dialog = QFileDialog(self, self.tr('Export Batch Parameters'), '', self.tr('Excel (*.xlsx);; CSV (*.csv)'))
        self._dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        self._dialog.fileSelected.connect(self._exportBatchCase)
        self._dialog.open()

    def _openImportDialog(self):
        self._dialog = BatchCasesImportDialog(self, self._batchCaseList.parameters())
        self._dialog.accepted.connect(self._importBatchCase)
        self._dialog.open()

    @qasync.asyncSlot()
    async def _statusChanged(self, status, name=None, liveStatusChanged=False):
        if self._runningMode == RunningMode.BATCH_RUNNING_MODE:
            self._batchCaseList.updateStatus(status, name)
        else:
            self._updateStatus(status)

    def _updateStatus(self, status):
        if status == SolverStatus.WAITING:
            text = self.tr('Waiting')
        elif status == SolverStatus.RUNNING:
            text = self.tr('Running')
        else:
            text = self.tr('Not Running')
            if self._stopDialog is not None:
                self._stopDialog.close()
                self._stopDialog = None

        process = self._facade.get_solver_process()
        if process:
            pid = str(process.pid)
            createTime = time.strftime("%Y-%m-%d, %H:%M:%S", time.localtime(process.startTime))
        else:
            pid = '-'
            createTime = '-'

        self._ui.id.setText(pid)
        self._ui.createTime.setText(createTime)
        self._ui.status.setText(text)

        if status == SolverStatus.WAITING or status == SolverStatus.RUNNING:
            for button in (self._ui.generateAndRun, self._ui.runSolverOnly,
                           self._ui.continueFromLatest,
                           self._ui.startBatchCalculation):
                button.setEnabled(False)
                button.setToolTip(self.tr("A solver process is currently active."))
            self._ui.cancelCalculation.show()
            self._ui.saveAndStopCalculation.setEnabled(True)
            self._ui.userParametersGroup.setDisabled(True)
            self._ui.batchCases.setDisabled(True)
            self._ui.runningMode.setDisabled(True)
        else:
            self._ui.cancelCalculation.hide()
            self._ui.saveAndStopCalculation.setDisabled(True)
            self._ui.userParametersGroup.setEnabled(True)
            self._ui.batchCases.setEnabled(True)
            self._ui.runningMode.setEnabled(True)

            enabled, tooltip = self._startCalculationAvailability()
            self._ui.generateAndRun.setEnabled(enabled)
            self._ui.generateAndRun.setToolTip(tooltip)
            self._ui.startBatchCalculation.setEnabled(enabled)
            self._ui.startBatchCalculation.setToolTip(tooltip)

            existing_enabled = self._facade.has_existing_case_files()
            self._ui.runSolverOnly.setEnabled(existing_enabled)
            self._ui.runSolverOnly.setToolTip(
                "" if existing_enabled else self.tr(
                    "No existing system/controlDict and constant/ case files were found."))

            continue_enabled, continue_tooltip = self._continueSimulationAvailability()
            self._ui.continueFromLatest.setEnabled(continue_enabled)
            self._ui.continueFromLatest.setToolTip(continue_tooltip)
        self._updateStatusTable()

    def _startCalculationAvailability(self) -> tuple[bool, str]:
        try:
            from foamflow.openfoam.solver import findSolver
            from foamflow.openfoam.capability_registry import CapabilityRegistry, ImplementationLevel
            solver_cmd = findSolver()
            family_info = CapabilityRegistry.instance().get_family(solver_cmd.physics_family)
            if family_info and isinstance(family_info.status, ImplementationLevel):
                if family_info.status not in (ImplementationLevel.L5_PARITY_CANDIDATE,
                                              ImplementationLevel.L6_PARITY_COMPLETE):
                    return False, self.tr("The selected solver family is not runnable yet.")
        except Exception:
            logger.exception('Failed to check solver capability for start button')
            return False, self.tr("Could not resolve a runnable solver for this setup.")

        run_gate = self._facade.can_run()
        if run_gate.success:
            return True, ""

        # An invalid or missing existing config should not trap the user: if the
        # GUI and mesh are complete, Start can regenerate the config and run.
        gen_gate = self._facade.can_generate_config()
        if gen_gate.success:
            return True, self.tr(run_gate.message)

        return False, self.tr(gen_gate.message or run_gate.message)

    def _continueSimulationAvailability(self) -> tuple[bool, str]:
        if self._runningMode != RunningMode.LIVE_RUNNING_MODE:
            return False, ""
        if not self._facade.has_restart_time():
            return False, self.tr("No saved solver time is available to continue from.")
        return True, self.tr(f"Continue from time {self._facade.get_latest_time()}.")


    @qasync.asyncSlot()
    async def _caseLoaded(self, name):
        self._batchCaseList.setCurrentCase(name)

    def _updateUserParameters(self):
        self._userParameters = coredb.CoreDB().getBatchParameters()

        self._ui.userParameterList.clear()
        for name, data in self._userParameters.items():
            self._ui.userParameterList.addItem(ListItem(name, [f'{name} ({data["usages"]})', data['value']]))

    def _onSamplesGenerated(self, df):
        if self._dialog.isClearChecked():
            self._batchCaseList.clear()

        self._batchCaseList.importFromDataFrame(df)

    def _exportBatchCase(self, file):
        df = self._batchCaseList.exportAsDataFrame()
        if df.empty:
            columns = ['Case Name'] + list(self._userParameters.keys())
            df = pd.DataFrame(columns=columns)
            df.set_index(columns[0], inplace=True)

        if file.endswith('xlsx'):
            df.to_excel(file, index_label='Case Name')
        else:
            df.to_csv(file, sep=',', index_label='Case Name')

    @qasync.asyncSlot()
    async def _importBatchCase(self):
        if self._dialog.isClearChecked():
            self._batchCaseList.clear()

        await self._facade.load_live_case()

        self._batchCaseList.importFromDataFrame(self._dialog.cases())

    def closeEvent(self, event):
        self._disconnectSignalsSlots()
        self._batchCaseList.close()

        super().closeEvent(event)

    @qasync.asyncSlot()
    async def _generateConfigClicked(self):
        check = self._facade.can_generate_config()
        if not check.success:
            await AsyncMessageBox().information(self, self.tr("Generate Config"), self.tr(check.message))
            return

        if self._facade.has_manual_edits():
            from PySide6.QtWidgets import QMessageBox
            result = await AsyncMessageBox().question(
                self,
                self.tr("Overwrite Manual Edits?"),
                self.tr("External manual edits have been detected or approved.\n"
                       "Regenerating the configuration from the GUI will overwrite these changes.\n"
                       "Do you want to proceed?"),
                QMessageBox.Yes | QMessageBox.No
            )
            if result != QMessageBox.Yes:
                return

        progressDialog = ProgressDialog(self, self.tr("Config Generation"))
        progressDialog.setLabelText(self.tr("Generating canonical OpenFOAM 13 configuration..."))
        progressDialog.open()

        try:
            res = await self._facade.generate_config(force=True)
            if res.success:
                progressDialog.finish(self.tr("Configuration generated successfully."))
            else:
                progressDialog.finish(self.tr("Config generation failed:\n") + str(res.message))
        finally:
            self._updateStatusTable()

    @qasync.asyncSlot()
    async def _validateConfigClicked(self):
        check = self._facade.can_validate_config()
        if not check.success:
            await AsyncMessageBox().information(self, self.tr("Validate Config"), self.tr(check.message))
            return

        progressDialog = ProgressDialog(self, self.tr("Validate Config"))
        progressDialog.setLabelText(self.tr("Validating configuration..."))
        progressDialog.open()

        try:
            res = await self._facade.validate_config(level=2)
            if res.success:
                progressDialog.finish(self.tr(res.message))
            else:
                errors = "\n".join(res.errors) if res.errors else res.message
                progressDialog.finish(self.tr("Validation failed:\n") + errors)
        finally:
            self._updateStatusTable()

    def _openEditBaseClicked(self):
        res = self._facade.open_base_config_folder()
        if not res.success:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, self.tr("Open Edit Base Config"), self.tr(res.message))

    def _updateStatusTable(self):
        self.statusTable.setSortingEnabled(False)
        rows = self._facade.get_status_rows()
        self.statusTable.setRowCount(len(rows))
        for idx, row in enumerate(rows):
            status_str = row.status.value if hasattr(row.status, 'value') else str(row.status)
            self.statusTable.setItem(idx, 0, QTableWidgetItem(row.item))
            self.statusTable.setItem(idx, 1, QTableWidgetItem(status_str))
            self.statusTable.setItem(idx, 2, QTableWidgetItem(row.details))
