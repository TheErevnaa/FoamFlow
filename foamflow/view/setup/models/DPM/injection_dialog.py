#!/usr/bin/env python
# -*- coding: utf-8 -*-
import asyncio
import csv
from pathlib import Path
from typing import cast

import qasync
from PySide6.QtCore import Qt, QSize
from PySide6.QtWidgets import (
    QFormLayout, QScrollArea, QFrame, QFileDialog, QPushButton, QMessageBox,
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
)

from foamflow.base.model.DPM_model import Injection
from foamflow.base.base import BatchableNumber
from foamflow.base.xml_helper import Vector
from foamflow.coredb.general_db import GeneralDB
from foamflow_core.pfloat import PFloat
from widgets.async_message_box import AsyncMessageBox
from widgets.selector_dialog import SelectorDialog

from foamflow.base.constants import Function1Type
from foamflow.base.model.model import DPMFlowRateSpec, DPMInjectionType, DPMConeInjectorType, DPMParticleSpeed
from foamflow.base.model.model import DPMParticleVelocityType, DPMDiameterDistribution, DPM_INJECTION_TYPE_TEXTS
from foamflow.coredb.boundary_db import BoundaryDB
from widgets.simple_sheet_dialog import SimpleSheetDialog
from .injection_dialog_ui import Ui_InjectionDialog
from foamflow.view.widgets.resizable_dialog import ResizableDialog
from foamflow.view.widgets.layout_sizing import configure_responsive_tabs


class InjectionDialog(ResizableDialog):
    LAYOUT_VERSION = 2

    def preferredSize(self):
        return QSize(980, 720)

    def contentSafeMinimumSize(self):
        return QSize(800, 600)

    def __init__(self, parent, injection: Injection, usedNames):
        super().__init__(parent)
        self._ui = Ui_InjectionDialog()
        self._ui.setupUi(self)
        self._importPositionsCsv = QPushButton(self.tr('Import CSV'))
        self._importPositionsCsv.setObjectName('importPositionsCsv')
        self._ui.horizontalLayout_3.insertWidget(1, self._importPositionsCsv)

        self._injection = injection
        self._usedNames = usedNames

        self._positions = None
        self._surface = None

        transient = GeneralDB.isTimeTransient()
        if transient:
            availableFunction1Types = [Function1Type.CONSTANT, Function1Type.TABLE]
        else:
            availableFunction1Types = [Function1Type.CONSTANT]

        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.POINT],          DPMInjectionType.POINT)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.SURFACE],        DPMInjectionType.SURFACE)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.CONE],           DPMInjectionType.CONE)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.SIMPLE_CONE],     DPMInjectionType.SIMPLE_CONE)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.PATCH_FLOW_RATE], DPMInjectionType.PATCH_FLOW_RATE)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.CELL_ZONE],        DPMInjectionType.CELL_ZONE)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.LOOKUP_TABLE],     DPMInjectionType.LOOKUP_TABLE)

        # Programmatic parameter group for the cellZone / patchFlowRate injectors
        # (not in the .ui form). Shown/hidden per injection type.
        from PySide6.QtWidgets import QGroupBox, QLineEdit
        self._extraParamsGroup = QGroupBox(self.tr('Injection Parameters'))
        _ep = QFormLayout(self._extraParamsGroup)
        self._cellZoneNameEdit = QLineEdit()
        self._cellZoneNameEdit.setObjectName('cellZoneNameEdit')
        self._volumeFlowRateEdit = QLineEdit('1e-6')
        self._volumeFlowRateEdit.setObjectName('volumeFlowRateEdit')
        self._numberDensityEdit = QLineEdit('1')
        self._numberDensityEdit.setObjectName('numberDensityEdit')
        _ep.addRow(self.tr('Cell Zone:'), self._cellZoneNameEdit)
        _ep.addRow(self.tr('Volume Flow Rate [m3/s]:'), self._volumeFlowRateEdit)
        _ep.addRow(self.tr('Number Density [1/m3]:'), self._numberDensityEdit)
        self._ui.dicalogContents.layout().addWidget(self._extraParamsGroup)

        # Programmatic parameter group for the lookupTable injector: parcels
        # seeded from a user-supplied scalarListList table (constant/<inputFile>,
        # imported through the Attached Data Files panel — filter tutorial).
        # NOTE: QPushButton must NOT be re-imported here — a function-scope
        # import would shadow the module-level name for the WHOLE function,
        # breaking the QPushButton use at the top of __init__.
        from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QWidget as _QW
        self._lookupTableGroup = QGroupBox(self.tr('Lookup Table Injection'))
        _lt = QFormLayout(self._lookupTableGroup)
        self._ltInputFileEdit = QLineEdit('parcelInjectionProperties')
        self._ltInputFileEdit.setObjectName('ltInputFileEdit')
        self._ltBrowseButton = QPushButton(self.tr('Browse…'))
        self._ltBrowseButton.setObjectName('ltBrowseButton')
        _ltFileRow = _QW(); _ltFileLay = QHBoxLayout(_ltFileRow)
        _ltFileLay.setContentsMargins(0, 0, 0, 0)
        _ltFileLay.addWidget(self._ltInputFileEdit); _ltFileLay.addWidget(self._ltBrowseButton)
        self._ltSoiEdit = QLineEdit('0')
        self._ltSoiEdit.setObjectName('ltSoiEdit')
        self._ltDurationEdit = QLineEdit('1')
        self._ltDurationEdit.setObjectName('ltDurationEdit')
        self._ltParcelsPerSecondEdit = QLineEdit('100')
        self._ltParcelsPerSecondEdit.setObjectName('ltParcelsPerSecondEdit')
        self._ltRandomiseCheck = QCheckBox(self.tr('Randomise'))
        self._ltRandomiseCheck.setObjectName('ltRandomiseCheck')
        self._ltRandomiseCheck.setChecked(True)
        self._ltUniformParcelSizeEdit = QLineEdit('volume')
        self._ltUniformParcelSizeEdit.setObjectName('ltUniformParcelSizeEdit')
        _lt.addRow(self.tr('Input File (constant/):'), _ltFileRow)
        _lt.addRow(self.tr('Start of Injection [s]:'), self._ltSoiEdit)
        _lt.addRow(self.tr('Duration [s]:'), self._ltDurationEdit)
        _lt.addRow(self.tr('Parcels per Second:'), self._ltParcelsPerSecondEdit)
        _lt.addRow('', self._ltRandomiseCheck)
        _lt.addRow(self.tr('Uniform Parcel Size:'), self._ltUniformParcelSizeEdit)
        self._ui.dicalogContents.layout().addWidget(self._lookupTableGroup)
        self._ltBrowseButton.clicked.connect(self._browseLookupTableFile)

        self._reorganizeWorkflowTabs()

        self._ui.flowRateSpec.addItem(self.tr('Particle Count'),    DPMFlowRateSpec.PARTICLE_COUNT)
        self._ui.flowRateSpec.addItem(self.tr('Particle Volume'),   DPMFlowRateSpec.PARTICLE_VOLUME)

        layout = cast(QFormLayout, self._ui.particleVolumeParameters.layout())
        layout.setRowVisible(self._ui.totalMass,      transient)
        layout.setRowVisible(self._ui.volumeFlowRate, transient)
        layout.setRowVisible(self._ui.massFlowRate,   not transient)

        if not transient:
            self._ui.startStopTime.hide()

        self._ui.volumeFlowRate.setup(availableFunction1Types)

        self._ui.coneInjectorType.addItem(self.tr('Point'), DPMConeInjectorType.POINT)
        self._ui.coneInjectorType.addItem(self.tr('Disc'),  DPMConeInjectorType.DISC)

        self._ui.conePosition.setup(availableFunction1Types)
        self._ui.coneAxis.setup(availableFunction1Types)
        self._ui.outerConeAngle.setup(availableFunction1Types)
        self._ui.innerConeAngle.setup(availableFunction1Types)
        self._ui.swirlVelocity.setup(availableFunction1Types)

        self._ui.coneParticleSpeed.addItem(self.tr('from Injection Speed'), DPMParticleSpeed.FROM_INJECTION_SPEED)
        self._ui.coneParticleSpeed.addItem(self.tr('from Pressure'),        DPMParticleSpeed.FROM_PRESSURE)
        self._ui.coneParticleSpeed.addItem(self.tr('from Discharge Coeff'), DPMParticleSpeed.FROM_DISCHARGE_COEFF)

        self._ui.injectorPressure.setup(availableFunction1Types)
        self._ui.dischargeCoeff.setup(availableFunction1Types)

        self._ui.surfaceParticleVelocityType.addItem(self.tr('Constant'),      DPMParticleVelocityType.CONSTANT)
        self._ui.surfaceParticleVelocityType.addItem(self.tr('Face-Value'),    DPMParticleVelocityType.FACE_VALUE)
        self._ui.surfaceParticleVelocityType.addItem(self.tr('Cell-Value'),    DPMParticleVelocityType.CELL_VALUE)

        # v13 DPM diameter distributions (LINEAR removed — not a valid v13
        # distributionModel; see Phase 4 audit).
        self._ui.diameterDistribution.addItem(self.tr('Uniform'),
                                              DPMDiameterDistribution.UNIFORM)
        self._ui.diameterDistribution.addItem(self.tr('Fixed Value (monodisperse)'),
                                              DPMDiameterDistribution.FIXED_VALUE)
        self._ui.diameterDistribution.addItem(self.tr('Exponential'),
                                              DPMDiameterDistribution.EXPONENTIAL)
        self._ui.diameterDistribution.addItem(self.tr('Rosin-Rammler'),
                                              DPMDiameterDistribution.ROSIN_RAMMLER)
        self._ui.diameterDistribution.addItem(self.tr('Mass-Rosin-Rammler'),
                                              DPMDiameterDistribution.MASS_ROSIN_RAMMLER)
        self._ui.diameterDistribution.addItem(self.tr('Normal'),
                                              DPMDiameterDistribution.NORMAL)
        self._ui.diameterDistribution.addItem(self.tr('General (tabulated PDF)'),
                                              DPMDiameterDistribution.GENERAL)

        self._injectionTypeChanged()
        self._flowRateSpecChanged()
        self._coneInjectorTypeChanged()
        self._coneParticleSpeedChanged()
        self._diameterDistributionChanged()

        self._connectSignalsSlots()

        self._ui.injectionType.setCurrentIndex(self._ui.injectionType.findData(DPMInjectionType.CONE))

        self._load()
        self._setupCompactSizing()

    def _setupCompactSizing(self):
        # The full form (especially Cone Nozzle) is taller than most screens.
        # Put the contents into a scroll area and size the dialog to fit the
        # content when possible, otherwise cap it so OK/Cancel stay visible.
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        layout = self.layout()
        layout.removeWidget(self._ui.dicalogContents)
        scroll.setWidget(self._ui.dicalogContents)
        layout.insertWidget(0, scroll)

        contentHeight = (self._ui.dicalogContents.sizeHint().height()
                         + self._ui.widget_3.sizeHint().height() + 48)
        contentWidth = self._ui.dicalogContents.sizeHint().width() + 48

        self.resize(max(self.width(), contentWidth, 800), min(contentHeight, 720))

    def _reorganizeWorkflowTabs(self):
        """Reparent the existing controls into five compact workflow tabs."""
        tabs = self._ui.tabWidget
        tabs.tabBar().setUsesScrollButtons(False)
        tabs.tabBar().setExpanding(False)

        general_tab = self._ui.tab
        general_layout = general_tab.layout()
        particle_size_tab = self._ui.tab_2
        particle_index = tabs.indexOf(particle_size_tab)
        tabs.setTabText(tabs.indexOf(general_tab), self.tr('General & Schedule'))
        tabs.setTabToolTip(tabs.indexOf(general_tab),
                           self.tr('Injection type and point-injection schedule'))
        tabs.setTabText(particle_index, self.tr('Particle Size'))
        tabs.setTabToolTip(particle_index,
                           self.tr('Diameter distribution and its parameters'))

        rate_tab = QWidget(tabs)
        rate_tab.setObjectName('rateParcelsTab')
        rate_layout = QVBoxLayout(rate_tab)
        geometry_tab = QWidget(tabs)
        geometry_tab.setObjectName('geometryKinematicsTab')
        geometry_layout = QHBoxLayout(geometry_tab)
        profiles_tab = QWidget(tabs)
        profiles_tab.setObjectName('profilesAdvancedTab')
        profiles_layout = QVBoxLayout(profiles_tab)

        for widget in (self._ui.flowRate, self._ui.surfaceInjection, self._ui.coneInjection):
            general_layout.removeWidget(widget)
        self._ui.dicalogContents.layout().removeWidget(self._extraParamsGroup)
        self._ui.dicalogContents.layout().removeWidget(self._lookupTableGroup)

        rate_layout.addWidget(self._ui.flowRate)
        rate_layout.addWidget(self._extraParamsGroup)
        rate_layout.addStretch()
        geometry_layout.addWidget(self._ui.surfaceInjection, 2)
        geometry_layout.addWidget(self._ui.coneInjection, 3)
        profiles_intro = QLabel(self.tr(
            'Advanced lookup-table and time/profile inputs. Function1 controls '
            'remain beside the geometry values they define.'))
        profiles_intro.setWordWrap(True)
        profiles_layout.addWidget(profiles_intro)
        profiles_layout.addWidget(self._lookupTableGroup)
        profiles_layout.addStretch()

        tabs.insertTab(1, rate_tab, self.tr('Rate & Parcels'))
        tabs.setTabToolTip(1, self.tr('Flow-rate, parcel-count, and particle-volume inputs'))
        tabs.insertTab(2, geometry_tab, self.tr('Geometry & Kinematics'))
        tabs.setTabToolTip(2, self.tr('Surface and cone geometry, velocity, and pressure'))
        particle_index = tabs.indexOf(particle_size_tab)
        tabs.insertTab(particle_index + 1, profiles_tab, self.tr('Profiles / Advanced'))
        tabs.setTabToolTip(
            tabs.indexOf(profiles_tab),
            self.tr('Lookup tables, CSV profiles, and advanced Function1 inputs'),
        )
        configure_responsive_tabs(
            tabs,
            [self.tr('Gen.'), self.tr('Rate'), self.tr('Geom.'),
             self.tr('Size'), self.tr('Adv.')],
        )

    def injection(self):
        return self._injection

    def _connectSignalsSlots(self):
        self._ui.injectionType.currentIndexChanged.connect(self._injectionTypeChanged)
        self._ui.editPosition.clicked.connect(self._opePositionEditor)
        self._importPositionsCsv.clicked.connect(self._importPositionCsv)
        self._ui.flowRateSpec.currentIndexChanged.connect(self._flowRateSpecChanged)
        self._ui.surfaceParticleVelocityType.currentIndexChanged.connect(self._surfaceParticleVelocityTypeChanged)
        self._ui.surfaceSelect.clicked.connect(self._openSurfaceSelector)
        self._ui.coneInjectorType.currentIndexChanged.connect(self._coneInjectorTypeChanged)
        self._ui.coneParticleSpeed.currentIndexChanged.connect(self._coneParticleSpeedChanged)
        self._ui.diameterDistribution.currentIndexChanged.connect(self._diameterDistributionChanged)
        self._ui.ok.clicked.connect(self._accept)

    def _load(self):
        self._ui.name.setText(self._injection.name)
        self._ui.injectionType.setCurrentIndex(self._ui.injectionType.findData(self._injection.type))

        self._ui.numberOfParticlesPerPoint.setBatchableNumber(
            self._injection.injector.pointInjection.numberOfParticlesPerPoint)
        self._ui.injectionTime.setBatchableNumber(self._injection.injector.pointInjection.injectionTime)
        self._ui.massTotal.setBatchableNumber(self._injection.injector.pointInjection.massTotal)
        self._ui.pointParticleVelocity.setVector(self._injection.injector.pointInjection.particleVelocity)

        self._ui.flowRateSpec.setCurrentIndex(
            self._ui.flowRateSpec.findData(self._injection.injector.flowRate.specification))
        self._ui.countParcelPerSecond.setBatchableNumber(
            self._injection.injector.flowRate.particleCount.parcelPerSecond)
        self._ui.numberOfParticlesPerParcel.setBatchableNumber(
            self._injection.injector.flowRate.particleCount.numberOfParticlesPerParcel)
        self._ui.volumeParcelPerSecond.setBatchableNumber(
            self._injection.injector.flowRate.particleVolume.parcelPerSecond)
        self._ui.totalMass.setBatchableNumber(self._injection.injector.flowRate.particleVolume.totalMass)
        self._ui.volumeFlowRate.setData(self._injection.injector.flowRate.particleVolume.volumeFlowRate)
        self._ui.massFlowRate.setBatchableNumber(self._injection.injector.flowRate.particleVolume.massFlowRate)
        self._ui.startTime.setBatchableNumber(self._injection.injector.flowRate.startTime)
        self._ui.stopTime.setBatchableNumber(self._injection.injector.flowRate.stopTime)

        self._ui.surfaceParticleVelocityType.setCurrentIndex(
            self._ui.surfaceParticleVelocityType.findData(
                self._injection.injector.surfaceInjection.particleVelocity.type))
        self._ui.surfaceParticleVelocity.setVector(self._injection.injector.surfaceInjection.particleVelocity.value)
        self._setSurface(self._injection.injector.surfaceInjection.bcid)

        self._ui.coneInjectorType.setCurrentIndex(
            self._ui.coneInjectorType.findData(self._injection.injector.coneInjection.injectorType))
        self._ui.conePosition.setData(self._injection.injector.coneInjection.position)
        self._ui.coneAxis.setData(self._injection.injector.coneInjection.axis)
        self._ui.outerConeAngle.setData(self._injection.injector.coneInjection.outerConeAngle)
        self._ui.innerConeAngle.setData(self._injection.injector.coneInjection.innerConeAngle)
        self._ui.outerRadius.setBatchableNumber(self._injection.injector.coneInjection.outerRadius)
        self._ui.innerRadius.setBatchableNumber(self._injection.injector.coneInjection.innerRadius)
        self._ui.swirlVelocity.setData(self._injection.injector.coneInjection.swirlVelocity)
        self._ui.coneParticleSpeed.setCurrentIndex(
            self._ui.coneParticleSpeed.findData(self._injection.injector.coneInjection.particleSpeed))
        self._ui.injectionSpeed.setBatchableNumber(self._injection.injector.coneInjection.injectionSpeed)
        self._ui.injectorPressure.setData(self._injection.injector.coneInjection.injectorPressure)
        self._ui.dischargeCoeff.setData(self._injection.injector.coneInjection.dischargeCoeff)

        self._ui.diameterDistribution.setCurrentIndex(
            self._ui.diameterDistribution.findData(self._injection.diameterDistribution.type))
        self._ui.diameter.setBatchableNumber(self._injection.diameterDistribution.diameter)
        self._ui.minDiameter.setBatchableNumber(self._injection.diameterDistribution.minDiameter)
        self._ui.maxDiameter.setBatchableNumber(self._injection.diameterDistribution.maxDiameter)
        self._ui.meanDiameter.setBatchableNumber(self._injection.diameterDistribution.meanDiameter)
        self._ui.spreadParameter.setBatchableNumber(self._injection.diameterDistribution.spreadParameter)
        self._ui.stdDeviation.setBatchableNumber(self._injection.diameterDistribution.stdDeviation)

        # New v13 injector types
        if self._injection.type == DPMInjectionType.SIMPLE_CONE:
            sc = self._injection.injector.simpleConeInjection
            self._ui.conePosition.setData(sc.position)
            self._ui.coneAxis.setData(sc.axis)
            self._ui.innerConeAngle.setData(sc.thetaInner)
            self._ui.outerConeAngle.setData(sc.thetaOuter)
            self._ui.injectionSpeed.setBatchableNumber(sc.injectionSpeed)
        elif self._injection.type == DPMInjectionType.PATCH_FLOW_RATE:
            pfr = self._injection.injector.patchFlowRateInjection
            self._setSurface(pfr.bcid)
            self._ui.surfaceParticleVelocity.setVector(pfr.particleVelocity.value)
            self._numberDensityEdit.setText(str(pfr.numberDensity.text))
        elif self._injection.type == DPMInjectionType.CELL_ZONE:
            cz = self._injection.injector.cellZoneInjection
            self._cellZoneNameEdit.setText(cz.cellZone)
            self._volumeFlowRateEdit.setText(str(cz.volumeFlowRate.text))
            self._numberDensityEdit.setText(str(cz.numberDensity.text))
        elif self._injection.type == DPMInjectionType.LOOKUP_TABLE:
            lt = self._injection.injector.lookupTableInjection
            self._ltInputFileEdit.setText(lt.inputFile)
            self._ltSoiEdit.setText(str(lt.soi))
            self._ltDurationEdit.setText(str(lt.duration))
            self._ltParcelsPerSecondEdit.setText(str(lt.parcelsPerSecond))
            self._ltRandomiseCheck.setChecked(bool(lt.randomise))
            self._ltUniformParcelSizeEdit.setText(lt.uniformParcelSize)

    def _browseLookupTableFile(self):
        from PySide6.QtWidgets import QFileDialog
        from pathlib import Path
        path, _ = QFileDialog.getOpenFileName(self, self.tr('Select Injection Table'))
        if path:
            # cloudProperties reads inputFile relative to constant/ — keep the
            # case-local name; the table itself is imported via the Attached
            # Data Files panel (copy + provenance).
            self._ltInputFileEdit.setText(Path(path).name)

    @qasync.asyncSlot()
    async def _accept(self):
        name = self._ui.name.text().strip()
        if name == '':
            await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Injection Name is required.'))
            return

        if name != self._injection.name and name in self._usedNames:
            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                self.tr('Injection Name "{}" is already used.').format(name))
            return

        injectionType = self._ui.injectionType.currentData()
        flowRateSpec = self._ui.flowRateSpec.currentData()
        coneInjectorType = self._ui.coneInjectorType.currentData()
        coneParticleSpeed = self._ui.coneParticleSpeed.currentData()
        diameterDistribution = self._ui.diameterDistribution.currentData()

        # New v13 injector types use a dedicated light-validation save path.
        if injectionType in (DPMInjectionType.SIMPLE_CONE,
                             DPMInjectionType.PATCH_FLOW_RATE, DPMInjectionType.CELL_ZONE,
                             DPMInjectionType.LOOKUP_TABLE):
            try:
                self._saveNewInjectorType(injectionType, diameterDistribution)
            except ValueError as e:
                await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
                return
            self.accept()
            return

        try:
            if injectionType == DPMInjectionType.POINT:
                self._ui.numberOfParticlesPerPoint.validate(self.tr('Number of Particles per Point'))
                self._ui.injectionTime.validate(self.tr('Injection Time'), low=0, lowInclusive=True)
                self._ui.massTotal.validate(self.tr('Total Mass'), low=0, lowInclusive=True)
                pointParticleVelocity = self._ui.pointParticleVelocity.vector(self.tr('Particle Velocity'))
            else:
                if flowRateSpec == DPMFlowRateSpec.PARTICLE_COUNT:
                    self._ui.countParcelPerSecond.validate(self.tr('Parcels per Second'), low=0, lowInclusive=False)
                    self._ui.numberOfParticlesPerParcel.validate(self.tr('Number of Particles per Parcel'),
                                                                 low=0, lowInclusive=False)
                elif flowRateSpec == DPMFlowRateSpec.PARTICLE_VOLUME:
                    self._ui.volumeParcelPerSecond.validate(self.tr('Parcels per Second'), low=0, lowInclusive=False)
                    self._ui.totalMass.validate(self.tr('Total Mass'), low=0, lowInclusive=False)
                    self._ui.volumeFlowRate.validate(self.tr('Volume FlowRate'), low=0)
                    self._ui.massFlowRate.validate(self.tr('Mass Flow Rate'), low=0, lowInclusive=False)

                self._ui.startTime.validate(self.tr('Start Time'), low=0, lowInclusive=True)
                self._ui.stopTime.validate(self.tr('Stop Time'))
                if self._ui.startTime.validatedFloat() >= self._ui.stopTime.validatedFloat():
                    await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                        self.tr('Stop Time must be greater than Start Time.'))
                    return

                if injectionType == DPMInjectionType.SURFACE:
                    surfaceParticleVelocity =  self._ui.surfaceParticleVelocity.vector(self.tr('Particle Velocity'))
                    if self._surface == '0':
                        await AsyncMessageBox().information(self, self.tr('Input Error'), self.tr('Select Surface.'))
                        return
                elif injectionType == DPMInjectionType.CONE:
                    self._ui.conePosition.validate(self.tr('Position'))
                    self._ui.coneAxis.validate(self.tr('Axis'))
                    self._ui.outerConeAngle.validate(self.tr('Outer Cone Angle'), low=0)
                    self._ui.innerConeAngle.validate(self.tr('Inner Cone Angle'), low=0)

                    if coneInjectorType == DPMConeInjectorType.DISC:
                        self._ui.outerRadius.validate(self.tr('Outer Radius'))
                        self._ui.innerRadius.validate(self.tr('Inner Radius'), low=0)
                        if self._ui.outerRadius.validatedFloat() < self._ui.innerRadius.validatedFloat():
                            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                                self.tr('Inner Radius must be less than Outer Radius.'))
                            return

                    self._ui.swirlVelocity.validate(self.tr('Swirl Velocity'), low=0)

                    if coneParticleSpeed == DPMParticleSpeed.FROM_INJECTION_SPEED:
                        self._ui.injectionSpeed.validate(self.tr('Injection Speed'), low=0)
                    elif coneParticleSpeed == DPMParticleSpeed.FROM_PRESSURE:
                        self._ui.injectorPressure.validate(self.tr('Injection Pressure'), low=0)
                    elif coneParticleSpeed == DPMParticleSpeed.FROM_DISCHARGE_COEFF:
                        self._ui.dischargeCoeff.validate(self.tr('Discharge Coeff'), low=0)

            if diameterDistribution == DPMDiameterDistribution.UNIFORM:
                self._ui.diameter.validate(self.tr('Diameter'), low=0, lowInclusive=False)
            else:
                self._ui.minDiameter.validate(self.tr('Min. Diameter'), low=0, lowInclusive=False)
                self._ui.maxDiameter.validate(self.tr('Max. Diameter'))
                if self._ui.minDiameter.validatedFloat() > self._ui.maxDiameter.validatedFloat():
                    await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                        self.tr('Max. Diameter must be greater than Min. Diameter.'))
                    return
                if diameterDistribution != DPMDiameterDistribution.LINEAR:
                    self._ui.meanDiameter.validate(self.tr('Mean Diameter'))
                    if diameterDistribution in (
                            DPMDiameterDistribution.ROSIN_RAMMLER, DPMDiameterDistribution.MASS_ROSIN_RAMMLER):
                        self._ui.spreadParameter.validate(self.tr('Spread Parameter'), low=0, lowInclusive=False)
                    elif diameterDistribution == DPMDiameterDistribution.NORMAL:
                        self._ui.stdDeviation.validate(self.tr('Std. Deviation'), low=0, lowInclusive=False)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return

        self._injection.name = self._ui.name.text()
        self._injection.type = injectionType
        if injectionType == DPMInjectionType.POINT:
            self._injection.injector.pointInjection.numberOfParticlesPerPoint = self._ui.numberOfParticlesPerPoint.batchableNumber()
            self._injection.injector.pointInjection.injectionTime = self._ui.injectionTime.batchableNumber()
            self._injection.injector.pointInjection.massTotal = self._ui.massTotal.batchableNumber()
            self._injection.injector.pointInjection.particleVelocity = pointParticleVelocity
            if self._positions is not None:  # is edited
                self._injection.injector.pointInjection.positions = self._positions
        else:
            self._injection.injector.flowRate.specification = flowRateSpec
            if flowRateSpec == DPMFlowRateSpec.PARTICLE_COUNT:
                self._injection.injector.flowRate.particleCount.parcelPerSecond = self._ui.countParcelPerSecond.batchableNumber()
                self._injection.injector.flowRate.particleCount.numberOfParticlesPerParcel = self._ui.numberOfParticlesPerParcel.batchableNumber()
            elif flowRateSpec == DPMFlowRateSpec.PARTICLE_VOLUME:
                self._injection.injector.flowRate.particleVolume.parcelPerSecond = self._ui.volumeParcelPerSecond.batchableNumber()
                self._injection.injector.flowRate.particleVolume.totalMass = self._ui.totalMass.batchableNumber()
                self._ui.volumeFlowRate.updateData(self._injection.injector.flowRate.particleVolume.volumeFlowRate)
                self._injection.injector.flowRate.particleVolume.massFlowRate = self._ui.massFlowRate.batchableNumber()

            self._injection.injector.flowRate.startTime = self._ui.startTime.batchableNumber()
            self._injection.injector.flowRate.stopTime = self._ui.stopTime.batchableNumber()

            self._injection.injector.coneInjection.injectorType = coneInjectorType
            if injectionType == DPMInjectionType.SURFACE:
                self._injection.injector.surfaceInjection.particleVelocity.type = self._ui.surfaceParticleVelocityType.currentData()
                self._injection.injector.surfaceInjection.particleVelocity.value = surfaceParticleVelocity
                self._injection.injector.surfaceInjection.bcid = self._surface
            elif injectionType == DPMInjectionType.CONE:
                self._ui.conePosition.updateData(self._injection.injector.coneInjection.position)
                self._ui.coneAxis.updateData(self._injection.injector.coneInjection.axis)
                self._ui.outerConeAngle.updateData(self._injection.injector.coneInjection.outerConeAngle)
                self._ui.innerConeAngle.updateData(self._injection.injector.coneInjection.innerConeAngle)

                if coneInjectorType == DPMConeInjectorType.DISC:
                    self._injection.injector.coneInjection.outerRadius = self._ui.outerRadius.batchableNumber()
                    self._injection.injector.coneInjection.innerRadius = self._ui.innerRadius.batchableNumber()

                self._ui.swirlVelocity.updateData(self._injection.injector.coneInjection.swirlVelocity)

                self._injection.injector.coneInjection.particleSpeed = coneParticleSpeed
                if coneParticleSpeed == DPMParticleSpeed.FROM_INJECTION_SPEED:
                    self._injection.injector.coneInjection.injectionSpeed= self._ui.injectionSpeed.batchableNumber()
                elif coneParticleSpeed == DPMParticleSpeed.FROM_PRESSURE:
                    self._ui.injectorPressure.updateData(self._injection.injector.coneInjection.injectorPressure)
                elif coneParticleSpeed == DPMParticleSpeed.FROM_DISCHARGE_COEFF:
                    self._ui.dischargeCoeff.updateData(self._injection.injector.coneInjection.dischargeCoeff)

        self._injection.diameterDistribution.type = diameterDistribution
        if diameterDistribution == DPMDiameterDistribution.UNIFORM:
            self._injection.diameterDistribution.diameter = self._ui.diameter.batchableNumber()
        else:
            self._injection.diameterDistribution.minDiameter = self._ui.minDiameter.batchableNumber()
            self._injection.diameterDistribution.maxDiameter = self._ui.maxDiameter.batchableNumber()
            if diameterDistribution != DPMDiameterDistribution.LINEAR:
                self._injection.diameterDistribution.meanDiameter = self._ui.meanDiameter.batchableNumber()
                if diameterDistribution in (
                        DPMDiameterDistribution.ROSIN_RAMMLER, DPMDiameterDistribution.MASS_ROSIN_RAMMLER):
                    self._injection.diameterDistribution.spreadParameter = self._ui.spreadParameter.batchableNumber()
                elif diameterDistribution == DPMDiameterDistribution.NORMAL:
                    self._injection.diameterDistribution.stdDeviation = self._ui.stdDeviation.batchableNumber()

        self.accept()

    def _saveNewInjectorType(self, injectionType, diameterDistribution):
        self._injection.name = self._ui.name.text()
        self._injection.type = injectionType

        if injectionType == DPMInjectionType.SIMPLE_CONE:
            sc = self._injection.injector.simpleConeInjection
            self._ui.conePosition.updateData(sc.position)
            self._ui.coneAxis.updateData(sc.axis)
            self._ui.innerConeAngle.updateData(sc.thetaInner)
            self._ui.outerConeAngle.updateData(sc.thetaOuter)
            sc.injectionSpeed = self._ui.injectionSpeed.batchableNumber()
            sc.flowType = 'constantVelocity'
            self._injection.injector.flowRate.specification = self._ui.flowRateSpec.currentData()
            self._injection.injector.flowRate.startTime = self._ui.startTime.batchableNumber()
            self._injection.injector.flowRate.stopTime = self._ui.stopTime.batchableNumber()
        elif injectionType == DPMInjectionType.PATCH_FLOW_RATE:
            if self._surface in (None, '0'):
                raise ValueError(self.tr('Select Surface.'))
            pfr = self._injection.injector.patchFlowRateInjection
            pfr.bcid = self._surface
            pfr.particleVelocity.value = self._ui.surfaceParticleVelocity.vector(self.tr('Particle Velocity'))
            pfr.numberDensity = BatchableNumber(self._numberDensityEdit.text().strip() or '1')
        elif injectionType == DPMInjectionType.CELL_ZONE:
            cz = self._injection.injector.cellZoneInjection
            cz.cellZone = self._cellZoneNameEdit.text().strip()
            if not cz.cellZone:
                raise ValueError(self.tr('Cell Zone name is required.'))
            cz.volumeFlowRate = BatchableNumber(self._volumeFlowRateEdit.text().strip() or '1e-6')
            cz.numberDensity = BatchableNumber(self._numberDensityEdit.text().strip() or '1')
        elif injectionType == DPMInjectionType.LOOKUP_TABLE:
            lt = self._injection.injector.lookupTableInjection
            lt.inputFile = self._ltInputFileEdit.text().strip()
            if not lt.inputFile:
                raise ValueError(self.tr('Lookup-table Input File is required.'))
            lt.soi = self._ltSoiEdit.text().strip() or '0'
            lt.duration = self._ltDurationEdit.text().strip() or '1'
            lt.parcelsPerSecond = self._ltParcelsPerSecondEdit.text().strip() or '100'
            lt.randomise = self._ltRandomiseCheck.isChecked()
            lt.uniformParcelSize = self._ltUniformParcelSizeEdit.text().strip() or 'volume'

        # Diameter distribution (shared, light save).
        self._injection.diameterDistribution.type = diameterDistribution
        if diameterDistribution == DPMDiameterDistribution.UNIFORM:
            self._injection.diameterDistribution.diameter = self._ui.diameter.batchableNumber()
        else:
            self._injection.diameterDistribution.minDiameter = self._ui.minDiameter.batchableNumber()
            self._injection.diameterDistribution.maxDiameter = self._ui.maxDiameter.batchableNumber()
            self._injection.diameterDistribution.meanDiameter = self._ui.meanDiameter.batchableNumber()

    def _setSurface(self, bcid):
        self._surface = bcid
        if self._surface != '0':
            self._ui.surface.setText(BoundaryDB.getBoundaryName(self._surface))

    def _injectionTypeChanged(self):
        type_ = self._ui.injectionType.currentData()
        self._ui.pointInjection.setVisible(type_ == DPMInjectionType.POINT)
        # flowRate applies to surface/cone/simpleCone (rate-driven parcel injection).
        self._ui.flowRate.setVisible(type_ in (
            DPMInjectionType.SURFACE, DPMInjectionType.CONE, DPMInjectionType.SIMPLE_CONE))
        self._ui.surfaceInjection.setVisible(type_ in (
            DPMInjectionType.SURFACE, DPMInjectionType.PATCH_FLOW_RATE))
        self._ui.coneInjection.setVisible(type_ in (
            DPMInjectionType.CONE, DPMInjectionType.SIMPLE_CONE))
        self._extraParamsGroup.setVisible(type_ in (
            DPMInjectionType.PATCH_FLOW_RATE, DPMInjectionType.CELL_ZONE))
        self._lookupTableGroup.setVisible(type_ == DPMInjectionType.LOOKUP_TABLE)

        # Extra-params rows: cellZone name + volume flow rate only for cellZone.
        _ep = cast(QFormLayout, self._extraParamsGroup.layout())
        _ep.setRowVisible(self._cellZoneNameEdit, type_ == DPMInjectionType.CELL_ZONE)
        _ep.setRowVisible(self._volumeFlowRateEdit, type_ == DPMInjectionType.CELL_ZONE)

        # Simple cone reuses the cone form but hides the nozzle-hydraulics rows.
        is_simple = (type_ == DPMInjectionType.SIMPLE_CONE)
        cone_layout = cast(QFormLayout, self._ui.coneInjection.layout())
        for w in (self._ui.coneInjectorType, self._ui.outerRadius, self._ui.innerRadius,
                  self._ui.swirlVelocity, self._ui.coneParticleSpeed,
                  self._ui.injectorPressure, self._ui.dischargeCoeff):
            cone_layout.setRowVisible(w, not is_simple)
        if is_simple:
            cone_layout.setRowVisible(self._ui.injectionSpeed, True)
        # Surface patch selector is meaningless for cellZone (handled separately).
        self._ui.surfaceSelect.setVisible(type_ != DPMInjectionType.CELL_ZONE)

    @qasync.asyncSlot()
    async def _opePositionEditor(self):
        if self._positions is None:
            self._positions = self._injection.injector.pointInjection.positions

        dialog = SimpleSheetDialog(
            self, self.tr('Injection Positions'), ['x', 'y', 'z'],
            [[float(row.x), float(row.y), float(row.z)] for row in self._positions])
        try:
            self._positions = [Vector(PFloat(str(x)), PFloat(str(y)), PFloat(str(z))) for x, y, z in await dialog.show()]
        except asyncio.exceptions.CancelledError:
            return

    def _importPositionCsv(self):
        fileName, _ = QFileDialog.getOpenFileName(
            self, self.tr('Import Injection Positions'), '', self.tr('CSV (*.csv);;Data (*.dat *.txt);;All (*)'))
        if not fileName:
            return
        try:
            self._positions = self._readPositionCsv(Path(fileName))
        except Exception as exc:
            QMessageBox.warning(
                self, self.tr('Input Error'),
                self.tr('Could not import injection positions: {0}').format(str(exc)))

    @staticmethod
    def _readPositionCsv(path: Path):
        points = []
        with path.open(newline='', encoding='utf-8-sig') as handle:
            sample = handle.read(4096)
            handle.seek(0)
            try:
                has_header = csv.Sniffer().has_header(sample) if sample.strip() else False
            except csv.Error:
                has_header = False
            reader = csv.reader(handle)
            header = next(reader, None) if has_header else None
            indices = [0, 1, 2]
            if header:
                lower = [h.strip().lower() for h in header]
                if all(name in lower for name in ('x', 'y', 'z')):
                    indices = [lower.index('x'), lower.index('y'), lower.index('z')]
            for row in reader:
                if len(row) <= max(indices):
                    continue
                points.append(Vector(PFloat(row[indices[0]].strip()), PFloat(row[indices[1]].strip()), PFloat(row[indices[2]].strip())))
        if not points:
            raise ValueError('No x/y/z rows found')
        return points

    def _flowRateSpecChanged(self):
        spec = self._ui.flowRateSpec.currentData()
        if spec == DPMFlowRateSpec.PARTICLE_COUNT:
            self._ui.particleCountParameters.show()
            self._ui.particleVolumeParameters.hide()
        else:
            self._ui.particleCountParameters.hide()
            self._ui.particleVolumeParameters.show()

    def _surfaceParticleVelocityTypeChanged(self):
        velocityType: DPMParticleVelocityType = self._ui.surfaceParticleVelocityType.currentData()
        self._ui.surfaceParticleVelocity.setEnabled(velocityType == DPMParticleVelocityType.CONSTANT)

    def _openSurfaceSelector(self):
        def surfaceSelected():
            self._setSurface(self._dialog.selectedItem())

        self._dialog = SelectorDialog(self, self.tr("Select Surface"), self.tr("Select Surface"),
                                      BoundaryDB.getBoundarySelectorItems())
        self._dialog.accepted.connect(surfaceSelected)
        self._dialog.open()

    def _coneInjectorTypeChanged(self):
        type_ = self._ui.coneInjectorType.currentData()
        layout = cast(QFormLayout, self._ui.coneInjection.layout())
        if type_ == DPMConeInjectorType.POINT:
            layout.setRowVisible(self._ui.outerRadius, False)
            layout.setRowVisible(self._ui.innerRadius, False)
        else:
            layout.setRowVisible(self._ui.outerRadius, True)
            layout.setRowVisible(self._ui.innerRadius, True)

    def _coneParticleSpeedChanged(self):
        particleSpeed = self._ui.coneParticleSpeed.currentData()
        layout = cast(QFormLayout, self._ui.coneInjection.layout())
        layout.setRowVisible(self._ui.injectionSpeed, particleSpeed == DPMParticleSpeed.FROM_INJECTION_SPEED)
        layout.setRowVisible(self._ui.injectorPressure, particleSpeed == DPMParticleSpeed.FROM_PRESSURE)
        layout.setRowVisible(self._ui.dischargeCoeff, particleSpeed == DPMParticleSpeed.FROM_DISCHARGE_COEFF)

    def _diameterDistributionChanged(self):
        distribution = self._ui.diameterDistribution.currentData()
        layout = cast(QFormLayout, self._ui.diameterParameters.layout())
        if distribution == DPMDiameterDistribution.UNIFORM:
            layout.setRowVisible(self._ui.diameter, True)
            layout.setRowVisible(self._ui.minDiameter, False)
            layout.setRowVisible(self._ui.maxDiameter, False)
            layout.setRowVisible(self._ui.meanDiameter, False)
            layout.setRowVisible(self._ui.spreadParameter, False)
            layout.setRowVisible(self._ui.stdDeviation, False)
        elif distribution == DPMDiameterDistribution.LINEAR:
            layout.setRowVisible(self._ui.diameter, False)
            layout.setRowVisible(self._ui.minDiameter, True)
            layout.setRowVisible(self._ui.maxDiameter, True)
            layout.setRowVisible(self._ui.meanDiameter, False)
            layout.setRowVisible(self._ui.spreadParameter, False)
            layout.setRowVisible(self._ui.stdDeviation, False)
        elif distribution in (DPMDiameterDistribution.ROSIN_RAMMLER, DPMDiameterDistribution.MASS_ROSIN_RAMMLER):
            layout.setRowVisible(self._ui.diameter, False)
            layout.setRowVisible(self._ui.minDiameter, True)
            layout.setRowVisible(self._ui.maxDiameter, True)
            layout.setRowVisible(self._ui.meanDiameter, True)
            layout.setRowVisible(self._ui.spreadParameter, True)
            layout.setRowVisible(self._ui.stdDeviation, False)
        elif distribution == DPMDiameterDistribution.NORMAL:
            layout.setRowVisible(self._ui.diameter, False)
            layout.setRowVisible(self._ui.minDiameter, True)
            layout.setRowVisible(self._ui.maxDiameter, True)
            layout.setRowVisible(self._ui.meanDiameter, True)
            layout.setRowVisible(self._ui.spreadParameter, False)
            layout.setRowVisible(self._ui.stdDeviation, True)
