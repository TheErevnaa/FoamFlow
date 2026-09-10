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
                           timeout=5)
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
                             creationflags=creationflags,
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
                                 creationflags=cflags,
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
            creationflags=cflags, startupinfo=sinfo,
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
                                                    creationflags=local_creationflags,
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
                creationflags=cflags,
                startupinfo=sinfo,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
        else:
            resolved = _resolve_solver_args(self._program, self._args)
            if self._parallel is None:
                self._proc = await asyncio.create_subprocess_exec(OPENFOAM/'bin'/resolved[0], *resolved[1:],
                                                                  env=ENV, cwd=self._cwd,
                                                                  creationflags=cflags,
                                                                  startupinfo=sinfo,
                                                                  stdout=asyncio.subprocess.PIPE,
                                                                  stderr=asyncio.subprocess.PIPE)
            elif self._parallel.np() <= 1:
                self._proc = await asyncio.create_subprocess_exec(
                    OPENFOAM/'bin'/resolved[0], *resolved[1:], env=ENV, cwd=self._cwd,
                    creationflags=cflags, startupinfo=sinfo,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            else:
                self._proc = await asyncio.create_subprocess_exec(
                    *self._parallel.makeCommand(OPENFOAM / 'bin' / resolved[0], *resolved[1:], cwd=self._cwd, options=MPI_OPTIONS),
                    env=ENV, cwd=self._cwd, creationflags=cflags, startupinfo=sinfo, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)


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
            creationflags=cflags, startupinfo=sinfo,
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
            *command, env=ENV, cwd=cwd, creationflags=local_creationflags,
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
            solver_module = findSolver().solver_module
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
            # Native Executor
            cmd = executor.build_terminal_command(cwd)
            if platform.system() == 'Windows':
                proc = await asyncio.create_subprocess_exec('powershell.exe', '-NoExit', '-Command', f'source {executor._config.bashrc}')
                await _wait_terminal_process(proc, 'PowerShell terminal')
            elif platform.system() == 'Darwin':
                env = os.environ.copy()
                env.pop('PS1', None)
                envExports = f"export PATH=/opt/homebrew/bin:$PATH && source {executor._config.bashrc}"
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
                    ['gnome-terminal', '--', '/bin/bash', '-c', f'source {executor._config.bashrc} && cd {cwd} && exec /bin/bash'],
                    ['konsole', '-e', '/bin/bash', '-c', f'source {executor._config.bashrc} && cd {cwd} && exec /bin/bash'],
                    ['xfce4-terminal', '-e', f'bash -c "source {executor._config.bashrc} && cd {cwd} && exec bash"'],
                    ['xterm', '-e', '/bin/bash', '-c', f'source {executor._config.bashrc} && cd {cwd} && exec /bin/bash']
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
