#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QRadioButton, QCheckBox,
                                 QLabel, QDialogButtonBox, QGroupBox,
                                 QMessageBox)

from foamflow.coredb import coredb
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB
from widgets.async_message_box import AsyncMessageBox
from foamflow.view.theming import status_colors


class FlowTypeDialog(QDialog):
    """Dialog to toggle between Incompressible and Compressible flow type."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Flow Type'))
        self.setMinimumWidth(400)

        layout = QVBoxLayout(self)

        # Description
        desc = QLabel(self.tr(
            'Select the flow type for this simulation.\n'
            'This affects solver selection, material properties, '
            'and boundary condition options.'
        ))
        desc.setWordWrap(True)
        layout.addWidget(desc)

        # Radio buttons group
        group = QGroupBox(self.tr('Flow Type'))
        group_layout = QVBoxLayout(group)

        self._incompressible = QRadioButton(self.tr('Incompressible'))
        self._incompressible.setObjectName('incompressible')
        self._compressible = QRadioButton(self.tr('Compressible'))
        self._compressible.setObjectName('compressible')
        self._isothermal = QCheckBox(self.tr('Isothermal (no Energy equation)'))
        self._isothermal.setObjectName('isothermal')
        self._isothermal.setStyleSheet('margin-left: 20px;')
        self._isothermal.setEnabled(False)

        incomp_desc = QLabel(self.tr(
            '  For flows where density is constant or nearly constant.\n'
            '  Examples: low-speed aerodynamics, pipe flow, mixing.'
        ))
        incomp_desc.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')

        comp_desc = QLabel(self.tr(
            '  For flows where density varies significantly with '
            'pressure/temperature.\n'
            '  Examples: high-speed aerodynamics (M > 0.3), combustion, '
            'heat transfer.\n'
            '  Note: Compressible flow requires the Energy model unless running isothermal.'
        ))
        comp_desc.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')

        group_layout.addWidget(self._incompressible)
        group_layout.addWidget(incomp_desc)
        group_layout.addWidget(self._compressible)
        group_layout.addWidget(comp_desc)
        group_layout.addWidget(self._isothermal)
        layout.addWidget(group)

        # Warning label (hidden by default)
        self._warning = QLabel()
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

        # Connect signals for warning display
        self._compressible.toggled.connect(self._updateWarning)
        self._compressible.toggled.connect(self._onCompressibleToggled)
        self._incompressible.toggled.connect(self._updateWarning)
        self._isothermal.toggled.connect(self._updateWarning)

    def _onCompressibleToggled(self, checked):
        self._isothermal.setEnabled(checked)
        if not checked:
            self._isothermal.setChecked(False)

    def _load(self):
        """Load current flow type from CoreDB."""
        self._originalIsCompressible = GeneralDB.isCompressible()
        self._originalIsEnergyOn = ModelsDB.isEnergyModelOn()
        if self._originalIsCompressible:
            self._compressible.setChecked(True)
            self._isothermal.setEnabled(True)
            self._isothermal.setChecked(not self._originalIsEnergyOn)
        else:
            self._incompressible.setChecked(True)
            self._isothermal.setEnabled(False)
            self._isothermal.setChecked(False)

    def _updateWarning(self):
        """Show/hide warnings based on flow type change."""
        new_comp = self._compressible.isChecked()
        new_isothermal = self._isothermal.isChecked()
        from foamflow.openfoam.solver import previewSolver
        from foamflow.openfoam.capability_registry import format_solver_command

        try:
            preview_cmd = previewSolver(compressible=new_comp, energy_on=not new_isothermal if new_comp else None)
            preview_txt = format_solver_command(preview_cmd)
        except Exception as e:
            preview_txt = "No compatible solver"

        if new_comp and not self._originalIsCompressible:
            if new_isothermal:
                self._warning.setText(self.tr(
                    f'Switching to Compressible Isothermal will keep the Energy model disabled (Solver Preview: {preview_txt}). '
                    'This may affect material properties and boundary conditions.'
                ))
            else:
                self._warning.setText(self.tr(
                    f'Switching to Compressible Thermal will auto-enable the Energy '
                    f'model (Solver Preview: {preview_txt}). This may affect material properties and boundary '
                    f'conditions.'
                ))
            self._warning.show()
        elif not new_comp and self._originalIsCompressible:
            self._warning.setText(self.tr(
                f'Switching to Incompressible may invalidate '
                f'compressible-specific settings (Solver Preview: {preview_txt}).\n'
                'Please review material properties, boundary conditions, '
                'and energy settings after this change.'
            ))
            self._warning.show()
        else:
            self._warning.hide()

    @qasync.asyncSlot()
    async def _accept(self):
        """Apply flow type change to CoreDB with validation."""
        new_comp = self._compressible.isChecked()
        new_isothermal = self._isothermal.isChecked()

        # No change - just close
        if new_comp == self._originalIsCompressible and (not new_comp or (new_isothermal == (not self._originalIsEnergyOn))):
            self.accept()
            return

        # Confirm change
        result = await AsyncMessageBox().question(
            self,
            self.tr('Confirm Flow Type Change'),
            self.tr(
                'Changing the flow type may affect solver selection, '
                'material properties, boundary conditions, and energy '
                'settings.\n\n'
                'Are you sure you want to continue?'
            ),
            QMessageBox.Yes | QMessageBox.Cancel
        )
        if result != QMessageBox.Yes:
            return

        # Apply change (all writes must happen inside a CoreDB transaction)
        try:
            db = coredb.CoreDB()
            with db:
                if new_comp:
                    db.setValue(GeneralDB.GENERAL_XPATH + '/flowType', 'compressible')
                    if new_isothermal:
                        db.setValue(ModelsDB.ENERGY_MODELS_XPATH, 'off')
                    else:
                        db.setValue(ModelsDB.ENERGY_MODELS_XPATH, 'on')
                else:
                    db.setValue(GeneralDB.GENERAL_XPATH + '/flowType', 'incompressible')
        except Exception as e:
            QMessageBox.warning(self, self.tr("Save Error"), self.tr(f"Failed to persist flow type settings: {e}"))
            return

        # Show post-change info
        self._showPostChangeInfo(new_comp, new_isothermal)

        self.accept()

    def _showPostChangeInfo(self, is_compressible: bool, is_isothermal: bool):
        """Show compatibility information after flow type change."""
        messages = []

        if is_compressible:
            if is_isothermal:
                messages.append(self.tr(
                    'Energy model has been disabled for isothermal compressible flow.'
                ))
            else:
                messages.append(self.tr(
                    'Energy model has been enabled for compressible thermal flow.'
                ))
            messages.append(self.tr(
                'Please verify material properties include thermodynamic '
                'data (Cp, molecular weight, viscosity model).'
            ))
        else:
            messages.append(self.tr(
                'Please review boundary conditions - temperature BCs may '
                'need adjustment for incompressible flow.'
            ))

        if messages:
            msg = '\n'.join(f'• {m}' for m in messages)
            QMessageBox.information(
                self,
                self.tr('Post-Change Notes'),
                self.tr('Please review the following:\n\n') + msg
            )
