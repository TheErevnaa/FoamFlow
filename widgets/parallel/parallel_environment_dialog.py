#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path

import qasync
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (QDialog, QMessageBox, QLabel, QPushButton,
                               QHBoxLayout, QRadioButton, QGroupBox, QFormLayout,
                               QComboBox, QLineEdit, QCheckBox, QTableWidget,
                               QTableWidgetItem, QHeaderView, QVBoxLayout)

from foamflow_core.mpi import ParallelType
from foamflow_core.openfoam.dictionary.decomposePar_dict import (parseDivisions, isValidOrder, DecomposeParDict,
                                                                  NESTED_METHODS)
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.parallel_workspace import processor_directories
from foamflow.services.local_parallel_service import LocalParallelService
from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
from .parallel_environment_dialog_ui import Ui_parallelEnvironmentDialog


class ParallelEnvironmentDialog(QDialog):
    def __init__(self, parent, environment, decomposition=None):
        """Constructs parallel environment dialog.

        ``decomposition`` is {'method', 'n', 'order'} (scotch when omitted).
        """
        super().__init__(parent)

        self._parent = parent
        self._environment = environment
        self._decomposition = {'method': 'scotch', 'n': '', 'order': 'xyz'}
        if decomposition:
            self._decomposition.update({k: (v if k == 'extra' else str(v)) for k, v in decomposition.items() if v is not None})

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

        # decomposeParDict method (GG-170 family): scotch needs no
        # coefficients; simple/hierarchical need n (nx ny nz, product = MPI
        # processes) and hierarchical also an order (permutation of xyz).
        self._decompositionGroup = QGroupBox(self.tr('Decomposition'), self)
        self._decompositionGroup.setObjectName('decompositionGroup')
        decompositionForm = QFormLayout(self._decompositionGroup)
        self._methodCombo = QComboBox(self._decompositionGroup)
        self._methodCombo.setObjectName('decomposeMethod')
        for method in ('scotch', 'simple', 'hierarchical', 'random', 'none',  # GAP-V01-84/85: none.C, random.C; no metis (FF-H1357: stub only, etc/bashrc:107)
                       'multiLevel', 'structured'):  # GAP-V01-83: multiLevel.C:248-281; GAP-V01-86: structured.C:57-66
            self._methodCombo.addItem(method, method)
        self._divisionsEdit = QLineEdit(self._decompositionGroup)
        self._divisionsEdit.setObjectName('decomposeN')
        self._divisionsEdit.setPlaceholderText('nx ny nz')
        self._orderEdit = QLineEdit(self._decompositionGroup)
        self._orderEdit.setObjectName('decomposeOrder')
        self._orderEdit.setPlaceholderText('xyz')
        decompositionForm.addRow(self.tr('Method'), self._methodCombo)
        self._divisionsLabel = QLabel(self.tr('Divisions (n)'), self._decompositionGroup)
        self._orderLabel = QLabel(self.tr('Order'), self._decompositionGroup)
        decompositionForm.addRow(self._divisionsLabel, self._divisionsEdit)
        decompositionForm.addRow(self._orderLabel, self._orderEdit)
        # GAP-V01-85: random reads seed (label, optional; clock-based default, random.C:61-63).
        self._seedEdit = QLineEdit(self._decompositionGroup)
        self._seedEdit.setObjectName('decomposeSeed')
        self._seedEdit.setValidator(QIntValidator(0, 2147483647, self))
        self._seedEdit.setPlaceholderText(self.tr('empty = clock-based'))
        self._seedLabel = QLabel(self.tr('Seed'), self._decompositionGroup)
        decompositionForm.addRow(self._seedLabel, self._seedEdit)
        # GAP-V01-83: multiLevel levels, one row per level (multiLevel.C:255-261): method, sub-domains,
        # and for simple / hierarchical the divisions (and order); the sub-domains multiply to the
        # MPI processes (multiLevel.C:264-280).
        self._levelsGroup = QGroupBox(self.tr('Levels'), self._decompositionGroup)
        self._levelsGroup.setObjectName('decomposeLevels')
        levelsLayout = QVBoxLayout(self._levelsGroup)
        self._levelsTable = QTableWidget(0, 4, self._levelsGroup)
        self._levelsTable.setObjectName('decomposeLevelsTable')
        self._levelsTable.setHorizontalHeaderLabels(
            [self.tr('Method'), self.tr('Sub-domains'), self.tr('Divisions (n)'), self.tr('Order')])
        self._levelsTable.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._levelsTable.verticalHeader().setVisible(False)
        self._levelsTable.setToolTip(self.tr(
            'Each level splits every sub-domain of the level above. The sub-domains of all levels '
            'multiply to the number of MPI processes. Divisions apply to simple and hierarchical, '
            'order to hierarchical.'))
        levelsLayout.addWidget(self._levelsTable)
        levelButtons = QHBoxLayout()
        self._addLevelButton = QPushButton(self.tr('Add Level'), self._levelsGroup)
        self._removeLevelButton = QPushButton(self.tr('Remove Level'), self._levelsGroup)
        levelButtons.addWidget(self._addLevelButton)
        levelButtons.addWidget(self._removeLevelButton)
        levelButtons.addStretch()
        levelsLayout.addLayout(levelButtons)
        decompositionForm.addRow(self._levelsGroup)
        # GAP-V01-86: structured reads patches, then the nested method from structuredCoeffs
        # (structured.C:57-66).
        self._structuredGroup = QGroupBox(self.tr('Structured'), self._decompositionGroup)
        self._structuredGroup.setObjectName('decomposeStructured')
        structuredForm = QFormLayout(self._structuredGroup)
        self._structuredPatchesEdit = QLineEdit(self._structuredGroup)
        self._structuredPatchesEdit.setObjectName('structuredPatches')
        self._structuredPatchesEdit.setPlaceholderText(self.tr('patch names, space separated'))
        self._structuredPatchesEdit.setToolTip(self.tr(
            'The cell layer next to these patches is decomposed; the cells above follow their column.'))
        self._structuredPatchesButton = QPushButton(self.tr('Select...'), self._structuredGroup)
        patchesRow = QHBoxLayout()
        patchesRow.addWidget(self._structuredPatchesEdit)
        patchesRow.addWidget(self._structuredPatchesButton)
        self._structuredMethodCombo = QComboBox(self._structuredGroup)
        self._structuredMethodCombo.setObjectName('structuredMethod')
        for method in NESTED_METHODS:
            self._structuredMethodCombo.addItem(method, method)
        self._structuredDivisionsEdit = QLineEdit(self._structuredGroup)
        self._structuredDivisionsEdit.setObjectName('structuredN')
        self._structuredDivisionsEdit.setPlaceholderText('nx ny nz')
        self._structuredOrderEdit = QLineEdit(self._structuredGroup)
        self._structuredOrderEdit.setObjectName('structuredOrder')
        self._structuredOrderEdit.setPlaceholderText('xyz')
        self._structuredDivisionsLabel = QLabel(self.tr('Divisions (n)'), self._structuredGroup)
        self._structuredOrderLabel = QLabel(self.tr('Order'), self._structuredGroup)
        structuredForm.addRow(self.tr('Patches'), patchesRow)
        structuredForm.addRow(self.tr('Method'), self._structuredMethodCombo)
        structuredForm.addRow(self._structuredDivisionsLabel, self._structuredDivisionsEdit)
        structuredForm.addRow(self._structuredOrderLabel, self._structuredOrderEdit)
        decompositionForm.addRow(self._structuredGroup)
        # GAP-V01-91..94: constraints (decompositionConstraints/*/*Constraint.H).
        self._constraintsGroup = QGroupBox(self.tr('Constraints'), self._decompositionGroup)
        self._constraintsGroup.setObjectName('decomposeConstraints')
        constraintsForm = QFormLayout(self._constraintsGroup)
        self._preserveBaffles = QCheckBox(self.tr('Keep baffle faces on one processor'), self._constraintsGroup)
        self._preserveBaffles.setObjectName('preserveBaffles')
        self._refinementHistory = QCheckBox(
            self.tr('Keep cells from the same refined cell on one processor'), self._constraintsGroup)
        self._refinementHistory.setObjectName('refinementHistory')
        self._preservePatchesEdit = QLineEdit(self._constraintsGroup)
        self._preservePatchesEdit.setObjectName('preservePatches')
        self._preservePatchesEdit.setPlaceholderText(self.tr('patch names, space separated'))
        self._preservePatchesEdit.setToolTip(self.tr(
            'Keeps the cells on both sides of these (cyclic) patches on one processor.'))
        self._preserveFaceZonesEdit = QLineEdit(self._constraintsGroup)
        self._preserveFaceZonesEdit.setObjectName('preserveFaceZones')
        self._preserveFaceZonesEdit.setPlaceholderText(self.tr('face zone names, space separated'))
        self._preserveFaceZonesEdit.setToolTip(self.tr(
            'Keeps the cells on both sides of these face zones on one processor.'))
        constraintsForm.addRow(self._preserveBaffles)
        constraintsForm.addRow(self._refinementHistory)
        constraintsForm.addRow(self.tr('Keep patches together'), self._preservePatchesEdit)
        constraintsForm.addRow(self.tr('Keep face zones together'), self._preserveFaceZonesEdit)
        decompositionForm.addRow(self._constraintsGroup)
        self._ui.verticalLayout_5.insertWidget(1, self._decompositionGroup)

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

    def decomposition(self) -> dict:
        return dict(self._decomposition)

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
        self._methodCombo.currentIndexChanged.connect(self._syncDecompositionControls)
        self._structuredMethodCombo.currentIndexChanged.connect(self._syncDecompositionControls)
        self._addLevelButton.clicked.connect(lambda: self._addLevel())
        self._removeLevelButton.clicked.connect(self._removeLevel)
        self._structuredPatchesButton.clicked.connect(self._pickStructuredPatches)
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

        decomposition = self._readDecomposition(numCores)
        if decomposition is None:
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
            self._decomposition = decomposition

            # Keep the settings dialog open after Apply so reconstruction and
            # status controls remain available.  MainWindow listens for this
            # signal and performs any required local decomposition refresh.
            self.accepted.emit()
        finally:
            self._ui.applyButton.setEnabled(True)

    def _readDecomposition(self, numCores):
        method = self._methodCombo.currentData() or 'scotch'
        if numCores <= 1:
            return {'method': 'scotch', 'n': '', 'order': 'xyz'}
        extra = self._readExtra(method)
        if extra is None:
            return None
        if method in ('multiLevel', 'structured'):  # GAP-V01-83, GAP-V01-86: checked as the writer checks
            try:
                DecomposeParDict(None, numCores=numCores, method=method,
                                 levels=extra.get('levels'), structured=extra.get('structured'))
            except ValueError as error:
                QMessageBox.critical(self, self.tr('Input Error'), str(error))
                return None
            return {'method': method, 'n': '', 'order': 'xyz', 'extra': extra}
        if method in ('scotch', 'none', 'random'):
            return {'method': method, 'n': '', 'order': 'xyz', **({'extra': extra} if extra else {})}
        divisions = parseDivisions(self._divisionsEdit.text())
        if divisions is None:
            QMessageBox.critical(
                self, self.tr('Input Error'),
                self.tr('Enter three positive integer divisions (nx ny nz).'))
            return None
        if divisions[0] * divisions[1] * divisions[2] != numCores:
            QMessageBox.critical(
                self, self.tr('Input Error'),
                self.tr('The divisions must multiply to the number of MPI processes ({0}).').format(numCores))
            return None
        order = self._orderEdit.text().strip() or 'xyz'
        if method == 'hierarchical' and not isValidOrder(order):
            QMessageBox.critical(
                self, self.tr('Input Error'),
                self.tr('The order must be a permutation of xyz.'))
            return None
        return {'method': method, 'n': ' '.join(str(d) for d in divisions), 'order': order,
                **({'extra': extra} if extra else {})}

    def _readExtra(self, method):
        """The random seed and the constraints; None after an input error."""
        extra = {}
        if method == 'random' and self._seedEdit.text().strip():
            extra['seed'] = self._seedEdit.text().strip()
        if method == 'multiLevel':
            extra['levels'] = [self._level(row) for row in range(self._levelsTable.rowCount())]
        if method == 'structured':
            structured = {'patches': self._structuredPatchesEdit.text().replace(',', ' ').split(),
                          'method': self._structuredMethodCombo.currentData() or 'scotch'}
            if structured['method'] in ('simple', 'hierarchical'):
                structured['divisions'] = ' '.join(self._structuredDivisionsEdit.text().replace(
                    '(', ' ').replace(')', ' ').split())
            if structured['method'] == 'hierarchical':
                structured['order'] = self._structuredOrderEdit.text().strip() or 'xyz'
            extra['structured'] = structured
        constraints = {}
        if self._preserveBaffles.isChecked():
            constraints['preserveBaffles'] = True
        if self._refinementHistory.isChecked():
            constraints['refinementHistory'] = True
        for key, edit, label in (('preservePatches', self._preservePatchesEdit, self.tr('patch')),
                                 ('preserveFaceZones', self._preserveFaceZonesEdit, self.tr('face zone'))):
            names = []
            for name in edit.text().replace(',', ' ').split():
                if any(c in name for c in '(){}";\''):
                    QMessageBox.critical(
                        self, self.tr('Input Error'),
                        self.tr('Enter {0} names separated by spaces; "{1}" is not a name.').format(label, name))
                    return None
                # an unquoted word is a literal name, a quoted string a regular expression (wordRe)
                names.append(f'"{name}"' if any(c in name for c in '*?.|[]+^$') else name)
            if names:
                constraints[key] = names
        if constraints:
            extra['constraints'] = constraints
        return extra

    def _addLevel(self, method='scotch', n='', divisions='', order=''):
        row = self._levelsTable.rowCount()
        self._levelsTable.insertRow(row)
        combo = QComboBox(self._levelsTable)
        for name in NESTED_METHODS:
            combo.addItem(name, name)
        self._levelsTable.setCellWidget(row, 0, combo)
        for column in (1, 2, 3):
            self._levelsTable.setItem(row, column, QTableWidgetItem(''))
        self._setLevel(row, method, n, divisions, order)

    def _removeLevel(self):
        row = self._levelsTable.currentRow()
        self._levelsTable.removeRow(row if row >= 0 else self._levelsTable.rowCount() - 1)

    def _setLevel(self, row, method, n, divisions='', order=''):
        combo = self._levelsTable.cellWidget(row, 0)
        combo.setCurrentIndex(max(0, combo.findData(method)))
        for column, text in ((1, n), (2, divisions), (3, order)):
            self._levelsTable.item(row, column).setText(str(text or ''))

    def _level(self, row) -> dict:
        def text(column):
            item = self._levelsTable.item(row, column)
            return item.text().strip() if item is not None else ''
        level = {'method': self._levelsTable.cellWidget(row, 0).currentData() or 'scotch', 'n': text(1)}
        if level['method'] in ('simple', 'hierarchical'):
            level['divisions'] = ' '.join(text(2).replace('(', ' ').replace(')', ' ').split())
        if level['method'] == 'hierarchical':
            level['order'] = text(3) or 'xyz'
        return level

    def _pickStructuredPatches(self):
        from foamflow.view.widgets.patch_picker_dialog import PatchPickerDialog
        dialog = PatchPickerDialog(self.tr('Structured Decomposition Patches'),
                                   self._structuredPatchesEdit.text(), parent=self, separator=' ')
        if dialog.exec():
            self._structuredPatchesEdit.setText(dialog.selected_patches())

    def _syncDecompositionControls(self, _index=0):
        localMpi = self._ui.typeLocalMachine.isChecked()
        method = self._methodCombo.currentData() or 'scotch'
        self._decompositionGroup.setEnabled(localMpi)
        geometric = method in ('simple', 'hierarchical')
        self._divisionsEdit.setVisible(geometric)
        self._divisionsLabel.setVisible(geometric)
        self._orderEdit.setVisible(method == 'hierarchical')
        self._orderLabel.setVisible(method == 'hierarchical')
        self._seedEdit.setVisible(method == 'random')
        self._seedLabel.setVisible(method == 'random')
        self._levelsGroup.setVisible(method == 'multiLevel')
        self._structuredGroup.setVisible(method == 'structured')
        nested = self._structuredMethodCombo.currentData() or 'scotch'
        self._structuredDivisionsEdit.setVisible(nested in ('simple', 'hierarchical'))
        self._structuredDivisionsLabel.setVisible(nested in ('simple', 'hierarchical'))
        self._structuredOrderEdit.setVisible(nested == 'hierarchical')
        self._structuredOrderLabel.setVisible(nested == 'hierarchical')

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
        self._syncDecompositionControls()

    def _load(self):
        numCores = max(1, int(self._environment.np()))
        if numCores > 1 and self._ui.typeLocalMachine.isEnabled():
            self._lastParallelProcesses = min(numCores, self._maxProcesses)
            self._ui.typeLocalMachine.setChecked(True)
        else:
            self._serialRadio.setChecked(True)
        index = self._methodCombo.findData(self._decomposition.get('method', 'scotch'))
        self._methodCombo.setCurrentIndex(max(0, index))
        self._divisionsEdit.setText(self._decomposition.get('n', ''))
        self._orderEdit.setText(self._decomposition.get('order', 'xyz') or 'xyz')
        extra = self._decomposition.get('extra') or {}
        constraints = extra.get('constraints') or {}
        self._seedEdit.setText(str(extra.get('seed', '')))
        self._preserveBaffles.setChecked(bool(constraints.get('preserveBaffles')))
        self._refinementHistory.setChecked(bool(constraints.get('refinementHistory')))
        self._preservePatchesEdit.setText(' '.join(n.strip('"') for n in constraints.get('preservePatches') or ()))
        self._preserveFaceZonesEdit.setText(' '.join(n.strip('"') for n in constraints.get('preserveFaceZones') or ()))
        for level in extra.get('levels') or ({'method': 'scotch'}, {'method': 'scotch'}):
            self._addLevel(level.get('method', 'scotch'), level.get('n', ''),
                           level.get('divisions', ''), level.get('order', ''))
        structured = extra.get('structured') or {}
        self._structuredPatchesEdit.setText(' '.join(structured.get('patches') or ()))
        self._structuredMethodCombo.setCurrentIndex(
            max(0, self._structuredMethodCombo.findData(structured.get('method', 'scotch'))))
        self._structuredDivisionsEdit.setText(structured.get('divisions', ''))
        self._structuredOrderEdit.setText(structured.get('order', ''))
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


# --------------------------------------------------------------------------- #
# R-MW Q1 (owner decision 2026-11-19): Apply hands the window the values of
# parallel.environment.set and the operation runs the one preflight; the dialog no
# longer runs its own. The input checks and their boxes stay here, in the same order;
# the preflight's text, tooltip and failure box are this dialog's (showPreflight, which
# the window passes to the operation). With no project open the operation is not
# reachable and the former Apply (applyLocal: its own preflight) runs. EOF override; no
# line above moves.
# --------------------------------------------------------------------------- #
def _ParallelEnvironmentDialog_values(self, numCores) -> dict:
    """The dialog's widgets as the parameters of parallel.environment.set (texts as typed;
    the operation's rule reads them as _readDecomposition does)."""
    method = self._methodCombo.currentData() or 'scotch'
    values = {'np': int(numCores), 'method': method, 'divisions': self._divisionsEdit.text(),
              'order': self._orderEdit.text(), 'seed': self._seedEdit.text()}
    if method == 'multiLevel':
        values['levels'] = [self._level(row) for row in range(self._levelsTable.rowCount())]
    if method == 'structured':
        values['structured'] = {'patches': self._structuredPatchesEdit.text(),
                                'method': self._structuredMethodCombo.currentData() or 'scotch',
                                'divisions': self._structuredDivisionsEdit.text(),
                                'order': self._structuredOrderEdit.text()}
    values['constraints'] = {'preserveBaffles': self._preserveBaffles.isChecked(),
                             'refinementHistory': self._refinementHistory.isChecked(),
                             'preservePatches': self._preservePatchesEdit.text(),
                             'preserveFaceZones': self._preserveFaceZonesEdit.text()}
    return values


def _ParallelEnvironmentDialog_showPreflight(self, preflight) -> bool:
    """The operation's preflight, shown as Apply showed its own: the summary and the checks'
    details; a failed one in the same box. A passed one keeps the settings in the dialog
    (environment(), decomposition()), as before."""
    self._preflightLabel.setText(preflight.summary)
    self._preflightLabel.setToolTip('\n'.join(check.detail for check in preflight.checks))
    if not preflight.valid:
        QMessageBox.critical(self, self.tr('Local Execution Preflight Failed'), preflight.summary)
        return False
    pending = getattr(self, '_pendingApply', None) or {}
    if pending:
        self._environment.setNP(pending['np'])
        self._environment.setType(ParallelType.LOCAL_MACHINE)
        self._environment.setHosts('')
        self._decomposition = pending['decomposition']
    return True


def _ParallelEnvironmentDialog_setApplying(self, applying: bool) -> None:
    self._ui.applyButton.setEnabled(not applying)


def _operationReachable() -> bool:
    from foamflow.coredb import coredb
    return coredb.loaded()


async def _ParallelEnvironmentDialog_apply_routed(self):
    if not _operationReachable():
        return await _APPLY_LOCAL_RMW(self)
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

    decomposition = self._readDecomposition(numCores)
    if decomposition is None:
        return

    self._pendingApply = {'np': numCores, 'decomposition': decomposition,
                          'values': _ParallelEnvironmentDialog_values(self, numCores)}
    self._preflightLabel.setText(self.tr('Validating local execution environment...'))
    # Keep the settings dialog open after Apply. MainWindow listens for this signal and
    # runs parallel.environment.set (its preflight, then the apply).
    self.accepted.emit()


_APPLY_LOCAL_RMW = getattr(ParallelEnvironmentDialog.apply, '__wrapped__', ParallelEnvironmentDialog.apply)
ParallelEnvironmentDialog.applyLocal = ParallelEnvironmentDialog.apply
ParallelEnvironmentDialog.operationValues = _ParallelEnvironmentDialog_values
ParallelEnvironmentDialog.showPreflight = _ParallelEnvironmentDialog_showPreflight
ParallelEnvironmentDialog.setApplying = _ParallelEnvironmentDialog_setApplying
_apply_slot = qasync.asyncSlot()(_ParallelEnvironmentDialog_apply_routed)
_apply_slot.__wrapped__ = _ParallelEnvironmentDialog_apply_routed
ParallelEnvironmentDialog.apply = _apply_slot


# --------------------------------------------------------------------------- #
# GW.6 lane A (common/02_parallel_environment, owner-approved widget decision 2026-12-07):
# - MPI Processes sits in the Execution block under the Local MPI choice, with the V1 scope note after it;
# - MPI Processes and the Decomposition block are shown only for Local MPI (before: only greyed) -- driven by
#   the same radio Apply reads; a hidden field keeps its value and is still read and saved;
# - Constraints is a flat sub-section of Decomposition (no box inside a box);
# - 'Parallel result status', Reconstruct Latest and Reconstruct All get their own 'Processor results' block;
# - the live preflight message sits next to the Apply / Close buttons it refers to.
# Only widgets move: objectNames, signals, apply / operationValues / showPreflight are as before. EOF append.
# --------------------------------------------------------------------------- #
_gw6_parallel_init_before = ParallelEnvironmentDialog.__init__
_gw6_parallel_sync_before = ParallelEnvironmentDialog._syncDecompositionControls


def _gw6ParallelInit(self, *args, **kwargs):
    _gw6_parallel_init_before(self, *args, **kwargs)
    from PySide6.QtWidgets import QGroupBox, QSpacerItem, QVBoxLayout
    ui = self._ui
    contents = ui.verticalLayout_5
    # MPI Processes under the Local MPI radio, indented; the scope note closes the Execution block.
    contents.removeWidget(ui.widget)
    execution = ui.verticalLayout_4
    execution.insertWidget(execution.indexOf(ui.typeLocalMachine) + 1, ui.widget)
    ui.horizontalLayout.setContentsMargins(24, 0, 0, 0)
    contents.removeWidget(self._scopeLabel)
    execution.addWidget(self._scopeLabel)
    self._constraintsGroup.setFlat(True)
    # Processor results: the status line, then the two reconstruct buttons.
    for i in range(contents.count()):
        item = contents.itemAt(i)
        if item.layout() is not None and item.layout().indexOf(self._reconstructLatestButton) >= 0:
            buttons = contents.takeAt(i).layout()
            break
    else:
        buttons = None
    contents.removeWidget(self._resultLabel)
    results = QGroupBox(self.tr('Processor results'), ui.dialogContents)
    results.setObjectName('processorResultsGroup')
    resultsLayout = QVBoxLayout(results)
    resultsLayout.addWidget(self._resultLabel)
    if buttons is not None:
        buttons.setParent(None)
        resultsLayout.addLayout(buttons)
    contents.insertWidget(contents.indexOf(self._decompositionGroup) + 1, results)
    self._processorResultsGroup = results
    # The preflight message next to Apply / Close (it replaces the spacer that pushed them right).
    contents.removeWidget(self._preflightLabel)
    row = ui.horizontalLayout_2
    for i in range(row.count()):
        if isinstance(row.itemAt(i), QSpacerItem):
            row.takeAt(i)
            break
    self._preflightLabel.setParent(ui.widget_2)
    row.insertWidget(0, self._preflightLabel, 1)
    self._syncDecompositionControls()
    self.resize(self.width(), max(self.height(), self.sizeHint().height()))


def _gw6ParallelSync(self, _index=0):
    _gw6_parallel_sync_before(self, _index)
    localMpi = self._ui.typeLocalMachine.isChecked()
    self._decompositionGroup.setVisible(localMpi)
    self._ui.widget.setVisible(localMpi)


_gw6ParallelInit.__wrapped__ = _gw6_parallel_init_before
ParallelEnvironmentDialog.__init__ = _gw6ParallelInit
ParallelEnvironmentDialog._syncDecompositionControls = _gw6ParallelSync


# --------------------------------------------------------------------------- #
# Core limit (max_cores of the Solver Environment, or FOAMFLOW_MAX_CORES set by the program that
# started FoamFlow): MPI Processes accepts at most the limit, and the limit is named beside it
# ("Set by Erevnaa.AI: 8"). Without a limit the dialog is as before. EOF append.
# --------------------------------------------------------------------------- #
_core_limit_init_before = ParallelEnvironmentDialog.__init__


def _coreLimitInit(self, parent, environment, decomposition=None):
    from foamflow.coredb.app_settings import AppSettings, coreLimitLabel
    limit = AppSettings.getMaxCores()
    _core_limit_init_before(self, parent, environment, decomposition)
    self._coreLimitLabel = QLabel(coreLimitLabel(), self._ui.widget)
    self._coreLimitLabel.setObjectName('coreLimitLabel')
    self._ui.horizontalLayout.addWidget(self._coreLimitLabel)
    self._coreLimitLabel.setVisible(limit is not None)
    if limit is None or limit >= self._maxProcesses:
        return
    self._maxProcesses = limit
    self._lastParallelProcesses = min(self._lastParallelProcesses, limit)
    self._ui.numberOfCores.setValidator(QIntValidator(1, limit, self))
    if self._ui.typeLocalMachine.isChecked():
        self._ui.numberOfCores.setText(str(min(max(1, environment.np()), limit)))
    if limit < 2:
        self._serialRadio.setChecked(True)
        self._ui.typeLocalMachine.setEnabled(False)
        self._ui.typeLocalMachine.setToolTip(self.tr('Local MPI requires at least two cores. {0}').format(
            coreLimitLabel()))


_coreLimitInit.__wrapped__ = _core_limit_init_before
ParallelEnvironmentDialog.__init__ = _coreLimitInit
