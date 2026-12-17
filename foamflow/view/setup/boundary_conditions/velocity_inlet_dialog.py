#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging

import qasync
from PySide6.QtCore import QObject

logger = logging.getLogger(__name__)

from widgets.async_message_box import AsyncMessageBox
from widgets.simple_sheet_dialog import SimpleSheetDialog

from foamflow.base.base import SpatialVectorList, TemporalVectorList, TemporalScalarList
from foamflow.base.xml_helper import Vector
from foamflow.base.boundary.velocity_inlet import VelocitySpecification, VelocityProfile, CoordinateSystem
from foamflow.base.boundary.velocity_inlet import LocalCylindricalTemporalDistribution
from foamflow.commands.boundary import _bsteps, inlet_groups as _inlet
from foamflow.commands.boundary import temperature as _temp
from foamflow.commands.boundary import velocity_inlet as _vi
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.libdb import ValueException
from foamflow.coredb.libdb import dbErrorToMessage
from foamflow.coredb.region_db import RegionDB
from foamflow.services.region.region_service import RegionService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .velocity_inlet_dialog_ui import Ui_VelocityInletDialog
from .conditional_widget_helper import ConditionalWidgetHelper
from .phase_inlet_widget import PhaseInletWidget


class ProfileTypeComboBox(QObject):
    def __init__(self, combo):
        super().__init__()

        self._combo = combo
        self._indexes = None

        self._combo.addItem(self.tr("Constant"), VelocityProfile.CONSTANT)
        self._combo.addItem(self.tr("Spatial Distribution"), VelocityProfile.SPATIAL_DISTRIBUTION)
        self._combo.addItem(self.tr("Temporal Distribution"), VelocityProfile.TEMPORAL_DISTRIBUTION)
        self._combo.addItem(self.tr("Turbulent Inlet (LES synthetic eddy)"), VelocityProfile.TURBULENT_INLET)
        self._combo.addItem(self.tr("Mapped Internal (recycling/developed)"), VelocityProfile.MAPPED_INTERNAL_VALUE)
        self._combo.addItem(self.tr("External Mapped Data (boundaryData)"), VelocityProfile.EXTERNAL_MAPPED)
        self._combo.addItem(self.tr("Coded (expression)"), VelocityProfile.CODED)
        # u.py has honoured this profile for the multiphaseEuler continuous phase
        # and the dense-particle carrier for some time, and it is in the XSD, but
        # no combo item offered it (Appendix-A F-6). It emits v13's
        # interstitialInletVelocity: the stated superficial velocity divided by
        # the local phase fraction, which is how a fluidised-bed gas distributor
        # is specified.
        self._combo.addItem(self.tr("Interstitial (superficial U / alpha)"),
                            VelocityProfile.INTERSTITIAL_INLET_VELOCITY)
        # GAP-JOIN-3: needs a mapped mesh patch (mappedValueFvPatchField.C:150-160);
        # only the Mapped dialog of a `mapped` patch enables it.
        self._combo.addItem(self.tr("Mapped Value (from the sample patch)"), VelocityProfile.MAPPED_VALUE)
        # GAP-V03-27 / GAP-V03-28: also mapped-patch only (validateMapForField, differentPatch)
        self._combo.addItem(self.tr("Mapped Flow Rate (normal velocity from the sample patch)"),
                            VelocityProfile.MAPPED_FLOW_RATE_VELOCITY)
        self._combo.addItem(self.tr("Mapped Velocity and Flux (from the sample patch)"),
                            VelocityProfile.MAPPED_VELOCITY_FLUX)

        self._indexes = {p: self._combo.findData(p) for p in VelocityProfile}
        for _p in self._MAPPED_PATCH_ONLY:  # GAP-JOIN-3, GAP-V03-27, GAP-V03-28
            self._combo.model().item(self._indexes[_p]).setEnabled(False)

    # These profiles are only meaningful for a Cartesian component inlet.
    _CARTESIAN_ONLY = (VelocityProfile.SPATIAL_DISTRIBUTION,
                       VelocityProfile.TURBULENT_INLET,
                       VelocityProfile.MAPPED_INTERNAL_VALUE,
                       VelocityProfile.EXTERNAL_MAPPED,
                       VelocityProfile.CODED)

    # Interstitial velocity divides by alpha.<phase>, so it means nothing without
    # a phase to divide by. u.py only takes the branch for multiphaseEuler or the
    # dense-particle carrier; offering it anywhere else would be a silent
    # fallback to plain fixedValue.
    _PHASE_ONLY = (VelocityProfile.INTERSTITIAL_INLET_VELOCITY,)

    def setSpatialDistributionEnabled(self, enabled):
        for profile in self._CARTESIAN_ONLY:
            # FA-A05-9: an unavailable profile is hidden from the list, not greyed out
            self._combo.view().setRowHidden(self._indexes[profile], not enabled)
            self._combo.model().item(self._indexes[profile]).setEnabled(enabled)   # RV-MON-6: nor by keyboard
        if not enabled and self._combo.currentData() in self._CARTESIAN_ONLY:
            self._combo.setCurrentIndex(self._indexes[VelocityProfile.CONSTANT])

    _MAPPED_PATCH_ONLY = (VelocityProfile.MAPPED_VALUE, VelocityProfile.MAPPED_FLOW_RATE_VELOCITY,
                          VelocityProfile.MAPPED_VELOCITY_FLUX)

    def setMappedValueEnabled(self, enabled):
        for _p in self._MAPPED_PATCH_ONLY:
            self._combo.model().item(self._indexes[_p]).setEnabled(enabled)
        if not enabled and self._combo.currentData() in self._MAPPED_PATCH_ONLY:
            self._combo.setCurrentIndex(self._indexes[VelocityProfile.CONSTANT])

    def setInterstitialEnabled(self, enabled):
        for profile in self._PHASE_ONLY:
            self._combo.view().setRowHidden(self._indexes[profile], not enabled)
            self._combo.model().item(self._indexes[profile]).setEnabled(enabled)
        if not enabled and self._combo.currentData() in self._PHASE_ONLY:
            self._combo.setCurrentIndex(self._indexes[VelocityProfile.CONSTANT])

    def setCurrentData(self, data):
        self._combo.setCurrentIndex(self._indexes[data])

    def currentData(self):
        return self._combo.currentData()


class VelocityInletDialog(ResizableDialog):
    RELATIVE_XPATH = '/velocityInlet'

    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_VelocityInletDialog()
        self._ui.setupUi(self)

        # P3-C: Enforce minimum boundaries
        self.setMinimumSize(600, 500)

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
        apply_numeric_validator_with_feedback(self._ui.xVelocity, 'velocity', self.tr('X-Velocity'), xpath=self._xpath + '/velocity/x')
        apply_numeric_validator_with_feedback(self._ui.yVelocity, 'velocity', self.tr('Y-Velocity'), xpath=self._xpath + '/velocity/y')
        apply_numeric_validator_with_feedback(self._ui.zVelocity, 'velocity', self.tr('Z-Velocity'), xpath=self._xpath + '/velocity/z')
        apply_numeric_validator_with_feedback(self._ui.velocityMagnitude, 'velocity', self.tr('Velocity Magnitude'), xpath=self._xpath + '/velocity/magnitude')
        apply_numeric_validator_with_feedback(self._ui.axialVelocity, 'velocity', self.tr('Axial Velocity'))
        apply_numeric_validator_with_feedback(self._ui.radialVelocity, 'velocity', self.tr('Radial Velocity'))
        apply_numeric_validator_with_feedback(self._ui.angularSpeed, 'generic', self.tr('Angular Speed'))

        self._profileTypeCombo = ProfileTypeComboBox(self._ui.velocityProfileType)

        self._turbulenceWidget = None
        self._temperatureWidget = None
        self._volumeFractionWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None

        self._componentSpatialDistribution = None
        self._componentTemporalDistribution = None
        self._magnitudeTemporalDistribution = None
        self._velocityComponents = None
        self._dialog = None

        layout = self._ui.dialogContents.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._turbulenceWidget = ConditionalWidgetHelper.turbulenceWidget(self._xpath, layout)
        self._temperatureWidget = ConditionalWidgetHelper.temperatureWidget(self._xpath, bcid, layout)
        self._volumeFractionWidget = ConditionalWidgetHelper.volumeFractionWidget(rname, layout)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)
        self._inletPressureWidget = ConditionalWidgetHelper.inletPressureWidget(
            self._xpath, '/velocityInlet', layout)

        self._ui.velocitySpecificationMethod.addItem(self.tr("Component"),
                                                     VelocitySpecification.COMPONENT)
        self._ui.velocitySpecificationMethod.addItem(self.tr("Magnitude, Normal to Boundary"),
                                                     VelocitySpecification.MAGNITUDE)

        self._ui.coordinateSystem.addItem(self.tr('Cartesian'), CoordinateSystem.CARTESIAN)
        self._ui.coordinateSystem.addItem(self.tr('Local Cylindrical'), CoordinateSystem.LOCAL_CYLINDRICAL)

        self._buildExtraProfileWidgets(layout)
        self._buildPhaseInlet()

        self._connectSignalsSlots()
        self._load()

    def _buildPhaseInlet(self):
        # D9 FA-RF2-3: multiphaseEuler takes one inlet velocity per phase (U.<phase>),
        # shown in the Velocity group in place of the single velocity.
        self._phaseInletWidget = PhaseInletWidget(self._bcid, '/velocityInlet')
        if self._phaseInletWidget.on():
            group = self._ui.componentConstant.parentWidget().layout()
            group.insertWidget(group.indexOf(self._ui.componentConstant) + 1, self._phaseInletWidget)
            self._phaseInletWidget.bindFractions(self._volumeFractionWidget)

    # D9 FA-RF2-3: on multiphaseEuler the writer uses only these profiles of a
    # Cartesian component inlet (u.py _eulerInletU); the rest would write the
    # phase velocity anyway, so they are not offered there.
    _EULER_PROFILES = (VelocityProfile.CONSTANT, VelocityProfile.MAPPED_INTERNAL_VALUE,
                       VelocityProfile.MAPPED_VALUE, VelocityProfile.INTERSTITIAL_INLET_VELOCITY)

    def _restrictForEuler(self):
        if not self._phaseInletWidget.on():
            return
        for combo, data in ((self._ui.velocitySpecificationMethod, VelocitySpecification.MAGNITUDE),
                            (self._ui.coordinateSystem, CoordinateSystem.LOCAL_CYLINDRICAL)):
            index = combo.findData(data)
            if index >= 0:
                combo.model().item(index).setEnabled(False)
                if combo.currentIndex() == index:
                    combo.setCurrentIndex(0)
        combo = self._ui.velocityProfileType
        for i in range(combo.count()):
            if combo.itemData(i) not in self._EULER_PROFILES:
                combo.model().item(i).setEnabled(False)
        if combo.currentData() not in self._EULER_PROFILES:
            combo.setCurrentIndex(combo.findData(VelocityProfile.CONSTANT))

    def _phaseInletShown(self, profile) -> bool:
        return self._phaseInletWidget.on() and profile in (
            VelocityProfile.CONSTANT, VelocityProfile.INTERSTITIAL_INLET_VELOCITY)

    def _buildExtraProfileWidgets(self, layout):
        # LES turbulentInlet + recycling mappedInternalValue profiles reuse the
        # component `constant` vector (mean/reference/average) and add these extra
        # fields. Built programmatically to avoid regenerating the .ui.
        from PySide6.QtWidgets import QGroupBox, QFormLayout, QLineEdit
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback

        self._fluctuationScaleGroup = QGroupBox(self.tr('Fluctuation Scale (RMS fraction of reference)'))
        fform = QFormLayout(self._fluctuationScaleGroup)
        self._fluctuationX = QLineEdit('0')
        self._fluctuationX.setObjectName('fluctuationX')
        self._fluctuationY = QLineEdit('0')
        self._fluctuationY.setObjectName('fluctuationY')
        self._fluctuationZ = QLineEdit('0')
        self._fluctuationZ.setObjectName('fluctuationZ')
        apply_numeric_validator_with_feedback(self._fluctuationX, 'generic', self.tr('Fluctuation X'))
        apply_numeric_validator_with_feedback(self._fluctuationY, 'generic', self.tr('Fluctuation Y'))
        apply_numeric_validator_with_feedback(self._fluctuationZ, 'generic', self.tr('Fluctuation Z'))
        fform.addRow(self.tr('X'), self._fluctuationX)
        fform.addRow(self.tr('Y'), self._fluctuationY)
        fform.addRow(self.tr('Z'), self._fluctuationZ)
        layout.addWidget(self._fluctuationScaleGroup)

        self._mappedSchemeGroup = QGroupBox(self.tr('Mapped Sampling'))
        mform = QFormLayout(self._mappedSchemeGroup)
        self._mappedInterpolationScheme = QLineEdit('cell')
        # Not 'mappedInterpolationScheme': turbulence_LES_widget.py owns that
        # name and is mounted in this dialog (b9-11 N4).
        self._mappedInterpolationScheme.setObjectName('velocityMappedInterpolationScheme')
        mform.addRow(self.tr('Interpolation Scheme'), self._mappedInterpolationScheme)
        # FF-P006: v13 needs a mapper for mappedInternalValue; on an ordinary
        # patch the field must carry `offset` or the solver stops at startup.
        from foamflow.view.widgets.vector_widget import VectorWidget
        self._mappedOffset = VectorWidget(self._mappedSchemeGroup)
        self._mappedOffset.setObjectName('mappedOffset')
        self._mappedOffset.setToolTip(self.tr(
            'Vector from each inlet face to the plane the inflow is sampled from, inside the domain, e.g. (0.0495 0 0) in pitzDailyLESDevelopedInlet. OpenFOAM needs it to find the sampled cells on an ordinary patch. (0 0 0) samples the cells next to the inlet. Ignored when the mesh patch is already of type mappedInternal, which carries its own offset.'))
        mform.addRow(self.tr('Sampling Offset (m)'), self._mappedOffset)
        layout.addWidget(self._mappedSchemeGroup)

        # GAP-V08-9: mappedValue `setAverage`; the X/Y/Z velocity above is the
        # initial value and, when this is on, the `average` the sample is scaled to.
        from PySide6.QtWidgets import QCheckBox
        self._mappedValueGroup = QGroupBox(self.tr('Mapped Value'))
        vform = QFormLayout(self._mappedValueGroup)
        self._mappedSetAverage = QCheckBox(self.tr('Scale the sampled velocity to the average above'))
        self._mappedSetAverage.setObjectName('mappedSetAverage')
        vform.addRow(self._mappedSetAverage)
        layout.addWidget(self._mappedValueGroup)

        from .expression_boundary_widget import ExpressionBoundaryWidget
        self._expressionWidget = ExpressionBoundaryWidget()
        layout.addWidget(self._expressionWidget)

        # A4 leftover: the shared turbulence / pressure / expression sub-forms made the
        # contents wider than the dialog default (156 px of sideways scroll)
        from foamflow.view.widgets.narrow_widgets import fitFormsAndCombos
        fitFormsAndCombos(self._ui.dialogContents, 12)

    # The save is the rules of boundary.fields table velocityInlet (commands/boundary/
    # velocity_inlet.py) and group temperature; the groups' widgets queue their own steps
    # on the batch writer, and the pressure treatment and per-phase velocities (groups
    # inlet_pressure and phase_inlets) follow in a second transaction.
    @qasync.asyncSlot()
    async def _accept(self):
        """Check and save, in the dialog's order.

        1. the volume fractions, then the turbulence, temperature, scalar and
           species groups, then the per-phase velocities (a warning each);
        2. the velocity's numbers (the profile's, in the dialog's order); the
           coded profile's name and code (a warning);
        3. the scalars', species', turbulence and temperature values;
        4. the turbulence, per-phase species and volume fractions queue their
           steps on the batch writer (each may refuse with its own box);
        5. the velocity, temperature, scalars and species, the writer and the
           configuration count in one transaction, the boundary's cache row
           reloaded after it;
        6. the pressure treatment and the per-phase velocities.
        """
        valid, msg = self._volumeFractionWidget.validate()
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        valid, msg = ConditionalWidgetHelper.validateWidgets(
            self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        valid, msg = self._phaseInletWidget.validate()  # D9 FA-RF2-3
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        try:
            # the rules of boundary.fields table velocityInlet (commands/boundary/velocity_inlet.py)
            values = _vi.velocity_values(self._velocityTexts(), self._labels())

            coded = None
            if (values['specification'] == _vi.COMPONENT and values['coordinate_system'] == _vi.CARTESIAN
                    and values['profile'] == _vi.CODED):
                valid, msg = self._expressionWidget.validate()
                if not valid:
                    await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                    return
                coded = {'coded_type': self._expressionWidget.codedType(), 'name': self._expressionWidget.name(),
                         'code_include': self._expressionWidget.codeInclude(), 'code': self._expressionWidget.code()}

            scalars = self._scalarsWidget.data()
            species = self._speciesWidget.data()
            self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
            temperature = self._temperatureWidget.data()

            writer = CoreDBWriter()
            if not self._turbulenceWidget.appendToWriter(writer):
                return
            # LWB-054: the per-phase species groups (secondary Euler mixtures)
            # are not part of the species values above; persist them too.
            for phaseWidget in getattr(self._speciesWidget, '_phaseWidgets', []):
                if not await phaseWidget.appendToWriter(writer, self._xpath + '/species'):
                    return

            if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
                return

            db = coredb.CoreDB()
            steps = _vi.steps(db, self._xpath, values, self._tables(), coded=coded)
            steps += self._temperatureSteps(db, temperature)
            steps += _vi.scalars_steps(self._xpath, None if scalars is None
                                       else [(s.scalarID, s.value) for s in scalars])
            if species is not None:
                steps += _vi.species_steps(db, self._xpath, species.mid, [(s.mid, s.value) for s in species.ratios])
            try:
                _bsteps.apply_now(steps + [_bsteps.writer(writer), _bsteps.validate()])
            except ValueException as e:
                raise ValueError(dbErrorToMessage(e)) from e
            finally:
                RegionService.reloadBoundary(self._bcid)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        # The inlet pressure treatment is an OPTIONAL element (absent = default),
        # so it is created or set by its group's steps rather than through
        # CoreDBWriter, which cannot create or remove one.
        try:
            db = coredb.CoreDB()
            _bsteps.apply_now(self._inletPressureWidget.steps(db)
                              + self._phaseInletWidget.steps(db))  # D9 FA-RF2-3
        except Exception as e:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _labels(self):
        return {'constant_x': self.tr('X-Velocity'), 'constant_y': self.tr('Y-Velocity'),
                'constant_z': self.tr('Z-Velocity'), 'magnitude': self.tr('Velocity Magnitude'),
                'fluctuation_x': self.tr('Fluctuation X'), 'fluctuation_y': self.tr('Fluctuation Y'),
                'fluctuation_z': self.tr('Fluctuation Z'), 'mapped_offset': self.tr('Sampling Offset'),
                'axis_origin': self.tr('Axis Origin'), 'axis_direction': self.tr('Axis Direction'),
                'axial_velocity': self.tr('Axial Velocity'), 'radial_velocity': self.tr('Radiant Velocity'),
                'angular_speed': self.tr('Angular Speed')}

    def _velocityTexts(self):
        ui = self._ui
        texts = {'specification': ui.velocitySpecificationMethod.currentData().value,
                 'coordinate_system': ui.coordinateSystem.currentData().value,
                 'profile': VelocityProfile(ui.velocityProfileType.currentData()).value,
                 'constant_x': ui.xVelocity.text(), 'constant_y': ui.yVelocity.text(),
                 'constant_z': ui.zVelocity.text(), 'magnitude': ui.velocityMagnitude.text(),
                 'fluctuation_x': self._fluctuationX.text(), 'fluctuation_y': self._fluctuationY.text(),
                 'fluctuation_z': self._fluctuationZ.text(),
                 'mapped_interpolation_scheme': self._mappedInterpolationScheme.text(),
                 'mapped_set_average': self._mappedSetAverage.isChecked(),
                 'axial_velocity': ui.axialVelocity.text(), 'radial_velocity': ui.radialVelocity.text(),
                 'angular_speed': ui.angularSpeed.text()}
        for name, widget in (('mapped_offset', self._mappedOffset), ('axis_origin', ui.axisOrigin),
                             ('axis_direction', ui.axisDirection)):
            for a, edit in zip('xyz', (widget._x, widget._y, widget._z)):
                texts[f'{name}_{a}'] = edit.text()
        return texts

    def _tables(self):
        def rows(table):
            return None if table is None else table.data()
        return {'spatial_distribution': rows(self._componentSpatialDistribution),
                'component_temporal': rows(self._componentTemporalDistribution),
                'magnitude_temporal': rows(self._magnitudeTemporalDistribution),
                'cylindrical_temporal': rows(self._velocityComponents)}

    def _temperatureSteps(self, db, data):
        """Group temperature's steps of the widget's data() (None: energy off)."""
        if data is None:
            return []
        temporal = data.temporalDistribution
        spec = temporal.specification.value if temporal is not None and temporal.specification is not None else None
        piecewise = temporal.piecewiseLinear if temporal is not None else None
        return _temp.data_steps(
            db, self._xpath + '/temperature', data.profile.value, data.constant, spec,
            None if data.spatialDistribution is None else data.spatialDistribution.data(),
            None if piecewise is None else piecewise.data(),
            temporal.polynomial if temporal is not None else None, data.outletPatch)

    def _connectSignalsSlots(self):
        self._ui.velocitySpecificationMethod.currentIndexChanged.connect(self._onSpecificationMethodChanged)
        self._ui.coordinateSystem.currentIndexChanged.connect(self._onCoordinateSystemChanged)
        self._ui.velocityProfileType.currentIndexChanged.connect(self._updateVelocitySettings)
        self._ui.spatialDistributionEdit.clicked.connect(self._onSpatialDistributionEditClicked)
        self._ui.piecewiseLinearEdit.clicked.connect(self._onPiecewiseLinearEditClicked)
        self._ui.velocityComponentsEdit.clicked.connect(self._onVelocityComponentsEditClicked)
        self._ui.ok.clicked.connect(self._accept)

    def _load(self):
        xpath = self._xpath + self.RELATIVE_XPATH

        db = coredb.CoreDB()

        specification = VelocitySpecification(db.getValue(xpath + '/velocity/specification'))
        self._ui.velocitySpecificationMethod.setCurrentIndex(
            self._ui.velocitySpecificationMethod.findData(specification))
        coordinateSystem = CoordinateSystem(db.getValue(xpath + '/velocity/coordinateSystem'))
        self._ui.coordinateSystem.setCurrentIndex(self._ui.coordinateSystem.findData(coordinateSystem))
        profile = None
        if specification == VelocitySpecification.COMPONENT:
            if coordinateSystem == CoordinateSystem.CARTESIAN:
                profile = VelocityProfile(db.getValue(xpath + '/velocity/component/profile'))
            elif coordinateSystem == CoordinateSystem.LOCAL_CYLINDRICAL:
                profile = VelocityProfile(db.getValue(xpath + '/velocity/localCylindrical/profile'))
        elif specification == VelocitySpecification.MAGNITUDE:
            profile = VelocityProfile(db.getValue(xpath + '/velocity/magnitudeNormal/profile'))
        self._ui.velocityProfileType.setCurrentIndex(self._ui.velocityProfileType.findData(profile))
        self._storedProfile = profile  # Q9 (FF-0777): named by the note when it is no longer offered

        self._ui.xVelocity.setText(db.getValue(xpath + '/velocity/component/constant/x'))
        self._ui.yVelocity.setText(db.getValue(xpath + '/velocity/component/constant/y'))
        self._ui.zVelocity.setText(db.getValue(xpath + '/velocity/component/constant/z'))
        self._ui.velocityMagnitude.setText(db.getValue(xpath + '/velocity/magnitudeNormal/constant'))

        # Both leaves are minOccurs="0" with no migration: a project saved
        # before they existed lacks them, and the widgets keep their defaults.
        if db.exists(xpath + '/velocity/component/fluctuationScale'):
            self._fluctuationX.setText(db.getValue(xpath + '/velocity/component/fluctuationScale/x'))
            self._fluctuationY.setText(db.getValue(xpath + '/velocity/component/fluctuationScale/y'))
            self._fluctuationZ.setText(db.getValue(xpath + '/velocity/component/fluctuationScale/z'))
        if db.exists(xpath + '/velocity/component/mappedInterpolationScheme'):
            self._mappedInterpolationScheme.setText(
                db.getValue(xpath + '/velocity/component/mappedInterpolationScheme'))
        if db.exists(xpath + '/velocity/component/mappedOffset'):
            self._mappedOffset.setVector(
                Vector.fromElement(db.getElement(xpath + '/velocity/component/mappedOffset')))
        if db.exists(xpath + '/velocity/component/mappedSetAverage'):
            self._mappedSetAverage.setChecked(
                db.getValue(xpath + '/velocity/component/mappedSetAverage') == 'true')

        codedBase = xpath + '/velocity/component/coded'
        if db.exists(codedBase + '/type'):
            self._expressionWidget.setValues(
                db.getValue(codedBase + '/type'),
                db.getValue(codedBase + '/name'),
                db.getValue(codedBase + '/codeInclude') if db.exists(codedBase + '/codeInclude') else '',
                db.getValue(codedBase + '/code'))

        self._ui.axialVelocity.setText(db.getValue(xpath + '/velocity/localCylindrical/constant/axialVelocity'))
        self._ui.radialVelocity.setText(db.getValue(xpath + '/velocity/localCylindrical/constant/radialVelocity'))
        self._ui.angularSpeed.setText(db.getValue(xpath + '/velocity/localCylindrical/constant/angularSpeed'))

        self._ui.axisOrigin.setVector(Vector.fromElement(
            db.getElement(xpath + '/velocity/localCylindrical/axisOrigin')))
        self._ui.axisDirection.setVector(Vector.fromElement(
            db.getElement(xpath + '/velocity/localCylindrical/axisDirection')))

        self._turbulenceWidget.load()
        self._temperatureWidget.load()
        self._volumeFractionWidget.load(self._xpath + '/volumeFractions')
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')
        self._phaseInletWidget.load()
        _applyOfferedProfiles(self)  # FF-0777: the Euler restriction, then exactly the command's offer

        self._updateVelocitySettings()

    def _onSpecificationMethodChanged(self):
        self._ui.velocitySettingsType.layout().setRowVisible(
            self._ui.coordinateSystem,
            self._ui.velocitySpecificationMethod.currentData() == VelocitySpecification.COMPONENT)

        self._updateProfileOptions()

    def _onCoordinateSystemChanged(self):
        self._updateProfileOptions()

    def _interstitialApplies(self) -> bool:
        """True only where u.py actually takes the interstitial branch.

        Anywhere else the writer falls through to plain fixedValue, so offering
        the item would be a silent fallback -- the user picks a superficial
        inlet and gets a literal one, with no message.
        """
        try:
            from foamflow.coredb.models_db import ModelsDB
            if ModelsDB.anyEulerEulerRegion():
                return True
            from foamflow.openfoam.v13.euler_bc_policy import is_dense_particle_carrier
            return is_dense_particle_carrier()
        except Exception:
            logger.debug('could not determine whether the interstitial inlet '
                         'profile applies; leaving it disabled', exc_info=True)
            return False

    def _updateProfileOptions(self):
        cartesianComponent = (
            self._ui.velocitySpecificationMethod.currentData() == VelocitySpecification.COMPONENT
            and self._ui.coordinateSystem.currentData() == CoordinateSystem.CARTESIAN)
        self._profileTypeCombo.setSpatialDistributionEnabled(cartesianComponent)
        # FF-P006: interstitialInletVelocity exists only in the component
        # profile enum; magnitudeNormal and localCylindrical profiles are
        # constant|temporalDistribution in the schema, so offering it there
        # saved a value the schema rejects.
        self._profileTypeCombo.setInterstitialEnabled(
            cartesianComponent and self._interstitialApplies())
        _applyOfferedProfiles(self)  # FF-0777: the Euler restriction, then exactly the command's offer

        self._updateVelocitySettings()

    def _updateVelocitySettings(self):
        specification = self._ui.velocitySpecificationMethod.currentData()
        coordinate = self._ui.coordinateSystem.currentData()
        profile = self._profileTypeCombo.currentData()

        isCartesian = False
        isMagnitude = False
        isCylindrical = False

        if specification == VelocitySpecification.MAGNITUDE:
            isMagnitude = True
        elif coordinate == CoordinateSystem.LOCAL_CYLINDRICAL:
            isCylindrical = True
        else:
            isCartesian = True

        # turbulentInlet / mappedInternalValue reuse the component `constant` vector
        # as the mean reference / target average, and interstitialInletVelocity
        # as the superficial inletVelocity (WB-004), so show it for them too.
        self._ui.componentConstant.setVisible(
            isCartesian and profile in (VelocityProfile.CONSTANT,
                                        VelocityProfile.TURBULENT_INLET,
                                        VelocityProfile.MAPPED_INTERNAL_VALUE,
                                        VelocityProfile.MAPPED_VALUE,
                                        VelocityProfile.MAPPED_FLOW_RATE_VELOCITY,
                                        VelocityProfile.MAPPED_VELOCITY_FLUX,
                                        VelocityProfile.INTERSTITIAL_INLET_VELOCITY))
        self._fluctuationScaleGroup.setVisible(isCartesian and profile == VelocityProfile.TURBULENT_INLET)
        self._mappedSchemeGroup.setVisible(isCartesian and profile == VelocityProfile.MAPPED_INTERNAL_VALUE)
        self._mappedValueGroup.setVisible(isCartesian and profile == VelocityProfile.MAPPED_VALUE)
        self._expressionWidget.setVisible(isCartesian and profile == VelocityProfile.CODED)
        self._ui.magnitudeConsant.setVisible(isMagnitude and profile == VelocityProfile.CONSTANT)
        self._ui.spatialDistribution.setVisible(isCartesian and profile == VelocityProfile.SPATIAL_DISTRIBUTION)
        self._ui.cartesianTemporalDistribution.setVisible(
            not isCylindrical and profile == VelocityProfile.TEMPORAL_DISTRIBUTION)
        self._ui.localCylindricalConstant.setVisible(isCylindrical and profile == VelocityProfile.CONSTANT)
        self._ui.localCylindricalTemporalDistribution.setVisible(
            isCylindrical and profile == VelocityProfile.TEMPORAL_DISTRIBUTION)
        self._ui.localCylindrical.setVisible(isCylindrical)
        # D9 FA-RF2-3: the per-phase velocities replace the single one on multiphaseEuler.
        if self._phaseInletWidget.on():
            self._phaseInletWidget.setVisible(isCartesian and self._phaseInletShown(profile))
            if self._phaseInletShown(profile):
                self._ui.componentConstant.setVisible(False)

    @qasync.asyncSlot()
    async def _onSpatialDistributionEditClicked(self):
        if self._componentSpatialDistribution is None:
            self._componentSpatialDistribution = SpatialVectorList.fromElement(
                coredb.CoreDB().getElement(self._xpath + '/velocityInlet/velocity/component/spatialDistribution'))

        dialog = SimpleSheetDialog(self, self.tr('Spatial Distribution'), ['x', 'y', 'z', 'Ux', 'Uy', 'Uz'],
                                   self._componentSpatialDistribution.data())
        try:
            self._componentSpatialDistribution = SpatialVectorList(await dialog.show())
        except asyncio.exceptions.CancelledError:
            return

    @qasync.asyncSlot()
    async def _onPiecewiseLinearEditClicked(self):
        if self._ui.velocitySpecificationMethod.currentData() == VelocitySpecification.COMPONENT:
            if self._componentTemporalDistribution is None:
                self._componentTemporalDistribution = TemporalVectorList.fromElement(
                    coredb.CoreDB().getElement(
                        self._xpath + '/velocityInlet/velocity/component/temporalDistribution/piecewiseLinear'))

            dialog = SimpleSheetDialog(self, self.tr('Temporal Distribution'), ['t', 'Ux', 'Uy', 'Uz'],
                                             self._componentTemporalDistribution.data())
            try:
                self._componentTemporalDistribution = TemporalVectorList(await dialog.show())
            except asyncio.exceptions.CancelledError:
                return
        elif self._ui.velocitySpecificationMethod.currentData() == VelocitySpecification.MAGNITUDE:
            if self._magnitudeTemporalDistribution is None:
                self._magnitudeTemporalDistribution = TemporalScalarList.fromElement(
                    coredb.CoreDB().getElement(
                        self._xpath + '/velocityInlet/velocity/magnitudeNormal/temporalDistribution/piecewiseLinear'))

            dialog = SimpleSheetDialog(self, self.tr('Temporal Distribution'), ['t', 'Umag'],
                                       self._magnitudeTemporalDistribution.data())
            try:
                self._magnitudeTemporalDistribution = TemporalScalarList(await dialog.show())
            except asyncio.exceptions.CancelledError:
                return

    @qasync.asyncSlot()
    async def _onVelocityComponentsEditClicked(self):
        if self._velocityComponents is None:
            self._velocityComponents = LocalCylindricalTemporalDistribution.fromElement(
                coredb.CoreDB().getElement(
                    self._xpath + '/velocityInlet/velocity/localCylindrical/temporalDistribution'))

        dialog = SimpleSheetDialog(self, self.tr('Temporal Distribution'), ['t', 'u', 'v', 'ω (rad/s)'],
                                   self._velocityComponents.data())
        try:
            self._velocityComponents = LocalCylindricalTemporalDistribution(await dialog.show())
        except asyncio.exceptions.CancelledError:
            return


# ------------------------------------------------------- FF-0337 (module tail)
# A value the number check lets through (a ``$q`` parameter in an X/Y/Z
# velocity) that the store refuses as a schema refusal (lxml DocumentInvalid,
# not a ValueException) is shown in the dialog's Input Error box, and the
# dialog stays open with nothing saved, as a ValueException is. Installed at the
# tail so no cited line moves (FF-H712).
import inspect  # noqa: E402

_acceptLettingDocumentInvalidEscape = inspect.unwrap(VelocityInletDialog._accept)


@qasync.asyncSlot()
async def _acceptRefusingDocumentInvalid(self):
    from lxml.etree import DocumentInvalid
    try:
        await _acceptLettingDocumentInvalidEscape(self)
    except DocumentInvalid as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))


VelocityInletDialog._accept = _acceptRefusingDocumentInvalid


# ------------------------------------------------------- BND2 Q2 (owner, 2026-11-19; module tail)
# The dialog's OK is one transaction, all or nothing: the velocity, temperature, scalars, species and
# the widgets' writer, then the pressure treatment and the per-phase velocities (groups inlet_pressure
# and phase_inlets, built from the store as the steps before them left it: _bsteps.later), then a
# Mapped dialog's mapping, then the configuration count. Before, the pressure treatment and the
# per-phase velocities were a second transaction (and the mapping a third), so a refusal there left
# the velocity written and the rest not. The checks run in the dialog's order, as before.
@qasync.asyncSlot()
async def _acceptInOneTransaction(self):
    from lxml.etree import DocumentInvalid
    try:
        await _acceptInOneTransactionBody(self)
    except DocumentInvalid as e:                       # FF-0337, as _acceptRefusingDocumentInvalid
        await AsyncMessageBox().information(self, self.tr('Input Error'), dbErrorToMessage(e))


async def _acceptInOneTransactionBody(self):
    valid, msg = self._volumeFractionWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
        return

    valid, msg = ConditionalWidgetHelper.validateWidgets(
        self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
        return

    valid, msg = self._phaseInletWidget.validate()  # D9 FA-RF2-3
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
        return

    try:
        values = _vi.velocity_values(self._velocityTexts(), self._labels())

        coded = None
        if (values['specification'] == _vi.COMPONENT and values['coordinate_system'] == _vi.CARTESIAN
                and values['profile'] == _vi.CODED):
            valid, msg = self._expressionWidget.validate()
            if not valid:
                await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                return
            coded = {'coded_type': self._expressionWidget.codedType(), 'name': self._expressionWidget.name(),
                     'code_include': self._expressionWidget.codeInclude(), 'code': self._expressionWidget.code()}

        scalars = self._scalarsWidget.data()
        species = self._speciesWidget.data()
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        temperature = self._temperatureWidget.data()
        mapping = self._laterSteps()   # a Mapped dialog's mapping, checked before anything is written

        writer = CoreDBWriter()
        if not self._turbulenceWidget.appendToWriter(writer):
            return
        for phaseWidget in getattr(self._speciesWidget, '_phaseWidgets', []):   # LWB-054
            if not await phaseWidget.appendToWriter(writer, self._xpath + '/species'):
                return

        if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
            return

        db = coredb.CoreDB()
        steps = _vi.steps(db, self._xpath, values, self._tables(), coded=coded)
        steps += self._temperatureSteps(db, temperature)
        steps += _vi.scalars_steps(self._xpath, None if scalars is None
                                   else [(s.scalarID, s.value) for s in scalars])
        if species is not None:
            steps += _vi.species_steps(db, self._xpath, species.mid, [(s.mid, s.value) for s in species.ratios])

        def later(tx):
            # the pressure treatment is an OPTIONAL element (absent = default): created or set by its
            # group's steps, not through CoreDBWriter, which cannot create or remove one
            try:
                return (self._inletPressureWidget.steps(tx) + self._phaseInletWidget.steps(tx)  # D9 FA-RF2-3
                        + (mapping(tx) if mapping else []))
            except (ValueError, ValueException):
                raise
            except Exception as e:                     # noqa: BLE001 - shown in the box, as the second save did
                raise ValueError(str(e)) from e
        try:
            _bsteps.apply_now(steps + [_bsteps.writer(writer), _bsteps.later(later), _bsteps.validate()])
        except ValueException as e:
            raise ValueError(dbErrorToMessage(e)) from e
        finally:
            RegionService.reloadBoundary(self._bcid)
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        return

    self._savedInOneTransaction = True
    self.accept()


def _VelocityInletDialog_laterSteps(self):
    """A subclass's own steps saved in the dialog's transaction, last (``fn(db) -> steps``), or None;
    checked here, before anything is written (a ValueError is shown in the Input Error box)."""
    return None


VelocityInletDialog._laterSteps = _VelocityInletDialog_laterSteps
_acceptInTwoTransactions = VelocityInletDialog._accept
VelocityInletDialog._accept = _acceptInOneTransaction


# ------------------------------------------------------- BND2 B1 (owner, 2026-11-19; module tail)
# VF2 (one operation per OK): the dialog's OK is ONE writing operation, boundary.fields.set with the
# velocity as its values and every part the dialog embeds as a group (coded_velocity, temperature,
# scalars, species with the per-phase mixtures, turbulence, volume_fractions, inlet_pressure,
# phase_inlets, and a Mapped dialog's mapped_patch), all or nothing. The checks run first, in the
# dialog's order, with the dialog's own messages, as before. The former one-transaction body is kept
# for a store the operation does not take (no project open, or an input widget that answered with
# a store write: one_operation.GroupWriter).
_acceptInOneTransactionLocal = _acceptInOneTransactionBody


async def _acceptLocalRefusingDocumentInvalid(self):
    from lxml.etree import DocumentInvalid
    from . import one_operation as _one                # FF-0512: the fallback imports it itself
    try:
        await _acceptInOneTransactionLocal(self)
    except DocumentInvalid as e:                       # FF-0337, as _acceptRefusingDocumentInvalid
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(dbErrorToMessage(e)))


@qasync.asyncSlot()
async def _acceptInOneOperation(self):
    from lxml.etree import DocumentInvalid
    from . import one_operation as _one
    if not _one.routable():
        return await _acceptLocalRefusingDocumentInvalid(self)

    valid, msg = self._volumeFractionWidget.validate()
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    valid, msg = ConditionalWidgetHelper.validateWidgets(
        self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    valid, msg = self._phaseInletWidget.validate()  # D9 FA-RF2-3
    if not valid:
        await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
        return

    try:
        values = _vi.velocity_values(self._velocityTexts(), self._labels())
        groups = {}
        if (values['specification'] == _vi.COMPONENT and values['coordinate_system'] == _vi.CARTESIAN
                and values['profile'] == _vi.CODED):
            valid, msg = self._expressionWidget.validate()
            if not valid:
                await AsyncMessageBox().warning(self, self.tr('Warning'), _one.say(msg))
                return
            groups['coded_velocity'] = {
                'coded_type': self._expressionWidget.codedType(), 'name': self._expressionWidget.name(),
                'code_include': self._expressionWidget.codeInclude(), 'code': self._expressionWidget.code()}

        scalars = self._scalarsWidget.data()
        species = self._speciesWidget.data()
        self._turbulenceWidget.data()  # the k-omega widget's refusal raises here, as before
        temperature = self._temperatureWidget.data()
        mapping = self._mappedGroup()   # a Mapped dialog's mapping, checked before anything is written

        queued = _one.GroupWriter(self._bcid)
        for phaseWidget in getattr(self._speciesWidget, '_phaseWidgets', []):   # LWB-054
            if not await phaseWidget.appendToWriter(queued, self._xpath + '/species'):
                return
        if not await self._volumeFractionWidget.appendToWriter(queued, self._xpath + '/volumeFractions'):
            return
        inputs = queued.groups()
        if inputs is None:
            return await _acceptLocalRefusingDocumentInvalid(self)

        tables = {k: v for k, v in self._tables().items() if v is not None}
        values = _one.applicable(self._bcid, None, {**values, **tables})
        for name, part in (('temperature', _one.temperature_of_data(temperature)),
                           ('scalars', _one.scalars_of_data(scalars)),
                           ('species', {**(_one.species_of_data(species) or {}), **inputs.get('species', {})}),
                           ('turbulence', _one.turbulence_values(self._turbulenceWidget)),
                           ('volume_fractions', inputs.get('volume_fractions')),
                           ('inlet_pressure', {'pressure_treatment': self._inletPressureWidget._treatment.currentData()
                                               or 'fieldDefault', **self._inletPressureWidget.gammaValues()}),  # FF-1119l
                           ('phase_inlets', _one.phase_inlets_of(self._phaseInletWidget)), ('viscoelastic_stress', _one.viscoelastic_stress_of(self)),  # PF-17
                           ('mapped_patch', mapping)):
            if part:
                groups[name] = part
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(e))
        return

    try:
        refused = _one.call('boundary.fields.set', self._bcid, values, groups)
    except DocumentInvalid as e:                       # FF-0337, as _acceptRefusingDocumentInvalid
        refused = dbErrorToMessage(e)
    finally:
        RegionService.reloadBoundary(self._bcid)
    if refused:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _one.say(refused))
        return

    self._savedInOneTransaction = True
    self.accept()


def _VelocityInletDialog_mappedGroup(self):
    """A subclass's group mapped_patch (checked here; a ValueError is shown), or None."""
    return None


VelocityInletDialog._mappedGroup = _VelocityInletDialog_mappedGroup
VelocityInletDialog._accept = _acceptInOneOperation


def _applyOfferedProfiles(self):
    """FF-0777: one rule for the person and the API. After the Euler restriction of the
    specification / coordinate system, the profile items enabled are exactly
    ``commands/boundary/velocity_inlet.offered_profiles`` for this case (the Mapped dialog adds
    the mapped patch); a disabled item carries the command's reason as its tooltip, and a
    current profile no longer offered falls back to Constant."""
    self._restrictForEuler()
    spec = self._ui.velocitySpecificationMethod.currentData()
    coord = self._ui.coordinateSystem.currentData()
    spec, coord = getattr(spec, 'value', spec), getattr(coord, 'value', coord)
    mapped = getattr(self, '_mappedValueApplies', None)
    case = {'euler': _vi.is_euler(), 'interstitial': self._interstitialApplies(),  # = _vi.interstitial_applies
            'mapped_value': bool(mapped and mapped())}
    offered = _vi.offered_profiles(spec, coord, case)
    combo = self._profileTypeCombo._combo
    for i in range(combo.count()):
        profile = getattr(combo.itemData(i), 'value', combo.itemData(i))
        item = combo.model().item(i)
        item.setEnabled(profile in offered)
        item.setToolTip('' if profile in offered else _vi.profile_refusal(profile, spec, coord, case))
    if getattr(combo.currentData(), 'value', combo.currentData()) not in offered:
        combo.setCurrentIndex(combo.findData(VelocityProfile.CONSTANT))
    _showDroppedProfileNote(self, spec, coord, case, offered)


def _droppedProfileNote(self):
    note = getattr(self, '_droppedProfileLabel', None)
    if note is None:
        from PySide6.QtWidgets import QLabel
        note = QLabel(self)
        note.setObjectName('droppedProfileNote')
        note.setWordWrap(True)
        note.setStyleSheet('color: #b8860b;')
        self._ui.velocitySettingsType.layout().addRow(note)
        self._droppedProfileLabel = note
    return note


def _showDroppedProfileNote(self, spec, coord, case, offered):
    """Q9 / FF-0777 (owner decision 2026-12-02): a stored profile the case no longer offers (for example
    after a switch to multiphaseEuler) is not dropped silently. While the combo shows the Constant fallback,
    an inline note names the stored profile, gives offered_profiles' refusal reason, and says what OK and
    Cancel do. Same class as the FF-0074 precedent (no silent physics change)."""
    stored = getattr(self, '_storedProfile', None)
    stored_value = getattr(stored, 'value', stored)
    combo = self._profileTypeCombo._combo
    current = getattr(combo.currentData(), 'value', combo.currentData())
    constant = VelocityProfile.CONSTANT.value
    dropped = bool(stored_value and stored_value != constant and stored_value not in offered
                   and current == constant)
    if not dropped and getattr(self, '_droppedProfileLabel', None) is None:
        return
    note = _droppedProfileNote(self)
    if dropped:
        reason = _vi.profile_refusal(stored_value, spec, coord, case)
        note.setText(self.tr('The stored velocity profile {0} is not offered for this case. {1} OK saves '
                             'Constant; Cancel keeps the stored value (case generation refuses it).').format(
            repr(stored_value), reason))
    note.setVisible(dropped)


VelocityInletDialog._applyOfferedProfiles = _applyOfferedProfiles


# ------------------------------------------------- HO3 wave 3 lane W3A (plan part 3, G5; module tail)
# An opening the .foammesh measured (setup.surfaces, else the patch geometry) shows its area, inward
# normal and hydraulic diameter at the top of the Velocity group, with a flow-rate box and a button:
# velocity = flow rate / area, filled into Magnitude (normal to the surface) or, for Component, along
# the inward normal. Nothing is filled until the person presses it; OK stores through the dialog's own
# operation. The hydraulic diameter is shown only: v13's inlet length scale is the person's.
_VelocityInletDialog_init_noOpening = VelocityInletDialog.__init__


def _VelocityInletDialog_init_w3a(self, parent, bcid):
    _VelocityInletDialog_init_noOpening(self, parent, bcid)
    try:
        _addOpeningOffer(self)
    except Exception:  # noqa: BLE001 - the offer is optional; the dialog works without it
        logger.warning('FoamMesh file opening offer not built', exc_info=True)


def _addOpeningOffer(self):
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget
    from foamflow.base.boundary import handoff_setup
    offer = handoff_setup.openingOffer(BoundaryDB.getBoundaryRegion(self._bcid),
                                       BoundaryDB.getBoundaryName(self._bcid))
    self._openingOffer = offer
    if offer is None:
        return
    text = QLabel(offer['text'], self._ui.velocity)
    text.setObjectName('openingOfferText')
    text.setWordWrap(True)
    self._ui.verticalLayout_2.insertWidget(0, text)
    self._openingOfferText = text
    if offer['area'] is None:
        return
    row = QWidget(self._ui.velocity)
    row.setObjectName('openingOffer')
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(QLabel(self.tr('Flow rate (m³/s)'), row))
    rate = QLineEdit(row)
    rate.setObjectName('openingFlowRate')
    button = QPushButton(self.tr('Fill velocity'), row)
    button.setObjectName('applyOpeningOffer')
    button.setToolTip(self.tr('Velocity = flow rate / the opening\'s area, into Magnitude, or along the '
                              'inward normal for Component. OK stores it.'))
    button.clicked.connect(lambda: _applyOpeningOffer(self))
    layout.addWidget(rate, 1)
    layout.addWidget(button)
    self._ui.verticalLayout_2.insertWidget(1, row)
    self._openingFlowRate = rate
    self._applyOpeningOfferButton = button


def _applyOpeningOffer(self):
    from foamflow.base.boundary import handoff_setup
    offer = getattr(self, '_openingOffer', None)
    if offer is None:
        return
    speed = handoff_setup.velocityFromFlowRate(self._openingFlowRate.text(), offer['area'])
    if speed is None:
        self._openingFlowRate.setToolTip(self.tr('Enter a positive flow rate.'))
        return
    if self._ui.velocitySpecificationMethod.currentData() == VelocitySpecification.COMPONENT:
        if offer['inward'] is None:
            return
        for edit, n in zip((self._ui.xVelocity, self._ui.yVelocity, self._ui.zVelocity), offer['inward']):
            edit.setText(handoff_setup.fmt(speed * float(n)))
    else:
        self._ui.velocityMagnitude.setText(handoff_setup.fmt(speed))


_VelocityInletDialog_init_w3a.__wrapped__ = _VelocityInletDialog_init_noOpening
VelocityInletDialog.__init__ = _VelocityInletDialog_init_w3a


# ------------------------------------------------- HO3 wave 4 lane W4B (module tail)
# The velocity filled from a flow rate depends on the opening's area: when OK stores exactly the velocity
# "Fill velocity" put in, the record keeps {flow rate, area, specification, velocity} by the patch's
# stable id (base/boundary/handoff_dependent.py), so a re-import whose area changed lists this inlet with
# the velocity the same flow rate gives (the value itself stays the person's). Appended so no cited line
# moves (FF-H712).
_applyOpeningOffer_noW4B = _applyOpeningOffer


def _applyOpeningOffer_W4B(self):
    from foamflow.base.boundary import handoff_setup
    _applyOpeningOffer_noW4B(self)
    offer = getattr(self, '_openingOffer', None)
    self._openingApplied = None
    if offer is None or offer.get('area') is None:
        return
    q = self._openingFlowRate.text()
    if handoff_setup.velocityFromFlowRate(q, offer['area']) is None:
        return
    if self._ui.velocitySpecificationMethod.currentData() == VelocitySpecification.COMPONENT:
        if offer.get('inward') is None:
            return
        spec = 'component'
        velocity = [e.text() for e in (self._ui.xVelocity, self._ui.yVelocity, self._ui.zVelocity)]
    else:
        spec, velocity = 'magnitudeNormal', self._ui.velocityMagnitude.text()
    self._openingApplied = {'flowRate': q, 'area': offer['area'], 'specification': spec, 'velocity': velocity}


_applyOpeningOffer_W4B.__wrapped__ = _applyOpeningOffer_noW4B
_applyOpeningOffer = _applyOpeningOffer_W4B

_VelocityInletDialog_accept_noW4B = VelocityInletDialog._accept


@qasync.asyncSlot()
async def _VelocityInletDialog_accept_W4B(self):
    pending = _VelocityInletDialog_accept_noW4B(self)
    if pending is not None and hasattr(pending, '__await__'):
        await pending
    applied = getattr(self, '_openingApplied', None)
    if not applied:
        return
    try:
        from foamflow.base.boundary import handoff_dependent
        if handoff_dependent.recordOpeningFill(self._bcid, applied):
            self._openingApplied = None
    except Exception:  # noqa: BLE001 - the velocity is stored; only its record failed
        logger.warning('the velocity filled from a flow rate was not recorded', exc_info=True)


_VelocityInletDialog_accept_W4B.__wrapped__ = _VelocityInletDialog_accept_noW4B
VelocityInletDialog._accept = _VelocityInletDialog_accept_W4B


# ------------------------------------------------- HO3 lane W5 (owner decision 2026-12-07, item 3; module tail)
# One code path: OK passes the flow rate "Fill velocity" filled from to boundary.fields.set
# (``opening_flow_rate``, through one_operation.EXTRA_PARAMS) while the form still shows exactly the filled
# velocity; the operation fills, checks, writes and records it, as for an API caller. The dialog no longer
# records it after OK (the W4B wrapper above is no longer bound). The button's tooltip says that the filled
# velocity is fixed and points to the Flow Rate Inlet (v13 flowRateInletVelocity) for a held flow rate.
# Appended so no cited line moves (FF-H712).
_addOpeningOffer_noW5 = _addOpeningOffer


def _addOpeningOffer_W5(self):
    from foamflow.base.boundary import handoff_dependent
    _addOpeningOffer_noW5(self)
    button = getattr(self, '_applyOpeningOfferButton', None)
    if button is not None:
        button.setToolTip(button.toolTip() + ' ' + self.tr(handoff_dependent.NATIVE_INLET_NOTE))


_addOpeningOffer_W5.__wrapped__ = _addOpeningOffer_noW5
_addOpeningOffer = _addOpeningOffer_W5


def _openingFlowRateParam(self):
    """The flow rate to pass with OK: the one "Fill velocity" used, while the form still shows the velocity
    it filled (a velocity the person typed since is the person's own, sent without it); else None."""
    applied = getattr(self, '_openingApplied', None)
    if not applied:
        return None
    if self._ui.velocitySpecificationMethod.currentData() == VelocitySpecification.COMPONENT:
        spec = 'component'
        now = [e.text().strip() for e in (self._ui.xVelocity, self._ui.yVelocity, self._ui.zVelocity)]
    else:
        spec, now = 'magnitudeNormal', self._ui.velocityMagnitude.text().strip()
    if spec != applied.get('specification'):
        return None
    filled = applied.get('velocity')
    same = (now == [str(v).strip() for v in filled]) if isinstance(filled, list) else now == str(filled).strip()
    return applied.get('flowRate') if same else None


async def _acceptW5Body(self):
    """OK with the flow rate (or without), through the one operation."""
    from . import one_operation as _one
    q = _openingFlowRateParam(self)
    token = _one.EXTRA_PARAMS.set({'opening_flow_rate': q} if q is not None else {})
    try:
        pending = _VelocityInletDialog_accept_noW4B(self)
        if pending is not None and hasattr(pending, '__await__'):
            await pending
    finally:
        _one.EXTRA_PARAMS.reset(token)
    if getattr(self, '_savedInOneTransaction', False):
        self._openingApplied = None


_VelocityInletDialog_accept_W5 = qasync.asyncSlot()(_acceptW5Body)
_VelocityInletDialog_accept_W5.__wrapped__ = _VelocityInletDialog_accept_noW4B
VelocityInletDialog._accept = VelocityInletDialog._acceptW5Body = _VelocityInletDialog_accept_W5


# ------------------------------------------------- GW.6 widget audit bc/01 (owner-approved, 2026-12-07; module tail)
# Layout only (out_D2 bc/01_velocityInlet, Fable's layout): Velocity = Specification method, Coordinate system,
# Profile type, then the active value row(s) (Ux Uy Uz on one row), the FoamMesh flow-rate helper under a
# 'From the FoamMesh file' sub-heading directly under the values it fills, then the profile-specific groups
# (Fluctuation Scale, Mapped Sampling, Mapped Value, Expression) inside Velocity. The Pressure treatment moves
# into one closed Advanced section at the end, which opens by itself when the stored choice is not the default.
# Every control keeps its objectName, load and save path; visibility stays driven by the combos the save reads.
# Appended so no cited line moves (FF-H712). Shared by the Mapped dialog (a subclass).
_VelocityInletDialog_init_noGW6 = VelocityInletDialog.__init__


def _VelocityInletDialog_init_gw6(self, parent, bcid):
    _VelocityInletDialog_init_noGW6(self, parent, bcid)
    _gw6InletLayout(self)


def _gw6InletLayout(self):
    from PySide6.QtWidgets import QFormLayout, QLabel
    from .bc_layout import AdvancedSection, xyzRow
    ui = self._ui
    # Velocity: method, coordinate system, profile type (the workflow order); family wording
    form = ui.velocitySettingsType.layout()
    row, _ = form.getWidgetPosition(ui.coordinateSystem)
    if row != 1:
        taken = form.takeRow(row)
        form.insertRow(1, taken.labelItem.widget(), taken.fieldItem.widget())
    ui.label.setText(self.tr('Specification method'))
    ui.label_9.setText(self.tr('Coordinate system'))
    ui.label_2.setText(self.tr('Profile type'))
    form.setRowVisible(ui.coordinateSystem,        # re-applied after the move (as _onSpecificationMethodChanged)
                       ui.velocitySpecificationMethod.currentData() == VelocitySpecification.COMPONENT)
    # Ux Uy Uz on one row
    cform = ui.componentConstant.layout()
    for edit in (ui.xVelocity, ui.yVelocity, ui.zVelocity):
        label = cform.labelForField(edit)
        cform.removeWidget(edit)
        if label is not None:
            cform.removeWidget(label)
            label.hide()
    while cform.rowCount():
        cform.removeRow(0)
    cform.addRow(QLabel(self.tr('Velocity (Ux Uy Uz)'), ui.componentConstant),
                 xyzRow(ui.xVelocity, ui.yVelocity, ui.zVelocity, parent=ui.componentConstant, unit='m/s'))
    ui.label_6.setText(self.tr('Velocity magnitude (m/s)'))
    ui.label_10.setText(self.tr('Axial velocity (m/s)'))
    ui.label_11.setText(self.tr('Radial velocity (m/s)'))
    ui.label_12.setText(self.tr('Angular speed, ω (rpm)'))
    ui.label_14.setText(self.tr('Axis origin (x y z)'))
    ui.label_15.setText(self.tr('Axis direction (x y z)'))
    vbox = ui.verticalLayout_2
    # the FoamMesh flow-rate helper: directly under the value rows it fills
    text = getattr(self, '_openingOfferText', None)
    offerRow = getattr(self, '_applyOpeningOfferButton', None)
    offerRow = offerRow.parentWidget() if offerRow is not None else None
    if text is not None:
        heading = QLabel(self.tr('From the FoamMesh file'), ui.velocity)
        heading.setObjectName('openingOfferHeading')
        heading.setStyleSheet('font-weight: bold;')
        at = vbox.indexOf(ui.magnitudeConsant) + 1
        for w in (heading, text, offerRow):
            if w is None:
                continue
            vbox.removeWidget(w)
            vbox.insertWidget(at, w)
            at += 1
        if offerRow is not None:
            rate = getattr(self, '_openingFlowRate', None)
            if rate is not None:
                rate.setToolTip(self.tr('A fill helper, not a stored value: the velocity it gives is stored.'))
    # the profile-specific groups: inside Velocity, under the value rows
    body = ui.dialogContents.layout()
    fx = getattr(self, '_fluctuationX', None)
    if fx is not None:
        fform = self._fluctuationScaleGroup.layout()
        for edit in (self._fluctuationX, self._fluctuationY, self._fluctuationZ):
            label = fform.labelForField(edit)
            fform.removeWidget(edit)
            if label is not None:
                fform.removeWidget(label)
                label.hide()
        while fform.rowCount():
            fform.removeRow(0)
        fform.addRow(QLabel(self.tr('Scale (x y z)'), self._fluctuationScaleGroup),
                     xyzRow(self._fluctuationX, self._fluctuationY, self._fluctuationZ,
                            parent=self._fluctuationScaleGroup))
    for group in (self._fluctuationScaleGroup, self._mappedSchemeGroup, self._mappedValueGroup,
                  self._expressionWidget):
        visible = not group.isHidden()
        body.removeWidget(group)
        group.setParent(ui.velocity)
        vbox.addWidget(group)
        group.setVisible(visible)
    # Pressure treatment: the closed Advanced section, last above OK / Cancel
    pressure = self._inletPressureWidget
    body.removeWidget(pressure)
    adv = AdvancedSection(ui.dialogContents, 'inletAdvanced', self.tr('Advanced'))
    pressure.setTitle('')
    pressure.setFlat(True)
    pressure.setStyleSheet('QGroupBox { border: none; margin: 0px; padding: 0px; }')
    pressure.layout().setContentsMargins(0, 0, 0, 0)
    adv.addWidget(pressure)
    body.addWidget(adv)
    self._advancedSection = adv
    adv.openIf((pressure._treatment.currentData() or 'fieldDefault') != 'fieldDefault')
    self._updateVelocitySettings()


VelocityInletDialog.__init__ = _VelocityInletDialog_init_gw6


# ------------------------------------------------- GW7-T2 (2026-12-10; module tail, FF-H712)
# `_accept.__wrapped__` is the undecorated coroutine of the bound OK (qasync's functools.wraps sets it; the
# material, cell-zone and roundtrip tools rely on it). The W4B / W5 tails pointed it at the PREVIOUS layer, an
# asyncSlot: `asyncio.run(_accept.__wrapped__(d))` then raised "no current event loop", and inspect.unwrap
# skipped the W5 body (the flow-rate hand-off). Point it back at the W5 body; `_VelocityInletDialog_accept_noW4B`
# stays the name of the layer below.
_VelocityInletDialog_accept_W5.__wrapped__ = _acceptW5Body


# ------------------------------------------------- GW.7 PF-17 (2026-12-11; module tail, FF-H712)
# The inlet value of the viscoelastic stress sigma (group viscoelastic_stress), shown only where the region solves it.
_VelocityInletDialog_init_before_pf17 = VelocityInletDialog.__init__


def _VelocityInletDialog_init_pf17(self, *args, **kwargs):
    _VelocityInletDialog_init_before_pf17(self, *args, **kwargs)
    if BoundaryDB.getBoundaryType(self._bcid).value != 'velocityInlet':      # a Mapped dialog: no inlet value here
        return
    from .viscoelastic_stress_widget import addTo
    addTo(self, 'velocityInlet')


_VelocityInletDialog_init_pf17.__wrapped__ = _VelocityInletDialog_init_before_pf17
VelocityInletDialog.__init__ = _VelocityInletDialog_init_pf17
