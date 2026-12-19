# -*- coding: utf-8 -*-
"""Single-workstation OpenFOAM/MPI validation and command planning.

This module is intentionally scheduler-free.  It is the V1 boundary between
GUI/project configuration and the local native, WSL, or container executor.
"""

from __future__ import annotations

import asyncio
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Sequence

from foamflow_core.environment_manager import EnvironmentManager


@dataclass(frozen=True)
class PreflightCheck:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class LocalParallelPreflightResult:
    valid: bool
    ranks: int
    available_cpus: int
    environment: str
    command_preview: str = ''
    mpi_version: str = ''
    checks: tuple[PreflightCheck, ...] = field(default_factory=tuple)

    @property
    def errors(self) -> tuple[str, ...]:
        return tuple(check.detail for check in self.checks if not check.passed)

    @property
    def summary(self) -> str:
        if self.valid:
            mode = 'serial' if self.ranks == 1 else f'local MPI ({self.ranks} processes)'
            return f'{self.environment}: {mode} preflight passed.'
        return '\n'.join(self.errors) or 'Local execution preflight failed.'


class LocalParallelService:
    """Preflight and command preview for local serial/MPI execution."""

    PROBE_TIMEOUT_SECONDS = 30
    # R11.20 F7: a WSL VM still starting (or under a running solver) can miss one 30 s window; retry longer.
    PROBE_RETRY_TIMEOUTS = (30, 90)
    PARALLEL_TOOLS = ('mpirun', 'decomposePar', 'reconstructPar')

    @staticmethod
    def host_cpu_count() -> int:
        return max(1, int(os.cpu_count() or 1))

    @staticmethod
    def _environment_name(executor) -> str:
        config = getattr(executor, '_config', None)
        mode = getattr(config, 'exec_mode', '') or executor.__class__.__name__.replace('Executor', '').lower()
        if mode == 'wsl':
            distro = getattr(config, 'wsl_distro', '')
            return f'WSL ({distro})' if distro else 'WSL'
        if mode == 'container':
            engine = getattr(config, 'container_engine', 'container')
            return f'Container ({engine})'
        return 'Native Linux' if mode == 'native' else str(mode)

    @staticmethod
    def _normalise_tools(tools: Iterable[str]) -> tuple[str, ...]:
        result = []
        for tool in tools:
            name = str(tool or '').strip()
            if not name or '/' in name or '\\' in name:
                continue
            if name not in result:
                result.append(name)
        return tuple(result)

    @classmethod
    def _probe_script(cls, tools: Sequence[str]) -> str:
        quoted = ' '.join(shlex.quote(tool) for tool in tools)
        return (
            "CPU=$(getconf _NPROCESSORS_ONLN 2>/dev/null || nproc 2>/dev/null || echo 0); "
            "printf 'FOAMFLOW_CPU=%s\\n' \"$CPU\"; "
            # R11.19: physical cores (unique core,socket pairs). Open MPI's default slot count
            # is one per processor CORE, not per hardware thread ("not enough slots" otherwise).
            "CORES=$(lscpu -p=CORE,SOCKET 2>/dev/null | grep -v '^#' | sort -u | wc -l); "
            "printf 'FOAMFLOW_CORES=%s\\n' \"$CORES\"; "
            f"for T in {quoted}; do "
            "if command -v \"$T\" >/dev/null 2>&1; then "
            "printf 'FOAMFLOW_TOOL=%s:OK\\n' \"$T\"; "
            "else printf 'FOAMFLOW_TOOL=%s:MISSING\\n' \"$T\"; fi; done; "
            "if command -v mpirun >/dev/null 2>&1; then "
            "V=$(mpirun --version 2>&1 | head -1); "
            "printf 'FOAMFLOW_MPI=%s\\n' \"$V\"; fi"
        )

    @classmethod
    async def _run_target_probe(cls, executor, case_path: Path,
                                tools: Sequence[str]) -> tuple[int, str]:
        timeouts = cls.PROBE_RETRY_TIMEOUTS or (cls.PROBE_TIMEOUT_SECONDS,)
        for attempt, timeout in enumerate(timeouts):
            try:
                return await cls._run_target_probe_once(executor, case_path, tools, timeout)
            except TimeoutError:
                if attempt == len(timeouts) - 1:
                    raise

    @classmethod
    async def _run_target_probe_once(cls, executor, case_path: Path,
                                     tools: Sequence[str], timeout: int) -> tuple[int, str]:
        script = cls._probe_script(tools)
        cmd = executor.build_utility_command('sh', ['-c', script], case_path)
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            env=executor.get_env(),
            cwd=case_path,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, **no_window_kwargs(),
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise TimeoutError(
                f'Local execution preflight timed out after {timeout} seconds.'
            ) from exc
        output = (stdout + stderr).decode('utf-8', errors='replace')
        return int(proc.returncode or 0), output

    @staticmethod
    def _parse_probe_cores(output: str) -> int:
        """R11.19: the physical core count the probe printed (FOAMFLOW_CORES), 0 when unknown."""
        for raw_line in output.splitlines():
            line = raw_line.strip()
            if line.startswith('FOAMFLOW_CORES='):
                try:
                    return max(0, int(line.partition('=')[2].strip()))
                except ValueError:
                    return 0
        return 0

    @staticmethod
    def _parse_probe(output: str) -> tuple[int, dict[str, bool], str]:
        cpus = 0
        tools: dict[str, bool] = {}
        mpi_version = ''
        for raw_line in output.splitlines():
            line = raw_line.strip()
            if line.startswith('FOAMFLOW_CPU='):
                try:
                    cpus = max(0, int(line.partition('=')[2]))
                except ValueError:
                    cpus = 0
            elif line.startswith('FOAMFLOW_TOOL='):
                payload = line.partition('=')[2]
                name, _, status = payload.rpartition(':')
                if name:
                    tools[name] = status == 'OK'
            elif line.startswith('FOAMFLOW_MPI='):
                mpi_version = line.partition('=')[2].strip()
        return cpus, tools, mpi_version

    @classmethod
    async def executable_exists(cls, executable: str, case_path: Path) -> bool:
        """Lightweight target-executor lookup used before the full preflight."""
        name = str(executable or "").strip()
        if not name or "/" in name or "\\" in name:
            return False
        try:
            executor = EnvironmentManager.instance().get_executor()
            returncode, output = await cls._run_target_probe(executor, Path(case_path), (name,))
            _, tools, _ = cls._parse_probe(output)
            return returncode == 0 and tools.get(name, False)
        except Exception:
            return False

    @classmethod
    async def preflight(
        cls,
        ranks: int,
        case_path: Optional[Path] = None,
        required_tools: Iterable[str] = (),
        solver_args: Optional[Sequence[str]] = None,
    ) -> LocalParallelPreflightResult:
        checks: list[PreflightCheck] = []
        try:
            ranks = int(ranks)
        except (TypeError, ValueError):
            ranks = 0
        checks.append(PreflightCheck(
            'rank_count', ranks >= 1,
            'MPI process count must be a positive integer.' if ranks < 1 else f'{ranks} process(es) selected.',
        ))

        try:
            executor = EnvironmentManager.instance().get_executor()
        except Exception as exc:
            checks.append(PreflightCheck(
                'executor', False, f'Local OpenFOAM executor is not configured: {exc}'))
            return LocalParallelPreflightResult(False, ranks, 0, 'Unconfigured', checks=tuple(checks))
        environment = cls._environment_name(executor)
        root = Path(case_path or Path.cwd()).resolve()
        if not root.is_dir():
            checks.append(PreflightCheck('case_path', False, f'Case path does not exist: {root}'))
            return LocalParallelPreflightResult(False, ranks, 0, environment, checks=tuple(checks))

        try:
            validation = await executor.validate()
        except Exception as exc:
            checks.append(PreflightCheck(
                'openfoam', False, f'OpenFOAM environment validation failed: {exc}'))
            return LocalParallelPreflightResult(
                False, ranks, 0, environment, checks=tuple(checks))
        checks.append(PreflightCheck(
            'openfoam', validation.valid,
            (f'OpenFOAM {validation.version_string or "environment"} is available.'
             if validation.valid else validation.error_message or 'OpenFOAM validation failed.'),
        ))
        if not validation.valid or ranks < 1:
            return LocalParallelPreflightResult(False, ranks, 0, environment, checks=tuple(checks))

        tools = list(cls._normalise_tools(required_tools))
        if ranks > 1:
            for tool in cls.PARALLEL_TOOLS:
                if tool not in tools:
                    tools.append(tool)

        available_cpus = cls.host_cpu_count()
        mpi_version = ''
        physical_cores = 0
        if tools or ranks > 1:
            try:
                returncode, output = await cls._run_target_probe(executor, root, tools)
                target_cpus, tool_status, mpi_version = cls._parse_probe(output)
                physical_cores = cls._parse_probe_cores(output)
                if target_cpus:
                    available_cpus = target_cpus
                checks.append(PreflightCheck(
                    'probe', returncode == 0,
                    'Execution-environment probe completed.' if returncode == 0
                    else f'Execution-environment probe failed with exit code {returncode}.',
                ))
                for tool in tools:
                    present = tool_status.get(tool, False)
                    checks.append(PreflightCheck(
                        f'tool:{tool}', present,
                        f'{tool} is available.' if present else f'Required executable is missing: {tool}',
                    ))
            except Exception as exc:
                checks.append(PreflightCheck('probe', False, str(exc)))

        within_capacity = ranks <= available_cpus
        checks.append(PreflightCheck(
            'cpu_capacity', within_capacity,
            (f'{available_cpus} logical CPU(s) available.' if within_capacity
             else f'{ranks} MPI processes were requested, but the execution environment reports '
                  f'{available_cpus} logical CPU(s).'),
        ))
        slot_problem = mpi_slot_problem(ranks, physical_cores, available_cpus, mpi_version)
        if within_capacity and slot_problem:
            checks.append(PreflightCheck('mpi_slots', False, slot_problem))

        preview = ''
        try:
            args = list(solver_args or ['foamRun'])
            cmd = (executor.build_parallel_command(args, root, ranks)
                   if ranks > 1 else executor.build_solver_command(args, root))
            preview = shlex.join(str(part) for part in cmd)
            checks.append(PreflightCheck('command', True, 'Execution command was generated.'))
        except Exception as exc:
            checks.append(PreflightCheck('command', False, f'Cannot build execution command: {exc}'))

        valid = all(check.passed for check in checks)
        return LocalParallelPreflightResult(
            valid, ranks, available_cpus, environment, preview, mpi_version, tuple(checks)
        )


def mpi_slot_problem(ranks: int, physical_cores: int, logical_cpus: int, mpi_version: str) -> str:
    """R11.19: why Open MPI would refuse ``mpirun -np <ranks>`` here, or ''.

    FoamFlow launches ``mpirun -np N`` with no hostfile, --oversubscribe or
    --use-hwthread-cpus, so Open MPI allows one slot per processor CORE and stops
    "There are not enough slots available in the system to satisfy the N slots"
    when N is larger, although the logical CPU count (hardware threads) is not
    exceeded. Checked only for Open MPI (its --version names it) and a known
    core count."""
    version = str(mpi_version or '').lower()
    if ranks <= 1 or physical_cores <= 0 or ranks <= physical_cores:
        return ''
    if 'open mpi' not in version and 'openrte' not in version and 'open-mpi' not in version:
        return ''
    return (f'{ranks} MPI processes were requested, but Open MPI starts at most {physical_cores} here: '
            f'one per processor core ({physical_cores} cores, {logical_cpus} logical CPUs), and '
            f'mpirun would stop "not enough slots available". Set the number of processes to '
            f'{physical_cores} or fewer (Parallel Environment, or the API parallel.environment.set np).')


# --------------------------------------------------------------------------- #
# Host environment: before the preflight of a run the machine another program looks after is searched
# for (once; services.host_marker does nothing in every other case), and a missing tool of an
# environment another program looks after is named with where to repair it. EOF override.
# --------------------------------------------------------------------------- #
_preflightOwn = LocalParallelService.preflight.__func__


async def _preflightOfSession(cls, ranks, case_path=None, required_tools=(), solver_args=None):
    import logging
    from dataclasses import replace
    from foamflow.services import host_marker
    from foamflow_core.environment_manager import hostRepairText
    try:
        await host_marker.ensure(full=True, again=False)
    except Exception:  # noqa: BLE001 - the preflight itself reports an environment that does not work
        logging.getLogger(__name__).debug('The machine another program looks after was not searched for', exc_info=True)
    result = await _preflightOwn(cls, ranks, case_path, required_tools, solver_args)
    repair = hostRepairText()
    missing = [i for i, check in enumerate(result.checks)
               if not check.passed and (check.name in ('executor', 'probe') or check.name.startswith('tool:'))]
    if not repair or not missing:
        return result
    checks = list(result.checks)
    checks[missing[-1]] = replace(checks[missing[-1]], detail=f'{checks[missing[-1]].detail}\n{repair}')
    return replace(result, checks=tuple(checks))


_preflightOfSession.__doc__ = _preflightOwn.__doc__
_preflightOfSession.__wrapped__ = _preflightOwn
LocalParallelService.preflight = classmethod(_preflightOfSession)


# --------------------------------------------------------------------------- #
# Hosted-window handover item 6: a cold WSL is started before the preflight decides (the run, Parallel >
# Environment Apply and the parallel-workspace refresh all come here). "WSL is starting" goes to the log and
# the console; not ready is reported only when the start fails or runs out of time, with the reason.
# --------------------------------------------------------------------------- #
_preflightOnWarmWsl = LocalParallelService.preflight.__func__


async def _preflightStartingWsl(cls, ranks, case_path=None, required_tools=(), solver_args=None):
    from foamflow_core.environment_manager import ensureWslRunningFor
    try:
        executor = EnvironmentManager.instance().get_executor()
    except Exception:  # noqa: BLE001 - the preflight itself reports an unconfigured executor
        executor = None
    if executor is not None:
        ok, reason = await ensureWslRunningFor(executor)
        if not ok:
            try:
                ranks = int(ranks)
            except (TypeError, ValueError):
                ranks = 0
            return LocalParallelPreflightResult(
                False, ranks, 0, cls._environment_name(executor),
                checks=(PreflightCheck('wsl', False, f'WSL is not ready: {reason}'),))
    return await _preflightOnWarmWsl(cls, ranks, case_path, required_tools, solver_args)


_preflightStartingWsl.__doc__ = _preflightOnWarmWsl.__doc__
_preflightStartingWsl.__wrapped__ = _preflightOnWarmWsl
LocalParallelService.preflight = classmethod(_preflightStartingWsl)

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
