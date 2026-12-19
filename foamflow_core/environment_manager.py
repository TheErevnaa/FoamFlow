# -*- coding: utf-8 -*-
"""
OpenFOAM v13 Environment Manager

Provides lazy, runtime-resolved environment configuration for launching
OpenFOAM solvers and utilities across WSL, native Linux, and container backends.
"""

import asyncio, contextlib, contextvars
import logging
import os
import platform
import re
import shlex
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import psutil

from foamflow_core.path_utils import to_posix_path, to_windows_path


# Force line-buffered stdout/stderr on long-running solver runs so the GUI
# console and residual plot update live, instead of arriving in big chunks once
# the process exits. When a solver's stdout is a redirected file/pipe (not a
# TTY), libc block-buffers it; coreutils `stdbuf` overrides that. coreutils is
# already assumed present in these commands (rm/echo/head/timeout are used), so
# `stdbuf` is safe to rely on without a probe. `stdbuf` execs into the command,
# so the backgrounded PID ($!) tracked for solver kill stays correct.
LINE_BUFFER = 'stdbuf -oL -eL'
LINE_BUFFER_ARGS = ['stdbuf', '-oL', '-eL']


@dataclass(frozen=True)
class ExecConfig:
    """Immutable snapshot of user's v13 environment settings."""
    exec_mode: str           # 'wsl' | 'native' | 'container'
    wsl_distro: str = ''
    wsl_user: str = 'foamuser'
    bashrc: str = '/opt/openfoam13/etc/bashrc'
    install_path: str = '/opt/openfoam13'
    container_image: str = ''
    container_engine: str = 'docker'  # 'docker' | 'apptainer'


@dataclass
class ValidationResult:
    """Result of an environment validation check."""
    valid: bool
    version_string: str = ''
    error_message: str = ''
    foam_api: int = 0


def _decode_process_output(data: bytes) -> str:
    if not data:
        return ''
    if b'\x00' in data[:8]:
        return data.decode('utf-16-le', errors='replace').replace('\x00', '').strip()
    return data.decode('utf-8', errors='replace').replace('\x00', '').strip()


class OpenFOAMExecutor(ABC):
    """Abstract base for platform-specific OpenFOAM command execution."""

    def __init__(self, config: ExecConfig):
        self._config = config

    @abstractmethod
    def build_solver_command(self, solver_args: List[str], case_path: Path) -> List[str]:
        """Build the full command list for launching a solver."""
        pass

    @abstractmethod
    def build_utility_command(self, utility: str, args: List[str], case_path: Path) -> List[str]:
        """Build the full command list for running a utility."""
        pass

    @abstractmethod
    def build_parallel_command(self, solver_args: List[str], case_path: Path,
                                np: int, hostfile: Optional[str] = None) -> List[str]:
        """Build a single-workstation MPI command.

        ``hostfile`` remains in the signature for source compatibility only;
        V1 executors reject it rather than silently activating multi-host MPI.
        """
        pass

    @staticmethod
    def _validate_local_parallel_request(np: int, hostfile: Optional[str] = None) -> int:
        try:
            ranks = int(np)
        except (TypeError, ValueError) as exc:
            raise ValueError('MPI process count must be an integer.') from exc
        if ranks <= 1:
            raise ValueError('A parallel command requires at least two MPI processes.')
        if hostfile:
            raise ValueError('Multi-host MPI is not supported in FoamFlow V1.')
        return ranks

    @abstractmethod
    def build_terminal_command(self, case_path: Path) -> List[str]:
        """Build command to open a terminal with OF environment."""
        pass

    @abstractmethod
    async def validate(self) -> ValidationResult:
        """Check that the OpenFOAM installation is accessible."""
        pass

    @abstractmethod
    def get_env(self) -> dict:
        """Return environment dict for subprocess calls."""
        pass

    def translate_case_path(self, case_path: Path) -> str:
        """Translate case path for the target execution environment."""
        return str(case_path)

    async def validate_module(self, module_name: str) -> ValidationResult:
        """Check that a foamRun solver module can be loaded by the runtime."""
        try:
            cmd = self.build_solver_command(
                ['foamRun', '-solver', module_name, '-help'],
                Path.cwd()
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            output = (
                _decode_process_output(stdout)
                + _decode_process_output(stderr)
            )
            if proc.returncode in (0, 1) or module_name in output or 'Usage:' in output:
                return ValidationResult(valid=True, version_string=module_name)
            return ValidationResult(
                valid=False,
                error_message=f"OpenFOAM module '{module_name}' failed to load: {output.strip()}"
            )
        except Exception as e:
            return ValidationResult(
                valid=False,
                error_message=f"OpenFOAM module '{module_name}' probe failed: {e}"
            )

    async def validate_registered_modules(self) -> ValidationResult:
        """Probe all foamRun modules declared in the v13 capability registry."""
        try:
            import yaml
            registry_path = (
                Path(__file__).resolve().parents[1]
                / 'resources' / 'configurations' / 'openfoam_v13_registry.yaml'
            )
            with open(registry_path, 'r', encoding='utf-8') as f:
                registry = yaml.safe_load(f) or {}
            modules = sorted({
                entry.get('solver_module')
                for entry in registry.get('physics_families', {}).values()
                if entry.get('executable') == 'foamRun' and entry.get('solver_module')
            })
        except Exception as e:
            return ValidationResult(valid=False, error_message=f"Cannot read v13 module registry: {e}")

        failures = []
        for module in modules:
            result = await self.validate_module(module)
            if not result.valid:
                failures.append(result.error_message)

        if failures:
            return ValidationResult(valid=False, error_message="\n".join(failures))
        return ValidationResult(valid=True)


class WSLExecutor(OpenFOAMExecutor):
    """Execute OpenFOAM commands inside WSL on Windows."""

    def _wsl_prefix(self) -> List[str]:
        cmd = ['wsl.exe']
        if self._config.wsl_distro:
            cmd.extend(['-d', self._config.wsl_distro])
        if self._config.wsl_user:
            cmd.extend(['-u', self._config.wsl_user])
        return cmd + ['-e']  # P-A5D-3: exec argv as-is; without -e wsl.exe re-parses it in the login shell

    def _bash_wrapper(self, inner_cmd: str) -> List[str]:
        return self._wsl_prefix() + [
            'bash', '-c',
            f'source {self._config.bashrc} && {inner_cmd}'
        ]

    # Sidecar file names written inside the WSL case dir so the host can track
    # and reliably kill the *inner* solver PID (not just the outer wsl.exe).
    SOLVER_PID_FILE = '.foamflow_solver.pid'
    SOLVER_EXIT_FILE = '.foamflow_solver.exit_code'

    def _pid_tracking_run(self, run_cmd: str) -> str:
        """Wrap an inner run command so the inner solver PID and exit code are
        written to sidecar files. The Windows host polls the PID file to learn
        the WSL-internal solver PID and can `kill` it directly (WSL PID tracking).
        """
        pid_file = shlex.quote(self.SOLVER_PID_FILE)
        exit_file = shlex.quote(self.SOLVER_EXIT_FILE)
        # Start the MPI/solver command in its own Linux process group.  The
        # recorded PID is therefore also the PGID, allowing cancellation to
        # terminate mpirun and every local rank rather than only wsl.exe.
        grouped_cmd = 'setsid bash -c ' + shlex.quote('exec ' + run_cmd)
        return (
            f'rm -f {pid_file} {exit_file}; '
            f'{grouped_cmd} & SOLVER_PID=$!; '
            f'echo $SOLVER_PID > {pid_file}; '
            f'wait $SOLVER_PID; EXIT=$?; '
            f'echo $EXIT > {exit_file}; '
            f'exit $EXIT'
        )

    def translate_case_path(self, case_path: Path) -> str:
        return to_posix_path(case_path)

    def _translate_args(self, args: List[str]) -> List[str]:
        translated = []
        for arg in args:
            if isinstance(arg, Path):
                translated.append(to_posix_path(arg))
            elif isinstance(arg, str):
                if re.match(r'^[A-Za-z]:[/\\]', arg) or arg.startswith('\\\\'):
                    translated.append(to_posix_path(Path(arg)))
                else:
                    translated.append(arg)
            else:
                translated.append(str(arg))
        return translated

    def build_solver_command(self, solver_args: List[str], case_path: Path) -> List[str]:
        wsl_path = self.translate_case_path(case_path)
        translated_args = self._translate_args(solver_args)
        quoted_args = [shlex.quote(str(arg)) for arg in translated_args]
        run_cmd = f'{LINE_BUFFER} ' + " ".join(quoted_args)
        inner = f'cd {shlex.quote(wsl_path)} && {self._pid_tracking_run(run_cmd)}'
        return self._bash_wrapper(inner)

    def build_utility_command(self, utility: str, args: List[str], case_path: Path) -> List[str]:
        wsl_path = self.translate_case_path(case_path)
        translated_args = self._translate_args(args)
        quoted_args = [shlex.quote(str(arg)) for arg in translated_args]
        inner = f'cd {shlex.quote(wsl_path)} && {shlex.quote(utility)} {" ".join(quoted_args)}'.strip()
        return self._bash_wrapper(inner)

    def build_parallel_command(self, solver_args: List[str], case_path: Path,
                                np: int, hostfile: Optional[str] = None) -> List[str]:
        np = self._validate_local_parallel_request(np, hostfile)
        wsl_path = self.translate_case_path(case_path)
        translated_args = self._translate_args(solver_args)
        quoted_args = [shlex.quote(str(arg)) for arg in translated_args]
        mpi_cmd = f'{LINE_BUFFER} mpirun -np {np}'
        mpi_cmd += f' {LINE_BUFFER} {" ".join(quoted_args)} -parallel'
        inner = f'cd {shlex.quote(wsl_path)} && {self._pid_tracking_run(mpi_cmd)}'
        return self._bash_wrapper(inner)

    def build_terminal_command(self, case_path: Path) -> List[str]:
        wsl_path = self.translate_case_path(case_path)
        return self._wsl_prefix() + [
            'bash', '-c',
            f'source {self._config.bashrc} && cd {shlex.quote(wsl_path)} && exec bash'
        ]

    # R11.20 F7: a WSL VM that is still starting (or busy with a solver) can take longer than 10 s to answer
    # `wsl --list`; one fixed 10 s try refused a healthy environment. Retry with longer waits before refusing.
    WSL_PROBE_TIMEOUTS = (10, 30, 60)

    async def _run_probe_with_retry(self, label: str, cmd: List[str]) -> Tuple[int, str, str]:
        last = None
        for timeout in self.WSL_PROBE_TIMEOUTS:
            try:
                return await self._run_probe(label, cmd, timeout=timeout)
            except TimeoutError as e:
                last = e
                logging.getLogger(__name__).warning("%s; retrying with a longer wait", e)
        raise TimeoutError(f"{label} did not answer in {len(self.WSL_PROBE_TIMEOUTS)} tries "
                           f"({', '.join(str(t) for t in self.WSL_PROBE_TIMEOUTS)} s)") from last

    async def _run_probe(self, label: str, cmd: List[str], timeout: int) -> Tuple[int, str, str]:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            raise TimeoutError(f"{label} timed out after {timeout}s.")
        return (
            proc.returncode,
            _decode_process_output(stdout),
            _decode_process_output(stderr),
        )

    @staticmethod
    def _parse_wsl_distro_list(output: str) -> List[str]:
        distros: List[str] = []
        for line in output.splitlines():
            name = line.replace('\x00', '').strip()
            if not name:
                continue
            if name.startswith('*'):
                name = name[1:].strip()
            if name and name not in {'NAME', 'STATE', 'VERSION'}:
                distros.append(name)
        return distros

    async def _validate_configured_distro_registered(self) -> Optional[ValidationResult]:
        distro = (self._config.wsl_distro or '').strip()
        if not distro:
            return None

        try:
            rc, stdout, stderr = await self._run_probe_with_retry(
                "WSL distribution list",
                ['wsl.exe', '--list', '--quiet'],
            )
        except TimeoutError as e:
            return ValidationResult(
                valid=False,
                error_message=(
                    f"WSL did not respond while checking for distro '{distro}': {e}. "
                    "Run 'wsl --shutdown' and validate again."
                ),
            )

        output = (stdout + stderr).strip()
        if rc != 0:
            detail = f" Windows reported: {output}" if output else ""
            return ValidationResult(
                valid=False,
                error_message=(
                    f"WSL is not ready or has no registered distributions. "
                    f"FoamFlow is configured for '{distro}'.{detail}"
                ).strip(),
            )

        distros = self._parse_wsl_distro_list(stdout)
        if distro not in distros:
            listed = ", ".join(distros) if distros else "none"
            return ValidationResult(
                valid=False,
                error_message=(
                    f"WSL distro '{distro}' is not registered. "
                    f"Registered WSL distros: {listed}. "
                    "Install or import the managed OpenFOAM13Runtime, then validate again."
                ),
            )
        return None

    async def validate(self) -> ValidationResult:
        try:
            distro_error = await self._validate_configured_distro_registered()
            if distro_error is not None:
                return distro_error

            # Check user is not root (UID 0) to avoid dynamic compilation security aborts
            cmd_id = userIdCommand(self)  # R11.24 S: no OpenFOAM bashrc for `id -u` (module end)
            rc_id, stdout_id, stderr_id = await _run_probe_until_ok(self, 
                "WSL user probe (id -u)", cmd_id, timeout=90
            )
            if rc_id != 0:
                output = (stdout_id + stderr_id).strip()
                distro_hint = (
                    f" WSL distro '{self._config.wsl_distro}' is not available."
                    if self._config.wsl_distro else ""
                )
                return ValidationResult(
                    valid=False,
                    error_message=(
                        "Failed to start the configured WSL OpenFOAM environment."
                        f"{distro_hint} {output}"
                    ).strip()
                )
            try:
                uid = int(stdout_id.strip())
                if uid == 0:
                    return ValidationResult(
                        valid=False,
                        error_message="Running as root/administrator inside WSL is not allowed for OpenFOAM 13 (must use a non-root user to avoid dynamic compilation security blocks)."
                    )
            except ValueError:
                pass

            # Probe case-root writability
            try:
                from foamflow.coredb.app_settings import AppSettings
                cases_dir = Path(AppSettings.casesPath())
                wsl_cases_dir = self.translate_case_path(cases_dir)
                test_file = f"{wsl_cases_dir}/.foamflow_write_test"
                cmd_write = plainShellCommand(self, f'touch {shlex.quote(test_file)} && rm -f {shlex.quote(test_file)}')
                rc_write, _stdout_write, stderr_write = await self._run_probe(
                    "WSL case-directory write probe", cmd_write, timeout=45
                )
                if rc_write != 0:
                    err_msg = stderr_write.strip()
                    return ValidationResult(
                        valid=False,
                        error_message=f"The WSL environment cannot write to the case directory at '{cases_dir}' (translated: '{wsl_cases_dir}'). Error: {err_msg}. Please check mount permissions or run WSL under a user with write access to this Windows directory."
                    )
            except Exception as e:
                # If AppSettings import or anything fails, we can ignore or return error
                pass

            cmd = self._bash_wrapper('echo "WM_PROJECT_VERSION=$WM_PROJECT_VERSION"')
            rc, stdout, stderr = await _run_probe_until_ok(self, 
                "OpenFOAM environment probe (WM_PROJECT_VERSION)", cmd, timeout=90
            )
            if rc != 0:
                output = (stdout + stderr).strip()
                return ValidationResult(
                    valid=False,
                    error_message=f"OpenFOAM environment probe failed: {output}"
                )
            output = stdout.strip()

            version = ""
            match = re.search(r'WM_PROJECT_VERSION=(.*)', output)
            if match:
                version = match.group(1).strip()

            if version and not (version == "13" or version.startswith("13.")):
                return ValidationResult(
                    valid=False,
                    version_string=version,
                    error_message=f"Incompatible OpenFOAM version detected: '{version}'. Only OpenFOAM Foundation v13 is supported."
                )

            cmd_help = self._bash_wrapper(
                'timeout 30s foamRun -help > /tmp/foamflow_foamrun_help.txt 2>&1; '
                'ec=$?; head -20 /tmp/foamflow_foamrun_help.txt; exit $ec'
            )
            rc_help, stdout_help, stderr_help = await self._run_probe(
                "OpenFOAM foamRun help probe", cmd_help, timeout=45
            )
            output_help = stdout_help + stderr_help
            if rc_help == 0 or 'Usage:' in output_help or 'foamRun' in output_help or 'Options:' in output_help:
                return ValidationResult(valid=True, version_string=version or "13")

            cmd_fallback = self._bash_wrapper(
                'timeout 30s blockMesh -help > /tmp/foamflow_blockmesh_help.txt 2>&1; '
                'ec=$?; head -20 /tmp/foamflow_blockmesh_help.txt; exit $ec'
            )
            rc_fb, stdout_fb, stderr_fb = await self._run_probe(
                "OpenFOAM blockMesh help probe", cmd_fallback, timeout=45
            )
            output_fb = stdout_fb + stderr_fb
            if rc_fb == 0 or 'Usage:' in output_fb or 'blockMesh' in output_fb:
                return ValidationResult(valid=True, version_string=version or "13")

            details = (output_help + output_fb).strip()
            suffix = f" Details: {details}" if details else ""
            return ValidationResult(
                valid=False,
                error_message=(
                    "OpenFOAM binaries (foamRun/blockMesh) are not accessible. "
                    f"Check your installation path and etc/bashrc.{suffix}"
                )
            )
        except Exception as e:
            err_msg = str(e) or f"Validation failed due to exception: {type(e).__name__}"
            return ValidationResult(valid=False, error_message=err_msg)

    def get_env(self) -> dict:
        return os.environ.copy()


class NativeExecutor(OpenFOAMExecutor):
    """Execute OpenFOAM commands natively on Linux/macOS."""

    def _bash_wrapper(self, inner_cmd: str) -> List[str]:
        return [
            'bash', '-c',
            f'source {self._config.bashrc} && {inner_cmd}'
        ]

    @staticmethod
    def _exit_tracking_run(run_cmd: str) -> str:
        return (
            "rm -f .foamflow_solver.pid .foamflow_solver.exit_code; "
            f"echo $$ > .foamflow_solver.pid; {run_cmd}; EXIT=$?; "
            "echo $EXIT > .foamflow_solver.exit_code; exit $EXIT"
        )

    def build_solver_command(self, solver_args: List[str], case_path: Path) -> List[str]:
        quoted_args = [shlex.quote(str(arg)) for arg in solver_args]
        run_cmd = f'{LINE_BUFFER} {" ".join(quoted_args)}'
        inner = f'cd {shlex.quote(case_path.as_posix())} && {self._exit_tracking_run(run_cmd)}'
        return self._bash_wrapper(inner)

    def build_utility_command(self, utility: str, args: List[str], case_path: Path) -> List[str]:
        quoted_args = [shlex.quote(str(arg)) for arg in args]
        inner = f'cd {shlex.quote(case_path.as_posix())} && {shlex.quote(utility)} {" ".join(quoted_args)}'.strip()
        return self._bash_wrapper(inner)

    def build_parallel_command(self, solver_args: List[str], case_path: Path,
                                np: int, hostfile: Optional[str] = None) -> List[str]:
        np = self._validate_local_parallel_request(np, hostfile)
        quoted_args = [shlex.quote(str(arg)) for arg in solver_args]
        mpi_cmd = f'{LINE_BUFFER} mpirun -np {np}'
        mpi_cmd += f' {LINE_BUFFER} {" ".join(quoted_args)} -parallel'
        inner = f'cd {shlex.quote(case_path.as_posix())} && {self._exit_tracking_run(mpi_cmd)}'
        return self._bash_wrapper(inner)

    def build_terminal_command(self, case_path: Path) -> List[str]:
        return ['bash', '-c', f'source {shlex.quote(self._config.bashrc)} && cd {shlex.quote(Path(case_path).as_posix())} && exec bash -i']  # FF-0913: an argv, no shell, so no <(...)

    async def validate(self) -> ValidationResult:
        try:
            cmd = self._bash_wrapper('echo "WM_PROJECT_VERSION=$WM_PROJECT_VERSION"')
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            output = stdout.decode('utf-8', errors='replace').strip()

            version = ""
            match = re.search(r'WM_PROJECT_VERSION=(.*)', output)
            if match:
                version = match.group(1).strip()

            if version and not (version == "13" or version.startswith("13.")):
                return ValidationResult(
                    valid=False,
                    version_string=version,
                    error_message=f"Incompatible OpenFOAM version detected: '{version}'. Only OpenFOAM Foundation v13 is supported."
                )

            cmd_help = self._bash_wrapper('foamRun -help 2>&1 | head -5')
            proc_help = await asyncio.create_subprocess_exec(
                *cmd_help,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
            )
            stdout_help, stderr_help = await asyncio.wait_for(proc_help.communicate(), timeout=30)
            output_help = stdout_help.decode('utf-8', errors='replace')
            if proc_help.returncode == 0 or 'Usage:' in output_help or 'foamRun' in output_help or 'Options:' in output_help:
                return ValidationResult(valid=True, version_string=version or "13")

            cmd_fallback = self._bash_wrapper('blockMesh -help 2>&1 | head -5')
            proc_fb = await asyncio.create_subprocess_exec(
                *cmd_fallback,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
            )
            stdout_fb, _ = await asyncio.wait_for(proc_fb.communicate(), timeout=30)
            output_fb = stdout_fb.decode('utf-8', errors='replace')
            if proc_fb.returncode == 0 or 'Usage:' in output_fb or 'blockMesh' in output_fb:
                return ValidationResult(valid=True, version_string=version or "13")

            return ValidationResult(valid=False, error_message="OpenFOAM binaries (foamRun/blockMesh) are not accessible. Check your installation path and etc/bashrc.")
        except Exception as e:
            err_msg = str(e) or f"Validation failed due to exception: {type(e).__name__}"
            return ValidationResult(valid=False, error_message=err_msg)

    def get_env(self) -> dict:
        return os.environ.copy()


class ContainerExecutor(OpenFOAMExecutor):
    """Execute OpenFOAM commands inside a Docker/Apptainer container."""

    def _container_prefix(self, case_path: Path) -> List[str]:
        engine = self._config.container_engine
        image = self._config.container_image
        case_str = str(case_path)

        if engine == 'docker':
            return [
                'docker', 'run', '--rm',
                '--ipc=host',
                '-v', f'{case_str}:/case',
                '-w', '/case',
                image
            ]
        elif engine == 'apptainer':
            return [
                'apptainer', 'exec',
                '--bind', f'{case_str}:/case',
                '--pwd', '/case',
                image
            ]
        else:
            raise ValueError(f'Unknown container engine: {engine}')

    def build_solver_command(self, solver_args: List[str], case_path: Path) -> List[str]:
        run_cmd = shlex.join(LINE_BUFFER_ARGS + solver_args)
        tracked = (
            'rm -f .foamflow_solver.pid .foamflow_solver.exit_code; '
            'echo $$ > .foamflow_solver.pid; '
            f'{run_cmd}; EXIT=$?; echo $EXIT > .foamflow_solver.exit_code; exit $EXIT'
        )
        return self._container_prefix(case_path) + ['sh', '-c', tracked]

    def build_utility_command(self, utility: str, args: List[str], case_path: Path) -> List[str]:
        return self._container_prefix(case_path) + [utility] + list(args)

    def build_parallel_command(self, solver_args: List[str], case_path: Path,
                                np: int, hostfile: Optional[str] = None) -> List[str]:
        np = self._validate_local_parallel_request(np, hostfile)
        mpi_args = LINE_BUFFER_ARGS + ['mpirun', '-np', str(np)] + LINE_BUFFER_ARGS + solver_args + ['-parallel']
        tracked = (
            'rm -f .foamflow_solver.pid .foamflow_solver.exit_code; '
            'echo $$ > .foamflow_solver.pid; '
            f'{shlex.join(mpi_args)}; EXIT=$?; '
            'echo $EXIT > .foamflow_solver.exit_code; exit $EXIT'
        )
        return self._container_prefix(case_path) + ['sh', '-c', tracked]

    def build_terminal_command(self, case_path: Path) -> List[str]:
        engine = self._config.container_engine
        image = self._config.container_image
        case_str = str(case_path)
        if engine == 'docker':
            return ['docker', 'run', '--rm', '-it', '-v', f'{case_str}:/case', '-w', '/case', image, 'bash']
        else:
            return ['apptainer', 'shell', '--bind', f'{case_str}:/case', '--pwd', '/case', image]

    async def validate(self) -> ValidationResult:
        try:
            temp_path = Path(os.getcwd())
            cmd = self._container_prefix(temp_path) + ['bash', '-c', 'echo "WM_PROJECT_VERSION=$WM_PROJECT_VERSION"']
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            output = stdout.decode('utf-8', errors='replace').strip()

            version = ""
            match = re.search(r'WM_PROJECT_VERSION=(.*)', output)
            if match:
                version = match.group(1).strip()

            if version and not (version == "13" or version.startswith("13.")):
                return ValidationResult(
                    valid=False,
                    version_string=version,
                    error_message=f"Incompatible OpenFOAM version detected in container: '{version}'. Only OpenFOAM Foundation v13 is supported."
                )

            cmd_help = self._container_prefix(temp_path) + ['foamRun', '-help']
            proc_help = await asyncio.create_subprocess_exec(
                *cmd_help, **no_window_kwargs(),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout_help, stderr_help = await asyncio.wait_for(proc_help.communicate(), timeout=30)
            output_help = stdout_help.decode('utf-8', errors='replace')
            if proc_help.returncode == 0 or 'Usage:' in output_help or 'foamRun' in output_help or 'Options:' in output_help:
                return ValidationResult(valid=True, version_string=version or "13")

            cmd_fb = self._container_prefix(temp_path) + ['blockMesh', '-help']
            proc_fb = await asyncio.create_subprocess_exec(
                *cmd_fb,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
            )
            stdout_fb, _ = await asyncio.wait_for(proc_fb.communicate(), timeout=30)
            output_fb = stdout_fb.decode('utf-8', errors='replace')
            if proc_fb.returncode == 0 or 'Usage:' in output_fb or 'blockMesh' in output_fb:
                return ValidationResult(valid=True, version_string=version or "13")

            return ValidationResult(valid=False, error_message="OpenFOAM binaries (foamRun/blockMesh) are not accessible in container.")
        except Exception as e:
            err_msg = str(e) or f"Validation failed due to exception: {type(e).__name__}"
            return ValidationResult(valid=False, error_message=err_msg)

    def get_env(self) -> dict:
        return os.environ.copy()


class EnvironmentManager:
    """Singleton that provides the correct executor based on user settings."""

    _instance: Optional['EnvironmentManager'] = None
    _executor: Optional[OpenFOAMExecutor] = None

    @classmethod
    def instance(cls) -> 'EnvironmentManager':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def reload(self):
        """Re-read settings and reconstruct executor. Call after preferences change."""
        self._executor = None

    def get_executor(self) -> OpenFOAMExecutor:
        if self._executor is None:
            self._executor = self._build_executor()
        return self._executor

    def _build_executor(self) -> OpenFOAMExecutor:
        from foamflow.coredb.app_settings import AppSettings

        config = ExecConfig(
            exec_mode=AppSettings.getV13ExecMode(),
            wsl_distro=AppSettings.getV13WslDistro(),
            wsl_user=AppSettings.getV13WslUser(),
            bashrc=_bashrcOrInstallPath(AppSettings.getV13Bashrc(), AppSettings.getV13InstallPath()),
            install_path=AppSettings.getV13InstallPath(),
            container_image=AppSettings.getV13ContainerImage(),
            container_engine=AppSettings.getV13ContainerEngine(),
        )

        if config.exec_mode == 'wsl':
            return WSLExecutor(config)
        elif config.exec_mode == 'native':
            return NativeExecutor(config)
        elif config.exec_mode == 'container':
            return ContainerExecutor(config)
        else:
            raise ValueError(f'Unknown exec_mode: {config.exec_mode}')


# ---------------------------------------------------------------------------
# W4 REP (S-OVR): an environment probe must not outlive the GUI's event loop.
#
# The start-up warm-up (EnvironmentWarmup -> WSLExecutor.validate) runs its
# `wsl.exe ... id -u` / foamRun probes as asyncio subprocesses.  On a cold or
# busy WSL a probe takes tens of seconds; quitting meanwhile left its process
# wait and pipe reads pending in the IOCP proactor: qasync's loop close then
# never returned (the window closed, python.exe stayed), and a hard exit with
# them pending faulted in teardown (access violation, the A4 driver's exit
# 139).  Probes are now tracked; ``killProbes`` ends each probe's whole process
# tree (the outer wsl.exe re-launches an inner one that holds the pipes), and a
# cancelled probe kills its tree instead of leaving it running.
_inFlightProbes = set()


def _killTree(pid: int) -> None:
    try:
        parent = psutil.Process(pid)
        procs = parent.children(recursive=True) + [parent]
    except psutil.Error:
        return
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass


def killProbes() -> list:
    """Kill every in-flight environment probe's process tree; the asyncio
    Process objects, so the caller can await their exit."""
    procs = list(_inFlightProbes)
    for proc in procs:
        if proc.returncode is None:
            _killTree(proc.pid)
    return procs


async def _runProbeTracked(self, label: str, cmd: List[str], timeout: int) -> Tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, **no_window_kwargs()
    )
    _inFlightProbes.add(proc)
    try:
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            _killTree(proc.pid)
            try:
                await proc.wait()
            except Exception:
                pass
            raise TimeoutError(f"{label} timed out after {timeout}s.")
        except asyncio.CancelledError:
            _killTree(proc.pid)
            raise
        return (
            proc.returncode,
            _decode_process_output(stdout),
            _decode_process_output(stderr),
        )
    finally:
        _inFlightProbes.discard(proc)


_runProbeUntracked = WSLExecutor._run_probe
_runProbeTracked.__doc__ = _runProbeUntracked.__doc__
WSLExecutor._run_probe = _runProbeTracked


# ---------------------------------------------------------------------------
# W4 REP Phase F (S-OVR): every executor's probes are tracked, and a timed-out
# or cancelled one is killed with its process tree (the WSL probes above were
# the first site; the Native and Container validate probes and the case
# manifest's `id -u` are the rest of the family).  ``trackedCommunicate`` is
# the one helper: it registers the process in ``_inFlightProbes`` (so
# EnvironmentWarmup.shutdown -> killProbes ends it at quit), kills the tree on
# timeout/cancel, and re-raises what wait_for raised, so each caller's error
# text is unchanged.
PROBE_TIMEOUT = 30          # the Native/Container validate probes' timeout (s)
_probesClosed = [False]


class ProbesClosed(RuntimeError):
    """A probe asked for after the application began to quit."""


def closeProbes() -> list:
    """Refuse new probes from now on and kill the in-flight ones (App.quit).  A
    validate whose probe was killed would otherwise start its next probe after
    the shutdown had looked."""
    _probesClosed[0] = True
    return killProbes()


def reopenProbes() -> None:
    _probesClosed[0] = False


async def trackedCommunicate(cmd: List[str], timeout: float, **kwargs):
    """(returncode, stdout bytes, stderr bytes) of ``cmd``; the process is tracked
    while it runs and its tree is killed on timeout or cancellation."""
    if _probesClosed[0]:
        raise ProbesClosed('the application is quitting; no environment probe started')
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **no_window_kwargs(kwargs.pop('creationflags', 0)), **kwargs
    )
    _inFlightProbes.add(proc)
    try:
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            _killTree(proc.pid)
            try:
                await asyncio.wait_for(proc.wait(), timeout=10)
            except Exception:
                pass
            raise
        except asyncio.CancelledError:
            _killTree(proc.pid)
            raise
        return proc.returncode, stdout, stderr
    finally:
        _inFlightProbes.discard(proc)


async def _validateThroughProbes(versionCmd, helpCmd, fallbackCmd, *, where: str, missing: str) -> ValidationResult:
    """The Native/Container validate sequence (version, foamRun -help, blockMesh
    -help), each probe through ``trackedCommunicate``; results and messages as before."""
    try:
        _rc, stdout, _stderr = await trackedCommunicate(versionCmd(), PROBE_TIMEOUT)
        output = stdout.decode('utf-8', errors='replace').strip()

        version = ""
        match = re.search(r'WM_PROJECT_VERSION=(.*)', output)
        if match:
            version = match.group(1).strip()

        if version and not (version == "13" or version.startswith("13.")):
            return ValidationResult(
                valid=False,
                version_string=version,
                error_message=f"Incompatible OpenFOAM version detected{where}: '{version}'. Only OpenFOAM Foundation v13 is supported."
            )

        rc_help, stdout_help, _stderr_help = await trackedCommunicate(helpCmd(), PROBE_TIMEOUT)
        output_help = stdout_help.decode('utf-8', errors='replace')
        if rc_help == 0 or 'Usage:' in output_help or 'foamRun' in output_help or 'Options:' in output_help:
            return ValidationResult(valid=True, version_string=version or "13")

        rc_fb, stdout_fb, _ = await trackedCommunicate(fallbackCmd(), PROBE_TIMEOUT)
        output_fb = stdout_fb.decode('utf-8', errors='replace')
        if rc_fb == 0 or 'Usage:' in output_fb or 'blockMesh' in output_fb:
            return ValidationResult(valid=True, version_string=version or "13")

        return ValidationResult(valid=False, error_message=missing)
    except Exception as e:
        err_msg = str(e) or f"Validation failed due to exception: {type(e).__name__}"
        return ValidationResult(valid=False, error_message=err_msg)


async def _nativeValidateTracked(self) -> ValidationResult:
    return await _validateThroughProbes(
        lambda: self._bash_wrapper('echo "WM_PROJECT_VERSION=$WM_PROJECT_VERSION"'),
        lambda: self._bash_wrapper('foamRun -help 2>&1 | head -5'),
        lambda: self._bash_wrapper('blockMesh -help 2>&1 | head -5'),
        where='',
        missing="OpenFOAM binaries (foamRun/blockMesh) are not accessible. Check your installation path and etc/bashrc.")


async def _containerValidateTracked(self) -> ValidationResult:
    def prefix():
        return self._container_prefix(Path(os.getcwd()))
    return await _validateThroughProbes(
        lambda: prefix() + ['bash', '-c', 'echo "WM_PROJECT_VERSION=$WM_PROJECT_VERSION"'],
        lambda: prefix() + ['foamRun', '-help'],
        lambda: prefix() + ['blockMesh', '-help'],
        where=' in container',
        missing="OpenFOAM binaries (foamRun/blockMesh) are not accessible in container.")


_nativeValidateUntracked = NativeExecutor.validate
_containerValidateUntracked = ContainerExecutor.validate
_nativeValidateTracked.__doc__ = _nativeValidateUntracked.__doc__
_containerValidateTracked.__doc__ = _containerValidateUntracked.__doc__
NativeExecutor.validate = _nativeValidateTracked
ContainerExecutor.validate = _containerValidateTracked


async def _runProbeUnlessClosed(self, label: str, cmd: List[str], timeout: int) -> Tuple[int, str, str]:
    if _probesClosed[0]:
        raise ProbesClosed(f'{label}: the application is quitting; no environment probe started')
    return await _runProbeTracked(self, label, cmd, timeout)


_runProbeUnlessClosed.__doc__ = _runProbeTracked.__doc__
WSLExecutor._run_probe = _runProbeUnlessClosed


# RV-GEN-4 (FA-A15-5): the executor sources only the bashrc. An empty bashrc
# follows the Install Path (<install>/etc/bashrc); with both empty nothing is
# derived (never the system /etc/bashrc) and validation reports OpenFOAM as not
# configured without starting a probe.
NOT_CONFIGURED_MESSAGE = ('OpenFOAM is not configured: set the Bashrc File Path or the '
                          'Install Path in Preferences > Solver Environment.')


def _bashrcOrInstallPath(bashrc: str, installPath: str) -> str:
    if (bashrc or '').strip():
        return bashrc
    installPath = (installPath or '').strip().rstrip('/')
    return installPath + '/etc/bashrc' if installPath else ''


def _validateUnlessUnconfigured(validate):
    async def _validate(self) -> ValidationResult:
        config = getattr(self, '_config', None)
        if config is not None and not (config.bashrc or '').strip():
            return ValidationResult(valid=False, error_message=NOT_CONFIGURED_MESSAGE)
        return await validate(self)
    _validate.__doc__ = validate.__doc__
    return _validate


WSLExecutor.validate = _validateUnlessUnconfigured(WSLExecutor.validate)
NativeExecutor.validate = _validateUnlessUnconfigured(NativeExecutor.validate)


# ---------------------------------------------------------------------------
# Host environment (foamflow/coredb/host_environment.py): when another program looks after the
# environment in use, a failed check names what is missing and where to repair it. FoamFlow's own
# set-up advice ("Install or import the managed ...") does not apply there and is left out.
_OWN_SETUP_ADVICE = (' Install or import the managed OpenFOAM13Runtime, then validate again.',
                     ' Check your installation path and etc/bashrc.')


def hostRepairText(config: Optional[ExecConfig] = None) -> str:
    """The advice for a missing part of the environment ``config`` describes, or '' when FoamFlow's own
    advice holds (nobody else looks after it, or another environment is being checked)."""
    try:
        from foamflow.coredb import host_environment
    except ImportError:
        return ''
    text = host_environment.repairText()
    if text and config is not None and host_environment.marker() is not None \
            and host_environment.source() == host_environment.MARKER \
            and config.wsl_distro != host_environment.marker().distro:
        return ''
    return text


def withHostRepair(message: str, config: Optional[ExecConfig] = None) -> str:
    repair = hostRepairText(config)
    if not repair or repair in (message or ''):
        return message
    if message == NOT_CONFIGURED_MESSAGE:
        message = 'OpenFOAM is not configured: no bashrc was given.'
    for advice in _OWN_SETUP_ADVICE:
        message = (message or '').replace(advice, '')
    return f'{message.strip()}\n{repair}'.strip()


def _validateNamingTheHost(validate):
    async def _validate(self) -> ValidationResult:
        result = await validate(self)
        if not result.valid:
            result.error_message = withHostRepair(result.error_message, getattr(self, '_config', None))
        return result
    _validate.__doc__ = validate.__doc__
    _validate.__wrapped__ = validate
    return _validate


for _executorClass in (WSLExecutor, NativeExecutor, ContainerExecutor):
    _executorClass.validate = _validateNamingTheHost(_executorClass.validate)


# ---------------------------------------------------------------------------
# Core limit (max_cores): the last check of every MPI command FoamFlow builds (solver, batch, result
# tools, pre-flight). The number of processes is limited where it is chosen; a command that would still
# pass the limit (processor folders of an earlier, wider run) is refused with the reason.
def _withinCoreLimit(build):
    def build_parallel_command(self, solver_args, case_path, np, hostfile=None):
        from foamflow.coredb.app_settings import coreLimitRefusal
        refusal = coreLimitRefusal(int(np))
        if refusal:
            raise ValueError(refusal)
        return build(self, solver_args, case_path, np, hostfile)
    build_parallel_command.__doc__ = build.__doc__
    build_parallel_command.__wrapped__ = build
    return build_parallel_command


for _executorClass in (WSLExecutor, NativeExecutor, ContainerExecutor):
    _executorClass.build_parallel_command = _withinCoreLimit(_executorClass.build_parallel_command)


# ---------------------------------------------------------------------------
# Staged runs (foamflow/services/staged_run.py): the solver works in a folder of the machine while its
# process files (pid, exit code) and logs stay in the case folder. Only the run command itself changes
# its folder, with ``env -C`` (the process keeps its id, so liveness and kill work as before).
_workingFolder = contextvars.ContextVar('foamflow_working_folder', default='')


@contextlib.contextmanager
def workingFolder(folder: str):
    """The solver commands built inside this block run in ``folder`` (a path inside the machine)."""
    token = _workingFolder.set(folder)
    try:
        yield
    finally:
        _workingFolder.reset(token)


def _inWorkingFolder(run_cmd: str) -> str:
    folder = _workingFolder.get()
    if not folder:
        return run_cmd
    return f'env -C {shlex.quote(folder)} PWD={shlex.quote(folder)} {run_cmd}'


_pidTrackingInPlace = WSLExecutor._pid_tracking_run
_exitTrackingInPlace = NativeExecutor._exit_tracking_run


def _pidTrackingRun(self, run_cmd: str) -> str:
    return _pidTrackingInPlace(self, _inWorkingFolder(run_cmd))


def _exitTrackingRun(run_cmd: str) -> str:
    return _exitTrackingInPlace(_inWorkingFolder(run_cmd))


_pidTrackingRun.__doc__ = _pidTrackingInPlace.__doc__
WSLExecutor._pid_tracking_run = _pidTrackingRun
NativeExecutor._exit_tracking_run = staticmethod(_exitTrackingRun)


def _solverWhenStaged(build):
    """A serial batch case is started as a utility; staged, it is a solver run with its process files, so
    that a stop reaches the solver itself."""
    def build_utility_command(self, utility, args, case_path):
        if _workingFolder.get():
            return self.build_solver_command([utility, *args], case_path)
        return build(self, utility, args, case_path)
    build_utility_command.__doc__ = build.__doc__
    build_utility_command.__wrapped__ = build
    return build_utility_command


for _executorClass in (WSLExecutor, NativeExecutor):
    _executorClass.build_utility_command = _solverWhenStaged(_executorClass.build_utility_command)


# ---------------------------------------------------------------------------
# A case folder whose path holds a space (hosted-window handover item 3, foamflow_core/case_link.py): OpenFOAM
# gets ``-case`` through a link without the space and works in the link folder (``env -C``), and the command
# makes that link first. Not for a staged run
# (the solver works in the staging folder) and not for programs that are not OpenFOAM's.
from foamflow_core import case_link as _case_link  # noqa: E402


def _seenPath(executor, case_path) -> str:
    if isinstance(executor, WSLExecutor):
        return executor.translate_case_path(case_path)
    return Path(case_path).as_posix()


def _seenArgs(executor, args) -> list:
    return executor._translate_args(list(args)) if isinstance(executor, WSLExecutor) else [str(a) for a in args]


def _linked(command: list, links: dict) -> list:
    command = list(command)
    command[-1] = f'{_case_link.prelude(links)} && {command[-1]}'
    return command


def _solverThroughLink(build):
    def build_solver_command(self, solver_args, case_path):
        if _workingFolder.get() or not solver_args or not _case_link.isOpenFoamProgram(solver_args[0]):
            return build(self, solver_args, case_path)
        links, case, args = _case_link.plan(_seenPath(self, case_path), _seenArgs(self, solver_args))
        if not links:
            return build(self, solver_args, case_path)
        return _linked(build(self, _case_link.command(args, case), case_path), links)
    build_solver_command.__doc__ = build.__doc__
    build_solver_command.__wrapped__ = build
    return build_solver_command


def _utilityThroughLink(build):
    def build_utility_command(self, utility, args, case_path):
        if _workingFolder.get() or not _case_link.isOpenFoamProgram(utility):
            return build(self, utility, args, case_path)
        links, case, seen = _case_link.plan(_seenPath(self, case_path), _seenArgs(self, args))
        if not links:
            return build(self, utility, args, case_path)
        return _linked(build(self, 'env', _case_link.command([utility, *seen], case)[1:], case_path), links)
    build_utility_command.__doc__ = build.__doc__
    build_utility_command.__wrapped__ = build
    return build_utility_command


def _parallelThroughLink(build):
    def build_parallel_command(self, solver_args, case_path, np, hostfile=None):
        if _workingFolder.get() or not solver_args or not _case_link.isOpenFoamProgram(solver_args[0]):
            return build(self, solver_args, case_path, np, hostfile)
        links, case, args = _case_link.plan(_seenPath(self, case_path), _seenArgs(self, solver_args))
        if not links:
            return build(self, solver_args, case_path, np, hostfile)
        return _linked(build(self, _case_link.command(args, case), case_path, np, hostfile), links)
    build_parallel_command.__doc__ = build.__doc__
    build_parallel_command.__wrapped__ = build
    return build_parallel_command


for _executorClass in (WSLExecutor, NativeExecutor):
    _executorClass.build_solver_command = _solverThroughLink(_executorClass.build_solver_command)
    _executorClass.build_utility_command = _utilityThroughLink(_executorClass.build_utility_command)
    _executorClass.build_parallel_command = _parallelThroughLink(_executorClass.build_parallel_command)


async def _run_probe_until_ok(executor, label, cmd, timeout):
    """wsl.exe now and then exits non-zero with no output while another wsl.exe call starts at the same
    moment (a keepalive ping, a parallel probe); a silent failure is tried twice more before it counts."""
    result = await executor._run_probe(label, cmd, timeout=timeout)
    for _ in range(2):
        if result[0] == 0 or (result[1] + result[2]).strip():
            break
        await asyncio.sleep(2)
        result = await executor._run_probe(label, cmd, timeout=timeout)
    return result


# ---------------------------------------------------------------------------
# Hosted-window handover item 6: a cold WSL is started, not reported as missing. When the configured
# distribution is registered but stopped (or the WSL machine has idled out so `wsl --list` fails), it is
# started with `wsl -d <distro> -- true` and waited for (bounded, polled) before a check decides. Runtime
# plumbing only: no OpenFOAM setting is touched. One helper for the validate check, the run preflight
# (foamflow.services.local_parallel_service), the parallel-workspace refresh and the decomposition
# (foamflow.openfoam.redistribution_task).
WSL_START_TIMEOUT = 60.0        # s, the whole start (start command plus polling)
WSL_START_POLL = 2.0            # s between tries
WSL_STARTING_MESSAGE = "WSL is starting ('{distro}'), please wait..."
NOT_REGISTERED = 'is not registered'


def _onWindows() -> bool:
    return os.name == 'nt'


def _hiddenWindow() -> dict:
    return no_window_kwargs()


async def _wslCall(label: str, cmd: List[str], timeout: float) -> Tuple[int, str, str]:
    """(returncode, stdout, stderr) of a wsl.exe call, decoded (wsl.exe writes UTF-16); tracked so quitting
    ends it. Raises TimeoutError when it does not answer in ``timeout`` seconds."""
    try:
        rc, out, err = await trackedCommunicate(cmd, timeout, **_hiddenWindow())
    except asyncio.TimeoutError:
        raise TimeoutError(f'{label} timed out after {timeout:.0f}s.')
    return rc, _decode_process_output(out or b''), _decode_process_output(err or b'')


async def _wslDistros(running: bool, timeout: float, runner) -> Optional[List[str]]:
    """The registered (or running) distributions; None when wsl.exe could not list them."""
    cmd = ['wsl.exe', '--list'] + (['--running'] if running else []) + ['--quiet']
    label = 'WSL running-distribution list' if running else 'WSL distribution list'
    try:
        rc, out, _err = await runner(label, cmd, timeout)
    except (TimeoutError, asyncio.TimeoutError, OSError):
        return None
    if rc != 0:
        # `wsl -l --running` exits non-zero with "There are no running distributions."
        return [] if running else None
    return WSLExecutor._parse_wsl_distro_list(out)


def _defaultStatus(message: str) -> None:
    logging.getLogger(__name__).info('%s', message)
    try:
        from foamflow.services.environment_warmup import EnvironmentWarmup
        EnvironmentWarmup.instance().banner.emit(message)     # the main window's console line
    except Exception:  # noqa: BLE001 - no GUI (tests, CLI): the log line is the status
        pass


async def ensure_wsl_running(distro: str, *, status=None, timeout: float = None, poll: float = None,
                             runner=None) -> Tuple[bool, str]:
    """Make sure WSL distribution ``distro`` is running; (ok, reason when not ok).

    Running already: returns at once. Registered (or WSL not answering the list) but stopped: says "WSL is
    starting" through ``status`` (default: the log and the console banner), runs ``wsl -d <distro> -- true``
    and tries again every ``poll`` s until it succeeds or ``timeout`` s have passed. Not registered: says so.
    ``runner(label, cmd, timeout) -> (rc, stdout, stderr)`` replaces the wsl.exe call (tests)."""
    distro = (distro or '').strip()
    if not distro:
        return True, ''
    timeout = WSL_START_TIMEOUT if timeout is None else timeout
    poll = WSL_START_POLL if poll is None else poll
    runner = runner or _wslCall
    status = status or _defaultStatus
    log = logging.getLogger(__name__)

    running = await _wslDistros(True, 15, runner)
    if running and distro in running:
        return True, ''
    registered = await _wslDistros(False, 30, runner)
    if registered is not None and distro not in registered:
        listed = ', '.join(registered) or 'none'
        return False, f"WSL distro '{distro}' {NOT_REGISTERED} (registered: {listed})."

    status(WSL_STARTING_MESSAGE.format(distro=distro))
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    reason = ''
    while True:
        left = deadline - loop.time()
        if left <= 0:
            break
        try:
            rc, out, err = await runner(f"WSL start of '{distro}'", ['wsl.exe', '-d', distro, '--', 'true'], left)
            if rc == 0:
                log.info("WSL distro '%s' started", distro)
                return True, ''
            reason = (out + err).strip() or f'wsl.exe exited with code {rc}'
        except (TimeoutError, asyncio.TimeoutError) as e:
            reason = str(e) or 'the start command did not answer'
            break
        except OSError as e:
            return False, f"WSL could not be started: {e}"
        log.info("WSL start of '%s' not ready yet: %s", distro, reason)
        if deadline - loop.time() <= poll:
            break
        await asyncio.sleep(poll)
    return False, (f"WSL distro '{distro}' did not start within {timeout:.0f} s"
                   + (f': {reason}' if reason else '.'))


async def ensureWslRunningFor(executor, *, status=None) -> Tuple[bool, str]:
    """ensure_wsl_running for ``executor`` when it is a WSL executor with a distro; (True, '') otherwise."""
    if not isinstance(executor, WSLExecutor) or not _onWindows():
        return True, ''
    distro = (getattr(getattr(executor, '_config', None), 'wsl_distro', '') or '').strip()
    if not distro:
        return True, ''
    ok, reason = await ensure_wsl_running(distro, status=status)
    if not ok and NOT_REGISTERED in reason:
        return True, ''         # nothing to start: OpenFOAM validation names it with its own advice
    return ok, reason


_distroRegisteredOnly = WSLExecutor._validate_configured_distro_registered


async def _distroRegisteredAndStarted(self) -> Optional[ValidationResult]:
    result = await _distroRegisteredOnly(self)
    distro = (self._config.wsl_distro or '').strip()
    if result is None or not distro or not (result.error_message or '').startswith('WSL is not ready'):
        return result
    ok, reason = await ensure_wsl_running(distro)
    if not ok:
        return ValidationResult(valid=False, error_message=f'{result.error_message} {reason}'.strip())
    return await _distroRegisteredOnly(self)


_distroRegisteredAndStarted.__doc__ = _distroRegisteredOnly.__doc__
_distroRegisteredAndStarted.__wrapped__ = _distroRegisteredOnly
WSLExecutor._validate_configured_distro_registered = _distroRegisteredAndStarted

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402


# ---------------------------------------------------------------------------
# R11.24 S (start-up WSL user probe): `id -u` and the case-folder write test need no OpenFOAM.
#
# Both ran through _bash_wrapper, i.e. `bash -c 'source /opt/openfoam13/etc/bashrc && id -u'`. Sourcing
# the bashrc runs foamCleanPath over every PATH entry, and WSL interop appends the whole Windows PATH
# (71 entries on the test PC, most under /mnt/c, read over 9P): 2.5-2.9 s on a warm distro, 5.9 s on a
# cold one, longer still while other programs (FoamMesh's own bashrc probes, a solver) load the same
# distro -- the "WSL user probe (id -u)" that was seen still running at start-up. Measured on the same
# distro: `wsl.exe -d <d> -u <u> -e id -u` takes 0.22 s warm and 1.7 s cold. Both probes now run
# without the bashrc; the probes that need OpenFOAM (WM_PROJECT_VERSION, foamRun -help) still source
# it. Appended so no register-cited line moves (FF-H712).
def userIdCommand(executor) -> List[str]:
    """argv printing the uid that runs OpenFOAM commands for ``executor``, without the OpenFOAM bashrc."""
    if isinstance(executor, WSLExecutor):
        return executor._wsl_prefix() + ['id', '-u']
    if isinstance(executor, NativeExecutor):
        return ['id', '-u']
    return executor._bash_wrapper('id -u')


def plainShellCommand(executor, inner_cmd: str) -> List[str]:
    """argv running ``inner_cmd`` in a plain POSIX shell of ``executor`` (the OpenFOAM bashrc not sourced)."""
    if isinstance(executor, WSLExecutor):
        return executor._wsl_prefix() + ['sh', '-c', inner_cmd]
    if isinstance(executor, NativeExecutor):
        return ['sh', '-c', inner_cmd]
    return executor._bash_wrapper(inner_cmd)
