#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path

import qasync
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (QDialog, QMessageBox, QLabel, QPushButton,
                               QHBoxLayout, QRadioButton)

from foamflow_core.mpi import ParallelType
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.parallel_workspace import processor_directories
from foamflow.services.local_parallel_service import LocalParallelService
from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
from .parallel_environment_dialog_ui import Ui_parallelEnvironmentDialog


class ParallelEnvironmentDialog(QDialog):
    def __init__(self, parent, environment):
        """Constructs parallel environment dialog.
        """
        super().__init__(parent)

        self._parent = parent
        self._environment = environment

        self._ui = Ui_parallelEnvironmentDialog()
        self._ui.setupUi(self)

        # FoamFlow V1 is deliberately a single-workstation product.  Keep the
        # legacy widgets in the generated form for project compatibility, but
        # expose only the two execution modes that V1 actually supports.
        self.setMinimumSize(560, 430)
        self.resize(620, 470)
        self._ui.groupBox.setTitle(self.tr('Execution Mode'))
        self._ui.groupBox.setVisible(True)
        self._serialRadio = QRadioButton(
            self.tr('Serial — one OpenFOAM solver process'), self._ui.groupBox)
        self._serialRadio.setObjectName('typeSerial')
        self._ui.typeRadios.addButton(self._serialRadio)
        self._ui.verticalLayout_4.insertWidget(0, self._serialRadio)
        self._ui.typeLocalMachine.setText(
            self.tr('Local MPI — multiple processes on this workstation'))
        self._ui.typeCluster.setVisible(False)
        self._ui.typeSlurm.setVisible(False)
        self._ui.stackedParameters.setVisible(False)
        # Present mode before its dependent process-count field.
        self._ui.verticalLayout_5.removeWidget(self._ui.groupBox)
        self._ui.verticalLayout_5.insertWidget(0, self._ui.groupBox)

        self._ui.label_11.setText(self.tr('MPI Processes'))
        self._ui.numberOfCores.setValidator(
            QIntValidator(1, max(1, LocalParallelService.host_cpu_count()), self)
        )
        self._maxProcesses = LocalParallelService.host_cpu_count()
        self._lastParallelProcesses = min(max(2, self._environment.np()),
                                          self._maxProcesses)
        if self._maxProcesses < 2:
            self._ui.typeLocalMachine.setEnabled(False)
            self._ui.typeLocalMachine.setToolTip(self.tr(
                'Local MPI requires at least two logical CPUs.'))

        self._scopeLabel = QLabel(self.tr(
            'V1 runs on this workstation only. On Windows, both OpenFOAM and '
            'mpirun execute inside the configured WSL Linux distribution. '
            'Multi-host and Slurm scheduling are future V2 capabilities.'
        ), self)
        self._scopeLabel.setWordWrap(True)
        self._ui.verticalLayout_5.addWidget(self._scopeLabel)

        self._preflightLabel = QLabel(self.tr('Preflight has not been run.'), self)
        self._preflightLabel.setWordWrap(True)
        self._ui.verticalLayout_5.addWidget(self._preflightLabel)

        resultButtons = QHBoxLayout()
        self._reconstructLatestButton = QPushButton(self.tr('Reconstruct Latest'), self)
        self._reconstructAllButton = QPushButton(self.tr('Reconstruct All'), self)
        resultButtons.addWidget(self._reconstructLatestButton)
        resultButtons.addWidget(self._reconstructAllButton)
        self._ui.verticalLayout_5.addLayout(resultButtons)

        self._resultLabel = QLabel(self)
        self._resultLabel.setWordWrap(True)
        self._ui.verticalLayout_5.addWidget(self._resultLabel)

        self._connectSignalsSlots()

        self._load()

    def environment(self):
        return self._environment

    def setReadOnly(self, readOnly=True):
        if readOnly:
            self._ui.dialogContents.setEnabled(False)
            self._ui.applyButton.setEnabled(False)
        else:
            self._ui.dialogContents.setEnabled(True)
            self._ui.applyButton.setEnabled(True)

    def _connectSignalsSlots(self):
        self._ui.applyButton.clicked.connect(self.apply)
        self._ui.closeButton.clicked.connect(self.close)
        self._serialRadio.toggled.connect(self._syncModeControls)
        self._ui.typeLocalMachine.toggled.connect(self._syncModeControls)
        self._ui.numberOfCores.textChanged.connect(
            self._rememberParallelProcessCount)
        self._reconstructLatestButton.clicked.connect(
            lambda: self._reconstruct('latest'))
        self._reconstructAllButton.clicked.connect(
            lambda: self._reconstruct('all'))

    @qasync.asyncSlot()
    async def apply(self):
        serial = self._serialRadio.isChecked()
        if serial:
            numCores = 1
        else:
            try:
                numCores = int(self._ui.numberOfCores.text())
            except ValueError:
                QMessageBox.critical(
                    self, self.tr('Input Error'),
                    self.tr('Enter a valid number of MPI processes.'))
                return
            if numCores < 2:
                QMessageBox.critical(
                    self, self.tr('Input Error'),
                    self.tr('Local MPI requires at least 2 processes.'))
                return

        caseRoot = FileSystem.caseRoot() or Path.cwd()
        self._preflightLabel.setText(self.tr('Validating local execution environment...'))
        self._ui.applyButton.setEnabled(False)
        try:
            preflight = await LocalParallelService.preflight(
                numCores, Path(caseRoot))
            self._preflightLabel.setText(preflight.summary)
            self._preflightLabel.setToolTip(
                '\n'.join(check.detail for check in preflight.checks))
            if not preflight.valid:
                QMessageBox.critical(
                    self, self.tr('Local Execution Preflight Failed'),
                    preflight.summary)
                return

            self._environment.setNP(numCores)
            self._environment.setType(ParallelType.LOCAL_MACHINE)
            self._environment.setHosts('')

            # Keep the settings dialog open after Apply so reconstruction and
            # status controls remain available.  MainWindow listens for this
            # signal and performs any required local decomposition refresh.
            self.accepted.emit()
        finally:
            self._ui.applyButton.setEnabled(True)

    def _rememberParallelProcessCount(self, text):
        if not self._ui.typeLocalMachine.isChecked():
            return
        try:
            value = int(text)
        except ValueError:
            return
        if value >= 2:
            self._lastParallelProcesses = min(value, self._maxProcesses)

    def _syncModeControls(self, _checked=False):
        localMpi = self._ui.typeLocalMachine.isChecked()
        if localMpi:
            self._ui.numberOfCores.setEnabled(True)
            self._ui.label_11.setEnabled(True)
            self._ui.numberOfCores.setText(str(self._lastParallelProcesses))
            self._preflightLabel.setText(self.tr(
                'Local MPI selected. Apply will validate OpenFOAM, mpirun, '
                'decomposePar, reconstructPar, and CPU capacity.'))
        else:
            try:
                previous = int(self._ui.numberOfCores.text())
                if previous >= 2:
                    self._lastParallelProcesses = previous
            except ValueError:
                pass
            self._ui.numberOfCores.setText('1')
            self._ui.numberOfCores.setEnabled(False)
            self._ui.label_11.setEnabled(False)
            self._preflightLabel.setText(self.tr(
                'Serial selected. Apply will validate the configured '
                'OpenFOAM execution environment.'))

    def _load(self):
        numCores = max(1, int(self._environment.np()))
        if numCores > 1 and self._ui.typeLocalMachine.isEnabled():
            self._lastParallelProcesses = min(numCores, self._maxProcesses)
            self._ui.typeLocalMachine.setChecked(True)
        else:
            self._serialRadio.setChecked(True)
        self._syncModeControls()
        self._refreshResultStatus()

    @qasync.asyncSlot()
    async def _reconstruct(self, mode):
        self._reconstructLatestButton.setEnabled(False)
        self._reconstructAllButton.setEnabled(False)
        self._resultLabel.setText(self.tr('Reconstructing processor results...'))
        try:
            result = await ParallelWorkspaceService.reconstruct(mode)
            self._resultLabel.setText(result.message)
            if not result.success:
                QMessageBox.critical(self, self.tr('Reconstruction Failed'), result.message)
        finally:
            self._refreshResultStatus()

    def _refreshResultStatus(self):
        state = ParallelWorkspaceService.result_state()
        self._resultLabel.setText(self.tr('Parallel result status: ') + state.value)
        caseRoot = FileSystem.caseRoot()
        canReconstruct = bool(caseRoot) and bool(
            processor_directories(Path(caseRoot)))
        self._reconstructLatestButton.setEnabled(canReconstruct)
        self._reconstructAllButton.setEnabled(canReconstruct)
