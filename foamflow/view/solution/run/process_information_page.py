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
from widgets.async_message_box import AsyncMessageBox, showWarning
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

from foamflow.commands.run import rules as _run  # S4-7: the Run page's rules (family run)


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

        # UI2: the panel is a fixed 420 px; the page is fitted in _fit420 (no width from the parent)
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
        self._fit420()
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
                res = await _run.start_fresh(self._facade)  # confirmed above (P-A5D-2); run.generate_and_run
            else:
                cases = self._batchCaseList.batchSchedule()
                if not cases:
                    await AsyncMessageBox().information(self, self.tr('Batch Calculation'),
                                                        self.tr('No case is scheduled.'))
                    return
                res = await _run.start_batch(  # run.batch.start
                    self._facade, cases)

            if res.success and self._runningMode == RunningMode.LIVE_RUNNING_MODE:
                progressDialog.finish(self.tr('Calculation started'))
            else:
                # A3-04: run_batch returns when the whole batch has ended.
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
            if self._runningMode == RunningMode.BATCH_RUNNING_MODE:
                self._updateStatus(self._facade.get_case_status())   # A3-04: the batch is over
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
        if not _run.continue_plan_restart(self._facade):  # run.continue (no_restart_time)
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
            res = await _run.continue_latest(self._facade)  # run.continue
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
        if await _detectManualEditsOffThread(self, self._facade.detect_manual_edits) is _PAGE_GONE: return False  # noqa: E701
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
            "Existing result times: {0}\n"
            "This fresh run starts at {1}. "
            "Matching times may be overwritten, and later old results may remain "
            "if the new run ends early.\n\nContinue?").format(', '.join(times), self._facade.generated_start_time()))
        start_button = box.addButton(
            self.tr("Start Fresh Run"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(start_button)
        clicked = await _awaitCustomButtonBox(box)  # AG SO-2: no nested exec()
        return clicked is start_button

    async def _confirmContinueWithInitialFieldEdits(self) -> bool:
        """Explain why edits confined to 0/ do not affect continuation."""
        if (edits := await _detectManualEditsOffThread(self, self._facade.detect_manual_edits)) is _PAGE_GONE: return False  # noqa: E701
        # S4-7: the rule of run.continue.plan -- the question is asked only
        # when every manual edit is under 0/ (initial fields); any other edit
        # does apply to a continued run.
        changed_initial = _run.initial_field_edits(edits)

        if not changed_initial:
            return True
        answer = await AsyncMessageBox().question(
            self, self.tr("Initial-Field Edits Detected"),
            self.tr("Your changes to initial fields (0/) do not affect a continued run; "
                    "they apply only when starting from time 0.\n\n"
                    "Edited files: {0}\n\nContinue anyway?").format(', '.join(changed_initial)),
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
            result = await _run.run_existing(self._facade)  # run.existing_case
            progress.finish(self.tr("Calculation started") if result.success else result.message)
        finally:
            try:
                self._facade.progress.disconnect(progress.setLabelText)
            except Exception:
                logger.debug("Failed to disconnect Run Solver Only progress", exc_info=True)
            self._updateStatusTable()

    @qasync.asyncSlot()
    async def _cancelCalculationClicked(self):
        if not await self._requestStop(write_now=False):
            return

        if self._runningMode == RunningMode.BATCH_RUNNING_MODE:
            showWarning(self, self.tr('Stop'), _run.stop_batch(self._facade))  # FA-A64-7

        self._waitingStop()

    @qasync.asyncSlot()
    async def _saveAndStopCalculationClicked(self):
        if not await self._requestStop(write_now=True):
            return

        if self._runningMode == RunningMode.BATCH_RUNNING_MODE:
            showWarning(self, self.tr('Stop'), _run.stop_batch(self._facade))  # FA-A64-7

        self._waitingStop()

    async def _requestStop(self, write_now: bool) -> bool:
        """Ask the solver to stop; False (and a message) when the request
        could not be written (A3 P3: no waiting dialog for a stop never sent)."""
        try:
            await _run.request_stop(self._facade, write_now)  # run.stop
        except Exception as e:
            logger.warning('Stop request failed', exc_info=True)
            await AsyncMessageBox().warning(
                self, self.tr('Stop Calculation'), self.tr('Could not stop the solver: {0}').format(e))
            return False
        return True

    def _waitingStop(self):
        self._stopDialog = ProgressDialog(self, self.tr('Calculation Canceling'))
        self._stopDialog.open()

        self._stopDialog.setLabelText(
            self.tr('Waiting for the solver to stop after final calculation. You can "Force Stop",\n'
                    'yet it could corrupt the final iteration result.'))
        self._stopDialog.showCancelButton(self.tr('Force Stop'))
        self._stopDialog.cancelClicked.connect(self._forceStop)

    def _forceStop(self):
        _forceStopOffGuiThread(self)  # AG SO-3: kill in a worker, state on the GUI thread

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

        try:
            await self._facade.load_live_case()
        finally:
            progressDialog.close()   # FF-0846: closed on a failed load too

    @qasync.asyncSlot()
    async def _toBatchMode(self):
        allowed, message = _run.batch_mode_permission()  # run.batch_mode.check
        if not allowed:  # Symbolic link requires administrator permission on Windows platform
            await AsyncMessageBox().warning(
                self, self.tr('Permission Error'),
                self.tr(message).format(flowAppProperties.fullName))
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
            # the next sample names continue after the largest case_<n> of the
            # list (foamflow/commands/run/rules.max_doe_index); names that are
            # not case_<n> do not count
            maxDoeIndex = _run.max_doe_index(self._batchCaseList._cases.keys())
            #
            #
            #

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
            # A3-04: show Stop for the whole batch, not only for live runs.
            # Between two cases the batch is still running.
            self._updateStatus(SolverStatus.RUNNING if self._facade.is_workflow_busy else status)
        else:
            self._updateStatus(status)

    def _updateStatus(self, status):
        # S4-7: the rules of run.page.status (foamflow/commands/run/rules.py):
        # Waiting / Running while the solver waits or runs, else Not Running
        # (and the stop dialog closes).
        text = self.tr(_run.status_text(status))
        if not _run.is_active(status):
            if self._stopDialog is not None:
                self._stopDialog.close()
                self._stopDialog = None

        # the live solver process: its id and start time, '-' when none
        pid, createTime = _run.process_info(self._facade)
        #
        #
        #
        #
        #
        #

        self._ui.id.setText(pid)
        self._ui.createTime.setText(createTime)
        self._ui.status.setText(text)

        if _run.is_active(status):
            for button in (self._ui.generateAndRun, self._ui.runSolverOnly,
                           self._ui.continueFromLatest,
                           self._ui.startBatchCalculation, self.btn_generate_config):  # FA-A41-2
                button.setEnabled(False)
                button.setToolTip(self.tr(_run.SOLVER_ACTIVE))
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
            self._ui.runningMode.setEnabled(True); self.btn_generate_config.setEnabled(True); self.btn_generate_config.setToolTip('')

            enabled, tooltip = self._startCalculationAvailability()
            self._ui.generateAndRun.setEnabled(enabled)
            self._ui.generateAndRun.setToolTip(tooltip)
            self._ui.startBatchCalculation.setEnabled(enabled)
            self._ui.startBatchCalculation.setToolTip(tooltip)

            existing_enabled, existing_tooltip = _run.existing_case_availability(self._facade)
            self._ui.runSolverOnly.setEnabled(existing_enabled)
            self._ui.runSolverOnly.setToolTip(
                "" if existing_enabled else self.tr(
                    existing_tooltip))

            continue_enabled, continue_tooltip = self._continueSimulationAvailability()
            self._ui.continueFromLatest.setEnabled(continue_enabled)
            self._ui.continueFromLatest.setToolTip(continue_tooltip)
        self._updateStatusTable()

    def _startCalculationAvailability(self) -> tuple[bool, str]:
        """Generate & Run and Start Batch Calculation: ``(enabled, tooltip)``.

        S4-7: the rule is ``foamflow.commands.run.rules.start_availability``,
        shared with the operation ``run.page.status``. In order:

        1. the solver for this setup must resolve ("Could not resolve a
           runnable solver for this setup.");
        2. its physics family must be runnable, implementation level L5 or
           L6 ("The selected solver family is not runnable yet.");
        3. the run gate (``can_run``) passing enables the start (no tooltip);
        4. else the generation gate (``can_generate_config``) passing enables
           it, the run gate's message as the tooltip;
        5. else it is refused with the generation gate's message (or, when
           that has none, the run gate's).
        """
        enabled, text = _run.start_availability(self._facade)
        #
        # An invalid or missing existing config should not trap the user: if the
        # GUI and mesh are complete, Start can regenerate the config and run.
        #
        #
        #
        return enabled, self.tr(text)
        #

    def _continueSimulationAvailability(self) -> tuple[bool, str]:
        # S4-7: rules.continue_availability (live mode only; a restart time)
        enabled, text = _run.continue_availability(
            self._facade, self._runningMode == RunningMode.LIVE_RUNNING_MODE)
        #
        return enabled, self.tr(text)


    @qasync.asyncSlot()
    async def _caseLoaded(self, name):
        self._batchCaseList.setCurrentCase(name)

    def _updateUserParameters(self):
        self._userParameters = _run.user_parameters()

        self._ui.userParameterList.clear()
        for name, data in self._userParameters.items():
            item = ListItem(name, [f'{name} ({data["usages"]})', data['value']])
            for label in item.widgets():
                label.setWordWrap(True)
                label.setMinimumWidth(0)
                label.setToolTip(label.text())
            self._ui.userParameterList.addItem(item)

    @qasync.asyncSlot()
    async def _onSamplesGenerated(self, df):
        # AJ BA P2-01: validate and plan the whole import before the list changes
        from .batch_import_plan import importBatchCases
        await importBatchCases(self, self._batchCaseList, df, self._dialog.isClearChecked(), design=_ak_fu2_designOf(self._dialog, df))

    def _exportBatchCase(self, file):
        # S4-7: the rule of run.batch.export (rules.write_batch_table): an
        # empty table is written with the parameter names as its columns;
        # .xlsx writes Excel, any other name CSV, the index labelled
        # 'Case Name'.
        _run.write_batch_table(self._batchCaseList.exportAsDataFrame(),
                               list(self._userParameters.keys()), file)
        #
        #
        #
        #

    @qasync.asyncSlot()
    async def _importBatchCase(self):
        # AJ BA P0-02 / P2-01: validate, confirm replacements, then commit; the list
        # is kept on any refusal or failure
        from .batch_import_plan import importBatchCases
        await importBatchCases(self, self._batchCaseList, self._dialog.cases(), self._dialog.isClearChecked(),
                               self._facade.load_live_case)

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

    def _fit420(self):
        """UI2 PKG-01/02/03: fit the fixed 420 px panel, with the shell's one scroll bar."""
        from PySide6.QtWidgets import QHBoxLayout, QSizePolicy
        from foamflow.view.solution.panel_fit import (
            ExpandTableButton, fitPanel, fitTable, inlineScrollArea)
        inlineScrollArea(self._ui)
        self._ui.calculation.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._ui.horizontalLayout_4.setStretch(0, 1)
        self._ui.horizontalLayout_4.setStretch(1, 0)
        # the footnote wraps under its option; Save and Stop is a two-line button
        self._ui.runSolverOnlyFootnote.setWordWrap(True)
        self._ui.runSolverOnlyFootnote.setMinimumWidth(0)
        self._ui.saveAndStopCalculation.setText(
            self.tr('Save and Stop') + chr(10) + self.tr('(after the current iteration)'))
        self._ui.saveAndStopCalculation.setToolTip(
            self.tr('Save and Stop Calculation: the calculation stops after finishing '
                    'the current iteration.'))
        self.statusTable.setObjectName('statusTable')
        fitTable(self.statusTable)
        self.expandStatusTable = ExpandTableButton(
            self.statusTable, self.tr('Item / Status / Details'), self)
        expandRow = QHBoxLayout()
        expandRow.addStretch(1)
        expandRow.addWidget(self.expandStatusTable)
        self._ui.verticalLayout_9.insertLayout(1, expandRow)
        fitPanel(self, self._ui)

    def _updateStatusTable(self):
        self.statusTable.setSortingEnabled(False)
        rows = _run.status_rows(self._facade)  # run.page.status rows
        self.statusTable.setRowCount(len(rows))
        for idx, row in enumerate(rows):
            #
            self.statusTable.setItem(idx, 0, QTableWidgetItem(row['item']))
            self.statusTable.setItem(idx, 1, QTableWidgetItem(row['status']))
            self.statusTable.setItem(idx, 2, QTableWidgetItem(row['details']))
        from foamflow.view.solution.panel_fit import sizeColumnsCapped
        sizeColumnsCapped(self.statusTable)

# --------------------------------------------------------------------------- #
# W4 BC (W4-BC-03): a solver run that failed compiling a coded boundary
# condition shows the wmake error line, not a generic "Not Running".
# EOF override; no line above moves.
# --------------------------------------------------------------------------- #
def _ff_bcx_compile_failure_lines(page):
    # S4-7: rules.compile_failure_lines (run.page.status compile_errors);
    # none in batch mode, none when the scan fails (the status line must
    # still update).
    return _run.compile_failure_lines(
        getattr(page, '_runningMode', None) == RunningMode.BATCH_RUNNING_MODE)
    #
    #
    #
    #
    #


_ff_bcx_update_status = ProcessInformationPage._updateStatus


def _ff_bcx_updateStatus(self, status):
    _ff_bcx_update_status(self, status)
    if status != SolverStatus.ERROR:
        self._ui.status.setToolTip('')
        return
    lines = _ff_bcx_compile_failure_lines(self)
    if lines:
        self._ui.status.setText(self.tr('Failed: boundary condition did not compile: {0}').format(lines[0]))
        self._ui.status.setToolTip('\n'.join(lines))


ProcessInformationPage._updateStatus = _ff_bcx_updateStatus


# ---- fx4 (P-FX4-1): a Yes to "Overwrite Manual Edits?" (and to Existing Results) is passed on to the run, which
# otherwise regenerated with force=False and stopped on REGEN_WARNING right after the user approved the overwrite.
_fx4_confirmFreshRunRisks = ProcessInformationPage._confirmFreshRunRisks


async def _fx4_confirmFreshRunRisksApproving(self) -> bool:
    ok = await _fx4_confirmFreshRunRisks(self)
    if ok and self._facade.has_manual_edits():
        self._facade.approve_regeneration_once()
    return ok


_fx4_confirmFreshRunRisksApproving.__wrapped__ = _fx4_confirmFreshRunRisks
ProcessInformationPage._confirmFreshRunRisks = _fx4_confirmFreshRunRisksApproving


# --------------------------------------------------------------------------- #
# GH S5 (FRZ-04): the manual-edit file pass runs in a worker thread.
# --------------------------------------------------------------------------- #
# Returned by _detectManualEditsOffThread when the page was deleted while the
# pass ran; the caller must stop without touching its widgets.
_PAGE_GONE = object()


async def _detectManualEditsOffThread(page, detect):
    """Run the manual-edit file pass in a worker thread.

    ``detect`` is the facade gateway; it does file work only on the case path
    (the CoreDB-reading state trace is deferred and flushed here, on the GUI
    thread). Passes for one page never overlap: a new request waits for the one
    in flight, then runs on the latest disk state. A busy cursor is the neutral
    state meanwhile. Returns _PAGE_GONE if the page was deleted during the pass.
    """
    import asyncio
    import shiboken6
    from PySide6.QtCore import QObject, Qt
    from PySide6.QtWidgets import QApplication
    lock = getattr(page, '_manualEditLock', None)
    if lock is None:
        lock = asyncio.Lock()
        page._manualEditLock = lock
    app = QApplication.instance()
    if app is not None:
        QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
    try:
        async with lock:
            result = await asyncio.to_thread(detect)
    finally:
        if app is not None:
            QApplication.restoreOverrideCursor()
    if isinstance(page, QObject) and not shiboken6.isValid(page):
        return _PAGE_GONE
    try:
        from foamflow.services.manual_edit_tracker import ManualEditTracker
        ManualEditTracker.flush_owed_trace()
    except Exception:
        logger.warning('Could not write the workflow state trace', exc_info=True)
    return result


# --------------------------------------------------------------------------- #
# AG SO-2: a hand-built QMessageBox (custom buttons) is opened non-blocking and
# its answer awaited, like AsyncMessageBox, instead of a nested box.exec() that
# pauses the qasync loop (and solver-end detection) inside an async slot.
# --------------------------------------------------------------------------- #
async def _awaitCustomButtonBox(box):
    """Open ``box`` application-modal and return the button it was closed with."""
    import asyncio
    from PySide6.QtCore import Qt
    future = asyncio.get_running_loop().create_future()

    def finished(_result):
        if not future.done():
            future.set_result(box.clickedButton())

    box.setWindowModality(Qt.WindowModality.ApplicationModal)
    box.finished.connect(finished)
    box.open()
    return await future


# --------------------------------------------------------------------------- #
# AG SO-3: Force Stop. The process kill blocks for seconds (WSL: wsl.exe
# 'kill; sleep 1; kill' with a 2 s timeout, then a 2 s wait for the bridge), so
# it runs in a worker thread; the STOPPED run state and run_state_changed are
# published back on the GUI thread, exactly as force_kill_solver publishes them
# after its kill. One stop in flight at a time: another click is ignored.
# --------------------------------------------------------------------------- #
def _forceStopOffGuiThread(page):
    task = getattr(page, '_forceStopTask', None)
    if task is not None and not task.done():
        logger.info('Force Stop already in progress; ignoring the repeat request')
        return
    from foamflow.core_utils import tasks
    page._forceStopTask = tasks.spawn(_forceStopRun(page), owner=tasks.PROJECT, name='force stop solver')


async def _forceStopRun(page):
    import asyncio
    from foamflow.services.workflow_state_service import RunState, WorkflowStateService
    facade = page._facade
    try:
        await _run.force_stop_kill(facade)  # S4-7: run.force_stop (the kill, in a worker thread)
    except Exception as e:
        logger.warning('Force Stop failed', exc_info=True)
        await AsyncMessageBox().warning(
            page, page.tr('Force Stop'), page.tr('Could not stop the solver: {0}').format(e))
        return
    _run.force_stop_publish(facade)  # STOPPED, on the GUI thread
    #


# --------------------------------------------------------------------------- #
# AK FU2: how a batch design was made (method, seed, samples) is stored with the
# batch table and shown on the batch page as one read-only line. EOF override;
# no line above moves.
# --------------------------------------------------------------------------- #
def _ak_fu2_designOf(dialog, df):
    """The record the DoE dialog built for the design just imported."""
    info = {}
    try:
        info = dialog.designInfo()
    except Exception:  # noqa: BLE001 -- fall back to the record on the frame
        logger.debug('DoE dialog gave no design record', exc_info=True)
    if not info:
        info = dict(getattr(df, 'attrs', {}).get('doe', {}) or {})
    return info or None


def _ak_fu2_showDesignRecord(self, record):
    from .batch_design_record import designLine
    label = getattr(self, 'batchDesignRecord', None)
    if label is None:
        return
    label.setText(designLine(record))
    label.setVisible(bool(self._batchCaseList._cases))


_ak_fu2_init = ProcessInformationPage.__init__


def _ak_fu2_initWithDesignLine(self, parent):
    _ak_fu2_init(self, parent)
    from PySide6.QtWidgets import QLabel
    from PySide6.QtCore import Qt
    self.batchDesignRecord = QLabel(self._ui.batchCases)
    self.batchDesignRecord.setObjectName('batchDesignRecord')
    self.batchDesignRecord.setWordWrap(True)
    self.batchDesignRecord.setMinimumWidth(0)
    self.batchDesignRecord.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    self.batchDesignRecord.setVisible(False)
    self._ui.verticalLayout_2.insertWidget(1, self.batchDesignRecord)
    self._batchCaseList.designRecordChanged.connect(self._showDesignRecord)


_ak_fu2_initWithDesignLine.__wrapped__ = _ak_fu2_init
ProcessInformationPage._showDesignRecord = _ak_fu2_showDesignRecord
ProcessInformationPage.__init__ = _ak_fu2_initWithDesignLine


# --------------------------------------------------------------------------- #
# R-SOL (one code path, 2026-11-18): Force Stop calls run.force_stop, the
# operation an API client calls. The former body stays as _forceStopRunLocal and
# runs only with no project open. EOF override; no line above moves. (Export
# Batch Cases is not routed: run.batch.export writes the stored table, the
# window the list it shows; a question for the owner.)
# --------------------------------------------------------------------------- #
def _projectOpenRSOL() -> bool:
    from foamflow.coredb import coredb
    return coredb.loaded()


async def _forceStopRun_routed(page):
    """Force Stop: 'run.force_stop' through the session (the kill in a worker thread, then STOPPED
    published on the GUI thread); a failed kill shows the same box as before."""
    if not _projectOpenRSOL():
        return await _forceStopRunLocal(page)
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        await session().call_async('run.force_stop', {'confirm': True})
    except CommandError as exc:
        logger.warning('Force Stop failed', exc_info=True)
        cause = getattr(exc, 'cause', None)
        await AsyncMessageBox().warning(
            page, page.tr('Force Stop'),
            page.tr('Could not stop the solver: {0}').format(cause if cause is not None else exc.message))


_forceStopRunLocal = _forceStopRun
_forceStopRun = _forceStopRun_routed


# --------------------------------------------------------------------------- #
# R-SOL (owner's answer, 2026-11-18): Export Batch Cases writes the STORED batch
# table through run.batch.export, the operation an API client calls. The list the
# page shows is the stored table (tests/test_app_def_rsol_batch_export.py checks
# it after every list change). The former body stays as _exportBatchCaseLocal and
# runs only with no project open. A refusal raises what the former body raised.
# --------------------------------------------------------------------------- #
def _exportBatchCase_routed(self, file):
    if not _projectOpenRSOL():
        return self._exportBatchCaseLocal(file)
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        session().call('run.batch.export', {'dest': file})
    except CommandError as exc:
        cause = getattr(exc, 'cause', None)
        if isinstance(cause, BaseException):
            raise cause from exc
        raise


ProcessInformationPage._exportBatchCaseLocal = ProcessInformationPage._exportBatchCase
ProcessInformationPage._exportBatchCase = _exportBatchCase_routed


# --------------------------------------------------------------------------- #
# FF-0352: Continue Simulation with no restartable time says what the button's
# tooltip and run.continue say (rules.NO_RESTART_TIME), not a second text. The
# slot above keeps its place (line cited by the register); this one checks first
# and hands every other case to it. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
_continueSimulationClickedTwoTexts = ProcessInformationPage._continueSimulationClicked


async def _continueSimulationClicked_oneText(self):
    if not _run.continue_plan_restart(self._facade):  # run.continue (no_restart_time)
        await AsyncMessageBox().information(
            self, self.tr("Continue Simulation"), self.tr(_run.NO_RESTART_TIME))
        return
    return await _continueSimulationClickedTwoTexts.__wrapped__(self)


ProcessInformationPage._continueSimulationClicked = ProcessInformationPage._continueSimulationClicked_oneText = qasync.asyncSlot()(_continueSimulationClicked_oneText)

# --------------------------------------------------------------------------- #
# GW.6 lane A (2026-12-07, widget decision pages_solution/05_run, owner
# approved): a "Running mode: Live | Batch" switch at the top (disabled while
# a run is active: it sits in the runningMode widget the status rule
# disables); a titled Process box (ID, Started, Status, run-step table); a
# Start group with Generate & Run (primary) and Continue From Latest Time, and
# Run Solver Only with its note in a closed Advanced section; Batch Cases in
# place of Start in Batch mode; a Stop group with the two stop buttons side by
# side; User Parameters as its own section; the three config tools on one row
# titled "Configuration tools"; the "Generate & Run" mnemonic fixed.
# The old Switch-to buttons keep their objectNames and their show / hide rule;
# they sit in a hidden holder and the switch clicks them, so one code path.
# --------------------------------------------------------------------------- #
_GW6_SOLVER_ONLY_NOTE = ('Runs the existing OpenFOAM case files without rebuilding them from the FoamFlow '
                         'setup. Use it after editing case dictionaries by hand.')


def _gw6SyncModeSwitch(self):
    live = self._runningMode != RunningMode.BATCH_RUNNING_MODE
    self._gw6ModeLive.setChecked(live)
    self._gw6ModeBatch.setChecked(not live)
    self._gw6StartGroup.setVisible(live)


def _gw6ModeClicked(self, live: bool):
    current = self._runningMode != RunningMode.BATCH_RUNNING_MODE
    if live != current:
        (self._ui.toLiveMode if live else self._ui.toBatchMode).click()
    _gw6SyncModeSwitch(self)     # a refused switch (batch permission) leaves the mode as it was


def _regroupRunGW6(self):
    from PySide6.QtWidgets import QButtonGroup, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    ui = self._ui
    column = ui.verticalLayout_9          # the calculation column
    outer = ui.verticalLayout_7

    # -- Running mode switch, at the top (inside runningMode: disabled while a run is active)
    modeRow = ui.horizontalLayout_3
    legacy = QWidget(ui.runningMode)
    legacy.setObjectName('gw6LegacyModeButtons')
    legacyRow = QHBoxLayout(legacy)
    legacyRow.setContentsMargins(0, 0, 0, 0)
    for button in (ui.toBatchMode, ui.toLiveMode):
        modeRow.removeWidget(button)
        legacyRow.addWidget(button)
    legacy.hide()
    caption = QLabel(self.tr('Running mode'), ui.runningMode)
    caption.setObjectName('gw6RunningModeLabel')
    self._gw6ModeLive = QPushButton(self.tr('Live'), ui.runningMode)
    self._gw6ModeLive.setObjectName('gw6ModeLive')
    self._gw6ModeBatch = QPushButton(self.tr('Batch'), ui.runningMode)
    self._gw6ModeBatch.setObjectName('gw6ModeBatch')
    self._gw6ModeGroup = QButtonGroup(self)
    for button in (self._gw6ModeLive, self._gw6ModeBatch):
        button.setCheckable(True)
        button.setAutoDefault(False)
        self._gw6ModeGroup.addButton(button)
    self._gw6ModeGroup.setExclusive(True)
    self._gw6ModeLive.setToolTip(self.tr('Run the open case (Generate & Run, Continue, Run Solver Only).'))
    self._gw6ModeBatch.setToolTip(self.tr('Run a list of cases built from the user parameters.'))
    while modeRow.count():      # the old row held only the two buttons and spacers
        modeRow.takeAt(0)
    modeRow.addWidget(caption)
    modeRow.addWidget(self._gw6ModeLive)
    modeRow.addWidget(self._gw6ModeBatch)
    modeRow.addStretch(1)
    modeRow.addWidget(legacy)
    self._gw6ModeLive.clicked.connect(lambda: _gw6ModeClicked(self, True))
    self._gw6ModeBatch.clicked.connect(lambda: _gw6ModeClicked(self, False))
    outer.removeWidget(ui.runningMode)
    outer.insertWidget(0, ui.runningMode)

    # -- Process: title, plain labels, the run-step table inside
    ui.groupBox_2.setTitle(self.tr('Process'))
    ui.label_2.setText(self.tr('ID'))
    ui.label_3.setText(self.tr('Started'))
    ui.label_4.setText(self.tr('Status'))
    expandRow = None
    from foamflow.view.widgets.layout_items import childLayouts  # no bare itemAt, no takeAt + re-add
    for sub in childLayouts(column):
        if sub.indexOf(self.expandStatusTable) >= 0:
            column.removeItem(sub); sub.setParent(None); expandRow = sub
            break
    column.removeWidget(self.statusTable)
    if expandRow is not None:
        ui.verticalLayout_5.addLayout(expandRow)
    ui.verticalLayout_5.addWidget(self.statusTable)

    # -- Start (Generate & Run primary, Continue) + closed Advanced (Run Solver Only + its note)
    start = ui.groupBox_3
    start.setTitle(self.tr('Start'))
    startBox = ui.verticalLayout_6
    for w in (ui.cancelCalculation, ui.saveAndStopCalculation, ui.userParametersGroup,
              self.btn_generate_config, self.btn_open_edit_base, self.btn_validate_config,
              ui.runSolverOnly, ui.runSolverOnlyFootnote):
        startBox.removeWidget(w)
    ui.generateAndRun.setText(self.tr('Generate && Run'))     # was "Generate & Run": '&' made R a mnemonic
    ui.runSolverOnly.setText(self.tr('Run Solver Only'))
    ui.runSolverOnlyFootnote.setText(self.tr(_GW6_SOLVER_ONLY_NOTE))
    advanced = CollapsibleGroup(self.tr('Advanced'), 'gw6RunAdvanced', start)
    body = QWidget(advanced)
    bodyBox = QVBoxLayout(body)
    bodyBox.setContentsMargins(0, 0, 0, 0)
    ui.runSolverOnly.setParent(body)
    ui.runSolverOnlyFootnote.setParent(body)
    bodyBox.addWidget(ui.runSolverOnly)
    bodyBox.addWidget(ui.runSolverOnlyFootnote)
    advanced.setBodyWidget(body)
    advanced.setCollapsed(True)
    startBox.addWidget(advanced)
    self._gw6StartGroup = start
    self._gw6RunAdvanced = advanced

    # -- Batch Cases in place of Start
    outer.removeWidget(ui.batchCases)
    column.insertWidget(column.indexOf(start) + 1, ui.batchCases)

    # -- Stop: Save and Stop | Cancel Calculation, side by side
    stop = QGroupBox(self.tr('Stop'), ui.calculation)
    stop.setObjectName('gw6StopGroup')
    stopRow = QHBoxLayout(stop)
    ui.cancelCalculation.setText(self.tr('Cancel Calculation') + chr(10) + self.tr('(as soon as possible)'))
    for w in (ui.saveAndStopCalculation, ui.cancelCalculation):
        w.setParent(stop)
        stopRow.addWidget(w, 1)
    column.insertWidget(column.indexOf(ui.batchCases) + 1, stop)
    self._gw6StopGroup = stop

    # -- User Parameters: its own section (its check box shows / hides the table)
    ui.userParametersGroup.setParent(ui.calculation)
    column.insertWidget(column.indexOf(stop) + 1, ui.userParametersGroup)

    # -- Configuration tools: one compact row
    tools = QGroupBox(self.tr('Configuration tools'), ui.calculation)
    tools.setObjectName('gw6ConfigTools')
    toolsRow = QHBoxLayout(tools)
    texts = {self.btn_generate_config: self.tr('Generate'),
             self.btn_open_edit_base: self.tr('Open / Edit Base'),
             self.btn_validate_config: self.tr('Validate')}
    tips = {self.btn_open_edit_base: self.tr('Open / Edit Base Config: open the base case files for editing.'),
            self.btn_validate_config: self.tr('Validate Config: check the written case files.')}
    for button, text in texts.items():
        button.setParent(tools)
        button.setText(text)
        if button in tips:      # Generate's tool tip is the status rule's (solver active)
            button.setToolTip(tips[button])
        button.setMinimumSize(0, 0)
        toolsRow.addWidget(button, 1)
    column.insertWidget(column.indexOf(ui.userParametersGroup) + 1, tools)
    self._gw6ConfigTools = tools

    _gw6SyncModeSwitch(self)


_setRunningModeBeforeGW6 = ProcessInformationPage._setRunningMode


def _setRunningModeGW6(self, mode):
    _setRunningModeBeforeGW6(self, mode)
    if hasattr(self, '_gw6StartGroup'):
        _gw6SyncModeSwitch(self)


_setRunningModeGW6.__wrapped__ = _setRunningModeBeforeGW6
ProcessInformationPage._setRunningMode = _setRunningModeGW6

_initBeforeGW6 = ProcessInformationPage.__init__


def _initGW6(self, parent):
    _initBeforeGW6(self, parent)
    _regroupRunGW6(self)


_initGW6.__wrapped__ = _initBeforeGW6
ProcessInformationPage.__init__ = _initGW6


# --------------------------------------------------------------------------- #
# Staged runs (services/staged_run.py): a box that is there only while results of this case are in the
# machine. It names the folder and offers Copy Results Back (run.staged.copy_back) and, once the run has
# ended, Leave Them There (run.staged.release). EOF override; no line above moves.
# --------------------------------------------------------------------------- #
def _buildStagedGroup(self):
    from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
    from foamflow.services.staged_run import StagedRuns
    ui = self._ui
    group = QGroupBox(self.tr('Staged run'), ui.calculation)
    group.setObjectName('stagedRunGroup')
    box = QVBoxLayout(group)
    self._stagedText = QLabel(group)
    self._stagedText.setObjectName('stagedRunText')
    self._stagedText.setWordWrap(True)
    box.addWidget(self._stagedText)
    row = QHBoxLayout()
    self._copyResultsBack = QPushButton(self.tr('Copy Results Back'), group)
    self._copyResultsBack.setObjectName('copyResultsBack')
    self._copyResultsBack.setToolTip(self.tr('Copy the results from the machine into the case folder.'))
    self._leaveStagedCopy = QPushButton(self.tr('Leave Them There'), group)
    self._leaveStagedCopy.setObjectName('leaveStagedCopy')
    self._leaveStagedCopy.setToolTip(self.tr('Keep the folder in the machine and allow a new run. Nothing is deleted.'))
    for button in (self._copyResultsBack, self._leaveStagedCopy):
        button.setAutoDefault(False)
        row.addWidget(button, 1)
    box.addLayout(row)
    column = ui.verticalLayout_9
    column.insertWidget(column.indexOf(self._gw6StopGroup) + 1, group)
    self._stagedGroup = group
    self._copyResultsBack.clicked.connect(lambda: _spawnStaged(self, _copyResultsBackClicked(self)))
    self._leaveStagedCopy.clicked.connect(lambda: _spawnStaged(self, _leaveStagedCopyClicked(self)))
    signals = StagedRuns.instance()
    signals.changed.connect(self._updateStagedGroup)
    signals.failed.connect(self._stagedCopyFailed)
    self._updateStagedGroup()


def _spawnStaged(page, coroutine):
    from foamflow.core_utils import tasks
    tasks.spawn(coroutine, owner=tasks.PROJECT, name='staged run')


def _updateStagedGroup(self):
    group = getattr(self, '_stagedGroup', None)
    if group is None:
        return
    copy = _run.staged_status()['copy'] if _projectOpenRSOL() else None
    group.setVisible(copy is not None)
    if copy is None:
        return
    running = _run.is_active(self._facade.get_case_status())
    self._stagedText.setText(_run.staged_text(copy, running))
    self._leaveStagedCopy.setVisible(not running)


def _stagedCopyFailed(self, text: str):
    _spawnStaged(self, AsyncMessageBox().warning(self, self.tr('Staged run'), text))


async def _callStaged(page, operation: str, params: dict):
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    page._copyResultsBack.setEnabled(False)
    try:
        return await session().call_async(operation, params)
    except CommandError as exc:
        await AsyncMessageBox().warning(page, page.tr('Staged run'), exc.message)
        return None
    finally:
        page._copyResultsBack.setEnabled(True)
        page._updateStagedGroup()


async def _copyResultsBackClicked(page):
    answer = await _callStaged(page, 'run.staged.copy_back', {})
    if answer is not None:
        await AsyncMessageBox().information(page, page.tr('Staged run'), answer['message'])


async def _leaveStagedCopyClicked(page):
    copy = _run.staged_status()['copy']
    if copy is None:
        return
    confirm = await AsyncMessageBox().question(
        page, page.tr('Staged run'),
        page.tr('The results stay in {0} and are not copied into this case. Continue?').format(copy['place']))
    if confirm == QMessageBox.StandardButton.Yes:
        await _callStaged(page, 'run.staged.release', {'confirm': True})


ProcessInformationPage._updateStagedGroup = _updateStagedGroup
ProcessInformationPage._stagedCopyFailed = _stagedCopyFailed
_initBeforeStaged = ProcessInformationPage.__init__
_updateStatusBeforeStaged = ProcessInformationPage._updateStatus
_disconnectBeforeStaged = ProcessInformationPage._disconnectSignalsSlots


def _initWithStaged(self, parent):
    _initBeforeStaged(self, parent)
    _buildStagedGroup(self)


def _updateStatusWithStaged(self, status):
    _updateStatusBeforeStaged(self, status)
    self._updateStagedGroup()


def _disconnectWithStaged(self):
    from foamflow.services.staged_run import StagedRuns
    signals = StagedRuns.instance()
    try:
        signals.changed.disconnect(self._updateStagedGroup)
        signals.failed.disconnect(self._stagedCopyFailed)
    except (RuntimeError, TypeError) as e:
        logger.debug('Staged run signals were not connected: %s', e)
    _disconnectBeforeStaged(self)


_initWithStaged.__wrapped__ = _initBeforeStaged
_updateStatusWithStaged.__wrapped__ = _updateStatusBeforeStaged
_disconnectWithStaged.__wrapped__ = _disconnectBeforeStaged
ProcessInformationPage.__init__ = _initWithStaged
ProcessInformationPage._updateStatus = _updateStatusWithStaged
ProcessInformationPage._disconnectSignalsSlots = _disconnectWithStaged
