#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging

import qasync
from PySide6.QtCore import QObject

logger = logging.getLogger(__name__)

from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox
from widgets.simple_sheet_dialog import SimpleSheetDialog

from foamflow.base.base import SpatialVectorList, TemporalVectorList, TemporalScalarList
from foamflow.base.boundary.boundary_patch import VelocityInletPatch
from foamflow.base.xml_helper import Vector
from foamflow.base.boundary.velocity_inlet import VelocitySpecification, VelocityProfile, CoordinateSystem
from foamflow.base.boundary.velocity_inlet import VelocityInlet
from foamflow.base.boundary.velocity_inlet import InletVelocity, VelocityMagnitude, VelocityComponentCartesian
from foamflow.base.boundary.velocity_inlet import LocalCylindricalTemporalDistribution, VelocityLocalCylindrical
from foamflow.base.boundary.velocity_inlet import LocalCylindricalConstant
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.region_db import RegionDB
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .velocity_inlet_dialog_ui import Ui_VelocityInletDialog
from .conditional_widget_helper import ConditionalWidgetHelper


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

        self._indexes = {p: self._combo.findData(p) for p in VelocityProfile}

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
            self._combo.model().item(self._indexes[profile]).setEnabled(enabled)
        if not enabled and self._combo.currentData() in self._CARTESIAN_ONLY:
            self._combo.setCurrentIndex(self._indexes[VelocityProfile.CONSTANT])

    def setInterstitialEnabled(self, enabled):
        for profile in self._PHASE_ONLY:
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

        self._profileTypeCombo = ProfileTypeComboBox(self._ui.profileType)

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

        self._connectSignalsSlots()
        self._load()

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
        self._mappedInterpolationScheme.setObjectName('mappedInterpolationScheme')
        mform.addRow(self.tr('Interpolation Scheme'), self._mappedInterpolationScheme)
        layout.addWidget(self._mappedSchemeGroup)

        from .expression_boundary_widget import ExpressionBoundaryWidget
        self._expressionWidget = ExpressionBoundaryWidget()
        layout.addWidget(self._expressionWidget)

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

        try:
            velocityInlet = VelocityInlet(
                velocity=InletVelocity(specificationMethod=self._ui.velocitySpecificationMethod.currentData(),
                                       coordinateSystem=self._ui.coordinateSystem.currentData()))

            profile = VelocityProfile(self._ui.profileType.currentData())

            if velocityInlet.velocity.specificationMethod == VelocitySpecification.MAGNITUDE:
                velocityInlet.velocity.magnitude = VelocityMagnitude(profile=profile)
                if profile == VelocityProfile.CONSTANT:
                    velocityInlet.velocity.magnitude.constant = str(
                        PFloat(self._ui.velocityMagnitude.text(), self.tr('Velocity Magnitude')))
                elif profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
                    velocityInlet.velocity.magnitude.temporalDistribution.piecewiseLinear = self._magnitudeTemporalDistribution
            elif velocityInlet.velocity.coordinateSystem == CoordinateSystem.CARTESIAN:
                velocityInlet.velocity.component = VelocityComponentCartesian(profile=profile)
                if profile == VelocityProfile.CONSTANT:
                    velocityInlet.velocity.component.constant = Vector(
                        x=PFloat(self._ui.xVelocity.text(), self.tr('X-Velocity')),
                        y=PFloat(self._ui.yVelocity.text(), self.tr('Y-Velocity')),
                        z=PFloat(self._ui.zVelocity.text(), self.tr('Z-Velocity')))
                elif profile == VelocityProfile.SPATIAL_DISTRIBUTION:
                    velocityInlet.velocity.component.spatialDistribution = self._componentSpatialDistribution
                elif profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
                    velocityInlet.velocity.component.temporalDistribution.piecewiseLinear = self._componentTemporalDistribution
                elif profile == VelocityProfile.TURBULENT_INLET:
                    velocityInlet.velocity.component.constant = Vector(
                        x=PFloat(self._ui.xVelocity.text(), self.tr('X-Velocity')),
                        y=PFloat(self._ui.yVelocity.text(), self.tr('Y-Velocity')),
                        z=PFloat(self._ui.zVelocity.text(), self.tr('Z-Velocity')))
                    velocityInlet.velocity.component.fluctuationScale = Vector(
                        x=PFloat(self._fluctuationX.text(), self.tr('Fluctuation X')),
                        y=PFloat(self._fluctuationY.text(), self.tr('Fluctuation Y')),
                        z=PFloat(self._fluctuationZ.text(), self.tr('Fluctuation Z')))
                elif profile == VelocityProfile.MAPPED_INTERNAL_VALUE:
                    velocityInlet.velocity.component.constant = Vector(
                        x=PFloat(self._ui.xVelocity.text(), self.tr('X-Velocity')),
                        y=PFloat(self._ui.yVelocity.text(), self.tr('Y-Velocity')),
                        z=PFloat(self._ui.zVelocity.text(), self.tr('Z-Velocity')))
                    velocityInlet.velocity.component.mappedInterpolationScheme = \
                        self._mappedInterpolationScheme.text().strip() or 'cell'
                elif profile == VelocityProfile.CODED:
                    valid, msg = self._expressionWidget.validate()
                    if not valid:
                        await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                        return
                    velocityInlet.velocity.component.codedType = self._expressionWidget.codedType()
                    velocityInlet.velocity.component.codedName = self._expressionWidget.name()
                    velocityInlet.velocity.component.codeInclude = self._expressionWidget.codeInclude()
                    velocityInlet.velocity.component.code = self._expressionWidget.code()
            else:
                velocityInlet.velocity.localCylindrical = VelocityLocalCylindrical(
                    profile=profile,
                    axisOrigin=self._ui.axisOrigin.vector(self.tr('Axis Origin')),
                    axisDirection=self._ui.axisDirection.vector(self.tr('Axis Direction')))
                if profile == VelocityProfile.CONSTANT:
                    velocityInlet.velocity.localCylindrical.constant = LocalCylindricalConstant(
                        axialVelocity=str(PFloat(self._ui.axialVelocity.text(), self.tr('Axial Velocity'))),
                        radialVelocity=str(PFloat(self._ui.radialVelocity.text(), self.tr('Radiant Velocity'))),
                        angularSpeed=str(PFloat(self._ui.angularSpeed.text(), self.tr('Angular Speed'))))
                elif profile == VelocityProfile.TEMPORAL_DISTRIBUTION:
                    velocityInlet.velocity.localCylindrical.temporalDistribution = self._velocityComponents

            data = VelocityInletPatch(
                velocityInet=velocityInlet,
                userDefinedScalars=self._scalarsWidget.data(),
                species=self._speciesWidget.data(),
                turbulence=self._turbulenceWidget.data(),
                temperature=self._temperatureWidget.data())

            writer = CoreDBWriter()
            if not self._turbulenceWidget.appendToWriter(writer):
                return

            if not await self._volumeFractionWidget.appendToWriter(writer, self._xpath + '/volumeFractions'):
                return

            BoundaryService.updateBoundaryCondition(self._bcid, data, writer)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        # The inlet pressure treatment is an OPTIONAL element (absent = default),
        # so it is written directly rather than through CoreDBWriter, which
        # cannot create or remove one.
        try:
            with coredb.CoreDB() as db:
                self._inletPressureWidget.appendToWriter(db)
        except Exception as e:
            await AsyncMessageBox().information(
                self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _connectSignalsSlots(self):
        self._ui.velocitySpecificationMethod.currentIndexChanged.connect(self._onSpecificationMethodChanged)
        self._ui.coordinateSystem.currentIndexChanged.connect(self._onCoordinateSystemChanged)
        self._ui.profileType.currentIndexChanged.connect(self._updateVelocitySettings)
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
        self._ui.profileType.setCurrentIndex(self._ui.profileType.findData(profile))

        self._ui.xVelocity.setText(db.getValue(xpath + '/velocity/component/constant/x'))
        self._ui.yVelocity.setText(db.getValue(xpath + '/velocity/component/constant/y'))
        self._ui.zVelocity.setText(db.getValue(xpath + '/velocity/component/constant/z'))
        self._ui.velocityMagnitude.setText(db.getValue(xpath + '/velocity/magnitudeNormal/constant'))

        self._fluctuationX.setText(db.getValue(xpath + '/velocity/component/fluctuationScale/x'))
        self._fluctuationY.setText(db.getValue(xpath + '/velocity/component/fluctuationScale/y'))
        self._fluctuationZ.setText(db.getValue(xpath + '/velocity/component/fluctuationScale/z'))
        self._mappedInterpolationScheme.setText(db.getValue(xpath + '/velocity/component/mappedInterpolationScheme'))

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
            if ModelsDB.isEulerEulerModel():
                return True
            from foamflow.openfoam.v13.euler_bc_policy import is_dense_particle_carrier
            return is_dense_particle_carrier()
        except Exception:
            logger.debug('could not determine whether the interstitial inlet '
                         'profile applies; leaving it disabled', exc_info=True)
            return False

    def _updateProfileOptions(self):
        self._profileTypeCombo.setSpatialDistributionEnabled(
            self._ui.velocitySpecificationMethod.currentData() == VelocitySpecification.COMPONENT
            and self._ui.coordinateSystem.currentData() == CoordinateSystem.CARTESIAN)
        self._profileTypeCombo.setInterstitialEnabled(self._interstitialApplies())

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
        # as the mean reference / target average, so show it for them too.
        self._ui.componentConstant.setVisible(
            isCartesian and profile in (VelocityProfile.CONSTANT,
                                        VelocityProfile.TURBULENT_INLET,
                                        VelocityProfile.MAPPED_INTERNAL_VALUE))
        self._fluctuationScaleGroup.setVisible(isCartesian and profile == VelocityProfile.TURBULENT_INLET)
        self._mappedSchemeGroup.setVisible(isCartesian and profile == VelocityProfile.MAPPED_INTERNAL_VALUE)
        self._expressionWidget.setVisible(isCartesian and profile == VelocityProfile.CODED)
        self._ui.magnitudeConsant.setVisible(isMagnitude and profile == VelocityProfile.CONSTANT)
        self._ui.spatialDistribution.setVisible(isCartesian and profile == VelocityProfile.SPATIAL_DISTRIBUTION)
        self._ui.cartesianTemporalDistribution.setVisible(
            not isCylindrical and profile == VelocityProfile.TEMPORAL_DISTRIBUTION)
        self._ui.localCylindricalConstant.setVisible(isCylindrical and profile == VelocityProfile.CONSTANT)
        self._ui.localCylindricalTemporalDistribution.setVisible(
            isCylindrical and profile == VelocityProfile.TEMPORAL_DISTRIBUTION)
        self._ui.localCylindrical.setVisible(isCylindrical)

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

        dialog = SimpleSheetDialog(self, self.tr('Spatial Distribution'), ['t', 'u', 'v', 'ω'],
                                   self._velocityComponents.data())
        try:
            self._velocityComponents = LocalCylindricalTemporalDistribution(await dialog.show())
        except asyncio.exceptions.CancelledError:
            return
