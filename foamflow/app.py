#!/usr/bin/env python
# -*- coding: utf-8 -*-

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal, QTranslator, QCoreApplication, QLocale
from PySide6.QtWidgets import QApplication

from resources import resource
from foamflow.coredb.app_settings import AppSettings
from foamflow.coredb.project import ProjectOpenType
from foamflow.coredb import relation


class App(QObject):
    projectCreated = Signal(Path, ProjectOpenType)
    restarted = Signal()

    def __init__(self):
        super().__init__()

        self._window = None
        self._meshModel = None
        self._cellZoneActors = None
        self._internalMeshActors = None
        self._translator = None

        self._plug = None

        self._qApplication: Optional[QApplication] = None
        self.pending_project_path: Optional[Path] = None
        self.pending_new_project = False
        # Temp project directory to delete once the next project has been
        # opened in place (its lock is only released after the old project
        # closes, so the removal is deferred until the swap completes).
        self.pending_cleanup_temp_path: Optional[Path] = None

    def setupApplication(self, properties):
        AppSettings.setup(properties.name)
        relation.registerObservers()

    @property
    def window(self):
        return self._window

    @property
    def renderingView(self):
        if self._window is None:
            return None

        return self._window.renderingView()

    @property
    def plug(self):
        return self._plug

    def setPlug(self, plug):
        self._plug = plug

    @property
    def qApplication(self):
        return self._qApplication

    @qApplication.setter
    def qApplication(self, application):
        self._qApplication = application

    def meshModel(self):
        return self._meshModel

    def cellZoneActor(self, czid):
        return self._cellZoneActors[czid].face

    def internalMeshActor(self, rname):
        return self._internalMeshActors[rname]

    def openMainWindow(self):
        if self._window is not None:
            # A window already exists — reload the freshly-(re)opened project
            # into it in place instead of building a new one (avoids the
            # disappear/reappear flash on project switches).
            self._window.load()
            return

        self._window = self._plug.createMainWindow()
        self._window.load()
        self._window.show()

    def updateMeshModel(self, meshModel, cellZoneActors, internalMeshActors):
        if self._meshModel:
            close = getattr(self._meshModel, 'close', None)
            if callable(close):
                close()
            else:
                self._meshModel.deactivate()

        self._meshModel = meshModel
        self._cellZoneActors = cellZoneActors
        self._internalMeshActors = internalMeshActors
        view = self.renderingView
        if view is not None and hasattr(view, 'setSetupMeshManaged'):
            view.setSetupMeshManaged(True)
        self.showMesh()

    def updateMesh(self):
        self._window.meshUpdated()

    def showMesh(self):
        if self._meshModel:
            self._meshModel.activate()

    def hideMesh(self):
        if self._meshModel:
            self._meshModel.deactivate()

    def quit(self):
        self._window = None
        QApplication.quit()
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.stop()
        except RuntimeError:
            # No asyncio loop is installed during some test/recovery exits.
            return

    def restart(self):
        self.restarted.emit()

    def clearPendingProjectAction(self):
        self.pending_project_path = None
        self.pending_new_project = False

    def setLanguage(self, language):
        QCoreApplication.removeTranslator(self._translator)
        self._translator = QTranslator()
        self._translator.load(QLocale(QLocale.languageToCode(QLocale(language).language())),
                              'foamflow', '_', str(resource.file('locale')))
        QCoreApplication.installTranslator(self._translator)


app = App()
