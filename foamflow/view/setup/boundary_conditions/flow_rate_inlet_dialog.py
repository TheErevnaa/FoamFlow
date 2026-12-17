#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from widgets.async_message_box import AsyncMessageBox

from foamflow.commands.boundary import _bsteps, inlet_functions as _functions, inlet_types as _inlets
from foamflow.coredb.libdb import ValueException, dbErrorToMessage
from foamflow.base.boundary.flow_rate_port import FlowRateSpecification
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.region_db import RegionDB
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .conditional_widget_helper import ConditionalWidgetHelper
from .flow_rate_inlet_dialog_ui import Ui_FlowRateInletDialog
from foamflow.coredb.models_db import ModelsDB
from .phase_inlet_widget import PhaseInletWidget


class FlowRateInletDialog(ResizableDialog):
    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_FlowRateInletDialog()
        self._ui.setupUi(self)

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
        apply_numeric_validator_with_feedback(self._ui.volumeFlowRate, 'volumeFlowRate', self.tr('Volume Flow Rate'), xpath=self._xpath + '/flowRate/volumeFlowRate')
        apply_numeric_validator_with_feedback(self._ui.massFlowRate, 'massFlowRate', self.tr('Mass Flow Rate'), xpath=self._xpath + '/flowRate/massFlowRate')

        self._turbulenceWidget = None
        self._temperatureWidget = None
        self._volumeFractionWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None

        layout = self._ui.dialogContents.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, layout)
        self._temperatureWidget = ConditionalWidgetHelper.temperatureWidget(self._xpath, bcid, layout)
        self._volumeFractionWidget = ConditionalWidgetHelper.volumeFractionWidget(rname, layout)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)
        self._inletPressureWidget = ConditionalWidgetHelper.inletPressureWidget(
            self._xpath, '/flowRateInlet', layout)
        self._velocitySeedWidget = ConditionalWidgetHelper.patchVelocitySeedWidget(
            self._xpath, '/flowRateInlet', layout)

        if not GeneralDB.isCompressible():
            self._ui.flowRateSpecificationMethod.addItem(self.tr('Volume Flow Rate'),
                                                         FlowRateSpecification.VOLUME_FLOW_RATE)
        else:  # FF-0772: listed in every case (v13 flowRateInletVelocity reads volumetricFlowRate with no
            # compressibility condition, flowRateInletVelocityFvPatchVectorField.C:96, 169-171)
            self._ui.flowRateSpecificationMethod.addItem(self.tr('Volume Flow Rate'),
                                                         FlowRateSpecification.VOLUME_FLOW_RATE)
        self._ui.flowRateSpecificationMethod.addItem(self.tr('Mass Flow Rate'), FlowRateSpecification.MASS_FLOW_RATE)
        self._ui.flowRateSpecificationMethod.addItem(self.tr('Mean Velocity'), FlowRateSpecification.MEAN_VELOCITY)

        # Shape applied to the mean. `constant` is the uniform default; the two
        # boundary-layer profiles are v13's own flowRateInletVelocity options.
        self._ui.flowRateProfile.addItem(self.tr('Uniform'), 'constant')
        self._ui.flowRateProfile.addItem(self.tr('Laminar Boundary Layer'), 'laminarBL')
        self._ui.flowRateProfile.addItem(self.tr('Turbulent Boundary Layer'), 'turbulentBL')

        self._buildRampControls()
        self._buildRampShape()  # GAP-V03-80..86
        self._buildSwirlControls()  # GAP-V03-49
        self._buildFunction1Hosts()  # D1: GAP-V03-102
        self._buildPhaseInlet()
        self._buildSpeciesTotalFlowRate()  # D9 GAP-V03-51
        self._connectSignalsSlots()
        self._load()

    def _buildPhaseInlet(self):
        # D9 FA-A74-3: multiphaseEuler takes one flow rate per phase, each divided by
        # its inlet fraction (alpha.<phase>), in place of the one shared rate.
        self._phaseInletWidget = PhaseInletWidget(self._bcid, '/flowRateInlet')
        if self._phaseInletWidget.on():
            parent = self._ui.meanVelocityWidget.parentWidget().layout()
            parent.insertWidget(parent.indexOf(self._ui.meanVelocityWidget) + 1, self._phaseInletWidget)
            self._phaseInletWidget.bindFractions(self._volumeFractionWidget)

    # D9 GAP-V03-51: species enter with a fixed TOTAL (advective + diffusive) flux,
    # v13 totalFlowRateAdvectiveDiffusive (totalFlowRateAdvectiveDiffusiveFvPatchScalarField.H:27-31).
    # A row of the species group, offered on this inlet only and on single-phase
    # species (the BC needs the fluid thermophysical transport model, C:127).
    _TOTAL_FLOW_RATE = '/flowRateInlet/speciesTotalFlowRate'

    def _buildSpeciesTotalFlowRate(self):
        from PySide6.QtWidgets import QCheckBox
        self._speciesTotalFlowRate = None
        if not self._speciesWidget.on() or ModelsDB.anyMultiphaseRegion():
            return
        box = QCheckBox(self.tr('Fix the total species flux (advective + diffusive)'), self._speciesWidget)
        box.setObjectName('speciesTotalFlowRate')
        box.setToolTip(self.tr(
            'Each mass fraction becomes the fraction of the total species flux at this inlet, '
            'diffusion included (totalFlowRateAdvectiveDiffusive). Off: the mass fractions are fixed values.'))
        self._speciesWidget._layout.addRow(box)
        self._speciesTotalFlowRate = box

    def _loadSpeciesTotalFlowRate(self, db):
        if self._speciesTotalFlowRate is None:
            return
        path = self._xpath + self._TOTAL_FLOW_RATE
        self._speciesTotalFlowRate.setChecked(db.exists(path) and db.getValue(path) == 'true')

    def _writeSpeciesTotalFlowRate(self, db):
        _bsteps.apply_to_db(db, self._speciesTotalFlowRateSteps(db))

    def _speciesTotalFlowRateSteps(self, db):
        """boundary.fields flowRateInlet species_total_flow_rate: set when stored, created only when on."""
        box = self._speciesTotalFlowRate
        return _inlets.species_total_steps(db, self._xpath, box is not None, box is not None and box.isChecked())




    def _buildRampControls(self):
        """GG-275: optional linear ramp of the flow rate (Function1 `scale`)."""
        from PySide6.QtWidgets import QCheckBox, QFormLayout, QLineEdit, QWidget
        self._rampWidget = QWidget(self._ui.dialogContents)
        form = QFormLayout(self._rampWidget)
        form.setContentsMargins(0, 0, 0, 0)
        self._rampEnable = QCheckBox(self.tr('Ramp up flow rate'), self._rampWidget)
        self._rampStart = QLineEdit('0', self._rampWidget)
        self._rampDuration = QLineEdit('1', self._rampWidget)
        self._rampStart.setObjectName('flowRateRampStart')
        self._rampDuration.setObjectName('flowRateRampDuration')
        self._rampEnable.setObjectName('flowRateRampEnable')
        form.addRow(self._rampEnable)
        form.addRow(self.tr('Ramp Start Time (s)'), self._rampStart)
        form.addRow(self.tr('Ramp Duration (s)'), self._rampDuration)
        parent = self._ui.flowRateProfileWidget.parentWidget().layout()
        index = parent.indexOf(self._ui.flowRateProfileWidget)
        parent.insertWidget(index + 1, self._rampWidget)
        self._rampEnable.toggled.connect(self._rampStart.setEnabled)
        self._rampEnable.toggled.connect(self._rampDuration.setEnabled)
        self._rampStart.setEnabled(False)
        self._rampDuration.setEnabled(False)

    def _writeRamp(self, db):
        _bsteps.apply_to_db(db, self._rampSteps(db))

    def _rampSteps(self, db):
        """boundary.fields flowRateInlet ramp: removed when off, else set or created (PFloat texts)."""
        return _inlets.ramp_steps(db, self._xpath, self._rampEnable.isChecked(), self._rampStart.text(),
                                  self._rampDuration.text(),
                                  {'ramp_start': self.tr('Ramp Start Time'), 'ramp_duration': self.tr('Ramp Duration')})







    @qasync.asyncSlot()
    async def _accept(self):
        #
        # Validation check for parameters
        #
        valid, msg = self._volumeFractionWidget.validate()
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        valid, msg = ConditionalWidgetHelper.validateWidgets(
            self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        valid, msg = self._phaseInletWidget.validate()  # D9 FA-A74-3
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        try:
            specification = self._ui.flowRateSpecificationMethod.currentData()
            edit, label = {
                FlowRateSpecification.VOLUME_FLOW_RATE: (self._ui.volumeFlowRate, self.tr('Volume Flow Rate')),
                FlowRateSpecification.MASS_FLOW_RATE: (self._ui.massFlowRate, self.tr('Mass Flow Rate')),
                FlowRateSpecification.MEAN_VELOCITY: (self._ui.meanVelocity, self.tr('Mean Velocity'))}[specification]
            writer = CoreDBWriter()
            # boundary.fields flowRateInlet: the specification, its value (PFloat) and the profile.
            # FF-P006 F4: v13 applies the profile under every flow-rate form, the volumetric one included.
            steps = _inlets.flow_rate_steps(coredb.CoreDB(), self._xpath, specification.value, edit.text(),
                                            self._ui.flowRateProfile.currentData(), label, writer)
            self._swirlValues()  # GAP-V03-49: refused before anything is saved
            self._function1HostValues()  # D1: refused before anything is saved
            _checkRamp(self)  # FA-A79-13/14: before anything is saved

            if not self._turbulenceWidget.appendToWriter(writer):
                return

            if not self._temperatureWidget.appendToWriter(writer):
                return

            if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
                return

            if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
                return

            if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
                return

            self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
            try:
                _bsteps.apply_now(steps)
            except ValueException as e:
                raise ValueError(dbErrorToMessage(e)) from e
            finally:
                RegionService.reloadBoundary(self._bcid)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        # The optional elements (pressure treatment, seed, ramp, swirl, functions, per-phase
        # rates, species flux) in a second transaction: the rules of boundary.fields
        # flowRateInlet / inlet_pressure / velocity_seed / phase_inlets and
        # boundary.flow_rate_functions, which create or remove an element.
        try:
            db = coredb.CoreDB()
            swirlNew = (self._ui.flowRateProfile.currentData() == 'swirl'
                        and not db.exists(self._xpath + '/flowRateInlet/flowRate/swirlCoeffs'))
            _bsteps.apply_now(self._inletPressureWidget.steps(db) + self._velocitySeedWidget.steps(db)
                              + self._rampSteps(db) + self._rampShapeSteps(db) + self._swirlSteps(db)
                              + self._function1HostSteps(db, swirlNew)  # D1
                              + self._phaseInletWidget.steps(db)  # D9 FA-A74-3
                              + self._speciesTotalFlowRateSteps(db))  # D9 GAP-V03-51
        except Exception as e:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _connectSignalsSlots(self):
        self._ui.flowRateSpecificationMethod.currentIndexChanged.connect(self._onFlowRateSpecificationMethodChanged)
        self._ui.ok.clicked.connect(self._accept)

    def _load(self):
        db = coredb.CoreDB()
        path = self._xpath + '/flowRateInlet'

        self._ui.flowRateSpecificationMethod.setCurrentIndex(
            self._ui.flowRateSpecificationMethod.findData(
                FlowRateSpecification(db.getValue(path + '/flowRate/specification'))))
        self._ui.volumeFlowRate.setText(db.getValue(path + '/flowRate/volumeFlowRate'))
        self._ui.massFlowRate.setText(db.getValue(path + '/flowRate/massFlowRate'))
        self._ui.meanVelocity.setText(db.getValue(path + '/flowRate/meanVelocity'))
        # `profile` is optional in the schema, so an older project may not carry
        # it; fall back to the uniform default rather than raising.
        profile = 'constant'
        if db.exists(path + '/flowRate/profile'):
            profile = db.getValue(path + '/flowRate/profile') or 'constant'
        index = self._ui.flowRateProfile.findData(profile)
        self._ui.flowRateProfile.setCurrentIndex(index if index >= 0 else 0)
        self._onFlowRateSpecificationMethodChanged()
        self._loadSwirl(db, path)
        hasRamp = db.exists(path + '/flowRate/rampStart') and db.exists(path + '/flowRate/rampDuration')
        self._rampEnable.setChecked(hasRamp)
        if hasRamp:
            self._rampStart.setText(db.getValue(path + '/flowRate/rampStart'))
            self._rampDuration.setText(db.getValue(path + '/flowRate/rampDuration'))
        self._loadRampShape(db, path)
        self._loadFunction1Hosts(db, path)  # D1

        self._turbulenceWidget.load()
        self._temperatureWidget.load()
        # R5: v13 takes a fixed T in any profile here (temperature_widget.py foot).
        self._volumeFractionWidget.load(self._xpath + '/volumeFractions')
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')
        self._phaseInletWidget.load()
        self._loadSpeciesTotalFlowRate(db)  # D9 GAP-V03-51

    def _onFlowRateSpecificationMethodChanged(self):
        specification = self._ui.flowRateSpecificationMethod.currentData()
        self._ui.volumeFlowRateWidget.setVisible(specification == FlowRateSpecification.VOLUME_FLOW_RATE)
        self._ui.massFlowRateWidget.setVisible(specification == FlowRateSpecification.MASS_FLOW_RATE)
        self._ui.meanVelocityWidget.setVisible(specification == FlowRateSpecification.MEAN_VELOCITY)
        # FF-P006 F4: v13's flowRateInletVelocity reads `profile` for every
        # flow-rate form and shapes the imposed mean with it, a volumetric
        # rate included, so the profile is offered under all three.
        self._ui.flowRateProfileWidget.setVisible(True)
        # D9 FA-A74-3: the per-phase rates replace the shared one on multiphaseEuler.
        if getattr(self, '_phaseInletWidget', None) is not None and self._phaseInletWidget.on():
            self._phaseInletWidget.setSpecification(specification)
            for w in (self._ui.volumeFlowRateWidget, self._ui.massFlowRateWidget, self._ui.meanVelocityWidget):
                w.setVisible(False)


def _checkRamp(dialog):
    """FA-A79-13, FA-A79-14: refuse a bad ramp before the flow rate is committed.
    v13 linearRamp is max(min((t - start)/duration, 1), 0) (Ramp.H:126): the
    duration must be positive."""
    msg = _inlets.ramp_refusal(dialog._rampEnable.isChecked(), dialog._rampStart.text(), dialog._rampDuration.text(),
                               {'ramp_start': dialog.tr('Ramp Start Time'), 'ramp_duration': dialog.tr('Ramp Duration'),
                                'ramp_positive': dialog.tr('Ramp Duration must be greater than 0.')})
    if msg:
        raise ValueError(msg)


# GAP-V03-49: swirlFlowRateInletVelocity as a Profile of the flow-rate inlet, with its
# rotation in the same place as the ramp controls. A mean velocity is not one of its inputs.
_SWIRL_LEAVES = ('origin', 'axis', 'rpm', 'radialVelocity')


def _buildSwirlControls(self):
    from PySide6.QtWidgets import QFormLayout, QLineEdit, QWidget
    self._ui.flowRateProfile.addItem(self.tr('Swirl (swirlFlowRateInletVelocity)'), 'swirl')
    self._swirlWidget = QWidget(self._ui.dialogContents)
    form = QFormLayout(self._swirlWidget)
    form.setContentsMargins(0, 0, 0, 0)
    self._swirlEdits = {}
    for leaf, label, default in (
            ('rpm', self.tr('Swirl speed [rpm]'), '0'),
            ('radialVelocity', self.tr('Radial velocity [m/s]'), '0'),
            ('origin', self.tr('Swirl origin (x y z) [m] (empty = patch centre)'), ''),
            ('axis', self.tr('Swirl axis (x y z) (empty = patch normal)'), '')):
        e = QLineEdit(default, self._swirlWidget)
        e.setObjectName('swirl_' + leaf)
        self._swirlEdits[leaf] = e
        form.addRow(label, e)
    parent = self._rampWidget.parentWidget().layout()
    parent.insertWidget(parent.indexOf(self._rampWidget), self._swirlWidget)
    self._ui.flowRateProfile.currentIndexChanged.connect(self._syncSwirl)
    self._ui.flowRateSpecificationMethod.currentIndexChanged.connect(self._syncSwirl)
    self._syncSwirl()


def _syncSwirl(self, *_):
    from PySide6.QtCore import Qt
    idx = self._ui.flowRateProfile.findData('swirl')
    mean = self._ui.flowRateSpecificationMethod.currentData() == FlowRateSpecification.MEAN_VELOCITY
    item = self._ui.flowRateProfile.model().item(idx)
    if item is not None:
        item.setEnabled(not mean)
    self._ui.flowRateProfile.setItemData(
        idx, self.tr('Swirl takes a volume or mass flow rate.') if mean else None, Qt.ToolTipRole)
    if mean and self._ui.flowRateProfile.currentIndex() == idx:
        self._ui.flowRateProfile.setCurrentIndex(0)
    self._swirlWidget.setVisible(self._ui.flowRateProfile.currentData() == 'swirl')


def _swirlValues(self):
    """The swirl coefficients (inlet_types.swirl_values), None unless the profile is swirl."""
    return _inlets.swirl_values(self._ui.flowRateProfile.currentData(),
                                {leaf: e.text() for leaf, e in self._swirlEdits.items()},
                                {'swirl_vector': self.tr('Swirl {0}: three numbers (a non-zero axis), or empty.'),
                                 'swirl_number': self.tr('Swirl {0}: a number is needed.')})


def _writeSwirl(self, db):
    _bsteps.apply_to_db(db, self._swirlSteps(db))


def _loadSwirl(self, db, path):
    base = path + '/flowRate/swirlCoeffs/'
    for leaf, e in self._swirlEdits.items():
        if db.exists(base + leaf):
            e.setText(db.getValue(base + leaf) or '')
    self._syncSwirl()


FlowRateInletDialog._buildSwirlControls = _buildSwirlControls
FlowRateInletDialog._syncSwirl = _syncSwirl
FlowRateInletDialog._swirlValues = _swirlValues
FlowRateInletDialog._writeSwirl = _writeSwirl
FlowRateInletDialog._loadSwirl = _loadSwirl


# GAP-V03-80..86: the shape of the flow-rate ramp, next to its start and duration.
def _buildRampShape(self):
    from PySide6.QtWidgets import QCheckBox, QComboBox
    form = self._rampWidget.layout()
    c = QComboBox(self._rampWidget)
    c.setObjectName('flowRateRampShape')
    for label, shape in ((self.tr('Linear (linearRamp)'), 'linearRamp'),
                         (self.tr('Quadratic (quadraticRamp)'), 'quadraticRamp'),
                         (self.tr('Half cosine (halfCosineRamp)'), 'halfCosineRamp'),
                         (self.tr('Quarter cosine (quarterCosineRamp)'), 'quarterCosineRamp'),
                         (self.tr('Quarter sine (quarterSineRamp)'), 'quarterSineRamp'),
                         (self.tr('Exponential of the square (exponentialSqrRamp)'), 'exponentialSqrRamp'),
                         (self.tr('On only from start for the duration (squarePulse)'), 'squarePulse')):
        c.addItem(label, shape)
    self._rampShape = c
    self._rampReverse = QCheckBox(self.tr('Run it backwards: ramp down (reverseRamp)'), self._rampWidget)
    self._rampReverse.setObjectName('flowRateRampReverse')
    form.addRow(self.tr('Ramp Shape'), c)
    form.addRow('', self._rampReverse)
    for w in (c, self._rampReverse):
        w.setEnabled(self._rampEnable.isChecked())
        self._rampEnable.toggled.connect(w.setEnabled)


def _writeRampShape(self, db):
    _bsteps.apply_to_db(db, self._rampShapeSteps(db))


def _loadRampShape(self, db, path):
    base = path + '/flowRate/'
    if db.exists(base + 'rampShape'):
        self._rampShape.setCurrentIndex(max(self._rampShape.findData(db.getValue(base + 'rampShape')), 0))
    if db.exists(base + 'rampReverse'):
        self._rampReverse.setChecked(db.getValue(base + 'rampReverse') == 'true')


FlowRateInletDialog._buildRampShape = _buildRampShape
FlowRateInletDialog._writeRampShape = _writeRampShape
FlowRateInletDialog._loadRampShape = _loadRampShape


# D1 (GAP-V03-102, FA-RG4-1): the one Function1 editor hosts the values OpenFOAM 13 reads as a
# Function1 of time here: the flow rate / mean velocity (flowRateInletVelocityFvPatchVectorField.C:
# 156-194) and the swirl speed rpm (Function1/omega1/omega1.C:31-36). Off = the plain number,
# stored and written as before (the optional element is removed).
# D1 (GAP-V03-95..100): the swirl radialVelocity is a Function2 of (time, radius)
# (swirlFlowRateInletVelocityFvPatchVectorField.C:108-118), hosted by the Function2 editor.
def _buildFunction1Hosts(self):
    from PySide6.QtWidgets import QCheckBox, QGroupBox, QVBoxLayout
    from foamflow.base.function1 import Function1Type, HOSTED_TYPES, hostStandardUnits
    from foamflow.view.widgets.function1_editor import Function1Editor
    varying = tuple(t for t in HOSTED_TYPES if t != Function1Type.CONSTANT)

    def host(parent, objectName, check, label, standardUnits=True):
        box = QGroupBox(parent)
        box.setObjectName(objectName + 'Group')
        v = QVBoxLayout(box)
        enable = QCheckBox(check, box)
        enable.setObjectName(objectName + 'Enable')
        editor = Function1Editor(label, box, types=varying, xLabel=self.tr('Time [s]'),  # T6-RB3: own names
                                 standardUnits=standardUnits, objectPrefix=objectName + '_')
        editor.setObjectName(objectName + 'Editor')
        v.addWidget(enable)
        v.addWidget(editor)
        editor.setVisible(False)
        enable.toggled.connect(editor.setVisible)
        return box, enable, editor

    box, self._rateVaries, self._rateFunction1 = host(
        self._ui.dialogContents, 'flowRateFunction1',
        self.tr('Varies in time (replaces the value above)'), self.tr('Value'))
    box.setTitle(self.tr('Flow Rate over Time'))
    parent = self._ui.flowRateProfileWidget.parentWidget().layout()
    parent.insertWidget(parent.indexOf(self._ui.flowRateProfileWidget), box)
    self._rateFunction1Box = box
    rbox, self._rpmVaries, self._rpmFunction1 = host(
        self._swirlWidget, 'swirlRpmFunction1',
        self.tr('Swirl speed varies in time (replaces the rpm above)'), self.tr('Swirl speed [rpm]'),
        standardUnits=hostStandardUnits('flowRateInlet/flowRate/swirlCoeffs/rpmFunction1'))  # RV-BC-3
    rbox.setTitle(self.tr('Swirl Speed over Time'))
    self._swirlWidget.layout().insertRow(1, rbox)

    from foamflow.view.widgets.function1_editor import Function2Editor
    vbox = QGroupBox(self.tr('Radial Velocity over Time and Radius'), self._swirlWidget)
    vbox.setObjectName('swirlRadialVelocityFunction2Group')
    v = QVBoxLayout(vbox)
    self._radialVaries = QCheckBox(
        self.tr('Radial velocity varies (replaces the radial velocity above)'), vbox)
    self._radialVaries.setObjectName('swirlRadialVelocityFunction2Enable')
    self._radialFunction2 = Function2Editor(self.tr('Radial velocity [m/s]'), vbox,
                                            xLabel=self.tr('Time [s]'), yLabel=self.tr('Radius [m]'))
    self._radialFunction2.setObjectName('swirlRadialVelocityFunction2Editor')
    v.addWidget(self._radialVaries)
    v.addWidget(self._radialFunction2)
    self._radialFunction2.setVisible(False)
    self._radialVaries.toggled.connect(self._radialFunction2.setVisible)
    self._swirlWidget.layout().insertRow(2, vbox)


def _function1HostValues(self):
    """The hosted Function1s and the radial Function2 (None when off); ValueError names the value
    (boundary.flow_rate_functions' check, inlet_functions.host_refusal)."""
    swirl = self._ui.flowRateProfile.currentData() == 'swirl'
    rate = self._rateFunction1.toFunction1() if self._rateVaries.isChecked() else None
    rpm = self._rpmFunction1.toFunction1() if swirl and self._rpmVaries.isChecked() else None
    radial = self._radialFunction2.toFunction2() if swirl and self._radialVaries.isChecked() else None
    refused = _functions.host_refusal(rate, rpm, radial, self._ui.flowRateSpecificationMethod.currentText(),
                                      {'rpm': self._rpmFunction1._valueLabel, 'radial': self._radialFunction2._valueLabel})
    if refused:
        raise ValueError(refused[2])
    return rate, rpm, radial


def _writeFunction1Hosts(self, db):
    _bsteps.apply_to_db(db, self._function1HostSteps(db))


def _loadFunction1Hosts(self, db, path):
    from foamflow.base.function1 import loadFunction1
    for xpath, enable, editor in ((path + '/flowRate/rateFunction1', self._rateVaries, self._rateFunction1),
                                  (path + '/flowRate/swirlCoeffs/rpmFunction1', self._rpmVaries,
                                   self._rpmFunction1)):
        f = loadFunction1(db, xpath)
        enable.setChecked(f is not None)
        if f is not None:
            editor.load(f)
    from foamflow.base.function2 import loadFunction2
    f2 = loadFunction2(db, path + '/flowRate/swirlCoeffs/radialVelocityFunction2')
    self._radialVaries.setChecked(f2 is not None)
    if f2 is not None:
        self._radialFunction2.load(f2)


FlowRateInletDialog._buildFunction1Hosts = _buildFunction1Hosts
FlowRateInletDialog._function1HostValues = _function1HostValues
FlowRateInletDialog._writeFunction1Hosts = _writeFunction1Hosts
FlowRateInletDialog._loadFunction1Hosts = _loadFunction1Hosts


# The steps of the optional elements (boundary.fields flowRateInlet, boundary.flow_rate_functions):
# the second transaction of _accept applies them together.
def _rampShapeSteps(self, db):
    return _inlets.ramp_shape_steps(db, self._xpath, self._rampEnable.isChecked(), self._rampShape.currentData(),
                                    self._rampReverse.isChecked())


def _swirlSteps(self, db):
    return _inlets.swirl_steps(db, self._xpath, self._swirlValues())


def _function1HostSteps(self, db, swirlNew=False):
    """``swirlNew``: the swirl block is created by the same save (else the rpm and
    radial are written only into a stored block, as before)."""
    profile = self._ui.flowRateProfile.currentData()
    if profile == 'swirl' and not swirlNew and not db.exists(self._xpath + '/flowRateInlet/flowRate/swirlCoeffs'):
        profile = None
    rate, rpm, radial = self._function1HostValues()
    return _functions.host_steps(db, self._xpath, profile, rate, rpm, radial, swirlNew)


FlowRateInletDialog._rampShapeSteps = _rampShapeSteps
FlowRateInletDialog._swirlSteps = _swirlSteps
FlowRateInletDialog._function1HostSteps = _function1HostSteps


# ------------------------------------------------------- BND2 Q2 (owner, 2026-11-19; module tail)
# The dialog's OK is one transaction, all or nothing: the flow rate, the widgets' writer and the
# configuration count, then the optional elements (pressure treatment, seed, ramp, swirl, functions,
# per-phase rates, species flux: groups inlet_pressure / velocity_seed / phase_inlets and
# boundary.flow_rate_functions), built from the store as the steps before them left it
# (_bsteps.later), then the count again. Before, they were a second transaction, so a refusal there
# left the flow rate written and the rest not.
@qasync.asyncSlot()
async def _acceptInOneTransaction(self):
    valid, msg = self._volumeFractionWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
        return

    valid, msg = ConditionalWidgetHelper.validateWidgets(
        self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
        return

    valid, msg = self._phaseInletWidget.validate()  # D9 FA-A74-3
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
        return

    try:
        specification = self._ui.flowRateSpecificationMethod.currentData()
        edit, label = {
            FlowRateSpecification.VOLUME_FLOW_RATE: (self._ui.volumeFlowRate, self.tr('Volume Flow Rate')),
            FlowRateSpecification.MASS_FLOW_RATE: (self._ui.massFlowRate, self.tr('Mass Flow Rate')),
            FlowRateSpecification.MEAN_VELOCITY: (self._ui.meanVelocity, self.tr('Mean Velocity'))}[specification]
        writer = CoreDBWriter()
        steps = _inlets.flow_rate_steps(coredb.CoreDB(), self._xpath, specification.value, edit.text(),
                                        self._ui.flowRateProfile.currentData(), label, writer)
        self._swirlValues()  # GAP-V03-49: refused before anything is saved
        self._function1HostValues()  # D1: refused before anything is saved
        _checkRamp(self)  # FA-A79-13/14: before anything is saved

        if not self._turbulenceWidget.appendToWriter(writer):
            return

        if not self._temperatureWidget.appendToWriter(writer):
            return

        if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
            return

        if not self._scalarsWidget.appendToWriter(writer, self._xpath + '/userDefinedScalars'):
            return

        if not await self._speciesWidget.appendToWriter(writer, self._xpath + '/species'):
            return

        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        profile = self._ui.flowRateProfile.currentData()

        def later(tx):
            try:
                swirlNew = profile == 'swirl' and not tx.exists(self._xpath + '/flowRateInlet/flowRate/swirlCoeffs')
                return (self._inletPressureWidget.steps(tx) + self._velocitySeedWidget.steps(tx)
                        + self._rampSteps(tx) + self._rampShapeSteps(tx) + self._swirlSteps(tx)
                        + self._function1HostSteps(tx, swirlNew)  # D1
                        + self._phaseInletWidget.steps(tx)  # D9 FA-A74-3
                        + self._speciesTotalFlowRateSteps(tx))  # D9 GAP-V03-51
            except (ValueError, ValueException):
                raise
            except Exception as e:                     # noqa: BLE001 - shown in the box, as the second save did
                raise ValueError(str(e)) from e
        try:
            _bsteps.apply_now(steps + [_bsteps.later(later), _bsteps.validate()])
        except ValueException as e:
            raise ValueError(dbErrorToMessage(e)) from e
        finally:
            RegionService.reloadBoundary(self._bcid)
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        return

    self.accept()


_acceptInTwoTransactions = FlowRateInletDialog._accept
FlowRateInletDialog._accept = _acceptInOneTransaction


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# VF2 (one operation per OK): the dialog's OK is ONE writing operation, boundary.fields.set with the
# flow rate, its profile, the ramp, the swirl and the species flux as its values and the embedded
# parts as groups (turbulence, temperature, volume_fractions, scalars, species, inlet_pressure,
# velocity_seed, flow_rate_functions, phase_inlets), all or nothing. The checks run first, in the
# dialog's order, with the dialog's own messages, as before. The former one-transaction body is
# kept for a store the operation does not take (no project open, or an input widget that answered
# with a store write: one_operation.GroupWriter).
_acceptInOneTransactionLocal = _acceptInOneTransaction


@qasync.asyncSlot()
async def _acceptInOneOperation(self):
    import inspect
    from . import one_operation as _one
    if not _one.routable():
        return await inspect.unwrap(_acceptInOneTransactionLocal)(self)

    valid, msg = self._volumeFractionWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    valid, msg = ConditionalWidgetHelper.validateWidgets(
        self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    valid, msg = self._phaseInletWidget.validate()  # D9 FA-A74-3
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    try:
        specification = self._ui.flowRateSpecificationMethod.currentData()
        edit, label = {
            FlowRateSpecification.VOLUME_FLOW_RATE: (self._ui.volumeFlowRate, self.tr('Volume Flow Rate')),
            FlowRateSpecification.MASS_FLOW_RATE: (self._ui.massFlowRate, self.tr('Mass Flow Rate')),
            FlowRateSpecification.MEAN_VELOCITY: (self._ui.meanVelocity, self.tr('Mean Velocity'))}[specification]
        rate = _inlets.number_text(edit.text(), label)
        self._swirlValues()  # GAP-V03-49: refused before anything is saved
        functions = self._function1HostValues()  # D1: refused before anything is saved
        _checkRamp(self)  # FA-A79-13/14: before anything is saved

        if not self._turbulenceWidget.appendToWriter(CoreDBWriter()):     # its own checks only (a scratch writer)
            return
        if not self._temperatureWidget.appendToWriter(CoreDBWriter()):
            return
        queued = _one.GroupWriter(self._bcid)
        if not await self._volumeFractionWidget.appendToWriter(queued, self._xpath + '/volumeFractions'):
            return
        if not self._scalarsWidget.appendToWriter(queued, self._xpath + '/userDefinedScalars'):
            return
        if not await self._speciesWidget.appendToWriter(queued, self._xpath + '/species'):
            return
        inputs = queued.groups()
        if inputs is None:
            return await inspect.unwrap(_acceptInOneTransactionLocal)(self)
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before

        spec = specification.value
        values = {'specification': spec, _inlets.FLOW_FIELDS[spec]: rate,
                  'profile': self._ui.flowRateProfile.currentData(),
                  'ramp': self._rampEnable.isChecked(), 'ramp_start': self._rampStart.text(),
                  'ramp_duration': self._rampDuration.text(), 'ramp_shape': self._rampShape.currentData(),
                  'ramp_reverse': self._rampReverse.isChecked()}
        values.update({_inlets.SWIRL_FIELDS[leaf]: e.text() for leaf, e in self._swirlEdits.items()})
        if self._speciesTotalFlowRate is not None:
            values['species_total_flow_rate'] = self._speciesTotalFlowRate.isChecked()
        values = _one.applicable(self._bcid, None, values)
        groups = {}
        for name, part in (('turbulence', _one.turbulence_values(self._turbulenceWidget)),
                           ('temperature', _one.temperature_of_widget(self._temperatureWidget)),
                           ('volume_fractions', inputs.get('volume_fractions')),
                           ('scalars', inputs.get('scalars')),
                           ('species', inputs.get('species')),
                           ('inlet_pressure', {'pressure_treatment': self._inletPressureWidget._treatment.currentData()
                                               or 'fieldDefault', **self._inletPressureWidget.gammaValues()}),  # FF-1119l
                           ('velocity_seed', {'velocity_seed': self._velocitySeedWidget._seed.text()}),
                           ('flow_rate_functions', dict(zip(('rate', 'rpm', 'radial'),
                                                            (_functions.as_dict(f) for f in functions)))),
                           ('phase_inlets', _one.phase_inlets_of(self._phaseInletWidget)), ('viscoelastic_stress', _one.viscoelastic_stress_of(self))):  # PF-17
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


FlowRateInletDialog._accept = FlowRateInletDialog._acceptInOneOperation = _acceptInOneOperation


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: Ramp reads its duration with no default (Ramp.C:40), so the duration of a
# ramp not yet on starts blank (was 1), and the OK shows the warnings the operation answers (a
# negative duration v13 runs with).
_FlowRateInletDialog_setup_before_v13 = FlowRateInletDialog.__init__


def _FlowRateInletDialog_init_v13(self, *args, **kwargs):
    _FlowRateInletDialog_setup_before_v13(self, *args, **kwargs)
    if not self._rampEnable.isChecked() and self._rampDuration.text() == '1':
        self._rampDuration.setText(_inlets.RAMP_DURATION_DEFAULT)


_FlowRateInletDialog_init_v13.__wrapped__ = _FlowRateInletDialog_setup_before_v13
FlowRateInletDialog.__init__ = _FlowRateInletDialog_init_v13
from foamflow.view.setup.boundary_conditions import one_operation as _one_op  # noqa: E402
FlowRateInletDialog._accept = _one_op.with_warnings(FlowRateInletDialog._accept)


# The swirl speed and radial velocity v13 reads with no default (swirlFlowRateInletVelocity C:154-174,
# C:108-118) start blank, as the operation's (inlet_types.SWIRL_DEFAULTS); old -> new: 0 -> blank.
_buildSwirlControls_before_v13 = FlowRateInletDialog._buildSwirlControls


def _buildSwirlControls_v13(self):
    _buildSwirlControls_before_v13(self)
    for leaf, e in self._swirlEdits.items():
        e.setText(_inlets.SWIRL_DEFAULTS.get(leaf, e.text()))


_buildSwirlControls_v13.__wrapped__ = _buildSwirlControls_before_v13
FlowRateInletDialog._buildSwirlControls = _buildSwirlControls_v13


# The swirl numbers a function stands for (the rpm / radial "varies" boxes the OK sends as
# flow_rate_functions) are not needed as numbers, as the operation judges it (inlet_types).
_swirlValues_before_functions = FlowRateInletDialog._swirlValues


def _swirlValuesWithFunctions(self):
    swirl = self._ui.flowRateProfile.currentData() == 'swirl'
    functions = tuple(name for name, box in (('rpm', getattr(self, '_rpmVaries', None)),
                                             ('radialVelocity', getattr(self, '_radialVaries', None)))
                      if swirl and box is not None and box.isChecked())
    return _inlets.swirl_values(self._ui.flowRateProfile.currentData(),
                                {leaf: e.text() for leaf, e in self._swirlEdits.items()},
                                {'swirl_vector': self.tr('Swirl {0}: three numbers (a non-zero axis), or empty.'),
                                 'swirl_number': self.tr('Swirl {0}: a number is needed.')}, functions=functions)


_swirlValuesWithFunctions.__wrapped__ = _swirlValues_before_functions
FlowRateInletDialog._swirlValues = _swirlValuesWithFunctions


# ------------------------------------------------- GW.6 widget audit bc/03 (owner-approved, 2026-12-07; module tail)
# Layout only (out_D2 bc/03_flowRateInlet, Gemini's layout): Flow Rate = Specification method, then the value row
# of that method in one position (mass flow rate moved up from the bottom), the per-phase rows, then 'Varies in
# time' as a plain check row (its Function1 editor shows when ticked); a 'Velocity Profile' group (profile, swirl
# rows); a 'Flow Rate Ramp' group whose start / duration / shape / reverse rows are hidden until 'Ramp up flow rate'
# is ticked; then Turbulence, Temperature, the conditional groups and one closed Advanced section with the
# Pressure treatment and the Initial patch velocity (opens by itself when either is not the default).
# Every control keeps its objectName, load and save path. Appended so no cited line moves (FF-H712).
_FlowRateInletDialog_init_noGW6 = FlowRateInletDialog.__init__


def _FlowRateInletDialog_init_gw6(self, *args, **kwargs):
    _FlowRateInletDialog_init_noGW6(self, *args, **kwargs)
    _gw6FlowRateLayout(self)


def _gw6FlowRateLayout(self):
    from PySide6.QtWidgets import QGroupBox, QVBoxLayout
    from .bc_layout import AdvancedSection
    ui = self._ui
    vbox = ui.verticalLayout
    # the value row of every method directly under the method
    vbox.removeWidget(ui.massFlowRateWidget)
    vbox.insertWidget(vbox.indexOf(ui.widget_3) + 1, ui.massFlowRateWidget)
    ui.label.setText(self.tr('Specification method'))
    ui.label_2.setText(self.tr('Volume flow rate (m³/s)'))
    ui.label_3.setText(self.tr('Mass flow rate (kg/s)'))
    ui.label_meanVelocity.setText(self.tr('Mean velocity (m/s)'))
    # 'Varies in time' is a check row of Flow Rate, not a box of its own
    box = self._rateFunction1Box
    _gw6Unbox(box)
    vbox.removeWidget(box)
    at = vbox.indexOf(self._phaseInletWidget) if vbox.indexOf(self._phaseInletWidget) >= 0 \
        else vbox.indexOf(ui.meanVelocityWidget)
    vbox.insertWidget(at + 1, box)
    body = ui.dialogContents.layout()
    flowAt = body.indexOf(ui.flowRate)
    # Velocity Profile group
    profile = QGroupBox(self.tr('Velocity Profile'), ui.dialogContents)
    profile.setObjectName('velocityProfileGroup')
    pv = QVBoxLayout(profile)
    ui.label_flowRateProfile.setText(self.tr('Velocity profile'))
    sform = self._swirlWidget.layout()                     # each 'varies' check row under its own value
    rbox = self.findChild(QGroupBox, 'swirlRadialVelocityFunction2Group')
    for b in (self.findChild(QGroupBox, 'swirlRpmFunction1Group'), rbox):
        if b is not None:
            _gw6Unbox(b)
    if rbox is not None:
        row, _ = sform.getWidgetPosition(rbox)
        taken = sform.takeRow(row)
        after, _ = sform.getWidgetPosition(self._swirlEdits['radialVelocity'])
        sform.insertRow(after + 1, taken.fieldItem.widget())
    for w in (ui.flowRateProfileWidget, self._swirlWidget):
        hidden = w.isHidden()
        vbox.removeWidget(w)
        pv.addWidget(w)
        w.setHidden(hidden)
    body.insertWidget(flowAt + 1, profile)
    # Flow Rate Ramp group; its rows hidden until the ramp is ticked
    ramp = QGroupBox(self.tr('Flow Rate Ramp'), ui.dialogContents)
    ramp.setObjectName('flowRateRampGroup')
    rv = QVBoxLayout(ramp)
    vbox.removeWidget(self._rampWidget)
    rv.addWidget(self._rampWidget)
    self._rampWidget.show()
    body.insertWidget(flowAt + 2, ramp)
    form = self._rampWidget.layout()
    rlabels = {self._rampStart: self.tr('Start time (s)'), self._rampDuration: self.tr('Duration (s)'),
               self._rampShape: self.tr('Shape')}
    for field, text in rlabels.items():
        label = form.labelForField(field)
        if label is not None:
            label.setText(text)

    def showRamp(on):
        for field in (self._rampStart, self._rampDuration, self._rampShape, self._rampReverse):
            form.setRowVisible(field, on)
    self._rampEnable.toggled.connect(showRamp)
    showRamp(self._rampEnable.isChecked())
    # one closed Advanced section at the end: Pressure treatment, Initial patch velocity
    adv = AdvancedSection(ui.dialogContents, 'inletAdvanced', self.tr('Advanced'))
    for w in (self._inletPressureWidget, self._velocitySeedWidget):
        body.removeWidget(w)
        _gw6Unbox(w)
        adv.addWidget(w)
    seedForm = self._velocitySeedWidget.layout()
    seedLabel = seedForm.labelForField(self._velocitySeedWidget._seed)
    if seedLabel is not None:
        seedLabel.setText(self.tr('Initial patch velocity (x y z) [m/s]'))
    body.addWidget(adv)
    self._advancedSection = adv
    adv.openIf((self._inletPressureWidget._treatment.currentData() or 'fieldDefault') != 'fieldDefault'
               or bool(self._velocitySeedWidget._seed.text().strip()))


def _gw6Unbox(box):
    """A group box drawn as plain rows of the group it sits in (no title, no frame)."""
    box.setTitle('')
    box.setFlat(True)
    box.setStyleSheet('QGroupBox { border: none; margin: 0px; padding: 0px; }')
    box.layout().setContentsMargins(0, 0, 0, 0)


_FlowRateInletDialog_init_gw6.__wrapped__ = _FlowRateInletDialog_init_noGW6
FlowRateInletDialog.__init__ = _FlowRateInletDialog_init_gw6


# ------------------------------------------------- GW.7 PF-17 (2026-12-11; module tail, FF-H712)
# The inlet value of the viscoelastic stress sigma (group viscoelastic_stress), shown only where the region solves it.
_FlowRateInletDialog_init_before_pf17 = FlowRateInletDialog.__init__


def _FlowRateInletDialog_init_pf17(self, *args, **kwargs):
    _FlowRateInletDialog_init_before_pf17(self, *args, **kwargs)
    from .viscoelastic_stress_widget import addTo
    addTo(self, 'flowRateInlet')


_FlowRateInletDialog_init_pf17.__wrapped__ = _FlowRateInletDialog_init_before_pf17
FlowRateInletDialog.__init__ = _FlowRateInletDialog_init_pf17
