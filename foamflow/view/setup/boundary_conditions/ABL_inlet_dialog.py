#!/usr/bin/env python
# -*- coding: utf-8 -*-

import qasync
from PySide6.QtWidgets import QDialog

from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox

from foamflow.base.boundary.ABL_inlet import ABLFlowDirection, Vector, AtmosphericBoundaryLayer
from foamflow.base.boundary.ABL_inlet import PasquillStability
from foamflow.base.boundary.boundary_patch import ABLInletPatch
from foamflow.coredb.libdb import xmlToBool
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, FlowDirectionSpecificationMethod
from foamflow.coredb.region_db import RegionDB
from foamflow.services.boundary.boundary_service import BoundaryService
from .ABL_inlet_dialog_ui import Ui_ABLInletDialog
from .conditional_widget_helper import ConditionalWidgetHelper


class ABLInletDialog(QDialog):
    def __init__(self, parent, bcid):
        super().__init__(parent)
        self._ui = Ui_ABLInletDialog()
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
        self._generalXPath = BoundaryDB.ABL_INLET_CONDITIONS_XPATH

        # Apply numeric validators with live feedback
        from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback
        apply_numeric_validator_with_feedback(self._ui.flowDirectionXComponent, 'direction', self.tr('Flow Direction X-Component'))
        apply_numeric_validator_with_feedback(self._ui.flowDirectionYComponent, 'direction', self.tr('Flow Direction Y-Component'))
        apply_numeric_validator_with_feedback(self._ui.flowDirectionZComponent, 'direction', self.tr('Flow Direction Z-Component'))
        
        apply_numeric_validator_with_feedback(self._ui.groundNormalDirectionXComponent, 'direction', self.tr('Ground-Normal Direction X-Component'))
        apply_numeric_validator_with_feedback(self._ui.groundNormalDirectionYComponent, 'direction', self.tr('Ground-Normal Direction Y-Component'))
        apply_numeric_validator_with_feedback(self._ui.groundNormalDirectionZComponent, 'direction', self.tr('Ground-Normal Direction Z-Component'))
        
        apply_numeric_validator_with_feedback(self._ui.referenceFlowSpeed, 'velocity', self.tr('Reference Flow Speed'))
        apply_numeric_validator_with_feedback(self._ui.referenceHeight, 'length', self.tr('Reference Height'))
        apply_numeric_validator_with_feedback(self._ui.surfaceRoughnessLength, 'length', self.tr('Surface Roughness Length'))
        apply_numeric_validator_with_feedback(self._ui.minimumZCoordinate, 'length', self.tr('Minimum z-coordinate'))
        
        apply_numeric_validator_with_feedback(self._ui.latitude, 'angle', self.tr('Latitude'), xpath=self._generalXPath + '/pasquillStability/latitude')
        apply_numeric_validator_with_feedback(self._ui.surfaceHeatFlux, 'generic', self.tr('Surface Heat Flux'), xpath=self._generalXPath + '/pasquillStability/surfaceHeatFlux')
        apply_numeric_validator_with_feedback(self._ui.referenceDensity, 'density', self.tr('Reference Density'), xpath=self._generalXPath + '/pasquillStability/referenceDensity')
        apply_numeric_validator_with_feedback(self._ui.referenceSpecificHeat, 'specific_heat', self.tr('Reference Specific Heat'), xpath=self._generalXPath + '/pasquillStability/referenceSpecificHeat')
        apply_numeric_validator_with_feedback(self._ui.referenceTemperature, 'temperature', self.tr('Reference Temperature'), xpath=self._generalXPath + '/pasquillStability/referenceTemperature')

        # Pasquill patch types are absent only from the Foundation-v13 backend.
        # Preserve the six stored values and expose them again for a backend
        # that declares support.
        from foamflow.openfoam.backend import get_backend
        self._pasquillSupported = self.backendSupportsPasquill(get_backend())
        self._ui.pasquillStability.setVisible(self._pasquillSupported)

        self._scalarsWidget = None
        self._speciesWidget = None

        self._ui.flowDirectionSpecMethod.addItem(self.tr('Direct'),
                                                 FlowDirectionSpecificationMethod.DIRECT)
        self._ui.flowDirectionSpecMethod.addItem(self.tr('Surface-Normal'),
                                                 FlowDirectionSpecificationMethod.SURFACE_NORMAL)

        self._ui.stabilityClass.addItem(self.tr('A: Extremely Unstable'),   'A')
        self._ui.stabilityClass.addItem(self.tr('B: Moderately Unstable'),  'B')
        self._ui.stabilityClass.addItem(self.tr('C: Slightly Unstable'),    'C')
        self._ui.stabilityClass.addItem(self.tr('D: Neutral'),              'D')
        self._ui.stabilityClass.addItem(self.tr('E: Slightly Stable'),      'E')
        self._ui.stabilityClass.addItem(self.tr('F: Moderately Stable'),    'F')

        layout = self._ui.dialogContents.layout()
        rname = BoundaryDB.getBoundaryRegion(bcid)
        self._scalarsWidget = ConditionalWidgetHelper.userDefinedScalarsWidget(rname, layout)
        self._speciesWidget = ConditionalWidgetHelper.speciesWidget(RegionDB.getMaterial(rname), layout)

        self._connectSignalsSlots()
        self._load()

    @qasync.asyncSlot()
    async def _accept(self):
        try:
            specMethod = FlowDirectionSpecificationMethod(self._ui.flowDirectionSpecMethod.currentData())
            if specMethod == FlowDirectionSpecificationMethod.DIRECT:
                flowDirection = ABLFlowDirection(
                    specificationMethod=specMethod,
                    value = Vector(
                        x=PFloat(self._ui.flowDirectionXComponent.text(), self.tr("Flow Direction X-Component")),
                        y=PFloat(self._ui.flowDirectionYComponent.text(), self.tr("Flow Direction Y-Component")),
                        z=PFloat(self._ui.flowDirectionZComponent.text(), self.tr("Flow Direction Z-Component"))))
            else:
                flowDirection = ABLFlowDirection(specificationMethod=specMethod)

            if self._pasquillSupported and self._ui.pasquillStability.isChecked():
                pasquillStability = PasquillStability(
                    disabled=False,
                    stabilityClass=self._ui.stabilityClass.currentData(),
                    latitude=str(PFloat(self._ui.latitude.text(), self.tr("Latitude"))),
                    surfaceHeatFlux=str(PFloat(self._ui.surfaceHeatFlux.text(), self.tr("Surface Heat Flux"))),
                    referenceDensity=str(PFloat(self._ui.referenceDensity.text(), self.tr("Reference Density"))),
                    referenceSpecificHeat=str(
                        PFloat(self._ui.referenceSpecificHeat.text(), self.tr("Reference Specific Heat"))),
                    referenceTemperature=str(
                        PFloat(self._ui.referenceTemperature.text(), self.tr("Reference Temperature")))
                )
            else:
                pasquillStability = PasquillStability(disabled=True)

            data = ABLInletPatch(
                abl= AtmosphericBoundaryLayer(
                    flowDirection=flowDirection,
                    groundNormalDirection=Vector(
                        x=PFloat(self._ui.groundNormalDirectionXComponent.text(),
                                     self.tr("Ground-Normal Direction X-Component")),
                        y=PFloat(self._ui.groundNormalDirectionYComponent.text(),
                                     self.tr("Ground-Normal Direction Y-Component")),
                        z=PFloat(self._ui.groundNormalDirectionZComponent.text(),
                                     self.tr("Ground-Normal Direction Z-Component"))),
                    referenceFlowSpeed=str(PFloat(self._ui.referenceFlowSpeed.text(), self.tr("Reference Flow Speed"))),
                    referenceHeight= str(PFloat(self._ui.referenceHeight.text(), self.tr("Reference Height"))),
                    surfaceRoughnessLength= str(
                        PFloat(self._ui.surfaceRoughnessLength.text(), self.tr("Surface Roughness Length"))),
                    minimumZCoordinate=str(PFloat(self._ui.minimumZCoordinate.text(), self.tr("Minimum z-coordinate"))),
                    pasquillStability=pasquillStability),
                userDefinedScalars=self._scalarsWidget.data(),
                species=self._speciesWidget.data())

            BoundaryService.updateBoundaryCondition(self._bcid, data)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        self.accept()

    def _load(self):
        db = coredb.CoreDB()
        self._ui.flowDirectionSpecMethod.setCurrentIndex(
            self._ui.flowDirectionSpecMethod.findData(
                FlowDirectionSpecificationMethod(db.getValue(self._generalXPath + '/flowDirection/specMethod'))))
        self._ui.flowDirectionXComponent.setText(db.getValue(self._generalXPath + '/flowDirection/value/x'))
        self._ui.flowDirectionYComponent.setText(db.getValue(self._generalXPath + '/flowDirection/value/y'))
        self._ui.flowDirectionZComponent.setText(db.getValue(self._generalXPath + '/flowDirection/value/z'))

        self._ui.groundNormalDirectionXComponent.setText(db.getValue(self._generalXPath + '/groundNormalDirection/x'))
        self._ui.groundNormalDirectionYComponent.setText(db.getValue(self._generalXPath + '/groundNormalDirection/y'))
        self._ui.groundNormalDirectionZComponent.setText(db.getValue(self._generalXPath + '/groundNormalDirection/z'))

        self._ui.referenceFlowSpeed.setText(db.getValue(self._generalXPath + '/referenceFlowSpeed'))
        self._ui.referenceHeight.setText(db.getValue(self._generalXPath + '/referenceHeight'))
        self._ui.surfaceRoughnessLength.setText(db.getValue(self._generalXPath + '/surfaceRoughnessLength'))
        self._ui.minimumZCoordinate.setText(db.getValue(self._generalXPath + '/minimumZCoordinate'))

        self._ui.pasquillStability.setChecked(
            not xmlToBool(db.getAttribute(self._generalXPath + '/pasquillStability', 'disabled')))
        self._ui.stabilityClass.setCurrentIndex(
            self._ui.stabilityClass.findData(db.getValue(self._generalXPath + '/pasquillStability/stabilityClass')))
        self._ui.latitude.setText(db.getValue(self._generalXPath + '/pasquillStability/latitude'))
        self._ui.surfaceHeatFlux.setText(db.getValue(self._generalXPath + '/pasquillStability/surfaceHeatFlux'))
        self._ui.referenceDensity.setText(db.getValue(self._generalXPath + '/pasquillStability/referenceDensity'))
        self._ui.referenceSpecificHeat.setText(db.getValue(
            self._generalXPath + '/pasquillStability/referenceSpecificHeat'))
        self._ui.referenceTemperature.setText(db.getValue(
            self._generalXPath + '/pasquillStability/referenceTemperature'))

        if not self._pasquillSupported:
            # The stored configured state is intentionally preserved in CoreDB,
            # but v13 must neither edit nor emit it.
            self._ui.pasquillStability.setChecked(False)

        self._scalarsWidget.load(self._xpath + '/userDefinedScalars')
        self._speciesWidget.load(self._xpath + '/species')

    def _connectSignalsSlots(self):
        self._ui.flowDirectionSpecMethod.currentIndexChanged.connect(self._onFlowDirectionSpecMethodChanged)
        self._ui.ok.clicked.connect(self._accept)

    def _onFlowDirectionSpecMethodChanged(self):
        self._ui.flowDirection.setEnabled(
            self._ui.flowDirectionSpecMethod.currentData() == FlowDirectionSpecificationMethod.DIRECT)

    @staticmethod
    def backendSupportsPasquill(backend) -> bool:
        from foamflow.openfoam.backend import OpenFoamBackend
        return backend != OpenFoamBackend.OPENFOAM_V13
