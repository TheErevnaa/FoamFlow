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
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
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

        transient = self._cloudTransient()  # PF-3
        if transient:
            availableFunction1Types = [Function1Type.CONSTANT, Function1Type.TABLE]
        else:
            availableFunction1Types = [Function1Type.CONSTANT]

        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.POINT],          DPMInjectionType.POINT)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.SURFACE],        DPMInjectionType.SURFACE)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.CONE],           DPMInjectionType.CONE)

        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.PATCH_FLOW_RATE], DPMInjectionType.PATCH_FLOW_RATE)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.CELL_ZONE],        DPMInjectionType.CELL_ZONE)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.LOOKUP_TABLE],     DPMInjectionType.LOOKUP_TABLE)
        self._ui.injectionType.addItem(DPM_INJECTION_TYPE_TEXTS[DPMInjectionType.FIELD_ACTIVATED], DPMInjectionType.FIELD_ACTIVATED)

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
        # AUD-104: patchFlowRateInjection's own parcel concentration (PatchFlowRateInjection.C:74-76)
        self._parcelConcentrationEdit = QLineEdit('1')
        self._parcelConcentrationEdit.setObjectName('parcelConcentrationEdit')
        self._parcelConcentrationEdit.setToolTip(self.tr(
            'Parcels per m3 of injected volume (parcelConcentration, no v13 default)'))
        _ep.addRow(self.tr('Parcel concentration [1/m3]:'), self._parcelConcentrationEdit)
        # patchFlowRateInjection extras (MA-060 / MA-061; blank / first item = v13 default).
        self._ratioKindCombo = QComboBox()
        self._ratioKindCombo.setObjectName('ratioKindCombo')
        self._ratioKindCombo.addItem(self.tr('Concentration (volume ratio)'), '')
        self._ratioKindCombo.addItem(self.tr('volumeRatio'), 'volumeRatio')
        self._ratioKindCombo.addItem(self.tr('massRatio'), 'massRatio')
        self._ratioKindCombo.setToolTip(self.tr('Which ratio the injected ratio value is '
                                                '(PatchFlowRateInjection.C:46-75)'))
        self._flowRateProfileEdit = QLineEdit()
        self._flowRateProfileEdit.setObjectName('flowRateProfileEdit')
        self._flowRateProfileEdit.setPlaceholderText('constant 1')
        self._flowRateProfileEdit.setToolTip(self.tr('Function1 of time, e.g. table ((0 0) (0.1 1) (1 1))'))
        self._phiNameEdit = QLineEdit()
        self._phiNameEdit.setObjectName('phiNameEdit')
        self._phiNameEdit.setPlaceholderText('phi')
        self._rhoNameEdit = QLineEdit()
        self._rhoNameEdit.setObjectName('rhoNameEdit')
        self._rhoNameEdit.setPlaceholderText('rho')
        _ep.addRow(self.tr('Ratio Kind:'), self._ratioKindCombo)
        _ep.addRow(self.tr('Flow-Rate Profile:'), self._flowRateProfileEdit)
        _ep.addRow(self.tr('Flux Field (phi):'), self._phiNameEdit)
        _ep.addRow(self.tr('Density Field (rho):'), self._rhoNameEdit)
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

        # SMC-058: fieldActivatedInjection (FieldActivatedInjection.C:41-79). No
        # v13 default for any of these, so the fields start blank and Save refuses a blank one.
        from PySide6.QtWidgets import QPlainTextEdit
        self._faGroup = QGroupBox(self.tr('Field Activated Injection'))
        _fa = QFormLayout(self._faGroup)
        self._faEdits = {}
        for key, label, tip in (
                ('referenceField', self.tr('Reference Field:'), self.tr('volScalarField supplying the look-up values')),
                ('thresholdField', self.tr('Threshold Field:'), self.tr('volScalarField beyond which injection is permitted')),
                ('factor', self.tr('Factor:'), self.tr('Injects where factor*referenceField >= thresholdField')),
                ('parcelsPerInjector', self.tr('Parcels per Injector:'), self.tr('Limit of injections per position')),
                ('massTotal', self.tr('Total Mass [kg]:'), self.tr('Mass injected over all parcels per injector cycle')),
                ('soi', self.tr('Start of Injection [s]:'), ''),
                ('velocity', self.tr('Velocity U0 [m/s]:'), self.tr('Three numbers: x y z'))):
            edit_ = QLineEdit('0 0 0' if key == 'velocity' else ('0' if key == 'soi' else ''))
            edit_.setObjectName('fa_' + key)
            edit_.setToolTip(tip)
            if key not in ('soi', 'velocity'):
                edit_.setPlaceholderText(self.tr('required'))
            self._faEdits[key] = edit_
            _fa.addRow(label, edit_)
        self._faPositionsEdit = QPlainTextEdit()
        self._faPositionsEdit.setObjectName('fa_positions')
        self._faPositionsEdit.setPlaceholderText(self.tr('required: one "x y z" per line'))
        self._faPositionsEdit.setMaximumHeight(90)
        _fa.addRow(self.tr('Injector Positions:'), self._faPositionsEdit)
        self._ui.dicalogContents.layout().addWidget(self._faGroup)

        self._reorganizeWorkflowTabs()

        self._ui.flowRateSpec.addItem(self.tr('Particle Count'),    DPMFlowRateSpec.PARTICLE_COUNT)
        self._ui.flowRateSpec.addItem(self.tr('Particle Volume'),   DPMFlowRateSpec.PARTICLE_VOLUME)

        layout = cast(QFormLayout, self._ui.particleVolumeParameters.layout())
        layout.setRowVisible(self._ui.totalMass,      transient)
        layout.setRowVisible(self._ui.volumeFlowRate, transient)
        layout.setRowVisible(self._ui.massFlowRate,   not transient)
        self._addMassBasisRow(layout, transient)

        if not transient:
            self._ui.startStopTime.hide()

        self._ui.volumeFlowRate.setup(availableFunction1Types)

        self._ui.coneInjectorType.addItem(self.tr('Point'), DPMConeInjectorType.POINT)
        self._ui.coneInjectorType.addItem(self.tr('Disc'),  DPMConeInjectorType.DISC)

        self._ui.conePosition.setup(availableFunction1Types)
        self._ui.coneAxis.setup(availableFunction1Types)
        self._ui.outerConeAngle.setup(availableFunction1Types)
        self._ui.innerConeAngle.setup(availableFunction1Types)

        self._ui.coneParticleSpeed.addItem(self.tr('from Injection Speed'), DPMParticleSpeed.FROM_INJECTION_SPEED)
        self._ui.coneParticleSpeed.addItem(self.tr('from Pressure'),        DPMParticleSpeed.FROM_PRESSURE)
        self._ui.coneParticleSpeed.addItem(self.tr('from Discharge Coeff'), DPMParticleSpeed.FROM_DISCHARGE_COEFF)

        self._ui.injectorPressure.setup(availableFunction1Types)
        self._ui.dischargeCoeff.setup(availableFunction1Types)

        self._ui.surfaceParticleVelocityType.addItem(self.tr('Constant'),      DPMParticleVelocityType.CONSTANT)
        # AUD-143: PatchInjection.C:39-57 takes the interpolation of the carrier velocity from
        # the cloud's interpolationSchemes entry, not from anything per injection, so the old
        # Face-Value / Cell-Value modes both wrote the carrier velocity name and were one option.
        # Cell-Value (kept loadable) shows as this one.
        self._ui.surfaceParticleVelocityType.addItem(self.tr('Carrier velocity'), DPMParticleVelocityType.FACE_VALUE)

        # v13 DPM diameter distributions, stored under their v13 names (item 30). Uniform is
        # the v13 uniform distribution (uniform.C:75-76 min/max); Fixed Value is one diameter.
        self._ui.diameterDistribution.addItem(self.tr('Uniform (min to max)'),
                                              DPMDiameterDistribution.UNIFORM)
        self._ui.diameterDistribution.addItem(self.tr('Fixed Value (one diameter)'),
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
        self._ui.diameterDistribution.addItem(self.tr('Tabulated Cumulative'),
                                              DPMDiameterDistribution.TABULATED_CUMULATIVE)
        self._ui.diameterDistribution.addItem(self.tr('Multi Fixed Value'),
                                              DPMDiameterDistribution.MULTI_FIXED_VALUE)
        self._ui.diameterDistribution.addItem(self.tr('Multi Normal'),
                                              DPMDiameterDistribution.MULTI_NORMAL)

        self._addDistributionWidgets()

        self._injectionTypeChanged()
        self._flowRateSpecChanged()
        self._coneInjectorTypeChanged()
        self._coneParticleSpeedChanged()
        self._diameterDistributionChanged()

        self._connectSignalsSlots()

        self._ui.injectionType.setCurrentIndex(self._ui.injectionType.findData(DPMInjectionType.CONE))

        self._load()
        self._setupCompactSizing()

    def _addDistributionWidgets(self):
        """Exponential needs `lambda` and General (tabulatedDensity) needs its
        (diameter density) table; neither had a widget, so both were written
        as an empty sizeDistribution (LWB-073, run-fatal)."""
        from PySide6.QtWidgets import QLineEdit, QPlainTextEdit
        form = cast(QFormLayout, self._ui.diameterParameters.layout())
        self._expLambdaEdit = QLineEdit(self._ui.diameterParameters)
        self._expLambdaEdit.setObjectName('expLambda')
        self._expLambdaEdit.setToolTip(self.tr('Exponential rate parameter lambda [1/m]'))
        form.addRow(self.tr('Lambda [1/m]'), self._expLambdaEdit)
        self._generalTableEdit = QPlainTextEdit(self._ui.diameterParameters)
        self._generalTableEdit.setObjectName('generalTable')
        self._generalTableEdit.setPlaceholderText(self.tr(
            'One "diameter density" pair per line, e.g.\n'
            '10e-06 0.0025\n15e-06 0.0528'))
        self._generalTableEdit.setMinimumHeight(120)
        form.addRow(self.tr('PDF Table'), self._generalTableEdit)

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
        self._ui.dicalogContents.layout().removeWidget(self._faGroup)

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
        profiles_layout.addWidget(self._faGroup)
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

        _svt = self._injection.injector.surfaceInjection.particleVelocity.type
        self._ui.surfaceParticleVelocityType.setCurrentIndex(
            max(0, self._ui.surfaceParticleVelocityType.findData(
                DPMParticleVelocityType.FACE_VALUE if _svt == DPMParticleVelocityType.CELL_VALUE else _svt)))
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
        self._ui.coneParticleSpeed.setCurrentIndex(
            self._ui.coneParticleSpeed.findData(self._injection.injector.coneInjection.particleSpeed))
        self._ui.injectionSpeed.setBatchableNumber(self._injection.injector.coneInjection.injectionSpeed)
        self._ui.injectorPressure.setData(self._injection.injector.coneInjection.injectorPressure)
        self._ui.dischargeCoeff.setData(self._injection.injector.coneInjection.dischargeCoeff)

        self._ui.diameterDistribution.setCurrentIndex(
            self._ui.diameterDistribution.findData(
                # item 30 (2026-12-08): stored values are the v13 names, shown as stored;
                # the old one-diameter 'uniform' is gone, so nothing is remapped.
                self._injection.diameterDistribution.type))
        self._ui.diameter.setBatchableNumber(self._injection.diameterDistribution.diameter)
        self._expLambdaEdit.setText(self._injection.diameterDistribution.expLambda.text)
        self._generalTableEdit.setPlainText(self._injection.diameterDistribution.generalTable or '')
        self._ui.minDiameter.setBatchableNumber(self._injection.diameterDistribution.minDiameter)
        self._ui.maxDiameter.setBatchableNumber(self._injection.diameterDistribution.maxDiameter)
        self._ui.meanDiameter.setBatchableNumber(self._injection.diameterDistribution.meanDiameter)
        self._ui.spreadParameter.setBatchableNumber(self._injection.diameterDistribution.spreadParameter)
        self._ui.stdDeviation.setBatchableNumber(self._injection.diameterDistribution.stdDeviation)

        # New v13 injector types
        # simpleCone removed (T9 R1): v13 has no simpleCone; Cone writes the same coneInjection






        if self._injection.type == DPMInjectionType.PATCH_FLOW_RATE:
            pfr = self._injection.injector.patchFlowRateInjection
            self._setSurface(pfr.bcid)
            self._ui.surfaceParticleVelocity.setVector(pfr.particleVelocity.value)
            self._numberDensityEdit.setText(str(pfr.numberDensity.text))
            self._parcelConcentrationEdit.setText(str(pfr.parcelConcentration.text))
            self._ratioKindCombo.setCurrentIndex(max(0, self._ratioKindCombo.findData(pfr.ratioKind)))
            self._flowRateProfileEdit.setText(pfr.flowRateProfile)
            self._phiNameEdit.setText(pfr.phiName)
            self._rhoNameEdit.setText(pfr.rhoName)
        elif self._injection.type == DPMInjectionType.CELL_ZONE:
            cz = self._injection.injector.cellZoneInjection
            self._cellZoneNameEdit.setText(cz.cellZone)
            self._numberDensityEdit.setText(str(cz.numberDensity.text))
            self._ui.surfaceParticleVelocity.setVector(cz.particleVelocity.value)
        elif self._injection.type == DPMInjectionType.FIELD_ACTIVATED:
            fa = self._injection.injector.fieldActivatedInjection
            for key, w in self._faEdits.items():
                w.setText(getattr(fa, key))
            self._faPositionsEdit.setPlainText(fa.positions)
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
            # cloudProperties reads inputFile relative to constant/ (case-local
            # name). GG-425: the table goes into the externalDataFiles registry,
            # copied to constant/<name> at generation. P1-02 (AJ AT): Browse only
            # stages it; OK registers it, under a name no other source holds.
            # P2-02: a file that cannot be staged is reported, not shown as set.
            self._stageLookupTableFile(Path(path))

    @staticmethod
    def _registerLookupTableFile(path, target=None) -> str:
        """Register an injection table; returns its case-local name (P1-02).
        S1-6 C: the command models.dpm.injection_table.register; a store error
        re-raises as the store raised it (the callers report its sentence)."""
        from foamflow.commands import CommandError, session
        try:
            reply = session().call('models.dpm.injection_table.register', {'path': str(path), 'target': target})
        except CommandError as err:
            raise (err.cause if err.cause is not None else err)
        return reply['target']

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
        if injectionType in (
                             DPMInjectionType.PATCH_FLOW_RATE, DPMInjectionType.CELL_ZONE,
                             DPMInjectionType.LOOKUP_TABLE, DPMInjectionType.FIELD_ACTIVATED):
            try:
                self._saveNewInjectorType(injectionType, diameterDistribution); self._commitLookupTableFile(injectionType)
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
                # FA-A40-10: ManualInjection.C:43-53 reads positionsFile
                # MUST_READ; an injector with no position writes no file.
                positions = (self._positions if self._positions is not None
                             else self._injection.injector.pointInjection.positions)
                if not positions:
                    raise ValueError(self.tr('Add at least one injection position.'))
            else:
                if flowRateSpec == DPMFlowRateSpec.PARTICLE_COUNT:
                    self._ui.countParcelPerSecond.validate(self.tr('Parcels per Second'), low=0, lowInclusive=False)
                    self._ui.numberOfParticlesPerParcel.validate(self.tr('Number of Particles per Parcel'),
                                                                 low=0, lowInclusive=False)
                elif flowRateSpec == DPMFlowRateSpec.PARTICLE_VOLUME:
                    self._ui.volumeParcelPerSecond.validate(self.tr('Parcels per Second'), low=0, lowInclusive=False)
                    self._ui.totalMass.validate(self.tr('Total Mass'), low=0, lowInclusive=False)
                    self._ui.volumeFlowRate.validate(self.tr('Flow-Rate Profile'), low=0)  # FA-A28-11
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

                    # AUD-117: the discharge speed is massFlowRate / (rho Cd A) with
                    # A = pi/4 (dOuter^2 - dInner^2), so the radii matter for a Point
                    # injector too, and an empty annulus is a division by zero.
                    discharge = coneParticleSpeed == DPMParticleSpeed.FROM_DISCHARGE_COEFF
                    if coneInjectorType == DPMConeInjectorType.DISC or discharge:
                        self._ui.outerRadius.validate(self.tr('Outer Radius'))
                        self._ui.innerRadius.validate(self.tr('Inner Radius'), low=0)
                        outer = self._ui.outerRadius.validatedFloat()
                        inner = self._ui.innerRadius.validatedFloat()
                        if outer < inner or (discharge and outer == inner):
                            await AsyncMessageBox().information(self, self.tr('Input Error'),
                                                                self.tr('Inner Radius must be less than Outer Radius.'))
                            return
                    if discharge and flowRateSpec == DPMFlowRateSpec.PARTICLE_COUNT:
                        # AUD-101: nParticle makes massFlowRate NaN (InjectionModel.C:95-107),
                        # so Umag = massFlowRate/(rho Cd A) is NaN and the run dies.
                        await AsyncMessageBox().information(
                            self, self.tr('Input Error'),
                            self.tr('Particle Speed "from Discharge Coeff" needs the Particle Volume '
                                    'flow rate (a mass flow rate); Particle Count cannot be used.'))
                        return

                    if coneParticleSpeed == DPMParticleSpeed.FROM_INJECTION_SPEED:
                        self._ui.injectionSpeed.validate(self.tr('Injection Speed'), low=0)
                    elif coneParticleSpeed == DPMParticleSpeed.FROM_PRESSURE:
                        self._ui.injectorPressure.validate(self.tr('Injection Pressure'), low=0)
                    elif coneParticleSpeed == DPMParticleSpeed.FROM_DISCHARGE_COEFF:
                        self._ui.dischargeCoeff.validate(self.tr('Discharge Coeff'), low=0, lowInclusive=False)

            self._validateDiameterDistribution(diameterDistribution)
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
                self._saveMassBasis()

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

                if coneInjectorType == DPMConeInjectorType.DISC or coneParticleSpeed == DPMParticleSpeed.FROM_DISCHARGE_COEFF:
                    self._injection.injector.coneInjection.outerRadius = self._ui.outerRadius.batchableNumber()
                    self._injection.injector.coneInjection.innerRadius = self._ui.innerRadius.batchableNumber()

                self._injection.injector.coneInjection.particleSpeed = coneParticleSpeed
                if coneParticleSpeed == DPMParticleSpeed.FROM_INJECTION_SPEED:
                    self._injection.injector.coneInjection.injectionSpeed= self._ui.injectionSpeed.batchableNumber()
                elif coneParticleSpeed == DPMParticleSpeed.FROM_PRESSURE:
                    self._ui.injectorPressure.updateData(self._injection.injector.coneInjection.injectorPressure)
                elif coneParticleSpeed == DPMParticleSpeed.FROM_DISCHARGE_COEFF:
                    self._ui.dischargeCoeff.updateData(self._injection.injector.coneInjection.dischargeCoeff)

        self._saveDiameterDistribution(diameterDistribution)

        self.accept()

    # Rows each distribution shows, validates and saves. FIXED_VALUE is the
    # one diameter; before R2 it showed min/max/mean and dropped the diameter
    # (WB-053/156/187, LWB-040). UNIFORM is v13 uniform, min to max (item 30).
    _DISTRIBUTION_ROWS = {
        DPMDiameterDistribution.UNIFORM: ('minDiameter', 'maxDiameter'),
        DPMDiameterDistribution.FIXED_VALUE: ('diameter',),
        # (the old LINEAR row: 'linear' is now 'uniform', item 30)
        DPMDiameterDistribution.EXPONENTIAL: ('minDiameter', 'maxDiameter', 'expLambda'),
        DPMDiameterDistribution.ROSIN_RAMMLER: ('minDiameter', 'maxDiameter', 'meanDiameter', 'spreadParameter'),
        DPMDiameterDistribution.MASS_ROSIN_RAMMLER: ('minDiameter', 'maxDiameter', 'meanDiameter', 'spreadParameter'),
        DPMDiameterDistribution.NORMAL: ('minDiameter', 'maxDiameter', 'meanDiameter', 'stdDeviation'),
        DPMDiameterDistribution.GENERAL: ('generalTable',),
        DPMDiameterDistribution.TABULATED_CUMULATIVE: ('generalTable',),
        DPMDiameterDistribution.MULTI_FIXED_VALUE: ('generalTable',),
        DPMDiameterDistribution.MULTI_NORMAL: ('minDiameter', 'maxDiameter', 'generalTable'),
    }

    # Placeholder / hint of the table editor per distribution (MA-064).
    _TABLE_HINTS = {
        DPMDiameterDistribution.GENERAL: (
            'One "diameter density" pair per line, e.g.\n10e-06 0.0025\n15e-06 0.0528'),
        DPMDiameterDistribution.TABULATED_CUMULATIVE: (
            'One "diameter cumulativeFraction" pair per line, starting at 0 and ending at 1'
            ', e.g.\n10e-06 0\n15e-06 0.4\n20e-06 1'),
        DPMDiameterDistribution.MULTI_FIXED_VALUE: (
            'One "diameter weight" pair per line (weights are normalised), e.g.\n1e-06 30\n2e-06 60\n5e-06 10'),
        DPMDiameterDistribution.MULTI_NORMAL: (
            'One "mu sigma strength" triple per line, e.g.\n0.005 0.002 2\n0.011 0.001 1'),
    }

    def _validateDiameterDistribution(self, distribution):
        rows = self._DISTRIBUTION_ROWS.get(distribution, ())
        if 'diameter' in rows:
            self._ui.diameter.validate(self.tr('Diameter'), low=0, lowInclusive=False)
        if 'minDiameter' in rows:
            self._ui.minDiameter.validate(self.tr('Min. Diameter'), low=0, lowInclusive=False)
            self._ui.maxDiameter.validate(self.tr('Max. Diameter'))
            if self._ui.minDiameter.validatedFloat() > self._ui.maxDiameter.validatedFloat():
                raise ValueError(self.tr('Max. Diameter must be greater than Min. Diameter.'))
        if 'meanDiameter' in rows:
            self._ui.meanDiameter.validate(self.tr('Mean Diameter'))
        if 'spreadParameter' in rows:
            self._ui.spreadParameter.validate(self.tr('Spread Parameter'), low=0, lowInclusive=False)
        if 'stdDeviation' in rows:
            self._ui.stdDeviation.validate(self.tr('Std. Deviation'), low=0, lowInclusive=False)
        if 'expLambda' in rows:
            try:
                ok = float(self._expLambdaEdit.text()) > 0
            except ValueError:
                ok = self._expLambdaEdit.text().strip().startswith('$')
            if not ok:
                raise ValueError(self.tr('Lambda must be a positive number.'))
        if 'generalTable' in rows:
            from foamflow.openfoam.constant.cloud_properties import (
                _parseDistributionColumns, _parseDistributionTable)
            text = self._generalTableEdit.toPlainText()
            if distribution == DPMDiameterDistribution.MULTI_NORMAL:
                if not _parseDistributionColumns(text, 3):
                    raise ValueError(self.tr('The table needs at least one "mu sigma strength" row.'))
            elif distribution == DPMDiameterDistribution.MULTI_FIXED_VALUE:
                if not _parseDistributionColumns(text, 2):
                    raise ValueError(self.tr('The table needs at least one "diameter weight" row.'))
            elif not _parseDistributionTable(text):
                raise ValueError(self.tr(
                    'PDF Table needs at least two "diameter density" rows.'))

    def _saveDiameterDistribution(self, distribution):
        dd = self._injection.diameterDistribution
        dd.type = distribution
        rows = self._DISTRIBUTION_ROWS.get(distribution, ())
        for name in ('diameter', 'minDiameter', 'maxDiameter', 'meanDiameter',
                     'spreadParameter', 'stdDeviation'):
            if name in rows:
                setattr(dd, name, getattr(self._ui, name).batchableNumber())
        if 'expLambda' in rows:
            dd.expLambda = BatchableNumber(self._expLambdaEdit.text().strip())
        if 'generalTable' in rows:
            dd.generalTable = self._generalTableEdit.toPlainText().strip()

    def _saveInjectionTiming(self, injectionType):
        """Flow-rate group of patchFlowRate / cellZone (InjectionModel.C:517-553
        keys: uniformParcelSize, SOI, duration / massTotal).
        patchFlowRate / cellZone take
        the parcel basis, start time and stop time / total mass only."""
        flow = self._injection.injector.flowRate
        spec = self._ui.flowRateSpec.currentData()

        if spec == DPMFlowRateSpec.PARTICLE_COUNT:


            self._ui.numberOfParticlesPerParcel.validate(self.tr('Number of Particles per Parcel'),
                                                         low=0, lowInclusive=False)
            flow.particleCount.parcelPerSecond = self._ui.countParcelPerSecond.batchableNumber()
            flow.particleCount.numberOfParticlesPerParcel = self._ui.numberOfParticlesPerParcel.batchableNumber()










        elif injectionType == DPMInjectionType.CELL_ZONE:
            if not self._cloudTransient():
                raise ValueError(self.tr('cellZone injection with the Particle Volume basis needs a transient '
                                         'case whose time scheme is not steadyState or local Euler (OpenFOAM v13 rejects its total mass on a steady cloud); '
                                         'use the Particle Count basis.'))
            self._ui.totalMass.validate(self.tr('Total Mass'), low=0, lowInclusive=False)
            flow.particleVolume.totalMass = self._ui.totalMass.batchableNumber()
        flow.specification = spec
        self._ui.startTime.validate(self.tr('Start Time'), low=0, lowInclusive=True)
        flow.startTime = self._ui.startTime.batchableNumber()
        if injectionType != DPMInjectionType.CELL_ZONE:
            self._ui.stopTime.validate(self.tr('Stop Time'))
            if self._ui.startTime.validatedFloat() >= self._ui.stopTime.validatedFloat():
                raise ValueError(self.tr('Stop Time must be greater than Start Time.'))
            flow.stopTime = self._ui.stopTime.batchableNumber()

    def _saveNewInjectorType(self, injectionType, diameterDistribution):
        self._injection.name = self._ui.name.text()
        self._injection.type = injectionType
        if injectionType in (DPMInjectionType.PATCH_FLOW_RATE,
                             DPMInjectionType.CELL_ZONE):
            self._saveInjectionTiming(injectionType)









        if injectionType == DPMInjectionType.PATCH_FLOW_RATE:
            if self._surface in (None, '0'):
                raise ValueError(self.tr('Select Surface.'))
            pfr = self._injection.injector.patchFlowRateInjection
            pfr.bcid = self._surface
            pfr.particleVelocity.value = self._ui.surfaceParticleVelocity.vector(self.tr('Particle Velocity'))
            pfr.numberDensity = BatchableNumber(self._numberDensityEdit.text().strip() or '1')
            pfr.parcelConcentration = BatchableNumber(self._parcelConcentrationEdit.text().strip() or '1')
            pfr.ratioKind = self._ratioKindCombo.currentData() or ''
            pfr.flowRateProfile = self._flowRateProfileEdit.text().strip()
            pfr.phiName = self._phiNameEdit.text().strip()
            pfr.rhoName = self._rhoNameEdit.text().strip()
        elif injectionType == DPMInjectionType.CELL_ZONE:
            cz = self._injection.injector.cellZoneInjection
            cz.cellZone = self._cellZoneNameEdit.text().strip()
            if not cz.cellZone:
                raise ValueError(self.tr('Cell Zone name is required.'))
            cz.particleVelocity.value = self._ui.surfaceParticleVelocity.vector(self.tr('Particle Velocity'))
            cz.numberDensity = BatchableNumber(self._numberDensityEdit.text().strip() or '1')
        elif injectionType == DPMInjectionType.FIELD_ACTIVATED:
            if not self._cloudTransient():
                # InjectionModel.C:53-60 readMassTotal (FieldActivatedInjection.C:68): fatal
                # on a steady-state cloud (AUD-105).
                raise ValueError(self.tr('Field Activated injection needs a transient case whose time scheme is not steadyState or local Euler '
                                         '(OpenFOAM v13 rejects its Total Mass on a steady cloud).'))
            fa = self._injection.injector.fieldActivatedInjection
            for key, w in self._faEdits.items():
                setattr(fa, key, w.text().strip())
            fa.positions = self._faPositionsEdit.toPlainText().strip()
            from foamflow.openfoam.constant.cloud_properties import CloudProperties
            blank = [n for n, v in (('Reference Field', fa.referenceField), ('Threshold Field', fa.thresholdField),
                                    ('Factor', fa.factor), ('Parcels per Injector', fa.parcelsPerInjector),
                                    ('Total Mass', fa.massTotal), ('Injector Positions', fa.positions)) if not v]
            if blank:
                raise ValueError(self.tr('Field Activated injection needs: %1 (OpenFOAM v13 has no default).')
                                 .replace('%1', ', '.join(blank)))
            for text, what in [(fa.velocity, 'Velocity')] + [(ln, 'Position') for ln in fa.positions.splitlines() if ln.strip()]:
                CloudProperties._parseTriple(text, what)
            for v, what in ((fa.factor, 'Factor'), (fa.parcelsPerInjector, 'Parcels per Injector'),
                            (fa.massTotal, 'Total Mass'), (fa.soi, 'Start of Injection')):
                try:
                    float(v)
                except ValueError:
                    raise ValueError(self.tr('%1 must be a number.').replace('%1', what))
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
        self._validateDiameterDistribution(diameterDistribution)
        self._saveDiameterDistribution(diameterDistribution)

    def _setSurface(self, bcid):
        self._surface = bcid
        if self._surface != '0':
            self._ui.surface.setText(BoundaryDB.getBoundaryName(self._surface))

    def _injectionTypeChanged(self):
        type_ = self._ui.injectionType.currentData()
        self._ui.pointInjection.setVisible(type_ == DPMInjectionType.POINT)
        # flowRate applies to surface/cone (rate-driven parcel injection);
        # patchFlowRate / cellZone take its parcel basis, start time and (patchFlowRate)
        # stop time or (cellZone) total mass, because v13 requires uniformParcelSize, SOI
        # and duration / massTotal of every injection model (AUD-003).
        self._ui.flowRate.setVisible(type_ in (
            DPMInjectionType.SURFACE, DPMInjectionType.CONE,
            DPMInjectionType.PATCH_FLOW_RATE, DPMInjectionType.CELL_ZONE))
        self._ui.surfaceInjection.setVisible(type_ in (
            DPMInjectionType.SURFACE, DPMInjectionType.PATCH_FLOW_RATE, DPMInjectionType.CELL_ZONE))
        # Row 0 = surface selector, row 1 = particle velocity. patchFlowRateInjection
        # reads no U0 (AUD-143) and cellZoneInjection needs no surface but does read U0
        # (CellZoneInjection.C:171, AUD-118).
        self._ui.formLayout_10.setRowVisible(0, type_ in (
            DPMInjectionType.SURFACE, DPMInjectionType.PATCH_FLOW_RATE))
        self._ui.formLayout_10.setRowVisible(1, type_ in (
            DPMInjectionType.SURFACE, DPMInjectionType.CELL_ZONE))
        self._ui.surfaceParticleVelocityType.setVisible(type_ == DPMInjectionType.SURFACE)
        self._ui.coneInjection.setVisible(type_ == DPMInjectionType.CONE)

        self._extraParamsGroup.setVisible(type_ in (
            DPMInjectionType.PATCH_FLOW_RATE, DPMInjectionType.CELL_ZONE))
        self._lookupTableGroup.setVisible(type_ == DPMInjectionType.LOOKUP_TABLE)
        self._faGroup.setVisible(type_ == DPMInjectionType.FIELD_ACTIVATED)

        # Extra-params rows: cellZone name + volume flow rate only for cellZone.
        _ep = cast(QFormLayout, self._extraParamsGroup.layout())
        _ep.setRowVisible(self._cellZoneNameEdit, type_ == DPMInjectionType.CELL_ZONE)
        # cellZoneInjection reads no volume flow rate (CellZoneInjection.C:163-171, AUD-118);
        # patchFlowRateInjection reads no flowRateProfile (AUD-143).
        _ep.setRowVisible(self._volumeFlowRateEdit, False)
        _ep.setRowVisible(self._flowRateProfileEdit, False)
        for w in (self._ratioKindCombo, self._phiNameEdit, self._rhoNameEdit, self._parcelConcentrationEdit):
            _ep.setRowVisible(w, type_ == DPMInjectionType.PATCH_FLOW_RATE)
        # AUD-104: for patchFlowRateInjection the shared edit is the dimensionless
        # injected ratio (PatchFlowRateInjection.C:46-72), for cellZoneInjection a number density.
        _nd_label = _ep.labelForField(self._numberDensityEdit)
        if _nd_label is not None:
            _nd_label.setText(self.tr('Injected volume/mass ratio [-]:')
                              if type_ == DPMInjectionType.PATCH_FLOW_RATE
                              else self.tr('Number Density [1/m3]:'))



        cone_layout = cast(QFormLayout, self._ui.coneInjection.layout())
        for w in (self._ui.coneInjectorType, self._ui.outerRadius, self._ui.innerRadius,
                  self._ui.coneParticleSpeed,
                  self._ui.injectorPressure, self._ui.dischargeCoeff):
            cone_layout.setRowVisible(w, True)



        self._coneParticleSpeedChanged()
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
        # GG-551: simplifiedSiwek's coalCloudPositions / limestonePositions are
        # OpenFOAM vectorField files ("FoamFile { ... } ( (x y z) ... )"); read
        # them with the writer's own reader, which takes both forms.
        text = Path(path).read_text(encoding='utf-8', errors='ignore')
        if 'FoamFile' in text or text.lstrip().startswith('('):
            from foamflow.openfoam.constant.cloud_properties import CloudProperties
            foam_points = CloudProperties._readPositionsFile(str(path))
            if not foam_points:
                raise ValueError('No (x y z) entries found')
            return [Vector(PFloat(repr(float(x))), PFloat(repr(float(y))), PFloat(repr(float(z))))
                    for x, y, z in foam_points]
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
        self._updateConeRadiusRows()

    def _updateConeRadiusRows(self):
        # AUD-117: the radii also define the nozzle area of the discharge-speed mode.
        type_ = self._ui.coneInjectorType.currentData()
        speed = self._ui.coneParticleSpeed.currentData()
        layout = cast(QFormLayout, self._ui.coneInjection.layout())
        show = type_ != DPMConeInjectorType.POINT or speed == DPMParticleSpeed.FROM_DISCHARGE_COEFF
        layout.setRowVisible(self._ui.outerRadius, show)
        layout.setRowVisible(self._ui.innerRadius, show)

    def _coneParticleSpeedChanged(self):
        particleSpeed = self._ui.coneParticleSpeed.currentData()
        layout = cast(QFormLayout, self._ui.coneInjection.layout())
        layout.setRowVisible(self._ui.injectionSpeed, particleSpeed == DPMParticleSpeed.FROM_INJECTION_SPEED)
        layout.setRowVisible(self._ui.injectorPressure, particleSpeed == DPMParticleSpeed.FROM_PRESSURE)
        layout.setRowVisible(self._ui.dischargeCoeff, particleSpeed == DPMParticleSpeed.FROM_DISCHARGE_COEFF)
        self._updateConeRadiusRows()

    def _diameterDistributionChanged(self):
        distribution = self._ui.diameterDistribution.currentData()
        layout = cast(QFormLayout, self._ui.diameterParameters.layout())
        rows = self._DISTRIBUTION_ROWS.get(distribution, ())
        for name in ('diameter', 'minDiameter', 'maxDiameter', 'meanDiameter',
                     'spreadParameter', 'stdDeviation'):
            layout.setRowVisible(getattr(self._ui, name), name in rows)
        if hasattr(self, '_expLambdaEdit'):
            layout.setRowVisible(self._expLambdaEdit, 'expLambda' in rows)
            layout.setRowVisible(self._generalTableEdit, 'generalTable' in rows)
            hint = self._TABLE_HINTS.get(distribution)
            if hint:
                self._generalTableEdit.setPlaceholderText(self.tr(hint))

    def _addMassBasisRow(self, layout, transient):
        """GG-810: on a transient case a Particle Volume injection is specified
        by total mass (massTotal + flowRateProfile) or by mass flow rate; v13
        InjectionModel.C readMassFlowRate takes either, never both, and a steady
        cloud takes massFlowRate only (so the row is transient-only)."""
        combo = QComboBox()
        combo.setObjectName('massBasis')
        combo.addItem(self.tr('Total Mass'), 'massTotal')
        combo.addItem(self.tr('Mass Flow Rate'), 'massFlowRate')
        stored = self._injection.injector.flowRate.particleVolume.massBasis
        combo.setCurrentIndex(1 if stored == 'massFlowRate' else 0)
        layout.insertRow(1, self.tr('Mass Basis'), combo)
        layout.setRowVisible(combo, transient)
        self._massBasisCombo = combo

        def show(_i=None):
            if not transient:
                return
            byRate = combo.currentData() == 'massFlowRate'
            layout.setRowVisible(self._ui.totalMass, not byRate)
            layout.setRowVisible(self._ui.volumeFlowRate, not byRate)
            layout.setRowVisible(self._ui.massFlowRate, byRate)
        combo.currentIndexChanged.connect(show)
        show()

    def _saveMassBasis(self):
        combo = getattr(self, '_massBasisCombo', None)
        if combo is not None and self._cloudTransient():
            self._injection.injector.flowRate.particleVolume.massBasis = combo.currentData()

    # P1-02 / P2-02 (AJ AT): the injection table is staged by Browse and
    # registered only when OK accepts the injector.
    def _stageLookupTableFile(self, source: Path) -> bool:
        from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
        from foamflow.openfoam.constant.external_attachments import injection_table_target
        if not source.is_file():
            QMessageBox.warning(
                self, self.tr('Input Error'),
                self.tr('Could not use injection table {0}: the file cannot be read.').format(str(source)))
            return False
        target = injection_table_target(source, SpeciesCombustionModelDB.getExternalDataFiles())
        self._pendingLookupTable = (source, target)
        self._ltInputFileEdit.setText(target)
        self._ltInputFileEdit.setToolTip(str(source))
        return True

    def _commitLookupTableFile(self, injectionType):
        """Register the staged table; a failure is raised as ValueError for OK to show."""
        pending = getattr(self, '_pendingLookupTable', None)
        if pending is None or injectionType != DPMInjectionType.LOOKUP_TABLE:
            return
        source, target = pending
        if self._ltInputFileEdit.text().strip() != target:
            return  # the name was typed over after Browse: nothing to attach
        try:
            self._registerLookupTableFile(source, target)
        except Exception as exc:  # noqa: BLE001 -- shown to the user, OK refused
            raise ValueError(self.tr('Could not attach injection table {0} as {1}: {2}')
                             .format(str(source), target, str(exc))) from exc
        self._pendingLookupTable = None


    # -- GW.6 models/08_dpm_injection (owner yes 2026-12-07; decision adopt fable) ----------------
    # Injection type sits under Injection name, above the tabs. The first tab is 'Schedule' (the
    # point-injection fields) and is shown only for the Point type; the dialog opens on the first
    # tab with content for the chosen type. '&' in tab titles is drawn; OK is the default button.
    # Controls are moved, never renamed; the save reads the same widgets whatever is shown.
    _reorganizeWorkflowTabsBeforeGW6 = _reorganizeWorkflowTabs

    def _reorganizeWorkflowTabs(self):
        from foamflow.view.setup.models.literal_tab_widget import escapeAmpersands
        self._reorganizeWorkflowTabsBeforeGW6()
        tabs = self._ui.tabWidget
        typeRow = self._ui.widget_8
        typeRow.parentWidget().layout().removeWidget(typeRow)
        contents = self._ui.dicalogContents.layout()
        contents.insertWidget(contents.indexOf(self._ui.widget) + 1, typeRow)
        schedule = tabs.indexOf(self._ui.tab)
        tabs.setTabText(schedule, self.tr('Schedule'))
        tabs.setTabToolTip(schedule, self.tr('Point injection: particles per point, time, mass, velocity, positions'))
        for i in range(tabs.count()):
            tabs.setTabText(i, escapeAmpersands(tabs.tabText(i)))
        controller = getattr(tabs, '_responsiveLabelController', None)
        if controller is not None:  # the full / compact labels it switches between
            controller._standard = [tabs.tabText(i) for i in range(tabs.count())]
            controller._compact[schedule] = self.tr('Sched.')
            controller._apply()
        self._ui.ok.setDefault(True)
        self._ui.ok.setAutoDefault(True)

    _reorganizeWorkflowTabs.__wrapped__ = _reorganizeWorkflowTabsBeforeGW6

    def _tabHasContentGW6(self, index):
        tabs = self._ui.tabWidget
        page = tabs.widget(index)
        if not tabs.isTabVisible(index) or page is None:
            return False
        return any(child.isVisibleTo(page) for child in page.findChildren(QWidget)
                   if child.parentWidget() is page and not isinstance(child, QLabel))

    _injectionTypeChangedBeforeGW6 = _injectionTypeChanged

    def _injectionTypeChanged(self):
        self._injectionTypeChangedBeforeGW6()
        tabs = self._ui.tabWidget
        tabs.setTabVisible(tabs.indexOf(self._ui.tab),
                           self._ui.injectionType.currentData() == DPMInjectionType.POINT)
        if not self._tabHasContentGW6(tabs.currentIndex()):
            for i in range(tabs.count()):
                if self._tabHasContentGW6(i):
                    tabs.setCurrentIndex(i)
                    break

    _injectionTypeChanged.__wrapped__ = _injectionTypeChangedBeforeGW6

    # -- GW.7 PF-3: the writer's rule for a transient cloud (local time stepping tracks steadily) --
    @staticmethod
    def _cloudTransient() -> bool:
        from foamflow.openfoam.constant.cloud_properties import cloudTracksTransiently
        return cloudTracksTransiently()

    # -- GW.7 PF-2: 'Weighting', the v13 size exponent Q (distribution.C:85, mandatory) ------------
    # Shown for every distribution but one diameter (no Q) and the two Rosin-Rammler types, whose
    # number / mass choice is the type itself. The stored text is '' while the type's own value stands.
    _NO_WEIGHTING = (DPMDiameterDistribution.FIXED_VALUE, DPMDiameterDistribution.ROSIN_RAMMLER,
                     DPMDiameterDistribution.MASS_ROSIN_RAMMLER)
    _addDistributionWidgetsBeforePF2 = _addDistributionWidgets

    def _addDistributionWidgets(self):
        from PySide6.QtWidgets import QLineEdit
        self._addDistributionWidgetsBeforePF2()
        self._weightingQ = str(self._injection.diameterDistribution.sizeExponentQ or '').strip()
        form = cast(QFormLayout, self._ui.diameterParameters.layout())
        self._weightingCombo = QComboBox(self._ui.diameterParameters)
        self._weightingCombo.setObjectName('distributionWeighting')
        self._weightingCombo.addItem(self.tr('By number (Q = 0)'), '0')
        self._weightingCombo.addItem(self.tr('By volume or mass (Q = 3)'), '3')
        self._weightingCombo.addItem(self.tr('Other exponent'), 'other')
        self._weightingCombo.setToolTip(self.tr(
            'What the distribution counts: number of particles, or their volume (mass). Written as Q.'))
        self._weightingEdit = QLineEdit(self._ui.diameterParameters)
        self._weightingEdit.setObjectName('distributionQ')
        self._weightingEdit.setToolTip(self.tr('Size exponent Q, zero or positive, for example 2 for surface area'))
        form.addRow(self.tr('Weighting'), self._weightingCombo)
        form.addRow(self.tr('Exponent Q'), self._weightingEdit)
        self._weightingCombo.currentIndexChanged.connect(self._weightingChosen)
        self._weightingEdit.textEdited.connect(self._weightingChosen)

    _addDistributionWidgets.__wrapped__ = _addDistributionWidgetsBeforePF2

    def _weightingChosen(self, *_):
        choice = self._weightingCombo.currentData()
        self._weightingQ = self._weightingEdit.text().strip() if choice == 'other' else choice
        self._showWeightingRows()

    def _showWeightingRows(self):
        form = cast(QFormLayout, self._ui.diameterParameters.layout())
        shown = self._ui.diameterDistribution.currentData() not in self._NO_WEIGHTING
        form.setRowVisible(self._weightingCombo, shown)
        form.setRowVisible(self._weightingEdit, shown and self._weightingCombo.currentData() == 'other')

    @staticmethod
    def _defaultWeighting(distribution) -> str:
        from foamflow.openfoam.constant.cloud_properties import DEFAULT_SIZE_EXPONENT_Q
        return str(DEFAULT_SIZE_EXPONENT_Q.get(distribution, 0))

    _diameterDistributionChangedBeforePF2 = _diameterDistributionChanged

    def _diameterDistributionChanged(self):
        self._diameterDistributionChangedBeforePF2()
        q = self._weightingQ or self._defaultWeighting(self._ui.diameterDistribution.currentData())
        try:
            q = f'{float(q):g}'
        except ValueError:
            pass
        row = self._weightingCombo.findData(q)
        blocked = self._weightingCombo.blockSignals(True)       # the type shows its own value; nothing is chosen
        self._weightingCombo.setCurrentIndex(row if row >= 0 else self._weightingCombo.findData('other'))
        self._weightingCombo.blockSignals(blocked)
        if row < 0:
            self._weightingEdit.setText(q)
        self._showWeightingRows()

    _diameterDistributionChanged.__wrapped__ = _diameterDistributionChangedBeforePF2
    _validateDiameterDistributionBeforePF2 = _validateDiameterDistribution

    def _validateDiameterDistribution(self, distribution):
        self._validateDiameterDistributionBeforePF2(distribution)
        if distribution not in self._NO_WEIGHTING and self._weightingCombo.currentData() == 'other':
            try:
                ok = 0 <= float(self._weightingEdit.text()) < float('inf')
            except ValueError:
                ok = False
            if not ok:
                raise ValueError(self.tr('Exponent Q must be zero or a positive number.'))

    _validateDiameterDistribution.__wrapped__ = _validateDiameterDistributionBeforePF2
    _saveDiameterDistributionBeforePF2 = _saveDiameterDistribution

    def _saveDiameterDistribution(self, distribution):
        self._saveDiameterDistributionBeforePF2(distribution)
        q = '' if distribution in self._NO_WEIGHTING else self._weightingQ
        self._injection.diameterDistribution.sizeExponentQ = '' if q == self._defaultWeighting(distribution) else q

    _saveDiameterDistribution.__wrapped__ = _saveDiameterDistributionBeforePF2
