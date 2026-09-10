#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import ctypes
import logging
import platform
from pathlib import Path

import qasync

from filelock import Timeout

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QMessageBox

from widgets.async_message_box import AsyncMessageBox
from foamflow_core import vtk_threads
from foamflow_core.openfoam.constants import CASE_DIRECTORY_NAME, Directory, FOAM_FILE_NAME

from foamflow.app import app
from foamflow.coredb import coredb
from foamflow.coredb.app_settings import AppSettings
from foamflow.coredb.filedb import FileDB
from foamflow.coredb.project import Project, ProjectOpenType


logger = logging.getLogger(__name__)


class FoamFlowApp(QObject):
    def __init__(self):
        super().__init__()

        self._applicationLock = None

        app.restarted.connect(self._restart)
        app.projectCreated.connect(self._openProject)

    async def start(self, path=None):
        vtk_threads.vtkThreadLock = asyncio.Lock()

        if path is not None:
            # CLI argument — open existing project directly
            await self._projectSelected(path)
            return

        # No project specified — create temp project and open directly
        await self._createTempProject()

    async def _createTempProject(self):
        """Create a temporary unsaved project and open the main window."""
        import tempfile

        if self._applicationLock is None:
            try:
                self._applicationLock = AppSettings.acquireLock(5)
            except Timeout:
                return

        # 1. Create temp directory
        temp_dir = Path(tempfile.mkdtemp(
            prefix='foamflow_', suffix='.foamflow'
        ))

        if app.window is not None:
            # In-place: close the current project (if any) and open the temp one
            # into the live window. reopen() creates the fresh CoreDB after the
            # old one is destroyed.
            openedProject = await Project.reopen(
                temp_dir.resolve(), ProjectOpenType.NEW, prepareCoreDB=coredb.createDB)
            openedProject.markAsTempProject()
            self._cleanupPendingTempDir()
            app.openMainWindow()
            return

        # 2. Initialize CoreDB with safe defaults
        coredb.createDB()

        # 3. Open as new project (saves CoreDB, creates local.cfg)
        openedProject = await Project.open(temp_dir.resolve(), ProjectOpenType.NEW)

        # 4. Mark as temporary — do NOT add to recent projects
        openedProject.markAsTempProject()

        # 5. Open main window directly
        app.openMainWindow()

    @qasync.asyncSlot()
    async def _restart(self):
        pendingProjectPath = app.pending_project_path
        pendingNewProject = app.pending_new_project
        app.clearPendingProjectAction()

        if pendingNewProject:
            # The case wizard builds the new CoreDB, so the current project must
            # be closed first. Do it in place so the live window survives; a
            # wizard cancel falls back to a fresh temp project.
            if app.window is not None and Project.loaded():
                await Project.closeInPlace()
            app.plug.createProject(
                None,
                on_rejected=lambda: asyncio.create_task(self._createTempProject()))
            return

        if pendingProjectPath is not None:
            # _openProject recovers into a temp project in place on failure, so
            # the window is never left stranded — no extra fallback needed here.
            await self._openProject(
                self._resolveProjectDirectory(Path(pendingProjectPath)),
                ProjectOpenType.EXISTING)
            return

        await self.start()

    @qasync.asyncSlot()
    async def _projectSelected(self, directory):
        path = self._resolveProjectDirectory(Path(directory))
        await self._openProject(path, ProjectOpenType.EXISTING)

    @qasync.asyncSlot()
    async def _openProject(self, path, openType):
        # When a window already exists, swap the project in place instead of
        # building a new window (no disappear/reappear flash).
        inPlace = app.window is not None
        openedProject = None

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
                openedProject = await Project.openInPlace(path.resolve(), openType)

            batchCases = openedProject.fileDB().getDataFrame(FileDB.Key.BATCH_CASES.value)
            if (batchCases is not None and not batchCases.empty
                    and platform.system() == 'Windows' and not ctypes.windll.shell32.IsUserAnAdmin()):
                # Symbolic link requires administrator permission on Windows platform
                openedProject = None
                await AsyncMessageBox().warning(
                    None, self.tr('Permission Error'),
                    self.tr('Run FoamFlow as administrator to use batch mode'))
        except FileNotFoundError:
            await AsyncMessageBox().warning(None, self.tr('Project Open Error'),
                                            self.tr(f'{path.name} is not a FoamFlow project.'))
        except Timeout:
            await AsyncMessageBox().warning(None, self.tr('Project Open Error'),
                                            self.tr(f'{path.name} is open in another program.'))
        except Exception as ex:
            # An existing project failed to open — most commonly because it was
            # saved with an older, incompatible schema that can no longer be
            # migrated. If its mesh is still on disk, offer to recover just the
            # mesh into a fresh temp project rather than dead-ending. Phase 1 has
            # already rolled back the failed open, so global state is clean here.
            if openType == ProjectOpenType.EXISTING and self._hasRecoverableMesh(path):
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
        app.openMainWindow()
        return True

    def _cleanupPendingTempDir(self):
        """Remove the previous temp project's directory, if one was queued for
        deletion. Deferred to here because its lock is only released once the
        in-place project close has run."""
        temp_path = app.pending_cleanup_temp_path
        app.pending_cleanup_temp_path = None
        if temp_path:
            import shutil
            try:
                shutil.rmtree(temp_path, ignore_errors=True)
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
        import tempfile

        if self._applicationLock is None:
            try:
                self._applicationLock = AppSettings.acquireLock(5)
            except Timeout:
                raise RuntimeError('FoamFlow is already running.')

        temp_dir = Path(tempfile.mkdtemp(prefix='foamflow_', suffix='.foamflow'))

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
        app.openMainWindow()

    def _resolveProjectDirectory(self, directory: Path):
        for candidate in [directory, *directory.parents]:
            if FileDB.exists(candidate) and (candidate / 'local.cfg').is_file():
                return candidate
        return None


# Backward-compat alias for legacy callers. Will be removed once all
# imports migrate to FoamFlowApp.
Baram = FoamFlowApp


