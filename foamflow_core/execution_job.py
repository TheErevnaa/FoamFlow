# -*- coding: utf-8 -*-
"""Scheduler-neutral execution-job contract with a V1 local implementation."""

from __future__ import annotations

import asyncio
import os
import platform
import signal
import subprocess
from abc import ABC, abstractmethod
from enum import Enum
from pathlib import Path
from typing import Mapping, Optional, Sequence

import psutil


class ExecutionJobState(Enum):
    CREATED = 'CREATED'
    RUNNING = 'RUNNING'
    COMPLETED = 'COMPLETED'
    FAILED = 'FAILED'
    CANCELLED = 'CANCELLED'


class ExecutionJob(ABC):
    """Lifecycle used by V1 local processes and future queued backends."""

    @abstractmethod
    async def start(self) -> None:
        pass

    @abstractmethod
    async def wait(self) -> int:
        pass

    @abstractmethod
    def query(self) -> ExecutionJobState:
        pass

    @abstractmethod
    async def cancel(self) -> None:
        pass

    @abstractmethod
    def log_paths(self) -> tuple[Path, Path]:
        pass

    @abstractmethod
    def collect_result(self) -> dict:
        pass


class LocalProcessJob(ExecutionJob):
    """Immediate, single-workstation process implementation for FoamFlow V1."""

    def __init__(self, command: Sequence[str], cwd: Path,
                 environment: Optional[Mapping[str, str]] = None,
                 stdout_path: Optional[Path] = None,
                 stderr_path: Optional[Path] = None):
        self.command = tuple(str(part) for part in command)
        self.cwd = Path(cwd).resolve()
        self.environment = dict(environment) if environment is not None else None
        self.stdout_path = Path(stdout_path or self.cwd / 'stdout.log')
        self.stderr_path = Path(stderr_path or self.cwd / 'stderr.log')
        self._process: Optional[asyncio.subprocess.Process] = None
        self._state = ExecutionJobState.CREATED
        self._returncode: Optional[int] = None
        self._cancel_requested = False
        self._stdout_stream = None
        self._stderr_stream = None

    async def start(self) -> None:
        if self._state is not ExecutionJobState.CREATED:
            raise RuntimeError('A local execution job can be started only once.')
        if not self.cwd.is_dir():
            raise FileNotFoundError(f'Execution directory does not exist: {self.cwd}')
        self.stdout_path.parent.mkdir(parents=True, exist_ok=True)
        self.stderr_path.parent.mkdir(parents=True, exist_ok=True)
        self._stdout_stream = self.stdout_path.open('wb')
        self._stderr_stream = self.stderr_path.open('wb')
        options = {}
        if platform.system() == 'Windows':
            options['creationflags'] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options['start_new_session'] = True
        try:
            self._process = await asyncio.create_subprocess_exec(
                *self.command,
                cwd=self.cwd,
                env=self.environment,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=self._stdout_stream,
                stderr=self._stderr_stream,
                **no_window_kwargs(options.pop('creationflags', 0)), **options,
            )
            self._state = ExecutionJobState.RUNNING
        except Exception:
            self._close_streams()
            raise

    async def wait(self) -> int:
        if self._process is None:
            raise RuntimeError('The local execution job has not been started.')
        self._returncode = await self._process.wait()
        self._close_streams()
        if self._cancel_requested:
            self._state = ExecutionJobState.CANCELLED
        elif self._returncode == 0:
            self._state = ExecutionJobState.COMPLETED
        else:
            self._state = ExecutionJobState.FAILED
        return self._returncode

    def query(self) -> ExecutionJobState:
        if self._process is not None and self._state is ExecutionJobState.RUNNING:
            if self._process.returncode is not None:
                self._returncode = self._process.returncode
                self._state = (
                    ExecutionJobState.CANCELLED if self._cancel_requested
                    else ExecutionJobState.COMPLETED if self._returncode == 0
                    else ExecutionJobState.FAILED
                )
                self._close_streams()
        return self._state

    async def cancel(self) -> None:
        process = self._process
        if process is None or self.query() is not ExecutionJobState.RUNNING:
            return
        self._cancel_requested = True
        if platform.system() != 'Windows':
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        else:
            try:
                parent = psutil.Process(process.pid)
                targets = parent.children(recursive=True) + [parent]
                for target in reversed(targets):
                    try:
                        target.terminate()
                    except psutil.NoSuchProcess:
                        pass
            except psutil.NoSuchProcess:
                pass
        try:
            await asyncio.wait_for(process.wait(), timeout=3)
        except asyncio.TimeoutError:
            if platform.system() != 'Windows':
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            await process.wait()
        self._returncode = process.returncode
        self._state = ExecutionJobState.CANCELLED
        self._close_streams()

    def log_paths(self) -> tuple[Path, Path]:
        return self.stdout_path, self.stderr_path

    def collect_result(self) -> dict:
        return {
            'state': self.query().value,
            'returncode': self._returncode,
            'stdout': str(self.stdout_path),
            'stderr': str(self.stderr_path),
            'pid': self._process.pid if self._process is not None else None,
        }

    def _close_streams(self):
        for stream in (self._stdout_stream, self._stderr_stream):
            if stream is not None and not stream.closed:
                stream.close()

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
