#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

import qasync

from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import QLayout, QMessageBox

import foamflow.openfoam.solver

from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb

logger = logging.getLogger(__name__)
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.numerical_db import ImplicitDiscretizationScheme, UpwindDiscretizationScheme, InterpolationScheme
from foamflow.coredb.numerical_db import NumericalDB
from foamflow.coredb.numerical_db import PressureVelocityCouplingScheme
from foamflow.coredb.project import Project
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.dialog_helper import showModelessEditor

from .advanced_dialog import AdvancedDialog
from .linear_solvers_dialog import LinearSolversDialog
from .numerical_conditions_page_ui import Ui_NumericalConditionsPage
from .relaxation_overrides_dialog import RelaxationOverridesDialog
from .scheme_overrides_dialog import SchemeOverridesDialog
from foamflow.view.widgets.layout_sizing import (
    NUMERICAL_CONTENT_MAX_WIDTH, configure_numeric_field,
    keep_combo_text_discoverable,
)


class NumericalConditionsPage(ContentPage):
    def formContentMaxWidth(self):
        return NUMERICAL_CONTENT_MAX_WIDTH

    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_NumericalConditionsPage()
        self._ui.setupUi(self)
        # The page lives inside the main window's vertical-only VScrollArea.
        # Do not let its wide natural size become an implicit 652 px minimum;
        # the bounded numeric columns and wrapped action grid are designed to
        # reflow at the 640 px compact verification viewport.
        self.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.setMinimumSize(0, 0)
        self._ui.absoluteDensity.setToolTip(self.tr("Absolute density convergence tolerance."))
        self._ui.relativeDensity.setToolTip(self.tr("Relative density convergence tolerance."))
        self._ui.phaseInterfaceCompressionFactor.setToolTip(
            self.tr("Phase interface compression factor (cAlpha). "
                    "Values > 0 sharpen the interface; 1.0 is typical for VOF. "
                    "Set to 0 for no compression."))
        # MULES interface spreading/sweeping passes, added beside the other
        # volume-fraction controls they belong with. Left empty the keys are not
        # written, which is what all but one v13 tutorial wants.
        from PySide6.QtWidgets import QLineEdit as _QLineEdit
        self._alphaIterations = {}
        for _leaf, _label, _tip in (
                ('numberOfAlphaSpreadIterations', self.tr("Alpha Spread Iterations"),
                 self.tr("Passes that spread the interface before sweeping "
                         "(nAlphaSpreadIter). Empty writes no key.")),
                ('numberOfAlphaSweepIterations', self.tr("Alpha Sweep Iterations"),
                 self.tr("Passes that sweep the spread interface back "
                         "(nAlphaSweepIter). Empty writes no key."))):
            _edit = _QLineEdit(self)
            _edit.setObjectName(_leaf)
            _edit.setToolTip(_tip)
            self._alphaIterations[_leaf] = _edit
            self._ui.multiphase.layout().addWidget(_edit)
        self._ui.numberOfMulesIterations.setToolTip(
            self.tr("Number of MULES correction iterations for the volume fraction equation. "
                    "Higher values improve boundedness at the cost of computation time. "
                    "Typical range: 1\u20133."))

        # P2-G: Validators and tooltips for convergence criteria fields
        for field, tip in [
            (self._ui.absolutePressure, self.tr('Absolute convergence tolerance for pressure equation')),
            (self._ui.relativePressure, self.tr('Relative convergence tolerance for pressure equation')),
            (self._ui.absoluteDensity, self.tr('Absolute density convergence tolerance.')),
            (self._ui.relativeDensity, self.tr('Relative density convergence tolerance.')),
            (self._ui.absoluteMomentum, self.tr('Absolute convergence tolerance for momentum equation')),
            (self._ui.relativeMomentum, self.tr('Relative convergence tolerance for momentum equation')),
            (self._ui.absoluteEnergy, self.tr('Absolute convergence tolerance for energy equation')),
            (self._ui.relativeEnergy, self.tr('Relative convergence tolerance for energy equation')),
            (self._ui.absoluteTurbulence, self.tr('Absolute convergence tolerance for turbulence equations')),
            (self._ui.relativeTurbulence, self.tr('Relative convergence tolerance for turbulence equations')),
            (self._ui.absoluteVolumeFraction, self.tr('Absolute convergence tolerance for volume fraction')),
            (self._ui.relativeVolumeFraction, self.tr('Relative convergence tolerance for volume fraction')),
            (self._ui.absoluteScalar, self.tr('Absolute convergence tolerance for user-defined scalars')),
            (self._ui.relativeScalar, self.tr('Relative convergence tolerance for user-defined scalars')),
            (self._ui.absoluteSpecies, self.tr('Absolute convergence tolerance for species transport')),
            (self._ui.relativeSpecies, self.tr('Relative convergence tolerance for species transport')),
        ]:
            v = QDoubleValidator(0.0, 1.0, 12, self)
            v.setNotation(QDoubleValidator.Notation.ScientificNotation)
            field.setValidator(v)
            field.setToolTip(tip)

        # P2-G: Tooltips for under-relaxation factor fields
        _urf_tooltips = [
            (self._ui.underRelaxationFactorPressure, self.tr('Under-relaxation factor for pressure (0–1). Lower values improve stability.')),
            (self._ui.underRelaxationFactorPressureFinal, self.tr('Final-correction under-relaxation factor for pressure.')),
            (self._ui.underRelaxationFactorMomentum, self.tr('Under-relaxation factor for momentum (0–1). Lower values improve stability.')),
            (self._ui.underRelaxationFactorMomentumFinal, self.tr('Final-correction under-relaxation factor for momentum.')),
            (self._ui.underRelaxationFactorEnergy, self.tr('Under-relaxation factor for energy equation (0–1).')),
            (self._ui.underRelaxationFactorEnergyFinal, self.tr('Final-iteration under-relaxation factor for energy.')),
            (self._ui.underRelaxationFactorTurbulence, self.tr('Under-relaxation factor for turbulence equations (0–1).')),
            (self._ui.underRelaxationFactorTurbulenceFinal, self.tr('Final-iteration under-relaxation factor for turbulence.')),
            (self._ui.underRelaxationFactorDensity, self.tr('Under-relaxation factor for density (0–1).')),
            (self._ui.underRelaxationFactorDensityFinal, self.tr('Final-iteration under-relaxation factor for density.')),
        ]
        for field, tip in _urf_tooltips:
            field.setToolTip(tip)

        # Make groups collapsible per Task 8 of the UX plan
        self._makeCollapsible(self._ui.discretizationSchemes, collapsed=False)
        self._makeCollapsible(self._ui.underRelaxationFactors, collapsed=False)
        # improveStability is already checkable (enable/disable toggle) — skip
        self._makeCollapsible(self._ui.multiphase, collapsed=True)  # rarely used, start collapsed
        self._makeCollapsible(self._ui.convergenceCriteria, collapsed=False)

        self._discretizationSchemesCount = self._ui.discretizationSchemes.layout().rowCount()
        self._underRelaxationFactorsCount = self._ui.underRelaxationFactors.layout().count()
        self._convergenceCriteriaCount = self._ui.convergenceCriteria.layout().count()

        self._xpath = NumericalDB.NUMERICAL_CONDITIONS_XPATH
        self._dialog = None

        self._upwindDiscretizationSchemes = {
            UpwindDiscretizationScheme.FIRST_ORDER_UPWIND: self.tr('First Order Upwind'),
            UpwindDiscretizationScheme.SECOND_ORDER_UPWIND: self.tr('Second Order Upwind'),
        }

        # TVD limitedLinear is only valid for momentum/energy/turbulence
        # (XSD enumerations) — keep volumeFraction/scalar/species on the
        # plain upwind set. (2026-06-12)
        self._tvdDiscretizationSchemes = {
            **self._upwindDiscretizationSchemes,
            UpwindDiscretizationScheme.LIMITED_LINEAR: self.tr('Limited Linear (TVD)'),
        }
        self._momentumDiscretizationSchemes = {
            **self._tvdDiscretizationSchemes,
            UpwindDiscretizationScheme.VAN_LEER_VECTOR: self.tr('van Leer (Vector)'),
        }
        self._scalarDiscretizationSchemes = {
            **self._tvdDiscretizationSchemes,
            UpwindDiscretizationScheme.VAN_LEER: self.tr('van Leer'),
        }
        self._transportDiscretizationSchemes = {
            **self._upwindDiscretizationSchemes,
            UpwindDiscretizationScheme.VAN_LEER: self.tr('van Leer'),
        }

        self._ui.pressureVelocityCouplingScheme.addEnumItems({
            PressureVelocityCouplingScheme.SIMPLE: self.tr('SIMPLE'),
            PressureVelocityCouplingScheme.SIMPLEC: self.tr('SIMPLEC'),
        })
        # formulation and fluxType UI stubs removed
        self._ui.discretizationSchemeTime.addItem(self.tr('First Order Implicit'),
                                                  ImplicitDiscretizationScheme.FIRST_ORDER_IMPLICIT),
        self._ui.discretizationSchemeTime.addItem(self.tr('Second Order Implicit'),
                                                  ImplicitDiscretizationScheme.SECOND_ORDER_IMPLICIT),
        # Local Time Stepping: pseudo-transient march with per-cell time steps
        # (counterFlowFlame2DLTS, biconic LTS shockFluid).
        self._ui.discretizationSchemeTime.addItem(self.tr('Local Euler (LTS)'),
                                                  ImplicitDiscretizationScheme.LOCAL_EULER),
        
        self._ui.discretizationSchemeMomentum.addEnumItems(self._momentumDiscretizationSchemes)
        self._ui.discretizationSchemeEnergy.addEnumItems(self._scalarDiscretizationSchemes)
        self._ui.discretizationSchemeTurbulence.addEnumItems(self._scalarDiscretizationSchemes)
        self._ui.discretizationSchemeVolumeFraction.addEnumItems(self._upwindDiscretizationSchemes)
        self._ui.discretizationSchemePressure.addEnumItems({
            InterpolationScheme.LINEAR: self.tr('Linear'),
            InterpolationScheme.MOMENTUM_WEIGHTED_RECONSTRUC: self.tr('Momentum Weighted Reconstruct'),
            InterpolationScheme.MOMENTUM_WEIGHTED: self.tr('Momentum Weighted'),
        })

        self._ui.discretizationSchemeScalar.addEnumItems(self._transportDiscretizationSchemes)
        self._ui.discretizationSchemeSpecies.addEnumItems(self._transportDiscretizationSchemes)

        # Coefficient (psi) for the TVD limitedLinear scheme (2026-06-12).
        from PySide6.QtWidgets import QLineEdit, QFormLayout
        self._limitedLinearCoefficient = QLineEdit('1')
        self._limitedLinearCoefficient.setObjectName('limitedLinearCoefficient')
        self._limitedLinearCoefficient.setToolTip(self.tr(
            'Limiter coefficient (0–1) for the Limited Linear (TVD) scheme. '
            '1 = strongest limiting toward upwind; values near 0 approach '
            'linear and are less limited.'))
        _dsLayout = self._ui.discretizationSchemes.layout()
        if isinstance(_dsLayout, QFormLayout):
            _dsLayout.addRow(self.tr('Limited Linear Coefficient'), self._limitedLinearCoefficient)
        else:
            _dsLayout.addWidget(self._limitedLinearCoefficient)
        self._discretizationSchemesCount = self._ui.discretizationSchemes.layout().rowCount()

        # P3-B: Reset to Defaults Button
        from PySide6.QtWidgets import QPushButton
        self._resetButton = QPushButton(self.tr("Reset to Defaults"), self)
        self._resetButton.setObjectName('resetButton')
        self._resetButton.setToolTip(self.tr("Reset all numerical conditions inputs, tolerances, Urf, and schemes to default values."))
        self._schemeOverridesButton = QPushButton(self.tr("Advanced Schemes..."), self)
        self._schemeOverridesButton.setObjectName("schemeOverridesButton")
        self._schemeOverridesButton.setToolTip(self.tr("Override individual fvSchemes terms."))
        self._relaxationOverridesButton = QPushButton(self.tr("Relaxation Overrides..."), self)
        self._relaxationOverridesButton.setObjectName("relaxationOverridesButton")
        self._relaxationOverridesButton.setToolTip(self.tr("Override individual fvSolution relaxation factors."))
        
        # Solution Controls.
        #
        # PIMPLE/SIMPLE switches the writer previously either hardcoded or could
        # not emit at all, grouped together rather than scattered as loose
        # checkboxes. Each is tri-state because most tutorials say NOTHING about
        # them and OpenFOAM's own default then applies: of the 33
        # incompressibleVoF fvSolution files, 18 omit correctPhi while 9 say yes
        # and 6 say no, so a plain checkbox would state something 18 cases never
        # asked for. "Default" keeps the key out of the file entirely.
        from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox
        self._solutionControlsGroup = QGroupBox(self.tr("Solution Controls"), self)
        self._solutionControlsGroup.setObjectName("solutionControlsGroup")
        _sc_form = QFormLayout(self._solutionControlsGroup)
        self._solutionControlCombos = {}
        for _name, _label, _tip in (
            ('correctPhi', self.tr("Correct Phi"),
             self.tr("Re-conserve the flux after a mesh change or at start-up.")),
            ('moveMeshOuterCorrectors', self.tr("Move Mesh Outer Correctors"),
             self.tr("Move the mesh inside the outer corrector loop rather than "
                     "once per time step.")),
            ('correctMeshPhi', self.tr("Correct Mesh Phi"),
             self.tr("Re-conserve the mesh flux after motion.")),
            ('transportCorrectionFinal', self.tr("Transport Correction (Final)"),
             self.tr("Apply the transport correction on the final corrector.")),
            # multiphaseEuler. Previously writer literals, so an Euler case
            # could not state what its tutorial asks for.
            ('faceMomentum', self.tr("Face Momentum"),
             self.tr("Solve the phase momentum equations on faces rather than "
                     "cell centres.")),
            ('dragCorrection', self.tr("Drag Correction"),
             self.tr("Apply the partial-elimination drag correction.")),
            ('VmDdtCorrection', self.tr("Virtual-Mass Ddt Correction"),
             self.tr("Correct the virtual-mass time derivative.")),
            ('transportPredictionFirst', self.tr("Transport Prediction First"),
             self.tr("Predict the transported quantities before the momentum "
                     "solve rather than after.")),
            ('simpleRho', self.tr("Simple Density Update"),
             self.tr("Update density from the equation of state without a "
                     "full correction pass.")),
        ):
            _combo = QComboBox(self)
            _combo.setObjectName(_name)
            # data is what goes to CoreDB; 'default' means "emit nothing".
            for _value, _text in (('default', self.tr("Default (not written)")),
                                  ('yes', self.tr("Yes")),
                                  ('no', self.tr("No"))):
                _combo.addItem(_text, _value)
            _combo.setToolTip(_tip)
            _sc_form.addRow(_label, _combo)
            self._solutionControlCombos[_name] = _combo

        # A closed domain needs ONE pressure reference, and OpenFOAM takes a
        # cell index OR a point, never both.
        self._pressureReferenceMode = QComboBox(self)
        self._pressureReferenceMode.setObjectName("pressureReferenceMode")
        self._pressureReferenceMode.addItem(self.tr("Reference cell"), 'cell')
        self._pressureReferenceMode.addItem(self.tr("Reference point"), 'point')
        self._pressureReferenceMode.setToolTip(self.tr(
            "Reference point uses the location from Operating/Reference "
            "Conditions and writes pRefPoint instead of pRefCell."))
        _sc_form.addRow(self.tr("Pressure Reference"), self._pressureReferenceMode)

        # The reference LOCATION lives beside the mode that consumes it. It is
        # stored under /referenceValues (which is what the fvSolution writer
        # reads); the Operating Conditions dialog's similarly-named field writes
        # to /general/operatingConditions and does not feed pRefPoint.
        from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QWidget
        self._pressureReferenceLocation = {}
        _loc_row = QWidget(self)
        _loc_layout = QHBoxLayout(_loc_row)
        _loc_layout.setContentsMargins(0, 0, 0, 0)
        for _axis in ('x', 'y', 'z'):
            _edit = QLineEdit(self)
            _edit.setObjectName(f'referencePressureLocation{_axis.upper()}')
            _edit.setPlaceholderText(_axis)
            _loc_layout.addWidget(_edit)
            self._pressureReferenceLocation[_axis] = _edit
        _sc_form.addRow(self.tr("Reference Point [m]"), _loc_row)
        self._pressureReferenceLocationRow = _loc_row

        # pRefValue: the pressure held at the reference cell/point. Stored under
        # /referenceValues/pressure, which the writer already reads but which
        # had no editor anywhere in the GUI.
        self._referencePressure = QLineEdit(self)
        self._referencePressure.setObjectName('referencePressureValue')
        self._referencePressure.setToolTip(self.tr(
            "Pressure held at the reference cell or point (pRefValue)."))
        _sc_form.addRow(self.tr("Reference Pressure [Pa]"), self._referencePressure)

        # Density bounds for a compressible/transonic PIMPLE loop. The writer
        # emitted 1e-6/1e6 as literals, so movingCone — whose tutorial pins
        # 0.1/100 — had no way to say so. Left empty the keys are not written,
        # which is what every incompressible case wants.
        self._densityLimits = {}
        _rho_row = QWidget(self)
        _rho_layout = QHBoxLayout(_rho_row)
        _rho_layout.setContentsMargins(0, 0, 0, 0)
        for _bound, _ph in (('densityMin', self.tr("min")),
                            ('densityMax', self.tr("max"))):
            _edit = QLineEdit(self)
            _edit.setObjectName(_bound)
            _edit.setPlaceholderText(_ph)
            _rho_layout.addWidget(_edit)
            self._densityLimits[_bound] = _edit
        _rho_row.setToolTip(self.tr(
            "Clip density to these bounds inside the pressure-correction loop "
            "(rhoMin/rhoMax). Leave empty to write neither key."))
        _sc_form.addRow(self.tr("Density Limits [kg/m³]"), _rho_row)

        # Numeric PIMPLE limits with no home until now. Grouped as pairs where
        # the tutorials state them as pairs.
        self._numericControls = {}
        _spread_row = QWidget(self)
        _spread_layout = QHBoxLayout(_spread_row)
        _spread_layout.setContentsMargins(0, 0, 0, 0)
        for _leaf, _ph in (('alphaSpreadMin', self.tr("min")),
                           ('alphaSpreadMax', self.tr("max"))):
            _edit = QLineEdit(self)
            _edit.setObjectName(_leaf)
            _edit.setPlaceholderText(_ph)
            _spread_layout.addWidget(_edit)
            self._numericControls[_leaf] = _edit
        _spread_row.setToolTip(self.tr(
            "Phase-fraction bounds outside which the interface is spread "
            "(alphaSpreadMin/Max). Leave empty to write neither key."))
        _sc_form.addRow(self.tr("Alpha Spread Bounds"), _spread_row)

        for _leaf, _label, _tip in (
                ('algorithmMaxCo', self.tr("Algorithm Max Courant No."),
                 self.tr("Courant bound written inside the algorithm block "
                         "rather than controlDict. Empty writes no key.")),
                ('algorithmMaxDeltaT', self.tr("Algorithm Max Time Step [s]"),
                 self.tr("Time-step bound written inside the algorithm block "
                         "rather than controlDict. Empty writes no key.")),
                ('energyCorrectors', self.tr("Energy Correctors"),
                 self.tr("Energy-equation corrections per outer iteration "
                         "(nEnergyCorrectors).")),
                ('pressureReferenceCell', self.tr("Reference Cell Index"),
                 self.tr("Cell whose pressure is held at the reference value "
                         "(pRefCell). Empty uses cell 0."))):
            _edit = QLineEdit(self)
            _edit.setObjectName(_leaf)
            _edit.setToolTip(_tip)
            self._numericControls[_leaf] = _edit
            _sc_form.addRow(_label, _edit)

        _loc_row.setEnabled(False)
        self._pressureReferenceMode.currentIndexChanged.connect(
            lambda _i: _loc_row.setEnabled(
                self._pressureReferenceMode.currentData() == 'point'))

        self._ui.useMomentumPredictor.parentWidget().layout().addWidget(
            self._solutionControlsGroup)

        # Stress Analysis (solidDisplacement).
        #
        # Its own group rather than three more rows on Solution Controls: these
        # belong to a different solver family, and only one of the two groups is
        # ever visible. The writer used to emit `compactNormalStress yes;
        # D 1e-06;` as literals and had no way to emit `accelerationFactor` at
        # all, so beamEndLoad -- which asks for the non-compact stress form with
        # accelerationFactor 1.9 -- could not be expressed.
        self._structuralSolidGroup = QGroupBox(self.tr("Stress Analysis"), self)
        self._structuralSolidGroup.setObjectName("structuralSolidGroup")
        _ss_form = QFormLayout(self._structuralSolidGroup)

        self._compactNormalStress = QComboBox(self)
        self._compactNormalStress.setObjectName("compactNormalStress")
        self._compactNormalStress.addItem(self.tr("Compact"), 'true')
        self._compactNormalStress.addItem(self.tr("Full"), 'false')
        self._compactNormalStress.setToolTip(self.tr(
            "Form of the normal-stress term. OpenFOAM requires this key, so it "
            "is always written."))
        _ss_form.addRow(self.tr("Normal Stress Form"), self._compactNormalStress)

        self._structuralCorrectorTolerance = QLineEdit(self)
        self._structuralCorrectorTolerance.setObjectName("correctorTolerance")
        self._structuralCorrectorTolerance.setToolTip(self.tr(
            "Corrector-loop convergence tolerance (written as D). 0 runs every "
            "corrector without exiting early, which is OpenFOAM's own default."))
        _ss_form.addRow(self.tr("Corrector Tolerance"),
                        self._structuralCorrectorTolerance)

        self._structuralAccelerationFactor = QLineEdit(self)
        self._structuralAccelerationFactor.setObjectName("accelerationFactor")
        self._structuralAccelerationFactor.setToolTip(self.tr(
            "Over-relaxation of the displacement corrector. 1 is no "
            "acceleration; raise it for higher Poisson ratios."))
        _ss_form.addRow(self.tr("Acceleration Factor"),
                        self._structuralAccelerationFactor)

        self._ui.useMomentumPredictor.parentWidget().layout().addWidget(
            self._structuralSolidGroup)

        # Keep all five actions directly visible in a compact two-column grid.
        from PySide6.QtWidgets import QGridLayout
        parent_layout = self._ui.advanced.parentWidget().layout()
        parent_layout.removeWidget(self._ui.linearSolvers)
        parent_layout.removeWidget(self._ui.advanced)
        action_grid = QGridLayout()
        action_grid.setContentsMargins(0, 0, 0, 0)
        action_grid.setHorizontalSpacing(6)
        action_grid.setVerticalSpacing(6)
        actions = (
            self._ui.linearSolvers,
            self._resetButton,
            self._schemeOverridesButton,
            self._relaxationOverridesButton,
            self._ui.advanced,
        )
        for index, button in enumerate(actions):
            action_grid.addWidget(button, index // 2, index % 2)
        parent_layout.addLayout(action_grid)
        self._actionGrid = action_grid

        self._configureResponsiveWidths()
        
        self._resetButton.clicked.connect(self._resetToDefaults)

        self._updateEnabled()
        self._connectSignalsSlots()

    def _configureResponsiveWidths(self):
        """Bound dense value columns and preserve complete combo captions."""
        urf_fields = (
            self._ui.underRelaxationFactorPressure,
            self._ui.underRelaxationFactorPressureFinal,
            self._ui.underRelaxationFactorMomentum,
            self._ui.underRelaxationFactorMomentumFinal,
            self._ui.underRelaxationFactorEnergy,
            self._ui.underRelaxationFactorEnergyFinal,
            self._ui.underRelaxationFactorTurbulence,
            self._ui.underRelaxationFactorTurbulenceFinal,
            self._ui.underRelaxationFactorDensity,
            self._ui.underRelaxationFactorDensityFinal,
            self._ui.underRelaxationFactorVolumeFraction,
            self._ui.underRelaxationFactorVolumeFractionFinal,
            self._ui.underRelaxationFactorScalar,
            self._ui.underRelaxationFactorScalarFinal,
            self._ui.underRelaxationFactorSpecies,
            self._ui.underRelaxationFactorSpeciesFinal,
        )
        convergence_fields = (
            self._ui.absolutePressure, self._ui.relativePressure,
            self._ui.absoluteDensity, self._ui.relativeDensity,
            self._ui.absoluteMomentum, self._ui.relativeMomentum,
            self._ui.absoluteEnergy, self._ui.relativeEnergy,
            self._ui.absoluteTurbulence, self._ui.relativeTurbulence,
            self._ui.absoluteVolumeFraction, self._ui.relativeVolumeFraction,
            self._ui.absoluteScalar, self._ui.relativeScalar,
            self._ui.absoluteSpecies, self._ui.relativeSpecies,
        )
        for field in (*urf_fields, *convergence_fields):
            configure_numeric_field(field, 78, 112)

        for grid in (self._ui.underRelaxationFactorsLayout,
                     self._ui.convergenceCriteriaLyaout):
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 0)
            grid.setColumnStretch(2, 0)

        for combo in (
            self._ui.pressureVelocityCouplingScheme,
            self._ui.discretizationSchemeTime,
            self._ui.discretizationSchemePressure,
            self._ui.discretizationSchemeMomentum,
            self._ui.discretizationSchemeEnergy,
            self._ui.discretizationSchemeTurbulence,
            self._ui.discretizationSchemeVolumeFraction,
            self._ui.discretizationSchemeScalar,
            self._ui.discretizationSchemeSpecies,
        ):
            keep_combo_text_discoverable(combo)

        self._ui.underRelaxationFactorHeader.setToolTip(
            self.tr('Standard under-relaxation factor'))
        self._ui.label_8.setToolTip(self.tr('Final-correction factor'))

    def _load(self):
        db = coredb.CoreDB()
        timeIsTransient = GeneralDB.isTimeTransient()
        energyOn = ModelsDB.isEnergyModelOn()
        turbulenceOn = TurbulenceModelsDB.getModel()not in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR)
        # A multiphaseEuler case can carry its multiphase-ness on the SOLVER
        # FAMILY while /models/multiphaseModels/model stays 'off' (hydrofoil,
        # LBend, bubbleColumnLES all persist model=off yet generate per-phase
        # fields). Gating purely on the model left the multiphase numerics group
        # disabled for exactly those cases, so nCorrectors could not be authored
        # at all.
        multiphaseOn = ModelsDB.isMultiphaseModelOn()
        if not multiphaseOn:
            # A multiphaseEuler case can leave /models/multiphaseModels/model
            # at 'off' and carry its phases on the REGION instead (hydrofoil,
            # LBend and bubbleColumnLES all persist model=off yet generate
            # per-phase fields). Gating purely on the model left the multiphase
            # numerics group disabled for exactly those cases, so the tutorials'
            # nCorrectors could not be authored at all.
            #
            # Region secondary materials are the durable signal: they exist as
            # soon as the phases are defined, unlike findSolver(), which is not
            # resolvable this early, and unlike the FeatureAvailability
            # predicates, which all reduce back to the same model value.
            try:
                for _r in db.getRegions():
                    if RegionDB.getSecondaryMaterials(_r):
                        multiphaseOn = True
                        break
            except Exception:
                logger.debug('region phase probe failed; keeping the '
                             'model-based decision', exc_info=True)
        if not multiphaseOn:
            # Last resort: ask the same question the WRITER asks. fvSolution
            # emits the multiphase PIMPLE block when findSolver() resolves to
            # multiphaseEuler (fv_solution.py), and it reads nCorrectors from
            # the multiphase field — so whenever that block is going to be
            # written the control must be reachable, or the case can only ever
            # generate the default corrector count. fluidisedBed sits exactly
            # here: neither the model value nor a secondary material says
            # multiphase, yet it generates per-phase files.
            #
            # Kept last and guarded because findSolver() is not resolvable
            # before the mesh and materials exist; failing to resolve simply
            # leaves the earlier decision standing.
            try:
                from foamflow.openfoam.solver import findSolver
                cmd = findSolver()
                if cmd is not None and getattr(cmd, 'solver_module', '') == 'multiphaseEuler':
                    multiphaseOn = True
            except Exception:
                logger.debug('solver-module phase probe failed; keeping the '
                             'model-based decision', exc_info=True)
        scalarOn = bool(db.getUserDefinedScalars())
        speciesOn = ModelsDB.isSpeciesModelOn()

        allRoundSolver = foamflow.openfoam.solver.allRoundSolver()  # this solver is able to solve both steady and transient
        pimpleControlsVisible = timeIsTransient or allRoundSolver

        # Always available. OpenFOAM's fluidSolutionControl reads
        # `momentumPredictor` for the SIMPLE loop exactly as it does for PIMPLE,
        # and the writer emits it in both blocks — so hiding it on a steady or
        # LTS case concealed a control that still decides whether the momentum
        # equation is solved before the pressure correction.
        # counterFlowFlame2DLTS asks for `momentumPredictor no` and could not
        # say so.
        self._ui.useMomentumPredictor.setVisible(True)

        # Stress Analysis and the fluid Solution Controls are alternatives:
        # solidDisplacement reads compactNormalStress / D / accelerationFactor
        # and nothing else, and a fluid case never reads any of them.
        structuralOn = self._isStructuralSolidCase()
        self._structuralSolidGroup.setVisible(structuralOn)
        self._solutionControlsGroup.setVisible(pimpleControlsVisible
                                               and not structuralOn)

        self._ui.discretizationSchemeTime.setEnabled(timeIsTransient)
        self._ui.discretizationSchemePressure.setEnabled(True)
        self._ui.discretizationSchemeEnergy.setEnabled(energyOn)
        self._ui.discretizationSchemeTurbulence.setEnabled(turbulenceOn)
        self._ui.discretizationSchemeVolumeFraction.setEnabled(multiphaseOn)

        self._ui.underRelaxationFactorPressure.setEnabled(True)
        self._ui.underRelaxationFactorPressureFinal.setEnabled(True)
        self._ui.underRelaxationFactorMomentum.setEnabled(True)
        self._ui.underRelaxationFactorMomentumFinal.setEnabled(True)
        self._ui.underRelaxationFactorEnergy.setEnabled(energyOn)
        self._ui.underRelaxationFactorEnergyFinal.setEnabled(energyOn)
        self._ui.underRelaxationFactorTurbulence.setEnabled(turbulenceOn)
        self._ui.underRelaxationFactorTurbulenceFinal.setEnabled(turbulenceOn)
        self._ui.underRelaxationFactorDensity.setEnabled(True)
        self._ui.underRelaxationFactorDensityFinal.setEnabled(True)
        self._ui.underRelaxationFactorVolumeFraction.setEnabled(multiphaseOn)
        self._ui.underRelaxationFactorVolumeFractionFinal.setEnabled(multiphaseOn)

        # Outer correctors, for the same reason as the pressure correctors
        # below: where the module's block is PIMPLE — which for `fluid` includes
        # a steady run — this is the outer iteration count and it IS read.
        # simpleRushtonMRF's tutorial asks for two and the control was greyed
        # out, so the value could not be entered at all.
        self._ui.label_15.setVisible(True)
        self._ui.maxIterationsPerTimeStep.setVisible(True)
        self._ui.maxIterationsPerTimeStep.setEnabled(True)

        # Pressure correctors stay available in a STEADY run.
        #
        # OpenFOAM 13 reads the outer-loop dictionary as PIMPLE wherever the
        # module has one and only falls back to SIMPLE when PIMPLE is absent AND
        # the schemes are steady (singleRegionSolutionControl.C:57). For the
        # `fluid` module the steady block IS PIMPLE, so nCorrectors is live —
        # and this control was hidden exactly there, which is the one place it
        # decides anything. iglooWithFridges asks for two pressure corrections
        # per iteration and there was no way to say so.
        #
        # Where the block really is SIMPLE the key is simply not read, so
        # showing the control costs nothing; hiding it lost a real setting.
        self._ui.label_16.setVisible(True)
        self._ui.numberOfCorrectors.setVisible(True)
        self._ui.numberOfCorrectors.setEnabled(True)


        if multiphaseOn:
            self._ui.multiphase.setVisible(True)
            self._ui.multiphaseMaxIterationsPerTimeStep.setEnabled(True)
            self._ui.multiphaseNumberOfCorrectors.setEnabled(True)
            for _e in self._alphaIterations.values():
                _e.setEnabled(True)
        else:
            self._ui.multiphase.setVisible(False)

        compressibleOn = GeneralDB.isCompressible()
        self._ui.absolutePressure.setEnabled(True)
        self._ui.relativePressure.setEnabled(pimpleControlsVisible)
        self._ui.absoluteDensity.setEnabled(compressibleOn)
        self._ui.relativeDensity.setEnabled(pimpleControlsVisible and compressibleOn)
        self._ui.relativeMomentum.setEnabled(pimpleControlsVisible)
        self._ui.absoluteEnergy.setEnabled(energyOn)
        self._ui.relativeEnergy.setEnabled(pimpleControlsVisible and energyOn)
        self._ui.absoluteTurbulence.setEnabled(turbulenceOn)
        self._ui.relativeTurbulence.setEnabled(pimpleControlsVisible and turbulenceOn)
        self._ui.absoluteVolumeFraction.setEnabled(multiphaseOn)
        self._ui.relativeVolumeFraction.setEnabled(multiphaseOn)

        self._setConvergenceRowVisible(self._ui.label_21, self._ui.absoluteDensity, self._ui.relativeDensity, compressibleOn)
        self._setConvergenceRowVisible(self._ui.label_25, self._ui.absoluteEnergy, self._ui.relativeEnergy, energyOn)
        self._setConvergenceRowVisible(self._ui.label_27, self._ui.absoluteTurbulence, self._ui.relativeTurbulence, turbulenceOn)
        self._setConvergenceRowVisible(self._ui.label_28, self._ui.absoluteVolumeFraction, self._ui.relativeVolumeFraction, multiphaseOn)
        self._setConvergenceRowVisible(self._ui.label_30, self._ui.absoluteScalar, self._ui.relativeScalar, scalarOn)
        self._setConvergenceRowVisible(self._ui.label_39, self._ui.absoluteSpecies, self._ui.relativeSpecies, speciesOn)

        if scalarOn:
            self._ui.discretizationSchemeScalar.setEnabled(True)
            self._ui.underRelaxationFactorScalar.setEnabled(True)
            self._ui.underRelaxationFactorScalarFinal.setEnabled(True)
        else:
            self._ui.discretizationSchemeScalar.setEnabled(False)
            self._ui.underRelaxationFactorScalar.setEnabled(False)
            self._ui.underRelaxationFactorScalarFinal.setEnabled(False)

        if speciesOn:
            self._ui.discretizationSchemeSpecies.setEnabled(True)
            self._ui.underRelaxationFactorSpecies.setEnabled(True)
            self._ui.underRelaxationFactorSpeciesFinal.setEnabled(True)
            self._ui.absoluteSpecies.setEnabled(True)
            self._ui.relativeSpecies.setEnabled(True)
        else:
            self._ui.discretizationSchemeSpecies.setEnabled(False)
            self._ui.underRelaxationFactorSpecies.setEnabled(False)
            self._ui.underRelaxationFactorSpeciesFinal.setEnabled(False)
            self._ui.absoluteSpecies.setEnabled(False)
            self._ui.relativeSpecies.setEnabled(False)

        self._ui.pressureVelocityCouplingScheme.setCurrentData(
            PressureVelocityCouplingScheme(db.getValue(self._xpath + '/pressureVelocityCouplingScheme')))



        discretizationSchemeTime = ImplicitDiscretizationScheme(
            db.getValue(self._xpath + '/discretizationSchemes/time'))

        self._ui.useMomentumPredictor.setChecked(db.getValue(self._xpath + '/useMomentumPredictor') == 'true')

        for name, combo in self._solutionControlCombos.items():
            try:
                value = db.getValue(self._xpath + f'/solutionControls/{name}')
            except LookupError:
                value = 'default'
            combo.setCurrentIndex(max(0, combo.findData(value or 'default')))
        try:
            prefMode = db.getValue(self._xpath + '/solutionControls/pressureReferenceMode')
        except LookupError:
            prefMode = 'cell'
        self._pressureReferenceMode.setCurrentIndex(
            max(0, self._pressureReferenceMode.findData(prefMode or 'cell')))
        for axis, edit in self._pressureReferenceLocation.items():
            try:
                edit.setText(db.getValue(
                    f'/referenceValues/referencePressureLocation/{axis}'))
            except LookupError:
                edit.setText('0')
        self._pressureReferenceLocationRow.setEnabled(prefMode == 'point')
        try:
            self._referencePressure.setText(db.getValue('/referenceValues/pressure'))
        except LookupError:
            self._referencePressure.setText('0')
        for _bound, _edit in self._densityLimits.items():
            try:
                _edit.setText(db.getValue(
                    self._xpath + f'/solutionControls/{_bound}') or '')
            except LookupError:
                _edit.setText('')
        for _leaf, _edit in self._alphaIterations.items():
            try:
                _edit.setText(db.getValue(
                    self._xpath + f'/multiphase/{_leaf}') or '')
            except LookupError:
                _edit.setText('')
        for _leaf, _edit in self._numericControls.items():
            try:
                _edit.setText(db.getValue(
                    self._xpath + f'/solutionControls/{_leaf}') or '')
            except LookupError:
                _edit.setText('')

        # Stress Analysis. `structuralSolid` is minOccurs="0", so a project
        # saved before it existed has no element and the writer's historical
        # literals stand in.
        for _xp, _widget, _fallback in (
                ('correctorTolerance', self._structuralCorrectorTolerance, '1e-06'),
                ('accelerationFactor', self._structuralAccelerationFactor, '1')):
            try:
                _widget.setText(db.getValue(
                    self._xpath + f'/structuralSolid/{_xp}') or _fallback)
            except LookupError:
                _widget.setText(_fallback)
        try:
            _compact = db.getValue(self._xpath + '/structuralSolid/compactNormalStress')
        except LookupError:
            _compact = 'true'
        self._compactNormalStress.setCurrentIndex(
            max(0, self._compactNormalStress.findData(
                'true' if str(_compact).lower() in ('true', 'yes', 'on', '1')
                else 'false')))

        self._ui.discretizationSchemeTime.setCurrentIndex(
            self._ui.discretizationSchemeTime.findData(discretizationSchemeTime))
        self._ui.discretizationSchemePressure.setCurrentData(
            InterpolationScheme(db.getValue(self._xpath + '/discretizationSchemes/pressure')))
        self._ui.discretizationSchemeMomentum.setCurrentData(
            UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/momentum')))
        self._ui.discretizationSchemeEnergy.setCurrentData(
            UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/energy')))
        self._ui.discretizationSchemeTurbulence.setCurrentData(
            UpwindDiscretizationScheme(
                db.getValue(self._xpath + '/discretizationSchemes/turbulentKineticEnergy')))
        self._ui.discretizationSchemeVolumeFraction.setCurrentData(
            UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/volumeFraction')))
        self._ui.discretizationSchemeScalar.setCurrentData(
            UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/scalar')))
        self._ui.discretizationSchemeSpecies.setCurrentData(
            UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/species')))
        try:
            self._limitedLinearCoefficient.setText(
                db.getValue(self._xpath + '/discretizationSchemes/limitedLinearCoefficient'))
        except Exception:
            self._limitedLinearCoefficient.setText('1')  # optional element absent in older configs

        self._ui.underRelaxationFactorPressure.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/pressure'))
        self._ui.underRelaxationFactorPressureFinal.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/pressureFinal'))
        self._ui.underRelaxationFactorMomentum.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/momentum'))
        self._ui.underRelaxationFactorMomentumFinal.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/momentumFinal'))
        self._ui.underRelaxationFactorEnergy.setText(db.getValue(self._xpath + '/underRelaxationFactors/energy'))
        self._ui.underRelaxationFactorEnergyFinal.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/energyFinal'))
        self._ui.underRelaxationFactorTurbulence.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/turbulence'))
        self._ui.underRelaxationFactorTurbulenceFinal.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/turbulenceFinal'))
        self._ui.underRelaxationFactorDensity.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/density'))
        self._ui.underRelaxationFactorDensityFinal.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/densityFinal'))
        self._ui.underRelaxationFactorVolumeFraction.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/volumeFraction'))
        self._ui.underRelaxationFactorVolumeFractionFinal.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/volumeFractionFinal'))
        self._ui.underRelaxationFactorScalar.setText(db.getValue(self._xpath + '/underRelaxationFactors/scalar'))
        self._ui.underRelaxationFactorScalarFinal.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/scalarFinal'))
        self._ui.underRelaxationFactorSpecies.setText(db.getValue(self._xpath + '/underRelaxationFactors/species'))
        self._ui.underRelaxationFactorSpeciesFinal.setText(
            db.getValue(self._xpath + '/underRelaxationFactors/speciesFinal'))

        self._ui.limitingFactor.setText(db.getValue(self._xpath + '/highOrderTermRelaxation/relaxationFactor'))
        self._ui.improveStability.setChecked(
            db.getAttribute(self._xpath + '/highOrderTermRelaxation', 'disabled') == 'false')

        self._ui.maxIterationsPerTimeStep.setText(db.getValue(self._xpath + '/maxIterationsPerTimeStep'))
        self._ui.numberOfCorrectors.setText(db.getValue(self._xpath + '/numberOfCorrectors'))
        self._ui.numberOfNonOrthogonalCorrectors.setText(db.getValue(self._xpath + '/numberOfNonOrthogonalCorrectors'))

        self._ui.multiphaseMaxIterationsPerTimeStep.setText(
            db.getValue(self._xpath + '/multiphase/maxIterationsPerTimeStep'))
        self._ui.multiphaseNumberOfCorrectors.setText(
            db.getValue(self._xpath + '/multiphase/numberOfCorrectors'))
        if db.getValue(self._xpath + '/multiphase/useSemiImplicitMules') == 'true':
            self._ui.mulesSemiImplicit.setChecked(True)
        else:
            self._ui.mullesExplicit.setChecked(True)
        self._ui.phaseInterfaceCompressionFactor.setText(
            db.getValue(self._xpath + '/multiphase/phaseInterfaceCompressionFactor'))
        self._ui.numberOfMulesIterations.setText(
            db.getValue(self._xpath + '/multiphase/numberOfMulesIterations'))

        self._ui.absolutePressure.setText(db.getValue(self._xpath + '/convergenceCriteria/pressure/absolute'))
        self._ui.relativePressure.setText(db.getValue(self._xpath + '/convergenceCriteria/pressure/relative'))
        self._ui.absoluteDensity.setText(db.getValue(self._xpath + '/convergenceCriteria/density/absolute'))
        self._ui.relativeDensity.setText(db.getValue(self._xpath + '/convergenceCriteria/density/relative'))
        self._ui.absoluteMomentum.setText(db.getValue(self._xpath + '/convergenceCriteria/momentum/absolute'))
        self._ui.relativeMomentum.setText(db.getValue(self._xpath + '/convergenceCriteria/momentum/relative'))
        self._ui.absoluteEnergy.setText(db.getValue(self._xpath + '/convergenceCriteria/energy/absolute'))
        self._ui.relativeEnergy.setText(db.getValue(self._xpath + '/convergenceCriteria/energy/relative'))
        self._ui.absoluteTurbulence.setText(db.getValue(self._xpath + '/convergenceCriteria/turbulence/absolute'))
        self._ui.relativeTurbulence.setText(db.getValue(self._xpath + '/convergenceCriteria/turbulence/relative'))
        self._ui.absoluteVolumeFraction.setText(
            db.getValue(self._xpath + '/convergenceCriteria/volumeFraction/absolute'))
        self._ui.relativeVolumeFraction.setText(
            db.getValue(self._xpath + '/convergenceCriteria/volumeFraction/relative'))
        self._ui.absoluteScalar.setText(db.getValue(self._xpath + '/convergenceCriteria/scalar/absolute'))
        self._ui.relativeScalar.setText(db.getValue(self._xpath + '/convergenceCriteria/scalar/relative'))
        self._ui.absoluteSpecies.setText(db.getValue(self._xpath + '/convergenceCriteria/species/absolute'))
        self._ui.relativeSpecies.setText(db.getValue(self._xpath + '/convergenceCriteria/species/relative'))

        discretizationSchemeLayout = self._ui.discretizationSchemes.layout()
        underRelaxationFactorLayout = self._ui.underRelaxationFactors.layout()
        convergenceCriteriaLayout = self._ui.convergenceCriteria.layout()

        while discretizationSchemeLayout.rowCount() > self._discretizationSchemesCount:
            discretizationSchemeLayout.removeRow(self._discretizationSchemesCount)

        while underRelaxationFactorLayout.count() > self._underRelaxationFactorsCount:
            widget = underRelaxationFactorLayout.itemAt(self._underRelaxationFactorsCount).widget()
            underRelaxationFactorLayout.removeWidget(widget)
            widget.deleteLater()

        while convergenceCriteriaLayout.count() > self._convergenceCriteriaCount:
            widget = convergenceCriteriaLayout.itemAt(self._convergenceCriteriaCount).widget()
            convergenceCriteriaLayout.removeWidget(widget)
            widget.deleteLater()

    @staticmethod
    def _setConvergenceRowVisible(label, absolute, relative, visible):
        label.setVisible(visible)
        absolute.setVisible(visible)
        relative.setVisible(visible)

    @staticmethod
    def _normalizeOpenFoamScalarText(value):
        text = (value or '').strip()
        if text.startswith('+.'):
            return '0' + text[1:]
        if text.startswith('-.'):
            return '-0' + text[1:]
        if text.startswith('.'):
            return '0' + text
        return text

    def _appendConvergenceCriterion(self, writer, variable, absolute, relative, label):
        writer.append(self._xpath + f'/convergenceCriteria/{variable}/absolute',
                      self._normalizeOpenFoamScalarText(absolute.text()),
                      self.tr(f'Convergence Criteria Absolute {label}'))
        writer.append(self._xpath + f'/convergenceCriteria/{variable}/relative',
                      self._normalizeOpenFoamScalarText(relative.text()),
                      self.tr(f'Convergence Criteria Relative {label}'))

    @qasync.asyncSlot()
    async def save(self):
        writer = CoreDBWriter()
        writer.append(self._xpath + '/pressureVelocityCouplingScheme',
                      self._ui.pressureVelocityCouplingScheme.currentValue(),
                      self.tr('Pressure-Velocity Coupling Scheme'))



        writer.append(self._xpath + '/useMomentumPredictor',
                      'true' if self._ui.useMomentumPredictor.isChecked() else 'false',
                      self.tr('Use Momentum Predictor'))

        for name, combo in self._solutionControlCombos.items():
            writer.append(self._xpath + f'/solutionControls/{name}',
                          combo.currentData() or 'default', name)
        writer.append(self._xpath + '/solutionControls/pressureReferenceMode',
                      self._pressureReferenceMode.currentData() or 'cell',
                      self.tr('Pressure Reference Mode'))
        for axis, edit in self._pressureReferenceLocation.items():
            if edit.text().strip():
                writer.append(
                    f'/referenceValues/referencePressureLocation/{axis}',
                    edit.text().strip(),
                    self.tr('Reference Pressure Location') + f' {axis}')
        if self._referencePressure.text().strip():
            writer.append('/referenceValues/pressure',
                          self._referencePressure.text().strip(),
                          self.tr('Reference Pressure'))
        # Written even when blank: clearing the field has to be able to REMOVE
        # the bound, not just leave the previous one in place.
        for _bound, _edit in self._densityLimits.items():
            writer.append(self._xpath + f'/solutionControls/{_bound}',
                          _edit.text().strip(), _bound)
        for _leaf, _edit in self._alphaIterations.items():
            writer.append(self._xpath + f'/multiphase/{_leaf}',
                          _edit.text().strip(), _leaf)
        for _leaf, _edit in self._numericControls.items():
            writer.append(self._xpath + f'/solutionControls/{_leaf}',
                          _edit.text().strip(), _leaf)

        writer.append(self._xpath + '/structuralSolid/compactNormalStress',
                      self._compactNormalStress.currentData() or 'true',
                      self.tr('Compact Normal Stress'))
        for _xp, _widget in (
                ('correctorTolerance', self._structuralCorrectorTolerance),
                ('accelerationFactor', self._structuralAccelerationFactor)):
            if _widget.text().strip():
                writer.append(self._xpath + f'/structuralSolid/{_xp}',
                              _widget.text().strip(), _xp)

        writer.append(self._xpath + '/discretizationSchemes/time',
                      self._ui.discretizationSchemeTime.currentData().value,
                      self.tr('Time Discretization Scheme'))
        writer.append(self._xpath + '/discretizationSchemes/pressure',
                      self._ui.discretizationSchemePressure.currentValue(),
                      self.tr('Pressure Discretization Scheme'))
        writer.append(self._xpath + '/discretizationSchemes/momentum',
                      self._ui.discretizationSchemeMomentum.currentValue(),
                      self.tr('Momentum Discretization Scheme'))
        writer.append(self._xpath + '/discretizationSchemes/energy',
                      self._ui.discretizationSchemeEnergy.currentValue(),
                      self.tr('Energy Discretization Scheme'))
        writer.append(self._xpath + '/discretizationSchemes/turbulentKineticEnergy',
                      self._ui.discretizationSchemeTurbulence.currentValue(),
                      self.tr('Turbulence Discretization Scheme'))
        writer.append(self._xpath + '/discretizationSchemes/volumeFraction',
                      self._ui.discretizationSchemeVolumeFraction.currentValue(),
                      self.tr('Volume Fraction Discretization Scheme'))
        writer.append(self._xpath + '/discretizationSchemes/scalar',
                      self._ui.discretizationSchemeScalar.currentValue(),
                      self.tr('Scalar Discretization Scheme'))
        writer.append(self._xpath + '/discretizationSchemes/species',
                      self._ui.discretizationSchemeSpecies.currentValue(),
                      self.tr('Species Discretization Scheme'))

        # Optional element (minOccurs=0): update when present, create otherwise.
        from foamflow.coredb import coredb as _coredb
        _llXPath = self._xpath + '/discretizationSchemes/limitedLinearCoefficient'
        _llValue = self._limitedLinearCoefficient.text().strip() or '1'
        if _coredb.CoreDB().exists(_llXPath):
            writer.append(_llXPath, _llValue, self.tr('Limited Linear Coefficient'))
        else:
            writer.addElement(self._xpath + '/discretizationSchemes',
                              f'<limitedLinearCoefficient xmlns="https://foamflow.org">{_llValue}</limitedLinearCoefficient>')

        writer.append(self._xpath + '/underRelaxationFactors/pressure',
                      self._ui.underRelaxationFactorPressure.text(), self.tr('Under-Relaxation Factor Pressure'))
        writer.append(self._xpath + '/underRelaxationFactors/pressureFinal',
                      self._ui.underRelaxationFactorPressureFinal.text(),
                      self.tr('Under-Relaxation Factor Pressure Final'))
        writer.append(self._xpath + '/underRelaxationFactors/momentum',
                      self._ui.underRelaxationFactorMomentum.text(), self.tr('Under-Relaxation Factor Momentum'))
        writer.append(self._xpath + '/underRelaxationFactors/momentumFinal',
                      self._ui.underRelaxationFactorMomentumFinal.text(),
                      self.tr('Under-Relaxation Factor Momentum Final'))
        writer.append(self._xpath + '/underRelaxationFactors/energy',
                      self._ui.underRelaxationFactorEnergy.text(), self.tr('Under-Relaxation Factor Energy'))
        writer.append(self._xpath + '/underRelaxationFactors/energyFinal',
                      self._ui.underRelaxationFactorEnergyFinal.text(), self.tr('Under-Relaxation Factor Energy Final'))
        writer.append(self._xpath + '/underRelaxationFactors/turbulence',
                      self._ui.underRelaxationFactorTurbulence.text(), self.tr('Under-Relaxation Factor Turbulence'))
        writer.append(self._xpath + '/underRelaxationFactors/turbulenceFinal',
                      self._ui.underRelaxationFactorTurbulenceFinal.text(),
                      self.tr('Under-Relaxation Factor Turbulence Final'))
        writer.append(self._xpath + '/underRelaxationFactors/density',
                      self._ui.underRelaxationFactorDensity.text(), self.tr('Under-Relaxation Factor Density'))
        writer.append(self._xpath + '/underRelaxationFactors/densityFinal',
                      self._ui.underRelaxationFactorDensityFinal.text(),
                      self.tr('Under-Relaxation Factor Density Final'))
        writer.append(self._xpath + '/underRelaxationFactors/volumeFraction',
                      self._ui.underRelaxationFactorVolumeFraction.text(),
                      self.tr('Under-Relaxation Factor Volume Fraction'))
        writer.append(self._xpath + '/underRelaxationFactors/volumeFractionFinal',
                      self._ui.underRelaxationFactorVolumeFractionFinal.text(),
                      self.tr('Under-Relaxation Factor Volume Fraction Final'))
        writer.append(self._xpath + '/underRelaxationFactors/scalar', self._ui.underRelaxationFactorScalar.text(),
                      self.tr('Under-Relaxation Scalar'))
        writer.append(self._xpath + '/underRelaxationFactors/scalarFinal',
                      self._ui.underRelaxationFactorScalarFinal.text(), self.tr('Under-Relaxation Scalar Final'))
        writer.append(self._xpath + '/underRelaxationFactors/species', self._ui.underRelaxationFactorSpecies.text(),
                      self.tr('Under-Relaxation Species'))
        writer.append(self._xpath + '/underRelaxationFactors/speciesFinal',
                      self._ui.underRelaxationFactorSpeciesFinal.text(), self.tr('Under-Relaxation Species Final'))

        if self._ui.improveStability.isChecked():
            writer.append(self._xpath + '/highOrderTermRelaxation/relaxationFactor',
                          self._ui.limitingFactor.text(), self.tr('Limiting Factor'))
            writer.setAttribute(self._xpath + '/highOrderTermRelaxation', 'disabled', 'false')
        else:
            writer.setAttribute(self._xpath + '/highOrderTermRelaxation', 'disabled', 'true')

        writer.append(self._xpath + '/maxIterationsPerTimeStep',
                      self._ui.maxIterationsPerTimeStep.text(), self.tr('Max Iterations per Time Step'))
        writer.append(self._xpath + '/numberOfCorrectors',
                      self._ui.numberOfCorrectors.text(), self.tr('Number of Correctors'))
        writer.append(self._xpath + '/numberOfNonOrthogonalCorrectors',
                      self._ui.numberOfNonOrthogonalCorrectors.text(), self.tr('Number of Non-orthogonal Correctors'))

        writer.append(self._xpath + '/multiphase/maxIterationsPerTimeStep',
                      self._ui.multiphaseMaxIterationsPerTimeStep.text(),
                      self.tr('Multiphase Max Iterations per Time Step'))
        writer.append(self._xpath + '/multiphase/numberOfCorrectors',
                      self._ui.multiphaseNumberOfCorrectors.text(), self.tr('Multiphase Number of Correctors'))
        writer.append(self._xpath + '/multiphase/useSemiImplicitMules',
                      'true' if self._ui.mulesSemiImplicit.isChecked() else 'false',
                      self.tr('Semi-Implicit MULES'))
        writer.append(self._xpath + '/multiphase/phaseInterfaceCompressionFactor',
                      self._ui.phaseInterfaceCompressionFactor.text(), self.tr('Phase Interface Compression Factor'))
        writer.append(self._xpath + '/multiphase/numberOfMulesIterations',
                      self._ui.numberOfMulesIterations.text(), self.tr('Number of MULES iterations over the limiter'))

        self._appendConvergenceCriterion(writer, 'pressure',
                                         self._ui.absolutePressure, self._ui.relativePressure,
                                         'Pressure')
        self._appendConvergenceCriterion(writer, 'density',
                                         self._ui.absoluteDensity, self._ui.relativeDensity,
                                         'Density')
        self._appendConvergenceCriterion(writer, 'momentum',
                                         self._ui.absoluteMomentum, self._ui.relativeMomentum,
                                         'Momentum')
        self._appendConvergenceCriterion(writer, 'energy',
                                         self._ui.absoluteEnergy, self._ui.relativeEnergy,
                                         'Energy')
        self._appendConvergenceCriterion(writer, 'turbulence',
                                         self._ui.absoluteTurbulence, self._ui.relativeTurbulence,
                                         'Turbulence')
        self._appendConvergenceCriterion(writer, 'volumeFraction',
                                         self._ui.absoluteVolumeFraction, self._ui.relativeVolumeFraction,
                                         'Volume Fraction')
        self._appendConvergenceCriterion(writer, 'scalar',
                                         self._ui.absoluteScalar, self._ui.relativeScalar,
                                         'Scalar')
        self._appendConvergenceCriterion(writer, 'species',
                                         self._ui.absoluteSpecies, self._ui.relativeSpecies,
                                         'Species')

        errorCount = writer.write()
        if errorCount > 0:
            QMessageBox.critical(self, self.tr('Input Error'), writer.firstError().toMessage())
            return False

        return True

    def showEvent(self, ev):
        if not ev.spontaneous():
            self._load()

        return super().showEvent(ev)

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)

        self._ui.advanced.clicked.connect(self._advancedSetup)
        self._ui.linearSolvers.clicked.connect(self._linearSolversSetup)
        self._schemeOverridesButton.clicked.connect(self._schemeOverridesSetup)
        self._relaxationOverridesButton.clicked.connect(self._relaxationOverridesSetup)

    def _updateEnabled(self):
        facade = WorkflowAPIFacade.instance()
        self._ui.scrollArea.setEnabled(not facade.is_batch_running())
        self._ui.advanced.setEnabled(not facade.is_batch_running())
        self._ui.linearSolvers.setEnabled(not facade.is_batch_running())
        self._resetButton.setEnabled(not facade.is_batch_running())
        self._schemeOverridesButton.setEnabled(not facade.is_batch_running())
        self._relaxationOverridesButton.setEnabled(not facade.is_batch_running())

    def _resetToDefaults(self):
        from PySide6.QtWidgets import QMessageBox
        reply = QMessageBox.question(
            self,
            self.tr("Reset to Defaults?"),
            self.tr("Are you sure you want to reset all numerical conditions settings to their default values?\n\n"
                    "This will not affect saved database settings until you save the page."),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if reply != QMessageBox.Yes:
            return

        # Reset discretization schemes
        self._ui.pressureVelocityCouplingScheme.setCurrentData(PressureVelocityCouplingScheme.SIMPLE)
        self._ui.useMomentumPredictor.setChecked(False)
        for combo in self._solutionControlCombos.values():
            combo.setCurrentIndex(max(0, combo.findData('default')))
        self._pressureReferenceMode.setCurrentIndex(
            max(0, self._pressureReferenceMode.findData('cell')))
        self._ui.discretizationSchemeTime.setCurrentIndex(
            self._ui.discretizationSchemeTime.findData(ImplicitDiscretizationScheme.FIRST_ORDER_IMPLICIT))
        self._ui.discretizationSchemePressure.setCurrentData(InterpolationScheme.LINEAR)
        self._ui.discretizationSchemeMomentum.setCurrentData(UpwindDiscretizationScheme.FIRST_ORDER_UPWIND)
        self._ui.discretizationSchemeEnergy.setCurrentData(UpwindDiscretizationScheme.FIRST_ORDER_UPWIND)
        self._ui.discretizationSchemeTurbulence.setCurrentData(UpwindDiscretizationScheme.FIRST_ORDER_UPWIND)
        self._ui.discretizationSchemeVolumeFraction.setCurrentData(UpwindDiscretizationScheme.FIRST_ORDER_UPWIND)
        self._ui.discretizationSchemeScalar.setCurrentData(UpwindDiscretizationScheme.FIRST_ORDER_UPWIND)
        self._ui.discretizationSchemeSpecies.setCurrentData(UpwindDiscretizationScheme.FIRST_ORDER_UPWIND)

        # Reset under-relaxation factors
        self._ui.underRelaxationFactorPressure.setText("0.3")
        self._ui.underRelaxationFactorPressureFinal.setText("0.3")
        self._ui.underRelaxationFactorMomentum.setText("0.7")
        self._ui.underRelaxationFactorMomentumFinal.setText("0.7")
        self._ui.underRelaxationFactorEnergy.setText("0.7")
        self._ui.underRelaxationFactorEnergyFinal.setText("1.0")
        self._ui.underRelaxationFactorTurbulence.setText("0.7")
        self._ui.underRelaxationFactorTurbulenceFinal.setText("0.7")
        self._ui.underRelaxationFactorDensity.setText("1.0")
        self._ui.underRelaxationFactorDensityFinal.setText("1.0")
        self._ui.underRelaxationFactorVolumeFraction.setText("0.5")
        self._ui.underRelaxationFactorVolumeFractionFinal.setText("1.0")
        self._ui.underRelaxationFactorScalar.setText("0.7")
        self._ui.underRelaxationFactorScalarFinal.setText("1.0")
        self._ui.underRelaxationFactorSpecies.setText("0.7")
        self._ui.underRelaxationFactorSpeciesFinal.setText("1.0")

        # Reset limiting factor and improve stability
        self._ui.limitingFactor.setText("0.5")
        self._ui.improveStability.setChecked(False)

        # Reset loop parameters
        self._ui.maxIterationsPerTimeStep.setText("20")
        self._ui.numberOfCorrectors.setText("2")
        self._ui.numberOfNonOrthogonalCorrectors.setText("0")
        self._ui.multiphaseMaxIterationsPerTimeStep.setText("1")
        self._ui.multiphaseNumberOfCorrectors.setText("3")
        self._ui.mulesSemiImplicit.setChecked(True)
        self._ui.phaseInterfaceCompressionFactor.setText("1.0")
        self._ui.numberOfMulesIterations.setText("3")

        # Reset convergence criteria
        self._ui.absolutePressure.setText("1e-06")
        self._ui.relativePressure.setText("0.01")
        self._ui.absoluteDensity.setText("1e-06")
        self._ui.relativeDensity.setText("0.01")
        self._ui.absoluteMomentum.setText("1e-05")
        self._ui.relativeMomentum.setText("0.01")
        self._ui.absoluteEnergy.setText("1e-06")
        self._ui.relativeEnergy.setText("0.01")
        self._ui.absoluteTurbulence.setText("1e-05")
        self._ui.relativeTurbulence.setText("0.01")
        self._ui.absoluteVolumeFraction.setText("1e-06")
        self._ui.relativeVolumeFraction.setText("0.01")
        self._ui.absoluteScalar.setText("1e-06")
        self._ui.relativeScalar.setText("0.01")
        self._ui.absoluteSpecies.setText("1e-06")
        self._ui.relativeSpecies.setText("0.01")

    def _advancedSetup(self):
        self._dialog = AdvancedDialog(self)
        showModelessEditor(self, self._dialog, 'numerics.advanced')

    def _linearSolversSetup(self):
        self._dialog = LinearSolversDialog(self)
        showModelessEditor(self, self._dialog, 'numerics.linearSolvers')

    def _schemeOverridesSetup(self):
        self._dialog = SchemeOverridesDialog(self)
        showModelessEditor(self, self._dialog, 'numerics.schemeOverrides')

    def _relaxationOverridesSetup(self):
        self._dialog = RelaxationOverridesDialog(self)
        showModelessEditor(self, self._dialog, 'numerics.relaxationOverrides')

    @staticmethod
    def _isStructuralSolidCase() -> bool:
        """True for solidDisplacement, whose solution controls are its own set.

        Hidden rather than disabled for a fluid case: compactNormalStress, D and
        accelerationFactor are read by no other module, so showing them there
        would offer settings that cannot take effect.
        """
        try:
            from foamflow.openfoam.solver import is_structural_solid
            return is_structural_solid()
        except Exception:
            logger.debug('structural-solid probe failed; hiding the '
                         'stress-analysis group', exc_info=True)
            return False

    def _makeCollapsible(self, groupbox, collapsed=False):
        """Make an existing QGroupBox collapsible by click."""
        groupbox.setCheckable(True)
        groupbox.setChecked(not collapsed)
        # Store original stylesheet to keep title visible when unchecked
        groupbox.setStyleSheet(
            'QGroupBox::indicator { width: 13px; height: 13px; }'
        )
        # Connect toggled to show/hide children.
        #
        # Qt DISABLES every child of an unchecked checkable QGroupBox, and the
        # check state is being used here purely as a collapse toggle. So a
        # collapsed group left its contents permanently disabled: the Multiphase
        # group starts collapsed, which made multiphaseNumberOfCorrectors
        # untypeable — _load()'s setEnabled(True) on the child loses to the
        # parent. Re-enable after each toggle so collapsing only hides.
        def _toggle(checked, gb=groupbox):
            def _apply(w):
                w.setVisible(checked)
                w.setEnabled(True)
            for i in range(gb.layout().count()):
                item = gb.layout().itemAt(i)
                w = item.widget()
                if w:
                    _apply(w)
                elif item.layout():
                    for j in range(item.layout().count()):
                        sub = item.layout().itemAt(j)
                        if sub.widget():
                            _apply(sub.widget())
        groupbox.toggled.connect(_toggle)
        # Apply initial state
        if collapsed:
            _toggle(False)
