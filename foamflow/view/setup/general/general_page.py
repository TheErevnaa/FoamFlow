#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""General setup page in Fluent workflow order.

Solver/formulation choices lead the page, followed by Time, Gravity and
Operating Conditions.  All preview values are derived from the controls that
are currently on screen, including unsaved wrapper changes.
"""
import logging
from pathlib import Path

import qasync
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from widgets.async_message_box import AsyncMessageBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.commands import session
from foamflow.coredb.general_db import GeneralDB, SolverAlgorithm
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.project import Project
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB
from foamflow.commands.errors import CommandError, PreconditionFailed
from foamflow.openfoam.feature_availability import (
    ApplicabilityState, FeatureAvailability,
)
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.theming import status_colors
from foamflow.view.setup.fit_label import FitLabel
from foamflow.view.setup.themed_style import themedStyle
from foamflow.view.setup.models.optional_leaf import read_optional_leaf
from .general_page_ui import Ui_GeneralPage


logger = logging.getLogger(__name__)
GRAVITY_XPATH = GeneralDB.OPERATING_CONDITIONS_XPATH + '/gravity'


class GeneralPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_GeneralPage()
        self._ui.setupUi(self)

        from foamflow.view.widgets.numeric_validators import (
            apply_numeric_validator_with_feedback,
        )
        apply_numeric_validator_with_feedback(
            self._ui.gravityX, 'direction', self.tr('Gravity X'),
            xpath=GRAVITY_XPATH + '/direction/x')
        apply_numeric_validator_with_feedback(
            self._ui.gravityY, 'direction', self.tr('Gravity Y'),
            xpath=GRAVITY_XPATH + '/direction/y')
        apply_numeric_validator_with_feedback(
            self._ui.gravityZ, 'direction', self.tr('Gravity Z'),
            xpath=GRAVITY_XPATH + '/direction/z')
        apply_numeric_validator_with_feedback(
            self._ui.operatingPressure, 'pressure', self.tr('Operating Pressure'),
            xpath=GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure')

        self._timeTransient = None
        self._addSolverFormulationGroup()
        self._addBuoyancyControl()
        self._connectSignalsSlots()
        self._updateEnabled()
        self._load()

    def _addSolverFormulationGroup(self):
        self._solverFormulationGroup = QGroupBox(
            self.tr('Solver & Formulation'), self)
        layout = QVBoxLayout(self._solverFormulationGroup)
        form = QFormLayout()

        self._flowTypeCombo = QComboBox(self._solverFormulationGroup)
        self._flowTypeCombo.setObjectName('flowType')
        self._flowTypeCombo.addItem(self.tr('Incompressible'), 'incompressible')
        self._flowTypeCombo.addItem(self.tr('Compressible'), 'compressible')
        self._flowTypeCombo.setToolTip(self.tr(
            'Select whether density is constant or pressure/temperature dependent.'))
        form.addRow(self.tr('Flow Type'), self._flowTypeCombo)

        # High-speed compressible flow. ONE flag covers transonic AND
        # supersonic: v13's pressure-based solvers use the same `transonic yes`
        # for forwardStep (M=3) and squareBend (M=0.99), so a three-way
        # subsonic/transonic/supersonic selector would imply a distinction the
        # solver does not make. Off by default, and only meaningful for a
        # compressible pressure-based case, so it is hidden otherwise.
        self._highSpeedCheck = QCheckBox(
            self.tr('High-speed flow (transonic / supersonic)'),
            self._solverFormulationGroup)
        self._highSpeedCheck.setObjectName('highSpeedCompressible')
        self._highSpeedCheck.setToolTip(self.tr(
            'Use the compressible flux linearisation in the pressure equation '
            '(transonic yes) and a matching asymmetric pressure solver. Needed '
            'when the flow reaches or exceeds the speed of sound ANYWHERE in '
            'the domain - including internally, where the boundaries alone '
            'cannot reveal it.'))
        form.addRow('', self._highSpeedCheck)

        self._solverAlgorithmCombo = QComboBox(self._solverFormulationGroup)
        self._solverAlgorithmCombo.setObjectName('solverAlgorithm')
        self._solverAlgorithmCombo.addItem(
            self.tr('Pressure-based (PIMPLE)'), SolverAlgorithm.PRESSURE_BASED.value)
        self._solverAlgorithmCombo.addItem(
            self.tr('Density-based (central-upwind)'), SolverAlgorithm.DENSITY_BASED.value)
        self._solverAlgorithmCombo.setToolTip(self.tr(
            'Density-based formulation requires compressible, transient flow '
            'with the Energy model enabled.'))
        form.addRow(self.tr('Solver Algorithm'), self._solverAlgorithmCombo)
        layout.addLayout(form)

        self._advancedSolverGroup = CollapsibleGroup(
            self.tr('Advanced'), 'generalAdvancedSolver', self._solverFormulationGroup)
        advanced_body = QWidget(self._advancedSolverGroup.body())
        advanced_form = QFormLayout(advanced_body)
        self._solverWrapperCombo = QComboBox(advanced_body)
        self._solverWrapperCombo.setObjectName('solverWrapper')
        self._solverWrapperCombo.addItem(self.tr('Normal simulation'), '')
        self._solverWrapperCombo.addItem(
            self.tr('Function objects only (frozen fields — advanced)'), 'functions')
        self._solverWrapperCombo.setToolTip(self.tr(
            'Advanced: runs solver functions with the resolved solver module as '
            'subSolver. Flow fields remain frozen.'))
        advanced_form.addRow(self.tr('Solver Wrapper'), self._solverWrapperCombo)
        self._advancedSolverGroup.setBodyWidget(advanced_body)
        layout.addWidget(self._advancedSolverGroup)

        self._solverPreview = CollapsibleGroup(
            self.tr('Generated OpenFOAM v13 Case Settings (read-only)'),
            'generalSolverPreview',
            self._solverFormulationGroup)
        self._solverPreview.setCollapsed(False)
        self._solverPreview.setToolTip(self.tr(
            'Derived from the on-screen selections; this panel never writes data.'))
        preview_body = QWidget(self._solverPreview.body())
        preview_layout = QFormLayout(preview_body)
        # in a narrow settings sheet the values go under their labels
        preview_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        from PySide6.QtGui import QFont
        mono = QFont('Consolas', 10)

        def _row(label):
            value = FitLabel('', preview_body)
            value.setFont(mono)
            # values are read-out text: the primary colour (the muted one is 2.9:1 on this panel)
            themedStyle(value, lambda: f'color: {status_colors.primary()}; padding: 2px;')
            value.setTextInteractionFlags(value.textInteractionFlags())
            preview_layout.addRow(self.tr(label), value)
            return value

        self._execLabel = _row('Execution:')
        self._execFailed = False
        themedStyle(self._execLabel, self._execStyle)
        self._moduleLabel = _row('Solver Module:')
        self._appLabel = _row('Application:')
        self._flowFamilyLabel = _row('Flow Family:')
        self._timeModeLabel = _row('Time Mode:')
        self._solverAlgorithmLabel = _row('Solver Algorithm:')
        self._solverWrapperLabel = _row('Solver Wrapper:')
        self._regionMaterialLabel = _row('Regions / Materials:')
        self._turbulenceLabel = _row('Turbulence:')
        self._solverPreview.setBodyWidget(preview_body)
        layout.addWidget(self._solverPreview)
        # the longest item must not set the sheet's width (340-380 px in the
        # shell): the selects elide when the sheet is narrow, open full width
        for box in self._solverFormulationGroup.findChildren(QComboBox):
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(12)
            box.view().setMinimumWidth(box.view().sizeHintForColumn(0) + 24)

        # Designer order: title, separator, Time, Gravity, Operating, stretch.
        self.layout().insertWidget(2, self._solverFormulationGroup)

        self._flowTypeCombo.currentIndexChanged.connect(self._updateSolverPreview)
        self._flowTypeCombo.currentIndexChanged.connect(self._updateHighSpeedVisible)
        self._solverAlgorithmCombo.currentIndexChanged.connect(self._updateHighSpeedVisible)
        self._solverAlgorithmCombo.currentIndexChanged.connect(
            self._onSolverAlgorithmChanged)
        self._solverWrapperCombo.currentIndexChanged.connect(self._updateSolverPreview)
        self._ui.steady.toggled.connect(self._updateSolverPreview)
        self._ui.transient_.toggled.connect(self._updateSolverPreview)

    def _addBuoyancyControl(self):
        row = QWidget(self._ui.gravity)
        row.setObjectName('buoyancyForceApplicabilityRow')
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        self._buoyancyForceEnable = QCheckBox(
            self.tr('Buoyancy source (plain-p solvers)'), row)
        self._buoyancyForceEnable.setObjectName('buoyancyForce')
        self._buoyancyForceEnable.setToolTip(self.tr(
            'Emit the buoyancyForce fvModel for a gravity-driven solver that uses p.'))
        # MA-070: buoyancyForce.C:52-60 optional phase / U names
        self._buoyancyNames = QLineEdit(row)
        self._buoyancyNames.setObjectName('buoyancyForceNames')
        self._buoyancyNames.setPlaceholderText('phase=water; U=Uw')
        self._buoyancyNames.setToolTip(self.tr('Optional key=value names: phase, U. Blank = v13 defaults.'))
        self._buoyancyInactiveBadge = QLabel(row)
        self._buoyancyInactiveBadge.setWordWrap(True)
        themedStyle(self._buoyancyInactiveBadge,
                    lambda: f'color: {status_colors.warning()}; font-style: italic;')
        self._buoyancyDeactivate = QPushButton(self.tr('Deactivate setting'), row)
        self._buoyancyDeactivate.setObjectName('buoyancyDeactivate')
        self._buoyancyDeactivate.clicked.connect(self._deactivateBuoyancy)
        row_layout.addWidget(self._buoyancyForceEnable)
        row_layout.addWidget(self._buoyancyNames)
        row_layout.addWidget(self._buoyancyInactiveBadge, 1)
        row_layout.addWidget(self._buoyancyDeactivate)
        self._ui.formLayout.addRow(row)
        self._buoyancyRow = row

        # Pressure Formulation (/models/pressureMode): the p_rgh / ph_rgh
        # working-variable split is BUOYANCY physics (ρgh), so the control
        # lives here in the gravity group and appears only when the buoyant
        # context is applicable — not as a generic always-on setting. The
        # combustion-specific 'reverseBurner' entry is added only while a
        # combustion model is active (see _updatePressureModeItems).
        pm_row = QWidget(self._ui.gravity)
        pm_row.setObjectName('pressureModeRow')
        pm_layout = QHBoxLayout(pm_row)
        pm_layout.setContentsMargins(0, 0, 0, 0)
        pm_label = QLabel(self.tr('Pressure Formulation:'), pm_row)
        self._pressureModeCombo = QComboBox(pm_row)
        self._pressureModeCombo.setObjectName('pressureMode')
        self._pressureModeCombo.setToolTip(self.tr(
            'Pressure working variable written to /models/pressureMode: '
            'Automatic derives it from physics; p_rgh / ph_rgh select the '
            'hydrostatic-split (buoyant) formulation explicitly.'))
        pm_layout.addWidget(pm_label)
        pm_layout.addWidget(self._pressureModeCombo, 1)
        self._ui.formLayout.addRow(pm_row)
        self._pressureModeRow = pm_row
        self._updatePressureModeItems()

        # GG-017: constant/hRef (h_ref.py) reads operatingConditions/
        # referenceHeight; its only control was OperatingConditionsDialog,
        # which nothing opens, so hRef was always 0. Shown beside gravity.
        self._referenceHeight = QLineEdit(self._ui.gravity)
        self._referenceHeight.setObjectName('referenceHeight')
        self._referenceHeight.setToolTip(self.tr(
            'Reference height hRef (m) of the hydrostatic split p_rgh = p - rho*g*(h - hRef); '
            'written to constant/hRef.'))
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(
            self._referenceHeight, 'generic', self.tr('Reference Height'),
            xpath=GeneralDB.OPERATING_CONDITIONS_XPATH + '/referenceHeight')
        self._ui.formLayout.addRow(self.tr('Reference Height (m)'), self._referenceHeight)

    def _updatePressureModeItems(self):
        """(Re)populate the pressure-mode combo; 'reverseBurner' is offered
        only while a combustion model is active."""
        current = self._pressureModeCombo.currentData()
        self._pressureModeCombo.blockSignals(True)
        self._pressureModeCombo.clear()
        # Schema enum (foamflow.cfg.xsd /models/pressureMode): p | p_rgh |
        # ph_rgh, default p. 'p' doubles as "automatic/static" — writers derive
        # the buoyant split from physics unless p_rgh/ph_rgh is forced here
        # (reverseBurner-style combustion cases force p_rgh).
        self._pressureModeCombo.addItem(self.tr('Static / automatic (p)'), 'p')
        self._pressureModeCombo.addItem('p_rgh', 'p_rgh')
        self._pressureModeCombo.addItem('ph_rgh', 'ph_rgh')
        idx = self._pressureModeCombo.findData(current)
        self._pressureModeCombo.setCurrentIndex(max(idx, 0))
        self._pressureModeCombo.blockSignals(False)

    @staticmethod
    def _combustionActive() -> bool:
        try:
            db = coredb.CoreDB()
            model = db.getValue('/models/combustionModels/model')
            return bool(model) and model not in ('off', 'none')
        except Exception:
            return False

    def _onSolverAlgorithmChanged(self):
        if self._solverAlgorithmCombo.currentData() == SolverAlgorithm.DENSITY_BASED.value:
            self._flowTypeCombo.setCurrentIndex(
                self._flowTypeCombo.findData('compressible'))
            self._ui.transient_.setChecked(True)
        self._updateSolverPreview()

    def _updateHighSpeedVisible(self):
        """Only meaningful for a compressible PRESSURE-based case.

        The density-based (shockFluid) formulation has no `transonic` pressure
        equation at all, so the control is hidden there rather than offered and
        ignored.
        """
        try:
            compressible = self._flowTypeCombo.currentData() == 'compressible'
            pressure_based = (self._solverAlgorithmCombo.currentData()
                              == SolverAlgorithm.PRESSURE_BASED.value)
            self._highSpeedCheck.setVisible(compressible and pressure_based)
        except Exception:
            logger.debug('high-speed visibility probe failed', exc_info=True)

    def _execStyle(self):
        if self._execFailed:
            return f'color: {status_colors.danger()}; font-weight: bold; padding: 2px;'
        return f'color: {status_colors.primary()}; padding: 2px;'

    def _updateSolverPreview(self):
        if not hasattr(self, '_execLabel'):
            return
        compressible = self._flowTypeCombo.currentData() == 'compressible'
        algorithm = self._solverAlgorithmCombo.currentData()
        wrapper = self._solverWrapperCombo.currentData() or ''
        try:
            from foamflow.openfoam.solver import previewSolver
            from foamflow.openfoam.capability_registry import format_solver_command
            solver_cmd = previewSolver(
                compressible=compressible,
                energy_on=(True if algorithm == SolverAlgorithm.DENSITY_BASED.value else None),
                solver_algorithm=algorithm)
            module = solver_cmd.solver_module or '-'
            app_name = solver_cmd.executable
            execution = (
                f'solver functions; subSolver {module};'
                if wrapper == 'functions'
                else format_solver_command(solver_cmd))
            self._execFailed = False
        except Exception as exc:
            execution = self.tr('Blocker / Error: {0}').format(str(exc))
            module = '-'
            app_name = '-'
            self._execFailed = True

        self._execLabel.setStyleSheet(self._execStyle())
        self._execLabel.setText(execution)
        self._moduleLabel.setText(module)
        self._appLabel.setText(app_name)
        self._flowFamilyLabel.setText(
            'compressible' if compressible else 'incompressible')
        self._timeModeLabel.setText(
            'transient' if self._ui.transient_.isChecked() else 'steady')
        self._solverAlgorithmLabel.setText(self._solverAlgorithmCombo.currentText())
        self._solverWrapperLabel.setText(
            'functions' if wrapper == 'functions' else self.tr('normal'))
        self._regionMaterialLabel.setText(self._derivedRegionsMaterials())
        self._turbulenceLabel.setText(self._derivedTurbulence())

    def _derivedRegionsMaterials(self):
        from foamflow.coredb.region_db import RegionDB
        db = coredb.CoreDB()
        try:
            regions = db.getRegions()
        except Exception:
            return '-'
        parts = []
        for rname in regions:
            try:
                material = RegionDB.getMaterial(rname)
            except Exception:
                material = ''
            label = rname or 'default'
            parts.append(f'{label} ({material})' if material else label)
        return ', '.join(parts) if parts else '-'

    def _derivedTurbulence(self):
        try:
            from foamflow.openfoam.backend import get_backend, OpenFoamBackend
            simulation = TurbulenceModelsDB.getSimulationType()
            if get_backend() == OpenFoamBackend.OPENFOAM_V13:
                return f'{TurbulenceModelsDB.getModelKey()} ({simulation})'
            return simulation
        except Exception:
            return '-'

    def _updateBuoyancyApplicability(self):
        availability = FeatureAvailability.from_db()
        self._buoyancyState = availability.state('buoyancy_force')
        configured = availability.configured('buoyancy_force')
        self._buoyancyForceEnable.setChecked(configured)
        self._buoyancyNames.setText(read_optional_leaf(coredb.CoreDB(), '/models/buoyancyForceNames'))
        if self._buoyancyState is ApplicabilityState.ACTIVE:
            self._buoyancyRow.show()
            self._buoyancyForceEnable.setEnabled(True)
            self._buoyancyInactiveBadge.hide()
            self._buoyancyDeactivate.hide()
        elif self._buoyancyState is ApplicabilityState.INACTIVE_CONFIGURED:
            self._buoyancyRow.show()
            self._buoyancyForceEnable.setEnabled(False)
            from foamflow.view.setup.models.fvmodel_editor import inactive_badge_text
            self._buoyancyInactiveBadge.setText(inactive_badge_text(self, availability, 'buoyancy_force'))  # FF-0801
            self._buoyancyInactiveBadge.show()
            self._buoyancyDeactivate.show()
        else:
            self._buoyancyRow.hide()

        # Pressure Formulation follows the same contextual gating: visible for
        # a buoyant-applicable setup OR while combustion is active (the
        # reverseBurner formulation) OR when a non-default mode is already
        # configured (so it can be inspected/reverted).
        try:
            configured_mode = coredb.CoreDB().getValue('/models/pressureMode')
        except Exception:
            configured_mode = ''
        self._updatePressureModeItems()
        if (self._buoyancyState in (ApplicabilityState.ACTIVE,
                                    ApplicabilityState.INACTIVE_CONFIGURED)
                or self._combustionActive()
                or (configured_mode or 'p') != 'p'):
            self._pressureModeRow.show()
        else:
            self._pressureModeRow.hide()

    def _deactivateBuoyancy(self):
        """The "Deactivate setting" button: a buoyancy source configured but
        inactive for the current solver family is turned off."""
        try:
            session().call('general.buoyancy.deactivate', {'label': self.tr('Buoyancy Force')})
        except CommandError as e:      # FF-0869: the refusal's reason, not the diagnostics hook's generic notice
            QMessageBox.warning(self, self.tr('Buoyancy Force'), str(getattr(e, 'cause', None) or e))
        self._updateBuoyancyApplicability()

    def settings(self) -> dict:
        """The values on the page, as the plain dict ``general.settings.set`` takes.

        The page sends what it shows; the command decides what is kept:
        high_speed only for a compressible case (the box is hidden otherwise),
        buoyancy_force and its names only while the buoyancy source applies to
        the settings being saved (the row is hidden or disabled otherwise), and
        energy on for the density-based algorithm."""
        return {
            'time_transient': self._ui.transient_.isChecked(),
            'gravity': [self._ui.gravityX.text(), self._ui.gravityY.text(), self._ui.gravityZ.text()],
            'operating_pressure': self._ui.operatingPressure.text(),
            'reference_height': self._referenceHeight.text(),
            'flow_type': self._flowTypeCombo.currentData(),
            **_highSpeedIfShown(self),   # the box is offered only for a compressible flow (API_CONVENTIONS.md 4.3)
            'solver_algorithm': self._solverAlgorithmCombo.currentData(),
            'solver_wrapper': self._solverWrapperCombo.currentData() or '',
            'pressure_mode': self._pressureModeCombo.currentData() or 'p',
            'buoyancy_force': self._buoyancyForceEnable.isChecked(),
            'buoyancy_force_names': self._buoyancyNames.text(),
        }

    def _labels(self) -> dict:
        """The words a refusal names each value by (the page's, translated)."""
        return {
            'time_transient': self.tr('Time Transient'),
            'gravity_x': self.tr('Gravity X'),
            'gravity_y': self.tr('Gravity Y'),
            'gravity_z': self.tr('Gravity Z'),
            'operating_pressure': self.tr('Operating Pressure'),
            'reference_height': self.tr('Reference Height'),
            'buoyancy_force': self.tr('Buoyancy Force'),
            'buoyancy_force_names': self.tr('Buoyancy Force Field Names'),
        }

    @staticmethod
    def _saveErrorText(exc) -> str:
        """What the page shows for a refused save: the first refused value in
        the window writer's words (its label and the store's reason) when the
        values were refused; for a failure while the formulation was written,
        the failure itself (nothing of the save is kept either way)."""
        errors = getattr(exc, 'errors', None) or []
        if errors and errors[0].get('message'):
            return errors[0]['message']
        cause = getattr(exc, 'cause', None)
        if cause is not None:
            return str(cause) or repr(cause)
        return exc.message

    @qasync.asyncSlot()
    async def save(self):
        """One save is ``general.settings.set`` (the rule and its order are in
        foamflow/commands/general/rules.py and ops.py): time, gravity and the
        operating conditions with every refusal listed and nothing kept, then
        the formulation, then the buoyancy source when it applies to what was
        just written. Steady is refused on LES/DES before anything is written.
        After a steady case with results turns transient, the page offers the
        final steady result as the initial values (general.steady_result.*).
        The page's labels go with the values, so a refusal names a value in
        the words on screen."""
        time_transient = self._ui.transient_.isChecked()
        try:
            _showAccepted(self, _setSettings({'settings': self.settings(), 'labels': self._labels()}))  # FF-0775
        except PreconditionFailed as exc:
            if exc.reason != 'steady_not_available_on_les_des':
                raise
            # A2-03: refused before anything is written.
            await AsyncMessageBox().information(
                self, self.tr('Configurations Not Available'),
                self.tr('Steady mode is not available on LES/DES models.'))
            return False
        except CommandError as exc:
            logger.warning('GeneralPage.save refused: %s', exc.message)
            await AsyncMessageBox().critical(self, self.tr('Input Error'), self._saveErrorText(exc))
            return False

        if time_transient and not self._timeTransient:
            plan = session().call('general.steady_result.plan')
            if plan['applies']:
                await self._offerSteadyResultAsInitialValues(plan)
        self._timeTransient = time_transient
        self._updateBuoyancyApplicability()
        self._updateSolverPreview()
        return True

    async def _offerSteadyResultAsInitialValues(self, plan: dict):
        """T3-06: say exactly what happens to the steady results before asking.

        ``plan`` is general.steady_result.plan's answer (latest time, the
        steady history folder); Yes runs general.steady_result.to_initial,
        which moves the folders, and its answer is said: where the history
        is, or why it could not be moved."""
        latest = plan['latest_time'] if plan['latest_time'] is not None else self.tr('the latest time')
        history = plan['history']
        confirm = await AsyncMessageBox().question(
            self, self.tr('Change to Transient Mode'),
            self.tr('Use the final steady result as the initial values of the transient calculation?\n\n'
                    'Time {0} becomes the new time 0. The other time folders (the current 0 included) '
                    'and postProcessing, with the monitor history, are moved, not deleted, to:\n{1}\n\n'
                    'They are no longer shown in Results. Choose No to keep the steady results '
                    'as they are.').format(latest, history))
        if confirm != QMessageBox.StandardButton.Yes:
            return
        moved = _steadyResultToInitialSaid()  # FF-0870: execution_failed comes back as moved['error']
        if moved['moved']:  # FA-A64-7: a failed move is said
            await AsyncMessageBox().information(self, self.tr('Change to Transient Mode'),
                                                self.tr('The steady history is in:\n{0}').format(moved['history']))
        elif moved['error'] is not None:
            await AsyncMessageBox().warning(self, self.tr('Change to Transient Mode'),
                                            self.tr('The steady history could not be moved:\n{0}').format(moved['error']))

    def _updateEnabled(self):
        self.setEnabled(not WorkflowAPIFacade.instance().is_solver_active())

    def _lockFlowTypeForEuler(self):
        # multiphaseEuler is always compressible (pRef is written only for a
        # compressible case), so the Flow Type choice does not apply there.
        try:
            euler = ModelsDB.anyEulerEulerRegion()
        except Exception:
            euler = False
        if euler:
            self._flowTypeCombo.setCurrentIndex(self._flowTypeCombo.findData('compressible'))
        self._flowTypeCombo.setEnabled(not euler)

    def showEvent(self, ev):
        # The Multiphase dialog (another page) sets /general/flowType; a page
        # loaded once kept showing "Incompressible" and its save wrote that
        # back, so pRef was never written for Euler (LWB-140). Re-read on show.
        if not ev.spontaneous():
            self._load()
        return super().showEvent(ev)

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)

    def _load(self):
        db = coredb.CoreDB()
        self._timeTransient = GeneralDB.isTimeTransient()
        self._ui.transient_.setChecked(self._timeTransient)
        self._ui.steady.setChecked(not self._timeTransient)
        self._ui.gravityX.setText(db.getValue(GRAVITY_XPATH + '/direction/x'))
        self._ui.gravityY.setText(db.getValue(GRAVITY_XPATH + '/direction/y'))
        self._ui.gravityZ.setText(db.getValue(GRAVITY_XPATH + '/direction/z'))
        self._ui.operatingPressure.setText(
            db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure'))
        self._referenceHeight.setText(  # GG-017: absent = 0, what h_ref.py writes
            db.getValue(GeneralDB.OPERATING_CONDITIONS_XPATH + '/referenceHeight') if db.exists(GeneralDB.OPERATING_CONDITIONS_XPATH + '/referenceHeight') else '0')

        flow_index = self._flowTypeCombo.findData(
            'compressible' if GeneralDB.isCompressible() else 'incompressible')
        self._flowTypeCombo.setCurrentIndex(max(flow_index, 0))
        self._lockFlowTypeForEuler()
        try:
            self._highSpeedCheck.setChecked(
                db.getValue('/general/highSpeedCompressible') == 'true')
        except (LookupError, ValueError, TypeError):
            self._highSpeedCheck.setChecked(False)
        self._updateHighSpeedVisible()
        try:
            self._updatePressureModeItems()
            pm_index = self._pressureModeCombo.findData(
                db.getValue('/models/pressureMode'))
            self._pressureModeCombo.setCurrentIndex(max(pm_index, 0))
        except Exception:
            self._pressureModeCombo.setCurrentIndex(0)
        algorithm_index = self._solverAlgorithmCombo.findData(
            GeneralDB.getSolverAlgorithm().value)
        self._solverAlgorithmCombo.setCurrentIndex(max(algorithm_index, 0))
        wrapper_index = self._solverWrapperCombo.findData(GeneralDB.getSolverWrapper())
        self._solverWrapperCombo.setCurrentIndex(max(wrapper_index, 0))
        self._updateBuoyancyApplicability()
        self._updateSolverPreview()


# the rule moved to the command family; kept here for the code that imports it from the page
from foamflow.commands.general.rules import high_speed_energy_relaxation  # noqa: E402,F401


def _highSpeedIfShown(page) -> dict:
    """``high_speed`` for general.settings.set only while the flow type offers
    the box (a hidden value is refused per field); the save stored false for
    it before, so nothing written changes."""
    if page._flowTypeCombo.currentData() != 'compressible':
        return {}
    return {'high_speed': page._highSpeedCheck.isChecked()}


def _showAccepted(page, result):
    """FF-0583: the ``warnings`` of general.settings.set (accepted settings whose physics breaks, the rule of
    commands/dynamic_mesh/rbd_rules.py) in the dynamic-mesh windows' non-modal notice."""
    from foamflow.view.setup.dynamic_mesh.physics_notice import show_warnings
    show_warnings(page, (result or {}).get('warnings') if isinstance(result, dict) else None)


# HS-1: the box is disabled, unticked, with the reason as its tooltip, for settings that resolve to a module
# without a transonic pressure formulation (compressibleMultiphaseVoF); the rule is the one
# general.settings.set refuses by (commands/general/rules.high_speed_refusal_for).
_updateHighSpeedVisible_before_module_rule = GeneralPage._updateHighSpeedVisible


def _updateHighSpeedVisible_by_module(self):
    _updateHighSpeedVisible_before_module_rule(self)
    try:
        from foamflow.commands.general.rules import high_speed_refusal_for
        why = high_speed_refusal_for(self._flowTypeCombo.currentData() == 'compressible',
                                     self._solverAlgorithmCombo.currentData())
        if not hasattr(self, '_highSpeedTip'):
            self._highSpeedTip = self._highSpeedCheck.toolTip()
        self._highSpeedCheck.setEnabled(not why)
        if why:
            self._highSpeedCheck.setChecked(False)
        self._highSpeedCheck.setToolTip(self.tr('Not offered: ') + why if why else self._highSpeedTip)
    except Exception:
        logger.debug('high-speed module rule probe failed', exc_info=True)


GeneralPage._updateHighSpeedVisible = _updateHighSpeedVisible_by_module


def _setSettings(payload):
    """FF-0775: ``general.settings.set`` for the page's save. Only the LES/DES steady refusal
    has its own box; any other precondition refusal (e.g. the energy-off state of
    ``commands/models/energy.refuse_created_energy_off_state``) reaches the Input Error box
    with its message instead of escaping the save as a traceback."""
    try:
        return session().call('general.settings.set', payload)
    except PreconditionFailed as exc:
        if exc.reason == 'steady_not_available_on_les_des':
            raise
        raise CommandError(exc.message, code=exc.code, cause=exc) from exc


def _gateFlowType(self, euler):
    """FF-0801: the Flow Type combo locked by the Euler-Euler model says why and what unlocks it."""
    combo = self._flowTypeCombo
    combo.setEnabled(not euler)
    if not hasattr(self, '_flowTypeTip'):
        self._flowTypeTip = combo.toolTip()
    combo.setToolTip(self.tr(
        'Fixed to Compressible: the Euler-Euler multiphase model (OpenFOAM-13 multiphaseEuler) '
        'gives every phase its own thermo, so the flow is always compressible. Turn the '
        'Euler-Euler model off (Setup > Models > Multiphase) to choose the flow type.')
        if euler else self._flowTypeTip)


_lockFlowTypeForEulerBase = GeneralPage._lockFlowTypeForEuler


def _lockFlowTypeForEulerSaysWhy(self):
    """FF-0801: the Euler-Euler lock, plus the reason and what unlocks it (``_gateFlowType``)."""
    _lockFlowTypeForEulerBase(self)
    try:
        euler = ModelsDB.anyEulerEulerRegion()
    except Exception:
        euler = False
    _gateFlowType(self, euler)


GeneralPage._lockFlowTypeForEuler = _lockFlowTypeForEulerSaysWhy


# FF-0870 (owner decision 2026-12-02): general.steady_result.to_initial raises execution_failed when
# the move fails; the page states it as before (``moved['error']`` in _offerSteadyResultAsInitialValues).
def _steadyResultToInitialSaid() -> dict:
    try:
        return {**session().call('general.steady_result.to_initial', {'confirm': True}), 'error': None}
    except CommandError as exc:
        if exc.code != 'execution_failed':
            raise
        return {'moved': False, 'history': None, 'error': exc.details.get('error', exc.message)}


# ------------------------------------------------- HO3 wave 3 lane W3A (plan part 3, G5; module tail)
# Gravity is worked out in FoamFlow (user, 2026-12-06): no stage before FoamFlow sends a gravity vector.
# When the .foammesh names a ground surface or an up axis, the gravity group gets a row: the direction
# (into the ground surface, else opposite to the up axis) and a button that fills Gravity X/Y/Z with it,
# keeping the magnitude the fields hold (standard gravity when they hold zero). Nothing is filled until
# the person presses it; Save stores the vector through general.settings.set as always (v13 g).
_GeneralPage_init_noGravityOffer = GeneralPage.__init__


def _GeneralPage_init_w3a(self, parent):
    _GeneralPage_init_noGravityOffer(self, parent)
    try:
        _addGravityOffer(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the page works without it
        logger.warning('FoamMesh file gravity offer not built', exc_info=True)


def _gravityTexts(self):
    return [self._ui.gravityX.text(), self._ui.gravityY.text(), self._ui.gravityZ.text()]


def _addGravityOffer(self):
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget
    from foamflow.base.boundary import handoff_setup
    offer = handoff_setup.gravityOffer(_gravityTexts(self))
    if offer is None:
        return
    row = QWidget(self._ui.gravity)
    row.setObjectName('gravityOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    text = QLabel(offer['text'], row)
    text.setObjectName('gravityOfferText')
    text.setWordWrap(True)
    button = QPushButton(self.tr('Point gravity this way'), row)
    button.setObjectName('applyGravityOffer')
    button.setToolTip(self.tr('Fill Gravity X/Y/Z with this direction, keeping the magnitude shown. '
                              'Save stores it; change it as you wish.'))
    button.clicked.connect(lambda: _applyGravityOffer(self))
    layout.addWidget(text, 1)
    layout.addWidget(button)
    self._ui.formLayout.addRow(row)
    self._ui.gravityOfferText = text
    self._ui.applyGravityOffer = button


def _applyGravityOffer(self):
    from foamflow.base.boundary import handoff_setup
    offer = handoff_setup.gravityOffer(_gravityTexts(self))
    if offer is None:
        return
    for edit, value in zip((self._ui.gravityX, self._ui.gravityY, self._ui.gravityZ), offer['vector']):
        edit.setText(value)


_GeneralPage_init_w3a.__wrapped__ = _GeneralPage_init_noGravityOffer
GeneralPage.__init__ = _GeneralPage_init_w3a

# ------------------------------------------------- GW.6 lane A (widget audit out_D1 pages_setup/01_general,
# owner decision 2026-12-07; module tail). Four groups in workflow order: Solver (flow type, high-speed,
# time, algorithm; Solver Wrapper in its closed Advanced), Gravity and Buoyancy (the FoamMesh gravity offer
# directly above the one-row gravity vector it fills, then the buoyancy source), Operating Conditions
# (pressure, pressure formulation, reference height) and the v13 read-out last, collapsed, with a one-line
# summary. Controls are moved, never renamed or recreated: loaders, savers and visibility rules are untouched.
_GeneralPage_init_noGw6 = GeneralPage.__init__


def _GeneralPage_init_gw6(self, parent):
    _GeneralPage_init_noGw6(self, parent)
    try:
        _regroupGeneral(self)
    except Exception:  # noqa: BLE001 - the page keeps its old layout rather than failing to open
        logger.warning('GW.6 General page regroup not applied', exc_info=True)


def _regroupGeneral(self):
    from PySide6.QtWidgets import QBoxLayout, QToolButton
    from foamflow.view.setup.gw6_regroup import take_row, add_row
    ui = self._ui
    page_layout = self.layout()

    # Solver: the group's title had a mnemonic '&' (shown as "Solver _Formulation"); Time joins it
    self._solverFormulationGroup.setTitle(self.tr('Solver'))
    solver_layout = self._solverFormulationGroup.layout()
    from foamflow.view.widgets.layout_items import childLayouts
    solver_form = next(sub for sub in childLayouts(solver_layout) if isinstance(sub, QFormLayout))
    page_layout.removeWidget(ui.groupBox)
    ui.groupBox.setTitle('')
    ui.groupBox.setFlat(True)
    ui.groupBox.setStyleSheet('QGroupBox { border: 0; margin: 0; padding: 0; }')
    ui.verticalLayout.setDirection(QBoxLayout.Direction.LeftToRight)
    ui.verticalLayout.setContentsMargins(0, 0, 0, 0)
    ui.verticalLayout.addStretch(1)
    solver_form.insertRow(2, self.tr('Time'), ui.groupBox)

    # Gravity and Buoyancy: offer row, then the vector on one row, then the buoyancy source
    form = ui.formLayout
    offer = take_row(form, ui.applyGravityOffer) if hasattr(ui, 'applyGravityOffer') else None
    gx, gy, gz = take_row(form, ui.gravityX), take_row(form, ui.gravityY), take_row(form, ui.gravityZ)
    buoyancy = take_row(form, self._buoyancyRow)
    pressure_mode = take_row(form, self._pressureModeRow)
    ref_height = take_row(form, self._referenceHeight)
    ui.gravity.setTitle(self.tr('Gravity and Buoyancy'))
    add_row(form, offer)
    vector = QWidget(ui.gravity)
    vector.setObjectName('gravityVectorRow')
    vlay = QHBoxLayout(vector)
    vlay.setContentsMargins(0, 0, 0, 0)
    for (label, edit), axis in zip((gx, gy, gz), ('X', 'Y', 'Z')):
        label.setText(axis)
        label.setMinimumWidth(0)
        edit.setMinimumWidth(40)
        vlay.addWidget(label)
        vlay.addWidget(edit, 1)
    unit = QLabel('m/s<sup>2</sup>', vector)
    unit.setObjectName('gravityUnit')
    vlay.addWidget(unit)
    form.addRow(self.tr('Gravity (X, Y, Z)'), vector)
    # the buoyancy row stacks so its names field has the full width
    self._buoyancyRow.layout().setDirection(QBoxLayout.Direction.TopToBottom)
    self._buoyancyRow.layout().setAlignment(self._buoyancyDeactivate, Qt.AlignmentFlag.AlignLeft)
    self._buoyancyRow.layout().setStretchFactor(self._buoyancyInactiveBadge, 0)
    add_row(form, buoyancy)

    # Operating Conditions: pressure, pressure formulation (its visibility rule unchanged), reference height
    add_row(ui.formLayout_2, pressure_mode)
    add_row(ui.formLayout_2, ref_height)

    # the v13 read-out last, collapsed, with a one-line summary under its header
    solver_layout.removeWidget(self._solverPreview)
    page_layout.insertWidget(page_layout.indexOf(ui.groupBox_2) + 1, self._solverPreview)
    summary = QLabel(self._solverPreview)
    summary.setObjectName('generalSolverPreviewSummary')
    summary.setWordWrap(True)
    summary.setStyleSheet('padding-left: 20px;')
    self._solverPreview.layout().insertWidget(1, summary)
    self._solverPreviewSummary = summary
    toggle = self._solverPreview.findChild(QToolButton, 'generalSolverPreview_toggle')
    if toggle is not None:
        toggle.toggled.connect(summary.setHidden)
    self._solverPreview.setCollapsed(True)
    summary.setVisible(True)
    _updateSolverPreviewSummary(self)


def _updateSolverPreviewSummary(self):
    summary = getattr(self, '_solverPreviewSummary', None)
    if summary is None:
        return
    parts = [self._execLabel.text(), self._timeModeLabel.text(), self._turbulenceLabel.text()]
    summary.setText(' \u00b7 '.join(p for p in parts if p and p != '-'))


_updateSolverPreview_noSummary = GeneralPage._updateSolverPreview


def _updateSolverPreview_withSummary(self):
    _updateSolverPreview_noSummary(self)
    _updateSolverPreviewSummary(self)


GeneralPage._updateSolverPreview = _updateSolverPreview_withSummary
from PySide6.QtCore import Qt  # noqa: E402
_GeneralPage_init_gw6.__wrapped__ = _GeneralPage_init_noGw6
GeneralPage.__init__ = _GeneralPage_init_gw6
