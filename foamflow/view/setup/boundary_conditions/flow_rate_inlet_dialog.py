#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync

from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.boundary.boundary_patch import FlowRateInletPatch
from foamflow.base.boundary.flow_rate_port import FlowRateSpecification, BoundaryFlowRate
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.boundary_db import BoundaryDB
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.region_db import RegionDB
from foamflow.services.boundary.boundary_service import BoundaryService
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from .conditional_widget_helper import ConditionalWidgetHelper
from .flow_rate_inlet_dialog_ui import Ui_FlowRateInletDialog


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
        self._ui.flowRateSpecificationMethod.addItem(self.tr('Mass Flow Rate'), FlowRateSpecification.MASS_FLOW_RATE)
        self._ui.flowRateSpecificationMethod.addItem(self.tr('Mean Velocity'), FlowRateSpecification.MEAN_VELOCITY)

        # Shape applied to the mean. `constant` is the uniform default; the two
        # boundary-layer profiles are v13's own flowRateInletVelocity options.
        self._ui.flowRateProfile.addItem(self.tr('Uniform'), 'constant')
        self._ui.flowRateProfile.addItem(self.tr('Laminar Boundary Layer'), 'laminarBL')
        self._ui.flowRateProfile.addItem(self.tr('Turbulent Boundary Layer'), 'turbulentBL')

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

        valid, msg = ConditionalWidgetHelper.validateWidgets(
            self._turbulenceWidget, self._temperatureWidget, self._scalarsWidget, self._speciesWidget)
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return

        try:
            specification = self._ui.flowRateSpecificationMethod.currentData()
            flowRate = BoundaryFlowRate(specification=specification)
            if specification == FlowRateSpecification.VOLUME_FLOW_RATE:
                flowRate.volumeFlowRate = str(PFloat(self._ui.volumeFlowRate.text(), self.tr('Volume Flow Rate')))
            elif specification == FlowRateSpecification.MASS_FLOW_RATE:
                flowRate.massFlowRate = str(PFloat(self._ui.massFlowRate.text(), self.tr('Mass Flow Rate')))
            elif specification == FlowRateSpecification.MEAN_VELOCITY:
                flowRate.meanVelocity = str(PFloat(self._ui.meanVelocity.text(), self.tr('Mean Velocity')))
            if specification != FlowRateSpecification.VOLUME_FLOW_RATE:
                flowRate.profile = self._ui.flowRateProfile.currentData()

            writer = CoreDBWriter()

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

            data = FlowRateInletPatch(flowRate=flowRate,
                                      turbulence=self._turbulenceWidget.data())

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
                self._velocitySeedWidget.appendToWriter(db)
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

        self._turbulenceWidget.load()
        self._temperatureWidget.load()
        self._temperatureWidget.freezeProfileToConstant()
        self._volumeFractionWidget.load(self._xpath + '/volumeFractions')
        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')

    def _onFlowRateSpecificationMethodChanged(self):
        specification = self._ui.flowRateSpecificationMethod.currentData()
        self._ui.volumeFlowRateWidget.setVisible(specification == FlowRateSpecification.VOLUME_FLOW_RATE)
        self._ui.massFlowRateWidget.setVisible(specification == FlowRateSpecification.MASS_FLOW_RATE)
        self._ui.meanVelocityWidget.setVisible(specification == FlowRateSpecification.MEAN_VELOCITY)
        # The profile shapes an imposed mean, so it is meaningless for a
        # volumetric rate (v13's flowRateInletVelocity ignores it there).
        self._ui.flowRateProfileWidget.setVisible(
            specification in (FlowRateSpecification.MASS_FLOW_RATE,
                              FlowRateSpecification.MEAN_VELOCITY))
