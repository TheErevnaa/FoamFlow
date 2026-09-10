# -*- coding: utf-8 -*-
"""Solver Environment Widget for configuring OpenFOAM execution environments."""

import logging

logger = logging.getLogger(__name__)

import asyncio
import platform
from PySide6.QtWidgets import QWidget

import qasync

from foamflow.coredb.app_settings import AppSettings
from foamflow_core.environment_manager import (
    ExecConfig, WSLExecutor, NativeExecutor, ContainerExecutor, EnvironmentManager
)
from .solver_environment_widget_ui import Ui_SolverEnvironmentWidget
from foamflow.view.theming import status_colors


class SolverEnvironmentWidget(QWidget):
    NO_WSL_DISTROS_LABEL = '(No WSL distributions installed)'
    WSL_DISCOVERY_FAILED_LABEL = '(WSL distro auto-discovery failed)'

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ui = Ui_SolverEnvironmentWidget()
        self._ui.setupUi(self)

        self._setup_widget_choices()
        self._load_settings()
        self._connect_signals_slots()
        self._update_visibility()

        if platform.system() == 'Windows':
            # Run async distro discovery in the background
            asyncio.create_task(self._discover_wsl_distros())

    def _setup_widget_choices(self):
        # Backend Choices
        self._ui.solverBackendCombo.addItem("OpenFOAM v13 (WSL/Native/Container)", "openfoam_v13")

        # Execution Mode Choices
        self._ui.executionModeCombo.addItem("WSL (Windows Subsystem for Linux)", "wsl")
        self._ui.executionModeCombo.addItem("Native Linux / macOS", "native")
        self._ui.executionModeCombo.addItem("Container (Docker/Apptainer)", "container")

        # WSL Mode Choices
        self._ui.wslModeCombo.addItem("Managed (Auto-configured)", "managed")
        self._ui.wslModeCombo.addItem("Existing (Custom user/distro)", "existing")

        # Container Engines
        self._ui.containerEngineCombo.addItem("Docker", "docker")
        self._ui.containerEngineCombo.addItem("Apptainer", "apptainer")

    def _load_settings(self):
        # Backend
        backend = AppSettings.getSolverBackend()
        idx = self._ui.solverBackendCombo.findData(backend)
        if idx >= 0:
            self._ui.solverBackendCombo.setCurrentIndex(idx)

        # Execution mode
        mode = AppSettings.getV13ExecMode()
        idx = self._ui.executionModeCombo.findData(mode)
        if idx >= 0:
            self._ui.executionModeCombo.setCurrentIndex(idx)

        # Text edits
        self._ui.bashrcEdit.setText(AppSettings.getV13Bashrc())
        self._ui.installPathEdit.setText(AppSettings.getV13InstallPath())
        self._ui.containerImageEdit.setText(AppSettings.getV13ContainerImage())

        # WSL User
        user = AppSettings.getV13WslUser()
        self._ui.wslUserEdit.setText(user)

        # Distro
        distro = AppSettings.getV13WslDistro()
        if distro:
            self._ui.wslDistroCombo.addItem(distro)
            self._ui.wslDistroCombo.setCurrentText(distro)

        # WSL Mode
        if distro == 'OpenFOAM13Runtime' and user == 'foamuser':
            idx = self._ui.wslModeCombo.findData("managed")
        elif not distro:
            idx = self._ui.wslModeCombo.findData("managed")
        else:
            idx = self._ui.wslModeCombo.findData("existing")
        if idx >= 0:
            self._ui.wslModeCombo.setCurrentIndex(idx)

        # Container engine
        engine = AppSettings.getV13ContainerEngine()
        idx = self._ui.containerEngineCombo.findData(engine)
        if idx >= 0:
            self._ui.containerEngineCombo.setCurrentIndex(idx)

    def _connect_signals_slots(self):
        self._ui.solverBackendCombo.currentIndexChanged.connect(self._update_visibility)
        self._ui.executionModeCombo.currentIndexChanged.connect(self._update_visibility)
        self._ui.wslModeCombo.currentIndexChanged.connect(self._update_visibility)
        self._ui.validateButton.clicked.connect(self._on_validate_clicked)

    def _update_visibility(self):
        backend = self._ui.solverBackendCombo.currentData()

        self._ui.v13Group.setVisible(True)
        self._ui.validateButton.setVisible(True)
        self._ui.statusLabel.setVisible(True)

        mode = self._ui.executionModeCombo.currentData()

        # Helper to set form row visibility
        is_wsl = (mode == 'wsl')
        is_native = (mode == 'native')
        is_container = (mode == 'container')

        # WSL Mode fields
        self._ui.wslModeLabel.setVisible(is_wsl)
        self._ui.wslModeCombo.setVisible(is_wsl)

        self._ui.wslDistroLabel.setVisible(is_wsl)
        self._ui.wslDistroCombo.setVisible(is_wsl)

        self._ui.wslUserLabel.setVisible(is_wsl)
        self._ui.wslUserEdit.setVisible(is_wsl)

        if is_wsl:
            wsl_mode = self._ui.wslModeCombo.currentData()
            if wsl_mode == 'managed':
                self._ui.wslDistroCombo.addItem('OpenFOAM13Runtime')
                self._ui.wslDistroCombo.setCurrentText('OpenFOAM13Runtime')
                self._ui.wslDistroCombo.setEnabled(False)
                self._ui.wslUserEdit.setText('foamuser')
                self._ui.wslUserEdit.setEnabled(False)
            else:
                self._ui.wslDistroCombo.setEnabled(True)
                self._ui.wslUserEdit.setEnabled(True)

        # Bashrc fields
        self._ui.bashrcLabel.setVisible(is_wsl or is_native)
        self._ui.bashrcEdit.setVisible(is_wsl or is_native)

        # Install path fields
        self._ui.installPathLabel.setVisible(is_native)
        self._ui.installPathEdit.setVisible(is_native)

        # Container fields
        self._ui.containerEngineLabel.setVisible(is_container)
        self._ui.containerEngineCombo.setVisible(is_container)
        self._ui.containerImageLabel.setVisible(is_container)
        self._ui.containerImageEdit.setVisible(is_container)

    async def _discover_wsl_distros(self):
        """Populate WSL distro combo from wsl.exe --list --quiet."""
        if self._ui.executionModeCombo.currentData() == 'wsl' and self._ui.wslModeCombo.currentData() == 'managed':
            return
        try:
            proc = await asyncio.create_subprocess_exec(
                'wsl.exe', '--list', '--quiet',
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode != 0:
                message = self._decode_wsl_output(stderr) or self._decode_wsl_output(stdout)
                self._show_no_wsl_distros(message)
                return

            text = self._decode_wsl_output(stdout)
            distros = [line.strip() for line in text.splitlines() if line.strip()]
            if not distros:
                self._show_no_wsl_distros()
                return

            # Keep track of currently selected
            current = self._ui.wslDistroCombo.currentText()
            self._ui.wslDistroCombo.clear()
            self._ui.wslDistroCombo.addItems(distros)
            if current in distros:
                self._ui.wslDistroCombo.setCurrentText(current)
            elif distros:
                self._ui.wslDistroCombo.setCurrentIndex(0)
        except Exception:
            logger.exception('Failed to discover WSL distributions')
            self._ui.wslDistroCombo.clear()
            self._ui.wslDistroCombo.addItem(self.WSL_DISCOVERY_FAILED_LABEL)

    @staticmethod
    def _decode_wsl_output(data: bytes) -> str:
        if not data:
            return ''
        if b'\x00' in data[:8]:
            return data.decode('utf-16-le', errors='replace').replace('\x00', '').strip()
        return data.decode('utf-8', errors='replace').replace('\x00', '').strip()

    def _show_no_wsl_distros(self, details: str = ''):
        self._ui.wslDistroCombo.clear()
        self._ui.wslDistroCombo.addItem(self.NO_WSL_DISTROS_LABEL)
        if details:
            self._ui.statusLabel.setText(self.tr("WSL unavailable: ") + details[:120])
        else:
            self._ui.statusLabel.setText(self.tr("No WSL distributions installed."))
        self._ui.statusLabel.setStyleSheet(f"color: {status_colors.warning()}; font-weight: bold;")

    def _build_config_from_widgets(self) -> ExecConfig:
        wsl_mode = self._ui.wslModeCombo.currentData() if self._ui.executionModeCombo.currentData() == 'wsl' else ''
        if wsl_mode == 'managed':
            wsl_distro = 'OpenFOAM13Runtime'
            wsl_user = 'foamuser'
        else:
            wsl_distro = self._ui.wslDistroCombo.currentText() if self._ui.executionModeCombo.currentData() == 'wsl' else ''
            if wsl_distro in (self.NO_WSL_DISTROS_LABEL, self.WSL_DISCOVERY_FAILED_LABEL):
                wsl_distro = ''
            wsl_user = self._ui.wslUserEdit.text() if self._ui.executionModeCombo.currentData() == 'wsl' else ''

        return ExecConfig(
            exec_mode=self._ui.executionModeCombo.currentData(),
            wsl_distro=wsl_distro,
            wsl_user=wsl_user,
            bashrc=self._ui.bashrcEdit.text(),
            install_path=self._ui.installPathEdit.text(),
            container_image=self._ui.containerImageEdit.text(),
            container_engine=self._ui.containerEngineCombo.currentData()
        )

    @qasync.asyncSlot()
    async def _on_validate_clicked(self):
        self._ui.statusLabel.setText(self.tr("Validating..."))
        self._ui.statusLabel.setStyleSheet("color: blue; font-weight: bold;")
        self._ui.validateButton.setEnabled(False)

        config = self._build_config_from_widgets()

        if config.exec_mode == 'wsl':
            executor = WSLExecutor(config)
        elif config.exec_mode == 'native':
            executor = NativeExecutor(config)
        else:
            executor = ContainerExecutor(config)

        try:
            result = await executor.validate()
            if result.valid:
                self._ui.statusLabel.setText(self.tr("✅ Valid: ") + result.version_string[:80])
                self._ui.statusLabel.setStyleSheet(f"color: {status_colors.success()}; font-weight: bold;")
            else:
                self._ui.statusLabel.setText(self.tr("❌ Failed: ") + result.error_message[:120])
                self._ui.statusLabel.setStyleSheet(f"color: {status_colors.danger()}; font-weight: bold;")
        except Exception as e:
            self._ui.statusLabel.setText(self.tr("❌ Error: ") + str(e)[:120])
            self._ui.statusLabel.setStyleSheet(f"color: {status_colors.danger()}; font-weight: bold;")
        finally:
            self._ui.validateButton.setEnabled(True)

    def save_settings(self):
        backend = self._ui.solverBackendCombo.currentData()
        AppSettings.setSolverBackend(backend)

        config = self._build_config_from_widgets()
        AppSettings.setV13Environment(
            exec_mode=config.exec_mode,
            wsl_distro=config.wsl_distro,
            bashrc=config.bashrc,
            install_path=config.install_path,
            container_image=config.container_image,
            container_engine=config.container_engine,
            wsl_user=config.wsl_user
        )

        # Reload EnvironmentManager singleton
        EnvironmentManager.instance().reload()

        # Re-warm the (possibly changed) environment so Run stays instant.
        try:
            from foamflow.services.environment_warmup import EnvironmentWarmup
            EnvironmentWarmup.instance().reload()
        except Exception:
            pass
