#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import ctypes
import logging
import platform
from datetime import datetime
from pathlib import Path

import qasync

from filelock import Timeout

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QMessageBox

from widgets.async_message_box import AsyncMessageBox
from foamflow_core import vtk_threads
from foamflow_core.openfoam.constants import CASE_DIRECTORY_NAME, Directory, FOAM_FILE_NAME

from foamflow.app import app
from foamflow.core_utils import tasks
from foamflow.coredb import coredb
from foamflow.coredb import temp_project
from foamflow.coredb.app_settings import AppSettings
from foamflow.core_utils.project_path_check import projectPathError
from foamflow.coredb.filedb import FileDB
from foamflow.coredb.project import Project, ProjectOpenType, removeTempProjectFolder
from foamflow.view.main_window.project_recovery import (
    offerRestore, resolveProjectDirectory, showRecoveredNotice)


logger = logging.getLogger(__name__)


class FoamFlowApp(QObject):
    def __init__(self):
        super().__init__()

        self._applicationLock = None
        self._tempScanDone = False

        app.restarted.connect(self._restart)
        app.projectCreated.connect(self._openProject)

    async def start(self, path=None):
        vtk_threads.vtkThreadLock = asyncio.Lock()

        recoverable = await self._scanTempProjects()

        if path is not None:
            # CLI argument — open existing project directly
            await self._projectSelected(path)
            return

        # STB-13: a temp project left by a crash, with unsaved changes in its
        # recovery copy, is offered once before a fresh one is created.
        if recoverable and await self._offerTempProjectRecovery(*recoverable[0]):
            return

        # No project specified — create temp project and open directly
        await self._createTempProject()

    async def _scanTempProjects(self) -> list:
        """STB-13, once per process: find temp projects left in the system
        temp folder, start removing the stale ones in the background and
        return the ones with a recovery copy, newest first."""
        if self._tempScanDone:
            return []
        self._tempScanDone = True
        try:
            scan = await asyncio.to_thread(temp_project.scanTempProjects)
        except Exception:
            logger.warning('Scanning the temp folder for old projects failed', exc_info=True)
            return []
        if scan.stale:
            tasks.spawn(self._removeStaleTempProjects(scan.stale), owner=self,
                        name='remove stale temp projects')
        return scan.recoverable

    async def _removeStaleTempProjects(self, folders):
        try:
            await asyncio.to_thread(temp_project.removeStaleTempProjects, folders)
        except Exception:
            logger.warning('Removing old temp projects failed', exc_info=True)

    async def _offerTempProjectRecovery(self, directory, candidate) -> bool:
        """Ask whether to reopen an unsaved temp project from its recovery
        copy. True when it was opened. A No removes the recovery copy, so the
        folder is swept once it is stale."""
        saved = datetime.fromtimestamp(candidate.mtime).strftime('%Y-%m-%d %H:%M')
        reply = await AsyncMessageBox().question(
            None, self.tr('Recover unsaved project'),
            self.tr('FoamFlow closed before an unsaved project was saved. Its changes up to {0} '
                    'were kept. Open them?').format(saved),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes)
        if reply != QMessageBox.StandardButton.Yes:
            try:
                candidate.path.unlink(missing_ok=True)
            except OSError:
                logger.warning('Could not remove %s', candidate.path, exc_info=True)
            return False

        if self._applicationLock is None:
            try:
                self._applicationLock = AppSettings.acquireLock(5)
            except Timeout:
                await self._reportAlreadyRunning()
                return True
        try:
            await asyncio.to_thread(FileDB.restoreFromCandidate, directory, candidate.path)
            await Project.open(Path(directory).resolve(), ProjectOpenType.EXISTING, temp=True)
        except Exception as e:
            logger.exception('Reopening the unsaved project %s failed', directory)
            await AsyncMessageBox().warning(
                None, self.tr('Recover unsaved project'),
                self.tr('The unsaved project could not be opened.\n\n{0}').format(str(e)))
            return False
        await app.openMainWindowStaged()  # R11.24 S: app.openMainWindow() in its own loop turn (foamflow/app.py)
        return True

    async def _createTempProject(self):
        """Create a temporary unsaved project and open the main window."""
        if self._applicationLock is None:
            try:
                self._applicationLock = AppSettings.acquireLock(5)
            except Timeout:
                # Another FoamFlow holds foam.lock. Returning silently here left a
                # windowless process running forever (quitOnLastWindowClosed is off
                # and main._start loops), so tell the user and exit instead.
                await self._reportAlreadyRunning()
                return

        # 1. Create temp directory (STB-13: the sweep knows these names)
        temp_dir = temp_project.createTempProjectDirectory()

        if app.window is not None:
            # In-place: close the current project (if any) and open the temp one
            # into the live window. reopen() creates the fresh CoreDB after the
            # old one is destroyed.
            openedProject = await Project.reopen(
                temp_dir.resolve(), ProjectOpenType.NEW, prepareCoreDB=coredb.createDB)
            openedProject.markAsTempProject()
            self._cleanupPendingTempDir()
            await app.openMainWindowStaged()  # R11.24 S: app.openMainWindow() in its own loop turn (foamflow/app.py)
            return

        # 2. Initialize CoreDB with safe defaults
        coredb.createDB()

        # 3. Open as new project (saves CoreDB, creates local.cfg)
        openedProject = await Project.open(temp_dir.resolve(), ProjectOpenType.NEW)

        # 4. Mark as temporary — do NOT add to recent projects
        openedProject.markAsTempProject()

        # 5. Open main window directly
        await app.openMainWindowStaged()  # R11.24 S: app.openMainWindow() in its own loop turn (foamflow/app.py)

    async def _reportAlreadyRunning(self):
        await AsyncMessageBox().warning(
            None, self.tr('FoamFlow is already running'),
            self.tr('Another FoamFlow window is already open.\n\n'
                    'Please save your work there, or close it without saving, '
                    'then start FoamFlow again.'))
        app.quit()

    @qasync.asyncSlot()
    async def _restart(self):
        pendingProjectPath = app.pending_project_path
        pendingNewProject = app.pending_new_project
        app.clearPendingProjectAction()

        if pendingNewProject:
            if hasattr(pendingNewProject, 'buildCoreDB'):   # LF: the wizard was accepted first
                return await self._openNewProject(pendingNewProject)
            # Otherwise the wizard builds the CoreDB: close first, in place (Cancel -> temp project).
            if app.window is not None and Project.loaded():
                await Project.closeInPlace()
            # A1-02: parented to the window, so the wizard is modal over it and
            # nothing in the window (Save, Open) runs while no project is open.
            app.plug.createProject(
                app.window,
                on_rejected=self._wizardRejected)
            return

        if pendingProjectPath is not None:
            # _openProject recovers into a temp project in place on failure, so
            # the window is never left stranded — no extra fallback needed here.
            # A1-08: File > Open / Open Recent already offered the restore.
            await self._openProject(
                self._resolveProjectDirectory(Path(pendingProjectPath)),
                ProjectOpenType.EXISTING, restoreOffered=True)
            return

        await self.start()

    def _wizardRejected(self):
        """A cancelled New Project wizard: open a fresh temp project. The
        task is held (owner=self) so it is not dropped half-way."""
        tasks.spawn(self._createTempProject(), owner=self, name='open a temp project')

    @qasync.asyncSlot()
    async def _projectSelected(self, directory):
        path = self._resolveProjectDirectory(Path(directory))
        if path is None:
            # T3-19: a command-line path that is not a project.
            await AsyncMessageBox().warning(None, self.tr('Project Open Error'),
                                            self.tr('{0} is not a FoamFlow project.').format(directory))
            await self._createTempProject()
            return
        if (problem := projectPathError(path)) is not None:  # STB-20
            await AsyncMessageBox().warning(None, self.tr('Project Open Error'), problem)
            await self._createTempProject()
            return
        await self._openProject(path, ProjectOpenType.EXISTING)

    @qasync.asyncSlot()
    async def _openProject(self, path, openType, restoreOffered=False, prepareCoreDB=None):
        # When a window already exists, swap the project in place instead of
        # building a new window (no disappear/reappear flash).
        inPlace = app.window is not None
        openedProject = None

        if (path is not None and openType == ProjectOpenType.EXISTING and not restoreOffered
                and not await offerRestore(app.window, path)):
            # STB-03: the user declined to restore a missing or damaged
            # configuration.h5, so nothing is opened.
            await self._createTempProject()
            return False

        try:
            if path is None:
                raise FileNotFoundError
            if not inPlace:
                openedProject = await Project.open(path.resolve(), openType)
            elif openType == ProjectOpenType.EXISTING:
                # Existing-project switch: close current, then open the target.
                openedProject = await Project.reopen(path.resolve(), openType)
            else:
                # NEW/MESH from the wizard: the CoreDB is already built and the
                # old project was closed in _restart, so just open in place.
                openedProject = await Project.openInPlace(path.resolve(), openType, prepareCoreDB=prepareCoreDB)

            batchCases = openedProject.fileDB().getDataFrame(FileDB.Key.BATCH_CASES.value)
            if (batchCases is not None and not batchCases.empty
                    and platform.system() == 'Windows' and not ctypes.windll.shell32.IsUserAnAdmin()):
                # Symbolic link requires administrator permission on Windows platform
                openedProject = None
                await AsyncMessageBox().warning(
                    None, self.tr('Permission Error'),
                    self.tr('Run FoamFlow as administrator to use batch mode'))
        except FileNotFoundError:
            name = path.name if path is not None else self.tr('The folder')   # T3-19
            await AsyncMessageBox().warning(None, self.tr('Project Open Error'),
                                            self.tr('{0} is not a FoamFlow project.').format(name))
        except Timeout:
            await AsyncMessageBox().warning(None, self.tr('Project Open Error'),
                                            self.tr('{0} is open in another program.').format(path.name))
        except Exception as ex:
            # An existing project failed to open — most commonly because it was
            # saved with an older, incompatible schema that can no longer be
            # migrated. If its mesh is still on disk, offer to recover just the
            # mesh into a fresh temp project rather than dead-ending. Phase 1 has
            # already rolled back the failed open, so global state is clean here.
            # A1-09: a read-only folder or a locked file is not an old version;
            # say what the system said instead of offering the mesh recovery.
            if isinstance(ex, OSError) and ex.errno is not None:
                logger.warning('Opening %s failed', path, exc_info=True)
                await AsyncMessageBox().warning(None, self.tr('Project Open Error'),
                                                self.tr('The project could not be opened.\n\n{0}').format(
                                                    _osErrorText(ex)))
            elif openType == ProjectOpenType.EXISTING and self._hasRecoverableMesh(path):
                if await self._offerMeshRecovery(path):
                    return True
            else:
                await AsyncMessageBox().warning(None, self.tr('Project Open Error'),
                                                self.tr('Fail to open case\n' + str(ex)))

        if openedProject is None:
            if inPlace:
                # The open failed or was rejected, but the window is still live
                # (the singleton was teardown-cleaned, not nulled). Recover into a
                # fresh temp project so the window — and its loading overlay — do
                # not get stranded.
                await self._createTempProject()
                return False
            await Project.close()
            return False

        self._cleanupPendingTempDir()
        await app.openMainWindowStaged()  # R11.24 S: app.openMainWindow() in its own loop turn (foamflow/app.py)
        showRecoveredNotice(app.window, openedProject.recoveredFrom)
        return True

    def _cleanupPendingTempDir(self):
        """Remove the previous temp project's directory, if one was queued for
        deletion. Deferred to here because its lock is only released once the
        in-place project close has run."""
        temp_path = app.pending_cleanup_temp_path
        app.pending_cleanup_temp_path = None
        if temp_path:
            # A1-01: only a provable temp project folder, never the project now open.
            keep = ()
            try:
                if Project.loaded():
                    keep = (Project.instance().path,)
            except Exception:
                logger.debug('No open project to keep', exc_info=True)
            try:
                removeTempProjectFolder(temp_path, keep)
            except Exception:
                logger.exception('Failed to remove temp project directory: %s', temp_path)

    @staticmethod
    def _hasRecoverableMesh(path) -> bool:
        """True if the project directory holds an OpenFOAM mesh we can salvage."""
        if path is None:
            return False

        from foamflow_core.openfoam.polymesh import isPolyMesh

        constant = path / CASE_DIRECTORY_NAME / Directory.CONSTANT_DIRECTORY_NAME
        # Single-region mesh, or a multi-region case (regionProperties + per-region polyMesh).
        if isPolyMesh(constant / Directory.POLY_MESH_DIRECTORY_NAME):
            return True
        if (constant / Directory.REGION_PROPERTIES_FILE_NAME).is_file():
            return True
        return False

    async def _offerMeshRecovery(self, path) -> bool:
        """Ask whether to salvage the mesh, and do it. Returns True if recovered."""
        reply = await AsyncMessageBox().question(
            None,
            self.tr('Project Open Error'),
            self.tr(
                "This project's saved settings could not be opened, because it was "
                "created with an older, incompatible version of FoamFlow.\n\n"
                "Its mesh can still be loaded into a new project. The physics setup "
                "(materials, boundary conditions, models) will be reset to defaults, "
                "and the original project is left untouched.\n\n"
                "Load the mesh only?"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes)

        if reply != QMessageBox.Yes:
            return False

        try:
            await self._recoverMeshIntoTempProject(path)
            return True
        except Exception as ex:
            logger.exception('Mesh recovery failed')
            # Discard any half-created temp project so the app stays usable. Keep
            # the window's Project singleton alive when reloading in place.
            await self._closeProjectSafely()
            await AsyncMessageBox().warning(None, self.tr('Project Open Error'),
                                            self.tr('Could not recover the mesh.\n' + str(ex)))
            return False

    async def _closeProjectSafely(self):
        """Close the current project, keeping the singleton alive when a live
        window depends on it (in-place reload) and nulling it otherwise."""
        if not Project.loaded():
            return
        if app.window is not None:
            await Project.closeInPlace()
        else:
            await Project.close()

    async def _recoverMeshIntoTempProject(self, sourcePath):
        """Create a fresh temp project and populate it from the old mesh on disk.

        Mirrors _createTempProject, then copies the source case's mesh into the
        temp case dir. The main-window load then sees the polyMesh (but a default
        CoreDB with no mesh) and rebuilds the topology via PolyMeshLoader.loadMesh.
        """
        import shutil

        if self._applicationLock is None:
            try:
                self._applicationLock = AppSettings.acquireLock(5)
            except Timeout:
                raise RuntimeError('FoamFlow is already running.')

        temp_dir = temp_project.createTempProjectDirectory()

        inPlace = app.window is not None
        if inPlace:
            openedProject = await Project.reopen(
                temp_dir.resolve(), ProjectOpenType.NEW, prepareCoreDB=coredb.createDB)
        else:
            coredb.createDB()
            openedProject = await Project.open(temp_dir.resolve(), ProjectOpenType.NEW)
        openedProject.markAsTempProject()

        def copyMesh():
            sourceCase = sourcePath / CASE_DIRECTORY_NAME
            targetCase = temp_dir / CASE_DIRECTORY_NAME
            targetCase.mkdir(parents=True, exist_ok=True)
            # Bring the mesh (constant/) and solver dictionaries (system/) across;
            # skip the project's stale time/processor/post-processing data.
            for name in (Directory.CONSTANT_DIRECTORY_NAME, Directory.SYSTEM_DIRECTORY_NAME):
                src = sourceCase / name
                if src.is_dir():
                    shutil.copytree(src, targetCase / name, dirs_exist_ok=True)
            # OpenFOAM marker file the VTK reader opens.
            (targetCase / FOAM_FILE_NAME).touch()

        await asyncio.to_thread(copyMesh)

        if inPlace:
            self._cleanupPendingTempDir()
        await app.openMainWindowStaged()  # R11.24 S: app.openMainWindow() in its own loop turn (foamflow/app.py)

    def _resolveProjectDirectory(self, directory: Path):
        return resolveProjectDirectory(directory)

    async def _openNewProject(self, request):
        """LF: the switch an accepted New Project wizard asked for, reached
        after the window's close flow. Only now does the current project close;
        the wizard's CoreDB is made after that (prepareCoreDB), and a failed
        open falls back to a temp project as any failed in-place open does."""
        if app.window is None:
            # Not expected (New Project is a window action): open it fresh.
            if Project.loaded():
                await Project.close()
            request.buildCoreDB()
            return await self._openProject(request.path, request.openType)
        if Project.loaded():
            await Project.closeInPlace()
        return await self._openProject(request.path, request.openType,
                                       prepareCoreDB=request.buildCoreDB)


def _osErrorText(e: OSError) -> str:
    if e.strerror:
        return f'{e.strerror}: {e.filename}' if e.filename else e.strerror
    return str(e) or type(e).__name__


# Backward-compat alias for legacy callers. Will be removed once all
# imports migrate to FoamFlowApp.
Baram = FoamFlowApp




# HO3 G8 (2026-12-06; module tail, FF-H712): FoamFlow.exe [<project>] [<file>.foammesh]. With a .foammesh
# and no project, FoamFlow asks where to create the project, then imports the file into it.
from foamflow.view.main_window import foammesh_open as _foammeshOpen  # noqa: E402

_foammeshOpen.installStart(FoamFlowApp)


# R11.8 FF-0985 (2026-12-13; module tail, FF-H712): an open or new a command started shows its error boxes
# ("Project Open Error", "Permission Error") in the status bar and in window.project.status, not as a modal
# that holds every API call (view/main_window/window_host.py, commandErrorBox).  A person's open is unchanged.
from foamflow.view.main_window import window_host as _windowHost  # noqa: E402

AsyncMessageBox = _windowHost.commandErrorBox(AsyncMessageBox)


# R11.9 FF-0986 (2026-12-13; module tail, FF-H712): a command's open answers "Load the mesh only?" with its
# load_mesh_only parameter instead of a modal (view/main_window/window_host.py, the FF-0986 block).  The
# question box is skipped and the same recovery runs; a person's open still asks.
_offerMeshRecoveryAsking = FoamFlowApp._offerMeshRecovery


async def _offerMeshRecovery(self, path) -> bool:
    hostObject = _windowHost._commandHost()
    answer = hostObject.meshOnlyAnswer() if hostObject is not None else None
    if answer is None:
        return await _offerMeshRecoveryAsking(self, path)
    recovered = False
    if answer:
        hostObject.answerNextQuestion(QMessageBox.StandardButton.Yes)
        try:
            recovered = await _offerMeshRecoveryAsking(self, path)
        finally:
            hostObject.answerNextQuestion(None)
    hostObject.meshOnlyAnswered(answer, recovered, path)
    return recovered


_offerMeshRecovery.__wrapped__ = _offerMeshRecoveryAsking
FoamFlowApp._offerMeshRecovery = _offerMeshRecovery
