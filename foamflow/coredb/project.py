#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging
import shutil
import uuid
from enum import auto, Enum
from typing import Optional

import yaml
from PySide6.QtCore import QObject, Signal
from pathlib import Path

from foamflow.base.event_bus import EventBus
from foamflow.base.graphic.graphics_db import GraphicsDB
from foamflow_core.openfoam.constants import CASE_DIRECTORY_NAME

from foamflow.solver_status import SolverStatus
from foamflow.coredb import coredb
from foamflow.coredb.coredb_reader import CoreDBReader
from .project_settings import ProjectSettings
from .app_settings import AppSettings
from .filedb import FileDB


logger = logging.getLogger(__name__)

FORMAT_VERSION = 1


class ProjectOpenType(Enum):
    NEW = auto()
    SAVE_AS = auto()
    EXISTING = auto()
    MESH = auto()


class SettingKey(Enum):
    FORMAT_VERSION = 'format_version'
    UUID = 'case_uuid'
    PATH = 'case_full_path'
    NP = 'np'
    PARALLEL_TYPE = 'parallel_type'
    HOSTFILE = 'hostfile'
    BATCH_STATUS = 'batch_status'


class _Project(QObject):
    # parameters: solverStatus, batch name, previousStatus
    solverStatusChanged = Signal(SolverStatus, str, SolverStatus)
    projectOpened = Signal()
    projectClosed = Signal()

    materialChanged = Signal()

    class LocalSettings:
        def __init__(self, path, baseSettings):
            self._settingsFile = path / 'local.cfg'

            self._settings = None

            if baseSettings:
                self._settings = baseSettings._settings
                self._settings.pop(SettingKey.UUID.value)
                self._settings.pop(SettingKey.PATH.value)
            else:
                self._load()

        def get(self, key, default=None):
            return self._settings.get(key.value, default)

        def set(self, key, value):
            if self.get(key) != value:
                self._settings[key.value] = value
                self.save()

        def save(self):
            with open(self._settingsFile, 'w') as file:
                yaml.dump(self._settings, file)

        def _load(self):
            if self._settingsFile.is_file():
                with open(self._settingsFile) as file:
                    self._settings = yaml.load(file, Loader=yaml.FullLoader)
            else:
                parallelEnvironment = AppSettings.getParallenEnvironment()

                self._settings = {
                    SettingKey.FORMAT_VERSION.value : FORMAT_VERSION,
                    SettingKey.NP.value             : parallelEnvironment.np(),
                    SettingKey.PARALLEL_TYPE.value  : parallelEnvironment.type().name,
                    SettingKey.HOSTFILE.value       : parallelEnvironment.hosts()
                }


    def __init__(self):
        super().__init__()

        self._process = (None, None)
        self._runType = None

        self._settings = None
        self._projectSettings: Optional[ProjectSettings] = None
        self._projectLock = None

        self._fileDB: FileDB  # This is set when the project is open, and a project is open as soon as it's constructed.
        self._coreDB = None

        self._timer = None
        self._liveStatus = None

        self._isTempProject: bool = False
        self._originalTempPath: Path = None

    @property
    def uuid(self) -> str:
        return self._settings.get(SettingKey.UUID)

    @uuid.setter
    def uuid(self, uuid_):
        self._settings.set(SettingKey.UUID, uuid_)

    @property
    def path(self):
        return Path(self._settings.get(SettingKey.PATH))

    @property
    def np(self):
        try:
            return max(1, int(self._settings.get(SettingKey.NP, 1)))
        except (TypeError, ValueError):
            return 1

    @property
    def pType(self):
        # Old projects may persist CLUSTER or SLURM.  V1 executes locally only.
        return 'LOCAL_MACHINE'

    @property
    def hostfile(self):
        return ''

    @property
    def name(self):
        return self.path.name

    @property
    def runType(self):
        return self._runType

    @property
    def isModified(self):
        return self._fileDB.isModified or self._coreDB.isModified

    @property
    def isTempProject(self) -> bool:
        """True if this project has never been saved to a user-chosen location."""
        return self._isTempProject

    def markAsTempProject(self):
        """Mark this project as temporary. Do NOT add to recent projects."""
        self._isTempProject = True
        self._originalTempPath = self.path

    def _copyContentsTo(self, src_root: Path, new_path: Path):
        """Copy every project file from src_root into new_path. Blocking; meant
        to run in a worker thread.

        Hardened against two ways the naive copy could hang forever:
        - symlinks=True preserves links/junctions instead of following them
          (a link to an ancestor would otherwise recurse infinitely);
        - the destination is skipped if it lives inside the source, so we never
          copy the growing output directory into itself.
        """
        dst_root = new_path.resolve()

        def _ignore(dirpath, names):
            dp = Path(dirpath).resolve()
            return {n for n in names if (dp / n).resolve() == dst_root}

        for item in src_root.iterdir():
            if item.resolve() == dst_root:
                continue  # never copy the destination into itself
            dest = new_path / item.name
            if item.is_dir():
                shutil.copytree(item, dest, dirs_exist_ok=True,
                                symlinks=True, ignore=_ignore)
            else:
                shutil.copy2(item, dest)

    async def promoteToSaved(self, new_path: Path) -> bool:
        """
        Promote a temp project to a saved project by copying contents to
        new_path, then re-open the project from there so the window edits the
        saved project (not the temp copy, which is deleted).
        Returns True on success, False on failure.
        """
        try:
            # Flush current edits to configuration.h5 so the copy is up to date.
            # onSaving listeners write to CoreDB, so wrap in a transaction.
            with coredb.CoreDB():
                EventBus().onSaving.emit()
                self._fileDB.save()

            new_path.mkdir(parents=True, exist_ok=True)

            # Heavy file copy off the event loop so the UI stays responsive.
            await asyncio.to_thread(self._copyContentsTo, self.path, new_path)

            old_temp_path = self._originalTempPath
            self._isTempProject = False
            self._originalTempPath = None

            # Re-point the live project at the saved location: close and re-open
            # so FileDB, the case root and CoreDB all reference new_path. Without
            # this the window keeps editing the temp copy that we delete below.
            await self._close()
            await self._open(new_path, ProjectOpenType.SAVE_AS)
            self.projectOpened.emit()
            await EventBus().onProjectOpen.emit()

            AppSettings.updateRecents(self, new=True)

            # Clean up the old temp directory now that we run from new_path.
            try:
                await asyncio.to_thread(shutil.rmtree, old_temp_path, ignore_errors=True)
            except Exception as e:
                logger.warning(f'Failed to clean up temp directory {old_temp_path}: {e}')

            return True

        except Exception as e:
            logger.exception(f'Failed to save project: {e}')
            return False

    def fileDB(self):
        return self._fileDB

    def getLocalSetting(self, key):
        return self._settings.get(key)

    def setLocalSetting(self, key, value):
        self._settings.set(key, value)

    def solverProcess(self):
        return self._projectSettings.getProcess(self.path / CASE_DIRECTORY_NAME)

    def setSolverProcess(self, process):
        self._projectSettings.setProcess(process)

    def save(self):
        # onSaving listeners (e.g. the dynamic-mesh service) write to CoreDB, so
        # the save must run inside a transaction.
        with coredb.CoreDB():
            EventBus().onSaving.emit()
            self._fileDB.save()

    async def saveAs(self, directory):
        with coredb.CoreDB():
            EventBus().onSaving.emit()
            self._fileDB.saveAs(directory)
        await self._close()
        await self._open(directory, ProjectOpenType.SAVE_AS)
        self.projectOpened.emit()
        await EventBus().onProjectOpen.emit()

    def opened(self):
        self.projectOpened.emit()
        EventBus().onProjectOpen.emitLater()

    def setParallelEnvironment(self, environment):
        from foamflow_core.mpi import ParallelEnvironment, ParallelType
        local = ParallelEnvironment(environment.np(), ParallelType.LOCAL_MACHINE, '')
        self._settings.set(SettingKey.NP, local.np())
        self._settings.set(SettingKey.PARALLEL_TYPE, local.type().name)
        self._settings.set(SettingKey.HOSTFILE, '')
        AppSettings.setParallelEnvironment(local)

    def updateSolverStatus(self, name, status):
        if name:
            self.setBatchStatus(name, status)
            self.solverStatusChanged.emit(status, name, None)

            return

        self.solverStatusChanged.emit(status, None, self._liveStatus)
        self._liveStatus = status

    def loadBatchStatuses(self) -> list[str]:
        status = self._settings.get(SettingKey.BATCH_STATUS)
        if status is None:
            status = {}
            self._settings.set(SettingKey.BATCH_STATUS, status)

        return status

    def updateBatchStatuses(self, statuses: dict):
        self._settings.set(SettingKey.BATCH_STATUS, statuses)

    def getBatchStatus(self, name) -> SolverStatus:
        statuses = self._settings.get(SettingKey.BATCH_STATUS)
        if statuses is None:
            return SolverStatus.NONE

        return SolverStatus[statuses[name]] if name in statuses else SolverStatus.NONE

    def setBatchStatus(self, name, status: SolverStatus):
        batches = self.loadBatchStatuses()
        batches[name] = status.name

        self._settings.save()

    def removeBatchStatus(self, name):
        batches = self.loadBatchStatuses()
        if name in batches:
            del batches[name]

        self._settings.save()

    def clearBatchStatuses(self):
        self.updateBatchStatuses({})

    async def _open(self, path: Path, route=ProjectOpenType.EXISTING):
        self._settings = self.LocalSettings(path, self._settings)
        if route != ProjectOpenType.SAVE_AS:
            self._projectSettings = ProjectSettings()

        self._settings.set(SettingKey.PATH, str(path))

        if route != ProjectOpenType.EXISTING or self.uuid:
            projectPath = None
            if self.uuid and self._projectSettings.load(self.uuid):
                projectPath = Path(self._projectSettings.path)

            if not projectPath or (projectPath != self.path and projectPath.is_dir()):
                # If projectPath is None, the project is just created or copied from somewhere.
                # If projectPath exists but is different from project's directory,
                # the project was copied from projectPath.
                # In both cases above, the project is treated as new.
                # So, save as new project settings with new uuid.
                self.uuid = str(uuid.uuid4())
                self._projectSettings.saveAs(self)
            elif not projectPath.is_dir():
                # projectPath means origin path of the project.
                # And if projectPath is not None and does not exist in file system,
                # then the project has been moved(renamed)
                # So, update project settings with correct projectPath.
                self._projectSettings.saveAs(self)
        else:
            raise FileNotFoundError

        self._projectLock = self._projectSettings.acquireLock(0.01)

        self._fileDB = FileDB(self.path)
        if route == ProjectOpenType.NEW or route == ProjectOpenType.MESH:
            # CoreDB should have been created by the wizard,
            # Save that configurations as new project.
            self._fileDB.saveCoreDB()
            self._coreDB = coredb.CoreDB()

            if route == ProjectOpenType.MESH:
                self._settings.set(SettingKey.NP, 1)
        else:
            self._coreDB = self._fileDB.loadCoreDB()

        CoreDBReader().reloadCoreDB()

        # Only register in recents once the project has loaded successfully, so a
        # file that fails to open (e.g. an incompatible old schema) is not pinned
        # into the recent-projects list. Skip temp projects entirely.
        if not self._isTempProject:
            AppSettings.updateRecents(self, route != ProjectOpenType.EXISTING)

    async def _safeTeardown(self):
        """Best-effort cleanup for a project that failed to open partway through.

        A failed open must not leave global state behind (a held project lock, a
        half-loaded CoreDB) or the next open attempt is wedged. Never raises.
        """
        if coredb.loaded():
            try:
                coredb.destroy()
            except Exception:
                logger.exception('Failed to destroy CoreDB during open rollback')

        if self._projectLock:
            try:
                self._projectLock.release()
            except Exception:
                logger.exception('Failed to release project lock during open rollback')
            finally:
                self._projectLock = None

    async def _close(self):
        try:
            coredb.destroy()

            await GraphicsDB().close()

            self.projectClosed.emit()
            await EventBus().onProjectClose.emit()
        finally:
            if self._projectLock:
                try:
                    self._projectLock.release()
                finally:
                    self._projectLock = None


class Project:
    _instance: Optional[_Project] = None

    @classmethod
    async def open(cls, directory, openType):
        assert(cls._instance is None)
        instance = _Project()
        cls._instance = instance
        try:
            await instance._open(directory, openType)
        except Exception:
            # Roll back any partial state so the failure is fully recoverable:
            # release the lock, free the half-loaded CoreDB, and clear the
            # singleton so a subsequent open() does not hit the assert above.
            try:
                await instance._safeTeardown()
            finally:
                cls._instance = None
            raise
        return cls._instance

    @classmethod
    async def close(cls):
        if cls._instance:
            await cls._instance._close()

        cls._instance = None

    @classmethod
    async def closeInPlace(cls):
        """Close the current project but keep the singleton instance alive.

        Unlike close(), this does NOT null the singleton, so a MainWindow that
        holds Project.instance() (and its signal/slot connections) survives the
        close. Used when switching projects without tearing down the window.
        Mirrors the close half of saveAs()/promoteToSaved().
        """
        assert cls._instance is not None
        instance = cls._instance

        # Only run the heavy close when a project is actually open. After a
        # failed open (safeTeardown) or a cancelled case wizard (which destroys
        # its own CoreDB) the instance is already closed; closing again would
        # emit projectClosed/onProjectClose a second time.
        if instance._projectLock is not None or coredb.loaded():
            await instance._close()

        # Behave like a fresh _Project afterwards: drop the previous project's
        # in-memory settings so a later _open() loads the target's own
        # local.cfg, and clear the temp-project markers (the caller re-marks
        # temp/new projects after opening).
        instance._settings = None
        instance._projectSettings = None
        instance._liveStatus = None
        instance._isTempProject = False
        instance._originalTempPath = None

    @classmethod
    async def openInPlace(cls, directory, openType, *, prepareCoreDB=None):
        """Open a project into the existing (already-closed) singleton instance.

        ``prepareCoreDB`` is called after any old CoreDB has been destroyed and
        before _open() — used by NEW/temp/recovery flows to create the fresh
        in-memory CoreDB (e.g. ``coredb.createDB``). For NEW/MESH projects whose
        CoreDB was already built externally (the case wizard), pass None.

        On failure the singleton is left teardown-cleaned (no held lock, no
        half-loaded CoreDB) but NOT nulled, so the caller can fall back by
        opening a fresh temp project into the same instance.
        """
        assert cls._instance is not None
        instance = cls._instance
        try:
            if prepareCoreDB is not None:
                prepareCoreDB()
            await instance._open(directory, openType)
        except Exception:
            await instance._safeTeardown()
            raise
        return instance

    @classmethod
    async def reopen(cls, directory, openType, *, prepareCoreDB=None):
        """Re-point the live project at ``directory`` in place: close the
        current project then open the new one on the same singleton instance."""
        await cls.closeInPlace()
        return await cls.openInPlace(directory, openType, prepareCoreDB=prepareCoreDB)

    @classmethod
    def loaded(cls) -> bool:
        return cls._instance is not None

    @classmethod
    def instance(cls) -> _Project:
        assert(cls._instance is not None)
        return cls._instance

    @classmethod
    def fileDB(cls):
        return cls.instance().fileDB()
