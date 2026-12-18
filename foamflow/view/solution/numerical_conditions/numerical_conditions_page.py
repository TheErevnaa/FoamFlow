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
from foamflow.coredb.unchanged_value_writer import UnchangedValueSkippingWriter
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB, RadiationModel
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
from foamflow.view.solution.panel_fit import fitPanel, inlineScrollArea, wrapCheckBoxes, twoLineButton
from foamflow.view.widgets.narrow_widgets import WrapCheckBox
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
        # UI2 PKG-01/02: one scroll bar (the shell's) and a body that fits 420 px
        inlineScrollArea(self._ui)
        wrapCheckBoxes(self, self._ui)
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
        from PySide6.QtWidgets import QLineEdit as _QLineEdit, QLabel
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
            # FA-A07-2: v13 reads both as labels (setInterfaceRDeltaT.C:55-57,75-77)
            from PySide6.QtGui import QIntValidator as _QIntValidator
            _edit.setValidator(_QIntValidator(0, 1000000, _edit))
            self._alphaIterations[_leaf] = _edit
            self._ui.multiphase.layout().addWidget(QLabel(_label, self))  # FA-A07-3
            self._ui.multiphase.layout().addWidget(_edit)
        self._ui.numberOfMulesIterations.setToolTip(
            self.tr("Number of MULES correction iterations for the volume fraction equation. "
                    "Higher values improve boundedness at the cost of computation time. "
                    "Typical range: 1\u20133.")); self._phasePressure = _PhasePressureControl(self); self._mules = _MulesLimiterControl(self); self._extras = _SolutionExtras(self); self._writeSwitches = _WriteSwitchesControl(self)
        self._ui.discretizationSchemeTime.currentIndexChanged.connect(lambda _i: self._applyAlphaKeyVisibility())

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

        # GG-033: residualControl "ILambda.*" (fvDOM intensity). Added before the
        # layout counts below so the reset that trims late widgets keeps it.
        from PySide6.QtWidgets import QLabel as _QLabel
        _grid = self._ui.convergenceCriteria.layout()
        self._radiationResidualLabel = _QLabel(self.tr('Radiation intensity'), self._ui.convergenceCriteria)
        self._radiationResidual = _QLineEdit(self._ui.convergenceCriteria)
        self._radiationResidual.setObjectName('radiationIntensityResidual')
        _radValidator = QDoubleValidator(0.0, 1.0, 12, self)
        _radValidator.setNotation(QDoubleValidator.Notation.ScientificNotation)
        self._radiationResidual.setValidator(_radValidator)
        self._radiationResidual.setToolTip(self.tr(
            'Absolute residual for the fvDOM intensity equations (residualControl "ILambda.*"). '
            'Empty writes no entry.'))
        _row = _grid.rowCount()
        _grid.addWidget(self._radiationResidualLabel, _row, 0, 1, 1)
        _grid.addWidget(self._radiationResidual, _row, 1, 1, 1)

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

        # TVD limitedLinear is valid for momentum/energy/turbulence and species
        # (XSD enumerations) — keep volumeFraction/scalar on the plain upwind
        # set; species adds it in _speciesDiscretizationSchemes (FF-0057).
        self._tvdDiscretizationSchemes = {
            **self._upwindDiscretizationSchemes,
            UpwindDiscretizationScheme.LIMITED_LINEAR: self.tr('Limited Linear (TVD)'),
        }
        self._momentumDiscretizationSchemes = {
            **self._tvdDiscretizationSchemes,
            UpwindDiscretizationScheme.VAN_LEER_VECTOR: self.tr('van Leer (Vector)'),
            # GG-003/GG-454, GG-029, GG-102 (writer mapping pending M)
            UpwindDiscretizationScheme.LIMITED_LINEAR_V: self.tr('Limited Linear (Vector)'),
            UpwindDiscretizationScheme.LUST: self.tr('LUST'),
            UpwindDiscretizationScheme.VAN_ALBADA_V: self.tr('van Albada (Vector)'),
            UpwindDiscretizationScheme.SECOND_ORDER_UPWIND_GRAD_U:
                self.tr('Second Order Upwind (grad(U), tutorial form)'),  # GG-030
        }
        self._scalarDiscretizationSchemes = {
            **self._tvdDiscretizationSchemes,
            UpwindDiscretizationScheme.VAN_LEER: self.tr('van Leer'),
            UpwindDiscretizationScheme.VAN_ALBADA: self.tr('van Albada'),  # GG-102
        }
        self._transportDiscretizationSchemes = {
            **self._upwindDiscretizationSchemes,
            UpwindDiscretizationScheme.VAN_LEER: self.tr('van Leer'),
            UpwindDiscretizationScheme.LIMITED_LINEAR: self.tr('Limited Linear (TVD)'),  # GG-031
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
            # FA-RG-4: no writer reads this leaf and momentumWeighted(Reconstruct) are not
            # OpenFOAM 13 schemes; the combo is hidden and holds only linear.
        })

        self._ui.discretizationSchemeScalar.addEnumItems(self._transportDiscretizationSchemes)
        self._ui.discretizationSchemeSpecies.addEnumItems(self._speciesDiscretizationSchemes())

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
        # GG-132 / GG-032 / GG-070: optional scheme choices; the first item is
        # today's output and keeps the element out of the case.
        from PySide6.QtWidgets import QComboBox
        _optionalCombos = []
        for _leaf, _label, _items, _tip in (
                ('gradientLimiter', self.tr('Gradient Limiter'),
                 (('none', self.tr('None (Gauss linear)')),
                  ('cellLimited', self.tr('cellLimited Gauss linear 1')),
                  ('cellMDLimited', self.tr('cellMDLimited Gauss linear 1'))),
                 self.tr('Limits the default gradient scheme (gradSchemes default).')),
                ('pressureFlux', self.tr('Pressure Flux div(phid,p)'),
                 (('auto', self.tr('Automatic (supersonic boundaries only)')),
                  ('limitedLinear', self.tr('Limited Linear (TVD)'))),
                 self.tr('Transonic pressure-flux scheme; read when PIMPLE transonic is on.')),
                ('fluxScheme', self.tr('Flux Scheme (shockFluid)'),
                 (('Kurganov', self.tr('Kurganov')), ('Tadmor', self.tr('Tadmor'))),
                 self.tr('Central-upwind flux of the density-based shockFluid solver.'))):
            _combo = QComboBox(self)
            _combo.setObjectName(_leaf)
            _combo.setToolTip(_tip)
            for _value, _text in _items:
                _combo.addItem(_text, _value)
            _optionalCombos.append(_combo)
            if isinstance(_dsLayout, QFormLayout):
                _dsLayout.addRow(_label, _combo)
            else:
                _dsLayout.addWidget(_combo)
        self._gradientLimiter, self._pressureFlux, self._fluxScheme = _optionalCombos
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
            # GSOL SOL-009: frozen-flow style switches (fluidSolutionControl.C:47-49).
            ('flow', self.tr("Solve Flow"),
             self.tr("Switch the flow (momentum/pressure) solution off to freeze it; "
                     "Default writes nothing and v13 solves it.")),
            ('thermophysics', self.tr("Solve Thermophysics"),
             self.tr("Switch the energy/species solution off to freeze it.")),
            ('models', self.tr("Solve Models"),
             self.tr("Switch the fvModels/sub-model corrections off.")),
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
        _sc_form.addRow(self.tr("Density Limits [kg/m³]"), _rho_row); _sc_form.setRowVisible(_rho_row, False)  # FA-RG-11: not v13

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
                ('outerCorrectorResidualControl',
                 self.tr("Outer-Corrector Residual Control"),
                 self.tr("End the outer corrector loop early once these fields "
                         "converge: '<field or regex> <tolerance> [<relTol>]', "
                         "entries separated by ';', e.g. (U|k|epsilon) 1e-4 0. "
                         "Empty writes nothing.")),
                ('filmResidualControl', self.tr("Film Residual Control"),
                 self.tr("End the run once these film fields converge: '<field or "
                         "regex> <tolerance>', entries separated by ';', e.g. U 1e-5; "
                         "alpha.* 1e-6 (an absolute residual, as OpenFOAM reads it). "
                         "Empty writes nothing.")),
                ('algorithmMinDeltaT', self.tr("Algorithm Min Time Step [s]"),
                 self.tr("Lower clip of the local time step (minDeltaT, local "
                         "time stepping only). Empty writes no key.")),
                ('alphaSpreadDiff', self.tr("Alpha Spread Diffusion"),
                 self.tr("Interface-spread diffusion coefficient of the local "
                         "time step (alphaSpreadDiff, v13 default 0.2). Empty "
                         "writes no key.")),
                ('pressureReferenceCell', self.tr("Reference Cell Index"),
                 self.tr("Cell whose pressure is held at the reference value "
                         "(pRefCell). Empty uses cell 0.")), ("maxParticleVolumeFraction", self.tr("Maximum Particle Volume Fraction"), self.tr("Largest volume fraction the particles may take in a cell (max of the carrier phase). The carrier fraction is kept at or above 1 minus this value. Empty writes 0.99."))):  # noqa: E501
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

        self._structuralCorrectors = QLineEdit(self)
        self._structuralCorrectors.setObjectName("structuralCorrectors")
        self._structuralCorrectors.setToolTip(self.tr(
            "Displacement correctors per time step (nCorrectors, default 1)."))
        _ss_form.addRow(self.tr("Correctors"), self._structuralCorrectors)

        self._ui.useMomentumPredictor.parentWidget().layout().addWidget(
            self._structuralSolidGroup)

        # Keep all five actions directly visible in a compact two-column grid.
        from PySide6.QtWidgets import QGridLayout
        parent_layout = self._ui.advanced.parentWidget().layout()
        parent_layout.removeWidget(self._ui.linearSolvers)
        parent_layout.removeWidget(self._ui.advanced)
        action_grid = QGridLayout(); parent_layout.addLayout(action_grid)
        action_grid.setContentsMargins(0, 0, 0, 0)
        action_grid.setHorizontalSpacing(6)
        action_grid.setVerticalSpacing(6)
        actions = (
            self._ui.linearSolvers,
            self._resetButton,
            self._schemeOverridesButton,
            self._relaxationOverridesButton,
            self._ui.advanced, *_regionNumericsActions(self),  # GG-208/209
        )
        for index, button in enumerate(actions):
            action_grid.addWidget(button, index // 2, index % 2)
        # 'action_grid' joined its layout above, while still empty (layout_items.py)
        self._actionGrid = action_grid

        self._configureResponsiveWidths()
        fitPanel(self, self._ui)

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
        multiphaseOn = ModelsDB.anyMultiphaseRegion()   # MRMP: the block shows for any multiphase region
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

        # Stress Analysis holds compactNormalStress / D / accelerationFactor; a
        # structural case also reads flow, models and (thermal stress) thermophysics
        # in Solution Controls, shown at the end of this file (AB1-D1).
        structuralOn = self._isStructuralSolidCase()
        # FF-0130. "Local Euler (LTS)" was offered on every solver and honoured
        # by three fvSchemes generators of six. solidDisplacement is the one
        # family for which the honest answer is that it should never have been
        # on the page: is_structural_solid() is case-wide, so withdrawing it
        # denies no other region anything. Done here rather than at
        # construction because the solver can change while the page lives.
        self._setLocalEulerOffered(not self._isStructuralSolidCase())
        self._structuralSolidGroup.setVisible(structuralOn)
        self._solutionControlsGroup.setVisible(pimpleControlsVisible
                                               and not structuralOn)
        # GAP-V01-3: the film residual control exists only where a film region is solved.
        self._solutionControlsGroup.layout().setRowVisible(
            self._numericControls['filmResidualControl'],
            ModelsDB.isFilmModelOn() or ModelsDB.isFilmRegion(''))

        self._ui.discretizationSchemeTime.setEnabled(timeIsTransient)
        self._ui.discretizationSchemePressure.setVisible(False); self._ui.label_4.setVisible(False)  # FA-RG-4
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
            # FA-RG3-8: multiphaseVoF reads no nAlphaCorr
            # (multiphaseVoFSolver.C:66-90).
            # DFX-A4: when the module is unknown the rows stay offered; multiphaseEuler
            # reads nCorrectors and multiphaseVoF only ignores it.
            _corrOffered = True
            from foamflow.openfoam.solver import SolverNotFound, findSolver
            try:
                _cmd = findSolver(_mrmp_solver_region(self))
                _corrOffered = getattr(_cmd, 'solver_module', None) not in (
                    'incompressibleMultiphaseVoF', 'compressibleMultiphaseVoF')
            except SolverNotFound:
                logger.debug('solver module not resolved yet; multiphase correctors stay offered',
                             exc_info=True)
            except Exception:
                logger.warning('solver module lookup failed; multiphase correctors stay offered',
                               exc_info=True)
            self._ui.multiphaseNumberOfCorrectors.setVisible(_corrOffered)
            _corrLabel = self._ui.formLayout_10.labelForField(
                self._ui.multiphaseNumberOfCorrectors)
            if _corrLabel is not None:
                _corrLabel.setVisible(_corrOffered)
            for _e in self._alphaIterations.values():
                _e.setEnabled(True)
        else:
            self._ui.multiphase.setVisible(False)
        # FA-A07-5: solidDisplacement reads nCorrectors, D, compactNormalStress
        # and accelerationFactor only (solidDisplacement.C:58-61); the fluid
        # algorithm rows give way to the Stress Analysis group.
        for _w in (self._ui.pressureVelocity, self._ui.useMomentumPredictor,
                   self._ui.improveStability, self._ui.widget_3):
            _w.setVisible(not structuralOn)
        if structuralOn:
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
        # FA-RG2-11: v13 reads a relative criterion only in the transient
        # PIMPLE outerCorrectorResidualControl; steady residualControl takes
        # one value per field, so the Relative column is not shown there.
        self._ui.label_24.setVisible(timeIsTransient)
        for _rel, _rowOn in ((self._ui.relativePressure, True), (self._ui.relativeMomentum, True),
                             (self._ui.relativeDensity, compressibleOn), (self._ui.relativeEnergy, energyOn),
                             (self._ui.relativeTurbulence, turbulenceOn),
                             (self._ui.relativeVolumeFraction, multiphaseOn),
                             (self._ui.relativeScalar, scalarOn), (self._ui.relativeSpecies, speciesOn)):
            _rel.setVisible(_rowOn and timeIsTransient)
        try:
            _fvdom = ModelsDB.getRadiationModel(db) == RadiationModel.FVDOM
        except Exception:
            _fvdom = False
        self._radiationResidualLabel.setVisible(_fvdom)
        self._radiationResidual.setVisible(_fvdom)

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

        self._ui.useMomentumPredictor.setChecked(db.getValue(self._xpath + '/useMomentumPredictor') == 'true' if db.exists(self._xpath + '/useMomentumPredictor') else _momentumPredictorDefault(db))  # FF-1117b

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
                    self._mpXPath() + f'/{_leaf}') or '')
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
                ('correctorTolerance', self._structuralCorrectorTolerance, '0'),
                ('accelerationFactor', self._structuralAccelerationFactor, '1'),
                ('correctors', self._structuralCorrectors, '1')):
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
        self._ui.discretizationSchemeMomentum.setCurrentData(self._shockMomentum(  # T9 R1
            UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/momentum'))))
        self._ui.discretizationSchemeEnergy.setCurrentData(
            UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/energy')))
        self._ui.discretizationSchemeTurbulence.setCurrentData(
            UpwindDiscretizationScheme(
                db.getValue(self._xpath + '/discretizationSchemes/turbulentKineticEnergy')))
        self._ui.discretizationSchemeVolumeFraction.setCurrentData(
            UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/volumeFraction')))
        self._ui.discretizationSchemeScalar.setCurrentData(
            UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/scalar')))
        _species = UpwindDiscretizationScheme(db.getValue(self._xpath + '/discretizationSchemes/species'))
        if _species == UpwindDiscretizationScheme.SECOND_ORDER_UPWIND:  # FA-RP4-6
            _species = UpwindDiscretizationScheme.LIMITED_LINEAR
        self._ui.discretizationSchemeSpecies.setCurrentData(_species)
        try:
            self._limitedLinearCoefficient.setText(
                db.getValue(self._xpath + '/discretizationSchemes/limitedLinearCoefficient'))
        except Exception:
            self._limitedLinearCoefficient.setText('1')  # optional element absent in older configs
        # GG-132 / GG-032 / GG-070: absent in older configs (and by default).
        self._optionalSchemesStored = set()
        for _combo, _xp in (
                (self._gradientLimiter, self._xpath + '/discretizationSchemes/gradientLimiter'),
                (self._pressureFlux, self._xpath + '/discretizationSchemes/pressureFlux'),
                (self._fluxScheme, self._xpath + '/discretizationSchemes/fluxScheme')):
            try:
                _value = db.getValue(_xp)
                self._optionalSchemesStored.add(_xp)
            except LookupError:
                _value = None
            _combo.setCurrentIndex(max(0, _combo.findData(_value)))
        _dsForm = self._ui.discretizationSchemes.layout()
        if hasattr(_dsForm, 'setRowVisible'):  # GG-070: shockFluid only
            from foamflow.openfoam.solver import is_density_based
            try:
                _shock = bool(is_density_based())
            except Exception:
                _shock = False
            _dsForm.setRowVisible(self._fluxScheme, _shock)
            # FA-A07-4: the writer reads pressureFlux only for a compressible case
            _dsForm.setRowVisible(self._pressureFlux, GeneralDB.isCompressible())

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
            _mpValue(db, self._mpXPath() + '/maxIterationsPerTimeStep', '1'))
        try:  # GG-103: a stored Function1 count shows in place of the integer
            _fn = (db.getValue(self._mpXPath() + '/subCyclesFunction') or '').strip()
        except LookupError:
            _fn = ''
        if _fn:
            self._ui.multiphaseMaxIterationsPerTimeStep.setText(_fn)
        self._ui.multiphaseNumberOfCorrectors.setText(
            _mpValue(db, self._mpXPath() + '/numberOfCorrectors', '1'))
        if _mpValue(db, self._mpXPath() + '/useSemiImplicitMules', 'true') == 'true':
            self._ui.mulesSemiImplicit.setChecked(True)
        else:
            self._ui.mullesExplicit.setChecked(True)
        self._ui.phaseInterfaceCompressionFactor.setText(
            _mpValue(db, self._mpXPath() + '/phaseInterfaceCompressionFactor', '1'))
        self._ui.numberOfMulesIterations.setText(
            _mpValue(db, self._mpXPath() + '/numberOfMulesIterations', '3')); self._phasePressure.load(db); self._mules.load(db); self._extras.load(db); self._writeSwitches.load(db)
        self._applyAlphaKeyVisibility()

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
        try:
            self._radiationResidual.setText(
                db.getValue(self._xpath + '/convergenceCriteria/radiationIntensity') or '')
        except LookupError:
            self._radiationResidual.setText('')

        discretizationSchemeLayout = self._ui.discretizationSchemes.layout()
        underRelaxationFactorLayout = self._ui.underRelaxationFactors.layout()
        convergenceCriteriaLayout = self._ui.convergenceCriteria.layout()

        while discretizationSchemeLayout.rowCount() > self._discretizationSchemesCount:
            discretizationSchemeLayout.removeRow(self._discretizationSchemesCount)
        from foamflow.view.widgets.layout_items import widgetAt as _widgetAt  # no itemAt() wrappers
        while underRelaxationFactorLayout.count() > self._underRelaxationFactorsCount:
            widget = _widgetAt(underRelaxationFactorLayout, self._underRelaxationFactorsCount)
            underRelaxationFactorLayout.removeWidget(widget)
            widget.deleteLater()

        while convergenceCriteriaLayout.count() > self._convergenceCriteriaCount:
            widget = _widgetAt(convergenceCriteriaLayout, self._convergenceCriteriaCount)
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

    @qasync.asyncSlot()
    async def save(self):
        # S4-1 / VF1: the page saves through the registered operation
        # numerics.page.save_shown (foamflow/commands/numerics/window_vf1.py),
        # run by the command session: its events, its refusal while the solver
        # runs and its transaction apply to this save. The operation runs the
        # numerics.page rules (conditions_rules.save_plan / queue): the same
        # checks, message texts and store changes as before. The page sends its
        # whole state: the controls as a flat dict keyed by their object names
        # (_ruleValues) and what it remembers from its load (_ruleContext); both
        # are defined at the module tail.
        #
        # The order of the save is unchanged:
        #   the film residual check (also run by the wrapper at the tail),
        #   coupling, solution controls, reference pressure, numeric controls,
        #   stress analysis, schemes, relaxation, loop counts, sub-cycles
        #   (a refused Function1 stops the save), the multiphase leaves, phase
        #   pressure, the MULES Limiter, checkMeshCourantNo and the G residual,
        #   useInTransient, the Automatic markers, the fvSolution Blocks
        #   switches, the convergence criteria, the radiation residual, then
        #   the ddt(alpha) / sub-cycle checks (FF-0103 / A3-09).
        # A message that is not fatal is shown and the save goes on; a fatal
        # one is shown last and nothing is written. Without a project open
        # there is no store to save to: nothing is written.
        from foamflow.commands import CommandError, ValidationFailed
        from foamflow.commands.numerics import window_vf1 as _route
        if not _route.routed():
            return False
        params = {'values': self._ruleValues(), 'context': _route.page_context(self._ruleContext()), **_mrmp_region_param(self)}
        # 1.1.2: the boxes are non-blocking (AsyncMessageBox). A blocking QMessageBox inside this
        # async save stalled every other task (the WSL keepalive, a Local API call) and crashed it
        # with "Cannot enter into task".
        from widgets.async_message_box import AsyncMessageBox
        try:
            result = _route.call('numerics.page.save_shown', params)
        except ValidationFailed as e:
            for _message in e.details.get('messages', ()):
                await AsyncMessageBox().warning(self, self.tr(_message['title']), _message['text'])
            if e.details.get('store_refused'):
                await AsyncMessageBox().critical(self, self.tr('Input Error'), e.message)
            elif not e.details.get('messages'):
                await AsyncMessageBox().critical(self, self.tr('Input Error'), _route.writer_text(e))
            return False
        except CommandError as e:
            await AsyncMessageBox().critical(self, self.tr('Input Error'), e.message)
            return False
        for _message in result['messages']:
            await AsyncMessageBox().warning(self, self.tr(_message['title']), _message['text'])
        return True
        #
        #
        #
        #
        #
        #
        #
        # FF-0492 (removal approved 2026-11-18): the former save body that sat here as an unrun string is
        # removed; numerics.page.save_shown (conditions_rules.save_plan) writes every item it wrote. The comment
        # lines below keep later line numbers in place.
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #
        #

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

        # FA-A13-5 / S4-1: the values are numerics.page.defaults
        # (conditions_rules.reset): the new-project template
        # (resources/configurations/foamflow.cfg.xml), the MULES Limiter and
        # extras cleared, the fvSolution Blocks switches on, every Automatic
        # tick back on. Nothing is saved until the page is.
        from foamflow.commands.numerics import conditions_rules as _rules
        values, context = self._ruleValues(), self._ruleContext()
        if not _rules.reset(values, context):
            # S4c defect D1 (recorded): a default the page does not offer stops the reset there.
            logger.warning('Reset to Defaults stopped at a choice whose default is not offered')
        self._applyRuleValues(values, context)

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

    def _applyAlphaKeyVisibility(self):
        """FA-RC-10: show each alpha key only where v13 reads it.

        nAlphaSpreadIter / nAlphaSweepIter: twoPhaseVoFSolver/setInterfaceRDeltaT.C:55,75, reached
        only with local time stepping. vDotResidualAlpha: compressibleVoF.C:52 and phaseSystem.C:437.
        """
        try:
            family = _mrmp_family(self)   # MRMP: the selected region's family
        except Exception:
            family = ''
        lts = _o1_lts_on(self._ui.discretizationSchemeTime)  # O1: a steady LTS case too
        spread = family in ('incompressibleVoF', 'compressibleVoF') and lts
        for _e in self._alphaIterations.values():
            _e.setVisible(spread)
        vdot = self._mules.edits.get('vDotResidualAlpha')
        if vdot is not None:
            show = family in ('compressibleVoF', 'multiphaseEuler')
            vdot.setVisible(show)
            lbl = self._mules.group.layout().labelForField(vdot)
            if lbl is not None:
                lbl.setVisible(show)

    def _setLocalEulerOffered(self, offered):
        """Add or remove the LTS item, idempotently in both directions.

        Removing an item does NOT unset the leaf, which is why
        CaseGenerator._validate refuses a stored `localEuler` on a structural
        case as well: the value is global and durable, and can have been
        authored before the solver was switched.
        """
        combo = self._ui.discretizationSchemeTime
        index = combo.findData(ImplicitDiscretizationScheme.LOCAL_EULER)
        if offered and index < 0:
            combo.addItem(self.tr('Local Euler (LTS)'),
                          ImplicitDiscretizationScheme.LOCAL_EULER)
        elif not offered and index >= 0:
            combo.removeItem(index)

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
            from foamflow.view.widgets.layout_items import layoutEntries  # no itemAt() wrappers
            for w, lay in layoutEntries(gb.layout()):
                # (widget, None) for a widget row, (None, layout) for a sub-layout
                if w:
                    _apply(w)
                elif lay:
                    for sub in layoutEntries(lay):
                        # sub = (widget | None, layout | None)
                        if sub[0]:
                            _apply(sub[0])
        groupbox.toggled.connect(_toggle)
        # Apply initial state
        if collapsed:
            _toggle(False)

    def _speciesDiscretizationSchemes(self):
        """The species combo's items: the transport set plus limitedLinear.

        FF-0057: seven v13 multicomponentFluid flames write
        `div(phi,Yi_h) Gauss limitedLinear 1`, and the writer routes this value
        to that key with the page's Limited Linear Coefficient. The schema's
        species leaf must enumerate `limitedLinear` for the save to hold it.
        """
        # FA-RP4-6: linearUpwind has no multivariate form for div(phi,Yi_h)
        # (multivariateSchemes/ holds no linearUpwind), so Second Order Upwind
        # is not offered; a stored value opens and writes as Limited Linear.
        return {
            UpwindDiscretizationScheme.FIRST_ORDER_UPWIND: self.tr('First Order Upwind'),
            UpwindDiscretizationScheme.VAN_LEER: self.tr('van Leer'),
            UpwindDiscretizationScheme.LIMITED_LINEAR:
                self.tr('Limited Linear (TVD)'),
            # GG-653..656: smallPoolFire's bounded multivariateSelection
            # (XSD value and writer on r2fix2-M).
            UpwindDiscretizationScheme.LIMITED_LINEAR_01:
                self.tr('Limited Linear 0-1 (bounded)'),
        }


IMPLICIT_PHASE_PRESSURE_LEAF = 'implicitPhasePressure'


class _PhasePressureControl:
    """multiphaseEuler's `implicitPhasePressure` switch, grouped with the
    other phase-fraction (alpha) controls inside the Multiphase group.

    v13 multiphaseEuler reads it from the phase's solver dictionary
    (phaseSystem::implicitPhasePressure, default off) and then solves the
    phase-pressure contribution implicitly as a symmetric ddt + laplacian
    (fluidisedBed, fluidisedBedLaminar, LBend and pipeBend set it). It is
    offered only for multiphaseEuler, the only solver that reads it, and is
    optional in the schema: absent means off and writes no key. The control
    sits in its own group box so the Multiphase group's collapse toggle,
    which re-enables its direct children, leaves the checkbox's own enabled
    state alone. Defined at the end of the module so no cited line above moves.
    """

    def __init__(self, page):
        from PySide6.QtWidgets import QCheckBox, QGroupBox, QVBoxLayout
        self._page = page
        self.group = QGroupBox(page.tr('Phase Pressure (multiphaseEuler)'), page)
        self.group.setObjectName('phasePressureGroup')
        layout = QVBoxLayout(self.group)
        self.checkBox = WrapCheckBox(page.tr('Implicit Phase Pressure'), self.group)
        self.checkBox.setObjectName(IMPLICIT_PHASE_PRESSURE_LEAF)
        self._tip = page.tr(
            'Solve the particle-pressure contribution to the phase-fraction '
            'equation implicitly (implicitPhasePressure in the "alpha.*" '
            'solver dictionary). Recommended for dense granular beds. Its '
            'system is symmetric: with Semi-Implicit MULES on, the writer adds '
            'a phasePressure sub-dictionary with a symmetric-valid solver.')
        self.checkBox.setToolTip(self._tip)
        layout.addWidget(self.checkBox)
        page._ui.multiphase.layout().addWidget(self.group)

    @staticmethod
    def _offered():
        try:
            from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
            return bool(is_multiphase_euler(rname=_mrmp_region()))
        except Exception:
            return False

    def _xpath(self):
        return self._page._mpXPath() + '/' + IMPLICIT_PHASE_PRESSURE_LEAF

    def load(self, db):
        try:
            value = db.getValue(self._xpath())
        except Exception:
            value = 'false'
        self.checkBox.setChecked(str(value).strip().lower() == 'true')
        offered = self._offered()
        self.checkBox.setEnabled(offered)
        self.checkBox.setToolTip(self._tip if offered else self._page.tr(
            'Only multiphaseEuler reads implicitPhasePressure; the active '
            'solver does not.'))

    def reset(self):
        self.checkBox.setChecked(False)


# R2-fix A (LWB-041 / LWB-052 / LWB-063 / LWB-098 / WB-002 / GG-034 / GG-321).
# The Convergence Criteria fields refused blank ("must be a float") and the
# group's tick box only collapsed it, so residualControl could never be
# removed. A blank field, or every field while the group is unticked, is now
# stored as 0, which the fvSolution writer reads as "no criterion" (a 0
# tolerance can never be met) and does not write. A project whose stored
# criteria are all 0 reopens with the group unticked.
_CONVERGENCE_VARIABLES = ('pressure', 'density', 'momentum', 'energy', 'turbulence',
                          'volumeFraction', 'scalar', 'species')


def _all_criteria_zero(ui) -> bool:
    """Read the widgets _load just filled (no second CoreDB handle, G-API-3)."""
    for variable in _CONVERGENCE_VARIABLES:
        widget = getattr(ui, 'absolute' + variable[0].upper() + variable[1:], None)
        if widget is None:
            continue
        try:
            if float(str(widget.text()).strip() or 0) != 0.0:
                return False
        except ValueError:
            return False
    return True


_load_before_convergence_off = NumericalConditionsPage._load


def _load_convergence_off(self):
    result = _load_before_convergence_off(self)
    try:
        if _all_criteria_zero(self._ui):
            self._ui.convergenceCriteria.setChecked(False)
    except Exception:
        logger.debug('convergence criteria tick state not restored', exc_info=True)
    return result


NumericalConditionsPage._load = _load_convergence_off

def _regionNumericsActions(page):
    """GG-208/GG-209/GG-249: the "Per-Region Numerics..." button, shown while the
    case has more than one region or is a standalone film case
    (region_numerics_dialog.py)."""
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QPushButton
    from .region_numerics_dialog import RegionNumericsDialog

    button = QPushButton(page.tr('Per-Region Numerics...'), page)
    button.setObjectName('regionNumericsButton')
    button.setToolTip(page.tr(
        'Override the time scheme and energy relaxation of individual regions '
        '(e.g. a steady solid beside a transient gas).'))

    def _open():
        page._dialog = RegionNumericsDialog(page)
        showModelessEditor(page, page._dialog, 'numerics.regionNumerics')

    def _refresh():
        try:
            multi = RegionDB.isMultiRegion() or ModelsDB.isFilmRegion('')  # + standalone film (GG-249)
        except Exception:
            multi = False
        button.setVisible(multi)

    class _OnShow(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Show:
                _refresh()
            return False

    button.clicked.connect(_open)
    page._regionNumericsButton = button
    page._regionNumericsFilter = _OnShow(button)
    page.installEventFilter(page._regionNumericsFilter)
    _refresh()
    return (button,)


class _MulesLimiterControl:
    """R2-fix3 S (GG-445 / GG-669 / GG-697 / GG-509): the MULES limiter's own
    controls, saved after the phase-pressure and sub-cycle leaves.

    Three optional leaves under multiphase/: mulesTolerance and
    mulesExtremaCoeff (blank = the v13 default, nothing written) and
    mulesGlobalBounds (a switch). The fvSolution writer turns any stored one
    into a `MULES` sub-dictionary (MULES.C:43-73). Defined at the end of the
    module so no cited line above moves.
    """
    LEAVES = (('mulesTolerance', 'MULES Tolerance'),
              ('mulesExtremaCoeff', 'MULES Extrema Coefficient'))
    # GSOL SOL-008 / SOL-006 / SOL-007: declared after mulesGlobalBounds in the
    # schema, so they are saved after it (_put appends).
    EXTRA_LEAVES = (('mulesSmoothingCoeff', 'MULES Smoothing Coefficient'),
                    ('mulesBoundaryExtremaCoeff', 'MULES Boundary Extrema Coefficient'),
                    ('vDotResidualAlpha', 'Residual Alpha For Phase Change'))

    def __init__(self, page):
        from PySide6.QtGui import QDoubleValidator
        from PySide6.QtWidgets import QCheckBox, QFormLayout, QGroupBox, QLineEdit
        self._page = page
        self.group = QGroupBox(page.tr('MULES Limiter'), page)
        self.group.setObjectName('mulesLimiterGroup')
        form = QFormLayout(self.group)
        self.edits = {}
        for leaf, label in self.LEAVES + self.EXTRA_LEAVES:
            edit = QLineEdit(self.group)
            edit.setObjectName(leaf)
            val = QDoubleValidator(0.0, 1e30, 12, edit)
            val.setNotation(QDoubleValidator.ScientificNotation)
            edit.setValidator(val)
            edit.setPlaceholderText(page.tr('v13 default'))
            form.addRow(page.tr(label), edit)
            self.edits[leaf] = edit
        self.globalBounds = WrapCheckBox(page.tr('MULES Global Bounds'), self.group)
        self.globalBounds.setObjectName('mulesGlobalBounds')
        form.addRow(self.globalBounds)
        self.alphaClip = WrapCheckBox(page.tr('Clip Phase Fractions To [0, 1]'), self.group)
        self.alphaClip.setObjectName('alphaClip')
        self.alphaClip.setChecked(True)
        self.alphaClip.setToolTip(page.tr('v13 clips by default; unticking writes clip no '
                                          '(multiphaseEuler).'))
        form.addRow(self.alphaClip)
        page._ui.multiphase.layout().addWidget(self.group)

    def _leafPath(self, leaf):
        return self._page._mpXPath() + '/' + leaf

    def load(self, db):
        for leaf, edit in self.edits.items():
            try:
                edit.setText((db.getValue(self._leafPath(leaf)) or '').strip())
            except Exception:
                edit.setText('')
        try:
            value = db.getValue(self._leafPath('mulesGlobalBounds'))
        except Exception:
            value = 'false'
        self.globalBounds.setChecked(str(value).strip().lower() == 'true')
        try:
            self.alphaClip.setChecked(
                str(db.getValue(self._leafPath('alphaClip'))).strip().lower() != 'false')
        except Exception:
            self.alphaClip.setChecked(True)
        # FA-A13-3: clip is read by multiphaseEuler only (phaseSystem.C:442).
        self.alphaClip.setVisible(_PhasePressureControl._offered())

    def _exists(self, leaf):
        try:
            coredb.CoreDB().getValue(self._leafPath(leaf))
            return True
        except Exception:
            return False

    def reset(self):
        for edit in self.edits.values():
            edit.setText('')
        self.globalBounds.setChecked(False)
        self.alphaClip.setChecked(True)


class _SolutionExtras:
    """R2-fix4 S (GG-214, GG-325): PIMPLE checkMeshCourantNo and the P1 "G"
    residual criterion. Both are optional leaves; absent or blank writes nothing.
    Defined at the end of the module so no cited line above moves.
    """

    def __init__(self, page):
        from PySide6.QtGui import QDoubleValidator
        from PySide6.QtWidgets import QCheckBox, QLabel, QLineEdit
        self._page = page
        ui = page._ui
        self.checkMeshCourant = WrapCheckBox(page.tr('Check Mesh Courant Number'), page)
        self.checkMeshCourant.setObjectName('checkMeshCourantNo')
        self.checkMeshCourant.setToolTip(page.tr(
            'Print the mesh Courant number of a moving mesh each time step '
            '(PIMPLE checkMeshCourantNo; off by default).'))
        self._attached = False
        self.gLabel = QLabel(page.tr('Incident radiation (G)'), ui.convergenceCriteria)
        self.gResidual = QLineEdit(ui.convergenceCriteria)
        self.gResidual.setObjectName('incidentRadiationResidual')
        val = QDoubleValidator(0.0, 1.0, 12, self.gResidual)
        val.setNotation(QDoubleValidator.Notation.ScientificNotation)
        self.gResidual.setValidator(val)
        self.gResidual.setToolTip(page.tr(
            'Absolute residual for the P1 incident radiation G (residualControl G). '
            'Empty writes no entry.'))
        grid = ui.convergenceCriteria.layout()
        row = grid.rowCount()
        grid.addWidget(self.gLabel, row, 0, 1, 1)
        grid.addWidget(self.gResidual, row, 1, 1, 1)
        self._showG(False)

    def _showG(self, shown):
        self.gLabel.setVisible(shown)
        self.gResidual.setVisible(shown)

    def _attach(self):
        # the Solution Controls group is built later in __init__ than this control
        if not self._attached and hasattr(self._page, '_solutionControlsGroup'):
            self._page._solutionControlsGroup.layout().addRow(self.checkMeshCourant)
            self._attached = True

    def load(self, db):
        self._attach()
        base = self._page._xpath
        try:
            on = str(db.getValue(base + '/checkMeshCourantNo')).strip().lower() == 'true'
        except Exception:
            on = False
        self.checkMeshCourant.setChecked(on)
        try:
            self.gResidual.setText((db.getValue(base + '/convergenceCriteria/G') or '').strip())
        except Exception:
            self.gResidual.setText('')
        try:
            from foamflow.coredb.models_db import ModelsDB, RadiationModel
            self._showG(ModelsDB.getRadiationModel(db) == RadiationModel.P1)
        except Exception:
            self._showG(False)

    def reset(self):
        self.checkMeshCourant.setChecked(False)
        self.gResidual.setText('')


class _WriteSwitchesControl:
    """R2-fix5 SW (GG-195, GG-323, LWB-064): tick boxes that decide whether
    fvSolution carries relaxationFactors, fieldBounds and potentialFlow.

    The Under-Relaxation group's own box is only a collapse toggle, so the
    "write this block" state is a separate stored leaf
    (numericalConditions/writeSwitches, default on). The fvConstraints
    `autoLimits` leaf in the same block belongs to the Advanced dialog and is
    carried through unchanged here.
    """

    _LEAVES = ('relaxationFactors', 'potentialFlow')  # FA-RG-7: no v13 source reads fieldBounds

    def __init__(self, page):
        from PySide6.QtWidgets import QCheckBox, QGroupBox, QVBoxLayout
        self._page = page
        self.group = QGroupBox(page.tr('fvSolution Blocks'), page)
        self.group.setObjectName('writeSwitchesGroup')
        layout = QVBoxLayout(self.group)
        tips = {
            'relaxationFactors': page.tr(
                'Write the relaxationFactors block. Untick for a case that runs '
                'unrelaxed (the block is omitted, as in the hotRoom tutorials).'),
            'fieldBounds': page.tr('Write the fieldBounds block (the bounding limits for p, T, U ...).'),
            'potentialFlow': page.tr(
                'Write the Phi solver and potentialFlow entries read by potentialFoam initialization.'),
        }
        labels = {
            'relaxationFactors': page.tr('Write relaxationFactors'),
            'fieldBounds': page.tr('Write fieldBounds'),
            'potentialFlow': page.tr('Write potentialFlow (Phi)'),
        }
        self.boxes = {}
        for leaf in self._LEAVES:
            box = WrapCheckBox(labels[leaf], self.group)
            box.setObjectName('writeSwitch_' + leaf)
            box.setToolTip(tips[leaf])
            box.setChecked(True)
            layout.addWidget(box)
            self.boxes[leaf] = box
        page._ui.useMomentumPredictor.parentWidget().layout().addWidget(self.group)

    def load(self, db):
        from foamflow.coredb.write_switches import isOn
        for leaf, box in self.boxes.items():
            box.setChecked(isOn(db, leaf))
        # FA-A81-4: Hybrid initialisation needs the Phi and potentialFlow
        # entries, so the switch is ticked and locked while it is selected.
        from foamflow.openfoam.boundary_conditions.Phi import potentialFlowEnabled
        hybrid = any(potentialFlowEnabled(r) for r in (db.getRegions() or ['']))
        box = self.boxes['potentialFlow']
        box.setEnabled(not hybrid)
        if hybrid:
            box.setChecked(True)

    def reset(self):
        for box in self.boxes.values():
            box.setChecked(True)


# FA-RG-9: Solution Controls rows shown only for the module that reads them.
#   faceMomentum / dragCorrection / VmDdtCorrection: multiphaseEuler.C:55-59,
#     momentumTransferSystem.C:1057.
#   energyCorrectors: multiphaseEuler.C:61-62, pimpleMultiRegionControl.C:43.
#   algorithmMax/MinDeltaT: PIMPLE maxDeltaT/minDeltaT, read by setRDeltaT.C (LTS).
#   alphaSpreadMin/Max, alphaSpreadDiff: setInterfaceRDeltaT.C (VoF + LTS).
def _rg9_is_vof():
    try:
        return 'vof' in (foamflow.openfoam.solver.findSolver().physics_family or '').lower()
    except Exception:
        return False


def _rg9_gate_solution_controls(page):
    try:
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        euler = bool(is_multiphase_euler(rname=page._mpRegion()))
    except Exception:
        euler = False
    try:
        multi = bool(RegionDB.isMultiRegion())
    except Exception:
        multi = False
    lts = _o1_lts_on(page._ui.discretizationSchemeTime)  # O1: a steady LTS case too
    vofLts = lts and _rg9_is_vof()
    form = page._solutionControlsGroup.layout()
    for name in ('faceMomentum', 'dragCorrection', 'VmDdtCorrection'):
        form.setRowVisible(page._solutionControlCombos[name], euler)
    form.setRowVisible(page._numericControls['energyCorrectors'], euler or multi)
    for leaf in ('algorithmMaxDeltaT', 'algorithmMinDeltaT'):
        form.setRowVisible(page._numericControls[leaf], lts)
    form.setRowVisible(page._numericControls['alphaSpreadMin'].parentWidget(), vofLts)
    form.setRowVisible(page._numericControls['alphaSpreadDiff'], vofLts)


_load_before_rg9 = NumericalConditionsPage._load


def _load_rg9(self):
    result = _load_before_rg9(self)
    try:
        _rg9_gate_solution_controls(self)
        if not getattr(self, '_rg9Connected', False):
            self._ui.discretizationSchemeTime.currentIndexChanged.connect(
                lambda _i, _p=self: _rg9_gate_solution_controls(_p))
            self._rg9Connected = True
    except Exception:
        logger.debug('FA-RG-9 solution control gating skipped', exc_info=True)
    return result


_load_rg9.__wrapped__ = _load_before_rg9
NumericalConditionsPage._load = _load_rg9


def _templateNumericsElement(rel):
    """FA-A13-5: an element of the template's numericalConditions block."""
    from foamflow.coredb.migrate import _defaultConfig
    element = _defaultConfig().find(
        'f:numericalConditions/' + '/'.join('f:' + p for p in rel.split('/')),
        {'f': 'https://foamflow.org'})
    if element is None:
        raise LookupError('numericalConditions/' + rel)
    return element


def _templateNumerics(rel):
    """FA-A13-5: a numericalConditions default as the new-project template has it."""
    return (_templateNumericsElement(rel).text or '').strip()


# RV-GEN-3 (GAP-V01-3): the film residualControl raw text is refused at entry
# when it does not parse (singleRegionConvergenceControl.C:41-60: one value per
# field). The save stops with a message; nothing is stored.
_save_before_film_residual_check = NumericalConditionsPage.save


@qasync.asyncSlot()
async def _save_film_residual_checked(self):
    from foamflow.openfoam.system.writers.fv_solution_writers import film_residual_control_error
    error = film_residual_control_error(self._numericControls['filmResidualControl'].text())
    if error:
        QMessageBox.warning(self, self.tr('Film Residual Control'), error)
        return False
    return await _save_before_film_residual_check.__wrapped__(self)


NumericalConditionsPage.save = _save_film_residual_checked


# NUM-D3 (user decision 15 Nov 2026): a transient case writes its convergence
# criteria only when this box is ticked (numericalConditions/convergenceCriteria/
# useInTransient, optional; absent = off). PIMPLE.residualControl ends the run
# when met (pimpleSingleRegionControl.C:106-124, convergenceControl.C:109-129);
# outerCorrectorResidualControl ends only the outer loop (pimpleLoop.C:66-112).
# A steady case writes the criteria as before, so the box is hidden there.
# Built inside _SolutionExtras.__init__ so the row is counted before the
# convergence-group trim in _load; wired at the module tail so no cited line moves.
class _TransientCriteriaControl:
    LEAF = 'useInTransient'

    def __init__(self, page):
        self._page = page
        group = page._ui.convergenceCriteria
        self.box = WrapCheckBox(page.tr('Use Criteria in Transient Run'), group)
        self.box.setObjectName('convergenceCriteriaUseInTransient')
        self.box.setToolTip(page.tr(
            'Write these criteria into a transient case. OpenFOAM then ends the run '
            'once every residual is below its absolute criterion (PIMPLE residualControl) '
            'and ends each time step\'s outer-corrector loop early on the absolute/relative '
            'pair (outerCorrectorResidualControl). Off: the run reaches its end time.'))
        self.box.setChecked(False)
        grid = group.layout()
        grid.addWidget(self.box, grid.rowCount(), 0, 1, 3)
        self._connected = False

    def _transient(self):
        try:
            return GeneralDB.isTimeTransient()
        except Exception:
            return False

    def _applyVisibility(self, *_):
        self.box.setVisible(self._transient() and self._page._ui.convergenceCriteria.isChecked())

    def load(self, db):
        if not self._connected:
            # the collapse toggle shows every child; keep this row hidden for steady
            self._page._ui.convergenceCriteria.toggled.connect(self._applyVisibility)
            self._connected = True
        try:
            xpath = NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/' + self.LEAF
            on = bool(db.exists(xpath)) and str(db.getValue(xpath)).strip().lower() == 'true'
        except Exception:
            on = False
        self.box.setChecked(on)
        self._applyVisibility()

    def reset(self):
        self.box.setChecked(False)


_extras_init_before_transient = _SolutionExtras.__init__
_extras_load_before_transient = _SolutionExtras.load
_extras_reset_before_transient = _SolutionExtras.reset


def _extras_init_transient(self, page):
    _extras_init_before_transient(self, page)
    page._transientCriteria = _TransientCriteriaControl(page)


def _extras_load_transient(self, db):
    result = _extras_load_before_transient(self, db)
    control = getattr(self._page, '_transientCriteria', None)
    if control is not None:
        control.load(db)
    return result


def _extras_reset_transient(self):
    result = _extras_reset_before_transient(self)
    control = getattr(self._page, '_transientCriteria', None)
    if control is not None:
        control.reset()
    return result


_SolutionExtras.__init__ = _extras_init_transient
_SolutionExtras.load = _extras_load_transient
_SolutionExtras.reset = _extras_reset_transient


# NUM-D4b (user decision 15 Nov 2026, "Yes, add marker"): a value the user set
# always wins, even when it equals the shipped default. In a multiphaseEuler case
# without a stationary phase the strict phase-fraction set (NUM-D4) fills the
# values the user never set; each such value gets an "Automatic" tick on the row
# below it. Ticked: the field shows what will be written (the strict value), the
# shipped default is stored and the marker multiphase/<leaf>UserSet reads false
# (or stays absent). Typing a value, or unticking, makes it the user's own
# (marker true): written as is, even 1 / 1 / 3. Outside the strict set the ticks
# are hidden and an edited value is still marked as the user's, so it survives a
# later switch to the strict set. Built inside _SolutionExtras.__init__ (after the
# MULES Limiter group exists); wired at the module tail so no cited line moves.
class _AlphaAutomaticControl:
    COUNTS = (('maxIterationsPerTimeStep', 'multiphaseMaxIterationsPerTimeStep', 'formLayout_10'),
              ('numberOfCorrectors', 'multiphaseNumberOfCorrectors', 'formLayout_10'),
              ('numberOfMulesIterations', 'numberOfMulesIterations', 'formLayout_11'))
    GLOBAL_BOUNDS = 'mulesGlobalBounds'
    # the MULES leaves that make the writer emit its own MULES dictionary, in which
    # case the strict nIter / globalBounds are not added (_getMULESSettings)
    MULES_LEAVES = ('mulesTolerance', 'mulesExtremaCoeff', 'mulesSmoothingCoeff',
                    'mulesBoundaryExtremaCoeff')
    _FALLBACK_SHIPPED = {'maxIterationsPerTimeStep': '1', 'numberOfCorrectors': '1',
                         'numberOfMulesIterations': '3', 'mulesGlobalBounds': 'false'}

    def __init__(self, page):
        from foamflow.openfoam.system.fv_solution import STRICT_ALPHA_DEFAULTS
        self._page = page
        self.offered = False
        self.edits = {}
        self.boxes = {}
        self._labels = {}
        self._edited = set()
        tip = page.tr('Automatic: FoamFlow writes the multiphaseEuler default shown here '
                      '({value}). Type a value or untick to keep your own value, even '
                      'when it equals the shipped default.')
        for leaf, name, layoutName in self.COUNTS:
            edit = getattr(page._ui, name)
            self.edits[leaf] = edit
            box = self._addRow(getattr(page._ui, layoutName), edit, leaf)
            box.setToolTip(tip.format(value=STRICT_ALPHA_DEFAULTS[leaf]))
            edit.textEdited.connect(lambda _text, l=leaf: self._userEdited(l))
            box.clicked.connect(lambda _on: self._refresh())
        gb = page._mules.globalBounds
        box = self._addRow(page._mules.group.layout(), gb, self.GLOBAL_BOUNDS)
        box.setToolTip(page.tr('Automatic: FoamFlow writes the multiphaseEuler default '
                               '(globalBounds yes). Click the switch or untick to keep '
                               'your own choice.'))
        gb.clicked.connect(lambda _on: self._userEdited(self.GLOBAL_BOUNDS))
        box.clicked.connect(lambda _on: self._refresh())
        for leaf in self.MULES_LEAVES:
            page._mules.edits[leaf].textChanged.connect(lambda _t: self._refresh())

    def _addRow(self, form, field, leaf):
        box = WrapCheckBox(self._page.tr('Automatic'), field.parentWidget())
        box.setObjectName(leaf + 'Automatic')
        row, _role = form.getWidgetPosition(field)
        form.insertRow(row + 1, '', box)
        self.boxes[leaf] = box
        self._labels[leaf] = form.labelForField(box)
        box.setVisible(False)
        if self._labels[leaf] is not None:
            self._labels[leaf].setVisible(False)
        return box

    @classmethod
    def shipped(cls, leaf):
        try:
            return _templateNumerics('multiphase/' + leaf) or cls._FALLBACK_SHIPPED[leaf]
        except Exception:
            return cls._FALLBACK_SHIPPED[leaf]

    @staticmethod
    def _xpath(leaf):
        return _mrmp_mpn() + '/' + leaf

    def _userEdited(self, leaf):
        self._edited.add(leaf)
        self.boxes[leaf].setChecked(False)
        self._refresh()

    def _auto(self, leaf):
        return self.offered and self.boxes[leaf].isChecked()

    def _writerBuildsMules(self, withGlobalBounds=True):
        if any(self._page._mules.edits[l].text().strip() for l in self.MULES_LEAVES):
            return True
        return (withGlobalBounds and not self._auto(self.GLOBAL_BOUNDS)
                and self._page._mules.globalBounds.isChecked())

    def _refresh(self):
        """Show, for every automatic value, what the writer will write."""
        if not self.offered:
            return
        from foamflow.openfoam.system.fv_solution import STRICT_ALPHA_DEFAULTS
        for leaf, edit in self.edits.items():
            if not self._auto(leaf):
                continue
            value = STRICT_ALPHA_DEFAULTS[leaf]
            if leaf == 'numberOfMulesIterations' and self._writerBuildsMules():
                value = self.shipped(leaf)     # the stored count goes into that MULES dict
            edit.setText(value)
        if self._auto(self.GLOBAL_BOUNDS):
            gb = self._page._mules.globalBounds
            gb.blockSignals(True)
            gb.setChecked(not self._writerBuildsMules(withGlobalBounds=False))
            gb.blockSignals(False)

    def _storedIsUsers(self, db, leaf):
        from foamflow.openfoam.system.fv_solution import alpha_value_user_set
        marked = alpha_value_user_set(db, leaf, _mrmp_region())
        if marked is not None:
            return marked
        try:
            value = str(db.getValue(self._xpath(leaf)) or '').strip() \
                if db.exists(self._xpath(leaf)) else ''
        except Exception:
            value = ''
        if leaf == 'maxIterationsPerTimeStep':
            try:   # GG-103: a stored Function1 count is the user's own
                if (db.getValue(self._xpath('subCyclesFunction')) or '').strip():
                    return True
            except LookupError:     # DFX-A4b: no Function1 stored
                pass
            except Exception:
                logger.warning('stored sub-cycle Function1 could not be read', exc_info=True)
        if leaf == self.GLOBAL_BOUNDS:
            return value.lower() == 'true'
        shipped = self.shipped(leaf)
        try:
            return float(value) != float(shipped)
        except (TypeError, ValueError):
            return bool(value) and value != shipped

    def load(self, db):
        from foamflow.openfoam.system.fv_solution import strict_alpha_applies
        self.offered = strict_alpha_applies(_mrmp_region())
        self._edited = set()
        for leaf, box in self.boxes.items():
            box.setChecked(not self._storedIsUsers(db, leaf))
            box.setVisible(self.offered)
            if self._labels[leaf] is not None:
                self._labels[leaf].setVisible(self.offered)
        self._refresh()

    # Q-RM3-1 (owner 2026-11-20): storeGlobalBoundsAsShipped is removed; it had
    # no caller since the FF-0492 removal. These comment lines keep its place:
    # the lines below are cited by the register (FF-H712).
    #

    def reset(self):
        self._edited = set()
        for box in self.boxes.values():
            box.setChecked(True)
        self._refresh()


_extras_init_before_alpha_auto = _SolutionExtras.__init__
_extras_load_before_alpha_auto = _SolutionExtras.load
_extras_reset_before_alpha_auto = _SolutionExtras.reset


def _extras_init_alpha_auto(self, page):
    _extras_init_before_alpha_auto(self, page)
    page._alphaAuto = _AlphaAutomaticControl(page)


def _extras_load_alpha_auto(self, db):
    result = _extras_load_before_alpha_auto(self, db)
    control = getattr(self._page, '_alphaAuto', None)
    if control is not None:
        control.load(db)
    return result


def _extras_reset_alpha_auto(self):
    result = _extras_reset_before_alpha_auto(self)
    control = getattr(self._page, '_alphaAuto', None)
    if control is not None:
        control.reset()
    return result


_SolutionExtras.__init__ = _extras_init_alpha_auto
_SolutionExtras.load = _extras_load_alpha_auto
_SolutionExtras.reset = _extras_reset_alpha_auto


# DFX-A9 (user-approved, the NUM-D4b pattern): with a stationary phase the writer
# drops MULESCorr automatically (OpenFOAM 13 then runs explicit MULES,
# phaseSystem.C:433 default false). An "Automatic" tick in the MULES Variant group
# shows that rule; picking a variant, or unticking, makes the choice the user's
# own (marker multiphase/useSemiImplicitMulesUserSet true): written as is. Ticking
# again stores marker false and keeps the stored variant. Outside that rule the
# tick is hidden and a picked variant is still marked as the user's. Wired at the
# module tail so no cited line moves.
class _MulesAutomaticControl:
    LEAF = 'useSemiImplicitMules'

    def __init__(self, page):
        self._page = page
        self.offered = False
        self._edited = False
        self._stored = None
        ui = page._ui
        self.box = WrapCheckBox(page.tr('Automatic'), ui.groupBox_9)
        self.box.setObjectName(self.LEAF + 'Automatic')
        self.box.setToolTip(page.tr('Automatic: with a stationary phase FoamFlow writes no '
                                    'MULESCorr, so explicit MULES runs. Pick a variant or '
                                    'untick to keep your own choice.'))
        ui.horizontalLayout_3.addWidget(self.box)
        self.box.setVisible(False)
        ui.mullesExplicit.clicked.connect(lambda _on: self._userPicked())
        ui.mulesSemiImplicit.clicked.connect(lambda _on: self._userPicked())
        self.box.clicked.connect(lambda _on: self._show())

    @staticmethod
    def _xpath(leaf):
        return _mrmp_mpn() + '/' + leaf

    @staticmethod
    def _ruleApplies():
        from foamflow.openfoam.system import fv_solution
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler
        if not is_multiphase_euler(rname=_mrmp_region()):
            return False
        regions = coredb.CoreDB().getRegions() or ['']
        return any(fv_solution.stationary_phase_drops_mules(r) for r in regions)

    def _userPicked(self):
        self._edited = True
        self._stored = self._page._ui.mulesSemiImplicit.isChecked()
        self.box.setChecked(False)

    def _show(self):
        ui = self._page._ui
        if self.offered and self.box.isChecked():
            ui.mullesExplicit.setChecked(True)      # what runs without MULESCorr
        elif self._stored is not None:
            (ui.mulesSemiImplicit if self._stored else ui.mullesExplicit).setChecked(True)

    def load(self, db):
        from foamflow.openfoam.system.fv_solution import alpha_value_user_set
        self._edited = False
        self._stored = self._page._ui.mulesSemiImplicit.isChecked()   # the page loaded it
        try:
            self.offered = self._ruleApplies()
        except Exception:
            logger.warning('stationary-phase MULES rule could not be evaluated', exc_info=True)
            self.offered = False
        self.box.setVisible(self.offered)
        self.box.setChecked(alpha_value_user_set(db, self.LEAF, _mrmp_region()) is not True)
        self._show()

    def reset(self):
        self._edited = False
        self._stored = self._page._ui.mulesSemiImplicit.isChecked()
        self.box.setChecked(True)
        self._show()


_extras_init_before_mules_auto = _SolutionExtras.__init__
_extras_load_before_mules_auto = _SolutionExtras.load
_extras_reset_before_mules_auto = _SolutionExtras.reset


def _extras_init_mules_auto(self, page):
    _extras_init_before_mules_auto(self, page)
    page._mulesAuto = _MulesAutomaticControl(page)


def _extras_load_mules_auto(self, db):
    result = _extras_load_before_mules_auto(self, db)
    control = getattr(self._page, '_mulesAuto', None)
    if control is not None:
        control.load(db)
    return result


def _extras_reset_mules_auto(self):
    result = _extras_reset_before_mules_auto(self)
    control = getattr(self._page, '_mulesAuto', None)
    if control is not None:
        control.reset()
    return result


_SolutionExtras.__init__ = _extras_init_mules_auto
_SolutionExtras.load = _extras_load_mules_auto
_SolutionExtras.reset = _extras_reset_mules_auto


# S4-1: the page's state for the numerics.page rules (conditions_rules): a flat
# dict of values keyed by the controls' object names, and what the page remembers
# from its load. Defined at the module tail so no cited line moves.
def _ruleWidget(page, name):
    from PySide6.QtWidgets import QWidget
    found = page.findChildren(QWidget, name)
    if len(found) != 1:
        raise LookupError(f'{len(found)} controls named {name!r}')
    return found[0]


def _ruleValues(self):
    from foamflow.commands.numerics import conditions_rules as rules
    values = {}
    for name in rules.LINES:
        values[name] = _ruleWidget(self, name).text()
    for name in rules.COMBOS:
        data = _ruleWidget(self, name).currentData()
        values[name] = None if data is None else str(getattr(data, 'value', data))
    for name in rules.CHECKS + rules.GROUPS:
        values[name] = bool(_ruleWidget(self, name).isChecked())
    return values


def _ruleContext(self):
    stored = getattr(self, '_optionalSchemesStored', ())
    euler = _PhasePressureControl._offered()
    alpha = getattr(self, '_alphaAuto', None)
    mules = getattr(self, '_mulesAuto', None)
    return {
        'optional_schemes_stored': {xp.rsplit('/', 1)[-1] for xp in stored},
        'phase_pressure_offered': bool(self._phasePressure.checkBox.isEnabled() and euler),
        'euler': euler,
        'alpha_offered': bool(alpha is not None and alpha.offered),
        'alpha_edited': set(alpha._edited) if alpha is not None else set(),
        'mules_auto_offered': bool(mules is not None and mules.offered),
        'mules_edited': bool(mules is not None and mules._edited),
        'mules_stored': mules._stored if mules is not None else None,
    }


NumericalConditionsPage._ruleValues = _ruleValues
NumericalConditionsPage._ruleContext = _ruleContext


def _applyRuleValues(self, values, context):
    """Put rule values on the controls (Reset to Defaults), then what the page
    remembers. Two passes: the MULES Limiter boxes refresh the Automatic values
    as they change, the second pass (signals blocked) leaves exactly ``values``."""
    from PySide6.QtWidgets import QComboBox, QGroupBox, QLineEdit
    from foamflow.commands.numerics import conditions_rules as rules
    alpha = getattr(self, '_alphaAuto', None)
    if alpha is not None:
        alpha._edited = set(context['alpha_edited'])
    mules = getattr(self, '_mulesAuto', None)
    if mules is not None:
        mules._edited = bool(context['mules_edited'])
        mules._stored = context['mules_stored']
    names = rules.CHECKS + rules.GROUPS + rules.COMBOS + rules.LINES
    for blocked in (False, True):
        for name in names:
            if name not in values:
                continue
            value = values[name]
            w = _ruleWidget(self, name)
            old = w.blockSignals(True) if blocked else None
            try:
                if isinstance(w, QLineEdit):
                    if w.text() != value:
                        w.setText(value)
                elif isinstance(w, QComboBox):
                    index = next((i for i in range(w.count())
                                  if str(getattr(w.itemData(i), 'value', w.itemData(i))) == value), -1)
                    if index >= 0 or name == 'discretizationSchemeTime':
                        w.setCurrentIndex(index)
                elif isinstance(w, QGroupBox) or not w.autoExclusive():
                    w.setChecked(bool(value))
                elif value:
                    w.setChecked(True)          # a radio: tick the one picked
            finally:
                if blocked:
                    w.blockSignals(old)


class _EditorsHost:
    """The page's editor buttons as the command layer sees them
    (numerics.editor.open, foamflow/commands/shell/host.py)."""

    def __init__(self, page):
        self._page = page

    def alive(self):
        import shiboken6
        return shiboken6.isValid(self._page)

    def open(self, editor=''):
        from foamflow.commands.errors import NotApplicable
        from foamflow.commands.numerics.conditions_ops import EDITOR_BUTTONS
        page = self._page
        button = _ruleWidget(page, EDITOR_BUTTONS[editor])
        if not button.isVisibleTo(page):
            raise NotApplicable(f'{editor} is offered only for a multi-region or film case', field='editor')
        if not button.isEnabled():
            raise NotApplicable(f'{editor} cannot be opened while a batch runs', field='editor')
        button.click()
        return {'editor': editor}


_init_before_editors_host = NumericalConditionsPage.__init__


def _init_editors_host(self, parent):
    _init_before_editors_host(self, parent)
    from foamflow.commands.shell import host as command_host
    command_host.attach('numerical_conditions_editors', _EditorsHost(self))


NumericalConditionsPage.__init__ = _init_editors_host
NumericalConditionsPage._applyRuleValues = _applyRuleValues


# FF-0378 (D-WIRE): the Scalar row's Absolute box (and its Relative box) were created
# disabled in the .ui and never enabled, so the stored criterion could not be edited.
# Enabled per row like their neighbours: Absolute with user scalars, Relative also only
# where the PIMPLE controls are (the same gate conditions_rules.offered applies).
_load_before_ff0378 = NumericalConditionsPage._load


def _load_ff0378(self):
    result = _load_before_ff0378(self)
    try:
        from foamflow.commands.numerics import conditions_rules as _rules
        f = _rules.facts(coredb.CoreDB())
        self._ui.absoluteScalar.setEnabled(bool(f['scalar']))
        self._ui.relativeScalar.setEnabled(bool(f['scalar'] and f['pimple']))
    except Exception:
        logger.debug('FF-0378 scalar criterion enabling skipped', exc_info=True)
    return result


_load_ff0378.__wrapped__ = _load_before_ff0378
NumericalConditionsPage._load = _load_ff0378


def _shockMomentum(self, scheme):
    """T9 R1: the Momentum box on shockFluid offers one option per written
    reconstruct(U) form (conditions_rules.scheme_items): no limitedLinear (it
    writes limitedLinearV) and one second-order upwind, labelled linearUpwind
    (secondOrderUpwind and secondOrderUpwindGradU both wrote linearUpwind
    grad(rhoU)). Returns the stored scheme unchanged: a stored dropped name is not
    a valid value and is not mapped (no backward compatibility)."""
    from foamflow.commands.numerics import conditions_rules as rules
    try:
        shock = bool(foamflow.openfoam.solver.is_density_based())
    except Exception:
        shock = False
    items = dict(self._momentumDiscretizationSchemes)
    if shock:
        for name in rules.SHOCK_MOMENTUM_DROPPED:
            items.pop(UpwindDiscretizationScheme(name), None)
        items[UpwindDiscretizationScheme.SECOND_ORDER_UPWIND] = 'linearUpwind'
    combo = self._ui.discretizationSchemeMomentum
    if combo._items != items:
        old = combo.blockSignals(True)
        try:
            combo.clear()
            combo._items = {}
            combo.addEnumItems(items)
        finally:
            combo.blockSignals(old)
    return scheme


NumericalConditionsPage._shockMomentum = _shockMomentum


# T9-W2 (one decider): the time box offers Local Euler exactly when numerics.page.get offers it
# (commands/numerics/conditions_rules.time_items, read through the OpenFOAM v13 support table in the
# case's solver module; the table refuses localEuler in every module that builds no rDeltaT, which
# includes the structural solidDisplacement case FF-0130 named). The argument the page passes is no
# longer a second decider.
_setLocalEulerOffered_before_v13_table = NumericalConditionsPage._setLocalEulerOffered


def _setLocalEulerOffered_v13(self, offered=None):
    from foamflow.commands.numerics import conditions_rules as _rules
    try:
        offered = 'localEuler' in _rules.time_items(None)
    except Exception:                                    # noqa: BLE001 - no case: keep the page's answer
        logger.debug('time_items could not answer', exc_info=True)
    _setLocalEulerOffered_before_v13_table(self, bool(offered))


_setLocalEulerOffered_v13.__wrapped__ = _setLocalEulerOffered_before_v13_table
NumericalConditionsPage._setLocalEulerOffered = _setLocalEulerOffered_v13

# The scheme boxes drop the values the v13 support table refuses for the case's module (the rule of
# conditions_rules.scheme_items, commands/numerics/v13_scheme_support.py); the selected (stored) value
# stays shown, so a refused stored value is seen and refused at save and generation, never swapped.
_load_before_v13_table = NumericalConditionsPage._load


def _load_v13_table(self):
    result = _load_before_v13_table(self)
    try:
        from foamflow.commands.numerics import v13_scheme_support as _v13
        mod = _v13.module()
        for control in _v13.CONTROL_CATEGORY:
            if control == 'discretizationSchemeTime':
                continue
            combo = getattr(self._ui, control, None)
            if combo is None or not hasattr(combo, '_items'):
                continue
            for i in reversed(range(combo.count())):
                data = combo.itemData(i)
                if i != combo.currentIndex() and _v13.refusal(control, data, mod):
                    combo.removeItem(i)
                    combo._items.pop(data, None)
    except Exception:                                    # noqa: BLE001 - no case: the boxes as built
        logger.debug('v13 scheme filter skipped', exc_info=True)
    return result


_load_v13_table.__wrapped__ = _load_before_v13_table
NumericalConditionsPage._load = _load_v13_table


def _o1_lts_on(combo) -> bool:
    """Step O1: the LTS rows follow the time combo's Local Euler, or a steady case written as local time
    stepping (conditions_rules.lts_on; the combo is disabled on a steady case)."""
    from foamflow.commands.numerics.conditions_rules import lts_on
    data = combo.currentData()
    return lts_on(None, getattr(data, 'value', data), GeneralDB.isTimeTransient())  # the command reads the store


# FF-0771 (2026-11-30): a steady fluid case writes its algorithm block as SIMPLE and v13 reads the Solution
# Controls rows of conditions_rules.STEADY_SIMPLE_ROWS there (each cited at that tuple). The group is shown on such
# a case with exactly the rows numerics.page.get offers (conditions_rules.offered, one decider; AB1-C2: the mesh
# rows are read in SIMPLE too); the PIMPLE-loop rows hide. Leaving the steady case shows them (the other gates run
# first in the load chain and set their own rows).
_FF0771_LOOP_ROWS = ('moveMeshOuterCorrectors', 'correctMeshPhi', 'checkMeshCourantNo',
                     'outerCorrectorResidualControl', 'algorithmMaxCo')


def _ff0771_row_widgets(page) -> dict:
    """offered name -> the field widget of its Solution Controls row."""
    rows = dict(page._solutionControlCombos)
    rows.update({leaf: edit for leaf, edit in page._numericControls.items()
                 if leaf not in ('alphaSpreadMin', 'alphaSpreadMax')})
    rows['alphaSpreadMin'] = page._numericControls['alphaSpreadMin'].parentWidget()
    rows['pressureReferenceMode'] = page._pressureReferenceMode
    rows['referencePressureLocationX'] = page._pressureReferenceLocationRow
    rows['referencePressureValue'] = page._referencePressure
    extras = getattr(page, '_extras', None)
    if extras is not None and getattr(extras, '_attached', False):
        rows['checkMeshCourantNo'] = extras.checkMeshCourant
    return rows


def _ff0771_gate_steady_rows(page):
    from foamflow.commands.numerics import conditions_rules as _rules
    from foamflow.commands.numerics.conditions_ops import page_facts, page_get
    f = page_facts()                                     # the store is read by numerics.page.get's module
    form = page._solutionControlsGroup.layout()
    rows = _ff0771_row_widgets(page)
    if _rules.steady_simple_case(f):
        o = page_get()['offered']                        # numerics.page.get: one decider
        page._solutionControlsGroup.setVisible(True)
        for name, widget in rows.items():
            form.setRowVisible(widget, bool(o.get(name, (False, False))[0]))
    else:
        for name in _FF0771_LOOP_ROWS:
            if name in rows:
                form.setRowVisible(rows[name], True)


_load_before_ff0771 = NumericalConditionsPage._load


def _load_ff0771(self):
    result = _load_before_ff0771(self)
    try:
        _ff0771_gate_steady_rows(self)
    except Exception:                                    # noqa: BLE001 - no case: the rows as the load left them
        logger.debug('FF-0771 steady solution controls skipped', exc_info=True)
    return result


_load_ff0771.__wrapped__ = _load_before_ff0771
NumericalConditionsPage._load = _load_ff0771


# FF-0801 (2026-11-30, owner rule: a disabled item states the reason and what makes it accepted): every scheme,
# under-relaxation and convergence box the load greys out by a case flag (the gates of _load and FF-0378) gets a
# tooltip that names the condition and what enables it; an enabled box shows its own tooltip again. The flags are
# conditions_rules.facts, the facts numerics.page.get reads.
_FF0801_REASONS = {
    'transient': 'The case is steady. Set Time to Transient (Setup > General) to enable it.',
    'pimple': 'Relative criteria are read only by the transient PIMPLE loop. Set Time to Transient '
              '(Setup > General) to enable it.',
    'energy': 'Energy is off. Include Energy (Setup > Models > Energy) to enable it.',
    'turbulence': 'The flow is laminar or inviscid. Choose a turbulence model (Setup > Models > Turbulence) '
                  'to enable it.',
    'multiphase': 'The case is single-phase. Choose a multiphase model (Setup > Models > Multiphase) to enable it.',
    'scalar': 'The case has no user-defined scalar. Add one (Setup > Models > User-defined Scalars) to enable it.',
    'species': 'Species transport is off. Turn it on (Setup > Models > Species & Combustion) to enable it.',
    'compressible': 'The flow is incompressible. Choose a compressible flow (Setup > General) to enable it.',
}
_FF0801_GATES = (
    (('discretizationSchemeTime',), ('transient',)),
    (('discretizationSchemeEnergy', 'underRelaxationFactorEnergy', 'underRelaxationFactorEnergyFinal',
      'absoluteEnergy'), ('energy',)),
    (('relativeEnergy',), ('energy', 'pimple')),
    (('discretizationSchemeTurbulence', 'underRelaxationFactorTurbulence', 'underRelaxationFactorTurbulenceFinal',
      'absoluteTurbulence'), ('turbulence',)),
    (('relativeTurbulence',), ('turbulence', 'pimple')),
    (('discretizationSchemeVolumeFraction', 'underRelaxationFactorVolumeFraction',
      'underRelaxationFactorVolumeFractionFinal', 'absoluteVolumeFraction', 'relativeVolumeFraction'),
     ('multiphase',)),
    (('discretizationSchemeScalar', 'underRelaxationFactorScalar', 'underRelaxationFactorScalarFinal',
      'absoluteScalar'), ('scalar',)),
    (('relativeScalar',), ('scalar', 'pimple')),
    (('discretizationSchemeSpecies', 'underRelaxationFactorSpecies', 'underRelaxationFactorSpeciesFinal',
      'absoluteSpecies', 'relativeSpecies'), ('species',)),
    (('absoluteDensity',), ('compressible',)),
    (('relativeDensity',), ('compressible', 'pimple')),
    (('relativePressure', 'relativeMomentum'), ('pimple',)),
)


def ff0801_disabled_reason(f, flags) -> str:
    """The reason text of the first flag of ``flags`` that is off in the facts ``f`` ('' when all are on)."""
    for flag in flags:
        if not f.get(flag):
            return _FF0801_REASONS[flag]
    return ''


def _ff0801_reason_tooltips(page):
    from foamflow.commands.numerics.conditions_ops import page_facts
    f = page_facts()                                     # the facts numerics.page.get reads
    for names, flags in _FF0801_GATES:
        for name in names:
            widget = getattr(page._ui, name, None)
            if widget is None:
                continue
            base = widget.property('ff0801BaseToolTip')
            if base is None:
                base = widget.toolTip()
                widget.setProperty('ff0801BaseToolTip', base)
            reason = '' if widget.isEnabled() else ff0801_disabled_reason(f, flags)
            widget.setToolTip(f'{base}\n\n{reason}' if base and reason else (reason or base))


_load_before_ff0801 = NumericalConditionsPage._load


def _load_ff0801(self):
    result = _load_before_ff0801(self)
    try:
        _ff0801_reason_tooltips(self)
    except Exception:                                    # noqa: BLE001 - no case: the tooltips as built
        logger.debug('FF-0801 disabled-reason tooltips skipped', exc_info=True)
    return result


_load_ff0801.__wrapped__ = _load_before_ff0801
NumericalConditionsPage._load = _load_ff0801


# ---- MRMP / FF-0841 (lane C): the Multiphase group edits ONE region's block ------------------------------
# v13 reads the alpha controls and the region PIMPLE from system/<region>/fvSolution, so the multiphase numerics
# are stored per region (regions/region/multiphase/numerics). In a multi-region case the Multiphase group gets
# a Region box listing the regions that run a multiphase model (found by their model, never by position);
# the group's controls load from and save to that region (numerics.page.save_shown gets ``region``, the one
# code path). A single-region case shows no box. Appended so no cited line moves.
_MRMP_PAGE_REGION = [None]


def _mrmp_region():
    from foamflow.commands.numerics import conditions_rules as rules
    chosen = _MRMP_PAGE_REGION[0]
    try:
        db = coredb.CoreDB()
    except Exception:                                    # noqa: BLE001 - no case open: the single region
        return ''
    if chosen is not None and chosen in db.getRegions():
        return chosen
    return rules.mp_region(db)


def _mrmp_mpn():
    return RegionDB.multiphaseNumericsXPath(_mrmp_region())


def _mrmp_family(page):
    try:
        return RegionDB.getSolverFamily(page._mpRegion(), coredb.CoreDB())
    except Exception:                                    # noqa: BLE001 - as the read it replaces
        return ''


def _mrmp_solver_region(page):
    try:
        return page._mpRegion() if len(coredb.CoreDB().getRegions()) > 1 else None
    except Exception:                                    # noqa: BLE001
        return None


def _mrmp_region_param(page) -> dict:
    """``{'region': ...}`` for numerics.page.save_shown in a multi-region case, else {}."""
    try:
        if len(coredb.CoreDB().getRegions()) > 1 and _mrmp_has_mp_region():
            return {'region': page._mpRegion()}
    except Exception:                                    # noqa: BLE001 - no case open: no region to send
        logger.debug('numerics page region probe failed', exc_info=True)
    return {}


def _mpRegion(self):
    combo = getattr(self, '_mpRegionCombo', None)
    if combo is not None and combo.count() and combo.currentData() is not None:
        return combo.currentData()
    return _mrmp_region()


def _mpXPath(self):
    return RegionDB.multiphaseNumericsXPath(self._mpRegion())


NumericalConditionsPage._mpRegion = _mpRegion
NumericalConditionsPage._mpXPath = _mpXPath


def _mrmpEnsureRegionBox(self):
    if getattr(self, '_mpRegionCombo', None) is not None:
        return
    from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget
    host = QWidget(self._ui.multiphase)
    form = QFormLayout(host)
    form.setContentsMargins(0, 0, 0, 0)
    combo = QComboBox(host)
    combo.setObjectName('multiphaseRegion')
    combo.setToolTip(self.tr('The region whose multiphase controls these are: each region writes its own '
                             'system/<region>/fvSolution'))
    form.addRow(self.tr('Region'), combo)
    self._ui.multiphase.layout().insertWidget(0, host)
    self._mpRegionHost = host
    self._mpRegionCombo = combo
    combo.currentIndexChanged.connect(lambda _i: self._mrmpRegionChanged())


def _mrmpFillRegionBox(self):
    from foamflow.commands.numerics import conditions_rules as rules
    self._mrmpEnsureRegionBox()
    combo = self._mpRegionCombo
    try:
        db = coredb.CoreDB()
        regions = rules.mp_regions(db) if len(db.getRegions()) > 1 else []
    except Exception:                                    # noqa: BLE001 - no case open: no box
        regions = []
    current = _MRMP_PAGE_REGION[0]
    combo.blockSignals(True)
    combo.clear()
    for rname in regions:
        combo.addItem(rname, rname)
    index = combo.findData(current) if current is not None else -1
    combo.setCurrentIndex(index if index >= 0 else (0 if regions else -1))
    combo.blockSignals(False)
    _MRMP_PAGE_REGION[0] = combo.currentData() if regions else None
    self._mpRegionHost.setVisible(bool(regions))


def _mrmpRegionChanged(self):
    _MRMP_PAGE_REGION[0] = self._mpRegionCombo.currentData()
    self._load()


NumericalConditionsPage._mrmpEnsureRegionBox = _mrmpEnsureRegionBox
NumericalConditionsPage._mrmpFillRegionBox = _mrmpFillRegionBox
NumericalConditionsPage._mrmpRegionChanged = _mrmpRegionChanged

_load_before_mrmp = NumericalConditionsPage._load


def _load_mrmp(self):
    from foamflow.commands.numerics import conditions_rules as rules
    self._mrmpFillRegionBox()
    token = rules.set_mp_region(self._mpRegion())
    try:
        return _load_before_mrmp(self)
    finally:
        rules.reset_mp_region(token)


_load_mrmp.__wrapped__ = _load_before_mrmp
NumericalConditionsPage._load = _load_mrmp


_reset_before_mrmp = NumericalConditionsPage._resetToDefaults


def _reset_mrmp(self, *_signal_args):
    from foamflow.commands.numerics import conditions_rules as rules
    token = rules.set_mp_region(self._mpRegion())
    try:
        return _reset_before_mrmp(self)
    finally:
        rules.reset_mp_region(token)


_reset_mrmp.__wrapped__ = _reset_before_mrmp
NumericalConditionsPage._resetToDefaults = _reset_mrmp


# FF-0919: a multi-region case in which no region runs a multiphase model (a CHT duct) has no multiphase
# block to save; the save then names no region, as in a single-region case, instead of naming the first
# region, which numerics.page.save refused as not_applicable. Appended so no cited line moves.
def _mrmp_has_mp_region() -> bool:
    from foamflow.commands.numerics import conditions_rules as rules
    return bool(rules.mp_regions(coredb.CoreDB()))


# AB1-D1 (2026-12-04): a structural (solidDisplacement) case reads flow, models and, with thermal stress on,
# thermophysics from its PIMPLE dict (conditions_rules.STRUCTURAL_ROWS, each cited there). The load hid the whole
# Solution Controls group on it; the group is shown with exactly the rows numerics.page.get offers (one decider).
def _ab1_d1_gate_structural_rows(page):
    from foamflow.commands.numerics.conditions_ops import page_facts, page_get
    if not page_facts()['structural']:
        return
    o = page_get()['offered']
    form = page._solutionControlsGroup.layout()
    shown = False
    for name, widget in _ff0771_row_widgets(page).items():
        visible = bool(o.get(name, (False, False))[0])
        form.setRowVisible(widget, visible)
        shown = shown or visible
    page._solutionControlsGroup.setVisible(shown)


_load_before_ab1_d1 = NumericalConditionsPage._load


def _load_ab1_d1(self):
    result = _load_before_ab1_d1(self)
    try:
        _ab1_d1_gate_structural_rows(self)
    except Exception:                                    # noqa: BLE001 - no case: the rows as the load left them
        logger.debug('AB1-D1 structural solution controls skipped', exc_info=True)
    return result


_load_ab1_d1.__wrapped__ = _load_before_ab1_d1
NumericalConditionsPage._load = _load_ab1_d1


# ---- FF-0769 (lane B): the Stress Analysis rows of a structural region of a multi-region case --------------------
# solidDisplacement reads its PIMPLE controls from system/<region>/fvSolution (solidDisplacement.C:58-61), so in a
# multi-region case they are per region (owner Q2). The page then shows its own group, "Stress Analysis (per
# region)", with a Region box listing the regions that run solidDisplacement, the four rows of the case group and
# the switches the module reads: Solve Flow (D is solved only under pimple.flow(), foamMultiRun.C:204-206), Solve
# Models (fvModels only under models(), :148) and, with thermal stress on, Solve Thermophysics (energy only under
# thermophysics(), :195-197). The rows load from numerics.structural_region.get and save through
# numerics.structural_region.set (one code path) after the page's own save; edits made on one region are kept while
# another is shown and all are saved. The case group (/numericalConditions/structuralSolid, the seed of a new
# structural region) keeps its own widgets, so a region's values never reach it. A single-region case and a
# multi-region case without a structural region are unchanged. Appended so no cited line moves.
_FF0769_NUMBERS = (('correctors', 'regionStructuralCorrectors', 'Correctors',
                    'Displacement correctors per time step (nCorrectors).'),
                   ('correctorTolerance', 'regionCorrectorTolerance', 'Corrector Tolerance (D)',
                    'The D residual below which the correctors stop.'),
                   ('accelerationFactor', 'regionAccelerationFactor', 'Acceleration Factor',
                    'Scales the explicit part of the stress divergence (accelerationFactor).'))
_FF0769_SWITCHES = (('flow', 'structuralFlow', 'Solve Flow',
                     'D is solved only when this is on (pimple.flow()); Default writes nothing and v13 solves it.'),
                    ('models', 'structuralModels', 'Solve Models',
                     "The region's fvModels are applied only when this is on (pimple.models())."),
                    ('thermophysics', 'structuralThermophysics', 'Solve Thermophysics',
                     'The energy equation is solved only when this is on (pimple.thermophysics()); read only with '
                     'thermal stress on.'))


def _ff0769_structural_regions():
    try:
        db = coredb.CoreDB()
        if len(db.getRegions()) <= 1:
            return []
        from foamflow.coredb.structural_db import StructuralDB
        return list(StructuralDB.structuralRegions(db))
    except Exception:                                    # noqa: BLE001 - no case open: no region rows
        return []


def _ff0769_ensure_group(page):
    if getattr(page, '_ssRegionGroup', None) is not None:
        return
    from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QLineEdit
    group = QGroupBox(page.tr('Stress Analysis (per region)'), page)
    group.setObjectName('structuralRegionGroup')
    form = QFormLayout(group)
    combo = QComboBox(group)
    combo.setObjectName('structuralRegion')
    combo.setToolTip(page.tr('The structural (solidDisplacement) region whose controls these are: each region '
                             'writes its own system/<region>/fvSolution.'))
    form.addRow(page.tr('Region'), combo)
    compact = QComboBox(group)
    compact.setObjectName('regionCompactNormalStress')
    compact.addItem(page.tr('Compact'), 'true')
    compact.addItem(page.tr('Full'), 'false')
    compact.setToolTip(page._compactNormalStress.toolTip())
    form.addRow(page.tr('Normal Stress Form'), compact)
    page._ssCompact = compact
    page._ssNumbers = {}
    for key, name, label, tip in _FF0769_NUMBERS:
        edit = QLineEdit(group)
        edit.setObjectName(name)
        edit.setToolTip(page.tr(tip))
        form.addRow(page.tr(label), edit)
        page._ssNumbers[key] = edit
    page._ssSwitches = {}
    for key, name, label, tip in _FF0769_SWITCHES:
        box = QComboBox(group)
        box.setObjectName(name)
        for value, text in (('default', page.tr('Default (not written)')), ('yes', page.tr('Yes')),
                            ('no', page.tr('No'))):
            box.addItem(text, value)
        box.setToolTip(page.tr(tip))
        form.addRow(page.tr(label), box)
        page._ssSwitches[key] = box
    page._structuralSolidGroup.parentWidget().layout().addWidget(group)
    page._ssRegionGroup = group
    page._ssRegionCombo = combo
    page._ssPending = {}
    page._ssShown = None
    combo.currentIndexChanged.connect(lambda _i: _ff0769_region_changed(page))


def _ff0769_widget_values(page) -> dict:
    out = {'compactNormalStress': page._ssCompact.currentData()}
    out.update({key: edit.text() for key, edit in page._ssNumbers.items()})
    form = page._ssRegionGroup.layout()
    for key, box in page._ssSwitches.items():
        if form.isRowVisible(box):
            data = box.currentData()
            out[key] = None if data == 'default' else data
    return out


def _route_get_structural(rname) -> dict:
    from foamflow.commands import session
    return session().call('numerics.structural_region.get', {'region': rname}) or {}


def _ff0769_show_region(page, rname):
    got = _route_get_structural(rname)
    values = dict(got.get('values') or {})
    values.update(page._ssPending.get(rname, {}))
    offered = got.get('offered') or {}
    compact = str(values.get('compactNormalStress', 'true')).lower() in ('true', 'yes', 'on', '1')
    page._ssCompact.setCurrentIndex(max(0, page._ssCompact.findData('true' if compact else 'false')))
    for key, edit in page._ssNumbers.items():
        edit.setText(str(values.get(key, '')))
    form = page._ssRegionGroup.layout()
    for key, box in page._ssSwitches.items():
        v = values.get(key)
        box.setCurrentIndex(max(0, box.findData(v if v in ('yes', 'no') else 'default')))
        form.setRowVisible(box, bool(offered.get(key, True)))
    page._ssShown = rname


def _ff0769_region_changed(page):
    if page._ssShown is not None:
        page._ssPending[page._ssShown] = _ff0769_widget_values(page)
    rname = page._ssRegionCombo.currentData()
    if rname is not None:
        _ff0769_show_region(page, rname)


def _ff0769_gate_region_rows(page):
    regions = _ff0769_structural_regions()
    if not regions:
        if getattr(page, '_ssRegionGroup', None) is not None:
            page._ssRegionGroup.setVisible(False)
            page._ssShown = None
            page._ssPending = {}
        return
    _ff0769_ensure_group(page)
    combo = page._ssRegionCombo
    current = page._ssShown if page._ssShown in regions else None
    combo.blockSignals(True)
    combo.clear()
    for rname in regions:
        combo.addItem(rname, rname)
    combo.setCurrentIndex(max(0, combo.findData(current)) if current else 0)
    combo.blockSignals(False)
    page._ssPending = {}
    page._ssShown = None
    page._ssRegionGroup.setVisible(True)
    _ff0769_show_region(page, combo.currentData())


_load_before_ff0769 = NumericalConditionsPage._load


def _load_ff0769(self):
    result = _load_before_ff0769(self)
    try:
        _ff0769_gate_region_rows(self)
    except Exception:                                    # noqa: BLE001 - no case: the rows as the load left them
        logger.debug('FF-0769 structural region rows skipped', exc_info=True)
    return result


_load_ff0769.__wrapped__ = _load_before_ff0769
NumericalConditionsPage._load = _load_ff0769


def ff0769_region_saves(page) -> list:
    """[(region, values)] numerics.structural_region.set is called with: every region edited on the page."""
    group = getattr(page, '_ssRegionGroup', None)
    if group is None or group.isHidden() or page._ssShown is None:
        return []
    pending = dict(page._ssPending)
    pending[page._ssShown] = _ff0769_widget_values(page)
    return list(pending.items())


_save_before_ff0769 = NumericalConditionsPage.save


@qasync.asyncSlot()
async def _save_ff0769(self):
    from foamflow.commands import CommandError, session
    ok = await _save_before_ff0769.__wrapped__(self)
    if not ok:
        return ok
    for rname, values in ff0769_region_saves(self):
        try:
            session().call('numerics.structural_region.set', {'region': rname, 'values': values})
        except CommandError as e:
            QMessageBox.critical(self, self.tr('Input Error'), e.message)
            return False
    self._ssPending = {}
    return ok


NumericalConditionsPage.save = NumericalConditionsPage._save_ff0769 = _save_ff0769


# ---- FF-0769 (lane B, B_NEEDS 5): the d2dt2 scheme and the D linear solver of the selected structural region ------
# Each structural region writes its own system/<region>/fvSchemes d2dt2Schemes default (solidDisplacement reads
# fvc::d2dt2(D), solidDisplacement.C) and system/<region>/fvSolution solvers D. numerics.structural_region answers
# d2dt2Scheme (Euler | steadyState, None = the case value) and linearSolverD (the case D group's fields, None = the
# case solver), with the case values under 'case'. The rows sit in "Stress Analysis (per region)" and follow the
# selected region; a region that states none shows the case value in the row ("Case value (Euler)", the case solver
# in the disabled solver rows). The case Linear Solvers dialog and scheme overrides keep the case values, so a
# region value never reaches them. Appended so no cited line moves.
_FF0769_D_TEXT = (('tolerance', 'regionDTolerance', 'D Tolerance'), ('relTol', 'regionDRelTol', 'D Relative Tolerance'),
                  ('maxIter', 'regionDMaxIter', 'D Max Iterations'))
_FF0769_D_FINAL_TEXT = (('tolerance', 'regionDFinalTolerance', 'D Final Tolerance'),
                        ('relTol', 'regionDFinalRelTol', 'D Final Relative Tolerance'))
_FF0769_D_CHOICES = (('solver', 'regionDSolver', 'D Solver'), ('preconditioner', 'regionDPreconditioner',
                                                               'D Preconditioner'),
                     ('smoother', 'regionDSmoother', 'D Smoother'))


def _ff0769_d_names(key):
    from foamflow.commands.numerics import linear_solver_support as v13
    role = 'solver' if key == 'solver' else key
    return sorted(v13.registered(role, 'symmetric'))


def _ff0769_ensure_d_rows(page):
    if getattr(page, '_ssD2dt2', None) is not None:
        return
    from PySide6.QtWidgets import QComboBox, QLineEdit
    group = page._ssRegionGroup
    form = group.layout()
    scheme = QComboBox(group)
    scheme.setObjectName('regionD2dt2Scheme')
    scheme.setToolTip(page.tr('The d2dt2Schemes default this region writes (Euler or steadyState); the first entry '
                              'uses the case value.'))
    form.addRow(page.tr('d2dt2 Scheme'), scheme)
    page._ssD2dt2 = scheme
    mode = QComboBox(group)
    mode.setObjectName('regionLinearSolverDMode')
    mode.setToolTip(page.tr('The D linear solver this region writes in system/<region>/fvSolution: the case D '
                            'solver, or its own.'))
    form.addRow(page.tr('D Linear Solver'), mode)
    page._ssDMode = mode
    page._ssDChoices, page._ssDText, page._ssDFinal = {}, {}, {}
    for key, name, label in _FF0769_D_CHOICES:
        box = QComboBox(group)
        box.setObjectName(name)
        if key != 'solver':
            box.addItem(page.tr('(not written)'), '')
        for n in _ff0769_d_names(key):
            box.addItem(n, n)
        form.addRow(page.tr(label), box)
        page._ssDChoices[key] = box
    for rows, store in ((_FF0769_D_TEXT, page._ssDText), (_FF0769_D_FINAL_TEXT, page._ssDFinal)):
        for key, name, label in rows:
            edit = QLineEdit(group)
            edit.setObjectName(name)
            form.addRow(page.tr(label), edit)
            store[key] = edit
    mode.currentIndexChanged.connect(lambda _i: _ff0769_d_enable(page))


def _ff0769_d_widgets(page):
    return list(page._ssDChoices.values()) + list(page._ssDText.values()) + list(page._ssDFinal.values())


def _ff0769_d_enable(page):
    own = page._ssDMode.currentData() == 'own'
    for w in _ff0769_d_widgets(page):
        w.setEnabled(own)


def _ff0769_fill_solver(page, solver: dict):
    solver = solver or {}
    for key, box in page._ssDChoices.items():
        box.setCurrentIndex(max(0, box.findData(str(solver.get(key) or ''))))
    for key, edit in page._ssDText.items():
        edit.setText(str(solver.get(key) or ''))
    final = solver.get('final') or {}
    for key, edit in page._ssDFinal.items():
        edit.setText(str(final.get(key) or ''))


def _ff0769_solver_values(page) -> dict:
    out = {key: box.currentData() for key, box in page._ssDChoices.items() if box.currentData()}
    out.update({key: edit.text().strip() for key, edit in page._ssDText.items() if edit.text().strip()})
    final = {key: edit.text().strip() for key, edit in page._ssDFinal.items() if edit.text().strip()}
    if final:
        out['final'] = final
    return out


def _ff0769_case_solver_text(page, case_solver):
    if not case_solver:
        return page.tr('Case solver (not set)')
    pre = case_solver.get('preconditioner') or case_solver.get('smoother')
    return page.tr('Case solver ({0})').format(f"{case_solver.get('solver', '')}{' / ' + pre if pre else ''}")


_show_region_before_ff0769_d = _ff0769_show_region


def _ff0769_show_region(page, rname):  # noqa: F811 - FF-0769 B_NEEDS 5: the scheme and D solver rows too
    _show_region_before_ff0769_d(page, rname)
    _ff0769_ensure_d_rows(page)
    got = _route_get_structural(rname)
    values = dict(got.get('values') or {})
    values.update(page._ssPending.get(rname, {}))
    case = got.get('case') or {}
    page._ssDCase = case
    scheme = page._ssD2dt2
    scheme.blockSignals(True)
    scheme.clear()
    scheme.addItem(page.tr('Case value ({0})').format(case.get('d2dt2Scheme') or ''), 'default')
    for s in ('Euler', 'steadyState'):
        scheme.addItem(s, s)
    scheme.setCurrentIndex(max(0, scheme.findData(values.get('d2dt2Scheme') or 'default')))
    scheme.blockSignals(False)
    mode = page._ssDMode
    mode.blockSignals(True)
    mode.clear()
    mode.addItem(_ff0769_case_solver_text(page, case.get('linearSolverD')), 'case')
    mode.addItem(page.tr('Own D solver'), 'own')
    own = values.get('linearSolverD')
    mode.setCurrentIndex(1 if own else 0)
    mode.blockSignals(False)
    _ff0769_fill_solver(page, own or case.get('linearSolverD'))
    _ff0769_d_enable(page)


_widget_values_before_ff0769_d = _ff0769_widget_values


def _ff0769_widget_values(page) -> dict:  # noqa: F811 - FF-0769 B_NEEDS 5
    out = _widget_values_before_ff0769_d(page)
    if getattr(page, '_ssD2dt2', None) is not None:
        data = page._ssD2dt2.currentData()
        out['d2dt2Scheme'] = None if data in (None, 'default') else data
        out['linearSolverD'] = _ff0769_solver_values(page) if page._ssDMode.currentData() == 'own' else None
    return out


# ---------------------------------------------------------------------------------------------- W3B
# HO3 wave 3 lane W3B (plan G5 datums): an imported datum point fills the reference pressure
# location; the page's Save stores it through its operation. The picker sits in the location row
# (enabled with it) and hides without a .foammesh datum point.
def _w3bAddReferenceDatum(page):
    from foamflow.view.widgets.datum_picker import DatumPicker, setVector
    edits = tuple(page._pressureReferenceLocation[a] for a in ('x', 'y', 'z'))
    page._referenceDatumPicker = DatumPicker(page._pressureReferenceLocationRow, ['point'],
                                             lambda d: setVector(edits, d.point), 'referenceDatumPicker')
    page._pressureReferenceLocationRow.layout().addWidget(page._referenceDatumPicker)


def _w3bInstall():
    from foamflow.view.widgets.datum_picker import wrapInit
    wrapInit(NumericalConditionsPage, _w3bAddReferenceDatum, 'reference pressure datum picker')


_w3bInstall()

# --------------------------------------------------------------------------- #
# GW.6 lane A (2026-12-07, widget decision pages_solution/01_numerical_conditions,
# owner approved; hybrid): a Pressure-Velocity Coupling group with its counts;
# Advanced Schemes... under Discretization; Write relaxationFactors and
# Relaxation Overrides... under the Under-Relaxation table; Solution Controls
# split into an open Pressure Reference group (only the row of the chosen
# mode) and a closed Expert Controls section whose header counts the changed
# switches, with a Moving Mesh sub-group shown only when the mesh moves; the
# page closes with an "fvSolution blocks written" group holding the remaining
# write switch and the page buttons.  Widgets are only moved.  The deciders
# that address page._solutionControlsGroup.layout() reach the moved rows
# through a router (setRowVisible / isRowVisible / labelForField follow the
# field to the form that holds it); stored values load and save while hidden.
# --------------------------------------------------------------------------- #
_GW6_EXPERT_SWITCHES = ('correctPhi', 'transportCorrectionFinal', 'transportPredictionFirst', 'simpleRho',
                        'faceMomentum', 'dragCorrection', 'VmDdtCorrection', 'flow', 'thermophysics', 'models')
_GW6_MOVING_SWITCHES = ('moveMeshOuterCorrectors', 'correctMeshPhi')


class _GW6FormRouter:
    """Stands in for page._solutionControlsGroup.layout(): row calls follow
    the field to whichever form now holds it; everything else is the
    group's own form."""

    def __init__(self, forms):
        self._forms = forms

    def _formOf(self, field):
        for form in self._forms:
            if form.indexOf(field) >= 0:
                return form
        return self._forms[0]

    def setRowVisible(self, field, visible):
        if isinstance(field, int):
            return self._forms[0].setRowVisible(field, visible)
        return self._formOf(field).setRowVisible(field, visible)

    def isRowVisible(self, field):
        if isinstance(field, int):
            return self._forms[0].isRowVisible(field)
        return self._formOf(field).isRowVisible(field)

    def labelForField(self, field):
        return self._formOf(field).labelForField(field)

    def __getattr__(self, name):
        return getattr(self._forms[0], name)


def _gw6MeshMoves() -> bool:
    """Does any region have mesh motion?  Unknown -> True (the rows stay offered).  One decider with
    numerics.page.get, which offers the Moving Mesh rows only then (owner 2026-12-09)."""
    from foamflow.commands.numerics.conditions_rules import mesh_moves
    return mesh_moves(None)


def _gw6MoveFormRow(src, dst, field):
    visible = src.isRowVisible(field)
    label = src.labelForField(field)
    src.takeRow(field)
    if label is not None:
        dst.addRow(label, field)
    else:
        dst.addRow(field)
    dst.setRowVisible(field, visible)


def _gw6Row(parent, *widgets):
    from PySide6.QtWidgets import QHBoxLayout, QWidget
    row = QWidget(parent)
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    for w in widgets:
        if w is None:
            lay.addStretch(1)
        else:
            lay.addWidget(w)
    return row


def _regroupNumericsGW6(self):
    from PySide6.QtWidgets import QFormLayout, QGroupBox, QVBoxLayout
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    ui = self._ui
    column = ui.verticalLayout

    # -- Pressure-Velocity Coupling: scheme, momentum predictor and the three counts
    pv = QGroupBox(self.tr('Pressure-Velocity Coupling'), ui.scrollAreaWidgetContents)
    pv.setObjectName('gw6PVCouplingGroup')
    pvBox = QVBoxLayout(pv)
    at = column.indexOf(ui.pressureVelocity)
    for w in (ui.pressureVelocity, ui.useMomentumPredictor, ui.widget_3):
        column.removeWidget(w)
        w.setParent(pv)
        pvBox.addWidget(w)
    column.insertWidget(at, pv)
    self._gw6PVCoupling = pv

    # -- the action grid keeps Linear Solvers, Reset, Advanced and Per-Region Numerics;
    #    Advanced Schemes / Relaxation Overrides go to the sections they extend
    grid = self._actionGrid
    kept = []
    while grid.count():
        w = grid.takeAt(0).widget()
        if w is not None and w not in (self._schemeOverridesButton, self._relaxationOverridesButton):
            kept.append(w)
    for index, w in enumerate(kept):
        grid.addWidget(w, index // 2, index % 2)
    schemesRow = _gw6Row(ui.scrollAreaWidgetContents, None, self._schemeOverridesButton)
    schemesRow.setObjectName('gw6SchemesRow')
    column.insertWidget(column.indexOf(ui.discretizationSchemes) + 1, schemesRow)
    relax = self._writeSwitches.boxes['relaxationFactors']
    relax.parentWidget().layout().removeWidget(relax)
    relaxRow = _gw6Row(ui.scrollAreaWidgetContents, relax, None, self._relaxationOverridesButton)
    relaxRow.setObjectName('gw6RelaxationRow')
    column.insertWidget(column.indexOf(ui.underRelaxationFactors) + 1, relaxRow)

    # -- Solution Controls: Pressure Reference (open) + Expert Controls (closed, counted)
    group = self._solutionControlsGroup
    sc = group.layout()
    pr = QGroupBox(self.tr('Pressure Reference'), group)
    pr.setObjectName('gw6PressureRefGroup')
    prForm = QFormLayout(pr)
    for field in (self._pressureReferenceMode, self._pressureReferenceLocationRow,
                  self._numericControls['pressureReferenceCell'], self._referencePressure):
        _gw6MoveFormRow(sc, prForm, field)
    expert = CollapsibleGroup(self.tr('Expert Controls'), 'gw6ExpertControls', group)
    body = QGroupBox(expert)
    body.setFlat(True)
    body.setObjectName('gw6ExpertBody')
    expertForm = QFormLayout(body)
    expertForm.setContentsMargins(0, 0, 0, 0)
    for name in _GW6_EXPERT_SWITCHES:
        _gw6MoveFormRow(sc, expertForm, self._solutionControlCombos[name])
    moving = QGroupBox(self.tr('Moving Mesh'), body)
    moving.setObjectName('gw6MovingMeshGroup')
    movingForm = QFormLayout(moving)
    movingForm.setContentsMargins(6, 6, 6, 6)
    for name in _GW6_MOVING_SWITCHES:
        _gw6MoveFormRow(sc, movingForm, self._solutionControlCombos[name])
    expertForm.addRow(moving)
    expert.setBodyWidget(body)
    sc.insertRow(0, pr)
    sc.addRow(expert)
    for combo in self._solutionControlCombos.values():
        combo.currentIndexChanged.connect(lambda *_: _gw6UpdateExpertTitle(self))
    self._extras.checkMeshCourant.toggled.connect(lambda *_: _gw6UpdateExpertTitle(self))
    self._gw6PressureRef = pr
    self._gw6PrForm = prForm
    self._gw6Expert = expert
    self._gw6ExpertForm = expertForm
    self._gw6Moving = moving
    self._gw6MovingForm = movingForm
    self._gw6RefOffered = {}
    router = _GW6FormRouter([sc, prForm, expertForm, movingForm])
    group.layout = lambda: router          # the deciders' page._solutionControlsGroup.layout()
    self._pressureReferenceMode.currentIndexChanged.connect(lambda *_: _gw6ApplyReferenceMode(self))

    # -- fvSolution blocks written: the remaining write switch and the page buttons, at the end
    blocks = self._writeSwitches.group
    blocks.setTitle(self.tr('fvSolution blocks written'))
    column.removeWidget(blocks)
    outer = ui.advanced.parentWidget().layout() if ui.advanced.parentWidget() is not blocks else None
    if outer is not None:
        outer.removeItem(grid)
        grid.setParent(None)
    blocks.layout().addLayout(grid)
    column.addWidget(blocks)
    spacer = getattr(ui, 'verticalSpacer', None)
    if spacer is not None and column.indexOf(spacer) >= 0:   # the stretch goes under the last group
        column.removeItem(spacer)
        column.addItem(spacer)
    self._gw6Blocks = blocks
    _gw6UpdateExpertTitle(self)


def _gw6ExpertChanged(self) -> int:
    n = sum(1 for combo in self._solutionControlCombos.values() if combo.currentData() not in (None, 'default'))
    if self._extras.checkMeshCourant.isChecked():
        n += 1
    return n


def _gw6UpdateExpertTitle(self):
    expert = getattr(self, '_gw6Expert', None)
    if expert is None:
        return
    n = _gw6ExpertChanged(self)
    text = (self.tr('Expert Controls (all default)') if n == 0
            else self.tr('Expert Controls ({0} changed)').format(n))
    expert._title = text
    expert._toggle.setText(text)
    expert._elideTitle()


def _gw6ApplyReferenceMode(self):
    """Only the row of the chosen Pressure Reference mode, within what the
    deciders offered at the last load."""
    form = self._gw6PrForm
    point = self._pressureReferenceMode.currentData() == 'point'
    for field, mine in ((self._pressureReferenceLocationRow, point),
                        (self._numericControls['pressureReferenceCell'], not point)):
        offered = self._gw6RefOffered.get(id(field), True)
        form.setRowVisible(field, offered and mine)


def _gw6AfterNumericsLoad(self):
    ext = self._extras
    if getattr(ext, '_attached', False) and self._gw6MovingForm.indexOf(ext.checkMeshCourant) < 0:
        sc = self._solutionControlsGroup.layout()._forms[0]
        if sc.indexOf(ext.checkMeshCourant) >= 0:
            _gw6MoveFormRow(sc, self._gw6MovingForm, ext.checkMeshCourant)
    form = self._gw6PrForm
    for field in (self._pressureReferenceLocationRow, self._numericControls['pressureReferenceCell']):
        self._gw6RefOffered[id(field)] = form.isRowVisible(field)
    _gw6ApplyReferenceMode(self)
    self._gw6PressureRef.setVisible(form.isRowVisible(self._pressureReferenceMode))
    self._gw6Moving.setVisible(_gw6MeshMoves())
    expertForm = self._gw6ExpertForm
    anyExpert = any(expertForm.isRowVisible(self._solutionControlCombos[n]) for n in _GW6_EXPERT_SWITCHES)
    self._gw6Expert.setVisible(anyExpert or self._gw6Moving.isVisibleTo(self._gw6Expert.body()))
    _gw6UpdateExpertTitle(self)


def _gw6Install():
    original = NumericalConditionsPage.__init__

    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        _regroupNumericsGW6(self)

    __init__.__wrapped__ = original
    NumericalConditionsPage.__init__ = __init__

    load = NumericalConditionsPage._load

    def _load(self, *args, **kwargs):
        result = load(self, *args, **kwargs)
        if hasattr(self, '_gw6Expert'):
            _gw6AfterNumericsLoad(self)
        return result

    _load.__wrapped__ = load
    NumericalConditionsPage._load = _load


_gw6Install()


# Owner decision 2026-12-09: numerics.page.get now leaves the Pressure Reference row of the mode not chosen
# unshown, as GW.6 shows it (conditions_rules, _gw6ApplyReferenceMode). The FF-0771 steady gate copies the
# shown flags of page_get, and GW.6 keeps what the load offered (_gw6RefOffered) to pick a row when the mode
# changes, so on a steady case both reference rows are offered with the mode combo; the mode then shows one.
_ff0771_gate_before_owner_1209 = _ff0771_gate_steady_rows


def _ff0771_gate_steady_rows(page):  # noqa: F811
    _ff0771_gate_before_owner_1209(page)
    from foamflow.commands.numerics import conditions_rules as _rules
    from foamflow.commands.numerics.conditions_ops import page_facts
    if _rules.steady_simple_case(page_facts()):
        form = page._solutionControlsGroup.layout()
        shown = form.isRowVisible(page._pressureReferenceMode)
        for widget in (page._pressureReferenceLocationRow, page._numericControls['pressureReferenceCell']):
            form.setRowVisible(widget, shown)


_ff0771_gate_steady_rows.__wrapped__ = _ff0771_gate_before_owner_1209

# ---- GW.7 n1 (2026-12-10): the Linear Solvers dialog's Region selector edits a structural region's D solver too, in
# the element the "Stress Analysis (per region)" rows edit (regions/region/structural/numerics/linearSolverD). The
# rows state a part of its fields, so the page keeps the fields it does not show while the solver stays the same, and
# shows the saved solver after the dialog's OK (a page Save would otherwise write the old one back).
_show_region_before_n1 = _ff0769_show_region
_widget_values_before_n1 = _ff0769_widget_values


def _ff0769_show_region(page, rname):  # noqa: F811
    _show_region_before_n1(page, rname)
    page._ssDStored = (rname, (_route_get_structural(rname).get('values') or {}).get('linearSolverD') or {})


def _ff0769_widget_values(page) -> dict:  # noqa: F811
    out = _widget_values_before_n1(page)
    rname, stored = getattr(page, '_ssDStored', (None, {}))
    shown = out.get('linearSolverD')
    if not shown or rname != page._ssShown or stored.get('solver') != shown.get('solver'):
        return out
    rows = {'final', *(k for k, _n, _l in _FF0769_D_CHOICES + _FF0769_D_TEXT)}
    if stored.get('preconditioner') != shown.get('preconditioner'):
        rows |= {k for k in stored if k.startswith('preconditioner')}
    merged = {**{k: v for k, v in stored.items() if k not in rows}, **shown}
    final_rows = {k for k, _n, _l in _FF0769_D_FINAL_TEXT}
    final = {**{k: v for k, v in (stored.get('final') or {}).items() if k not in final_rows},
             **(shown.get('final') or {})}
    merged.pop('final', None)
    out['linearSolverD'] = {**merged, **({'final': final} if final else {})}
    return out


def _refresh_region_solver_rows(self, regions=()):
    """After the Linear Solvers dialog's OK: the D rows show the store again, the page's other unsaved edits stay."""
    group = getattr(self, '_ssRegionGroup', None)
    shown = getattr(self, '_ssShown', None)
    if group is None or shown is None:
        return
    kept = _ff0769_widget_values(self)
    if shown in regions:
        kept.pop('linearSolverD', None)
    for rname in regions:
        self._ssPending.get(rname, {}).pop('linearSolverD', None)
    self._ssPending[shown] = kept
    _ff0769_show_region(self, shown)


NumericalConditionsPage.refreshRegionSolverRows = _refresh_region_solver_rows



# ---- GW.7 PF-1 / PF-5 (2026-12-11): the dense carrier's max, and MULES' previous correction. Tail: no line moves. --
# The Solution Controls row of the dense carrier's `max` (incompressibleDenseParticleFluid.C:188-191) stands in the
# literal row tuple of the page's __init__, beside 'pressureReferenceCell'. It must stay a literal there:
# derive_verify_xpath.py unrolls that loop to read the control names, and one row built by a call made it drop all
# eight rows of the loop (algorithmMaxCo ... pressureReferenceCell), so their storage addresses were lost. Gate:
# tests/test_address_agreement_is_symmetric.py, the writer count of the self-sourced bucket.


_mules_init_before_pf5 = _MulesLimiterControl.__init__
_mules_load_before_pf5 = _MulesLimiterControl.load
_mules_reset_before_pf5 = _MulesLimiterControl.reset


def _pf5Init(self, page):
    """alphaApplyPrevCorr: twoPhaseSolver.C:65-66, applied only with MULESCorr (alphaPredictor.C:167, 293)."""
    _mules_init_before_pf5(self, page)
    self.previousCorrection = WrapCheckBox(page.tr('Apply Previous Correction'), self.group)
    self.previousCorrection.setObjectName('alphaApplyPrevCorr')
    self.group.layout().addRow(self.previousCorrection)
    page._ui.mulesSemiImplicit.toggled.connect(lambda _on: _pf5Gate(page))


def _pf5Load(self, db):
    _mules_load_before_pf5(self, db)
    path = self._leafPath('alphaApplyPrevCorr')
    self.previousCorrection.setChecked(db.exists(path) and str(db.getValue(path)).strip().lower() == 'true')


def _pf5Reset(self):
    _mules_reset_before_pf5(self)
    self.previousCorrection.setChecked(False)


def _pf5Gate(page):
    """Enabled with semi-implicit MULES; greyed out otherwise, with the reason in the tooltip."""
    from foamflow.commands.numerics.conditions_rules import PREVIOUS_CORRECTION_REASON
    box = page._mules.previousCorrection
    on = page._ui.mulesSemiImplicit.isChecked()
    box.setEnabled(on)
    tip = page.tr('Start the phase-fraction step from the MULES correction of the previous step '
                  '(alphaApplyPrevCorr). Off by default.')
    box.setToolTip(tip if on else tip + '\n\n' + page.tr(PREVIOUS_CORRECTION_REASON) + '.')


for _pf5Name, _pf5Fn, _pf5Old in (('__init__', _pf5Init, _mules_init_before_pf5),
                                  ('load', _pf5Load, _mules_load_before_pf5),
                                  ('reset', _pf5Reset, _mules_reset_before_pf5)):
    _pf5Fn.__wrapped__ = _pf5Old
    setattr(_MulesLimiterControl, _pf5Name, _pf5Fn)

_load_before_pf15 = NumericalConditionsPage._load


def _load_pf15(self, *args, **kwargs):
    result = _load_before_pf15(self, *args, **kwargs)
    from foamflow.commands.numerics import conditions_rules as _rules
    from foamflow.commands.numerics.conditions_ops import page_facts
    fraction = self._numericControls['maxParticleVolumeFraction']
    fraction.setPlaceholderText('0.99')
    try:
        dense = bool(page_facts()['dense'])
    except Exception:                                    # noqa: BLE001 - no case open: the row is not offered
        logger.debug('dense particle case probe failed; the fraction row is hidden', exc_info=True)
        dense = False
    self._solutionControlsGroup.layout().setRowVisible(fraction, dense)
    try:
        family = _mrmp_family(self)   # the selected region's family
    except Exception:                                    # noqa: BLE001 - no solver family yet: the box is not offered
        family = ''
    self._mules.previousCorrection.setVisible(family in _rules.PREVIOUS_CORRECTION_MODULES)
    _pf5Gate(self)
    return result


_load_pf15.__wrapped__ = _load_before_pf15
NumericalConditionsPage._load = _load_pf15


# ---- GW.7 PF-26 (2026-12-11): the fvDOM rays' relaxation factor, last row of Under-Relaxation Factors ----
class _RadiationFactorControl:
    """relaxationFactors.equations "ILambda.*", shown for the fvDOM radiation model only (P1 never relaxes G)."""

    def __init__(self, page):
        from PySide6.QtGui import QDoubleValidator
        from PySide6.QtWidgets import QLabel, QLineEdit
        group = page._ui.underRelaxationFactors
        self._group = group
        self._shown = False
        self._connected = False
        self.label = QLabel(page.tr('Radiation intensity'), group)
        self.edit = QLineEdit(group)
        self.edit.setObjectName('underRelaxationFactorRadiation')
        validator = QDoubleValidator(0.0, 1.0, 12, self.edit)
        validator.setNotation(QDoubleValidator.Notation.ScientificNotation)
        self.edit.setValidator(validator)
        self.edit.setToolTip(page.tr(
            'Under-relaxation factor of the fvDOM radiation intensity equations (relaxationFactors "ILambda.*"), '
            'from 0 to 1. Empty writes no entry: the equations are not relaxed.'))
        grid = group.layout()
        _row, column, _rows, columns = grid.getItemPosition(grid.indexOf(page._ui.underRelaxationFactorSpecies))
        row = grid.rowCount()
        grid.addWidget(self.label, row, 0, 1, 1)
        grid.addWidget(self.edit, row, column, 1, columns)
        self._apply()

    def _apply(self, *_):
        self.label.setVisible(self._shown and self._group.isChecked())
        self.edit.setVisible(self._shown and self._group.isChecked())

    def load(self, db):
        if not self._connected:     # the collapse toggle shows every child: keep the row hidden without fvDOM
            self._group.toggled.connect(self._apply)
            self._connected = True
        xpath = NumericalDB.NUMERICAL_CONDITIONS_XPATH + '/underRelaxationFactors/radiation'
        self.edit.setText((db.getValue(xpath) or '').strip() if db.exists(xpath) else '')
        self._shown = ModelsDB.getRadiationModel(db) == RadiationModel.FVDOM
        self._apply()


_extras_init_before_pf26 = _SolutionExtras.__init__
_extras_load_before_pf26 = _SolutionExtras.load
_extras_reset_before_pf26 = _SolutionExtras.reset


def _extras_init_pf26(self, page):
    _extras_init_before_pf26(self, page)
    page._radiationFactor = _RadiationFactorControl(page)


def _extras_load_pf26(self, db):
    result = _extras_load_before_pf26(self, db)
    self._page._radiationFactor.load(db)
    return result


def _extras_reset_pf26(self):
    result = _extras_reset_before_pf26(self)
    self._page._radiationFactor.edit.setText('')
    return result


for _pf26Name, _pf26Fn, _pf26Old in (('__init__', _extras_init_pf26, _extras_init_before_pf26),
                                     ('load', _extras_load_pf26, _extras_load_before_pf26),
                                     ('reset', _extras_reset_pf26, _extras_reset_before_pf26)):
    _pf26Fn.__wrapped__ = _pf26Old
    setattr(_SolutionExtras, _pf26Name, _pf26Fn)


# ---- FF-1114c (R11.14 lane C, 2026-12-15): the run stop of a solidDisplacement case ------------------------------
# A row "Displacement (D)" in Convergence Criteria, shown only for a structural (solidDisplacement) case: written as
# PIMPLE { residualControl { D <tol>; } }, which ends the run once D's initial residual is below it
# (pimpleSingleRegionControl.C:106-113, convergenceControl.C:109-129; one value per field,
# singleRegionConvergenceControl.C:41-75). v13 has no default: empty writes nothing. It is not the Stress Analysis
# "Corrector Tolerance", the PIMPLE `D` key that only ends the correctors of one step early (solidDisplacement.C:59);
# both labels now say which is which. A structural region of a multi-region case states its own in the per-region
# group (numerics.structural_region residualControlD). Built inside _SolutionExtras.__init__ so the row is counted
# before the convergence-group trim in _load; appended so no cited line moves.
_RUN_STOP_D_TIP = ('Ends the run when the displacement residual (initial residual of D) falls below this value '
                   '(PIMPLE residualControl D). Empty: no run stop on D, the run reaches its end time. Not the '
                   'Corrector Tolerance of Stress Analysis, which only ends the correctors of one step.')
_CORRECTOR_TOLERANCE_LABEL = 'Corrector Tolerance (D, per step)'
_CORRECTOR_TOLERANCE_TIP = ('Tolerance of the displacement correctors within one step (PIMPLE D): the correctors of '
                            'a step stop once the D residual is below it. 0 runs every corrector, which is '
                            "OpenFOAM's own default. It does not end the run: that is Convergence Criteria > "
                            'Displacement (D).')


class _DisplacementRunStopControl:
    LEAF = 'D'

    def __init__(self, page):
        from PySide6.QtGui import QDoubleValidator
        from PySide6.QtWidgets import QLabel, QLineEdit
        self._page = page
        group = page._ui.convergenceCriteria
        self.label = QLabel(page.tr('Displacement (D), run stop'), group)
        self.label.setObjectName('displacementResidualLabel')
        self.edit = QLineEdit(group)
        self.edit.setObjectName('displacementResidual')
        validator = QDoubleValidator(0.0, 1.0e300, 12, self.edit)
        validator.setNotation(QDoubleValidator.Notation.ScientificNotation)
        self.edit.setValidator(validator)
        self.edit.setToolTip(page.tr(_RUN_STOP_D_TIP))
        grid = group.layout()
        box = getattr(getattr(page, '_transientCriteria', None), 'box', None)
        if box is not None:   # keep "Use Criteria in Transient Run" the last row
            grid.removeWidget(box)
        row = grid.rowCount()
        grid.addWidget(self.label, row, 0, 1, 1)
        grid.addWidget(self.edit, row, 1, 1, 1)
        if box is not None:
            grid.addWidget(box, row + 1, 0, 1, 3)
        self._connected = False
        self._show(False)

    def _show(self, shown):
        self.label.setVisible(shown)
        self.edit.setVisible(shown)

    def _applyVisibility(self, *_):
        try:
            structural = bool(self._page._isStructuralSolidCase())
        except Exception:
            structural = False
        self._show(structural and self._page._ui.convergenceCriteria.isChecked())

    def load(self, db):
        if not self._connected:
            # the collapse toggle shows every child; keep this row hidden for a fluid case
            self._page._ui.convergenceCriteria.toggled.connect(self._applyVisibility)
            self._connected = True
        try:
            xpath = NumericalDB.CONVERGENCE_CRITERIA_XPATH + '/' + self.LEAF
            self.edit.setText(str(db.getValue(xpath) or '').strip() if db.exists(xpath) else '')
        except Exception:
            self.edit.setText('')
        self._applyVisibility()

    def reset(self):
        self.edit.setText('')


def _ff1114c_relabel_corrector_tolerance(page):
    form = page._structuralCorrectorTolerance.parentWidget().layout()
    label = form.labelForField(page._structuralCorrectorTolerance) if hasattr(form, 'labelForField') else None
    if label is not None:
        label.setText(page.tr(_CORRECTOR_TOLERANCE_LABEL))
    page._structuralCorrectorTolerance.setToolTip(page.tr(_CORRECTOR_TOLERANCE_TIP))


_extras_init_before_ff1114c = _SolutionExtras.__init__
_extras_load_before_ff1114c = _SolutionExtras.load
_extras_reset_before_ff1114c = _SolutionExtras.reset


def _extras_init_ff1114c(self, page):
    _extras_init_before_ff1114c(self, page)
    page._displacementRunStop = _DisplacementRunStopControl(page)


def _extras_load_ff1114c(self, db):
    result = _extras_load_before_ff1114c(self, db)
    control = getattr(self._page, '_displacementRunStop', None)
    if control is not None:
        control.load(db)
    try:
        _ff1114c_relabel_corrector_tolerance(self._page)
    except Exception:                                    # noqa: BLE001 - built later than the extras on a fresh page
        logger.debug('FF-1114c corrector tolerance label not set', exc_info=True)
    return result


def _extras_reset_ff1114c(self):
    result = _extras_reset_before_ff1114c(self)
    control = getattr(self._page, '_displacementRunStop', None)
    if control is not None:
        control.reset()
    return result


for _ff1114cName, _ff1114cFn, _ff1114cOld in (('__init__', _extras_init_ff1114c, _extras_init_before_ff1114c),
                                              ('load', _extras_load_ff1114c, _extras_load_before_ff1114c),
                                              ('reset', _extras_reset_ff1114c, _extras_reset_before_ff1114c)):
    _ff1114cFn.__wrapped__ = _ff1114cOld
    setattr(_SolutionExtras, _ff1114cName, _ff1114cFn)

# the per-region group (FF-0769): the same two rows, labelled the same way
_FF0769_NUMBERS = tuple(
    (key, name, _CORRECTOR_TOLERANCE_LABEL, _CORRECTOR_TOLERANCE_TIP) if key == 'correctorTolerance'
    else (key, name, label, tip) for key, name, label, tip in _FF0769_NUMBERS) + (
    ('residualControlD', 'regionResidualControlD', 'Displacement (D), run stop', _RUN_STOP_D_TIP),)


# a case whose only criterion is D reopens with the group ticked (R2-fix A reads every fluid criterion 0 as "off")
_all_criteria_zero_before_ff1114c = _all_criteria_zero


def _all_criteria_zero(ui) -> bool:  # noqa: F811
    from PySide6.QtWidgets import QLineEdit
    group = getattr(ui, 'convergenceCriteria', None)
    edit = group.findChild(QLineEdit, 'displacementResidual') if group is not None else None
    if edit is not None:
        try:
            if float(edit.text().strip() or 0) != 0.0:
                return False
        except ValueError:
            return False
    return _all_criteria_zero_before_ff1114c(ui)


_all_criteria_zero.__wrapped__ = _all_criteria_zero_before_ff1114c


def _momentumPredictorDefault(db):
    """FF-1117b: an absent useMomentumPredictor is the region module's v13 default (multiphaseEuler.C:53 false, else true)."""
    from foamflow.commands.numerics.conditions_rules import _momentum_predictor_default
    return _momentum_predictor_default(db)


# ---- FF-1119a/b (R11.17 v1, owner YES 2026-12-16, relaxation option A). End of file: no line above moves. ---------
# A transient (PIMPLE) case shows the factors it states (numericalConditions/transientRelaxationFactors) and a blank
# "not set (v13: no relaxation)" for the others; every factor stays editable and a typed one is saved, written and
# reloaded. A steady (SIMPLE) case shows its stored factors (0.3/0.7/0.9 by default) as before. v13 relaxes only what
# fvSolution names (solution.C:142-143, :247-268).
_TRANSIENT_FACTOR_TIP = ('Transient case: blank = not set (factor 1, no relaxation). With no factor set the case '
                         'writes equations ".*" 1, as most v13 transient tutorials do; a factor from 0 to 1 is '
                         'written as entered, and its blank Final twin as 1.')


def _ff1119aShowFactors(page):
    from foamflow.commands.numerics.conditions_rules import URF, transient_factor_texts
    from foamflow.coredb.numerical_db import NOT_SET_TEXT
    texts = transient_factor_texts()
    transient = texts is not None
    for control, leaf, _label in URF:
        edit = getattr(page._ui, control, None)
        if edit is None:
            continue
        tips = getattr(page, '_ff1119aTips', None)
        if tips is None:
            tips = page._ff1119aTips = {}
        tips.setdefault(control, edit.toolTip())
        if transient:
            edit.setText(texts.get(control, ''))
            edit.setPlaceholderText(page.tr(NOT_SET_TEXT))
            edit.setToolTip(f'{tips[control]}\n{page.tr(_TRANSIENT_FACTOR_TIP)}'.strip())
        else:
            edit.setPlaceholderText('')
            edit.setToolTip(tips[control])


_load_before_ff1119a = NumericalConditionsPage._load


def _load_ff1119a(self, *args, **kwargs):
    result = _load_before_ff1119a(self, *args, **kwargs)
    try:
        _ff1119aShowFactors(self)
    except Exception:  # noqa: BLE001 - no project open: the controls as the load left them
        logger.debug('FF-1119a transient relaxation factors not shown', exc_info=True)
    return result


_load_ff1119a.__wrapped__ = _load_before_ff1119a
NumericalConditionsPage._load = _load_ff1119a


def _mpValue(db, xpath, fallback):
    """1.1.2: a region's multiphase numerics, or the new-region default while the case has no region yet
    (no mesh, or an import still loading); the load no longer fails on the missing element."""
    try:
        return db.getValue(xpath)
    except LookupError:
        return fallback
