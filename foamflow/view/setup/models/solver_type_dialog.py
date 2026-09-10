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
        pb_desc.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')

        db_desc = QLabel(self.tr(
            '  Explicit density-based solver (shockFluid) using Kurganov-Tadmor schemes.\n'
            '  Suitable for high-speed compressible flows with shocks.'
        ))
        db_desc.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')

        # Prerequisite note — always visible below the density-based option
        self._prereqNote = QLabel(self.tr(
            '  \u24d8 Requires: Compressible flow \u2b29 Energy model enabled\n'
            '  (Any missing prerequisites will be enabled automatically on confirmation.)'
        ))
        self._prereqNote.setStyleSheet(
            'color: #7a8fa8; font-size: 10px; font-style: italic; padding-left: 4px;'
        )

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
        self._warning.setStyleSheet(
            'color: #FFA500; background: rgba(255,165,0,0.1); '
            'padding: 8px; border-radius: 4px;'
        )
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
        """Apply solver algorithm change to CoreDB, auto-enabling prerequisites if needed."""
        new_algo = SolverAlgorithm.DENSITY_BASED if self._densityBased.isChecked() else SolverAlgorithm.PRESSURE_BASED

        if new_algo == self._originalAlgorithm:
            self.accept()
            return

        is_compressible = GeneralDB.isCompressible()
        is_energy_on = ModelsDB.isEnergyModelOn()

        if new_algo == SolverAlgorithm.DENSITY_BASED:

            # Build list of what will be auto-enabled
            auto_enable = []
            if not is_compressible:
                auto_enable.append(self.tr('\u2022 Flow type \u2192 Compressible'))
            if not is_energy_on:
                auto_enable.append(self.tr('\u2022 Energy model \u2192 On'))

            # Build confirmation message
            confirm_parts = [
                self.tr(
                    'Density-based solver (shockFluid) uses fundamentally different numerical settings.\n'
                    'It requires explicit time-stepping with Co \u2264 0.5.\n'
                )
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

        # Write solver algorithm and auto-enable prerequisites in a single transaction
        try:
            db = coredb.CoreDB()
            with db:
                # Auto-enable missing prerequisites (density-based only)
                if new_algo == SolverAlgorithm.DENSITY_BASED:
                    if not is_compressible:
                        GeneralDB.setFlowType(compressible=True, db=db)
                    if not is_energy_on:
                        ModelsDB.setEnergyModel(enabled=True, db=db)

                db.setValue(GeneralDB.GENERAL_XPATH + '/solverAlgorithm', new_algo.value)

                mode = self._pressureModeCombo.currentData()
                if mode:
                    if not db.exists('/models/pressureMode'):
                        db.addElementFromString(
                            '/models', '<pressureMode xmlns="https://foamflow.org"/>')
                    db.setValue('/models/pressureMode', mode)
                elif db.exists('/models/pressureMode'):
                    # "Automatic" means *derive it*, so the stored override has to
                    # go. Skipping the write instead -- which is what the falsy
                    # guard used to do on its own -- left the previous explicit
                    # choice in place, so a user who picked p_rgh could never get
                    # back to the derived mode. Writing "" is not an option: the
                    # element is enumerated p|p_rgh|ph_rgh, so an empty value fails
                    # whole-document validation and CoreDB discards the entire save
                    # in silence, exactly as `reverseBurner` did.
                    db.removeElement('/models/pressureMode')

                # Force timeTransient to true if switching to density-based
                if new_algo == SolverAlgorithm.DENSITY_BASED:
                    db.setValue(GeneralDB.GENERAL_XPATH + '/timeTransient', 'true')
                    # Adjust maxCourantNumber to 0.5 in runCalculation
                    try:
                        db.setValue('/runCalculation/runConditions/maxCourantNumber', '0.5')
                    except Exception:
                        logger.debug("Path /runCalculation/runConditions/maxCourantNumber not found, skipping Co = 0.5 setting")
        except Exception as e:
            QMessageBox.warning(self, self.tr("Save Error"), self.tr(f"Failed to persist solver algorithm: {e}"))
            return

        self.accept()
