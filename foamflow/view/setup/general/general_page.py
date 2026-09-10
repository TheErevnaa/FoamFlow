#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""General setup page in Fluent workflow order.

Solver/formulation choices lead the page, followed by Time, Gravity and
Operating Conditions.  All preview values are derived from the controls that
are currently on screen, including unsaved wrapper changes.
"""
import logging

import qasync
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from widgets.async_message_box import AsyncMessageBox

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.general_db import GeneralDB, SolverAlgorithm
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.project import Project
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.openfoam.feature_availability import (
    ApplicabilityState, FeatureAvailability,
)
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.theming import status_colors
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
        from PySide6.QtGui import QFont
        mono = QFont('Consolas', 10)

        def _row(label):
            value = QLabel(preview_body)
            value.setFont(mono)
            value.setStyleSheet(
                f'color: {status_colors.muted()}; padding: 2px;')
            value.setTextInteractionFlags(value.textInteractionFlags())
            preview_layout.addRow(self.tr(label), value)
            return value

        self._execLabel = _row('Execution:')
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
        self._buoyancyInactiveBadge = QLabel(row)
        self._buoyancyInactiveBadge.setWordWrap(True)
        self._buoyancyInactiveBadge.setStyleSheet(
            f'color: {status_colors.warning()}; font-style: italic;')
        self._buoyancyDeactivate = QPushButton(self.tr('Deactivate setting'), row)
        self._buoyancyDeactivate.setObjectName('buoyancyDeactivate')
        self._buoyancyDeactivate.clicked.connect(self._deactivateBuoyancy)
        row_layout.addWidget(self._buoyancyForceEnable)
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
            self._execLabel.setStyleSheet(
                f'color: {status_colors.primary()}; padding: 2px;')
        except Exception as exc:
            execution = self.tr('Blocker / Error: {0}').format(str(exc))
            module = '-'
            app_name = '-'
            self._execLabel.setStyleSheet(
                f'color: {status_colors.danger()}; font-weight: bold; padding: 2px;')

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
        if self._buoyancyState is ApplicabilityState.ACTIVE:
            self._buoyancyRow.show()
            self._buoyancyForceEnable.setEnabled(True)
            self._buoyancyInactiveBadge.hide()
            self._buoyancyDeactivate.hide()
        elif self._buoyancyState is ApplicabilityState.INACTIVE_CONFIGURED:
            self._buoyancyRow.show()
            self._buoyancyForceEnable.setEnabled(False)
            self._buoyancyInactiveBadge.setText(self.tr(
                'Configured but inactive for the current solver family'))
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
        with coredb.CoreDB() as db:
            db.setValue('/models/buoyancyForce', 'false', self.tr('Buoyancy Force'))
        self._updateBuoyancyApplicability()

    @qasync.asyncSlot()
    async def save(self):
        writer = CoreDBWriter()
        time_transient = self._ui.transient_.isChecked()
        writer.append(
            GeneralDB.GENERAL_XPATH + '/timeTransient',
            'true' if time_transient else 'false', self.tr('Time Transient'))
        writer.append(GRAVITY_XPATH + '/direction/x', self._ui.gravityX.text(),
                      self.tr('Gravity X'))
        writer.append(GRAVITY_XPATH + '/direction/y', self._ui.gravityY.text(),
                      self.tr('Gravity Y'))
        writer.append(GRAVITY_XPATH + '/direction/z', self._ui.gravityZ.text(),
                      self.tr('Gravity Z'))
        writer.append(
            GeneralDB.OPERATING_CONDITIONS_XPATH + '/pressure',
            self._ui.operatingPressure.text(), self.tr('Operating Pressure'))

        error_count = writer.write()
        if error_count > 0:
            await AsyncMessageBox().critical(
                self, self.tr('Input Error'), writer.firstError().toMessage())
            return False

        algorithm = SolverAlgorithm(self._solverAlgorithmCombo.currentData())
        compressible = self._flowTypeCombo.currentData() == 'compressible'
        try:
            with coredb.CoreDB() as db:
                GeneralDB.setFlowType(compressible, db)
                GeneralDB.setSolverAlgorithm(algorithm, db)
                # Optional leaf (minOccurs=0): seed it when absent rather than
                # letting a LookupError roll back the whole transaction, the
                # same care /models/pressureMode needs below.
                _hs = 'true' if (compressible and self._highSpeedCheck.isChecked()) else 'false'
                try:
                    db.setValue('/general/highSpeedCompressible', _hs)
                except LookupError:
                    if _hs == 'true':
                        db.addElementFromString(
                            '/general',
                            '<highSpeedCompressible xmlns="https://foamflow.org">'
                            'true</highSpeedCompressible>')
                GeneralDB.setSolverWrapper(
                    self._solverWrapperCombo.currentData() or '', db)
                # /models/pressureMode is minOccurs=0 (enum p|p_rgh|ph_rgh,
                # default p). A failed write here would roll back the WHOLE
                # transaction (including flowType/solverAlgorithm!), so: only
                # write valid enum values, seed the element when absent, and
                # never let this optional leaf poison the save.
                _pm = self._pressureModeCombo.currentData() or 'p'
                if _pm in ('p', 'p_rgh', 'ph_rgh'):
                    try:
                        db.setValue('/models/pressureMode', _pm)
                    except LookupError:
                        if _pm != 'p':
                            db.addElementFromString(
                                '/models',
                                f'<pressureMode xmlns="https://foamflow.org">{_pm}</pressureMode>')
                if algorithm is SolverAlgorithm.DENSITY_BASED:
                    ModelsDB.setEnergyModel(enabled=True, db=db)

            # Re-resolve after gravity and formulation have been persisted.
            # This keeps the save decision aligned with the settings the user
            # just submitted, never stale pre-save CoreDB values or visibility.
            availability = FeatureAvailability.from_db()
            if availability.state('buoyancy_force') is ApplicabilityState.ACTIVE:
                with coredb.CoreDB() as db:
                    db.setValue(
                        '/models/buoyancyForce',
                        'true' if self._buoyancyForceEnable.isChecked() else 'false',
                        self.tr('Buoyancy Force'))
        except Exception as exc:
            logger.exception('GeneralPage.save transaction failed')
            import traceback as _tb
            _tb.print_exc()
            await AsyncMessageBox().critical(
                self, self.tr('Input Error'), str(exc) or repr(exc))
            return False

        if time_transient != self._timeTransient:
            if time_transient:
                if WorkflowAPIFacade.instance().has_calculation_results():
                    confirm = await AsyncMessageBox().question(
                        self, self.tr('Change to Transient Mode'),
                        self.tr('Use the final result for the initial value of transient calculation?'))
                    if confirm == QMessageBox.StandardButton.Yes:
                        WorkflowAPIFacade.instance().latest_time_to_zero()
            else:
                turbulence_model = TurbulenceModelsDB.getModel()
                if turbulence_model in (TurbulenceModel.LES, TurbulenceModel.DES):
                    await AsyncMessageBox().information(
                        self, self.tr('Configurations Not Available'),
                        self.tr('Steady mode is not available on LES/DES models.'))
                    return False
        self._timeTransient = time_transient
        self._updateBuoyancyApplicability()
        self._updateSolverPreview()
        return True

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

        flow_index = self._flowTypeCombo.findData(
            'compressible' if GeneralDB.isCompressible() else 'incompressible')
        self._flowTypeCombo.setCurrentIndex(max(flow_index, 0))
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

    def _updateEnabled(self):
        self.setEnabled(not WorkflowAPIFacade.instance().is_solver_active())
