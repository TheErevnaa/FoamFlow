#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import logging
import os
import platform
import shlex
import subprocess

from pathlib import Path
from typing import TYPE_CHECKING, Union

import psutil

from foamflow_core.mpi import ParallelEnvironment

if TYPE_CHECKING:
    from foamflow.openfoam.capability_registry import SolverCommand

from foamflow_core.app_path import APP_PATH
from foamflow_core.process import RunSubprocess

logger = logging.getLogger(__name__)

# Solver Directory Structure
#
# solvers/
#     mingw64/ : mingw64 library, only on Windows
#         bin/
#         lib/
#     openfoam/
#         bin/ : solvers reside here
#         lib/
#         lib/sys-openmpi
#         lib/dummy
#         etc/ : OpenFOAM system 'etc'
#         tlib/ : Third-Party Library, only for Linux and macOS



# MPICMD = 'mpirun'

OPENFOAM = APP_PATH / 'solvers' / 'openfoam'

creationflags = 0
startupinfo = None

STDOUT_FILE_NAME = 'stdout.log'
STDERR_FILE_NAME = 'stderr.log'

WM_PROJECT_DIR = str(OPENFOAM)

if platform.system() == 'Windows':
    # MPICMD = 'mpiexec'
    MINGW = APP_PATH / 'solvers' / 'mingw64'
    library = str(OPENFOAM/'lib') + os.pathsep \
              + str(OPENFOAM/'lib'/'msmpi') + os.pathsep \
              + str(MINGW/'bin') + os.pathsep \
              + str(MINGW/'lib')
    creationflags = (
            subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NO_WINDOW
            | subprocess.CREATE_NEW_PROCESS_GROUP
    )
    startupinfo = subprocess.STARTUPINFO(
        dwFlags=subprocess.STARTF_USESHOWWINDOW,
        wShowWindow=subprocess.SW_HIDE
    )

    PATH = library + os.pathsep + os.environ['PATH']

    ENV = os.environ.copy()
    ENV.update({
        'WM_PROJECT_DIR': WM_PROJECT_DIR,
        'PATH': PATH
    })

    MPI_OPTIONS = ['-env', 'WM_PROJECT_DIR', WM_PROJECT_DIR, '-env', 'PATH', PATH]
else:
    library = str(OPENFOAM/'lib') + os.pathsep \
              + str(OPENFOAM/'lib'/'sys-openmpi') + os.pathsep \
              + str(OPENFOAM/'lib'/'dummy') + os.pathsep \
              + str(OPENFOAM/'tlib')

    if platform.system() == 'Darwin':
        library += os.pathsep + '/opt/homebrew/lib'
        library = str(APP_PATH) + os.pathsep + library  # APP_PATH should be at the front to get priority

    if platform.system() == 'Darwin':
        LIBRARY_PATH_NAME = 'DYLD_LIBRARY_PATH'
    else:
        LIBRARY_PATH_NAME = 'LD_LIBRARY_PATH'

    if LIBRARY_PATH_NAME not in os.environ:
        os.environ[LIBRARY_PATH_NAME] = ''

    LIBRARY_PATH = library + os.pathsep + os.environ[LIBRARY_PATH_NAME]

    ENV = os.environ.copy()
    ENV.update({
        'WM_PROJECT_DIR': WM_PROJECT_DIR,
        LIBRARY_PATH_NAME: LIBRARY_PATH
    })

    if platform.system() == 'Darwin':
        PATH = '/opt/homebrew/bin' + os.pathsep + os.environ['PATH']
        ENV.update({
            'PATH': PATH,
            'DYLD_FALLBACK_LIBRARY_PATH': LIBRARY_PATH,  # To find libraries for function objects
            'FOAM_LD_LIBRARY_PATH': library
        })

    MPI_OPTIONS = ['-x', 'WM_PROJECT_DIR', '-x', LIBRARY_PATH_NAME]


SOLVER_PID_FILE = '.foamflow_solver.pid'
SOLVER_EXIT_FILE = '.foamflow_solver.exit_code'


def read_inner_solver_pid(case_path: Path, timeout: float = 5.0):
    """Poll the WSL PID sidecar file for the inner solver PID.

    The WSL bash wrapper writes the inner solver PID to
    `<case>/.foamflow_solver.pid` immediately after launch. Returns the PID as
    an int, or None if it does not appear within `timeout` seconds (4.2)."""
    import time as _time
    pid_path = Path(case_path) / SOLVER_PID_FILE
    deadline = _time.time() + timeout
    while _time.time() < deadline:
        try:
            if pid_path.is_file():
                text = pid_path.read_text(encoding='utf-8', errors='ignore').strip()
                if text:
                    return int(text)
        except (ValueError, OSError):
            pass
        _time.sleep(0.1)
    return None


def cleanup_solver_pid_files(case_path: Path):
    """Remove the WSL PID/exit-code sidecar files on process end (4.4)."""
    for name in (SOLVER_PID_FILE, SOLVER_EXIT_FILE):
        try:
            p = Path(case_path) / name
            if p.is_file():
                p.unlink()
        except OSError:
            pass


def reap_orphan_solver(case_path: Path):
    """Kill a solver orphaned by a previous, abnormally-terminated launch.

    If `wsl.exe` is force-killed (or the host dies) after the bash wrapper has
    written `.foamflow_solver.pid` but before its `wait`, the inner Linux solver
    keeps running inside WSL. Calling this before a new launch kills that stale
    inner PID (if still alive) and clears the sidecar files so the new run starts
    clean. Best-effort and bounded; mirrors the inner-PID cleanup used by config
    validation (R6.2 WSL PID). No-op for native/container backends, which do not
    write the sidecar.
    """
    try:
        if get_solver_backend() != 'openfoam_v13':
            return
        from foamflow_core.environment_manager import EnvironmentManager, WSLExecutor
        executor = EnvironmentManager.instance().get_executor()
        if not isinstance(executor, WSLExecutor):
            return
        inner_pid = read_inner_solver_pid(case_path, timeout=0.5)
        if inner_pid:
            prefix = ['wsl.exe']
            if getattr(executor._config, 'wsl_distro', ''):
                prefix += ['-d', executor._config.wsl_distro]
            subprocess.run(prefix + [
                               'bash', '-c',
                               f'kill -TERM -- -{inner_pid} 2>/dev/null || true; '
                               f'sleep 1; kill -KILL -- -{inner_pid} 2>/dev/null || true'
                           ],
                           stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=5, **no_window_kwargs())
            logger.warning("Reaped orphan WSL solver PID %s before new launch", inner_pid)
        cleanup_solver_pid_files(case_path)
    except Exception as e:
        # Never block a launch on reaper failure.
        logger.warning("Orphan-solver reap failed (continuing to launch): %s", e)


def get_solver_backend() -> str:
    """Return the active solver backend as a string.

    Delegates to the canonical source of truth in
    ``foamflow.openfoam.backend.get_backend()`` so that there is only one
    place where the active backend is determined.  Falls back to the legacy
    AppSettings look-up when the backend module is not importable (e.g.
    during baramMesh-only startup).
    """
    # --- Primary: canonical backend module (single source of truth) ---
    try:
        from foamflow.openfoam.backend import get_backend
        return get_backend().value  # OpenFoamBackend enum -> str
    except ImportError:
        pass

    # --- Fallback: legacy AppSettings paths ---
    try:
        from foamflow.coredb.app_settings import AppSettings
        return AppSettings.getSolverBackend()
    except ImportError:
        try:
            from baramMesh.settings.app_settings import AppSettings
            if hasattr(AppSettings, 'getSolverBackend'):
                return AppSettings.getSolverBackend()
        except Exception:
            pass
    return 'openfoam_v13'  # Default for FoamSolve/v13


def _resolve_solver_args(program_or_solver, args) -> list:
    if isinstance(program_or_solver, str):
        if program_or_solver == 'foamRun':
            try:
                from foamflow.openfoam.solver import findSolver
                resolved = findSolver()
                if resolved.executable == 'foamRun':
                    program_or_solver = resolved
            except Exception:
                pass

    if isinstance(program_or_solver, str):
        return [program_or_solver] + list(args)
    else:
        # SolverCommand
        return [program_or_solver.executable] + list(program_or_solver.command_args()) + list(args)



def openSolverProcess(cmd, casePath):
    stdout = open(casePath / STDOUT_FILE_NAME, 'w')
    stderr = open(casePath / STDERR_FILE_NAME, 'w')

    try:
        p = subprocess.Popen(cmd,
                             env=ENV, cwd=casePath,
                             stdout=stdout, stderr=stderr,
                             creationflags=no_window_flags(creationflags),
                             startupinfo=startupinfo)
    finally:
        stdout.close()
        stderr.close()

    return p


def launchSolverOnWindow(solver: str, casePath: Path, parallel: ParallelEnvironment) -> (int, float):
    process = openSolverProcess(
        parallel.makeCommand(OPENFOAM / 'bin' / solver, cwd=casePath, options=MPI_OPTIONS), casePath)

    ps = psutil.Process(pid=process.pid)
    return ps.pid, ps.create_time()


def launchSolverOnLinux(solver: str, casePath: Path, uuid, parallel: ParallelEnvironment) -> (int, float):
    args = [OPENFOAM/'bin'/'baramd', '-project', uuid, '-cmdline']
    args.extend(parallel.makeCommand(OPENFOAM / 'bin' / solver, cwd=casePath, options=MPI_OPTIONS))

    process = openSolverProcess(args, casePath)
    process.wait()

    processes = [p for p in psutil.process_iter(['pid', 'cmdline', 'create_time'])
                 if (p.info['cmdline'] is not None) and (uuid in p.info['cmdline'])]
    if processes:
        ps = max(processes, key=lambda p: p.create_time())
        return ps.pid, ps.create_time()

    return None


def launchSolver(solver: Union[str, 'SolverCommand'], casePath: Path, uuid,
                 parallel: ParallelEnvironment, log_header: str = '') -> (int, float):
    """Launch solver

    `solver` may be a bare program name (str) or a SolverCommand object. The
    object form is the v13 path: _resolve_solver_args() expands it to
    `[executable] + command_args()`, where command_args() appends
    `-solver <module>`. Passing `.executable` alone would drop that argument
    (see C-5), so callers must pass the SolverCommand object.

    Blocking (orphan reap via wsl.exe, PID-file poll, Popen); async callers
    run it with asyncio.to_thread (STB-16).  It touches no Qt object and no
    CoreDB when given a SolverCommand and a ready ParallelEnvironment; a bare
    'foamRun' string makes _resolve_solver_args call findSolver (CoreDB), so
    a threaded caller must resolve the SolverCommand first.  The executor is
    built lazily from AppSettings: a threaded caller builds it beforehand.

    Launch solver in case folder
    Solver runs by mpirun/mpiexec by default

    Solver standard output file
        casePath/stdout.log
    Solver standard error file
        casePath/stderr.log

    Args:
        solver: solver name
        casePath: case folder absolute path
        uuid: UUID for the process
        parallel: Parallel Environment

    Returns:
        pid: process id of mpirun/mpiexec
        create_time: process creation time
    """
    if not isinstance(casePath, Path) or not casePath.is_absolute():
        raise AssertionError

    if get_solver_backend() == 'openfoam_v13':
        # Clear any solver orphaned by a previous abnormally-terminated run
        # before starting a new one (WSL only; no-op otherwise).
        reap_orphan_solver(casePath)

        from foamflow_core.environment_manager import EnvironmentManager
        em = EnvironmentManager.instance()
        executor = em.get_executor()

        np = parallel.np()
        solver_args = _resolve_solver_args(solver, [])
        if np > 1:
            cmd = executor.build_parallel_command(solver_args, casePath, np)
        else:
            cmd = executor.build_solver_command(solver_args, casePath)

        stdout = open(casePath / STDOUT_FILE_NAME, 'w')
        stderr = open(casePath / STDERR_FILE_NAME, 'w')
        if log_header:
            stdout.write(str(log_header).rstrip() + '\n')
            stdout.flush()

        # Map creation flags and startupinfo for Windows
        cflags = creationflags
        sinfo = startupinfo
        if platform.system() == 'Windows':
            # For WSL-backed OpenFOAM runs, DETACHED_PROCESS can let wsl.exe
            # allocate/report through a separate console instead of the
            # stdout/stderr files tailed by the GUI console. Keep the process
            # hidden, but do not detach it from our redirected handles.
            cflags = (
                subprocess.CREATE_NO_WINDOW
                | subprocess.CREATE_NEW_PROCESS_GROUP
            )
            sinfo = subprocess.STARTUPINFO(
                dwFlags=subprocess.STARTF_USESHOWWINDOW,
                wShowWindow=subprocess.SW_HIDE
            )

        try:
            popen_options = {}
            if platform.system() != 'Windows':
                # Make the wrapper the leader of a local process group so a
                # cancellation can terminate mpirun and every solver rank.
                popen_options['start_new_session'] = True
            p = subprocess.Popen(cmd, env=executor.get_env(), cwd=casePath,
                                 stdout=stdout, stderr=stderr,
                                 creationflags=no_window_flags(cflags),
                                 startupinfo=sinfo, **popen_options)
        finally:
            stdout.close()
            stderr.close()

        ps = psutil.Process(pid=p.pid)
        return ps.pid, ps.create_time()
    else:
        if platform.system() == 'Windows':
            return launchSolverOnWindow(solver, casePath, parallel)
        else:
            return launchSolverOnLinux(solver, casePath, uuid, parallel)


async def runUtility(program: str, *args, cwd=None, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL):
    if get_solver_backend() == 'openfoam_v13':
        from foamflow_core.environment_manager import EnvironmentManager
        em = EnvironmentManager.instance()
        executor = em.get_executor()

        resolved = _resolve_solver_args(program, args)
        cmd = executor.build_utility_command(resolved[0], resolved[1:], cwd or Path.cwd())

        cflags = creationflags
        sinfo = startupinfo
        if platform.system() == 'Windows':
            cflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            sinfo = subprocess.STARTUPINFO(
                dwFlags=subprocess.STARTF_USESHOWWINDOW,
                wShowWindow=subprocess.SW_HIDE
            )

        process_options = {}
        if platform.system() != 'Windows':
            process_options['start_new_session'] = True
        proc = await asyncio.create_subprocess_exec(
            *cmd, env=executor.get_env(), cwd=cwd,
            creationflags=no_window_flags(cflags), startupinfo=sinfo,
            stdout=stdout, stderr=stderr, **process_options
        )
        return proc
    else:
        # Use local copies to avoid mutating the module-level values (T7)
        local_creationflags = creationflags
        local_startupinfo = startupinfo
        if platform.system() == 'Windows':
            local_creationflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            local_startupinfo = subprocess.STARTUPINFO(
                dwFlags=subprocess.STARTF_USESHOWWINDOW,
                wShowWindow=subprocess.SW_HIDE
            )

        resolved = _resolve_solver_args(program, args)
        proc = await asyncio.create_subprocess_exec(OPENFOAM/'bin'/resolved[0], *resolved[1:],
                                                    env=ENV, cwd=cwd,
                                                    creationflags=no_window_flags(local_creationflags),
                                                    startupinfo=local_startupinfo,
                                                    stdout=stdout,
                                                    stderr=stderr)
        return proc


class RunUtility(RunSubprocess):
    def __init__(self, program: str, *args, cwd: Path = None, useVenv=True, parallel: ParallelEnvironment = None):
        super().__init__(program, *args, cwd=cwd, useVenv=useVenv)
        self._parallel = parallel

    async def start(self):
        cflags = creationflags
        sinfo = startupinfo

        if platform.system() == 'Windows':
            cflags = subprocess.CREATE_NO_WINDOW
            sinfo = subprocess.STARTUPINFO(
                dwFlags=subprocess.STARTF_USESHOWWINDOW,
                wShowWindow=subprocess.SW_HIDE
            )

        if get_solver_backend() == 'openfoam_v13':
            from foamflow_core.environment_manager import EnvironmentManager
            em = EnvironmentManager.instance()
            executor = em.get_executor()

            resolved = _resolve_solver_args(self._program, self._args)
            if self._parallel is None:
                cmd = executor.build_utility_command(resolved[0], resolved[1:], self._cwd or Path.cwd())
            elif self._parallel.np() <= 1:
                cmd = executor.build_utility_command(resolved[0], resolved[1:], self._cwd or Path.cwd())
            else:
                cmd = executor.build_parallel_command(resolved, self._cwd or Path.cwd(), self._parallel.np())

            self._proc = await asyncio.create_subprocess_exec(
                *cmd,
                env=executor.get_env(),
                cwd=self._cwd,
                creationflags=no_window_flags(cflags),
                startupinfo=sinfo,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
        else:
            resolved = _resolve_solver_args(self._program, self._args)
            if self._parallel is None:
                self._proc = await asyncio.create_subprocess_exec(OPENFOAM/'bin'/resolved[0], *resolved[1:],
                                                                  env=ENV, cwd=self._cwd,
                                                                  creationflags=no_window_flags(cflags),
                                                                  startupinfo=sinfo,
                                                                  stdout=asyncio.subprocess.PIPE,
                                                                  stderr=asyncio.subprocess.PIPE)
            elif self._parallel.np() <= 1:
                self._proc = await asyncio.create_subprocess_exec(
                    OPENFOAM/'bin'/resolved[0], *resolved[1:], env=ENV, cwd=self._cwd,
                    creationflags=no_window_flags(cflags), startupinfo=sinfo,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            else:
                self._proc = await asyncio.create_subprocess_exec(
                    *self._parallel.makeCommand(OPENFOAM / 'bin' / resolved[0], *resolved[1:], cwd=self._cwd, options=MPI_OPTIONS),
                    env=ENV, cwd=self._cwd, creationflags=no_window_flags(cflags), startupinfo=sinfo, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)


async def runParallelUtility(program: str, *args, parallel: ParallelEnvironment, cwd: Path = None,
                             stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL):
    if get_solver_backend() == 'openfoam_v13':
        from foamflow_core.environment_manager import EnvironmentManager
        em = EnvironmentManager.instance()
        executor = em.get_executor()

        resolved = _resolve_solver_args(program, args)
        if parallel.np() > 1:
            cmd = executor.build_parallel_command(resolved, cwd or Path.cwd(), parallel.np())
        else:
            cmd = executor.build_utility_command(resolved[0], resolved[1:], cwd or Path.cwd())

        cflags = creationflags
        sinfo = startupinfo
        if platform.system() == 'Windows':
            cflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            sinfo = subprocess.STARTUPINFO(
                dwFlags=subprocess.STARTF_USESHOWWINDOW,
                wShowWindow=subprocess.SW_HIDE
            )

        process_options = {}
        if platform.system() != 'Windows':
            process_options['start_new_session'] = True
        proc = await asyncio.create_subprocess_exec(
            *cmd, env=executor.get_env(), cwd=cwd,
            creationflags=no_window_flags(cflags), startupinfo=sinfo,
            stdout=stdout, stderr=stderr, **process_options
        )
        return proc
    else:
        # Use local copies to avoid mutating the module-level values (T7)
        local_creationflags = creationflags
        local_startupinfo = startupinfo
        if platform.system() == 'Windows':
            local_creationflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            local_startupinfo = subprocess.STARTUPINFO(
                dwFlags=subprocess.STARTF_USESHOWWINDOW,
                wShowWindow=subprocess.SW_HIDE
            )

        resolved = _resolve_solver_args(program, args)
        command = (
            parallel.makeCommand(OPENFOAM / 'bin' / resolved[0], *resolved[1:], cwd=cwd, options=MPI_OPTIONS)
            if parallel.np() > 1
            else [OPENFOAM / 'bin' / resolved[0], *resolved[1:]]
        )
        process_options = {}
        if platform.system() != 'Windows':
            process_options['start_new_session'] = True
        proc = await asyncio.create_subprocess_exec(
            *command, env=ENV, cwd=cwd, creationflags=no_window_flags(local_creationflags),
            startupinfo=local_startupinfo, stdout=stdout, stderr=stderr,
            **process_options)

        return proc


async def runPostProcessUtility(*args, parallel: ParallelEnvironment, cwd: Path = None,
                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL):
    """Run conventional (after-the-run) post-processing of function objects.

    Backend-aware command selection:
    - OpenFOAM Foundation v13: `foamRun` only accepts -solver/-libs, so the
      legacy `<solver> -postProcess` form fails with an invalid-option error.
      v13 replaced it with the dedicated `foamPostProcess` utility, which
      supports -solver, -dict, -time, -latestTime and -region.
    - Legacy backends: keep `<solver> -postProcess` for application solvers.

    *args are the post-processing options, e.g. ('-latestTime', '-dict', path).
    """
    if get_solver_backend() == 'openfoam_v13':
        solver_module = None
        try:
            from foamflow.openfoam.solver import findSolver
            solver_module = _regionSolverModule(args) or findSolver().solver_module  # a solid/film -region needs its own module (E0-S4)
        except Exception:
            pass
        pp_args = (['-solver', solver_module] if solver_module else []) + list(args)
        return await runParallelUtility('foamPostProcess', *pp_args,
                                        parallel=parallel, cwd=cwd, stdout=stdout, stderr=stderr)
    else:
        from foamflow.openfoam.solver import findSolver
        return await runParallelUtility(findSolver(), '-postProcess', *args,
                                        parallel=parallel, cwd=cwd, stdout=stdout, stderr=stderr)


def hasUtility(program: str):
    if get_solver_backend() == 'openfoam_v13':
        from foamflow_core.environment_manager import EnvironmentManager
        from foamflow_core.environment_manager import NativeExecutor, WSLExecutor
        executor = EnvironmentManager.instance().get_executor()
        if isinstance(executor, NativeExecutor):
            p = Path(executor._config.install_path) / 'bin' / program
            return p.is_file()
        elif isinstance(executor, WSLExecutor):
            return True
        return True
    else:
        return (OPENFOAM / 'bin' / program).is_file()


class OpenFOAMError(Exception):
    def __init__(self, returncode, message):
        super().__init__(returncode, message)


class RunParallelUtility(RunUtility):
    pass


async def _wait_terminal_process(process, description: str) -> None:
    returncode = await process.wait()
    if returncode not in (None, 0):
        raise RuntimeError(f"{description} exited with code {returncode}.")


async def openTerminal(cwd: Path):
    if get_solver_backend() == 'openfoam_v13':
        from foamflow_core.environment_manager import EnvironmentManager
        from foamflow_core.environment_manager import WSLExecutor, ContainerExecutor
        em = EnvironmentManager.instance()
        executor = em.get_executor()

        if isinstance(executor, WSLExecutor):
            cmd = executor.build_terminal_command(cwd)
            try:
                proc = await asyncio.create_subprocess_exec(
                    'wt.exe', *cmd
                )
                await _wait_terminal_process(proc, 'Windows Terminal')
            except FileNotFoundError:
                proc = await asyncio.create_subprocess_exec(
                    *cmd
                )
                await _wait_terminal_process(proc, 'WSL terminal')
        elif isinstance(executor, ContainerExecutor):
            cmd = executor.build_terminal_command(cwd)
            if platform.system() == 'Windows':
                try:
                    proc = await asyncio.create_subprocess_exec('wt.exe', *cmd)
                    await _wait_terminal_process(proc, 'Windows Terminal')
                except FileNotFoundError:
                    proc = await asyncio.create_subprocess_exec('cmd.exe', '/c', 'start', *cmd)
                    await _wait_terminal_process(proc, 'Container terminal')
            else:
                proc = await asyncio.create_subprocess_exec(*cmd)
                await _wait_terminal_process(proc, 'Container terminal')
        else:
            # Native Executor.  FF-0913: every platform runs the executor's own (quoted) bash command
            cmd = executor.build_terminal_command(cwd)
            if platform.system() == 'Windows':
                proc = await asyncio.create_subprocess_exec('cmd.exe', '/c', 'start', '', *cmd)  # new console runs bash, not PowerShell
                await _wait_terminal_process(proc, 'Native terminal')
            elif platform.system() == 'Darwin':
                env = os.environ.copy()
                env.pop('PS1', None)
                envExports = f"export PATH=/opt/homebrew/bin:$PATH && source {shlex.quote(executor._config.bashrc)}"
                icmd = f"cd {shlex.quote(str(cwd))} && {envExports} && clear && exec /bin/zsh"
                ecmd = icmd.replace('\\', '\\\\').replace('"', '\\"')
                script = f'''
                        tell application "Terminal"
                            activate
                            do script "{ecmd}"
                        end tell
                        '''
                proc = await asyncio.create_subprocess_exec("osascript", "-e", script, cwd=cwd)
                await _wait_terminal_process(proc, 'macOS Terminal')
            else:
                # Linux
                process = None
                terminals = [
                    ['gnome-terminal', '--', *cmd],
                    ['konsole', '-e', *cmd],
                    ['xfce4-terminal', '-e', shlex.join(cmd)],   # takes one command string
                    ['xterm', '-e', *cmd],
                ]
                for terminal in terminals:
                    try:
                        process = await asyncio.create_subprocess_exec(*terminal, cwd=cwd)
                        await _wait_terminal_process(process, terminal[0])
                        break
                    except FileNotFoundError:
                        continue
                if process is None:
                    raise RuntimeError("No suitable terminal emulator found")
    else:
        env = ENV.copy()
        env['PATH'] = env['PATH'] + os.pathsep + str(OPENFOAM/'bin')

        if 'VIRTUAL_ENV' in env:
            vpath = env['VIRTUAL_ENV']
            paths = env['PATH'].split(os.pathsep)
            env['PATH'] = os.pathsep.join([p for p in paths if not p.startswith(vpath)])

        vvars = ['VIRTUAL_ENV', 'PYTHONHOME', 'CONDA_PREFIX', 'CONDA_DEFAULT_ENV']
        for var in vvars:
            env.pop(var, None)

        system = platform.system()

        if system == "Windows":
            env.pop('PROMPT', None)

            try:
                # Windows Terminal
                process = await asyncio.create_subprocess_exec("wt.exe", "--inheritEnvironment", "-d", str(cwd), env=env, cwd=cwd)
            except FileNotFoundError:
                # Fallback to PowerShell
                process = await asyncio.create_subprocess_exec("powershell.exe", env=env, cwd=cwd)

            await _wait_terminal_process(process, 'Windows terminal')

        elif system == "Darwin":  # macOS
            env.pop('PS1', None)

            envExports = " ".join([f"export {k}={shlex.quote(v)}" for k, v in env.items()])

            icmd = f"cd {shlex.quote(str(cwd))} && {envExports} && clear && exec /bin/zsh --no-rcs"

            ecmd = icmd.replace('\\', '\\\\').replace('"', '\\"')

            script = f'''
                    tell application "Terminal"
                        activate
                        do script "{ecmd}"
                    end tell
                    '''

            process = await asyncio.create_subprocess_exec(
                "osascript",
                "-e", script,
                cwd=cwd
            )
            await _wait_terminal_process(process, 'macOS Terminal')

        elif system == "Linux":
            env.pop('PS1', None)

            process = None
            terminals = [
                    ['gnome-terminal', '--', '/bin/bash', '--norc'],
                    ['konsole', '-e', '/bin/bash', '--norc'],
                    ['xfce4-terminal', '-e', '/bin/bash --norc'],
                    ['xterm', '-e', '/bin/bash', '--norc']]
            for terminal in terminals:
                try:
                    process = await asyncio.create_subprocess_exec(*terminal, env=env, cwd=cwd)
                    await _wait_terminal_process(process, terminal[0])
                    break
                except FileNotFoundError:
                    continue

            if process is None:
                raise RuntimeError("No suitable terminal emulator found")

        else:
            raise OSError(f"Unsupported operating system: {system}")


def _regionSolverModule(args):
    """The `-solver` for a `-region` that is not the case's fluid module.

    foamMultiRun's regionSolvers gives solid regions `solid` and the film region
    `film` (control_dict.py). foamPostProcess with the case's fluid module on a
    solid region stops at `Unknown type heSolidThermo`. Fluid regions keep
    findSolver's module, which may be more specific than `fluid`.
    """
    args = [str(a) for a in args]
    if '-region' not in args or args.index('-region') + 1 >= len(args):
        return None
    rname = args[args.index('-region') + 1]
    try:
        from foamflow.coredb.region_db import RegionDB
        from foamflow.coredb.models_db import ModelsDB
        if not RegionDB.isMultiRegion():
            return None
        if ModelsDB.isFilmModelOn() and rname == ModelsDB.getFilmParams().get('filmRegionName', 'film'):
            return 'film'
        return None if RegionDB.getRegionProperties(rname).isFluid() else 'solid'
    except Exception:
        return None


# ---------------------------------------------------------------------------
# W4 REP (S-OVR): an opt-in post-processing run that READS written fields.
#
# With `-solver <module>` foamPostProcess constructs the solver module, and a
# p_rgh module (isothermalFluid without hydrostaticInitialisation) resets
# p_rgh = p - rho*gh - pRef at start-up: a report then gives the re-initialised
# p_rgh, not the field as written (A4, CAR-CMP-BUOY, 23 of 55 rows).  Without
# `-solver` foamPostProcess reads the `-fields` list plus every function
# object's own fields() from the time directories -- the values Graphics and
# Plots read.  ``readFields`` (a field-name list) selects that mode; when it is
# not passed, ``postProcessReadFields`` (a ContextVar, default None) supplies
# it, so a caller several frames up (the report runner) opts in without
# changing any intermediate signature.  None -- the default -- is the previous
# command exactly, for every other caller.
import contextvars as _contextvars  # noqa: E402

postProcessReadFields = _contextvars.ContextVar('postProcessReadFields', default=None)
_UNSET = object()
_runPostProcessUtilityWithSolver = runPostProcessUtility


def readFieldsArgs(fields) -> list:
    """The `-fields '(a b ...)'` foamPostProcess reads in place of a solver."""
    names = list(dict.fromkeys(str(f) for f in fields or () if str(f)))
    return ['-fields', '(' + ' '.join(names) + ')'] if names else []


async def runPostProcessUtility(*args, parallel: ParallelEnvironment, cwd: Path = None,
                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                                readFields=_UNSET):
    if readFields is _UNSET:
        readFields = postProcessReadFields.get()
    if readFields is None or get_solver_backend() != 'openfoam_v13':
        return await _runPostProcessUtilityWithSolver(*args, parallel=parallel, cwd=cwd,
                                                      stdout=stdout, stderr=stderr)
    return await runParallelUtility('foamPostProcess', *(readFieldsArgs(readFields) + list(args)),
                                    parallel=parallel, cwd=cwd, stdout=stdout, stderr=stderr)


runPostProcessUtility.__doc__ = (_runPostProcessUtilityWithSolver.__doc__ or '') + """
    ``readFields`` (W4 REP): a list of field names runs foamPostProcess WITHOUT
    `-solver`, reading those fields (and each function object's fields()) as
    written.  Not passed: ``postProcessReadFields`` decides; None keeps -solver.
    """


# ---------------------------------------------------------------------------
# FF-0794 (tail; the lines above are register-cited).  A runtime that cannot be
# started (CreateProcess / exec raising OSError: no wsl.exe, a moved native
# install, a container tool missing) is refused with the runtime's name and the
# place to fix it, not the raw "[WinError 2] The system cannot find the file
# specified".  runUtility and runParallelUtility are the one spawn of every
# post-processing path (collateral fields, oil flow, Quantities, mesh-quality
# fields, standalone foamPostProcess), so both are wrapped here; every caller
# looks the names up in this module at call time or after this module loaded.
class RuntimeNotStarted(OSError):
    """The OpenFOAM runtime could not be started; ``str()`` is the user-facing text."""


def _runtimeDescription(program: str, args) -> str:
    """'<executor> <cmd[0]>' of the command the spawn would run."""
    try:
        resolved = _resolve_solver_args(program, args)
        if get_solver_backend() == 'openfoam_v13':
            from foamflow_core.environment_manager import EnvironmentManager
            executor = EnvironmentManager.instance().get_executor()
            name = type(executor).__name__.replace('Executor', '') or 'executor'
            cmd = executor.build_utility_command(resolved[0], resolved[1:], Path.cwd())
            return f'{name} {cmd[0]}'
        return f'native {OPENFOAM / "bin" / resolved[0]}'
    except Exception:   # noqa: BLE001 - the description never hides the refusal
        return str(program)


def runtimeNotStartedText(program: str, args=()) -> str:
    return (f'The OpenFOAM runtime ({_runtimeDescription(program, args)}) could not be started; '
            'check Preferences > OpenFOAM')


def _refusingUnstartableRuntime(spawn):
    async def wrapper(program: str, *args, **kwargs):
        try:
            return await spawn(program, *args, **kwargs)
        except RuntimeNotStarted:
            raise
        except OSError as exc:
            logger.warning('the OpenFOAM runtime could not be started for %s: %s', program, exc)
            raise RuntimeNotStarted(runtimeNotStartedText(program, args)) from exc
    wrapper.__name__ = spawn.__name__
    wrapper.__qualname__ = spawn.__qualname__
    wrapper.__doc__ = spawn.__doc__
    wrapper.__wrapped__ = spawn
    return wrapper


runUtility = _refusingUnstartableRuntime(runUtility)
runParallelUtility = _refusingUnstartableRuntime(runParallelUtility)


# ---------------------------------------------------------------------------
# AB1.C2-FIX L10 (tail; the lines above are register-cited). The film region's
# -solver is the module foamMultiRun runs there: OpenFOAM-13 registers `film`
# (applications/modules/film/film.C:35-36) and `isothermalFilm` (applications/
# modules/isothermalFilm/isothermalFilm.C:46-47) as two modules, and an isothermal
# film case runs isothermalFilm (ModelsDB.filmRegionSolverModule, FA-A46-2).
# _regionSolverModule named `film` for both, so a post-processing run on an
# isothermal film region constructed the thermal film module, which also builds
# a thermophysicalTransport model (film.C:47). Every caller looks the name up at call
# time (_runPostProcessUtilityWithSolver, report_runner), so it is rebound here.
_regionSolverModuleAnyFilm = _regionSolverModule


def _regionSolverModule(args):  # noqa: F811
    module = _regionSolverModuleAnyFilm(args)
    if module != 'film':
        return module
    try:
        from foamflow.coredb.models_db import ModelsDB
        return ModelsDB.filmRegionSolverModule()
    except Exception:   # noqa: BLE001 - keep the module named above
        return module


_regionSolverModule.__doc__ = _regionSolverModuleAnyFilm.__doc__


# ---------------------------------------------------------------------------
# AB1.C2-FIX round 3 G2 (tail; the lines above are register-cited). On a
# multi-region case the -solver of a `-region` run is the module foamMultiRun
# runs there: OpenFOAM-13 builds every region from the module regionSolvers
# names for it (applications/solvers/foamMultiRun/regionSolvers/
# regionSolvers.C:36-46, :154), and FoamFlow writes that list from
# region_solver_rule.region_solver_modules (system/control_dict.py). The rule
# above gave a fluid region the CASE module, so the compressibleVoF fluid
# region of census carrier I49 (VoFcoolingCylinder2D) was post-processed with
# `-solver fluid`, which stops at "cannot find file constant/fluid/
# physicalProperties" (a VoF region has phaseProperties and
# physicalProperties.<phase>): every collateral field of that region failed.
# The region's own module is used for every region of a multi-region case
# (fluid, multiphase, film, solid, structural); a case with no region database
# keeps the rule above.
_regionSolverModuleCaseFluid = _regionSolverModule


def _regionArg(args):
    args = [str(a) for a in args]
    if '-region' not in args or args.index('-region') + 1 >= len(args):
        return None
    return args[args.index('-region') + 1]


def _regionSolverModule(args):  # noqa: F811
    rname = _regionArg(args)
    if rname is not None:
        try:
            from foamflow.coredb.region_db import RegionDB
            if RegionDB.isMultiRegion():
                from foamflow.coredb.region_solver_rule import region_solver_module
                module = region_solver_module(rname)
                if module:
                    return str(module)
        except Exception:   # noqa: BLE001 - no region database: the rule above
            pass
    return _regionSolverModuleCaseFluid(args)


_regionSolverModule.__doc__ = _regionSolverModuleCaseFluid.__doc__


def multiRunLibraries() -> list:
    """`lib<module>.so` of every region module of a multi-region case; [] otherwise.

    foamMultiRun opens the library of every region's module before any region
    reads its fields (solver::New, src/finiteVolume/solver/solverNew.C:32, once
    per region, regionSolvers.C:154), so a region may carry a boundary condition
    that only another region's module links. foamPostProcess -solver <module>
    -region <name> opens one module (foamPostProcess.C:269-272). On census
    carrier I15 the isothermalFilm film region's T is `coupledTemperature`
    (libcoupledThermophysicalTransportModels, linked by the solid and film
    modules, not by isothermalFilm: applications/modules/*/Make/options); the
    post-processing run read it as `generic` and aborted constructing `e`.
    A -dict `libs` entry is opened when the function object list is built
    (functionObjectList.C:90-95), before the solver (foamPostProcess.C:312-316, 339).
    """
    try:
        from foamflow.coredb.region_db import RegionDB
        if not RegionDB.isMultiRegion():
            return []
        from foamflow.coredb.region_solver_rule import region_solver_modules
        modules = region_solver_modules()
    except Exception:   # noqa: BLE001 - no region database: nothing to add
        return []
    return [f'lib{m}.so' for m in dict.fromkeys(str(v) for v in modules.values() if v)]


# ---------------------------------------------------------------------------
# Host environment: the text of a runtime that could not be started names the program that looks after
# the environment instead of a preference that cannot be changed in this session.
_runtimeNotStartedTextOwn = runtimeNotStartedText


def runtimeNotStartedText(program: str, args=()) -> str:  # noqa: F811
    text = _runtimeNotStartedTextOwn(program, args)
    try:
        from foamflow_core.environment_manager import hostRepairText
        repair = hostRepairText()
    except Exception:   # noqa: BLE001 - the advice never hides the refusal
        repair = ''
    return text.replace('; check Preferences > OpenFOAM', '. ') + repair if repair else text


# ---------------------------------------------------------------------------
# D-ORPH (R11.19 r1119-a; module tail, cited lines unmoved).  Generate & Run answered RUN_COMPLETED (exit 0, no time
# step) seconds after the launch while the mpirun it started ran on to End (aeratedStirredTankMRF, sloshingTank3D).
# The sidecars of the case's previous run were still there: the wrapper writes .foamflow_solver.pid / .exit_code and
# nothing removes them when a run ends normally; reap_orphan_solver removed them only after its `wsl.exe kill` came
# back, and on a loaded WSL that call timed out (test PC log: "Orphan-solver reap failed ... timed out after 5
# seconds").  makeSolverProcessAsync then read the OLD inner PID before the new wrapper had started, and the first
# liveness check found the PID file rewritten (or the old exit file) and ended the run; the outcome read the old
# exit code 0.  Now the sidecars are always removed before a launch, and a PID file older than the launch is never
# taken for the new solver's.
_reapOrphanSolverOwn = reap_orphan_solver


def reap_orphan_solver(case_path: Path):  # noqa: F811
    try:
        _reapOrphanSolverOwn(case_path)
    finally:
        cleanup_solver_pid_files(case_path)
        for name in (SOLVER_PID_FILE, SOLVER_EXIT_FILE):
            if (Path(case_path) / name).exists():
                logger.warning('D-ORPH: the stale solver sidecar %s could not be removed before the launch',
                               Path(case_path) / name)


reap_orphan_solver.__wrapped__ = _reapOrphanSolverOwn
reap_orphan_solver.__doc__ = (_reapOrphanSolverOwn.__doc__ or '') + (
    '\n    D-ORPH: the sidecar files are removed whatever the kill did (a timed-out wsl.exe included).\n')

#: slack for the PID file's modification time against the launcher's start time (drvfs times, clock rounding)
SIDECAR_CLOCK_SLACK = 2.0
#: the launcher's state is consulted only after this wait (the former fixed 5 s sidecar wait)
SIDECAR_MIN_WAIT = 5.0
_readInnerSolverPidOwn = read_inner_solver_pid


def read_inner_solver_pid(case_path: Path, timeout: float = 5.0, not_before: float = None,  # noqa: F811
                          alive=None):
    """The inner solver PID from ``<case>/.foamflow_solver.pid`` (see the first definition), or None.

    D-ORPH: with ``not_before`` (the launcher's start time, epoch seconds) a PID file written before the launch is
    a previous run's and is not taken. With ``alive`` (a callable) the wait ends early, after SIDECAR_MIN_WAIT
    seconds (the former fixed wait), once the launcher process has ended and no fresh PID file appeared."""
    if not_before is None and alive is None:
        return _readInnerSolverPidOwn(case_path, timeout)
    import time as _time
    pid_path = Path(case_path) / SOLVER_PID_FILE
    begun = _time.time()
    deadline = begun + timeout
    while True:
        try:
            if pid_path.is_file() and (not_before is None
                                       or pid_path.stat().st_mtime >= not_before - SIDECAR_CLOCK_SLACK):
                text = pid_path.read_text(encoding='utf-8', errors='ignore').strip()
                if text:
                    return int(text)
        except (ValueError, OSError):
            pass
        if _time.time() >= deadline:
            return None
        if alive is not None and _time.time() - begun >= SIDECAR_MIN_WAIT:
            try:
                if not alive():
                    alive = None
                    deadline = min(deadline, _time.time() + 0.5)   # one last look for a file written at the end
            except Exception:   # noqa: BLE001 - an unknown answer keeps waiting
                pass
        _time.sleep(0.1)


read_inner_solver_pid.__wrapped__ = _readInnerSolverPidOwn

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_flags, no_window_kwargs  # noqa: E402
