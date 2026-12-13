#!/usr/bin/env python
# -*- coding: utf-8 -*-

from enum import Enum
import logging
from pathlib import Path
from filelock import FileLock

from foamflow.core_utils.atomic_io import dump_yaml_settings, load_yaml_settings
from foamflow.solver_status import SolverProcess, WSLSolverProcess
from foamflow.coredb.app_settings import AppSettings
from foamflow_core.openfoam.constants import CASE_DIRECTORY_NAME


SETTINGS_FILE_NAME = 'case.cfg.yaml'
FORMAT_VERSION = 1
logger = logging.getLogger(__name__)


class ProjectSettingKey(Enum):
    FORMAT_VERSION = 'format_version'
    UUID = 'case_uuid'
    PATH = 'case_full_path'
    JOB_ID = 'job_id'
    JOB_START_TIME = 'job_start_time'
    PROCESS_ID = 'process_id'
    PROCESS_START_TIME = 'process_start_time'
    # WSL inner-solver PID tracking (R6.2): persisted so an inner WSL solver
    # can still be killed/queried after an app restart.
    PROCESS_INNER_PID = 'process_inner_pid'
    PROCESS_WSL_DISTRO = 'process_wsl_distro'


class ProjectSettings:
    def __init__(self):
        self._settingsPath = None
        self._settingsFile = None
        self._settings = {
            ProjectSettingKey.FORMAT_VERSION.value: FORMAT_VERSION,
        }

    @property
    def path(self):
        return self.get(ProjectSettingKey.PATH)

    def get(self, key):
        return self._settings[key.value] if key.value in self._settings else None

    def setProcess(self, process):
        if process:
            self._set(ProjectSettingKey.PROCESS_ID, process.pid)
            self._set(ProjectSettingKey.PROCESS_START_TIME, process.startTime)
            if isinstance(process, WSLSolverProcess):
                self._set(ProjectSettingKey.PROCESS_INNER_PID, process.inner_pid)
                self._set(ProjectSettingKey.PROCESS_WSL_DISTRO, process.distro)
            else:
                self._remove(ProjectSettingKey.PROCESS_INNER_PID)
                self._remove(ProjectSettingKey.PROCESS_WSL_DISTRO)
        else:
            self._remove(ProjectSettingKey.PROCESS_ID)
            self._remove(ProjectSettingKey.PROCESS_START_TIME)
            self._remove(ProjectSettingKey.PROCESS_INNER_PID)
            self._remove(ProjectSettingKey.PROCESS_WSL_DISTRO)

        self.save()

    def getProcess(self, case_path=None):
        pid = self.get(ProjectSettingKey.PROCESS_ID)
        if pid:
            inner_pid = self.get(ProjectSettingKey.PROCESS_INNER_PID)
            if inner_pid:
                resolved_case_path = Path(case_path) if case_path is not None else None
                project_path = self.get(ProjectSettingKey.PATH)
                if resolved_case_path is None and project_path:
                    resolved_case_path = Path(project_path) / CASE_DIRECTORY_NAME
                return WSLSolverProcess(
                    pid, self.get(ProjectSettingKey.PROCESS_START_TIME),
                    inner_pid, self.get(ProjectSettingKey.PROCESS_WSL_DISTRO) or '',
                    resolved_case_path)
            if case_path is not None:
                try:
                    from foamflow_core.run import SOLVER_PID_FILE, get_solver_backend
                    if get_solver_backend() == 'openfoam_v13':
                        pid_path = Path(case_path) / SOLVER_PID_FILE
                        # A persisted outer PID without current launch evidence
                        # is unsafe to restore (PID reuse and orphaned wsl.exe).
                        if not pid_path.is_file():
                            return None
                        from foamflow_core.environment_manager import EnvironmentManager, WSLExecutor
                        executor = EnvironmentManager.instance().get_executor()
                        if isinstance(executor, WSLExecutor):
                            return WSLSolverProcess(
                                pid, self.get(ProjectSettingKey.PROCESS_START_TIME),
                                int(pid_path.read_text(encoding='utf-8', errors='ignore').strip()),
                                getattr(executor._config, 'wsl_distro', '') or '',
                                Path(case_path))
                except (OSError, ValueError):
                    return None
                except Exception:
                    # If executor inspection is unavailable, retain only the
                    # local wrapper identity; isRunning() still validates PID
                    # and creation time before any action.
                    logger.debug('Unable to inspect the persisted solver executor', exc_info=True)
            # Native Linux and container runs are tracked by local wrapper PID.
            return SolverProcess(pid, self.get(ProjectSettingKey.PROCESS_START_TIME))

        return None

    def acquireLock(self, timeout):
        lock = FileLock(self._settingsPath / 'case.lock')
        lock.acquire(timeout=timeout)
        return lock

    def saveAs(self, project):
        self._setPath(project.uuid, True)
        self._set(ProjectSettingKey.UUID, project.uuid)
        self._set(ProjectSettingKey.PATH, str(project.path))
        self._remove(ProjectSettingKey.PROCESS_ID)
        self._remove(ProjectSettingKey.PROCESS_START_TIME)
        self._remove(ProjectSettingKey.JOB_ID)
        self._remove(ProjectSettingKey.JOB_START_TIME)
        self.save()

    def save(self):
        self._set(ProjectSettingKey.FORMAT_VERSION, FORMAT_VERSION)

        # STB-12: atomic write, so a crash mid-write cannot truncate the file.
        dump_yaml_settings(self._settingsFile, self._settings)

    def load(self, uuid_):
        self._setPath(uuid_)

        if self._settingsFile.is_file():
            # STB-12: safe_load; an unreadable file is set aside as .corrupt
            # and treated as missing, so the project gets fresh settings.
            settings = load_yaml_settings(self._settingsFile)
            if settings is not None:
                self._settings = settings
                return True

        return False

    def _setPath(self, uuid_, create=False):
        self._settingsPath = AppSettings.casesPath() / uuid_
        self._settingsFile = self._settingsPath / SETTINGS_FILE_NAME
        if create:
            self._settingsPath.mkdir(exist_ok=True)

    def _set(self, key, value):
        self._settings[key.value] = value

    def _remove(self, key):
        self._settings.pop(key.value, None)
