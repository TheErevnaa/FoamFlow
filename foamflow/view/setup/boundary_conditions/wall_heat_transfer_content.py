#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
from uuid import UUID

import pandas as pd
import qasync
from PySide6.QtWidgets import QWidget, QStackedWidget

from foamflow_core.natural_name_uuid import uuidToNnstr
from foamflow_core.pfloat import PFloat
from widgets.simple_sheet_dialog import SimpleSheetDialog

from foamflow.base.base import TrackedData
from foamflow.base.boundary.wall import WallHeatTransfer
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import WallHeatTransferMode
from foamflow.coredb.project import Project
from foamflow.view.setup.boundary_conditions.wall_heat_transfer_content_ui import Ui_WallHeatTransferContent


class WallHeatTransferContent(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_WallHeatTransferContent()
        self._ui.setupUi(self)

        # Create stacked widget for thermal sub-mode panels
        self._thermalStack = QStackedWidget(self)

        # Index 0: blank page for Adiabatic mode (shows nothing)
        self._adiabaticPage = QWidget()
        self._thermalStack.addWidget(self._adiabaticPage)

        # Reparent the four sub-mode panels from the UI layout into the stack
        self._thermalStack.addWidget(self._ui.constantTemperature)       # index 1
        self._thermalStack.addWidget(self._ui.temperatureDistribution)   # index 2
        self._thermalStack.addWidget(self._ui.constantHeatFlux)          # index 3
        self._thermalStack.addWidget(self._ui.convection)                # index 4

        # Index 5: external coupled (co-simulation) — built programmatically.
        from PySide6.QtWidgets import QFormLayout, QLineEdit, QComboBox
        self._externalCoupledPage = QWidget()
        ecForm = QFormLayout(self._externalCoupledPage)
        self._ecCommsDir = QLineEdit('${FOAM_CASE}/comms')
        self._ecCommsDir.setObjectName('ecCommsDir')
        self._ecFile = QLineEdit('data')
        self._ecFile.setObjectName('ecFile')
        self._ecInitByExternal = QComboBox()
        self._ecInitByExternal.setObjectName('ecInitByExternal')
        self._ecInitByExternal.addItem(self.tr('Yes'), 'true')
        self._ecInitByExternal.addItem(self.tr('No'), 'false')
        self._ecValue = QLineEdit('300')
        self._ecValue.setObjectName('ecValue')
        ecForm.addRow(self.tr('Comms Directory'), self._ecCommsDir)
        ecForm.addRow(self.tr('Data File'), self._ecFile)
        ecForm.addRow(self.tr('Initialise By External'), self._ecInitByExternal)
        ecForm.addRow(self.tr('Seed Temperature [K]'), self._ecValue)
        self._thermalStack.addWidget(self._externalCoupledPage)          # index 5

        # Add the stacked widget to the main vertical layout
        self.layout().addWidget(self._thermalStack)

        self._temperatureDistributionName = None
        self._temperatureDistribution = TrackedData()

        self._connectSignalsSlots()

        # --- Tab order fix ---
        # QStackedWidget reparenting of thermal sub-mode panels breaks
        # the natural tab chain. Ensure the mode combo leads into the
        # most common panel widgets.
        self.setTabOrder(self._ui.mode, self._ui.temperature)
        self.setTabOrder(self._ui.temperature, self._ui.heatFlux)
        self.setTabOrder(self._ui.heatFlux, self._ui.heatTransferCoefficient)
        self.setTabOrder(self._ui.heatTransferCoefficient, self._ui.freeStreamTemperature)

        self._ui.mode.addItem(self.tr('Adiabatic'), WallHeatTransferMode.ADIABATIC)
        self._ui.mode.addItem(self.tr('Constant Temperature'), WallHeatTransferMode.CONSTANT_TEMPERATURE)
        self._ui.mode.addItem(self.tr('Temperature Distribution'), WallHeatTransferMode.TEMPERATURE_DISTRIBUTION)
        self._ui.mode.addItem(self.tr('Constant Heat Flux'), WallHeatTransferMode.CONSTANT_HEAT_FLUX)
        self._ui.mode.addItem(self.tr('Convection and Radiation'), WallHeatTransferMode.CONVECTION)
        self._ui.mode.addItem(self.tr('External Coupled (co-simulation)'), WallHeatTransferMode.EXTERNAL_COUPLED)
        # Rarefied-gas Smoluchowski temperature jump. The writer (t.py) reads
        # Twall from the sibling <temperature>, so this mode reuses the same
        # Temperature row as Constant Temperature; its accommodation
        # coefficient and gamma live in the wall dialog's Rarefied Gas group.
        self._ui.mode.addItem(self.tr('Smoluchowski Temperature Jump (rarefied gas)'),
                              WallHeatTransferMode.SMOLUCHOWSKI_JUMP)

        parent.layout().addWidget(self)

    def data(self):
        mode=self._ui.mode.currentData()

        data = WallHeatTransfer(mode=self._ui.mode.currentData())
        if mode in (WallHeatTransferMode.CONSTANT_TEMPERATURE,
                    WallHeatTransferMode.SMOLUCHOWSKI_JUMP):
            # smoluchowskiJumpT reads Twall from the same <temperature> leaf.
            data.temperature = str(PFloat(self._ui.temperature.text(), self.tr('Temperature')))
        elif mode == WallHeatTransferMode.TEMPERATURE_DISTRIBUTION:
            if self._temperatureDistribution.isNone() and self._temperatureDistributionName.int == 0:
                raise ValueError(self.tr('Edit Temperature Distribution.'))

            if self._temperatureDistribution.isModified():
                data.temperatureDistribution = pd.DataFrame(self._temperatureDistribution.data())
        elif mode == WallHeatTransferMode.CONSTANT_HEAT_FLUX:
            data.heatFlux = str(PFloat(self._ui.heatFlux.text(), self.tr('Temperature')))
        elif mode == WallHeatTransferMode.CONVECTION:
            data.heatTransferCoefficient = str(
                PFloat(self._ui.heatTransferCoefficient.text(), self.tr('Heat Transfer Coefficient')))
            data.freeStreamTemperature = str(
                PFloat(self._ui.freeStreamTemperature.text(), self.tr('Free Stream Temperature')))
            data.externalEmissivity = str(
                PFloat(self._ui.externalEmissivity.text(), self.tr('External Emissivity'), low=0, high=1))
            data.wallLayers = self._ui.wallLayers.data()
        elif mode == WallHeatTransferMode.EXTERNAL_COUPLED:
            data.commsDir = self._ecCommsDir.text().strip() or '${FOAM_CASE}/comms'
            data.couplingFile = self._ecFile.text().strip() or 'data'
            data.initByExternal = self._ecInitByExternal.currentData()
            data.temperature = str(PFloat(self._ecValue.text(), self.tr('Seed Temperature')))

        return data

    def validate(self):
        mode = self._ui.mode.currentData()

        if mode in (WallHeatTransferMode.CONSTANT_TEMPERATURE,
                    WallHeatTransferMode.SMOLUCHOWSKI_JUMP):
            self._ui.temperature.validate(self.tr('Temperature'))
        elif mode == WallHeatTransferMode.TEMPERATURE_DISTRIBUTION:
            if (self._temperatureDistribution.isNone()
                    and (self._temperatureDistributionName is None or self._temperatureDistributionName.int == 0)):
                raise ValueError(self.tr('Edit Temperature Distribution.'))
        elif mode == WallHeatTransferMode.CONSTANT_HEAT_FLUX:
            self._ui.heatFlux.validate(self.tr('Heat Flux'))
        elif mode == WallHeatTransferMode.CONVECTION:
            self._ui.heatTransferCoefficient.validate(self.tr('Heat Transfer Coefficient'))
            self._ui.freeStreamTemperature.validate(self.tr('Free Stream Temperature'))
            self._ui.externalEmissivity.validate(self.tr('External Emissivity'), low=0, high=1)
            self._ui.wallLayers.validate()
        elif mode == WallHeatTransferMode.EXTERNAL_COUPLED:
            PFloat(self._ecValue.text(), self.tr('Seed Temperature'))

    def _connectSignalsSlots(self):
        self._ui.mode.currentIndexChanged.connect(self._onModeChanged)
        self._ui.editTemperatureDistribution.clicked.connect(self._onEditTemperatureDistribution)

    def load(self, xpath):
        db = coredb.CoreDB()

        self._setMode(WallHeatTransferMode(db.getValue(xpath + '/type')))
        self._ui.temperature.setText(db.getValue(xpath + '/temperature'))
        self._temperatureDistributionName = UUID(db.getValue(xpath + '/temperatureDistributionName'))
        self._ui.heatFlux.setText(db.getValue(xpath + '/heatFlux'))
        self._ui.heatTransferCoefficient.setText(db.getValue(xpath + '/heatTransferCoefficient'))
        self._ui.freeStreamTemperature.setText(db.getValue(xpath + '/freeStreamTemperature'))
        self._ui.externalEmissivity.setText(db.getValue(xpath + '/externalEmissivity'))
        self._ui.wallLayers.load(xpath + '/wallLayers')

        ecXpath = xpath + '/externalCoupled'
        if db.exists(ecXpath + '/commsDir'):
            self._ecCommsDir.setText(db.getValue(ecXpath + '/commsDir'))
            self._ecFile.setText(db.getValue(ecXpath + '/file'))
            idx = self._ecInitByExternal.findData(db.getValue(ecXpath + '/initByExternal'))
            if idx >= 0:
                self._ecInitByExternal.setCurrentIndex(idx)
        self._ecValue.setText(db.getValue(xpath + '/temperature'))

    def _setMode(self, mode):
        self._ui.mode.setCurrentIndex(self._ui.mode.findData(mode))
        self._onModeChanged()

    def _onModeChanged(self):
        mode = self._ui.mode.currentData()
        page_map = {
            WallHeatTransferMode.ADIABATIC: 0,
            WallHeatTransferMode.CONSTANT_TEMPERATURE: 1,
            WallHeatTransferMode.TEMPERATURE_DISTRIBUTION: 2,
            WallHeatTransferMode.CONSTANT_HEAT_FLUX: 3,
            WallHeatTransferMode.CONVECTION: 4,
            WallHeatTransferMode.EXTERNAL_COUPLED: 5,
            # Smoluchowski shows the same Temperature row (its Twall).
            WallHeatTransferMode.SMOLUCHOWSKI_JUMP: 1,
        }
        self._thermalStack.setCurrentIndex(page_map.get(mode, 0))

    @qasync.asyncSlot()
    async def _onEditTemperatureDistribution(self):
        if self._temperatureDistribution.isNone() and self._temperatureDistributionName.int != 0:
            self._temperatureDistribution = TrackedData(
                Project.instance().fileDB().getDataFrame(uuidToNnstr(self._temperatureDistributionName)).values.tolist())

        dialog = SimpleSheetDialog(
            self, self.tr('Temperature Distribution'), ['x', 'y', 'z', 't'], self._temperatureDistribution.data())
        try:
            self._temperatureDistribution.setData(await dialog.show())
        except asyncio.exceptions.CancelledError:
            return
