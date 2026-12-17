#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

import qasync

from foamflow.commands.boundary import _bsteps, pressure_outlet as _po
from widgets.async_message_box import AsyncMessageBox

from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.services.region.region_service import RegionService
from foamflow.base.material.material import Phase, DensitySpecification, SpecificHeatSpecification
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB

from foamflow.view.widgets.resizable_dialog import ResizableDialog; from foamflow.view.widgets.layout_items import releaseItemWrappers
from .pressure_outlet_dialog_ui import Ui_PressureOutletDialog

logger = logging.getLogger(__name__)
from .conditional_widget_helper import ConditionalWidgetHelper


class PressureOutletDialog(ResizableDialog):
    RELATIVE_XPATH = '/pressureOutlet'

    def preferredSize(self):
        from .bc_dialog_base import scrollPreferredSize
        return scrollPreferredSize(self, self._bodyScroll)

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_PressureOutletDialog()
        self._ui.setupUi(self); releaseItemWrappers(self._ui.formLayout_5)   # its widgets move later (layout_items.py)
        self._ui.pressureSpecification.setItemData(0, 'totalPressure')
        self._ui.pressureSpecification.setItemData(1, 'staticPressure')
        self._ui.backflowTemperatureSpecification.setItemData(0, 'totalTemperature')
        self._ui.backflowTemperatureSpecification.setItemData(1, 'staticTemperature')
        # A third form for an OPEN far-field boundary: the stagnation
        # temperature holds in both directions rather than only on inflow, so
        # the patch does not switch condition with the local flux sign.
        # LadenburgJet60psi's freestream is written this way.
        self._ui.backflowTemperatureSpecification.addItem(
            self.tr('Total (imposed both ways)'), 'totalTemperatureImposed')

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(500, 400)

        # P1-E: Programmatic QScrollArea wrapping
        from PySide6.QtWidgets import QScrollArea
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        self.layout().removeWidget(self._ui.dialogContents)
        scroll.setWidget(self._ui.dialogContents)
        self.layout().insertWidget(0, scroll)
        self._bodyScroll = scroll

        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.totalPressure, 'pressure', self.tr('Total Pressure'), xpath=self._xpath + '/pressure/totalPressure')
        apply_numeric_validator_with_feedback(self._ui.staticPressure, 'pressure', self.tr('Static Pressure'), xpath=self._xpath + '/pressure/staticPressure')
        apply_numeric_validator_with_feedback(self._ui.backflowTotalTemperature, 'temperature', self.tr('Backflow Total Temperature'), xpath=self._xpath + '/temperature/totalTemperature')
        apply_numeric_validator_with_feedback(self._ui.backflowStaticTemperature, 'temperature', self.tr('Backflow Static Temperature'), xpath=self._xpath + '/temperature/staticTemperature')

        # Outlet pressure-form picker. Optional; p_rgh takes prghTotalHydrostatic-
        # Pressure / prghEntrainmentPressure, and Entrainment on a non-buoyant
        # case gives p entrainmentPressure, p0 = the outlet pressure (GG-460).
        from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox, QLineEdit
        self._prghGroup = QGroupBox(self.tr('Outlet Pressure Form'))
        _pf = QFormLayout(self._prghGroup)
        self._prghFormCombo = QComboBox()
        # Named so it can be driven like any other control. Without an object
        # name the form could be set only by editing the project file.
        self._prghFormCombo.setObjectName('prghForm')
        self._prghFormCombo.addItem(self.tr('Automatic'), '')
        # prghTotalPressure — verified registered in OpenFOAM 13 via
        # makePrghPatchScalarField(totalPressure, prghTotalPressure). The writer
        # has honoured this form for some time; the combo never offered it, so
        # an atmosphere-vented p_rgh outlet fell back to the single-phase
        # totalPressure, which omits the hydrostatic rho*g*h term.
        self._prghFormCombo.addItem(
            self.tr('Total pressure (prghTotalPressure)'), 'total')
        self._prghFormCombo.addItem(self.tr('Total hydrostatic'), 'totalHydrostatic')
        self._prghFormCombo.addItem(self.tr('Entrainment'), 'entrainment')
        self._prghEntrainmentP0 = QLineEdit('1e5')
        self._prghEntrainmentP0.setObjectName('prghEntrainmentP0')
        self._prghEntrainmentP0.setToolTip(self.tr('p0 for prghEntrainmentPressure (Pa). A non-buoyant p entrainmentPressure takes the outlet pressure instead.'))
        _pf.addRow(self.tr('Form'), self._prghFormCombo)
        _pf.addRow(self.tr('Entrainment p0 [Pa]'), self._prghEntrainmentP0)
        self._buildOutletFormCoeffs(_pf)  # step E: GAP-V03-4/43/46/52/53
        self._ui.dialogContents.layout().addWidget(self._prghGroup)

        # FA-A11-4 / FA-RF-007 / FA-RF2-6: the writer forms that had no control (p.py _constructPressureOutletP,
        # t.py / alpha.py fixedInletValues). Empty / unchecked = the default outlet forms.
        from PySide6.QtWidgets import QCheckBox
        self._specialGroup = QGroupBox(self.tr('Special Outlet Forms'))
        _sf = QFormLayout(self._specialGroup)
        self._fixedInletValues = QCheckBox(self.tr('Fixed inflow values (pure inflow, no backflow form)'))
        self._fixedInletValues.setObjectName('fixedInletValues')
        _sf.addRow(self._fixedInletValues)
        self._totalPressureProfile = QComboBox()
        self._totalPressureProfile.setObjectName('totalPressureProfile')
        self._totalPressureProfile.addItem(self.tr('Constant'), '')
        self._totalPressureProfile.addItem(self.tr('Temporal distribution'), 'temporalDistribution')
        _sf.addRow(self.tr('Total pressure profile'), self._totalPressureProfile)
        self._totalPressureTemporal = QLineEdit()
        self._totalPressureTemporal.setObjectName('totalPressureTemporal')
        self._totalPressureTemporal.setToolTip(self.tr('time:pressure [Pa] pairs, e.g. 0:0; 1:100 (uniformTotalPressure p0 table)'))
        _sf.addRow(self.tr('Total pressure table'), self._totalPressureTemporal)
        self._fixedMeanValue = QLineEdit()
        self._fixedMeanValue.setObjectName('fixedMeanValue')
        self._fixedMeanValue.setToolTip(self.tr('Mean pressure of the fixedMean outlet (empty = off)'))
        _sf.addRow(self.tr('Fixed mean pressure'), self._fixedMeanValue)
        self._entrainmentP0 = QLineEdit()
        self._entrainmentP0.setObjectName('entrainmentP0')
        self._entrainmentP0.setToolTip(self.tr('p0 of the entrainment outlet for p and p_rgh (empty = off)'))
        _sf.addRow(self.tr('Entrainment outlet p0'), self._entrainmentP0)
        self._ui.dialogContents.layout().addWidget(self._specialGroup)

        # GG-012: far-field relaxation of the non-reflecting pressure
        # (waveTransmissive). v13 advectiveFvPatchField.C:67-80 reads lInf and,
        # when it is given, requires fieldInf (forwardStep 1 / 3, nacaAirfoil
        # 1e5 / 1). Blank lInf writes neither, the plain waveTransmissive.
        self._farFieldGroup = QGroupBox(self.tr('Non-Reflecting Far Field'))
        self._farFieldGroup.setObjectName('nonReflectingFarField')
        _ff = QFormLayout(self._farFieldGroup)
        self._fieldInf = QLineEdit()
        self._fieldInf.setObjectName('fieldInf')
        self._fieldInf.setToolTip(self.tr(
            'Far-field pressure the boundary relaxes toward (fieldInf), as written in the '
            'p file. Needed together with the relaxation length.'))
        self._lInf = QLineEdit()
        self._lInf.setObjectName('lInf')
        self._lInf.setPlaceholderText(self.tr('off'))
        self._lInf.setToolTip(self.tr(
            'Relaxation length (lInf) [m]. Blank keeps the plain waveTransmissive condition.'))
        _buildWaveGammaRow(self, _ff); _ff.addRow(self.tr('Far-field pressure (fieldInf)'), self._fieldInf)
        _ff.addRow(self.tr('Relaxation length (lInf) [m]'), self._lInf)
        self._ui.dialogContents.layout().addWidget(self._farFieldGroup)

        # Outflow field treatment.
        #
        # Its own group, NOT rows inside "Calculate Backflow": that group is
        # checkable, and both of these OVERRIDE it (backflowTurbulence 'true'
        # turns turbulence backflow on even when the box is clear). Nesting them
        # under the checkbox would gate a setting whose whole purpose is to
        # escape it.
        #
        # `backflowTurbulence` already existed in the schema and in the k/omega/
        # epsilon writers but had no control anywhere in the GUI, so it was
        # reachable only by editing the project file. It is exposed here beside
        # the velocity treatment it belongs with.
        self._outflowGroup = QGroupBox(self.tr('Outflow Field Treatment'))
        self._outflowGroup.setObjectName('outflowFieldTreatment')
        _of = QFormLayout(self._outflowGroup)
        self._backflowVelocityCombo = QComboBox()
        self._backflowVelocityCombo.setObjectName('backflowVelocity')
        self._backflowVelocityCombo.addItem(
            self.tr('Backflow-limited (pressureInletOutletVelocity)'), '')
        self._backflowVelocityCombo.addItem(
            self.tr('Zero gradient'), 'zeroGradient')
        # The middle option. Across the v13 corpus an outlet velocity is
        # zeroGradient 225 times, pressureInletOutletVelocity 62 and inletOutlet
        # 21 — so all three are in real use, and offering only the outer two
        # left motorBikeSteady (which asks for inletOutlet) unreachable either
        # way. inletOutlet clamps to a stated inletValue on reverse flow without
        # pressureInletOutletVelocity's tangential treatment.
        self._backflowVelocityCombo.addItem(
            self.tr('Inlet-outlet'), 'inletOutlet')
        # A fourth form that is about consistency rather than backflow: it
        # extrapolates the tangential velocity and takes the NORMAL component
        # straight from the solved flux, so the patch velocity and phi agree
        # exactly instead of being reconciled by the pressure equation.
        self._backflowVelocityCombo.addItem(
            self.tr('From the flux (fluxCorrectedVelocity)'), 'fluxCorrected')
        self._backflowVelocityCombo.setToolTip(self.tr(
            'Velocity at the outflow. The two agree while flow leaves the '
            'patch; on reverse flow the backflow-limited form clamps to its '
            'inlet value while zero gradient extrapolates.'))
        _of.addRow(self.tr('Velocity'), self._backflowVelocityCombo)
        # GG-440: the reverse-flow velocity the Inlet-outlet form clamps to
        # (u.py reads pressureOutlet/backflowVelocityValue; empty = (0 0 0)); GG-245: also pIOV tangentialVelocity.
        # nacaAirfoil's OUTL2 states the free stream, (600 148.16 0).
        self._backflowVelocityValue = QLineEdit()
        self._backflowVelocityValue.setObjectName('backflowVelocityValue')
        self._backflowVelocityValue.setPlaceholderText('0 0 0')
        _of.addRow(self.tr('Backflow Velocity (x y z)'), self._backflowVelocityValue)
        # GG-245: pressureInletOutletVelocity tangentialVelocity, a Function1
        # (pressureInletOutletVelocityFvPatchVectorField.C:50-55). DTCHull /
        # planingHull state $internalField; three components also work. Blank
        # falls back to the Backflow Velocity edit above.
        self._tangentialVelocity = QLineEdit()
        self._tangentialVelocity.setObjectName('tangentialVelocity')
        self._tangentialVelocity.setPlaceholderText(self.tr('e.g. $internalField or -1.668 0 0'))
        self._tangentialVelocity.setToolTip(self.tr(
            'Tangential velocity of the backflow-limited form (a Function1: three components, '
            '$internalField, ...). Blank uses the Backflow Velocity above when it is set.'))
        _of.addRow(self.tr('Tangential Velocity'), self._tangentialVelocity)

        # The velocity the patch STARTS from. pressureInletOutletVelocity
        # derives the patch every step, but the stated value is what the initial
        # flux is built from. Blank keeps the region's initial velocity, which is
        # what 73 of the 115 corpus patches state ($internalField); the other 42
        # pin it to zero (DTCHull's atmosphere, waterChannel's) and nothing in
        # the setup distinguishes the two.
        self._velocitySeed = QLineEdit()
        self._velocitySeed.setObjectName('velocitySeed')
        self._velocitySeed.setPlaceholderText(self.tr('region initial velocity'))
        self._velocitySeed.setToolTip(self.tr(
            'Starting velocity for this patch, as three components (e.g. "0 0 0"). '
            'Leave blank to use the region initial velocity.'))
        _of.addRow(self.tr('Initial Velocity (x y z) [m/s]'), self._velocitySeed)

        self._backflowNutCombo = QComboBox()
        self._backflowNutCombo.setObjectName('backflowNut')
        self._backflowNutCombo.addItem(self.tr('Follow Calculate Backflow'), '')
        self._backflowNutCombo.addItem(self.tr('Solver-calculated'), 'calculated')
        self._backflowNutCombo.addItem(self.tr('Zero gradient'), 'zeroGradient')
        self._backflowNutCombo.addItem(self.tr('Inlet-outlet'), 'inletOutlet')
        self._backflowNutCombo.setToolTip(self.tr(
            'Eddy viscosity at the outflow. Following the switch gives the '
            'derived form — calculated with backflow on, zero gradient without '
            '— which is what most cases write; inlet-outlet clamps nut to the '
            'interior value on reverse flow instead.'))
        _of.addRow(self.tr('Turbulent Viscosity'), self._backflowNutCombo)

        self._backflowTurbulenceCombo = QComboBox()
        self._backflowTurbulenceCombo.setObjectName('backflowTurbulence')
        self._backflowTurbulenceCombo.addItem(
            self.tr('Follow Calculate Backflow'), '')
        self._backflowTurbulenceCombo.addItem(self.tr('Backflow value'), 'true')
        self._backflowTurbulenceCombo.addItem(self.tr('Zero gradient'), 'false')
        self._backflowTurbulenceCombo.setToolTip(self.tr(
            'k / epsilon / omega at the outflow, independently of the '
            'Calculate Backflow switch above.'))
        _of.addRow(self.tr('Turbulence'), self._backflowTurbulenceCombo)

        # Temperature and volume fraction get the same escape hatch. Without
        # them "Calculate Backflow" is a single switch for every field on the
        # patch, and several tutorials mix the forms — fluidisedBed's outlet is
        # inletOutlet for T.air but zeroGradient for alpha and the rest — so the
        # switch could only ever describe part of such a patch.
        self._backflowTemperatureCombo = QComboBox()
        self._backflowTemperatureCombo.setObjectName('backflowTemperature')
        self._backflowTemperatureCombo.addItem(
            self.tr('Follow Calculate Backflow'), '')
        self._backflowTemperatureCombo.addItem(self.tr('Backflow value'), 'true')
        self._backflowTemperatureCombo.addItem(self.tr('Zero gradient'), 'false')
        self._backflowTemperatureCombo.addItem(  # GAP-V03-24
            self.tr('Fixed backflow value both ways (fixedValueInletOutlet)'), 'fixedValueInletOutlet')
        self._backflowTemperatureCombo.setToolTip(self.tr(
            'Temperature at the outflow, independently of the Calculate '
            'Backflow switch above. The backflow VALUE is set separately.'))
        _of.addRow(self.tr('Temperature'), self._backflowTemperatureCombo)

        self._backflowVolumeFractionCombo = QComboBox()
        self._backflowVolumeFractionCombo.setObjectName('backflowVolumeFraction')
        self._backflowVolumeFractionCombo.addItem(
            self.tr('Follow Calculate Backflow'), '')
        self._backflowVolumeFractionCombo.addItem(self.tr('Backflow value'), 'true')
        self._backflowVolumeFractionCombo.addItem(self.tr('Zero gradient'), 'false')
        # A free-surface outlet that lets the interface height float
        # (DTCHullWave, planingHullW3): clamps alpha into [0,1] and passes
        # the flux. The open-channel outlet always produced it; a pressure
        # outlet had no way to ask.
        self._backflowVolumeFractionCombo.addItem(
            self.tr('Variable height flow rate'), 'variableHeightFlowRate')
        self._backflowVolumeFractionCombo.setToolTip(self.tr(
            'Phase volume fractions at the outflow, independently of the '
            'Calculate Backflow switch above.'))
        _of.addRow(self.tr('Volume Fraction'), self._backflowVolumeFractionCombo)
        self._ui.dialogContents.layout().addWidget(self._outflowGroup)

        self._turbulenceWidget = None
        self._volumeFractionWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None

        layout = self._ui.calculateBackflow.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, layout)
        self._volumeFractionWidget = ConditionalWidgetHelper.volumeFractionWidget(rname, layout)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)

        mid = RegionDB.getMaterial(rname)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(mid, layout)

        # Per-phase outlet temperature. Sits with the other per-phase content in
        # the backflow block, and hides itself when the case is single-phase or
        # isothermal.
        from foamflow.view.widgets.phase_temperature_treatment_widget import (
            PhaseTemperatureTreatmentWidget)
        self._phaseTemperatureWidget = PhaseTemperatureTreatmentWidget(rname, self._xpath)
        if self._phaseTemperatureWidget.on():
            # FA-A37-4: the writer applies these whether or not backflow is calculated (t.py:369-432)
            _of.addRow(self._phaseTemperatureWidget)

        # FA-A05-6: no alpha field without phases; prghEntrainmentPressure exists only for p_rgh
        if not self._volumeFractionWidget.on():
            self._backflowVolumeFractionCombo.hide()
            _vfLabel = _of.labelForField(self._backflowVolumeFractionCombo)
            if _vfLabel is not None:
                _vfLabel.hide()
        from foamflow.openfoam.solver import usePrgh
        if not usePrgh():
            self._prghEntrainmentP0.hide()
            _p0Label = _pf.labelForField(self._prghEntrainmentP0)
            if _p0Label is not None:
                _p0Label.hide()

        db = coredb.CoreDB()
        xpath = MaterialDB.getXPath(mid)
        if (not ModelsDB.isEnergyModelOn()
                or MaterialDB.getPhase(mid) == Phase.SOLID
                or DensitySpecification(db.getValue(xpath + '/density/specification')) != DensitySpecification.PERFECT_GAS
                or SpecificHeatSpecification(db.getValue(xpath + '/specificHeat/specification')) != SpecificHeatSpecification.CONSTANT):
            self._ui.NRB.hide()

            if not ModelsDB.isEnergyModelOn():
                if self._turbulenceWidget.on() or self._volumeFractionWidget.on() or self._scalarsWidget.on():
                    # Hides only the total temperature item when the energy model is turned off and some items are enabled.
                    self._ui.backflowTotalTemperatureWidget.hide()
                else:
                    # Hides the entire Backflow Calculation groupbox when the energy model is turned off and all items are disabled.
                    self._ui.calculateBackflow.hide()

        self._connectSignalsSlots()
        self._load()
        self._syncVolumeFractionEnabled()
        self._gateSolverDependentForms()
        self._gateStepEForms()

    @qasync.asyncSlot()
    async def _accept(self):
        #
        # Validation check for parameters
        #
        valid, msg = self._volumeFractionWidget.validate()
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return
        try:
            self._backflowVelocityValueText()
            self._farFieldTexts(); _checkWaveGamma(self, self._texts())  # FF-1119l
            self._outletFormCoeffValues()
        except ValueError as e:
            await AsyncMessageBox().warning(self, self.tr('Warning'), str(e))
            return

        if self._ui.calculateBackflow.isChecked():
            valid, msg = ConditionalWidgetHelper.validateWidgets(
                self._turbulenceWidget, self._scalarsWidget, self._speciesWidget)
            if not valid:
                await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                return
        elif self._turbulenceInUse():
            valid, msg = ConditionalWidgetHelper.validateWidgets(self._turbulenceWidget)
            if not valid:
                await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                return

        writer = None
        turbulence = None

        try:
            if self._ui.calculateBackflow.isChecked():
                writer = CoreDBWriter()

                if not self._turbulenceWidget.appendToWriter(writer):
                    return

                if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
                    return

                if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
                    return

                if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
                    return

                turbulence = self._turbulenceWidget.data()
            elif self._volumeFractionsInUse() or self._turbulenceInUse():
                # GG-153 / GG-680: "Backflow value" makes alpha (or k/epsilon/
                # omega) an inletOutlet with the switch clear, so those values
                # are saved on their own.
                writer = CoreDBWriter()
                if self._turbulenceInUse():
                    if not self._turbulenceWidget.appendToWriter(writer):
                        return
                    turbulence = self._turbulenceWidget.data()
                if self._volumeFractionsInUse():
                    if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
                        return

            # the rules of boundary.fields table pressureOutlet (commands/boundary/pressure_outlet.py):
            # the four numbers checked here, then the base element, the turbulence data, the batch
            # writer, the configuration count, the optional leaves and the per-phase temperature ...
            values = self._values()
            extras = _po.extras_steps(self._xpath, values, self._texts(),
                                      _po.call(self._phaseTemperatureWidget.appendToWriter))
            try:
                _bsteps.apply_now(_po.steps(self._xpath, values, writer, _po.turbulence_step(turbulence, self._bcid))
                                  + extras)
            except ValueException as e:
                raise ValueError(dbErrorToMessage(e)) from e
            finally:
                RegionService.reloadBoundary(self._bcid)
            # ... in ONE transaction (FF-0335): a bad total pressure table is refused while the extras
            # are built, before anything is written, so a refusal leaves the stored data unchanged.
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _load(self):
        db = coredb.CoreDB()
        xpath = self._xpath + self.RELATIVE_XPATH

        self._ui.pressureSpecification.setCurrentIndex(
            max(0, self._ui.pressureSpecification.findData(db.getValue(xpath + '/pressureSpecification'))))
        self._ui.totalPressure.setText(db.getValue(xpath + '/totalPressure'))
        self._ui.staticPressure.setText(db.getValue(xpath + '/staticPressure'))
        self._updatePressureInputs()

        self._ui.calculateBackflow.setChecked(db.getValue(xpath + '/calculatedBackflow') == "true")
        self._turbulenceWidget.load()
        self._ui.nonReflectingBoundary.setChecked(db.getValue(xpath + '/nonReflective') == 'true')

        if db.exists(xpath + '/prghForm'):
            idx = self._prghFormCombo.findData(db.getValue(xpath + '/prghForm'))
            if idx >= 0:
                self._prghFormCombo.setCurrentIndex(idx)
        if db.exists(xpath + '/prghEntrainmentP0'):
            self._prghEntrainmentP0.setText(db.getValue(xpath + '/prghEntrainmentP0'))
        self._loadOutletFormCoeffs(db, xpath)
        self._fixedInletValues.setChecked(
            db.exists(xpath + '/fixedInletValues') and db.getValue(xpath + '/fixedInletValues') == 'true')
        if db.exists(xpath + '/totalPressureProfile'):
            self._totalPressureProfile.setCurrentIndex(
                max(0, self._totalPressureProfile.findData(db.getValue(xpath + '/totalPressureProfile') or '')))
        for _tag, _edit in (('fixedMeanValue', self._fixedMeanValue), ('entrainmentP0', self._entrainmentP0)):
            if db.exists(xpath + '/' + _tag):
                _edit.setText(db.getValue(xpath + '/' + _tag) or '')
        if db.exists(xpath + '/totalPressureTemporal/t'):
            _tt = (db.getValue(xpath + '/totalPressureTemporal/t') or '').split()
            _tv = (db.getValue(xpath + '/totalPressureTemporal/v') or '').split()
            self._totalPressureTemporal.setText('; '.join(f'{a}:{b}' for a, b in zip(_tt, _tv)))
        if db.exists(xpath + '/velocitySeed'):
            self._velocitySeed.setText(db.getValue(xpath + '/velocitySeed') or '')
        if db.exists(xpath + '/backflowVelocityValue'):
            self._backflowVelocityValue.setText(db.getValue(xpath + '/backflowVelocityValue') or '')
        for _tag, _edit in (('fieldInf', self._fieldInf), ('lInf', self._lInf),
                            ('tangentialVelocity', self._tangentialVelocity)):
            if db.exists(xpath + '/' + _tag):
                _edit.setText(db.getValue(xpath + '/' + _tag) or '')
        if self._tangentialVelocity.text() == 'internalField':
            self._tangentialVelocity.setText('$internalField')
        _loadWaveGamma(self, db, xpath); self._phaseTemperatureWidget.load()
        for _tag, _combo in (('backflowVelocity', self._backflowVelocityCombo),
                             ('backflowNut', self._backflowNutCombo),
                             ('backflowTurbulence', self._backflowTurbulenceCombo),
                             ('backflowTemperature', self._backflowTemperatureCombo),
                             ('backflowVolumeFraction', self._backflowVolumeFractionCombo)):
            if db.exists(xpath + '/' + _tag):
                _idx = _combo.findData(db.getValue(xpath + '/' + _tag) or '')
                if _idx >= 0:
                    _combo.setCurrentIndex(_idx)
        self._ui.backflowTemperatureSpecification.setCurrentIndex(
            max(0, self._ui.backflowTemperatureSpecification.findData(
                db.getValue(xpath + '/backflowTemperatureSpecification'))))
        self._ui.backflowTotalTemperature.setText(db.getValue(xpath + '/backflowTotalTemperature'))
        self._ui.backflowStaticTemperature.setText(db.getValue(xpath + '/backflowStaticTemperature'))
        self._updateBackflowTemperatureInputs()
        self._volumeFractionWidget.load(self._xpath + '/volumeFractions')
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')

    def _connectSignalsSlots(self):
        self._ui.pressureSpecification.currentIndexChanged.connect(self._updatePressureInputs)
        self._ui.calculateBackflow.toggled.connect(self._syncVolumeFractionEnabled)
        self._ui.nonReflectingBoundary.toggled.connect(self._syncVolumeFractionEnabled)
        self._backflowVolumeFractionCombo.currentIndexChanged.connect(self._syncVolumeFractionEnabled)
        self._backflowTurbulenceCombo.currentIndexChanged.connect(self._syncVolumeFractionEnabled)
        self._backflowVelocityCombo.currentIndexChanged.connect(self._syncVolumeFractionEnabled)
        self._ui.backflowTemperatureSpecification.currentIndexChanged.connect(self._updateBackflowTemperatureInputs)
        self._ui.ok.clicked.connect(self._accept); self._waveGammaAuto.toggled.connect(self._syncWaveGamma)

    def _volumeFractionsInUse(self) -> bool:
        """The backflow fractions reach alpha: the switch is on, or the Volume
        Fraction treatment is "Backflow value" (alpha.py inletOutlet)."""
        return (self._ui.calculateBackflow.isChecked()
                or self._backflowVolumeFractionCombo.currentData() == 'true')

    def _syncVolumeFractionEnabled(self, *_):
        # The fractions sit in the checkable Calculate Backflow group, which
        # disables them when clear; keep them editable while they are in use.
        if self._volumeFractionWidget is not None and self._volumeFractionWidget.on():
            self._volumeFractionWidget.setEnabled(self._volumeFractionsInUse())
        if self._turbulenceWidget is not None and self._turbulenceWidget.on():
            self._turbulenceWidget.setEnabled(self._turbulenceInUse())
        self._backflowVelocityValue.setEnabled(
            self._backflowVelocityCombo.currentData() in ('inletOutlet', ''))  # GG-245: '' = tangentialVelocity
        self._tangentialVelocity.setEnabled(self._backflowVelocityCombo.currentData() == '')
        self._farFieldGroup.setEnabled(self._ui.nonReflectingBoundary.isChecked())

    def _tangentialVelocityStored(self) -> str:
        """The Tangential Velocity text as stored (``$internalField`` as the bare word)."""
        return _po.tangential_stored(self._tangentialVelocity.text())

    def _farFieldTexts(self):
        """GG-012: (fieldInf, lInf) as typed, checked as the rule checks them."""
        return _po.far_field_texts(self._fieldInf.text(), self._lInf.text(), self._texts())

    def _backflowVelocityValueText(self) -> str:
        """GG-440: three components, or empty for (0 0 0)."""
        return _po.backflow_velocity_text(self._backflowVelocityValue.text(), self._texts())

    def _texts(self):
        """The rule's refusal texts and labels, as this dialog words them."""
        return {'total_pressure': self.tr('Total Pressure'), 'static_pressure': self.tr('Static Pressure'),
                'backflow_total_temperature': self.tr('Backflow Total Temperature'),
                'backflow_static_temperature': self.tr('Backflow Static Temperature'),
                'far_field': self.tr('Far-field pressure'), 'relaxation': self.tr('Relaxation length'),
                'relaxation_negative': self.tr('Relaxation length must not be negative.'),
                'relaxation_alone': self.tr('The relaxation length needs a far-field pressure.'),
                'backflow_velocity': self.tr('Backflow Velocity'),
                'backflow_velocity_three': self.tr('Backflow Velocity needs three components (x y z).'),
                'coeff_vector': self.tr('{0}: three numbers are needed.'),
                'axis_zero': self.tr('The rotation axis must be non-zero.'),
                'coeff_number': self.tr('{0}: a number is needed.'), 'coeff_positive': self.tr('{0} must be positive.'),
                'gamma_one': self.tr('gamma must be greater than 1.'),
                'temporal': self.tr('Total pressure table: use time:pressure pairs separated by ";"')}

    def _values(self):
        """The form's values for the rule; the four numbers checked (PFloat), in the dialog's order."""
        texts = {'total_pressure': self._ui.totalPressure.text(), 'static_pressure': self._ui.staticPressure.text(),
                 'backflow_total_temperature': self._ui.backflowTotalTemperature.text(),
                 'backflow_static_temperature': self._ui.backflowStaticTemperature.text()}
        values = {'pressure_specification': self._pressureSpecification(),
                  'non_reflective': self._ui.nonReflectingBoundary.isChecked(),
                  'calculated_backflow': self._ui.calculateBackflow.isChecked(),
                  'backflow_temperature_specification': self._backflowTemperatureSpecification(),
                  **_po.number_values(texts, self._texts()),
                  'prgh_form': self._prghFormCombo.currentData() or '',
                  'prgh_entrainment_p0': self._prghEntrainmentP0.text(),
                  'backflow_turbulence': self._backflowTurbulenceCombo.currentData() or '',
                  'backflow_velocity': self._backflowVelocityCombo.currentData() or '',
                  'backflow_temperature': self._backflowTemperatureCombo.currentData() or '',
                  'backflow_volume_fraction': self._backflowVolumeFractionCombo.currentData() or '',
                  'velocity_seed': self._velocitySeed.text(),
                  'backflow_nut': self._backflowNutCombo.currentData() or '',
                  'fixed_inlet_values': self._fixedInletValues.isChecked(),
                  'total_pressure_profile': self._totalPressureProfile.currentData() or '',
                  'total_pressure_temporal': self._totalPressureTemporal.text(),
                  'fixed_mean_value': self._fixedMeanValue.text(), 'entrainment_p0': self._entrainmentP0.text(),
                  'backflow_velocity_value': self._backflowVelocityValue.text(),
                  'field_inf': self._fieldInf.text(), 'l_inf': self._lInf.text(),
                  'tangential_velocity': self._tangentialVelocity.text()}
        values.update({f'outlet_form_{leaf}': e.text() for leaf, e in self._formCoeffEdits.items()}); values.update(self._waveGammaValues())  # FF-1119l
        return values

    def _turbulenceInUse(self) -> bool:
        """GG-680: the backflow turbulence values reach k/epsilon/omega: the
        switch is on, or the Turbulence treatment is "Backflow value"."""
        return (self._ui.calculateBackflow.isChecked()
                or self._backflowTurbulenceCombo.currentData() == 'true')

    def _pressureSpecification(self):
        return self._ui.pressureSpecification.currentData() or 'totalPressure'

    def _updatePressureInputs(self):
        static = self._pressureSpecification() == 'staticPressure'
        self._ui.totalPressureWidget.setVisible(not static)
        self._ui.staticPressureWidget.setVisible(static)

    def _backflowTemperatureSpecification(self):
        return self._ui.backflowTemperatureSpecification.currentData() or 'totalTemperature'

    def _updateBackflowTemperatureInputs(self):
        static = self._backflowTemperatureSpecification() == 'staticTemperature'
        # The imposed form reads the same T0 field as the backflow form.
        self._ui.backflowTotalTemperatureWidget.setVisible(not static)
        self._ui.backflowStaticTemperatureWidget.setVisible(static)

    def _gateSolverDependentForms(self):
        """Grey out the two forms OpenFOAM v13 cannot run on this case.

        FF-P006 b9-2 F1/F2. The reason is the tooltip. A stored value the case
        cannot run is reset to the safe default, so OK clears it; the case
        writer refuses it independently (p.py).
        """
        from PySide6.QtCore import Qt
        from foamflow.openfoam.v13.bc_admissibility import (
            waveTransmissiveBlocker, totalHydrostaticBlocker)

        why = waveTransmissiveBlocker()
        if why:
            # FA-A05-9: an unavailable choice is hidden, not greyed out
            self._ui.nonReflectingBoundary.setChecked(False)
            self._ui.nonReflectingBoundary.hide()

        why = totalHydrostaticBlocker()
        idx = self._prghFormCombo.findData('totalHydrostatic')
        if why and idx >= 0:
            if self._prghFormCombo.currentIndex() == idx:
                self._prghFormCombo.setCurrentIndex(0)
            self._prghFormCombo.removeItem(idx)


# Step E (GAP-V03-4, 43, 46, 52, 53): further OpenFOAM 13 outlet forms in the Outlet
# Pressure Form combo, each with its coefficients shown only for that form. The writer
# is p.py _constructStepEOutletForm. Each form is offered only where v13 can run it.
_FORM_ROWS = _po.FORM_ROWS            # form -> the coefficient rows it reads
_COEFF_DEFAULTS = _po.COEFF_DEFAULTS
_VECTOR_COEFFS = _po.VECTOR_COEFFS


def _buildOutletFormCoeffs(self, form):
    from PySide6.QtWidgets import QLineEdit
    self._prghFormCombo.addItem(
        self.tr('Uniform-density hydrostatic (rhoRef, pRef)'), 'uniformDensityHydrostatic')
    self._prghFormCombo.addItem(
        self.tr('Fixed static pressure p, VoF (alphaFixedPressure)'), 'alphaFixedPressure')
    self._prghFormCombo.addItem(
        self.tr('Transonic entrainment (transonicEntrainmentPressure)'), 'transonicEntrainment')
    self._prghFormCombo.addItem(
        self.tr('Total pressure in a rotating frame (rotatingTotalPressure)'), 'rotatingTotal')
    self._prghFormCombo.addItem(
        self.tr('Fixed mean, zero gradient on backflow (fixedMeanOutletInlet)'), 'fixedMeanOutletInlet')
    self._prghFormCombo.addItem(  # GAP-V03-33
        self.tr('Fixed on outflow, zero gradient on backflow (outletInlet)'), 'outletInlet')
    labels = {
        'rhoRef': self.tr('Reference density rhoRef [kg/m3]'),
        'pRef': self.tr('Reference pressure pRef [Pa]'),
        'pRefPoint': self.tr('Reference point (x y z) [m] (empty = hRef)'),
        'gamma': self.tr('Ratio of specific heats gamma'),
        'Mb': self.tr('Blending Mach number Mb'),
        'origin': self.tr('Rotation origin (x y z) [m]'),
        'axis': self.tr('Rotation axis (x y z)'),
        'omegaRpm': self.tr('Rotation speed [rpm]'),
    }
    self._formCoeffEdits = {}
    self._formCoeffForm = form
    for leaf, default in _COEFF_DEFAULTS.items():
        e = QLineEdit(default)
        e.setObjectName('outletForm_' + leaf)
        self._formCoeffEdits[leaf] = e
        form.addRow(labels[leaf], e)
    self._prghFormCombo.currentIndexChanged.connect(self._syncOutletFormCoeffs)
    self._syncOutletFormCoeffs()


def _syncOutletFormCoeffs(self, *_):
    wanted = _FORM_ROWS.get(self._prghFormCombo.currentData() or '', ())
    for leaf, e in self._formCoeffEdits.items():
        self._formCoeffForm.setRowVisible(e, leaf in wanted)


def _outletFormCoeffValues(self):
    """{leaf: text} of the chosen form; ValueError naming what v13 would refuse."""
    return _po.form_coeff_values(self._prghFormCombo.currentData() or '',
                                 {leaf: e.text() for leaf, e in self._formCoeffEdits.items()}, self._texts())


def _loadOutletFormCoeffs(self, db, xpath):
    base = xpath + '/outletFormCoeffs/'
    for leaf, e in self._formCoeffEdits.items():
        if db.exists(base + leaf):
            e.setText(db.getValue(base + leaf) or '')
    self._syncOutletFormCoeffs()


def _stepEFormBlockers():
    """form -> reason it cannot run on this case (absent = offered); Total hydrostatic is removed apart."""
    return {form: why for form, why in _po.form_blockers().items() if form != 'totalHydrostatic'}


def _gateStepEForms(self):
    from PySide6.QtCore import Qt
    for form, why in _stepEFormBlockers().items():
        idx = self._prghFormCombo.findData(form)
        if idx < 0:
            continue
        if self._prghFormCombo.currentIndex() == idx:
            self._prghFormCombo.setCurrentIndex(0)
        item = self._prghFormCombo.model().item(idx)
        if item is not None:
            item.setEnabled(False)
        self._prghFormCombo.setItemData(idx, why, Qt.ToolTipRole)


PressureOutletDialog._buildOutletFormCoeffs = _buildOutletFormCoeffs
PressureOutletDialog._syncOutletFormCoeffs = _syncOutletFormCoeffs
PressureOutletDialog._outletFormCoeffValues = _outletFormCoeffValues
PressureOutletDialog._loadOutletFormCoeffs = _loadOutletFormCoeffs
PressureOutletDialog._gateStepEForms = _gateStepEForms


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# One code path (FF-0459): the OK runs the dialog's checks with its own texts, as before, then ONE
# writing operation, boundary.fields.set with the pressure outlet's values and the embedded parts
# as groups (turbulence, volume_fractions, scalars, species, phase_temperature), all or nothing.
# The former body stays for a store the operation does not take (no project open, or an input
# widget that answered with a store write: one_operation.GroupWriter). The v13 value rule: the
# Entrainment p0 starts blank (prghEntrainmentPressure reads p0 with no default,
# dynamicPressureFvPatchScalarField.C:124; was 1e5), and the OK shows the warnings the operation
# answers (a value v13 runs with whose physics breaks).
_acceptByStepsLocal = PressureOutletDialog._accept
_PressureOutletDialog_init_before_v13 = PressureOutletDialog.__init__


def _PressureOutletDialog_init_v13(self, *args, **kwargs):
    _PressureOutletDialog_init_before_v13(self, *args, **kwargs)
    db = coredb.CoreDB()
    if not db.exists(self._xpath + self.RELATIVE_XPATH + '/prghEntrainmentP0') \
            and self._prghEntrainmentP0.text() == '1e5':
        self._prghEntrainmentP0.setText(_po.P0_DEFAULT)


_PressureOutletDialog_init_v13.__wrapped__ = _PressureOutletDialog_init_before_v13
PressureOutletDialog.__init__ = _PressureOutletDialog_init_v13


@qasync.asyncSlot()
async def _acceptByOperation(self):
    import inspect
    from . import one_operation as _one
    if not _one.routable():
        return await inspect.unwrap(_acceptByStepsLocal)(self)

    valid, msg = self._volumeFractionWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return
    try:
        self._backflowVelocityValueText()
        self._farFieldTexts(); _checkWaveGamma(self)  # FF-1119l
        self._outletFormCoeffValues()
    except ValueError as e:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(e))
        return
    backflow = self._ui.calculateBackflow.isChecked()
    turbulence_on = backflow or self._turbulenceInUse()
    fractions_on = backflow or self._volumeFractionsInUse()
    widgets = (self._turbulenceWidget, self._scalarsWidget, self._speciesWidget) if backflow \
        else ((self._turbulenceWidget,) if turbulence_on else ())
    if widgets:
        valid, msg = ConditionalWidgetHelper.validateWidgets(*widgets)
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
            return

    try:
        queued = _one.GroupWriter(self._bcid)
        if turbulence_on and not self._turbulenceWidget.appendToWriter(CoreDBWriter()):   # its own checks only
            return
        if fractions_on and not await self._volumeFractionWidget.appendToWriter(queued,
                                                                                self._xpath + '/volumeFractions'):
            return
        if backflow:
            if not self._scalarsWidget.appendToWriter(queued, self._xpath + '/userDefinedScalars'):
                return
            if not await self._speciesWidget.appendToWriter(queued, self._xpath + '/species'):
                return
        self._phaseTemperatureWidget.appendToWriter(queued)     # queues its inputs call when on
        inputs = queued.groups()
        if inputs is None:
            return await inspect.unwrap(_acceptByStepsLocal)(self)
        if turbulence_on:
            self._turbulenceWidget.data()       # the k-omega widget's refusal raises here, as before
        values = _one.applicable(self._bcid, None, self._values())
        groups = {}
        for name, part in (('turbulence', _one.turbulence_values(self._turbulenceWidget) if turbulence_on else None),
                           ('volume_fractions', inputs.get('volume_fractions')),
                           ('scalars', inputs.get('scalars')),
                           ('species', inputs.get('species')),
                           ('phase_temperature', inputs.get('phase_temperature'))):
            if part:
                groups[name] = part
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return

    try:
        refused = _one.call('boundary.fields.set', self._bcid, values, groups)
    finally:
        RegionService.reloadBoundary(self._bcid)
    if refused:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(refused))
        return
    self.accept()
    await _one.show_warnings(self)


PressureOutletDialog._accept = PressureOutletDialog._acceptByOperation = _acceptByOperation


# The far-field relaxation refusals in the operation's words (pressure_outlet.TEXTS, citing v13).
_texts_before_v13 = PressureOutletDialog._texts


def _texts_v13(self):
    return {**_texts_before_v13(self), 'relaxation_negative': _po.TEXTS['relaxation_negative'],
            'relaxation_alone': _po.TEXTS['relaxation_alone']}


_texts_v13.__wrapped__ = _texts_before_v13
PressureOutletDialog._texts = _texts_v13


# ------------------------------------------------------- FF-H1361 (OD-x2, 2026-11-27; module tail)
# The potential free surface is an explicit Outlet Pressure Form (commands/boundary/pressure_outlet.py,
# v13/bc_admissibility.freeSurfaceBlocker): offered last, greyed with the reason where v13 cannot run it
# (_gateStepEForms reads form_blockers). The Automatic form writes the stated outlet pressure.
_buildOutletFormCoeffs_before_free_surface = PressureOutletDialog._buildOutletFormCoeffs


def _buildOutletFormCoeffsFreeSurface(self, form):
    _buildOutletFormCoeffs_before_free_surface(self, form)
    self._prghFormCombo.addItem(
        self.tr('Free surface (waveSurfacePressure)'), 'freeSurface')


_buildOutletFormCoeffsFreeSurface.__wrapped__ = _buildOutletFormCoeffs_before_free_surface
PressureOutletDialog._buildOutletFormCoeffs = _buildOutletFormCoeffsFreeSurface


# ------------------------------------------------------- GW.6 lane B (widget audit bc/15, owner 2026-12-07; module tail)
# Two tabs replace the 1277 px scroll: Pressure | Backflow. The Pressure tab holds the outlet pressure and its
# profile, with the outlet pressure form, the other forms and the non-reflecting far field in a closed Advanced
# section. The Backflow tab has the two switches on top, then one block per field, each treatment combo directly
# above the reverse-flow values it governs, and the initial velocity in a closed Advanced section. Controls are
# only MOVED (objectNames, load, save and the operation unchanged); visibility follows the same combo / check
# state the save path reads, and a hidden field keeps, loads and saves its value.
from PySide6.QtWidgets import (QTabWidget, QScrollArea, QWidget, QVBoxLayout, QGroupBox, QFormLayout,  # noqa: E402
                               QLabel)
from .bc_layout import AdvancedSection, mutedHint  # noqa: E402

_PressureOutletDialog_init_before_gw6 = PressureOutletDialog.__init__
_FRAMELESS = 'QGroupBox { border: none; margin: 0px; padding: 0px; }'


def _moveRow(form, field, target, label):
    """Take `field`'s row out of `form` (its old label dropped) and add it to `target` under `label`."""
    old = form.labelForField(field) if form is not None else None
    if form is not None:
        form.takeRow(field)
    if old is not None:
        old.hide()
        old.deleteLater()
    field.setVisible(True)
    target.addRow(label, field)


def _scrollPage(content):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.NoFrame)
    scroll.setWidget(content)
    return scroll


def _gw6Layout(self):
    ui = self._ui
    tr = self.tr
    outer = self.layout()
    # -- the body leaves its single scroll area
    self._bodyScroll.takeWidget()
    outer.removeWidget(self._bodyScroll)
    self._bodyScroll.hide()      # reused below as the Pressure tab's page (one scroll area, not a stale one)
    body = ui.dialogContents.layout()
    for w in (ui.pressure, ui.NRB, ui.calculateBackflow, self._prghGroup, self._specialGroup,
              self._farFieldGroup, self._outflowGroup):
        body.removeWidget(w)
    _sf = self._specialGroup.layout()
    _of = self._outflowGroup.layout()

    # ---------------- Pressure tab
    ui.pressure.setTitle(tr('Outlet Pressure'))
    ui.label_3.setText(tr('Pressure specification'))
    profileForm = QFormLayout()
    ui.verticalLayout_5.addLayout(profileForm)
    _moveRow(_sf, self._totalPressureProfile, profileForm, tr('Total pressure profile'))
    _moveRow(_sf, self._totalPressureTemporal, profileForm, tr('Total pressure table (time:pressure)'))
    self._gw6ProfileForm = profileForm
    body.insertWidget(0, ui.pressure)

    adv = AdvancedSection(ui.dialogContents, 'pressureAdvanced', tr('Advanced'))
    self._pressureAdvanced = adv
    self._prghGroup.setTitle(tr('Outlet Pressure Form'))
    _pf = self._prghGroup.layout()
    _p0Label = _pf.labelForField(self._prghEntrainmentP0)
    if _p0Label is not None:
        _p0Label.setText(tr('Entrainment p0 (p_rgh form) [Pa]'))
    adv.addWidget(self._prghGroup)
    _fixedInlet = self._fixedInletValues
    _sf.takeRow(_fixedInlet)
    self._specialGroup.setTitle(tr('Other Forms (empty = off)'))
    _fmLabel = _sf.labelForField(self._fixedMeanValue)
    if _fmLabel is not None:
        _fmLabel.setText(tr('Fixed mean pressure [Pa]'))
    _epLabel = _sf.labelForField(self._entrainmentP0)
    if _epLabel is not None:
        _epLabel.setText(tr('Entrainment p0 (totalPressure form) [Pa]'))
    adv.addWidget(self._specialGroup)
    nrb = QGroupBox(tr('Non-Reflecting Boundary'), adv.body())
    nrb.setObjectName('nonReflectingSection')
    _nv = QVBoxLayout(nrb)
    _nv.addWidget(ui.NRB)
    self._farFieldGroup.setTitle('')
    self._farFieldGroup.setFlat(True)
    self._farFieldGroup.setStyleSheet(_FRAMELESS)
    _nv.addWidget(self._farFieldGroup)
    adv.addWidget(nrb)
    self._gw6NrbSection = nrb
    body.insertWidget(1, adv)

    pressureTab = self._bodyScroll
    pressureTab.setWidgetResizable(True)
    pressureTab.setFrameShape(QScrollArea.NoFrame)
    pressureTab.setWidget(ui.dialogContents)
    pressureTab.setVisible(True)
    pressureTab.setObjectName('pressureTabScroll')

    # ---------------- Backflow tab
    back = QWidget()
    back.setObjectName('backflowContents')
    bv = QVBoxLayout(back)
    self._backflowContents = back
    # the two switches on top: the checkable group keeps its objectName and its checked state; its rows move
    # out into the per-field blocks, so it shows as the switch alone.
    cb = ui.calculateBackflow
    cb.setTitle(tr('Specify backflow properties'))
    cbLay = ui.verticalLayout_3
    moved = []
    while cbLay.count():
        item = cbLay.takeAt(0)
        if item.widget() is not None:
            moved.append(item.widget())
    cb.setFlat(True)
    cbHint = mutedHint(tr('When ticked, every field below takes its backflow values on reverse flow, unless its '
                          'own treatment says otherwise.'), cb, 'calculateBackflowHint')
    cbLay.addWidget(cbHint)
    bv.addWidget(cb)
    bv.addWidget(_fixedInlet)

    # Velocity
    vel = QGroupBox(tr('Velocity'), back)
    vel.setObjectName('backflowVelocityBlock')
    vf = QFormLayout(vel)
    _moveRow(_of, self._backflowVelocityCombo, vf, tr('Treatment'))
    _moveRow(_of, self._backflowVelocityValue, vf, tr('Backflow velocity (x y z) [m/s]'))
    _moveRow(_of, self._tangentialVelocity, vf, tr('Tangential velocity [m/s]'))
    self._gw6VelocityForm = vf
    bv.addWidget(vel)

    # Temperature
    tem = QGroupBox(tr('Temperature'), back)
    tem.setObjectName('backflowTemperatureBlock')
    tf = QFormLayout(tem)
    _moveRow(_of, self._backflowTemperatureCombo, tf, tr('Treatment'))
    ui.formLayout_5.takeRow(ui.backflowTemperatureSpecification)
    ui.label_5.hide()
    tf.addRow(tr('Backflow temperature specification'), ui.backflowTemperatureSpecification)
    tf.addRow(ui.backflowTotalTemperatureWidget)
    tf.addRow(ui.backflowStaticTemperatureWidget)
    if self._phaseTemperatureWidget.on():
        _of.takeRow(self._phaseTemperatureWidget)
        tf.addRow(self._phaseTemperatureWidget)
    self._gw6TemperatureForm = tf
    self._gw6TemperatureBlock = tem
    bv.addWidget(tem)

    # Turbulence: treatment, the backflow values, the nut treatment; one box (no three-level nesting)
    tur = QGroupBox(tr('Turbulence'), back)
    tur.setObjectName('backflowTurbulenceBlock')
    uf = QFormLayout(tur)
    _moveRow(_of, self._backflowTurbulenceCombo, uf, tr('Treatment'))
    tw = self._turbulenceWidget
    if isinstance(tw, QWidget):
        inner = getattr(getattr(tw, '_ui', None), 'groupBox', None)
        if isinstance(inner, QGroupBox):
            inner.setTitle('')
            inner.setFlat(True)
            inner.setStyleSheet(_FRAMELESS)
        uf.addRow(tw)
    _moveRow(_of, self._backflowNutCombo, uf, tr('Turbulent viscosity (nut) treatment'))
    self._gw6TurbulenceBlock = tur
    bv.addWidget(tur)

    # Volume fraction
    vfb = QGroupBox(tr('Volume Fraction'), back)
    vfb.setObjectName('backflowVolumeFractionBlock')
    ff = QFormLayout(vfb)
    _moveRow(_of, self._backflowVolumeFractionCombo, ff, tr('Treatment'))
    vfw = self._volumeFractionWidget
    if isinstance(vfw, QWidget) and vfw.on():
        vfw.setTitle(tr('Backflow volume fractions'))
        ff.addRow(vfw)
    self._gw6VolumeFractionBlock = vfb
    bv.addWidget(vfb)

    # User-defined scalars and species (their own groups), in the order they had
    self._gw6BackflowOthers = []
    for w in moved:
        if w in (ui.backflowTotalTemperatureWidget, ui.backflowStaticTemperatureWidget, tw, vfw):
            continue
        bv.addWidget(w)
        self._gw6BackflowOthers.append(w)

    badv = AdvancedSection(back, 'backflowAdvanced', tr('Advanced'))
    _moveRow(_of, self._velocitySeed, badv.form(), tr('Initial velocity (x y z) [m/s]'))
    self._backflowAdvanced = badv
    bv.addWidget(badv)
    bv.addStretch(1)
    self._outflowGroup.hide()            # emptied; kept for its objectName
    self._specialGroup.setVisible(True)
    backTab = _scrollPage(back)
    backTab.setObjectName('backflowTabScroll')

    tabs = QTabWidget(self)
    tabs.setObjectName('pressureOutletTabs')
    tabs.addTab(pressureTab, tr('Pressure'))
    tabs.addTab(backTab, tr('Backflow'))
    pressureTab.lower()     # the shown page is the first child again (re-housing the old scroll put it last)
    outer.insertWidget(0, tabs, 1)
    # long combo items (the v13 type names) no longer set the dialog width; the tabs are as wide as the
    # widest page needs, so neither page scrolls sideways
    from PySide6.QtWidgets import QComboBox, QStyle
    for combo in back.findChildren(QComboBox) + ui.dialogContents.findChildren(QComboBox):
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(22)
    extent = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
    tabs.setMinimumWidth(max(back.sizeHint().width(), ui.dialogContents.sizeHint().width()) + extent + 12)
    self._gw6Tabs = tabs
    self._gw6Scrolls = (pressureTab, backTab)
    body.addStretch(1)

    for sig in (self._totalPressureProfile.currentIndexChanged, ui.calculateBackflow.toggled,
                ui.nonReflectingBoundary.toggled, self._backflowTemperatureCombo.currentIndexChanged,
                ui.backflowTemperatureSpecification.currentIndexChanged,
                self._backflowVelocityCombo.currentIndexChanged, self._backflowTurbulenceCombo.currentIndexChanged,
                self._backflowVolumeFractionCombo.currentIndexChanged):
        sig.connect(self._gw6Sync)
    self._gw6Sync()
    # a closed Advanced section opens by itself when it holds a value other than the v13 default
    adv.openIf(bool(self._prghFormCombo.currentData())
               or bool(self._fixedMeanValue.text().strip()) or bool(self._entrainmentP0.text().strip())
               or ui.nonReflectingBoundary.isChecked()
               or bool(self._fieldInf.text().strip()) or bool(self._lInf.text().strip()))
    badv.openIf(bool(self._velocitySeed.text().strip()))


def _gw6Sync(self, *_):
    ui = self._ui
    # Pressure tab: the table only for a temporal profile
    self._gw6ProfileForm.setRowVisible(
        self._totalPressureTemporal, self._totalPressureProfile.currentData() == 'temporalDistribution')
    # the non-reflecting section only where v13 can run waveTransmissive; its fields once ticked
    nrbOffered = not ui.NRB.isHidden() and not ui.nonReflectingBoundary.isHidden()
    self._gw6NrbSection.setVisible(nrbOffered)
    self._farFieldGroup.setVisible(nrbOffered and ui.nonReflectingBoundary.isChecked())
    # Velocity: the values the treatment uses (inletOutlet: the backflow value; the backflow-limited form:
    # the tangential velocity, which falls back to the backflow value)
    v = self._backflowVelocityCombo.currentData() or ''
    self._gw6VelocityForm.setRowVisible(self._backflowVelocityValue, v in ('inletOutlet', ''))
    self._gw6VelocityForm.setRowVisible(self._tangentialVelocity, v == '')
    backflow = ui.calculateBackflow.isChecked()
    # Temperature: energy on only; the values while the treatment (or the switch it follows) uses them
    # (t.py _constructPressureOutletT; the per-phase inletOutlet form reads them too, so with the per-phase
    # widget on they stay)
    energy = ModelsDB.isEnergyModelOn()
    self._gw6TemperatureBlock.setVisible(energy)
    t = self._backflowTemperatureCombo.currentData() or ''
    usesT = (t in ('true', 'fixedValueInletOutlet') or (t == '' and backflow)
             or self._phaseTemperatureWidget.on())
    self._gw6TemperatureForm.setRowVisible(ui.backflowTemperatureSpecification, usesT and t != 'fixedValueInletOutlet')
    static = self._backflowTemperatureSpecification() == 'staticTemperature'
    self._gw6TemperatureForm.setRowVisible(ui.backflowTotalTemperatureWidget, usesT and not static)
    self._gw6TemperatureForm.setRowVisible(ui.backflowStaticTemperatureWidget, usesT and static)
    # Turbulence: the block when a turbulence model is on; its values while they are in use
    tw = self._turbulenceWidget
    turbOn = isinstance(tw, QWidget) and tw.on()
    self._gw6TurbulenceBlock.setVisible(turbOn)
    if turbOn:
        tw.setVisible(self._turbulenceInUse())
    # Volume fraction: multiphase only; its values while in use
    vfw = self._volumeFractionWidget
    vfOn = isinstance(vfw, QWidget) and vfw.on()
    self._gw6VolumeFractionBlock.setVisible(vfOn)
    self._backflowVolumeFractionCombo.setVisible(vfOn)    # the row itself is hidden without phases (A05-6)
    if vfOn:
        vfw.setVisible(self._volumeFractionsInUse())
    # scalars / species: their backflow values follow the switch
    for w in self._gw6BackflowOthers:
        w.setVisible(backflow and (not hasattr(w, 'on') or w.on()))
        w.setEnabled(backflow)


def _PressureOutletDialog_init_gw6(self, *args, **kwargs):
    _PressureOutletDialog_init_before_gw6(self, *args, **kwargs)
    self._gw6Layout()


def _preferredSizeGw6(self):
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QStyle
    extent = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
    m = self.layout().contentsMargins()
    width = max(s.widget().sizeHint().width() for s in self._gw6Scrolls) + extent + 24 + m.left() + m.right()
    hint = self.sizeHint()
    return QSize(max(width, hint.width()), hint.height())


_PressureOutletDialog_init_gw6.__wrapped__ = _PressureOutletDialog_init_before_gw6
PressureOutletDialog.__init__ = _PressureOutletDialog_init_gw6
PressureOutletDialog._gw6Layout = _gw6Layout
PressureOutletDialog._gw6Sync = _gw6Sync
PressureOutletDialog.preferredSize = _preferredSizeGw6

# 'Follow Calculate Backflow' named the switch by its old label: the item now names the switch as it reads
# ('Specify backflow properties'); the item data ('') is unchanged.
_gw6Layout_before_follow = PressureOutletDialog._gw6Layout


def _gw6LayoutFollow(self):
    _gw6Layout_before_follow(self)
    for combo in (self._backflowNutCombo, self._backflowTurbulenceCombo, self._backflowTemperatureCombo,
                  self._backflowVolumeFractionCombo):
        i = combo.findData('')
        if i >= 0:
            combo.setItemText(i, self.tr('Follow "Specify backflow properties"'))


PressureOutletDialog._gw6Layout = _gw6LayoutFollow


# FF-1119l (owner 2026-12-16): gamma (Cp/Cv) of waveTransmissive. Automatic (the default) writes
# Cp/Cv of the gas and shows it read-only; clear, the typed value is written. Kept at the module tail
# so the line numbers the register and the derived addresses cite above do not move.
def _buildWaveGammaRow(self, form):
    from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QWidget
    self._waveGammaRow = QWidget()
    lay = QHBoxLayout(self._waveGammaRow)
    lay.setContentsMargins(0, 0, 0, 0)
    self._waveGamma = QLineEdit()
    self._waveGamma.setObjectName('waveGamma')
    self._waveGamma.setToolTip(self.tr(
        'Ratio of specific heats gamma (Cp/Cv) of the non-reflecting condition, used for the wave '
        'speed sqrt(gamma/psi). Must be greater than 1.'))
    self._waveGammaAuto = QCheckBox(self.tr('Automatic'))
    self._waveGammaAuto.setObjectName('waveGammaAutomatic')
    self._waveGammaAuto.setChecked(True)
    self._waveGammaAuto.setToolTip(self.tr(
        'Ticked: gamma is Cp/Cv of the gas. Clear: the typed value is written.'))
    lay.addWidget(self._waveGamma, 1)
    lay.addWidget(self._waveGammaAuto)
    self._typedWaveGamma = ''
    form.addRow(self.tr('Ratio of specific heats gamma'), self._waveGammaRow)


def _loadWaveGamma(self, db, xpath):
    from foamflow.openfoam.v13 import wave_gamma as _wg
    auto, self._typedWaveGamma = _wg.stored(db, xpath)
    self._waveGamma.setText(self._typedWaveGamma)
    self._waveGammaAuto.setChecked(auto)
    self._syncWaveGamma()


def _syncWaveGamma(self, *_):
    """Automatic shows Cp/Cv read-only and keeps the typed text for when it is cleared."""
    from foamflow.openfoam.v13 import wave_gamma as _wg
    if self._waveGammaAuto.isChecked():
        if not self._waveGamma.isReadOnly():
            self._typedWaveGamma = self._waveGamma.text()
        self._waveGamma.setReadOnly(True)
        self._waveGamma.setText(_wg.derived_text(self._xpath, inlet=False))
    else:
        if self._waveGamma.isReadOnly():
            self._waveGamma.setText(self._typedWaveGamma)
        self._waveGamma.setReadOnly(False)


def _waveGammaValues(self) -> dict:
    auto = self._waveGammaAuto.isChecked()
    return {'wave_gamma_automatic': auto, 'wave_gamma': self._typedWaveGamma if auto else self._waveGamma.text()}


def _checkWaveGamma(self, texts=None):
    """Raises ValueError with the refusal text for a typed gamma <= 1 or not a number."""
    g = self._waveGammaValues()
    _po.wave_gamma_text(g['wave_gamma_automatic'], g['wave_gamma'], texts)


PressureOutletDialog._syncWaveGamma = _syncWaveGamma
PressureOutletDialog._waveGammaValues = _waveGammaValues
