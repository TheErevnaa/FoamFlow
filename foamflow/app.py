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
from foamflow.core_utils import tasks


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

    def cellZoneActorsLoaded(self) -> bool:
        """True once a mesh load has published the per-cell-zone actors.

        `cellZoneActor(czid)` subscripts that map, so it raises TypeError while the map
        is still None: a project whose display-mesh load was cancelled or failed keeps
        its cell zones in CoreDB, and the pages that list them, with no actors. A caller
        that highlights a cell zone asks this first and tells the user ('No mesh loaded').
        """
        return self._cellZoneActors is not None

    def updateMesh(self):
        self._window.meshUpdated()

    def showMesh(self):
        if self._meshModel:
            self._meshModel.activate()

    def hideMesh(self):
        if self._meshModel:
            self._meshModel.deactivate()

    def meshModelLoaded(self) -> bool:
        """True once a mesh load has published the display-mesh model.

        `meshModel()` is None until then, and stays None when a saved project's
        display-mesh load is cancelled or fails: CoreDB keeps its regions and
        boundaries, so the pages that list them stay enabled. A caller that shows,
        hides, selects or measures a boundary through the model asks this first and
        tells the user ('No mesh loaded') instead of raising AttributeError.
        """
        return self._meshModel is not None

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

    def internalMeshActorsLoaded(self) -> bool:
        """True once a mesh load has published the per-region internal-mesh actors.

        `internalMeshActor(rname)` subscripts that map, so it raises TypeError while the
        map is still None: a project whose mesh load was cancelled or failed keeps its
        regions and monitors open with no actors. A caller that locates a point in a
        region asks this first and tells the user ('No mesh loaded') instead.
        """
        return self._internalMeshActors is not None


app = App()


# ---------------------------------------------------------------------------
# W4 REP (S-OVR): quit after the environment warm-up's probes have ended.
#
# Stopping the qasync loop while a warm-up probe or keepalive ping subprocess
# was in flight left its operations pending in the IOCP proactor and the
# loop's close never returned: the window closed and python.exe stayed.
# ``quit`` now lets EnvironmentWarmup.shutdown end them first (bounded), then
# quits as before.  With nothing in flight it is the previous quit exactly.
_quitNow = App.quit


def _quitAfterProbes(self):
    import asyncio
    try:
        from foamflow.services.environment_warmup import EnvironmentWarmup
        warmup = EnvironmentWarmup.instance()
        loop = asyncio.get_event_loop()
        if not (loop.is_running() and warmup.hasInFlight()):
            return _quitNow(self)
    except Exception:
        return _quitNow(self)

    async def _settleThenQuit():
        try:
            await warmup.shutdown()
        finally:
            _quitNow(self)

    tasks.spawn(_settleThenQuit(), name='app quit: settle warm-up')
    return None


_quitAfterProbes.__doc__ = _quitNow.__doc__
App.quit = _quitAfterProbes


# --------------------------------------------------------------------------- #
# FF-0742: Python's cyclic GC runs only on the GUI thread. A collection started
# in a worker thread freed Qt widgets there and deadlocked against the GUI
# thread (GIL vs Qt's mutex). Every start-up path calls setupApplication right
# after its QApplication exists (foamflow/main.py, the campaign bootstrap), so
# the collector is installed here. Rebound at the end of the module so the line
# numbers the register cites above stay.
# --------------------------------------------------------------------------- #
_setupApplicationWithoutGc = App.setupApplication


def _setupApplicationGuiThreadGc(self, properties):
    _setupApplicationWithoutGc(self, properties)
    from foamflow.base.gui_thread_gc import installGuiThreadGc
    if QApplication.instance() is not None:
        installGuiThreadGc(QApplication.instance())


_setupApplicationGuiThreadGc.__doc__ = _setupApplicationWithoutGc.__doc__
App.setupApplication = _setupApplicationGuiThreadGc


# --------------------------------------------------------------------------- #
# R11.24 S (start-up "FoamFlow (Not Responding)"): the first main window is built
# in its own event-loop turn. The start coroutine created the CoreDB, opened the
# temp project and built, loaded and showed the window in one asyncio step: the
# GUI thread pumped no window message for 6-9 s (measured with a heartbeat timer
# and IsHungAppWindow), and Windows marked the splash and the new window as not
# responding. The callers await this instead of openMainWindow(); a short real
# wait (a timer message, not a zero timer) lets the queued messages and paints run
# between the project open and the window build. With a window already there it
# is openMainWindow() unchanged (the in-place reload). Appended (FF-H712).
# --------------------------------------------------------------------------- #
OPEN_WINDOW_PUMP_S = 0.03


async def _openMainWindowStaged(self):
    if self._window is None:
        import asyncio
        await asyncio.sleep(OPEN_WINDOW_PUMP_S)
    self.openMainWindow()


App.openMainWindowStaged = _openMainWindowStaged
