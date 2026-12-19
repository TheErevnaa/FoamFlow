#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
import os
import platform
import signal
import subprocess
from enum import Enum, auto
from pathlib import Path

import psutil

from foamflow_core import process

logger = logging.getLogger(__name__)


class SolverStatus(Enum):
    NONE = 0
    WAITING = auto()
    RUNNING = auto()
    ENDED = auto()
    ERROR = auto()


class RunType(Enum):
    PROCESS = auto()
    JOB = auto()


class SolverProcess:
    def __init__(self, pid, startTime):
        self._pid = pid
        self._startTime = startTime

    @property
    def pid(self):
        return self._pid

    @property
    def startTime(self):
        return self._startTime

    def isRunning(self):
        return process.isRunning(self._pid, self._startTime)

    def checkRunning(self):
        """True (running), False (definitely gone) or None (could not tell).

        A3-02: callers that would end the run on False must keep it on None
        and ask again later.  A local process check always gives an answer."""
        return self.isRunning()

    def kill(self):
        if not self.isRunning():
            return

        try:
            ps = psutil.Process(self._pid)
            if ps.create_time() != self._startTime:
                return
            if platform.system() != 'Windows':
                try:
                    os.killpg(self._pid, signal.SIGTERM)
                except ProcessLookupError:
                    return
                try:
                    ps.wait(timeout=3)
                except psutil.TimeoutExpired:
                    try:
                        os.killpg(self._pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            else:
                processes = ps.children(recursive=True)
                processes.append(ps)
                for process_ in reversed(processes):
                    try:
                        process_.terminate()
                    except psutil.NoSuchProcess:
                        pass
                _, alive = psutil.wait_procs(processes, timeout=3)
                for process_ in alive:
                    try:
                        process_.kill()
                    except psutil.NoSuchProcess:
                        pass
        except psutil.NoSuchProcess:
            pass


def _no_window_kwargs() -> dict:
    if platform.system() == 'Windows':
        return {
            **no_window_kwargs(),
            'startupinfo': subprocess.STARTUPINFO(
                dwFlags=subprocess.STARTF_USESHOWWINDOW,
                wShowWindow=subprocess.SW_HIDE,
            ),
        }
    return {}


class WSLSolverProcess(SolverProcess):
    """Tracks an OpenFOAM solver running inside WSL.

    The outer process is wsl.exe (tracked by pid/startTime for liveness of the
    bridge), but the real solver runs as a separate Linux PID inside WSL.
    Killing only wsl.exe can orphan the solver, and checking only wsl.exe can
    give false negatives, so this class targets the inner Linux PID via
    'wsl.exe -d <distro> kill ...' and then tears down the outer process too.
    """

    def __init__(self, pid, startTime, inner_pid: int, distro: str = '',
                 case_path: Path = None):
        super().__init__(pid, startTime)
        self._inner_pid = int(inner_pid)
        self._distro = distro or ''
        self._case_path = Path(case_path) if case_path is not None else None

    @property
    def inner_pid(self) -> int:
        return self._inner_pid

    @property
    def distro(self) -> str:
        return self._distro

    def _wsl_prefix(self):
        cmd = ['wsl.exe']
        if self._distro:
            cmd.extend(['-d', self._distro])
        return cmd

    def isRunning(self):
        return self.checkRunning() is True

    def checkRunning(self):
        """Liveness of the inner Linux PID: True, False, or None when the check
        itself failed or timed out.

        A3-02: a slow or failed `wsl.exe kill -0` is not evidence that the
        solver ended (wsl.exe can take over 2 s to start while the machine is
        loaded).  False is returned only on a definite answer: the exit
        sidecar, a missing or different PID sidecar, or `kill -0` exiting 1
        (no such process)."""
        # Authoritative liveness check is the inner Linux PID.
        if self._case_path is None:
            return False

        try:
            from foamflow_core.run import SOLVER_EXIT_FILE, SOLVER_PID_FILE
            exit_path = self._case_path / SOLVER_EXIT_FILE
            pid_path = self._case_path / SOLVER_PID_FILE
            if exit_path.is_file():
                return False
            if not pid_path.is_file():
                return False
            if int(pid_path.read_text(encoding='utf-8', errors='ignore').strip()) != self._inner_pid:
                return False
        except (OSError, ValueError) as e:
            logger.warning(f"WSL solver sidecar liveness check failed: {e}")
            return None

        try:
            result = subprocess.run(
                self._wsl_prefix() + ['kill', '-0', str(self._inner_pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=2,
                **_no_window_kwargs(),
            )
        except subprocess.TimeoutExpired:
            logger.warning("WSL inner PID liveness check timed out for PID %s", self._inner_pid)
            return None
        except Exception as e:
            logger.error(f"WSL inner PID liveness check failed: {e}", exc_info=True)
            return None

        if result.returncode == 0:
            return True
        if result.returncode == 1:   # kill: no such process
            return False
        # Any other code is wsl.exe itself failing, not an answer from kill.
        logger.warning("WSL inner PID liveness check: wsl.exe exited %s for PID %s",
                       result.returncode, self._inner_pid)
        return None

    def kill(self):
        # 1) Terminate the inner Linux process group (mpirun + all ranks).
        try:
            subprocess.run(
                self._wsl_prefix() + [
                    'bash', '-c',
                    f'kill -TERM -- -{self._inner_pid} 2>/dev/null || true; '
                    f'sleep 1; kill -KILL -- -{self._inner_pid} 2>/dev/null || true'
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10,  # FA-A64-7: the script itself sleeps 1 s; wsl.exe can take over 2 s to start
                **_no_window_kwargs(),
            )
        except Exception as e:
            logger.error(f"Failed to kill WSL inner solver PID {self._inner_pid}: {e}")

        # 2) Tear down the outer wsl.exe bridge process even though the inner
        # liveness check now correctly reports false.
        try:
            outer = psutil.Process(self._pid)
            if outer.create_time() == self._startTime:
                outer.terminate()
                try:
                    outer.wait(timeout=2)
                except psutil.TimeoutExpired:
                    outer.kill()
        except psutil.NoSuchProcess:
            pass
        except Exception as e:
            logger.warning(f"Failed to kill outer wsl.exe bridge process: {e}")

        # 3) Clean up sidecar files.  FA-A64-7: not while the solver is still alive.
        if self.checkRunning() is True:
            raise RuntimeError(f'the solver (PID {self._inner_pid} in WSL) is still running after the kill')
        try:
            from foamflow_core.run import cleanup_solver_pid_files
            if self._case_path is not None:
                cleanup_solver_pid_files(self._case_path)
        except Exception as e:
            logger.warning(f"Failed to clean up sidecar files during kill: {e}")


def makeSolverProcess(pid, startTime, case_path: Path = None) -> SolverProcess:
    """Factory that returns a WSLSolverProcess when the active executor runs
    OpenFOAM inside WSL (so the inner PID can be tracked/killed), otherwise a
    plain SolverProcess. Falls back gracefully if the inner PID is unavailable."""
    try:
        from foamflow_core.run import get_solver_backend, read_inner_solver_pid
        if get_solver_backend() == 'openfoam_v13' and case_path is not None:
            from foamflow_core.environment_manager import EnvironmentManager, WSLExecutor
            executor = EnvironmentManager.instance().get_executor()
            if isinstance(executor, WSLExecutor):
                inner_pid = read_inner_solver_pid(case_path)
                if inner_pid:
                    distro = getattr(executor._config, 'wsl_distro', '') or ''
                    return WSLSolverProcess(pid, startTime, inner_pid, distro, case_path)
    except Exception as e:
        logger.error(f"makeSolverProcess WSL detection failed: {e}")
    return SolverProcess(pid, startTime)


# ---------------------------------------------------------------------------
# P-A5C-4 (fx2): makeSolverProcess polls the WSL PID sidecar with time.sleep for up to
# 5 s; both launch paths (WorkflowAPIFacade.run_solver, CaseManager batch run) called it
# on the GUI thread inside a coroutine, so every WSL launch froze the UI for 2.6-3.2 s.
# The async variant waits for the sidecar in a worker thread; the event loop keeps running.
async def makeSolverProcessAsync(pid, startTime, case_path: Path = None) -> SolverProcess:
    import asyncio
    try:
        from foamflow_core.run import get_solver_backend, read_inner_solver_pid
        if get_solver_backend() == 'openfoam_v13' and case_path is not None:
            from foamflow_core.environment_manager import EnvironmentManager, WSLExecutor
            executor = EnvironmentManager.instance().get_executor()
            if isinstance(executor, WSLExecutor):
                inner_pid = await asyncio.to_thread(read_inner_solver_pid, case_path)
                if inner_pid:
                    distro = getattr(executor._config, 'wsl_distro', '') or ''
                    return WSLSolverProcess(pid, startTime, inner_pid, distro, case_path)
    except Exception as e:
        logger.error(f"makeSolverProcessAsync WSL detection failed: {e}")
    return SolverProcess(pid, startTime)


# ---------------------------------------------------------------------------
# D-ORPH (R11.19 r1119-a; module tail): the inner PID is read only from a PID file written after this launch
# (foamflow_core.run.read_inner_solver_pid not_before), and the wait follows the launcher: up to
# INNER_PID_WAIT seconds while wsl.exe runs (a loaded WSL takes more than 5 s to start the wrapper; a run tracked by
# the wsl.exe PID alone cannot stop the solver ranks), ending early when wsl.exe has ended.
INNER_PID_WAIT = 30.0
_makeSolverProcessAsyncOwn = makeSolverProcessAsync


async def makeSolverProcessAsync(pid, startTime, case_path: Path = None) -> SolverProcess:  # noqa: F811
    import asyncio
    try:
        from foamflow_core.run import get_solver_backend, read_inner_solver_pid
        if get_solver_backend() == 'openfoam_v13' and case_path is not None:
            from foamflow_core.environment_manager import EnvironmentManager, WSLExecutor
            executor = EnvironmentManager.instance().get_executor()
            if isinstance(executor, WSLExecutor):
                inner_pid = await asyncio.to_thread(
                    read_inner_solver_pid, case_path, INNER_PID_WAIT, startTime,
                    lambda: process.isRunning(pid, startTime))
                if inner_pid:
                    distro = getattr(executor._config, 'wsl_distro', '') or ''
                    return WSLSolverProcess(pid, startTime, inner_pid, distro, case_path)
                logger.warning('D-ORPH: no inner solver PID file for launcher %s in %s; the run is tracked by the '
                               'launcher process', pid, case_path)
    except Exception as e:
        logger.error(f"makeSolverProcessAsync WSL detection failed: {e}")
    return SolverProcess(pid, startTime)


makeSolverProcessAsync.__wrapped__ = _makeSolverProcessAsyncOwn

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
