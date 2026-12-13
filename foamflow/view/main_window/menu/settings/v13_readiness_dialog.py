#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
import platform
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

import threading

from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                                QPushButton, QGroupBox, QGridLayout, QProgressBar)
from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QFont

from foamflow.commands.app_settings import rules as readiness
from foamflow.view.theming.live import setTone


class V13ReadinessDialog(QDialog):
    """Dialog to verify OpenFOAM v13 environment readiness."""

    # Worker-thread → GUI-thread delivery (queued; no widget access off-thread).
    _checkStarted = Signal(int)
    _checkFinished = Signal(int, str, str, str)   # index, icon, detail, statusKey
    _allChecksFinished = Signal()

    # (label, check_method_name)
    _CHECKS = [
        ('OpenFOAM v13 path found',             '_checkInstallPath'),
        ('foamRun available',                    '_checkFoamRun'),
        ('foamMultiRun available',               '_checkFoamMultiRun'),
        ('checkMesh available',                  '_checkCheckMesh'),
        ('decomposePar available',               '_checkDecomposePar'),
        ('reconstructPar available',             '_checkReconstructPar'),
        ('Execution mode valid (WSL/Native/Container)', '_checkExecMode'),
        ('Writable case directory',              '_checkWritableCase'),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('OpenFOAM v13 Readiness'))
        self.resize(QSize(650, 500))
        self.setMinimumSize(QSize(500, 400))

        self._openSettingsRequested = False
        self._iconLabels = []
        self._detailLabels = []
        self._checkThread = None

        self._checkStarted.connect(self._onCheckStarted)
        self._checkFinished.connect(self._onCheckFinished)
        self._allChecksFinished.connect(self._onAllChecksFinished)

        layout = QVBoxLayout(self)

        # --- Check grid ---
        group = QGroupBox(self.tr('Environment Checks'))
        grid = QGridLayout(group)
        grid.setColumnStretch(2, 1)

        header_font = QFont()
        header_font.setBold(True)

        for row, (name, _) in enumerate(self._CHECKS):
            icon_lbl = QLabel('⏳')
            icon_lbl.setFixedWidth(28)
            icon_lbl.setAlignment(Qt.AlignCenter)

            name_lbl = QLabel(name)
            name_lbl.setFont(header_font)

            detail_lbl = QLabel(self.tr('Pending'))
            setTone(detail_lbl, 'muted')

            grid.addWidget(icon_lbl, row, 0)
            grid.addWidget(name_lbl, row, 1)
            grid.addWidget(detail_lbl, row, 2)

            self._iconLabels.append(icon_lbl)
            self._detailLabels.append(detail_lbl)

        layout.addWidget(group)

        # --- Progress bar ---
        self._progress = QProgressBar()
        self._progress.setRange(0, len(self._CHECKS))
        self._progress.setValue(0)
        layout.addWidget(self._progress)

        # --- Buttons ---
        btn_layout = QHBoxLayout()

        self._runBtn = QPushButton(self.tr('Run All Checks'))
        self._runBtn.setObjectName('runBtn')
        self._runBtn.clicked.connect(self._runAllChecks)
        btn_layout.addWidget(self._runBtn)

        self._settingsBtn = QPushButton(self.tr('Open Solver Environment Settings'))
        self._settingsBtn.setObjectName('settingsBtn')
        self._settingsBtn.clicked.connect(self._onOpenSettings)
        btn_layout.addWidget(self._settingsBtn)

        btn_layout.addStretch()

        self._closeBtn = QPushButton(self.tr('Close'))
        self._closeBtn.setObjectName('closeBtn')
        self._closeBtn.clicked.connect(self.close)
        btn_layout.addWidget(self._closeBtn)

        layout.addLayout(btn_layout)

    def wasSettingsRequested(self) -> bool:
        return self._openSettingsRequested

    # ------------------------------------------------------------------ slots
    def _onOpenSettings(self):
        self._openSettingsRequested = True
        self.accept()

    # Map status keyword -> QSS tone (base.qss.tmpl), so the colour follows a theme switch.
    _STATUS_TONE = {
        'pass': 'success',
        'fail': 'danger',
        'warn': 'warning',
        'muted': 'muted',
    }

    def _runAllChecks(self):
        if self._checkThread is not None and self._checkThread.is_alive():
            return

        self._runBtn.setEnabled(False)
        self._progress.setValue(0)
        for i in range(len(self._CHECKS)):
            self._iconLabels[i].setText('⏳')
            self._detailLabels[i].setText(self.tr('Checking...'))
            setTone(self._detailLabels[i], 'muted')

        # Run the (subprocess-spawning) checks off the GUI thread; deliver each
        # result via signals so the dialog stays interactive. No processEvents.
        self._checkThread = threading.Thread(target=self._runChecksWorker, daemon=True)
        self._checkThread.start()

    def _runChecksWorker(self):
        for i, (_, method_name) in enumerate(self._CHECKS):
            self._checkStarted.emit(i)
            try:
                icon, detail, statusKey = getattr(self, method_name)()
            except Exception as e:               # never let a check kill the thread
                logger.exception('Readiness check %s failed', method_name)
                icon, detail, statusKey = '❌', str(e), 'fail'
            self._checkFinished.emit(i, icon, detail, statusKey)
        self._allChecksFinished.emit()

    # ----------------------------------------------------------- GUI-thread slots
    def _onCheckStarted(self, index: int):
        self._iconLabels[index].setText('⏳')

    def _onCheckFinished(self, index: int, icon: str, detail: str, statusKey: str):
        self._iconLabels[index].setText(icon)
        self._detailLabels[index].setText(detail)
        setTone(self._detailLabels[index], self._STATUS_TONE.get(statusKey, 'muted'))
        self._progress.setValue(index + 1)

    def _onAllChecksFinished(self):
        self._runBtn.setEnabled(True)

    # --------------------------------------------------------------- checkers
    def _pass(self, detail):
        return '✅', detail, 'pass'

    def _fail(self, detail):
        return '❌', detail, 'fail'

    def _warn(self, detail):
        return '⚠️', detail, 'warn'

    # S5-6 part B: the checks are the rules of app_settings.v13_readiness.run
    def _checkInstallPath(self):
        return readiness.check_install_path()

    def _checkSolverBinary(self, name):
        """Best-effort check for an OpenFOAM binary."""
        return readiness.check_solver_binary(name)

    def _checkFoamRun(self):
        return self._checkSolverBinary('foamRun')

    def _checkFoamMultiRun(self):
        return self._checkSolverBinary('foamMultiRun')

    def _checkCheckMesh(self):
        return self._checkSolverBinary('checkMesh')

    def _checkDecomposePar(self):
        return self._checkSolverBinary('decomposePar')

    def _checkReconstructPar(self):
        return self._checkSolverBinary('reconstructPar')

    def _checkExecMode(self):
        return readiness.check_exec_mode()

    def _checkWritableCaseLocal(self):
        return readiness.check_writable_case()

    # FF-0384 (D-WIRE, D-DC-R1): "Open Solver Environment Settings" set a flag
    # (wasSettingsRequested) that no host read, so Solver Environment never opened.
    # The button now closes this dialog and opens Settings > Solver Environment the
    # way the menu item does (the host window's _openSolverEnvironmentDialog, the
    # slot of actionSolverEnvironment); with no such host it opens the same dialog
    # on this dialog's parent. The old body stays as _onOpenSettingsLocal.
    _onOpenSettingsLocal = _onOpenSettings

    def _onOpenSettings(self):  # noqa: F811 -- FF-0384, replaces the flag-only slot above
        self._onOpenSettingsLocal()
        host = self.parent()
        opener = getattr(host, '_openSolverEnvironmentDialog', None)
        if callable(opener):
            opener()
            return
        from .settings_solver_environment_dialog import SettingsSolverEnvironmentDialog
        self._solverEnvironmentDialog = dialog = SettingsSolverEnvironmentDialog(host)
        dialog.open()


# --------------------------------------------------------------------------- #
# R-MW (one code path, 2026-11-18): Run All Checks calls app_settings.v13_readiness.run,
# the operation an API client calls; each check's start and end reach the rows through
# the operation's progress seam (app_settings.ops.readiness_progress_seam), as the old
# worker thread's signals did. The former body stays as _runAllChecksLocal, its worker
# as _runChecksWorker; the writable-case check's old body is _checkWritableCaseLocal
# (renamed in place; reached only from that worker and the s5 recordings).
# EOF override; no line above moves.
# --------------------------------------------------------------------------- #
def _V13ReadinessDialog_runAllChecks_routed(self):
    if getattr(self, '_checksRunningRMW', False):
        return
    from foamflow.commands import session
    from foamflow.commands.app_settings import ops as settingsOps
    from foamflow.commands.errors import CommandError

    self._runBtn.setEnabled(False)
    self._progress.setValue(0)
    for i in range(len(self._CHECKS)):
        self._iconLabels[i].setText('⏳')
        self._detailLabels[i].setText(self.tr('Checking...'))
        setTone(self._detailLabels[i], 'muted')

    def progress(phase, index, row):          # the checks' worker thread: signals only
        if phase == 'started':
            self._checkStarted.emit(index)
        elif phase == 'finished':
            self._checkFinished.emit(index, row['icon'], row['detail'], row['status'])
        else:
            self._checksRunningRMW = False
            self._allChecksFinished.emit()

    self._checksRunningRMW = True
    try:
        with settingsOps.readiness_progress_seam(progress):
            session().call('app_settings.v13_readiness.run')
    except CommandError as exc:
        logger.warning('Readiness checks could not start: %s', exc.message)
        self._checksRunningRMW = False
        for i in range(len(self._CHECKS)):
            self._iconLabels[i].setText('❌')
            self._detailLabels[i].setText(exc.message)
            setTone(self._detailLabels[i], 'danger')
        self._runBtn.setEnabled(True)


V13ReadinessDialog._runAllChecksLocal = V13ReadinessDialog._runAllChecks
V13ReadinessDialog._runAllChecks = _V13ReadinessDialog_runAllChecks_routed
V13ReadinessDialog._checkWritableCase = V13ReadinessDialog._checkWritableCaseLocal


# --------------------------------------------------------------------------- #
# Host environment: the checks of an environment another program looks after are answered by a real
# probe and have a ninth row, mpirun (rules.readiness_checks). A missing part is named with where to
# repair it, so the details wrap. EOF append.
# --------------------------------------------------------------------------- #
_initEightRows = V13ReadinessDialog.__init__
_onCheckStartedRow = V13ReadinessDialog._onCheckStarted
_onCheckFinishedRow = V13ReadinessDialog._onCheckFinished


def _showRowsOf(self, count: int) -> None:
    """Rows for ``count`` checks (the machine another program looks after may be found by the checks)."""
    grid = self.findChild(QGroupBox).layout()
    checks = readiness.readiness_checks()
    for row in range(len(self._iconLabels), min(count, len(checks))):
        icon, name, detail = QLabel('⏳'), QLabel(checks[row][1]), QLabel(self.tr('Pending'))
        icon.setFixedWidth(28)
        icon.setAlignment(Qt.AlignCenter)
        bold = QFont(); bold.setBold(True); name.setFont(bold)  # noqa: E702; as the first rows, no itemAtPosition() wrapper
        detail.setWordWrap(True)
        setTone(detail, 'muted')
        for column, label in enumerate((icon, name, detail)):
            grid.addWidget(label, row, column)
        self._iconLabels.append(icon)
        self._detailLabels.append(detail)
    self._progress.setRange(0, max(count, len(self._CHECKS)))


def _initWithHostRows(self, parent=None):
    _initEightRows(self, parent)
    for label in self._detailLabels:
        label.setWordWrap(True)
    _showRowsOf(self, len(readiness.readiness_checks()))


def _onCheckStartedAnyRow(self, index: int):
    if index >= len(self._iconLabels):
        _showRowsOf(self, index + 1)
    _onCheckStartedRow(self, index)


def _onCheckFinishedAnyRow(self, index: int, icon: str, detail: str, statusKey: str):
    if index >= len(self._iconLabels):
        _showRowsOf(self, index + 1)
    _onCheckFinishedRow(self, index, icon, detail, statusKey)


_initWithHostRows.__wrapped__ = _initEightRows
V13ReadinessDialog.__init__ = _initWithHostRows
V13ReadinessDialog._onCheckStarted = _onCheckStartedAnyRow
V13ReadinessDialog._onCheckFinished = _onCheckFinishedAnyRow
