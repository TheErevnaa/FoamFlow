#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

import qasync

from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.boundary.boundary_patch import PressureOutletPatch
from foamflow.base.boundary.pressure_port import PressureOutlet
from foamflow.base.material.material import Phase, DensitySpecification, SpecificHeatSpecification
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.region_db import RegionDB
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .pressure_outlet_dialog_ui import Ui_PressureOutletDialog

logger = logging.getLogger(__name__)
from .conditional_widget_helper import ConditionalWidgetHelper


class PressureOutletDialog(ResizableDialog):
    RELATIVE_XPATH = '/pressureOutlet'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_PressureOutletDialog()
        self._ui.setupUi(self)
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

        self._bcid = bcid
        self._xpath = BoundaryDB.getXPath(bcid)

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.totalPressure, 'pressure', self.tr('Total Pressure'), xpath=self._xpath + '/pressure/totalPressure')
        apply_numeric_validator_with_feedback(self._ui.staticPressure, 'pressure', self.tr('Static Pressure'), xpath=self._xpath + '/pressure/staticPressure')
        apply_numeric_validator_with_feedback(self._ui.backflowTotalTemperature, 'temperature', self.tr('Backflow Total Temperature'), xpath=self._xpath + '/temperature/totalTemperature')
        apply_numeric_validator_with_feedback(self._ui.backflowStaticTemperature, 'temperature', self.tr('Backflow Static Temperature'), xpath=self._xpath + '/temperature/staticTemperature')

        # Buoyant (p_rgh) pressure-outlet form picker. Optional; the p-writer only
        # consumes it when the field is p_rgh (prghTotalHydrostaticPressure /
        # prghEntrainmentPressure). Harmless for non-buoyant outlets.
        from PySide6.QtWidgets import QGroupBox, QFormLayout, QComboBox, QLineEdit
        self._prghGroup = QGroupBox(self.tr('Buoyant (p_rgh) Pressure Form'))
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
        self._prghEntrainmentP0.setToolTip(self.tr('Reference pressure p0 for prghEntrainmentPressure (Pa).'))
        _pf.addRow(self.tr('Form'), self._prghFormCombo)
        _pf.addRow(self.tr('Entrainment p0 [Pa]'), self._prghEntrainmentP0)
        self._ui.dialogContents.layout().addWidget(self._prghGroup)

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
            layout.addWidget(self._phaseTemperatureWidget)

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

    @qasync.asyncSlot()
    async def _accept(self):
        #
        # Validation check for parameters
        #
        valid, msg = self._volumeFractionWidget.validate()
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        if self._ui.calculateBackflow.isChecked():
            valid, msg = ConditionalWidgetHelper.validateWidgets(
                self._turbulenceWidget, self._scalarsWidget, self._speciesWidget)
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

            data = PressureOutletPatch(
                pressureOutlet=PressureOutlet(
                    pressureSpecification=self._pressureSpecification(),
                    totalPressure=str(PFloat(self._ui.totalPressure.text(), self.tr("Total Pressure"))),
                    staticPressure=str(PFloat(self._ui.staticPressure.text(), self.tr("Static Pressure"))),
                    nonReflective=self._ui.nonReflectingBoundary.isChecked(),
                    calculatedBackflow=self._ui.calculateBackflow.isChecked(),
                    backflowTemperatureSpecification=self._backflowTemperatureSpecification(),
                    backflowTotalTemperature=str(
                        PFloat(self._ui.backflowTotalTemperature.text(), self.tr("Backflow Total Temperature"))),
                    backflowStaticTemperature=str(
                        PFloat(self._ui.backflowStaticTemperature.text(), self.tr("Backflow Static Temperature")))),
                turbulence=turbulence)

            BoundaryService.updateBoundaryCondition(self._bcid, data, writer)

            # Buoyant pressure-form is independent of the base PressureOutlet model;
            # write it directly onto the (now-present) pressureOutlet element.
            with coredb.CoreDB() as db:
                po = self._xpath + '/pressureOutlet'
                for tag, val in (('prghForm', self._prghFormCombo.currentData() or ''),
                                 ('prghEntrainmentP0', self._prghEntrainmentP0.text().strip() or '1e5'),
                                 ('backflowTurbulence', self._backflowTurbulenceCombo.currentData() or ''),
                                 ('backflowVelocity', self._backflowVelocityCombo.currentData() or ''),
                                 ('backflowTemperature', self._backflowTemperatureCombo.currentData() or ''),
                                 ('backflowVolumeFraction', self._backflowVolumeFractionCombo.currentData() or ''),
                                 ('velocitySeed', self._velocitySeed.text().strip()),
                                 ('backflowNut', self._backflowNutCombo.currentData() or '')):
                    if not db.exists(po + '/' + tag):
                        self._insertOptionalLeaf(db, po, tag)
                    if db.exists(po + '/' + tag):
                        db.setValue(po + '/' + tag, val)
                self._phaseTemperatureWidget.appendToWriter(db)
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
        if db.exists(xpath + '/velocitySeed'):
            self._velocitySeed.setText(db.getValue(xpath + '/velocitySeed') or '')
        self._phaseTemperatureWidget.load()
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
        self._ui.backflowTemperatureSpecification.currentIndexChanged.connect(self._updateBackflowTemperatureInputs)
        self._ui.ok.clicked.connect(self._accept)

    def _pressureSpecification(self):
        return self._ui.pressureSpecification.currentData() or 'totalPressure'

    # pressureOutletType is an xs:sequence, so a new optional leaf has to go at
    # its declared position — not at the end, which is where
    # addElementFromString puts it.
    _PRESSURE_OUTLET_ORDER = (
        'pressureSpecification', 'totalPressure', 'staticPressure',
        'nonReflective', 'calculatedBackflow',
        'backflowTemperatureSpecification', 'backflowTotalTemperature',
        'backflowStaticTemperature', 'prghForm', 'prghEntrainmentP0',
        'backflowTurbulence', 'fixedInletValues', 'totalPressureProfile',
        'totalPressureTemporal', 'fixedMeanValue', 'entrainmentP0',
        'backflowVelocity', 'backflowVelocityValue', 'backflowTemperature',
        'backflowVolumeFraction', 'velocitySeed', 'backflowNut',
    )

    def _insertOptionalLeaf(self, db, parentXPath: str, tag: str) -> bool:
        """Create a missing optional leaf at its schema position.

        Appending `backflowTurbulence` after `entrainmentP0` is schema-invalid
        and `addElementFromString` validates, so the whole transaction rolled
        back — and because the dialog's accept ran inside an asyncSlot, the
        failure surfaced later as a Generate Config that produced NOTHING.
        """
        from lxml import etree
        try:
            parent = db.getElement(parentXPath)
        except Exception:
            logger.debug('no %s element to extend', parentXPath, exc_info=True)
            return False
        ns = 'https://foamflow.org'
        element = etree.SubElement(etree.Element('tmp'), f'{{{ns}}}{tag}')
        element.text = ''
        try:
            order = self._PRESSURE_OUTLET_ORDER
            after = order.index(tag)
            for child in parent:
                name = etree.QName(child).localname
                if name in order and order.index(name) > after:
                    child.addprevious(element)
                    return True
            parent.append(element)
            return True
        except Exception:
            logger.debug('could not place %s under %s', tag, parentXPath,
                         exc_info=True)
            return False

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
