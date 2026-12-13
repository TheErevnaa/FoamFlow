# -*- coding: utf-8 -*-
"""Solver Environment Preferences Dialog."""

from PySide6.QtWidgets import QDialog, QVBoxLayout, QDialogButtonBox
from foamflow.view.widgets.solver_environment_widget import SolverEnvironmentWidget


class SettingsSolverEnvironmentDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Solver Environment Preferences"))
        self.resize(580, 400)

        layout = QVBoxLayout(self)

        self.widget = SolverEnvironmentWidget(self)
        layout.addWidget(self.widget)

        self.buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self
        )
        layout.addWidget(self.buttonBox)

        self.buttonBox.accepted.connect(self.accept)
        self.buttonBox.rejected.connect(self.reject)

    def accept(self):
        self.widget.save_settings()
        super().accept()


# ---- S5-6 part B: OK stores through the rule of app_settings.solver_environment.set ----------
# Line 28 (``self.widget.save_settings()``, cited by the defect register) stays as it is: the
# dialog hands its widget a save that reads the form into a plain dict and applies the rule.
import functools  # noqa: E402

from foamflow.commands.app_settings import rules  # noqa: E402
from foamflow.commands import session as _session  # noqa: E402


def values(self) -> dict:
    """The form as the plain dict of app_settings.solver_environment.set."""
    ui = self.widget._ui
    return {'backend': ui.solverBackendCombo.currentData(), 'exec_mode': ui.executionModeCombo.currentData(),
            'wsl_mode': ui.wslModeCombo.currentData(), 'wsl_distro': ui.wslDistroCombo.currentText(),
            'wsl_user': ui.wslUserEdit.text(), 'bashrc': ui.bashrcEdit.text(),
            'install_path': ui.installPathEdit.text(), 'container_image': ui.containerImageEdit.text(),
            'container_engine': ui.containerEngineCombo.currentData()}


def _saveThroughRule(init):
    @functools.wraps(init)
    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        # VF3: OK goes through the registered operation (it applies the same rule)
        self.widget.save_settings = lambda: _session().call('app_settings.solver_environment.set',
                                                            {'values': self.values()})
    return __init__


SettingsSolverEnvironmentDialog.values = values
SettingsSolverEnvironmentDialog.__init__ = _saveThroughRule(SettingsSolverEnvironmentDialog.__init__)


# ---- FF-H1199 (step 4 S5 phase 2): the form opens on app_settings.solver_environment.get ----------
# The dialog (Settings > Solver Environment, and the status bar's solver label, which triggers that
# action) reads the stored values through the registered operation, the one path an API caller reads
# them by, and shows that answer. Appended so the register-cited lines above do not move.
def fill(self, stored: dict) -> None:
    """Show ``stored`` (the result of app_settings.solver_environment.get) in the form."""
    ui = self.widget._ui
    for combo, key in ((ui.solverBackendCombo, 'backend'), (ui.executionModeCombo, 'exec_mode'),
                       (ui.wslModeCombo, 'wsl_mode'), (ui.containerEngineCombo, 'container_engine')):
        index = combo.findData(stored.get(key))
        if index >= 0:
            combo.setCurrentIndex(index)
    for edit, key in ((ui.wslUserEdit, 'wsl_user'), (ui.bashrcEdit, 'bashrc'), (ui.installPathEdit, 'install_path'),
                      (ui.containerImageEdit, 'container_image')):
        edit.setText(stored.get(key) or '')
    distro = stored.get('wsl_distro') or ''
    if distro:
        if ui.wslDistroCombo.findText(distro) < 0:
            ui.wslDistroCombo.addItem(distro)
        ui.wslDistroCombo.setCurrentText(distro)
    if hasattr(self.widget, '_bashrcOf'):
        self.widget._derivedBashrc = self.widget._bashrcOf(ui.installPathEdit.text())


def _openOnStoredValues(init):
    @functools.wraps(init)
    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        from foamflow.commands.errors import CommandError
        try:
            stored = _session().call('app_settings.solver_environment.get', {})
        except CommandError:
            return            # the form keeps what the widget read when it was built
        if isinstance(stored, dict):
            self.fill(stored)
    return __init__


SettingsSolverEnvironmentDialog.fill = fill
SettingsSolverEnvironmentDialog.__init__ = _openOnStoredValues(SettingsSolverEnvironmentDialog.__init__)


# ---- GW.6 widget decision menus/08_settings_solver_environment (2026-12-07) ----------------------
# One box "OpenFOAM v13 environment" (Backend, Execution mode, that mode's rows, Validate as its last
# row; solver_environment_widget.ui). The empty band above OK / Cancel goes: the dialog keeps its
# width and takes the height its content needs. Appended so the register-cited lines above do not move.
def _fitToContent(init):
    @functools.wraps(init)
    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        self.resize(self.width(), self.sizeHint().height())
    return __init__


SettingsSolverEnvironmentDialog.__init__ = _fitToContent(SettingsSolverEnvironmentDialog.__init__)


# ---- Host environment and run limits (2026-12-10) --------------------------------------------------
# * A second box "Runs": Max Cores (empty = no limit), Run Location, and the Staging Folder a staged
#   run needs. They travel with the other values through solver_environment.get / set.
# * A value the program that started FoamFlow set for this session is shown, cannot be edited, and has
#   "Set by <host>" beside it; a line above the form says who looks after the environment, and the
#   values that were ignored. With an environment another program looks after, the managed machine is
#   not offered.
# * A refused OK says why and keeps the form as it is.
# Appended so the register-cited lines above do not move.
from PySide6.QtGui import QIntValidator  # noqa: E402
from PySide6.QtWidgets import (QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,  # noqa: E402
                               QMessageBox, QWidget)

from foamflow.view.theming.live import setTone  # noqa: E402

_EDITORS = {'backend': 'solverBackendCombo', 'exec_mode': 'executionModeCombo', 'wsl_mode': 'wslModeCombo',
            'wsl_distro': 'wslDistroCombo', 'wsl_user': 'wslUserEdit', 'bashrc': 'bashrcEdit',
            'install_path': 'installPathEdit', 'container_engine': 'containerEngineCombo',
            'container_image': 'containerImageEdit'}


def _buildRuns(self) -> None:
    self.runsGroup = QGroupBox(self.tr('Runs'), self)
    self.runsGroup.setObjectName('runsGroup')
    form = QFormLayout(self.runsGroup)
    self.maxCoresEdit = QLineEdit(self.runsGroup)
    self.maxCoresEdit.setObjectName('maxCoresEdit')
    self.maxCoresEdit.setValidator(QIntValidator(1, 4096, self.maxCoresEdit))
    self.maxCoresEdit.setPlaceholderText(self.tr('no limit'))
    self.maxCoresEdit.setToolTip(self.tr('The largest number of processes a parallel run may use. Empty: no limit.'))
    self.runLocationCombo = QComboBox(self.runsGroup)
    self.runLocationCombo.setObjectName('runLocationCombo')
    self.runLocationCombo.addItem(self.tr('In the case folder'), 'in_place')
    self.runLocationCombo.addItem(self.tr('Staged: on a copy inside the OpenFOAM machine'), 'staged')
    self.runLocationCombo.setToolTip(self.tr(
        'Staged: the case is copied into the staging folder, runs there, and the results are copied back when it '
        'ends or is stopped. Faster when the case is on a Windows drive.'))
    self.stagingRootLabel = QLabel(self.tr('Staging Folder'), self.runsGroup)
    self.stagingRootEdit = QLineEdit(self.runsGroup)
    self.stagingRootEdit.setObjectName('stagingRootEdit')
    self.stagingRootEdit.setPlaceholderText('/home/foamuser/runs')
    self.stagingRootEdit.setToolTip(self.tr('A folder inside the OpenFOAM machine. Each run gets a folder of its own '
                                            'in it, removed after its results are back.'))
    form.addRow(self.tr('Max Cores'), self.maxCoresEdit)
    form.addRow(self.tr('Run Location'), self.runLocationCombo)
    form.addRow(self.stagingRootLabel, self.stagingRootEdit)
    self.runsForm = form
    self.layout().insertWidget(self.layout().indexOf(self.widget) + 1, self.runsGroup)
    self.runLocationCombo.currentIndexChanged.connect(lambda _i: self.syncRuns())


def syncRuns(self) -> None:
    staged = self.runLocationCombo.currentData() == 'staged'
    self.stagingRootLabel.setVisible(staged)
    self.stagingRootEdit.setVisible(staged)
    note = getattr(self, '_fixedNotes', {}).get('staging_root')
    if note is not None:
        note.setVisible(staged)


def _fillRuns(self, stored: dict) -> None:
    cores = stored.get('max_cores')
    self.maxCoresEdit.setText('' if cores is None else str(cores))
    self.runLocationCombo.setCurrentIndex(max(0, self.runLocationCombo.findData(stored.get('run_location'))))
    self.stagingRootEdit.setText(stored.get('staging_root') or '')
    self.syncRuns()


def _showSource(self, stored: dict) -> None:
    """The line above the form, the fixed editors with who set them, and no managed machine where
    another program looks after the environment."""
    lines = [stored.get('note') or '']
    lines += [self.tr('{0}={1} was ignored: it {2}').format(p['variable'], p['value'], p['problem'])
              for p in stored.get('problems') or ()]
    self.sourceLabel = QLabel('\n'.join(line for line in lines if line), self)
    self.sourceLabel.setObjectName('environmentSourceLabel')
    self.sourceLabel.setWordWrap(True)
    setTone(self.sourceLabel, 'warning' if stored.get('problems') else 'muted')
    self.layout().insertWidget(0, self.sourceLabel)
    self.sourceLabel.setVisible(bool(self.sourceLabel.text()))

    ui, fixed = self.widget._ui, stored.get('fixed') or {}
    if stored.get('managed_by_host') and stored.get('source') == 'environment':
        index = ui.wslModeCombo.findData('managed')
        if index >= 0 and ui.wslModeCombo.currentIndex() != index:
            ui.wslModeCombo.removeItem(index)
    editors = {key: getattr(ui, name) for key, name in _EDITORS.items()}
    editors.update(max_cores=self.maxCoresEdit, run_location=self.runLocationCombo,
                   staging_root=self.stagingRootEdit)
    self._fixedNotes, self._fixedEditors = {}, {}
    for key, reason in fixed.items():
        editor = editors[key]
        form = self.runsForm if editor.parent() is self.runsGroup else ui.v13FormLayout
        row, role = form.getWidgetPosition(editor)
        if row < 0:
            continue
        hidden = editor.isHidden()
        holder = QWidget(editor.parent())
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        form.removeWidget(editor)
        line.addWidget(editor, 1)
        editor.setVisible(not hidden)
        note = QLabel(reason, holder)
        note.setObjectName(f'fixed_{key}')
        setTone(note, 'muted')
        line.addWidget(note)
        form.setWidget(row, role, holder)
        self._fixedNotes[key], self._fixedEditors[key] = note, editor
    self.keepFixed()
    if fixed:
        for combo in (ui.solverBackendCombo, ui.executionModeCombo, ui.wslModeCombo):
            combo.currentIndexChanged.connect(lambda _i: self.keepFixed())


def keepFixed(self) -> None:
    """The fixed editors stay locked, and each note is shown with its editor, whatever the mode shows."""
    for key, editor in self._fixedEditors.items():
        editor.setEnabled(False)
        editor.setToolTip(self._fixedNotes[key].text())
        self._fixedNotes[key].setVisible(not editor.isHidden())


def _withRuns(init):
    @functools.wraps(init)
    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        _buildRuns(self)
        stored = getattr(self, '_openedOn', {})      # the answer of solver_environment.get (fill)
        _fillRuns(self, stored)
        _showSource(self, stored)
    return __init__


_fillEnvironment = SettingsSolverEnvironmentDialog.fill


def _fillWithRuns(self, stored: dict) -> None:
    self._openedOn = stored
    _fillEnvironment(self, stored)
    if hasattr(self, 'runsGroup'):
        _fillRuns(self, stored)


_fillWithRuns.__doc__ = _fillEnvironment.__doc__
SettingsSolverEnvironmentDialog.fill = _fillWithRuns
_environmentValues = SettingsSolverEnvironmentDialog.values
_acceptUnlessRefused = SettingsSolverEnvironmentDialog.accept


def _valuesWithRuns(self) -> dict:
    out = _environmentValues(self)
    cores = self.maxCoresEdit.text().strip()
    out.update(max_cores=int(cores) if cores.isdigit() else (cores or None),
               run_location=self.runLocationCombo.currentData(),
               staging_root=self.stagingRootEdit.text().strip())
    return out


def _accept(self):
    from foamflow.commands.errors import CommandError
    try:
        _acceptUnlessRefused(self)
    except CommandError as refused:
        texts = [e.get('message', '') for e in getattr(refused, 'errors', None) or refused.details.get('errors') or ()]
        QMessageBox.critical(self, self.tr('Solver Environment'), '\n'.join(t for t in texts if t) or refused.message)


_valuesWithRuns.__doc__ = _environmentValues.__doc__
SettingsSolverEnvironmentDialog.values = _valuesWithRuns
SettingsSolverEnvironmentDialog.accept = _accept
SettingsSolverEnvironmentDialog.syncRuns = syncRuns
SettingsSolverEnvironmentDialog.keepFixed = keepFixed
SettingsSolverEnvironmentDialog.__init__ = _fitToContent(_withRuns(SettingsSolverEnvironmentDialog.__init__))
