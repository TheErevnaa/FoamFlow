#!/usr/bin/env python
# -*- coding: utf-8 -*-
import qasync
from PySide6.QtWidgets import QDialog, QMessageBox
 
from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.base.model.model import DPMParticleType
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.region_db import RegionDB
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from widgets.async_message_box import AsyncMessageBox
from .energy_dialog_ui import Ui_EnergyDialog
 
 
class EnergyDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_EnergyDialog()
        self._ui.setupUi(self)
 
        self._includeDeniedMessage = None
        self._notIncludeDeniedMessage = None
 
        if ModelsDB.isMultiphaseModelOn() and not GeneralDB.isCompressible():
            self._includeDeniedMessage = self.tr('Energy Model is unavailable in incompressible Multiphase model.\n'
                                                 'Select Compressible flow type to enable Energy with multiphase.')
 
        if GeneralDB.isCompressible() and GeneralDB.isDensityBased():
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included for density-based compressible solver (shockFluid).')
        elif DPMModelManager.isModelOn() and DPMModelManager.particleType() in (DPMParticleType.DROPLET, DPMParticleType.COMBUSTING):
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included when DPM Model is active.')
        elif RegionDB.isMultiRegion():
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included in Multi-region mode.')
        elif ModelsDB.isRadiationModelOn():
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included when Radiation is active.')
        elif SpeciesCombustionModelDB.getWorkflowType() != 'off':
            self._notIncludeDeniedMessage = self.tr('Energy Model must be included when Species Transport or Combustion is active.')
 
        self._connectSignalsSlots()
 
        self._load()
 
    @qasync.asyncSlot()
    async def accept(self):
        try:
            with coredb.CoreDB() as db:
                ModelsDB.setEnergyModel(self._ui.include.isChecked(), db=db)
        except Exception as e:
            QMessageBox.warning(self, self.tr("Save Error"), self.tr(f"Failed to persist energy model: {e}"))
            return
 
        super().accept()
 
        if not self._ui.include.isChecked():
            await AsyncMessageBox().information(
                self, self.tr('Warning'),
                self.tr('Available material properties or specifications might have changed. '
                        'Please confirm the property values before continuing.'))

    def _connectSignalsSlots(self):
        if self._includeDeniedMessage is not None:
            self._ui.include.clicked.connect(self._denyInclude)

        if self._notIncludeDeniedMessage is not None:
            self._ui.notInclude.clicked.connect(self._denyNotInclude)

    def _load(self):
        if ModelsDB.isEnergyModelOn():
            self._ui.include.setChecked(True)
        else:
            self._ui.notInclude.setChecked(True)

    @qasync.asyncSlot()
    async def _denyInclude(self):
        self._ui.notInclude.setChecked(True)
        await AsyncMessageBox().information(self, self.tr('Input Error'), self._includeDeniedMessage)

    @qasync.asyncSlot()
    async def _denyNotInclude(self):
        self._ui.include.setChecked(True)
        await AsyncMessageBox().information(self, self.tr('Input Error'), self._notIncludeDeniedMessage)
