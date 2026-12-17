#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging
from threading import Lock

from PySide6.QtCore import Signal, QTimer, QObject

from foamflow.base.graphic.graphics_db import GraphicsDB
from foamflow.openfoam.openfoam_reader import OpenFOAMReader
from foamflow.services.user_parameters import UserParameters
from foamflow_core.utils import rmtree
from foamflow_core.openfoam.constants import CASE_DIRECTORY_NAME
from foamflow_core.run import launchSolver, runParallelUtility, STDOUT_FILE_NAME, STDERR_FILE_NAME

from .coredb import coredb
from .coredb.project import Project
from .coredb.coredb_reader import CoreDBReader
from .openfoam import parallel
from .openfoam.case_generator import CaseGenerator
from .openfoam.file_system import FileSystem
from .openfoam.solver import findSolver
from .openfoam.system.control_dict import ControlDict
from .solver_status import SolverStatus, RunType, SolverProcess

from foamflow.services.workflow_state_service import WorkflowStateService, RunState, CanonicalConfigState, MeshState, SetupState
from foamflow.services.canonical_config_service import CanonicalConfigService
from foamflow.services.config_validation_service import ConfigValidationService
from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
from foamflow.services.local_parallel_service import LocalParallelService
from foamflow.solver_status import makeSolverProcess, makeSolverProcessAsync  # P-A5C-4

import os
import psutil
from foamflow.core_utils import tasks


logger = logging.getLogger(__name__)
SOLVER_CHECK_INTERVAL = 500
BATCH_DIRECTORY_NAME = 'batch'

# Tail this many bytes when scanning a solver log for a failure signature. A
# crash writes its fatal error at the very end, so a generous-but-cheap window
# plus a line-boundary snap (below) guarantees the signature is never split by
# the seek offset (the old fixed 10 KB seek could cut a long trace's first line).
_LOG_SCAN_TAIL_BYTES = 65536

_mutex = Lock()


def _log_tail_has_failure(log_file) -> bool:
    """True if the tail of `log_file` contains an OpenFOAM solver-failure
    signature. Reads the last `_LOG_SCAN_TAIL_BYTES`, then drops the leading
    partial line so a signature is never cut at the seek boundary. `errors=
    'ignore'` is safe — OpenFOAM error keywords are ASCII. Best-effort: any read
    error is logged and treated as 'no failure detected'."""
    try:
        if not log_file.is_file():
            return False
        with open(log_file, "r", encoding="utf-8", errors="ignore") as lf:
            lf.seek(0, os.SEEK_END)
            size = lf.tell()
            lf.seek(max(0, size - _LOG_SCAN_TAIL_BYTES))
            tail = lf.read()
        if size > _LOG_SCAN_TAIL_BYTES:
            newline = tail.find("\n")
            if newline != -1:
                tail = tail[newline + 1:]
        return ConfigValidationService.output_has_solver_failure(tail)
    except Exception as e:
        logger.error(f"Failed to inspect solver log {log_file}: {e}")
        return False


def _checkRunning(process):
    """True / False / None (could not tell); A3-02.  Falls back to isRunning()
    for process objects that cannot report an unknown state."""
    check = getattr(process, 'checkRunning', None)
    return check() if check is not None else process.isRunning()


class Case(QObject):
    progress = Signal(str)

    def __init__(self):
        super().__init__()

        self._name = None
        self._path = None
        self._parameters = None

        self._project = Project.instance()
        self._livePath = self._project.path / CASE_DIRECTORY_NAME

        self._runType = None
        self._status = None

        self._generator = None

    @property
    def name(self):
        return self._name

    @property
    def path(self):
        return self._path

    def status(self):
        return self._status

    def parameters(self):
        return self._parameters

    def isLive(self):
        return self._name is None

    def load(self):
        CoreDBReader().setParameters(self._parameters)
        UserParameters().setParameters(self._parameters)
        FileSystem.setCaseRoot(self._path)

    def close(self):
        return

    async def initialize(self):
        if FileSystem.caseRoot() != self._path:
            raise RuntimeError(f'The open case root {FileSystem.caseRoot()} is not this case ({self._path}).')

        self._generator = CaseGenerator()
        self._generator.progress.connect(self.progress)
        self._setStatus(SolverStatus.NONE)
        FileSystem.deleteCalculationResults()
        await self._generator.setupCase()
        # await self._generator.initialize()
        self._generator = None

    def cancel(self):
        if self._generator is not None:
            self._generator.cancel()

    def _setStatus(self, status):
        if self._status == status:
            return

        self._status = status
        self._project.updateSolverStatus(self._name, status)

    async def _generateCase(self):
        self._generator = CaseGenerator()
        self._generator.progress.connect(self.progress)
        await self._generator.setupCase()
        self._generator = None


class LiveCase(Case):
    # Emitted by the monitor when the solver process ends (exit_ok). The
    # CaseManager re-emits this; the WorkflowAPIFacade owns the resulting
    # run-state transition + evidence generation (see C-3). LiveCase itself
    # must NOT call WorkflowStateService / WorkflowEvidenceService.
    process_ended = Signal(bool)

    def __init__(self):
        super().__init__()

        self._path = self._livePath

        self._process = None
        self._monitor = None
        self._statusCheckInFlight = False

    def process(self) -> SolverProcess:
        return self._process

    def close(self):
        self._stopMonitor()

    def kill(self):
        if self._process:
            self._process.kill()
            # State transition is owned by the facade (force_kill_solver); the
            # CaseManager-side must not call services (rule #3).

    def clear(self):
        self._process = None
        self._status = SolverStatus.NONE
        FileSystem.createCase(self._path)

    def loadStatus(self):
        process = self._project.solverProcess()
        if process:
            # A3-02: an unknown answer (a slow wsl.exe) keeps the run; the
            # status poll asks again and ends it only on a definite answer.
            if _checkRunning(process) is not False:
                self._setProcess(process)
            else:
                self._project.setSolverProcess(None)
                self._setStatus(SolverStatus.ENDED if FileSystem.hasCalculationResults() else SolverStatus.NONE)
        elif FileSystem.hasCalculationResults():
            self._setStatus(SolverStatus.ENDED)
        else:
            self._setStatus(SolverStatus.NONE)
        if self._process is None:
            # FF-1114q: project open with no solver running: a binary writeFormat left by a run that
            # ended while FoamFlow was closed (or crashed) is set back to ascii
            from foamflow.openfoam import solver_write_format
            solver_write_format.reset_after_solver(self._path, 'project open')

    def _startMonitor(self):
        if self._monitor is None:
            self._monitor = QTimer()
            self._monitor.setInterval(SOLVER_CHECK_INTERVAL)
            self._monitor.timeout.connect(self._updateStatus)
            self._monitor.start()

    def _stopMonitor(self):
        if self._monitor:
            self._monitor.stop()
            self._monitor = None
            self._process = None

    def _setProcess(self, process):
        self._runType = RunType.PROCESS
        self._process = process
        # We just launched it: report RUNNING immediately (cheap) instead of
        # going through the blocking liveness check for the first tick.
        self._setStatus(SolverStatus.RUNNING)
        self._project.setSolverProcess(self._process)
        self._startMonitor()

    def _updateStatus(self):
        # The liveness check can block (a WSL run spawns `wsl.exe kill -0` each
        # call). Run it — and the end-of-run log scan — off the GUI thread so the
        # 500 ms poll never stutters the UI. Guard against overlapping checks.
        if self._statusCheckInFlight or self._process is None:
            return
        try:
            if asyncio.current_task() is not None:
                # qasync may fire this QTimer while another asyncSlot is inside
                # a nested Qt event loop. Wait for the next poll tick instead of
                # entering a second task on top of the active one.
                return
        except RuntimeError:
            pass
        self._statusCheckInFlight = True
        tasks.spawn(self._updateStatusAsync(), owner=tasks.PROJECT, name='case status poll')

    async def _updateStatusAsync(self):
        try:
            process = self._process
            if process is None:
                return
            running = await asyncio.to_thread(_checkRunning, process)
            # State may have changed while we were off-thread.
            if self._process is not process:
                return
            if running is None:
                # A3-02: the check failed or timed out; that is not "ended".
                # Keep the run as it is and ask again on the next tick.
                logger.info('Solver liveness unknown this tick; keeping the run and retrying')
                return
            if running:
                # A3 P3: the process was stored by _setProcess; rewriting
                # case.cfg.yaml (atomic, fsync) on every tick is not needed.
                self._setStatus(SolverStatus.RUNNING)
            else:
                self._stopMonitor()
                self._project.setSolverProcess(None)
                run_failed = await asyncio.to_thread(self._scanLogsForFailure)
                self._setStatus(SolverStatus.ERROR if run_failed else SolverStatus.ENDED)
                self.process_ended.emit(not run_failed)
        finally:
            self._statusCheckInFlight = False

    def _scanLogsForFailure(self) -> bool:
        # Scan the tail of the solver logs to decide success/failure, but do
        # NOT touch WorkflowStateService / WorkflowEvidenceService here.
        # Process lifecycle ONLY: the facade performs the state transition +
        # evidence generation (C-3). Pure I/O — safe to run in a worker thread.
        from foamflow_core.run import SOLVER_EXIT_FILE
        exit_file = self._path / SOLVER_EXIT_FILE
        try:
            if exit_file.is_file():
                exit_code = _keepExitCode(self, int(exit_file.read_text(encoding='utf-8', errors='ignore').strip()))
                if exit_code != 0:
                    return True
        except (OSError, ValueError):
            logger.warning('Could not read solver exit-code sidecar %s', exit_file, exc_info=True)
        for log_file in (self._path / STDOUT_FILE_NAME, self._path / STDERR_FILE_NAME):
            if _log_tail_has_failure(log_file):
                return True
        return False


class BatchCase(Case):
    def __init__(self, name, parameters=None):
        super().__init__()

        self._name = name
        self._path = self._project.path / BATCH_DIRECTORY_NAME / name
        self._parameters = parameters

        self._process = None
        self._trackedProcess = None

        self._status = self._project.getBatchStatus(name)

    def load(self):
        if not self._path.is_dir():
            FileSystem.createBatchCase(self._livePath, self._path, coredb.CoreDB().getRegions())

        super().load()

    async def run(self, skipCaseGeneration=False, workspacePrepared=False):
        try:
            if FileSystem.caseRoot() != self._path:
                raise RuntimeError(f'The open case root {FileSystem.caseRoot()} is not this case ({self._path}).')

            if not skipCaseGeneration:
                await self._generateCase()

            solver_cmd = findSolver()
            solver_args = [solver_cmd.executable, *solver_cmd.command_args()]
            preflight = await LocalParallelService.preflight(
                self._project.np, self._path,
                required_tools=(solver_cmd.executable,), solver_args=solver_args)
            if not preflight.valid:
                raise RuntimeError(f'Local execution preflight failed: {preflight.summary}')

            if (self._project.np > 1 and not workspacePrepared
                    and ParallelWorkspaceService.needs_refresh()):
                res = await ParallelWorkspaceService.refresh()
                if not res.success:
                    raise RuntimeError(f"Parallel workspace preparation failed: {res.message}")

            if self._project.np > 1:
                verification = ParallelWorkspaceService.verify_workspace()
                if not verification.verified:
                    raise RuntimeError(f'Parallel workspace verification failed: {verification.message}')

            if self._project.np > 1:
                WorkflowStateService.set_run_state(RunState.PARALLEL_RUNNING)
            else:
                WorkflowStateService.set_run_state(RunState.SERIAL_RUNNING)

            stdout = open(self._path / STDOUT_FILE_NAME, 'w', encoding="utf-8")
            stderr = open(self._path / STDERR_FILE_NAME, 'w', encoding="utf-8")
            batch_decomposition = "reused" if workspacePrepared and self._project.np > 1 else (
                "rebuilt" if self._project.np > 1 else "serial")
            stdout.write(
                f"mode=GENERATE_AND_RUN ranks={self._project.np} env=batch "
                f"decomposition={batch_decomposition}\n")
            stdout.flush()

            try:
                self._process = await runParallelUtility(solver_cmd, parallel=parallel.getEnvironment(), cwd=self._path,
                                                         stdout=stdout, stderr=stderr)
                try:
                    ps = psutil.Process(self._process.pid)
                    self._trackedProcess = await makeSolverProcessAsync(
                        self._process.pid, ps.create_time(), self._path)
                except Exception:
                    logger.warning('Could not create tracked batch solver process', exc_info=True)
                self._setStatus(SolverStatus.RUNNING)
                returncode = await self._process.wait()
                self._process = None
                self._trackedProcess = None
            finally:
                stdout.close()
                stderr.close()

            run_failed = returncode != 0
            if not run_failed:
                for log_file in (self._path / STDOUT_FILE_NAME, self._path / STDERR_FILE_NAME):
                    if _log_tail_has_failure(log_file):
                        run_failed = True
                        break

            self._setStatus(SolverStatus.ERROR if run_failed else SolverStatus.ENDED)
            # Completion state + evidence are owned by the facade (C-3/C-4).
            return not run_failed
        except Exception as e:
            self._setStatus(SolverStatus.ERROR)
            WorkflowStateService.set_run_state(RunState.RUN_FAILED)
            raise e

    def kill(self):
        if self._trackedProcess:
            self._trackedProcess.kill()
        elif self._process:
            # Use kill() rather than terminate() for reliable teardown (M-4).
            self._process.kill()


# NOTE (2026-06-10): PODCase (Reduced Order Model) removed — it depended on
# BARAM/NextFOAM-only binaries (baramPODbuildROM / baramPODreconstruct) that
# do not exist in stock OpenFOAM 13. Restore from git history if ever needed.
class CaseManager(QObject):
    progress = Signal(str)
    caseLoaded = Signal(str)
    caseCleared = Signal()
    batchCleared = Signal()
    resultCleared = Signal()
    # Process lifecycle completion (exit_ok). The WorkflowAPIFacade subscribes
    # and performs the run-state transition + evidence generation (C-3).
    process_ended = Signal(bool)

    def __new__(cls, *args, **kwargs):
        with _mutex:
            if not hasattr(cls, '_instance'):
                cls._instance = super(CaseManager, cls).__new__(cls, *args, **kwargs)

        return cls._instance

    def __init__(self):
        with _mutex:
            if hasattr(self, '_initialized'):
                return
            else:
                self._initialized = True

        super().__init__()

        self._project = None
        self._caseName = None

        self._liveCase = None
        self._currentCase: Case = None

        self._generator = None
        self._batchProcess = None
        self._batchRunning = False
        self._batchStop = False

    def currentCaseName(self):
        return self._currentCase.name if self._currentCase else None

    def liveCase(self):
        return self._liveCase

    def load(self, liveCase: LiveCase):
        self._project = Project.instance()
        self._liveCase = liveCase
        liveCase.load()
        liveCase.loadStatus()
        liveCase.progress.connect(self.progress)
        # Bridge the live case's completion signal up to the manager so the
        # facade (subscribed to CaseManager.process_ended) handles completion.
        try:
            liveCase.process_ended.connect(self.process_ended)
        except (RuntimeError, TypeError) as e:
            logger.debug("Could not bridge live case completion signal: %s", e)
        self._setCurrentCase(liveCase)

    def setProcess(self, process):
        """Called by the WorkflowAPIFacade after a successful low-level launch.
        Attaches the process to the live case and starts monitoring only."""
        if self._liveCase is None:
            raise RuntimeError("No live case loaded to attach the solver process to.")
        self._liveCase._setProcess(process)

    async def batchRunOne(self, case):
        """Run a single scheduled batch case to completion. Used by
        WorkflowAPIFacade.run_batch (C-4). Completion is routed to the facade
        through process_ended; this method does not call workflow services."""
        self._batchRunning = True
        try:
            ok = await self.loadBatchCase(case).run(
                skipCaseGeneration=True, workspacePrepared=True)
            self.process_ended.emit(bool(ok))
        finally:
            self._batchRunning = False

    def clear(self):
        if self._liveCase:
            self._liveCase.close()

        self._project = None
        self._caseName = None

    async def loadLiveCase(self):
        if not self._currentCase.isLive():
            self._loadCase(self._liveCase)

            # W1-B: the switch must finish (cache dropped, orphaned VTK job
            # drained) before the reader is set up on the new root.
            from foamflow.services.results.results_service import ResultsService
            await ResultsService.instance().ainvalidate('live case loaded', 'LAYOUT')
            async with OpenFOAMReader() as reader:
                await reader.setupReader()

            await GraphicsDB().updatePolyMeshAll()

        return self._currentCase

    def loadBatchCase(self, case):
        if self._currentCase.name != case.name:
            self._loadCase(case)
            # "OpenFOAMReader.setupReader" and "ScaffoldDB().refreshAllScaffolds" in "loadLiveCase"
            # is handled in a function calling "loadBatchCase" because of "batchRun".
            # We don't need to update Graphics reports whenever a batch case is loaded during batchRun.

        return self._currentCase

    def isRunning(self):
        return self._currentCase.status() == SolverStatus.RUNNING

    def isEnded(self):
        return self._currentCase.status() == SolverStatus.ENDED or self._currentCase.status() == SolverStatus.ERROR

    def isActive(self):
        return self._currentCase.status() == SolverStatus.WAITING or self._currentCase.status() == SolverStatus.RUNNING

    def status(self):
        return self._currentCase.status()

    def isBatchRunning(self):
        return self._batchRunning and self.isRunning()

    def liveProcess(self):
        return self._liveCase.process()

    async def batchRun(self, cases):
        self._batchStop = False
        self._batchRunning = True
        for case in cases:
            await self.loadBatchCase(case).run()

            if self._batchStop:
                break

        self._batchRunning = False

        from foamflow.services.results.results_service import ResultsService
        await ResultsService.instance().ainvalidate('batch run finished', 'LAYOUT')  # W1-B
        async with OpenFOAMReader() as reader:
            await reader.setupReader()

        await GraphicsDB().updatePolyMeshAll()

    # NOTE (2026-06-10): pod* (Reduced Order Model) methods removed together
    # with PODCase — see note above class CaseManager.

    async def initialize(self):
        case = await self.loadLiveCase()
        await case.initialize()

    def latestTimeToZero(self):
        history = FileSystem.latestTimeToZero()
        self.resultCleared.emit()
        return history

    def kill(self):
        if self._currentCase:
            self._currentCase.kill()

    def cancel(self):
        if self._currentCase:
            self._currentCase.cancel()

    def stopBatchRun(self):
        self._batchStop = True
        self.cancel()

    def resetBatchStop(self):
        self._batchStop = False

    def isBatchStopRequested(self):
        return self._batchStop

    def clearCases(self):
        # rmtree(self._batchRoot())

        self._liveCase.clear()
        self._liveCase.load()

        self.caseCleared.emit()
        self._project.clearBatchStatuses()
        self.batchCleared.emit()

    def deleteCalculationResults(self):
        rmtree(self._batchRoot())
        FileSystem.deleteCalculationResults()

        self.caseCleared.emit()
        self._project.clearBatchStatuses()
        self.batchCleared.emit()

    def invalidCaseNames(self, validCases):
        """The batch case folders removeInvalidCases would delete for *validCases*
        (none for an empty list, FF-0270), sorted."""
        if not validCases or not self._batchRoot().exists():
            return []
        return sorted(d.name for d in self._batchRoot().iterdir() if d.name not in validCases)

    def removeInvalidCases(self, validCases):
        # FF-0270: an empty list deletes nothing (it used to delete every batch case folder)
        for name in self.invalidCaseNames(validCases):
            rmtree(self._batchRoot() / name)

    def removeCase(self, name):
        rmtree(self._batchPath(name), ignore_errors=True)

    def _setCurrentCase(self, case):
        self._currentCase = case
        self.caseLoaded.emit(case.name)

    def _batchRoot(self):
        return self._project.path / BATCH_DIRECTORY_NAME

    def _batchPath(self, name):
        return self._batchRoot() / name

    def _loadCase(self, case: Case):
        self._currentCase.close()
        case.load()
        self._setCurrentCase(case)


# MONa (APP_API_RUN_MONITORING_AUDIT_2026-11-18 section 4): the exit code was
# reduced to "failed or not" by _scanLogsForFailure and lost when the facade
# removed the sidecars. Keep it: on the case object (``lastExitCode``) and in
# ``<case>/.foamflow_solver.last_exit_code``, which the sidecar cleanup leaves
# alone, so monitoring.failure.get reads it from the case folder, no window needed.
SOLVER_LAST_EXIT_FILE = '.foamflow_solver.last_exit_code'
Case.lastExitCode = None


def _keepExitCode(case, code: int) -> int:
    case.lastExitCode = code
    try:
        if case.path is not None:
            (case.path / SOLVER_LAST_EXIT_FILE).write_text(str(code) + chr(10), encoding='utf-8')
    except OSError:
        logger.warning('Could not keep the solver exit code in %s', case.path, exc_info=True)
    return code


# --------------------------------------------------------------------------- staged runs
# services/staged_run.py: a staged run ends for the case when its results are back. The copy runs in the
# worker thread that reads the logs at the end of a run, so the window stays usable and the run is shown as
# ended only afterwards. A batch case waits for it the same way (the process it waits on).
from foamflow.services import staged_run  # noqa: E402

runParallelUtility = staged_run.runBatchSolver     # BatchCase.run; in place it is foamflow_core.run's own

_scanLogsInPlace = LiveCase._scanLogsForFailure


def _scanLogsAfterCopyBack(self) -> bool:
    staged_run.finish(self._path)
    return _scanLogsInPlace(self)


_scanLogsAfterCopyBack.__doc__ = _scanLogsInPlace.__doc__
_scanLogsAfterCopyBack.__wrapped__ = _scanLogsInPlace
LiveCase._scanLogsForFailure = _scanLogsAfterCopyBack

_loadStatusInPlace = LiveCase.loadStatus


def _loadStatusWithStaged(self):
    """The run ended while FoamFlow was closed: its results are copied back now."""
    _loadStatusInPlace(self)
    if self._process is None and staged_run.record(self._path) is not None:
        tasks.spawn(_resultsAfterReopen(self), owner=tasks.PROJECT, name='staged results copy back')


async def _resultsAfterReopen(case):
    if await asyncio.to_thread(staged_run.finish, case._path) or case._process is not None:
        return
    if FileSystem.hasCalculationResults():
        from foamflow.services.results.results_service import ResultsService
        await ResultsService.instance().ainvalidate('staged results copied back', 'LAYOUT')
        case._setStatus(SolverStatus.ENDED)


_loadStatusWithStaged.__wrapped__ = _loadStatusInPlace
LiveCase.loadStatus = _loadStatusWithStaged
