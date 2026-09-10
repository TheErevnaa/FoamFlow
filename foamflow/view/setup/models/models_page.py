#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

logger = logging.getLogger(__name__)

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidgetItem

from foamflow.base.model.model import Models, DPMParticleType
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB, MultiphaseModel, RadiationModel, FilmModel
from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
from foamflow.coredb.project import Project
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB
from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.collapsible_group import CollapsibleGroup
from foamflow.view.widgets.dialog_helper import (
    DialogManagerMixin, showModelessEditor)
from .DPM.DPM_dialog import DPMDialog
from .energy_dialog import EnergyDialog
from .models_page_ui import Ui_ModelsPage
from .multiphase_dialog import MultiphaseModelDialog
from .radiation_dialog import RadiationDialog
from .species_combustion_dialog import SpeciesCombustionDialog
from .film_dialog import FilmDialog
from .structural_dialog import StructuralDialog
from .attached_files_panel import AttachedFilesPanel
from .turbulence_dialog import TurbulenceModelDialog
from .user_defined_scalars_dialog import UserDefinedScalarsDialog


class ModelItem(QListWidgetItem):
    def __init__(self, parent, model: Models, title, loadFunction, dialogClass = None):
        super().__init__(parent)
        self._model: Models = model
        self._title = title + ' / '
        self._load = loadFunction
        self._dialogClass = dialogClass

    def isEditable(self):
        return self._dialogClass is not None

    def openDialog(self, parent):
        if self._dialogClass:
            dialog = self._dialogClass(parent)
            dialog.accepted.connect(self.load)
            return showModelessEditor(
                parent, dialog, f'model.{self._model.value}')

        return None

    def load(self):
        self.setText(self._title + self._load())

        if self.isEditable():
            self.setFlags(self.flags() | Qt.ItemFlag.ItemIsEnabled)
        else:
            self.setFlags(self.flags() & ~Qt.ItemFlag.ItemIsEnabled)

    @property
    def model(self) -> Models:
        return self._model

    @property
    def dialogClass(self):
        return self._dialogClass

    @dialogClass.setter
    def dialogClass(self, dc):
        self._dialogClass = dc


class ModelsPage(ContentPage, DialogManagerMixin):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_ModelsPage()
        self._ui.setupUi(self)

        self._dialog = None
        self._modelessDialogs = set()

        self._items = {}

        multiphaseModelTexts = {
            MultiphaseModel.OFF: self.tr('Off'),
            MultiphaseModel.VOLUME_OF_FLUID: self.tr('Volume of Fluid'),
            MultiphaseModel.EULER_EULER: self.tr('Euler-Euler'),
            MultiphaseModel.DRIFT_FLUX: self.tr('Drift Flux'),
            MultiphaseModel.COMPRESSIBLE_VOF: self.tr('Compressible VOF'),
        }

        turbulenceModelTexts = {
            TurbulenceModel.INVISCID:           self.tr('Inviscid'),
            TurbulenceModel.LAMINAR:            self.tr('Laminar'),
            TurbulenceModel.SPALART_ALLMARAS:   self.tr('Spalart-Allmaras'),
            TurbulenceModel.K_EPSILON:          self.tr('k-epsilon'),
            TurbulenceModel.K_OMEGA:            self.tr('k-omega'),
            TurbulenceModel.TRANSITION_SST:     self.tr('Transition SST'),
            TurbulenceModel.DES:                self.tr('DES'),
            TurbulenceModel.LES:                self.tr('LES'),
        }

        DPMParticleTypeTexts = {
            DPMParticleType.NONE        : self.tr('None'),
            DPMParticleType.INERT       : self.tr('Inert'),
            DPMParticleType.DROPLET     : self.tr('Droplet'),
            DPMParticleType.COMBUSTING  : self.tr('Combusting'),
            DPMParticleType.DENSE       : self.tr('Dense'),
        }

        # Solver algorithm and flow formulation live on Setup > General.
        self._addModelItem(Models.TURBULENCE,
                           self.tr('Turbulence'),
                           self._getTurbulenceStatusText, TurbulenceModelDialog)

        self._addModelItem(Models.ENERGY,
                           self.tr('Energy'),
                           lambda: self.tr('Include') if ModelsDB.isEnergyModelOn() else self.tr('Not Include'),
                           EnergyDialog)

        self._addModelItem(Models.MULTIPHASE,
                           self.tr('Multiphase'),
                           lambda: multiphaseModelTexts[ModelsDB.getMultiphaseModel()],
                           MultiphaseModelDialog)

        # -- Species & Combustion --
        workflow_names = {
            'off': self.tr('Off'),
            'nonReactingMulticomponent': self.tr('Species Transport'),
            'reactingMulticomponent': self.tr('Reacting Species Transport'),
            'premixedXi': self.tr('Premixed Combustion (Xi)'),
            'zoneCombustion': self.tr('Zone Combustion'),
        }
        self._addModelItem(Models.SPECIES_COMBUSTION,
                           self.tr('Species & Combustion'),
                           lambda: workflow_names.get(SpeciesCombustionModelDB.getWorkflowType(), self.tr('Off')),
                           SpeciesCombustionDialog)

        # -- Particle & Scalar Models --
        self._addModelItem(Models.DPM,
                           self.tr('DPM / Lagrangian'),
                           lambda: self._getDPMStatusText(DPMParticleTypeTexts),
                           DPMDialog)

        self._addModelItem(Models.SCALARS,
                           self.tr('User-defined Scalars'),
                           lambda: self.tr('Defined') if UserDefinedScalarsDB.hasDefined() else self.tr('Not Defined'),
                           UserDefinedScalarsDialog)

        # -- Advanced Physics --
        self._addModelItem(Models.RADIATION,
                           self.tr('Radiation'),
                           lambda: self._getRadiationStatusText(),
                           RadiationDialog)

        film_names = {
            FilmModel.OFF: self.tr('Off'),
            FilmModel.ISOTHERMAL: self.tr('Isothermal'),
            FilmModel.THERMAL: self.tr('Thermal'),
        }
        self._addModelItem(Models.FILM,
                           self.tr('Thin Film'),
                           lambda: film_names.get(ModelsDB.getFilmModel(), self.tr('Off')),
                           FilmDialog)

        self._addModelItem(Models.STRUCTURAL,
                           self.tr('Structural Mechanics'),
                           lambda: self.tr('Structural') if (coredb.CoreDB().getValue('/models/structuralModels/analysisType') == 'structural') else self.tr('Thermal Only'),
                           StructuralDialog)

        # V1 physics workflow order: establish energy and momentum modelling
        # first, then phase/radiation/species physics and specialised models.
        order = (
            Models.ENERGY, Models.TURBULENCE, Models.MULTIPHASE,
            Models.RADIATION, Models.SPECIES_COMBUSTION, Models.DPM,
            Models.STRUCTURAL, Models.FILM, Models.SCALARS,
        )
        for target_row, model in enumerate(order):
            item = self._items[model]
            current_row = self._ui.list.row(item)
            self._ui.list.insertItem(target_row, self._ui.list.takeItem(current_row))
        self._ui.list.setUniformItemSizes(True)
        self._ui.list.setMinimumHeight(9 * 26 + 8)

        for i in range(self._ui.list.count()):
            self._ui.list.item(i).load()

        # F3: external data file attachments (picker/copy/provenance).
        self._attachedFilesGroup = CollapsibleGroup(
            self.tr('External Data Files'), 'modelsAttachedFiles', self)
        self._attachedFilesPanel = AttachedFilesPanel(self._attachedFilesGroup.body())
        self._attachedFilesGroup.setBodyWidget(self._attachedFilesPanel)
        self._ui.verticalLayout.insertWidget(self._ui.verticalLayout.count() - 1,
                                             self._attachedFilesGroup)

        self._connectSignalsSlots()
        self._updateEnabled()

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)
        # app.meshUpdated.connect(self._meshUpdated)

        self._ui.list.itemSelectionChanged.connect(self._selectionChanged)
        self._ui.list.itemDoubleClicked.connect(self._edit)

        self._ui.edit.clicked.connect(self._edit)

    def _updateEnabled(self):
        if WorkflowAPIFacade.instance().is_solver_active():
            self._ui.list.setEnabled(False)
            self._ui.edit.setEnabled(False)
        else:
            self._ui.list.setEnabled(True)
            self._selectionChanged()

    def _selectionChanged(self):
        if self._ui.list.selectedItems():
            self._ui.edit.setEnabled(True)
        else:
            self._ui.edit.setEnabled(False)

    def _edit(self):
        if WorkflowAPIFacade.instance().is_solver_active():
            return

        item = self._ui.list.currentItem()
        self._dialog = item.openDialog(self)
        if self._dialog is not None:
            dialog = self._dialog
            self._modelessDialogs.add(dialog)
            dialog.destroyed.connect(
                lambda *_args, d=dialog: self._modelessDialogs.discard(d))
            self._dialog.accepted.connect(self._reloadAll)

    def closeEvent(self, event):
        for dialog in tuple(self._modelessDialogs):
            dialog.close()
        self._modelessDialogs.clear()
        super().closeEvent(event)

    def _reloadAll(self):
        """Reload all model items to reflect cross-item changes."""
        for i in range(self._ui.list.count()):
            self._ui.list.item(i).load()

    def _addModelItem(self, model, title, loadFunction, dialogClass=None):
        item = ModelItem(self._ui.list, model, title, loadFunction, dialogClass)
        self._items[model] = item

    def _getTurbulenceStatusText(self):
        try:
            key = TurbulenceModelsDB.getModelKey()
            from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
            entry = TurbulenceRegistry.instance().get_model(key)
            return entry.label if entry is not None else key
        except Exception:
            return str(TurbulenceModelsDB.getModel().value)

    def _getDPMStatusText(self, texts):
        try:
            from foamflow.base.model.DPM_model import DPMModelManager
            props = DPMModelManager.properties()
            ptype = props.particleType
            return texts.get(ptype, self.tr('None'))
        except Exception:
            logger.exception('Failed to load DPM model properties')
            return self.tr('None')

    def _getRadiationStatusText(self):
        model = ModelsDB.getRadiationModel()
        names = {
            RadiationModel.OFF: self.tr('Off'),
            RadiationModel.P1: self.tr('P1'),
            RadiationModel.FVDOM: self.tr('fvDOM'),
            RadiationModel.VIEW_FACTOR: self.tr('viewFactor'),
            RadiationModel.OPAQUE_SOLID: self.tr('Opaque Solid'),
        }
        return names.get(model, self.tr('Off'))
