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
        # LF: over an open project the choices wait; the CoreDB is made at the switch.
        self._meshProject = path is not None
        self._db = _WizardChoices() if coredb.loaded() else coredb.createDB()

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
        """The choices go through case_wizard.choices.apply (foamflow/commands/case_wizard):
        into the store just made or, over an open project, kept for buildCoreDB."""
        from foamflow.commands import session
        from foamflow.commands.case_wizard import rules

        choices = self.choices()
        if isinstance(self._db, _WizardChoices):   # LF: the open project's CoreDB stays untouched
            # Flow type defaults to incompressible; user can change via Models > Flow Type dialog
            self._db.keep(choices, rules.values(choices))
        else:
            from foamflow.commands import CommandError
            try:
                session().call('case_wizard.choices.apply', {'choices': choices, 'confirm': True})
            except CommandError as e:  # FF-0869: the wizard stays open and says why, nothing was written
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.warning(self, self.tr('Case Wizard'), str(getattr(e, 'cause', None) or e))
                return
        super().accept()

    def choices(self) -> dict:
        """The pages' values as the plain dict of case_wizard.choices.*."""
        return {'multiphase_model': self.field('multiphaseModel'),
                'gravity': [self.field('gravityX'), self.field('gravityY'), self.field('gravityZ')],
                'species': bool(self.field('speciesModelsInclude'))}

    def reject(self):
        if not isinstance(self._db, _WizardChoices):   # LF: never the open project's CoreDB
            coredb.destroy()
        super().reject()

    def buildCoreDB(self):
        """LF: the new project's CoreDB, made from the accepted choices. Called
        as Project.openInPlace's prepareCoreDB, after the current project has
        closed, so the open project is untouched until the switch begins."""
        if not isinstance(self._db, _WizardChoices):
            return self._db
        db = coredb.createDB()
        from foamflow.commands import session
        session().call('case_wizard.choices.apply', {'choices': self._db.choices, 'confirm': True})
        return db

    def newProjectRequest(self):
        """LF: what the switch needs once this wizard is accepted."""
        from foamflow.coredb.project import ProjectOpenType
        return NewProjectRequest(
            Path(self.field('projectPath')),
            ProjectOpenType.MESH if self.isMeshProject() else ProjectOpenType.NEW,
            self.buildCoreDB)


class _WizardChoices:
    """LF: stands in for the CoreDB while the wizard runs over an open
    project. accept() keeps its choices here (and the values they write);
    buildCoreDB applies them to the new store."""
    def __init__(self):
        self.choices = {}
        self.values = []

    def keep(self, choices: dict, values: list):
        self.choices = dict(choices)
        self.values = [tuple(v) for v in values]


class NewProjectRequest:
    """LF: an accepted New Project wizard waiting for the current project to
    close. createFolder records whether it made the project folder, so a
    switch that does not happen can remove it again while it is still empty."""
    def __init__(self, path: Path, openType, buildCoreDB):
        self.path = path
        self.openType = openType
        self.buildCoreDB = buildCoreDB
        self.folderCreated = False

    def createFolder(self):
        if not self.path.exists():
            self.path.mkdir()
            self.folderCreated = True

    def forgetFolder(self):
        """Remove the folder createFolder made, only while it is still empty."""
        if self.folderCreated:
            self.folderCreated = False
            try:
                self.path.rmdir()      # refuses, and keeps it, when anything is inside
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# R3 / FF-0342 (owner decision 2026-11-19): with the multiphase model off the wizard goes
# Multiphase -> Species Model -> last page (case_wizard.choices.plan names the same pages,
# commands/case_wizard/rules.pages). Include only records the choice (rules.values:
# /models/speciesRequested; speciesModels stays off); the page's radio reaches the store through
# case_wizard.choices.apply, as the other pages do. The former bodies stay as nextIdLocal /
# choicesLocal. EOF override; no line above moves.
# --------------------------------------------------------------------------- #
def _CaseWizard_nextId_rmw(self):
    curId = self.currentId()
    if curId == MULTIPHASE_MODEL and self.field('multiphaseModel') == MultiphaseModel.OFF.value:
        return SPECIES_MODEL
    if curId == SPECIES_MODEL:
        return LAST_PAGE
    return CaseWizard.nextIdLocal(self)


def _CaseWizard_choices_rmw(self) -> dict:
    """The pages' values; species only from a page on the path (the multiphase model off)."""
    out = CaseWizard.choicesLocal(self)
    if out['multiphase_model'] != MultiphaseModel.OFF.value:
        out['species'] = False
    return out


def _installRMW_R3(cls) -> None:
    cls.nextIdLocal = cls.nextId
    cls.nextId = _CaseWizard_nextId_rmw
    cls.choicesLocal = cls.choices
    cls.choices = _CaseWizard_choices_rmw


_installRMW_R3(CaseWizard)
