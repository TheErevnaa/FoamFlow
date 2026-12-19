# -*- coding: utf-8 -*-
"""Solver Environment Widget for configuring OpenFOAM execution environments."""

import logging

logger = logging.getLogger(__name__)

import asyncio
import platform
from PySide6.QtWidgets import QWidget

import qasync

from foamflow.coredb.app_settings import AppSettings
from foamflow.core_utils import tasks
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
            tasks.spawn(self._discover_wsl_distros(), owner=self, name='WSL distro discovery')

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
        self._derivedBashrc = self._bashrcOf(self._ui.installPathEdit.text())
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
        self._connect_validation_signals()   # AJ P2-05: Validate, plus the edits that void a result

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
                self._enter_managed_wsl_mode()   # AJ P2-04: keeps the Existing draft first
                self._ui.wslDistroCombo.setEditable(False); self._ui.wslDistroCombo.setCurrentText('OpenFOAM13Runtime')  # noqa: E702
                self._ui.wslDistroCombo.setEnabled(False)
                self._ui.wslUserEdit.setText('foamuser')
                self._ui.wslUserEdit.setEnabled(False)
            else:
                self._ui.wslDistroCombo.setEnabled(True)
                self._enter_existing_wsl_mode(); self._ui.wslDistroCombo.setEditable(True); self._request_wsl_discovery()  # noqa: E702  AJ P2-04: enables the user field, restores the draft; FA-A15-4: a typed or discovered distro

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
                stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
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

        # AJ P2-05: the result belongs to this snapshot. A late completion of an
        # older request, or of one whose settings were edited since, is dropped.
        config, seq = self._begin_validation()
        executor = self._executor_for(config)

        try:
            result = await executor.validate()
            if not self._validation_is_current(seq):
                return
            if result.valid:
                self._ui.statusLabel.setText(self.tr("✅ Valid: ") + result.version_string[:80])
                self._ui.statusLabel.setStyleSheet(f"color: {status_colors.success()}; font-weight: bold;")
            else:
                self._ui.statusLabel.setText(self.tr("❌ Failed: ") + result.error_message[:120])
                self._ui.statusLabel.setStyleSheet(f"color: {status_colors.danger()}; font-weight: bold;")
        except Exception as e:
            if not self._validation_is_current(seq):
                return
            self._ui.statusLabel.setText(self.tr("❌ Error: ") + str(e)[:120])
            self._ui.statusLabel.setStyleSheet(f"color: {status_colors.danger()}; font-weight: bold;")
        finally:
            self._end_validation(seq)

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

    # AJ RC (P2-04, P2-05). Kept at the end of the class so the lines above,
    # which the defect register cites by number, do not move.

    _shown_wsl_mode = None      # the WSL mode the form last showed: 'managed' / 'existing'
    _existing_draft = None      # (distro, user) the Existing mode keeps while Managed shows
    _validation_seq = 0         # bumped by each check and by each edit that voids a result
    _validation_snapshot = None # the ExecConfig the latest check (or its result) belongs to

    def _enter_managed_wsl_mode(self):
        """P2-04. Before the managed values replace the form, keep what
        Existing showed as its draft; add the runtime entry once."""
        if self._shown_wsl_mode != 'managed':
            self._existing_draft = (self._ui.wslDistroCombo.currentText(), self._ui.wslUserEdit.text())
        self._shown_wsl_mode = 'managed'
        if self._ui.wslDistroCombo.findText('OpenFOAM13Runtime') < 0:
            self._ui.wslDistroCombo.addItem('OpenFOAM13Runtime')

    def _enter_existing_wsl_mode(self):
        """P2-04. Back from Managed, show the Existing draft again."""
        self._ui.wslUserEdit.setEnabled(True)
        if self._shown_wsl_mode == 'managed' and self._existing_draft is not None:
            distro, user = self._existing_draft
            combo = self._ui.wslDistroCombo
            if distro:
                if combo.findText(distro) < 0:
                    combo.addItem(distro)
                combo.setCurrentText(distro)
            self._ui.wslUserEdit.setText(user)
        self._shown_wsl_mode = 'existing'

    def _connect_validation_signals(self):
        """P2-05. Validate, and every edit that changes the validated settings."""
        self._ui.validateButton.clicked.connect(self._on_validate_clicked)
        self._ui.installPathEdit.textChanged.connect(self._deriveBashrc)
        for signal in (self._ui.executionModeCombo.currentIndexChanged,
                       self._ui.wslModeCombo.currentIndexChanged,
                       self._ui.wslDistroCombo.currentTextChanged,
                       self._ui.wslUserEdit.textChanged,
                       self._ui.bashrcEdit.textChanged,
                       self._ui.installPathEdit.textChanged,
                       self._ui.containerImageEdit.textChanged,
                       self._ui.containerEngineCombo.currentIndexChanged):
            signal.connect(self._on_environment_edited)

    @staticmethod
    def _bashrcOf(installPath: str) -> str:
        return installPath.strip().rstrip('/') + '/etc/bashrc' if installPath.strip() else ''

    def _deriveBashrc(self, installPath):
        """The executor sources only the bashrc: a bashrc that is empty or still the one derived from
        the previous Install Path follows the Install Path (<install>/etc/bashrc, as OpenFOAM installs it)."""
        current = self._ui.bashrcEdit.text()
        if current.strip() in ('', getattr(self, '_derivedBashrc', '')):
            derived = self._bashrcOf(installPath)
            if derived:
                self._ui.bashrcEdit.setText(derived)
            self._derivedBashrc = derived

    def _begin_validation(self):
        self._validation_seq += 1
        config = self._build_config_from_widgets()
        self._validation_snapshot = config
        return config, self._validation_seq

    def _validation_is_current(self, seq) -> bool:
        return seq == self._validation_seq

    def _end_validation(self, seq):
        # A superseded check leaves the button to the check or edit that replaced it.
        if self._validation_is_current(seq):
            self._ui.validateButton.setEnabled(True)

    def _on_environment_edited(self, *_args):
        snapshot = self._validation_snapshot
        if snapshot is None or self._build_config_from_widgets() == snapshot:
            return
        self._validation_seq += 1
        self._validation_snapshot = None
        self._ui.statusLabel.setText(self.tr("Settings changed since the last check. Validate again."))
        self._ui.statusLabel.setStyleSheet("")
        self._ui.validateButton.setEnabled(True)

    @staticmethod
    def _executor_for(config: ExecConfig):
        if config.exec_mode == 'wsl':
            return WSLExecutor(config)
        if config.exec_mode == 'native':
            return NativeExecutor(config)
        return ContainerExecutor(config)

    def _request_wsl_discovery(self):
        """FA-A15-4: Existing mode lists the user's distros even after a managed start
        (the start-up discovery returns early in managed mode)."""
        if platform.system() != 'Windows' or getattr(self, '_wslDiscoveryRequested', False):
            return
        self._wslDiscoveryRequested = True
        try:
            tasks.spawn(self._discover_wsl_distros(), owner=self, name='WSL distro discovery')
        except RuntimeError:   # no event loop
            self._wslDiscoveryRequested = False


# ---- VF3: save_settings goes through app_settings.solver_environment.set ----------------------------
# The operation stores the backend and the environment (application settings: no project needed),
# reloads the environment manager and warms the environment again, as the body above did. The
# form is read as the operation's plain dict; the old body is kept as save_settingsLocal.
def _SolverEnvironmentWidget_values(self) -> dict:
    ui = self._ui
    return {'backend': ui.solverBackendCombo.currentData(), 'exec_mode': ui.executionModeCombo.currentData(),
            'wsl_mode': ui.wslModeCombo.currentData(), 'wsl_distro': ui.wslDistroCombo.currentText(),
            'wsl_user': ui.wslUserEdit.text(), 'bashrc': ui.bashrcEdit.text(),
            'install_path': ui.installPathEdit.text(), 'container_image': ui.containerImageEdit.text(),
            'container_engine': ui.containerEngineCombo.currentData()}


def _SolverEnvironmentWidget_save_settings_routed(self):
    from foamflow.commands import session
    return session().call('app_settings.solver_environment.set', {'values': self.values()})


SolverEnvironmentWidget.values = _SolverEnvironmentWidget_values
SolverEnvironmentWidget.save_settingsLocal = SolverEnvironmentWidget.save_settings
_SolverEnvironmentWidget_save_settings_routed.__wrapped__ = SolverEnvironmentWidget.save_settings
SolverEnvironmentWidget.save_settings = _SolverEnvironmentWidget_save_settings_routed


# ---- VF3: Validate goes through app_settings.solver_environment.validate ---------------------------
# The operation checks the form's values (not stored) with the executor of the environment they make,
# as _on_validate_clicked did; the label texts are the window's: Valid / Failed, and Error for a check
# that raised (the result's ``raised``) or a refusal of the values. A late result of an older request
# or of an edited form is dropped as before. The old slot is kept as _on_validate_clickedLocal. The
# slot is a plain task-starting function: a Slot rebound after the class is made does not connect.
def _SolverEnvironmentWidget_on_validate_clicked_routed(self):
    from foamflow.core_utils import tasks
    task = tasks.spawn(_validateThroughOperation(self), report=False)   # GH-S8; _reportFailure reports
    task.add_done_callback(_reportFailure)
    return task


def _reportFailure(task):
    import sys
    try:
        task.result()
    except Exception:  # noqa: BLE001 - as qasync.asyncSlot: to the excepthook
        sys.excepthook(*sys.exc_info())


async def _validateThroughOperation(self):
    from foamflow.commands import session
    self._ui.statusLabel.setText(self.tr("Validating..."))
    self._ui.statusLabel.setStyleSheet("color: blue; font-weight: bold;")
    self._ui.validateButton.setEnabled(False)

    config, seq = self._begin_validation()

    try:
        result = await session().call_async('app_settings.solver_environment.validate', {'values': self.values()})
        if not self._validation_is_current(seq):
            return
        if result['valid']:
            self._ui.statusLabel.setText(self.tr("✅ Valid: ") + result['version'][:80])
            self._ui.statusLabel.setStyleSheet(f"color: {status_colors.success()}; font-weight: bold;")
        elif result.get('raised'):
            self._ui.statusLabel.setText(self.tr("❌ Error: ") + _errorShown(self, result['error']))
            self._ui.statusLabel.setStyleSheet(f"color: {status_colors.danger()}; font-weight: bold;")
        else:
            self._ui.statusLabel.setText(self.tr("❌ Failed: ") + _errorShown(self, result['error']))
            self._ui.statusLabel.setStyleSheet(f"color: {status_colors.danger()}; font-weight: bold;")
    except Exception as e:
        if not self._validation_is_current(seq):
            return
        self._ui.statusLabel.setText(self.tr("❌ Error: ") + str(e)[:120])
        self._ui.statusLabel.setStyleSheet(f"color: {status_colors.danger()}; font-weight: bold;")
    finally:
        self._end_validation(seq)


SolverEnvironmentWidget._on_validate_clickedLocal = SolverEnvironmentWidget._on_validate_clicked
_SolverEnvironmentWidget_on_validate_clicked_routed.__wrapped__ = SolverEnvironmentWidget._on_validate_clicked
SolverEnvironmentWidget._on_validate_clicked = _SolverEnvironmentWidget_on_validate_clicked_routed


# ---- Host environment (foamflow/coredb/host_environment.py) ----------------------------------------
# A machine the program that started FoamFlow set is not searched for: the list of the registered
# distributions would replace the one shown (and wsl.exe may not know it yet).
_discoverWslDistrosAny = SolverEnvironmentWidget._discover_wsl_distros


async def _discoverWslDistrosUnlessFixed(self):
    from foamflow.coredb import host_environment
    if host_environment.isFixed('wsl_distro'):
        return
    await _discoverWslDistrosAny(self)


_discoverWslDistrosUnlessFixed.__doc__ = _discoverWslDistrosAny.__doc__
SolverEnvironmentWidget._discover_wsl_distros = _discoverWslDistrosUnlessFixed


def _errorShown(self, text: str) -> str:
    """The status line keeps 120 characters; the advice of an environment another program looks after
    (what is missing and where to repair it) is shown whole."""
    from foamflow.coredb import host_environment
    self._ui.statusLabel.setToolTip(text)
    if not host_environment.lookedAfter():
        return text[:120]
    self._ui.statusLabel.setWordWrap(True)
    return text

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
