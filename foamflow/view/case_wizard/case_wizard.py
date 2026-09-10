#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path

from PySide6.QtWidgets import QWizard

from foamflow.coredb import coredb
from foamflow.coredb.models_db import MultiphaseModel
from .case_wizard_ui import Ui_CaseWizard
from .gravity_model_page import GravityModelPage
from .last_page import LastPage
from .multiphase_model_page import MultiphaseModelPage
from .species_model_page import SpeciesModelPage
from .workspace_page import WorkspacePage

LAST = -1
WORKSPACE = 0
FLOW_TYPE = 1
SOLVER_TYPE = 2
ENERGY_MODEL = 3
MULTIPHASE_MODEL = 4
GRAVITY_MODEL = 5
SPECIES_MODEL = 6
LAST_PAGE = 7


class CaseWizard(QWizard):
    def __init__(self, parent, path: Path=None):
        super(CaseWizard, self).__init__(parent)

        self._meshProject = path is not None
        self._db = coredb.createDB()

        self._ui = Ui_CaseWizard()
        self._ui.setupUi(self)

        self.setPage(WORKSPACE, WorkspacePage(self, path))
        self.setPage(MULTIPHASE_MODEL, MultiphaseModelPage(self))
        self.setPage(GRAVITY_MODEL, GravityModelPage(self))
        self.setPage(SPECIES_MODEL, SpeciesModelPage(self))
        self.setPage(LAST_PAGE, LastPage(self))
        self.setStartId(WORKSPACE)

        self.setSizeGripEnabled(True)
        self.setMaximumSize(800, 600)
        self.resize(620, 300)

    def isMeshProject(self):
        return self._meshProject

    def nextId(self):
        curId = self.currentId()
        if curId == WORKSPACE:
            return MULTIPHASE_MODEL
        elif curId == MULTIPHASE_MODEL:
            if self.field('multiphaseModel') == MultiphaseModel.OFF.value:
                return LAST_PAGE
            else:
                return GRAVITY_MODEL
        elif curId == GRAVITY_MODEL:
            return LAST_PAGE
        elif curId == LAST_PAGE:
            return LAST
        else:
            raise AssertionError('Unknown Case Wizard Page')

    def accept(self):
        generalXPath = '/general'
        gravityXPath = '/general/operatingConditions/gravity'
        modelsXPath = '/models'

        with self._db:
            self._db.setValue(f'{generalXPath}/solverType', 'pressureBased')

            # Flow type defaults to incompressible; user can change via Models > Flow Type dialog
            self._db.setValue(f'{generalXPath}/flowType', 'incompressible')
            self._db.setValue(f'{modelsXPath}/energyModels', 'off')

            self._db.setValue(f'{modelsXPath}/multiphaseModels/model', self.field('multiphaseModel'))

            if self.field('multiphaseModel') != MultiphaseModel.OFF.value:
                self._db.setValue(f'{gravityXPath}/direction/x', self.field('gravityX'))
                self._db.setValue(f'{gravityXPath}/direction/y', self.field('gravityY'))
                self._db.setValue(f'{gravityXPath}/direction/z', self.field('gravityZ'))

            if self.field('speciesModelsInclude'):
                self._db.setValue(f'{modelsXPath}/speciesModels', 'on')
            else:
                self._db.setValue(f'{modelsXPath}/speciesModels', 'off')

        super().accept()

    def reject(self):
        coredb.destroy()

        super().reject()
