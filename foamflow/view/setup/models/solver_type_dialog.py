#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
import logging

logger = logging.getLogger(__name__)
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QRadioButton,
                               QLabel, QDialogButtonBox, QGroupBox,
                               QMessageBox)

from foamflow.coredb import coredb
from foamflow.coredb.general_db import GeneralDB, SolverAlgorithm
from foamflow.coredb.models_db import ModelsDB
from widgets.async_message_box import AsyncMessageBox
from foamflow.view.theming import status_colors
from foamflow.view.setup.models.themed_style import themedStyle, warningBoxStyle


class SolverTypeDialog(QDialog):
    """Dialog to choose between Pressure-based and Density-based solver algorithm.

    The Density-Based (shockFluid) option is always selectable. If the required
    prerequisites (Compressible flow + Energy model) are not already active, the
    user is prompted to enable them automatically on confirmation.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Solver Algorithm'))
        self.setMinimumWidth(450)

        layout = QVBoxLayout(self)

        # Description
        desc = QLabel(self.tr(
            'Select the solver algorithm for the simulation.'
        ))
        desc.setWordWrap(True)
        layout.addWidget(desc)

        # Pressure-variable mode (buoyant p_rgh / hydrostatic ph_rgh) —
        # canonical signal at /models/pressureMode read by the p/p_rgh writers
        # and solver selection. Every item's data must be a value the XSD
        # enumeration at /models/pressureMode accepts, or the whole-document
        # validation fails on save and CoreDB rolls the transaction back with
        # no error shown; test_pressure_mode_combo_is_schema_valid pins that.
        from PySide6.QtWidgets import QFormLayout, QComboBox
        self._pressureModeCombo = QComboBox(self)
        self._pressureModeCombo.setObjectName('pressureModeCombo')
        self._pressureModeCombo.addItem(self.tr('Automatic (physics-derived)'), '')
        self._pressureModeCombo.addItem('p_rgh', 'p_rgh')
        self._pressureModeCombo.addItem('ph_rgh', 'ph_rgh')
        self._pressureModeCombo.setToolTip(self.tr(
            'Pressure working-variable mode written to /models/pressureMode.'))
        pmForm = QFormLayout()
        pmForm.addRow(self.tr('Pressure Mode:'), self._pressureModeCombo)
        layout.addLayout(pmForm)

        # Radio buttons group
        group = QGroupBox(self.tr('Solver Algorithm'))
        group_layout = QVBoxLayout(group)

        self._pressureBased = QRadioButton(self.tr('Pressure-Based (PIMPLE)'))
        self._pressureBased.setObjectName('pressureBased')
        self._densityBased = QRadioButton(self.tr('Density-Based (Central-Upwind / KNP)'))
        self._densityBased.setObjectName('densityBased')

        pb_desc = QLabel(self.tr(
            '  Standard pressure-based solver using SIMPLE/PIMPLE.\n'
            '  Suitable for incompressible and compressible subsonic/transonic flows.'
        ))
        themedStyle(pb_desc, lambda: f'color: {status_colors.muted()}; font-size: 11px;')

        db_desc = QLabel(self.tr(
            '  Explicit density-based solver (shockFluid) using Kurganov-Tadmor schemes.\n'
            '  Suitable for high-speed compressible flows with shocks.'
        ))
        themedStyle(db_desc, lambda: f'color: {status_colors.muted()}; font-size: 11px;')

        # Prerequisite note — always visible below the density-based option
        self._prereqNote = QLabel(self.tr(
            '  \u24d8 Requires: Compressible flow \u2b29 Energy model enabled\n'
            '  (Any missing prerequisites will be enabled automatically on confirmation.)'
        ))
        themedStyle(self._prereqNote, lambda: f'color: {status_colors.muted()}; font-size: 10px; font-style: italic; padding-left: 4px;')

        group_layout.addWidget(self._pressureBased)
        group_layout.addWidget(pb_desc)
        group_layout.addWidget(self._densityBased)
        group_layout.addWidget(db_desc)
        group_layout.addWidget(self._prereqNote)
        layout.addWidget(group)

        # Warning label for Density-based (Co constraint)
        self._warning = QLabel(self.tr(
            'Warning: Density-based algorithm requires a maximum Courant number (Co) <= 0.5\n'
            'and must run with transient time stepping.'
        ))
        self._warning.setWordWrap(True)
        themedStyle(self._warning, warningBoxStyle)
        self._warning.hide()
        layout.addWidget(self._warning)

        # Buttons
        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        # Load current state
        self._load()

        # Connect signals
        self._densityBased.toggled.connect(self._updateWarning)
        self._pressureBased.toggled.connect(self._updateWarning)

    def _load(self):
        """Load current solver algorithm from CoreDB."""
        self._originalAlgorithm = GeneralDB.getSolverAlgorithm()

        # Density-based is always selectable — prerequisites auto-enabled on confirm.
        # No setEnabled(False) here.

        if self._originalAlgorithm == SolverAlgorithm.DENSITY_BASED:
            self._densityBased.setChecked(True)
        else:
            self._pressureBased.setChecked(True)

        try:
            mode = coredb.CoreDB().getValue('/models/pressureMode')
        except LookupError:
            mode = ''
        idx = self._pressureModeCombo.findData(mode or '')
        if idx >= 0:
            self._pressureModeCombo.setCurrentIndex(idx)

        self._updateWarning()

    def _updateWarning(self):
        """Show Courant/transient warning when density-based is selected."""
        if self._densityBased.isChecked():
            self._warning.show()
            self._prereqNote.show()
        else:
            self._warning.hide()
            # Keep prereq note always visible so users understand upfront
            self._prereqNote.show()

    @qasync.asyncSlot()
    async def _accept(self):
        """Apply the solver algorithm through models.solver_algorithm (plan, then
        save; a switch to density-based is confirmed and auto-enables its
        prerequisites in the same transaction)."""
        from foamflow.commands import CommandError, session
        new_algo = SolverAlgorithm.DENSITY_BASED if self._densityBased.isChecked() else SolverAlgorithm.PRESSURE_BASED
        params = {'algorithm': new_algo.value, 'pressure_mode': self._pressureModeCombo.currentData() or ''}
        try:
            plan = session().call('models.solver_algorithm.plan', {'algorithm': new_algo.value})
        except CommandError as e:      # FF-0869: the refusal's reason, not the diagnostics hook's generic notice
            QMessageBox.warning(self, self.tr('Solver Error'), str(e.cause or e))
            return

        if plan['confirm_required']:
            # Build list of what will be auto-enabled
            auto_enable = []
            if 'compressible' in plan['auto_enable']:
                auto_enable.append(self.tr('\u2022 Flow type \u2192 Compressible'))
            if 'energy' in plan['auto_enable']:
                auto_enable.append(self.tr('\u2022 Energy model \u2192 On'))

            # Build confirmation message
            confirm_parts = [
                self.tr(
                    'Density-based solver (shockFluid) uses fundamentally different numerical settings.\n'
                    'It requires explicit time-stepping with Co \u2264 0.5.\n'
                ), _oneWayNote(self)   # FF-0298: the switch is one-way
            ]
            if auto_enable:
                confirm_parts.append(self.tr('\nThe following settings will be enabled automatically:'))
                confirm_parts.extend(auto_enable)
                confirm_parts.append('')

            confirm_parts.append(self.tr(
                'Switching will also adjust your fvSchemes, fvSolution, and require transient time stepping.\n'
                'Are you sure you want to continue?'
            ))

            result = await AsyncMessageBox().question(
                self,
                self.tr('Confirm Solver Algorithm Change'),
                '\n'.join(confirm_parts),
                QMessageBox.Yes | QMessageBox.Cancel
            )
            if result != QMessageBox.Yes:
                return
            params['confirm'] = True

        # FA-A34-2: a Pressure Mode change alone is still saved (the command keeps the algorithm).
        try:
            session().call('models.solver_algorithm.save', params)
        except CommandError as e:
            what = plan['changes_algorithm']; return _showSaveError(self, e, what)  # FF-0296: next line never runs
            QMessageBox.warning(self, self.tr("Save Error"), self.tr("Failed to persist {0}: {1}").format(what, e.cause or e))
            return

        self.accept()


# FF-0295: the combo offers every stored value. A stored mode it does not list
# (the schema's `p`, which the General page offers on the same leaf) gets its own
# item before the load selects it, so an OK with nothing changed sends the stored
# value back instead of the combo's first item (which removed it).
_loadListedModesOnly = SolverTypeDialog._load


def _loadStoredMode(self):
    try:
        mode = coredb.CoreDB().getValue('/models/pressureMode')
    except LookupError:
        mode = ''
    if mode and self._pressureModeCombo.findData(mode) < 0:
        self._pressureModeCombo.addItem(mode, mode)
    return _loadListedModesOnly(self)


_loadStoredMode.__wrapped__ = _loadListedModesOnly
SolverTypeDialog._load = _loadStoredMode


# FF-0298 (owner's decision 2026-11-18): the switch to density-based stays one-way,
# and the confirmation says so. The text is the operation's description in words.
def _oneWayNote(self) -> str:
    return self.tr(
        'This switch is one-way: it turns on compressible flow, the energy model, transient time stepping '
        'and a maximum Courant number of 0.5.\nSwitching back to pressure-based does not turn any of them '
        'off again.\n'
    )


# FF-0296: the Save Error text is a fixed source string that tr() can match; the
# solver algorithm / pressure mode and the cause are placed into it afterwards.
def _showSaveError(dialog, error, changes_algorithm) -> None:
    what = dialog.tr('solver algorithm') if changes_algorithm else dialog.tr('pressure mode')
    QMessageBox.warning(dialog, dialog.tr('Save Error'),
                        dialog.tr('Failed to persist {0}: {1}').format(what, error.cause or error))

