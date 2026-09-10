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

from foamflow.coredb.app_settings import AppSettings
from foamflow.view.theming import status_colors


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
            detail_lbl.setStyleSheet(f'color: {status_colors.muted()};')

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

    # Map status keyword -> theme color (resolved on the GUI thread).
    _STATUS_COLOR = {
        'pass': status_colors.success,
        'fail': status_colors.danger,
        'warn': status_colors.warning,
        'muted': status_colors.muted,
    }

    def _runAllChecks(self):
        if self._checkThread is not None and self._checkThread.is_alive():
            return

        self._runBtn.setEnabled(False)
        self._progress.setValue(0)
        for i in range(len(self._CHECKS)):
            self._iconLabels[i].setText('⏳')
            self._detailLabels[i].setText(self.tr('Checking...'))
            self._detailLabels[i].setStyleSheet(f'color: {status_colors.muted()};')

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
        colorFn = self._STATUS_COLOR.get(statusKey, status_colors.muted)
        self._detailLabels[index].setStyleSheet(f'color: {colorFn()};')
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

    def _checkInstallPath(self):
        try:
            path = AppSettings.getV13InstallPath()
            if path:
                p = Path(path)
                # On Windows+WSL, we can't stat the WSL path directly
                if platform.system() == 'Windows':
                    mode = AppSettings.getV13ExecMode()
                    if mode == 'wsl':
                        return self._pass(f'WSL path configured: {path}')
                if p.exists():
                    return self._pass(str(p))
                return self._warn(f'Path set but not accessible: {path}')
            return self._fail('No install path configured')
        except Exception as e:
            return self._fail(str(e))

    def _checkSolverBinary(self, name):
        """Best-effort check for an OpenFOAM binary."""
        try:
            # Try system PATH first (native Linux)
            if shutil.which(name):
                return self._pass('Found in PATH')

            # Check install path
            install = AppSettings.getV13InstallPath()
            if install:
                candidates = [
                    Path(install) / 'bin' / name,
                    Path(install) / 'platforms' / 'linux64GccDPInt32Opt' / 'bin' / name,
                ]
                for c in candidates:
                    if c.exists():
                        return self._pass(str(c))

            mode = AppSettings.getV13ExecMode()
            if mode in ('wsl', 'container'):
                return self._warn(f'Cannot verify in {mode} mode — assumes available')

            return self._fail(f'{name} not found')
        except Exception as e:
            return self._fail(str(e))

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
        try:
            mode = AppSettings.getV13ExecMode()
            valid_modes = ('wsl', 'native', 'container')
            if mode in valid_modes:
                detail = f'{mode}'
                if mode == 'wsl':
                    distro = AppSettings.getV13WslDistro()
                    detail += f' (distro: {distro})' if distro else ' (no distro set)'
                elif mode == 'container':
                    engine = AppSettings.getV13ContainerEngine()
                    image = AppSettings.getV13ContainerImage()
                    detail += f' ({engine}: {image})' if image else f' ({engine}: no image set)'
                return self._pass(detail)
            return self._fail(f'Invalid mode: {mode}')
        except Exception as e:
            return self._fail(str(e))

    def _checkWritableCase(self):
        try:
            from foamflow.coredb.project import Project
            project = Project.instance()
            if project is None:
                return self._warn('No project open')
            case_dir = project.path
            if not case_dir or not Path(case_dir).exists():
                return self._warn('Case directory does not exist')
            # Try writing a temp file
            tmp = Path(case_dir) / '.v13_readiness_test'
            try:
                tmp.write_text('test', encoding='utf-8')
                tmp.unlink()
                return self._pass(str(case_dir))
            except OSError as e:
                return self._fail(f'Not writable: {e}')
        except ImportError:
            return self._warn('Project module not available')
        except Exception as e:
            return self._warn(f'N/A — {e}')
