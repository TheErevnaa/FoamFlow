#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging
import os
import shutil
import stat
import uuid
from enum import auto, Enum
from typing import Optional

from foamflow.core_utils.atomic_io import dump_yaml_settings, load_yaml_settings
from PySide6.QtCore import QObject, Signal
from pathlib import Path

from foamflow.base.event_bus import EventBus
from foamflow.core_utils import tasks
from foamflow.base.graphic.graphics_db import GraphicsDB
from foamflow_core.openfoam.constants import CASE_DIRECTORY_NAME

from foamflow.solver_status import SolverStatus
from foamflow.coredb import coredb
from foamflow.coredb.coredb_reader import CoreDBReader
from .project_settings import ProjectSettings
from .app_settings import AppSettings
from .filedb import FileDB, ProjectSaveError
from . import temp_project


logger = logging.getLogger(__name__)

FORMAT_VERSION = 1

# configuration.h5, its working copy and its .bak/.tmp/.recovery siblings.
_CONFIGURATION_PREFIX = 'configuration'


class NoProjectOpenError(ProjectSaveError):
    """A1-02: save asked for while no project is open (between an in-place
    close and the next open, for example while the New Project wizard runs)."""

    def __init__(self):
        super().__init__('No project is open.')


def _isInsideOrEqual(path: Path, folder: Path) -> bool:
    try:
        path, folder = Path(path).resolve(), Path(folder).resolve()
    except OSError:
        return False
    return path == folder or folder in path.parents


def saveAsTargetError(source, target) -> Optional[str]:
    """T3-01: why *target* cannot receive a copy of the project in *source*,
    or None. A copy inside (or onto) its own source is refused: closing or
    discarding the source would remove the copy with it."""
    if source is None or target is None:
        return None
    if _isInsideOrEqual(target, source):
        return (f'{Path(target)} is inside the project being saved ({Path(source)}). '
                f'Choose a folder outside it.')
    return None


def _hasNestedProject(folder: Path) -> bool:
    """True when a folder below *folder* holds a project (local.cfg). Links
    and junctions are not followed."""
    stack = [folder]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                children = list(entries)
        except OSError:
            continue
        for entry in children:
            try:
                st = os.lstat(entry.path)
            except OSError:
                continue
            if temp_project._isLink(st) or not stat.S_ISDIR(st.st_mode):
                continue
            if os.path.isfile(os.path.join(entry.path, 'local.cfg')):
                return True
            stack.append(Path(entry.path))
    return False


def tempFolderRemovalError(path, keep=()) -> Optional[str]:
    """A1-01 / T3-01: why *path* must not be deleted as a discarded temp
    project, or None when it provably is one: a real folder (not a link)
    directly in the temp root, with the temp project name, that neither is
    nor contains any folder in *keep* and holds no other project."""
    if path is None:
        return 'no folder given'
    path = Path(path)
    try:
        st = os.lstat(path)
    except OSError:
        return 'it does not exist'
    if temp_project._isLink(st) or not stat.S_ISDIR(st.st_mode):
        return 'it is not a real folder'
    try:
        resolved = path.resolve()
        root = temp_project.tempRoot().resolve()
    except OSError as e:
        return f'it cannot be resolved ({e})'
    if resolved.parent != root or not temp_project._hasAppName(resolved.name):
        return 'it is not a temp project folder'
    for kept in keep:
        if kept is not None and (_isInsideOrEqual(kept, resolved) or _isInsideOrEqual(resolved, kept)):
            return f'it holds or is {kept}'
    if _hasNestedProject(resolved):
        return 'it holds another project'
    return None


def removeTempProjectFolder(path, keep=()) -> bool:
    """Delete a discarded temp project folder after tempFolderRemovalError
    has cleared it. Links inside are removed, never followed. Blocking.
    Returns True when the folder is gone."""
    if (reason := tempFolderRemovalError(path, keep)) is not None:
        logger.warning('Not removing %s: %s', path, reason)
        return False
    path = Path(path)
    if temp_project.removeDiscarded(path):      # RG-24: local.cfg goes last, so a left folder is found again
        return True
    logger.info('A file in the temp project folder %s is still in use; it is removed later', path)
    temp_project.removeLater(path, lambda: tempFolderRemovalError(path, keep) is None)
    return False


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
    # decomposeParDict method and geometric coefficients (GG-170 family)
    DECOMPOSE_METHOD = 'decompose_method'
    DECOMPOSE_N = 'decompose_n'
    DECOMPOSE_ORDER = 'decompose_order'
    # GAP-V01-85, GAP-V01-91..94: random seed and decomposition constraints
    DECOMPOSE_EXTRA = 'decompose_extra'


class _Project(QObject):
    # parameters: solverStatus, batch name, previousStatus
    solverStatusChanged = Signal(SolverStatus, str, SolverStatus)
    projectOpened = Signal()
    projectClosed = Signal()

    # WB3: saveInBackground reads the settings this long after it is called.
    BACKGROUND_SAVE_DELAY = 0.01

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
            # STB-12: atomic write (temp file + fsync + os.replace).
            dump_yaml_settings(self._settingsFile, self._settings)

        def _load(self):
            settings = load_yaml_settings(self._settingsFile) if self._settingsFile.is_file() else None
            if settings is not None:  # STB-12: safe_load; unreadable -> .corrupt kept, defaults
                self._settings = settings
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
        self._tempLock = None       # STB-13: held while this temp folder is in use
        self._savingCount = 0       # STB-04: autosave waits while a save runs
        self._backgroundSaves = set()   # WB3: saveInBackground tasks not yet done
        self.lastSaveError: Optional[str] = None   # why the last promoteToSaved failed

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
        if getattr(self, '_fileDB', None) is None or self._coreDB is None:
            return False    # A1-02: no project is open
        return self._fileDB.isModified or self._coreDB.isModified

    @property
    def isTempProject(self) -> bool:
        """True if this project has never been saved to a user-chosen location."""
        return self._isTempProject

    @property
    def isSaving(self) -> bool:
        return self._savingCount > 0

    def markAsTempProject(self):
        """Mark this project as temporary. Do NOT add to recent projects."""
        self._isTempProject = True
        self._originalTempPath = self.path
        # STB-13: mark the folder as in use so the start-up sweep of another
        # FoamFlow never removes it.
        if self._tempLock is None:
            try:
                self._tempLock = temp_project.claim(self.path)
            except Exception:
                logger.warning('Could not lock the temp project folder %s', self.path, exc_info=True)

    def _releaseTempLock(self):
        lock, self._tempLock = self._tempLock, None
        if lock is not None:
            try:
                lock.release()
            except Exception:
                logger.warning('Could not release the temp project lock', exc_info=True)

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
            if item.name in temp_project.TEMP_ONLY_NAMES:
                continue  # STB-13: the temp marker and its (held) lock stay behind
            if item.name.startswith(_CONFIGURATION_PREFIX):
                continue  # T3-08: the caller writes the current settings there itself
            dest = new_path / item.name
            if item.is_dir():
                shutil.copytree(item, dest, dirs_exist_ok=True,
                                symlinks=True, ignore=_ignore)
            else:
                shutil.copy2(item, dest)

    async def promoteToSaved(self, new_path: Path, *, reload=True) -> bool:
        """
        Promote a temp project to a saved project by copying contents to
        new_path, then re-open the project from there so the window edits the
        saved project (not the temp copy, which is deleted).
        Returns True on success, False on failure.

        T3-08: the current settings are written to new_path only; the project
        being copied is left as it is on disk. A1-06: *reload* False (the
        caller is closing the project) opens new_path without announcing it,
        so no second project load starts under the close.
        """
        self.lastSaveError = None
        if (problem := saveAsTargetError(self.path, new_path)) is not None:   # T3-01
            logger.error('Save Project As refused: %s', problem)
            self.lastSaveError = problem
            return False
        self._savingCount += 1
        try:
            await self.waitForBackgroundSaves()   # WB3: none lands after the copy
            # onSaving listeners write to CoreDB, so wrap in a transaction.
            with coredb.CoreDB():
                EventBus().onSaving.emit()

            new_path.mkdir(parents=True, exist_ok=True)

            # Heavy file copy off the event loop so the UI stays responsive.
            await asyncio.to_thread(self._copyContentsTo, self.path, new_path)
            # The settings as they are now, written only into the copy.
            self._fileDB.saveAs(new_path)

            old_temp_path = self._originalTempPath

            # Re-point the live project at the saved location: close and re-open
            # so FileDB, the case root and CoreDB all reference new_path. Without
            # this the window keeps editing the temp copy that we delete below.
            await self._reopenAt(new_path)
            if reload:
                self.projectOpened.emit()
                await EventBus().onProjectOpen.emit()

            AppSettings.updateRecents(self, new=True)

            # Clean up the old temp directory now that we run from new_path,
            # only when it provably is a temp folder that does not hold new_path.
            if old_temp_path is not None:
                try:
                    await asyncio.to_thread(removeTempProjectFolder, old_temp_path, (new_path,))
                except Exception:
                    logger.warning('Failed to clean up temp directory %s', old_temp_path, exc_info=True)

            return True

        except Exception as e:
            logger.exception(f'Failed to save project: {e}')
            self.lastSaveError = str(e)
            return False
        finally:
            self._savingCount -= 1

    async def _reopenAt(self, newPath: Path):
        """Close the project and open it again at *newPath* (Save As). The
        temp markers are cleared first (A1-01): the project at newPath is a
        saved one. A1-05: when newPath cannot be opened, the previous project
        is opened again, the window is told, and the error is raised."""
        oldPath = self.path
        wasTemp, oldTempPath = self._isTempProject, self._originalTempPath
        await self._close()
        self._isTempProject = False
        self._originalTempPath = None
        try:
            await self._open(newPath, ProjectOpenType.SAVE_AS)
        except Exception as e:
            logger.exception('Opening the saved copy at %s failed; reopening %s', newPath, oldPath)
            await self._safeTeardown()
            self._settings = None
            self._isTempProject = wasTemp
            try:
                await self._open(oldPath, ProjectOpenType.EXISTING)
                if wasTemp:
                    self.markAsTempProject()
                    self._originalTempPath = oldTempPath
            except Exception:
                logger.exception('Reopening %s failed too', oldPath)
                await self._safeTeardown()
                raise ProjectSaveError(
                    f'The project was saved to {newPath} but could not be opened there ({e}), '
                    f'and {oldPath} could not be opened again. Open one of them from File > Open.') from e
            self.projectOpened.emit()
            await EventBus().onProjectOpen.emit()
            raise ProjectSaveError(
                f'The project was saved to {newPath} but could not be opened there ({e}). '
                f'{oldPath} is open again.') from e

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
        """Write the project now. Raises on failure; the caller tells the user.

        WB3: onSaving listeners (the dynamic-mesh service) take a CoreDB
        transaction themselves when they have something to write, so a save
        with nothing to write no longer copies the whole settings tree."""
        self._requireOpen()
        EventBus().onSaving.emit()
        self._fileDB.save()

    def _requireOpen(self):
        """A1-02: after closeInPlace no project is open; a save then must not
        write the next project's settings into the previous project's file."""
        if getattr(self, '_fileDB', None) is None:
            raise NoProjectOpenError()

    def saveInBackground(self, report=True) -> asyncio.Task:
        """WB3. save() without the disk write on the GUI thread.

        The onSaving listeners run now; the settings are read on the GUI thread
        in a later event-loop turn (so this does not add to the step that called
        it) and written by the save worker. A failure is shown to the user as a
        notice, and the project stays modified. Project close waits for it.
        Returns the task, whose result is True once the file is written.
        """
        self._requireOpen()
        EventBus().onSaving.emit()
        fileDB = self._fileDB
        self._savingCount += 1      # STB-04: autosave waits while a save runs
        task = tasks.spawn(self._writeInBackground(fileDB), name='Saving the project', report=report)
        self._backgroundSaves.add(task)
        task.add_done_callback(self._backgroundSaves.discard)
        return task

    async def _writeInBackground(self, fileDB) -> bool:
        try:
            # A timer, not sleep(0): Qt paints and takes input before the snapshot.
            await asyncio.sleep(self.BACKGROUND_SAVE_DELAY)
            try:
                return await fileDB.saveInBackground()
            except ProjectSaveError:
                raise
            except Exception as e:
                raise ProjectSaveError(f'The project could not be saved: {e}. '
                                       f'The previous project file is unchanged.') from e
        finally:
            self._savingCount -= 1

    async def waitForBackgroundSaves(self):
        """Wait until every save started by saveInBackground has ended."""
        pending = [t for t in self._backgroundSaves if not t.done()]
        if pending:
            await asyncio.wait(pending)
        fileDB = getattr(self, '_fileDB', None)
        if fileDB is not None:
            await asyncio.to_thread(fileDB.waitForBackgroundSave)

    async def saveAs(self, directory):
        self._requireOpen()
        if (problem := saveAsTargetError(self.path, directory)) is not None:   # T3-01
            raise ProjectSaveError(problem)
        self._savingCount += 1
        try:
            await self.waitForBackgroundSaves()   # WB3: none lands in the old folder after this
            with coredb.CoreDB():
                EventBus().onSaving.emit()
                self._fileDB.saveAs(directory)
            # A1-01: the copy is a saved project, so it is no longer temp; the
            # old temp folder is left for the start-up sweep, never deleted here.
            await self._reopenAt(directory)
        finally:
            self._savingCount -= 1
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

    @property
    def decomposition(self) -> dict:
        """decomposeParDict method and geometric coefficients (scotch when unset)."""
        get = self._settings.get
        result = {
            'method': str(get(SettingKey.DECOMPOSE_METHOD, 'scotch') or 'scotch'),
            'n': str(get(SettingKey.DECOMPOSE_N, '') or ''),
            'order': str(get(SettingKey.DECOMPOSE_ORDER, 'xyz') or 'xyz'),
        }
        extra = get(SettingKey.DECOMPOSE_EXTRA, None)
        if extra:  # only when set, so a project without it reads as before
            result['extra'] = dict(extra)
        return result

    def setDecomposition(self, method: str, n: str = '', order: str = 'xyz', extra: dict = None):
        self._settings.set(SettingKey.DECOMPOSE_EXTRA, dict(extra) if extra else {})
        self._settings.set(SettingKey.DECOMPOSE_METHOD, str(method or 'scotch'))
        self._settings.set(SettingKey.DECOMPOSE_N, str(n or ''))
        self._settings.set(SettingKey.DECOMPOSE_ORDER, str(order or 'xyz'))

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

        self._fileDB = FileDB(self.path, recover=(route == ProjectOpenType.EXISTING))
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

    @property
    def recoveredFrom(self) -> Optional[Path]:
        """STB-03: the .bak path when the last open restored a missing or
        unreadable configuration.h5 from it, else None. The UI reads it to
        tell the user that changes after the previous save may be missing."""
        fileDB = getattr(self, '_fileDB', None)
        return fileDB.recoveredFrom if fileDB is not None else None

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
        self._releaseTempLock()

    async def _close(self):
        # WB3: a background save reads CoreDB and writes this project's file.
        await self.waitForBackgroundSaves()
        try:
            from foamflow.services.results.results_service import notify_invalidate
            notify_invalidate('project closed', 'LAYOUT')   # W1-B: nothing outlives the project
            coredb.destroy()
            await GraphicsDB().close()
            self.projectClosed.emit()
            await EventBus().onProjectClose.emit()
        finally:
            self._releaseTempLock()
            if self._projectLock:
                try:
                    self._projectLock.release()
                finally:
                    self._projectLock = None


class Project:
    _instance: Optional[_Project] = None

    @classmethod
    async def open(cls, directory, openType, *, temp=False):
        """*temp*: reopen a temp project (STB-13 recovery after a crash); it
        is kept out of the recent projects and marked as temp again."""
        assert(cls._instance is None)
        instance = _Project()
        cls._instance = instance
        instance._isTempProject = temp
        try:
            await instance._open(directory, openType)
            if temp:
                instance.markAsTempProject()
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
        # A1-02: no file to save into until the next open.
        instance._fileDB = None
        instance._coreDB = None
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


# ---------------------------------------------------------------------------
# P-A5D-4 (fx2, end-of-file override seam): the first open in a process compiled the
# configuration XSD (xmlschema, ~1-1.4 s of pure Python) synchronously inside _open, on the
# GUI thread. Compile it in a worker thread first; the CoreDB construction in _open then
# takes the shared compiled schema (coredb._sharedXsdSchema) and the event loop keeps running.
_openWithColdSchema = _Project._open


async def _openWithWarmSchema(self, path, route=ProjectOpenType.EXISTING):
    try:
        from resources import resource
        await asyncio.to_thread(coredb._sharedXsdSchema, resource.file(coredb._CoreDB.XSD_PATH))
    except Exception:
        logger.debug('XSD schema pre-compilation failed; _open compiles it', exc_info=True)
    # WB3: the per-element schema (~40 ms, once) is built here, not inside the first
    # top-level write of a mesh load. Built on this thread, as every lxml schema is.
    coredb._topLevelSchema()
    return await _openWithColdSchema(self, path, route)


_Project._open = _openWithWarmSchema


# --------------------------------------------------------------------------- #
# Core limit (max_cores of the Solver Environment, or FOAMFLOW_MAX_CORES for one session). The number
# of processes every reader gets (Project.np: decomposition, launch, batch, remesh, tools) is the
# project's, at most the limit. The project keeps the number the person chose: applying the limited
# number again does not replace the larger one, so a later start without the limit finds it.
# --------------------------------------------------------------------------- #
def _storedNp(self) -> int:
    """The number of processes the project holds, whatever the core limit."""
    return _npInSettings.fget(self)


def _limitedNp(self) -> int:
    stored, limit = self.storedNp, AppSettings.getMaxCores()
    return stored if limit is None else min(stored, limit)


_setParallelEnvironmentStored = _Project.setParallelEnvironment
_npInSettings = _Project.np


def _setParallelEnvironmentUnderLimit(self, environment):
    if environment.np() == self.np < self.storedNp:
        return
    _setParallelEnvironmentStored(self, environment)


_Project.storedNp = property(_storedNp)
_Project.np = property(_limitedNp)
_Project.setParallelEnvironment = _setParallelEnvironmentUnderLimit
