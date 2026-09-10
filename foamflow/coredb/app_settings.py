#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
import os
import platform
import shutil
import time
from enum import Enum
from pathlib import Path
from typing import Optional

import yaml
from filelock import FileLock
from PySide6.QtCore import QLocale, QRect

from foamflow.base.material.database import materialsBase

logger = logging.getLogger(__name__)
from foamflow_core.mpi import ParallelEnvironment, ParallelType
from resources import resource

FORMAT_VERSION = 1
RECENT_PROJECTS_NUMBER = 100

MATERIALS_FILE_NAME = 'materials.yaml'
THERMOS_FILE_NAME = 'thermos.csv'

# Bump whenever the bundled resources/materials.yaml changes in a way existing
# installs must pick up (e.g. the real JANAF coefficients added 2026-07). The
# user materials copy is re-merged from the bundle when its recorded version is
# older — built-in materials are refreshed while user-added materials survive.
MATERIALS_DB_VERSION = 2
MATERIALS_VERSION_FILE_NAME = 'materials.version'

class SettingKey(Enum):
    FORMAT_VERSION = 'format_version'
    THEME = 'theme'
    RECENT_DIRECTORY = 'recent_directory'
    RECENT_CASES = 'recent_cases'
    RECENT_MESH_DIRECTORY = 'recent_mesh_directory'
    LAST_START_WINDOW_GEOMETRY = 'last_start_window_position'
    LAST_MAIN_WINDOW_GEOMETRY = 'last_main_window_position'
    SHELL_SPLITTER_SIZES = 'shell_splitter_sizes_v1'
    REGION_C_DOCK_STATE = 'region_c_dock_state_v2'
    EDITOR_GEOMETRIES = 'editor_geometries_v1'
    # Compatibility readers only.  New code never writes these legacy keys.
    WORKSPACE_DOCK_STATE = 'workspace_dock_state_v1'
    WORKSPACE_TOOL_GEOMETRIES = 'workspace_tool_geometries_v1'
    PARALLEL_NP = 'parallel_np'
    PARALLEL_TYPE = 'parallel_type'
    PARALLEL_HOSTFILE = 'parallel_hostfile'
    SOLVER_BACKEND = 'solver_backend'
    OPENFOAM_V13_EXEC_MODE = 'openfoam_v13_exec_mode'
    OPENFOAM_V13_WSL_DISTRO = 'openfoam_v13_wsl_distro'
    OPENFOAM_V13_BASHRC = 'openfoam_v13_bashrc'
    OPENFOAM_V13_INSTALL_PATH = 'openfoam_v13_install_path'
    OPENFOAM_V13_CONTAINER_IMAGE = 'openfoam_v13_container_image'
    OPENFOAM_V13_CONTAINER_ENGINE = 'openfoam_v13_container_engine'
    OPENFOAM_V13_WSL_USER = 'openfoam_v13_wsl_user'


class AppSettings:
    _settingsPath = None
    _casesPath = None
    _settingsFile = None
    _applicationLockFile = None
    _settings = None

    @classmethod
    def setup(cls, name):
        cls._settingsPath = Path.home() / f'.{name}'
        cls._casesPath = cls._settingsPath / 'cases'
        cls._settingsFile = cls._settingsPath / 'foam.cfg.yaml'
        cls._applicationLockFile = cls._settingsPath / 'foam.lock'
        cls._materialsDBFile = cls._settingsPath / MATERIALS_FILE_NAME
        cls._materialsVersionFile = cls._settingsPath / MATERIALS_VERSION_FILE_NAME

        # Migration chain: .baram → .BaramFlow → .FoamSolveFlow → .FOAMFlow → .FoamFlow
        if name == 'FoamFlow':
            import logging
            _log = logging.getLogger(__name__)
            # Step 0: Try migrating from .FOAMFlow (most recent legacy)
            foamFlowOldPath = Path.home() / '.FOAMFlow'
            if not cls._settingsPath.exists() and foamFlowOldPath.is_dir():
                _log.info(f'Migrating settings from {foamFlowOldPath} to {cls._settingsPath}')
                foamFlowOldPath.replace(cls._settingsPath)
            # Step 1: Try migrating from .FoamSolveFlow
            foamSolvePath = Path.home() / '.FoamSolveFlow'
            if not cls._settingsPath.exists() and foamSolvePath.is_dir():
                _log.info(f'Migrating settings from {foamSolvePath} to {cls._settingsPath}')
                foamSolvePath.replace(cls._settingsPath)
            # Step 2: Try migrating from .BaramFlow
            if not cls._settingsPath.exists():
                baramFlowPath = Path.home() / '.BaramFlow'
                if baramFlowPath.is_dir():
                    _log.info(f'Migrating settings from {baramFlowPath} to {cls._settingsPath}')
                    baramFlowPath.replace(cls._settingsPath)
            # Step 3: Try migrating from .baram (oldest legacy)
            if not cls._settingsPath.exists():
                oldBaramPath = Path.home() / '.baram'
                if oldBaramPath.is_dir():
                    _log.info(f'Migrating settings from {oldBaramPath} to {cls._settingsPath}')
                    oldBaramPath.replace(cls._settingsPath)

        cls._settingsPath.mkdir(exist_ok=True)
        cls._casesPath.mkdir(exist_ok=True)

        # Also migrate old config file names if they exist
        for old_name in ['foamsolve.cfg.yaml', 'baram.cfg.yaml']:
            _old_cfg = cls._settingsPath / old_name
            if _old_cfg.exists() and not cls._settingsFile.exists():
                _old_cfg.rename(cls._settingsFile)
                break
        for old_name in ['foamsolve.lock', 'baram.lock']:
            _old_lock = cls._settingsPath / old_name
            if _old_lock.exists() and not cls._applicationLockFile.exists():
                _old_lock.rename(cls._applicationLockFile)
                break

        cls._syncMaterialsDB()
        materialsBase.load(cls._materialsDBFile)

        materialsBase.loadThermos(resource.file(THERMOS_FILE_NAME))

    @classmethod
    def _syncMaterialsDB(cls):
        """Seed or refresh the user-writable materials copy from the bundle.

        New installs get a straight copy. Existing installs are re-merged when
        the bundled MATERIALS_DB_VERSION is newer than the recorded one: the
        bundle refreshes built-in materials (so shipped fixes like the real JANAF
        coefficients reach existing users) while materials the user added — keys
        absent from the bundle — are preserved. User edits to built-in materials
        are intentionally overwritten (built-ins track the bundle). A corrupt or
        unreadable user copy is left untouched so startup never breaks.
        """
        import logging
        from foamflow.base.material.database import loadDatabase, saveDatabase

        bundle_path = resource.file(MATERIALS_FILE_NAME)
        log = logging.getLogger(__name__)

        if not cls._materialsDBFile.exists():
            shutil.copy(bundle_path, cls._materialsDBFile)
            cls._writeMaterialsVersion()
            return

        if cls._readMaterialsVersion() >= MATERIALS_DB_VERSION:
            return

        try:
            bundle = loadDatabase(bundle_path)
            user = loadDatabase(cls._materialsDBFile)
        except (OSError, ValueError, yaml.YAMLError) as e:
            log.warning('Could not refresh materials DB (%s); leaving the '
                        'existing copy as-is', e)
            return

        merged = dict(bundle)
        preserved = 0
        for name, values in user.items():
            if name not in bundle:  # a material the user added — keep it
                merged[name] = values
                preserved += 1

        saveDatabase(cls._materialsDBFile, merged)
        cls._writeMaterialsVersion()
        log.info('Refreshed materials DB to v%d (%d user-added material(s) '
                 'preserved)', MATERIALS_DB_VERSION, preserved)

    @classmethod
    def _readMaterialsVersion(cls) -> int:
        try:
            return int(cls._materialsVersionFile.read_text(encoding='utf-8').strip())
        except (OSError, ValueError):
            return 0

    @classmethod
    def _writeMaterialsVersion(cls):
        try:
            cls._materialsVersionFile.write_text(str(MATERIALS_DB_VERSION), encoding='utf-8')
        except OSError as e:
            import logging
            logging.getLogger(__name__).warning('Could not record materials DB version: %s', e)

    @classmethod
    def settingsPath(cls) -> Path:
        assert cls._settingsPath is not None, 'AppSettings.setup() must be called first'
        return cls._settingsPath

    @classmethod
    def casesPath(cls):
        return cls._casesPath

    @classmethod
    def acquireLock(cls, timeout):
        lock = FileLock(cls._applicationLockFile)
        lock.acquire(timeout=timeout)
        return lock

    @classmethod
    def getRecentLocation(cls):
        return cls._get(SettingKey.RECENT_DIRECTORY, str(Path.home()))

    @classmethod
    def getRecentProjects(cls, count):
        projects = cls._get(SettingKey.RECENT_CASES, [])
        return projects[:count]

    @classmethod
    def updateRecents(cls, project, new):
        settings = cls._load()
        if new:
            settings[SettingKey.RECENT_DIRECTORY.value] = str(project.path.parent)

        recentCases\
            = settings[SettingKey.RECENT_CASES.value] if SettingKey.RECENT_CASES.value in settings else []
        if project.uuid in recentCases:
            recentCases.remove(project.uuid)
        recentCases.insert(0, project.uuid)
        settings[SettingKey.RECENT_CASES.value] = recentCases[:RECENT_PROJECTS_NUMBER]
        cls._save(settings)

    @classmethod
    def getRecentMeshDirectory(cls):
        return cls._get(SettingKey.RECENT_MESH_DIRECTORY, os.path.expanduser('~'))

    @classmethod
    def updateRecentMeshDirectory(cls, path):
        settings = cls._load()
        settings[SettingKey.RECENT_MESH_DIRECTORY.value] = path
        cls._save(settings)

    @classmethod
    def getLastStartWindowGeometry(cls) -> QRect:
        x, y, width, height = cls._get(SettingKey.LAST_START_WINDOW_GEOMETRY, [200, 100, 400, 300])
        return QRect(x, y, width, height)

    @classmethod
    def updateLastStartWindowGeometry(cls, geometry: QRect):
        settings = cls._load()
        settings[SettingKey.LAST_START_WINDOW_GEOMETRY.value] = [geometry.x(), geometry.y(), geometry.width(), geometry.height()]
        cls._save(settings)

    @classmethod
    def getLastMainWindowGeometry(cls) -> QRect:
        x, y, width, height = cls._get(SettingKey.LAST_MAIN_WINDOW_GEOMETRY, [200, 100, 1280, 770])
        return QRect(x, y, width, height)

    @classmethod
    def updateLastMainWindowGeometry(cls, geometry: QRect):
        settings = cls._load()
        settings[SettingKey.LAST_MAIN_WINDOW_GEOMETRY.value] = [geometry.x(), geometry.y(), geometry.width(), geometry.height()]
        cls._save(settings)

    @classmethod
    def getShellSplitterSizes(cls) -> list[int]:
        value = cls._get(SettingKey.SHELL_SPLITTER_SIZES, [])
        if not isinstance(value, list) or len(value) != 3:
            return []
        return value if all(isinstance(item, int) and item > 0
                            for item in value) else []

    @classmethod
    def setShellSplitterSizes(cls, sizes) -> None:
        values = list(sizes or ())
        if len(values) != 3 or not all(
                isinstance(item, int) and item > 0 for item in values):
            return
        settings = cls._load()
        settings[SettingKey.SHELL_SPLITTER_SIZES.value] = values
        cls._save(settings)

    @classmethod
    def getRegionCDockState(cls) -> str:
        # The legacy state contained a centre Workspace dock and bottom/side
        # areas.  There is no safe structural subset to migrate from that
        # opaque QtAds blob, so only the explicit Region-C format is accepted.
        return str(cls._get(SettingKey.REGION_C_DOCK_STATE, '') or '')

    @classmethod
    def setRegionCDockState(cls, state: str) -> None:
        settings = cls._load()
        settings[SettingKey.REGION_C_DOCK_STATE.value] = str(state or '')
        cls._save(settings)

    @classmethod
    def getEditorGeometries(cls) -> dict:
        value = cls._get(SettingKey.EDITOR_GEOMETRIES, {})
        if isinstance(value, dict):
            return dict(value)
        # Preserve safe floating-editor positions from the old host.
        legacy = cls._get(SettingKey.WORKSPACE_TOOL_GEOMETRIES, {})
        return dict(legacy) if isinstance(legacy, dict) else {}

    @classmethod
    def setEditorGeometries(cls, geometries: dict) -> None:
        settings = cls._load()
        settings[SettingKey.EDITOR_GEOMETRIES.value] = dict(geometries or {})
        cls._save(settings)

    @classmethod
    def getWorkspaceDockState(cls) -> str:
        return str(cls._get(SettingKey.WORKSPACE_DOCK_STATE, '') or '')

    @classmethod
    def setWorkspaceDockState(cls, state: str) -> None:
        settings = cls._load()
        settings[SettingKey.WORKSPACE_DOCK_STATE.value] = str(state or '')
        cls._save(settings)

    @classmethod
    def getWorkspaceToolGeometries(cls) -> dict:
        value = cls._get(SettingKey.WORKSPACE_TOOL_GEOMETRIES, {})
        return dict(value) if isinstance(value, dict) else {}

    @classmethod
    def setWorkspaceToolGeometries(cls, geometries: dict) -> None:
        settings = cls._load()
        settings[SettingKey.WORKSPACE_TOOL_GEOMETRIES.value] = dict(
            geometries or {})
        cls._save(settings)

    @classmethod
    def getTheme(cls) -> str:
        """Configured theme: 'system' (default), 'light', or 'dark'."""
        return cls._get(SettingKey.THEME, 'system')

    @classmethod
    def setTheme(cls, theme: str):
        settings = cls._load()
        settings[SettingKey.THEME.value] = theme
        cls._save(settings)

    # Territory is not considered for now
    @classmethod
    def getLocale(cls) -> QLocale:
        return QLocale(QLocale.Language.English)


    @classmethod
    def getParallenEnvironment(cls):
        settings = cls._load()
        return ParallelEnvironment(
            settings.get(SettingKey.PARALLEL_NP.value, 1),
            ParallelType.LOCAL_MACHINE,
            '')

    @classmethod
    def setParallelEnvironment(cls, environment):
        settings = cls._load()
        settings[SettingKey.PARALLEL_NP.value] = environment.np()
        settings[SettingKey.PARALLEL_TYPE.value] = ParallelType.LOCAL_MACHINE.name
        settings[SettingKey.PARALLEL_HOSTFILE.value] = ''
        cls._save(settings)

    @classmethod
    def getSolverBackend(cls) -> str:
        return cls._get(SettingKey.SOLVER_BACKEND, 'openfoam_v13')

    @classmethod
    def setSolverBackend(cls, backend: str):
        settings = cls._load()
        settings[SettingKey.SOLVER_BACKEND.value] = backend
        cls._save(settings)

    @classmethod
    def getV13ExecMode(cls) -> str:
        """Returns 'wsl', 'native', or 'container'."""
        if platform.system() == 'Windows':
            return cls._get(SettingKey.OPENFOAM_V13_EXEC_MODE, 'wsl')  # WSL default on Windows
        else:
            return cls._get(SettingKey.OPENFOAM_V13_EXEC_MODE, 'native')

    @classmethod
    def getV13WslDistro(cls) -> str:
        return cls._get(SettingKey.OPENFOAM_V13_WSL_DISTRO, '')

    @classmethod
    def getV13WslUser(cls) -> str:
        return cls._get(SettingKey.OPENFOAM_V13_WSL_USER, 'foamuser')

    @classmethod
    def getV13Bashrc(cls) -> str:
        return cls._get(SettingKey.OPENFOAM_V13_BASHRC, '/opt/openfoam13/etc/bashrc')

    @classmethod
    def getV13InstallPath(cls) -> str:
        return cls._get(SettingKey.OPENFOAM_V13_INSTALL_PATH, '/opt/openfoam13')

    @classmethod
    def getV13ContainerImage(cls) -> str:
        return cls._get(SettingKey.OPENFOAM_V13_CONTAINER_IMAGE, '')

    @classmethod
    def getV13ContainerEngine(cls) -> str:
        return cls._get(SettingKey.OPENFOAM_V13_CONTAINER_ENGINE, 'docker')

    @classmethod
    def setV13Environment(cls, exec_mode: str, wsl_distro: str = '',
                          bashrc: str = '', install_path: str = '',
                          container_image: str = '', container_engine: str = 'docker',
                          wsl_user: str = 'foamuser'):
        settings = cls._load()
        settings[SettingKey.OPENFOAM_V13_EXEC_MODE.value] = exec_mode
        settings[SettingKey.OPENFOAM_V13_WSL_DISTRO.value] = wsl_distro
        settings[SettingKey.OPENFOAM_V13_WSL_USER.value] = wsl_user
        settings[SettingKey.OPENFOAM_V13_BASHRC.value] = bashrc
        settings[SettingKey.OPENFOAM_V13_INSTALL_PATH.value] = install_path
        settings[SettingKey.OPENFOAM_V13_CONTAINER_IMAGE.value] = container_image
        settings[SettingKey.OPENFOAM_V13_CONTAINER_ENGINE.value] = container_engine
        cls._save(settings)

    @classmethod
    def _load(cls):
        if cls._settingsFile.is_file():
            try:
                with open(cls._settingsFile) as file:
                    # yaml.load returns None for an empty document. _save used to
                    # truncate the file before dumping, so a process killed
                    # mid-save left a zero-byte config that would otherwise
                    # poison every later run (AttributeError: 'NoneType' has no
                    # attribute 'get').
                    return yaml.load(file, Loader=yaml.FullLoader) or {}
            except yaml.YAMLError:
                # A settings file that will not parse must not stop the
                # application from opening a project. It holds remembered window
                # geometries and a recent-files list, so starting from defaults
                # costs the user nothing, whereas raising here aborts
                # Project.open() outright. This is not hypothetical: two
                # processes writing it concurrently produced
                #     format_version: 1
                #     utlet:            <- the tail of "boundary.pressureOutlet:"
                # and every subsequent run died in the same place.
                logger.warning('%s is not valid YAML; starting from defaults '
                             '(a backup is kept alongside it)',
                             cls._settingsFile, exc_info=True)
                try:
                    cls._settingsFile.replace(
                        cls._settingsFile.with_suffix('.yaml.corrupt'))
                except OSError:
                    logger.debug('could not preserve the unreadable settings file',
                                 exc_info=True)
                return {}
        else:
            return {}

    @classmethod
    def _save(cls, settings):
        settings[SettingKey.FORMAT_VERSION.value] = FORMAT_VERSION

        # Write a temporary file and rename it over the target. `open(path,'w')`
        # truncates first and dumps second, so any reader arriving in between
        # sees a partial document, and two writers interleave into one. A rename
        # within the same directory is atomic on both Windows and POSIX, so a
        # reader sees either the whole old file or the whole new one.
        tmp = cls._settingsFile.with_suffix(f'.yaml.{os.getpid()}.tmp')
        try:
            with open(tmp, 'w') as file:
                yaml.dump(settings, file)
            # Windows refuses to rename over a file another process holds open
            # ("[WinError 5] Access is denied"), which is a transient collision
            # rather than a real failure — retry briefly before giving up.
            for attempt in range(5):
                try:
                    os.replace(tmp, cls._settingsFile)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        except OSError:
            # Losing a settings write costs remembered window geometry, nothing
            # more. It must never abort whatever the caller was doing.
            logger.warning('could not write %s', cls._settingsFile, exc_info=True)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    @classmethod
    def _get(cls, key, default=None):
        settings = cls._load()
        return settings[key.value] if key.value in settings else default

    @classmethod
    def removeProject(cls, num):
        project = AppSettings.getRecentProjects(RECENT_PROJECTS_NUMBER)

        settings = cls._load()
        recentCases \
            = settings[SettingKey.RECENT_CASES.value] if SettingKey.RECENT_CASES.value in settings else []
        if project[num] in recentCases:
            recentCases.remove(project[num])
        cls._save(settings)
