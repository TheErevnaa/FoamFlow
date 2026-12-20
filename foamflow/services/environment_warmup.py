#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Keeps the OpenFOAM execution environment warm from GUI startup.

A WSL (or container) backend pays a cold-start cost the first time it is
touched after the VM/distro has idled out — several seconds the user would
otherwise wait for when they click Run. This service:

  * fires one async warm-up probe at startup that boots the distro, sources the
    OpenFOAM bashrc, and captures the version (so Run lands on a hot environment
    and the console can show a "ready" banner immediately); and
  * pings the backend periodically so WSL2 does not idle the VM back down while
    the GUI is open.

Everything runs off the GUI thread (async subprocess / the qasync loop) and
fails silently — warm-up is purely an optimization, never a gate on Run.
"""

import asyncio
import logging
import platform
import subprocess

from PySide6.QtCore import QObject, QTimer, Signal
from foamflow.core_utils import tasks
from foamflow_core.no_window import no_window_kwargs

logger = logging.getLogger(__name__)

# Safely under WSL2's default vmIdleTimeout so the distro stays resident.
_KEEPALIVE_INTERVAL_MS = 35_000


class EnvironmentWarmup(QObject):
    warmed = Signal(str)        # version string (e.g. "13")
    warmupFailed = Signal(str)  # error message (UI shows this non-intrusively)
    banner = Signal(str)        # human-readable readiness line for the console

    _instance = None

    @classmethod
    def instance(cls) -> 'EnvironmentWarmup':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        super().__init__()
        self._warm = False
        self._version = None
        self._started = False
        self._pinging = False
        self._keepalive = None

    def isWarm(self) -> bool:
        return self._warm

    def version(self):
        return self._version

    # ------------------------------------------------------------------ start
    def start(self):
        """Idempotent. Schedules the warm-up probe and starts the keepalive."""
        if self._started:
            return
        try:
            loop = asyncio.get_event_loop()
            if not loop.is_running():
                raise RuntimeError('no running event loop')
        except RuntimeError as e:
            # No qasync loop yet (e.g. tests) — skip silently; warm-up is optional.
            logger.debug('Environment warm-up not started: %s', e)
            return

        self._started = True
        tasks.spawn(self._warmUp(), owner=self, name='environment warm-up')

        if self._execMode() == 'wsl':
            self._keepalive = QTimer(self)
            self._keepalive.setInterval(_KEEPALIVE_INTERVAL_MS)
            self._keepalive.timeout.connect(self._onKeepaliveTick)
            self._keepalive.start()

    def stop(self):
        if self._keepalive is not None:
            self._keepalive.stop()

    def reload(self):
        """Re-warm after the user changes solver-environment settings."""
        self._warm = False
        self._version = None
        self._started = False
        self.stop()
        self.start()

    # ------------------------------------------------------------------ probe
    async def _warmUp(self):
        mode = self._execMode()
        try:
            from foamflow_core.environment_manager import EnvironmentManager
            executor = EnvironmentManager.instance().get_executor()
            # validate() boots the distro, sources bashrc and confirms foamRun —
            # exactly the work that would otherwise happen on the first Run.
            result = await executor.validate()
        except Exception as e:
            logger.debug('Environment warm-up probe failed: %s', e)
            self.warmupFailed.emit(str(e))
            return

        if result.valid:
            self._warm = True
            self._version = result.version_string or '13'
            label = {'wsl': 'WSL', 'native': 'Native', 'container': 'Container'}.get(mode, mode.upper())
            self.banner.emit(f'OpenFOAM v{self._version} ready  •  {label} environment warm.')
            self.warmed.emit(self._version)
        else:
            logger.debug('Environment warm-up invalid: %s', result.error_message)
            self.warmupFailed.emit(result.error_message)

    # -------------------------------------------------------------- keepalive
    def _onKeepaliveTick(self):
        if self._pinging:
            return
        self._pinging = True
        tasks.spawn(self._ping(), owner=self, name='WSL keepalive ping')

    async def _ping(self):
        try:
            from foamflow.coredb.app_settings import AppSettings
            cmd = ['wsl.exe']
            distro = AppSettings.getV13WslDistro()
            if distro:
                cmd += ['-d', distro]
            cmd += ['true']
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                **_no_window_kwargs(),
            )
            await asyncio.wait_for(proc.wait(), timeout=15)
        except Exception as e:
            logger.debug('WSL keepalive ping failed: %s', e)
        finally:
            self._pinging = False

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _execMode() -> str:
        try:
            from foamflow.coredb.app_settings import AppSettings
            return AppSettings.getV13ExecMode()
        except Exception:
            return ''


def _no_window_kwargs() -> dict:
    """The shared foamflow_core.no_window helper; kept under this name for the ping launches."""
    return no_window_kwargs()


# ---------------------------------------------------------------------------
# W4 REP (S-OVR): quitting while a warm-up probe or keepalive ping is running.
#
# Quitting while a probe's subprocess was in flight left its process wait and
# pipe reads pending in the IOCP proactor, and qasync's loop close never
# returned (foamflow_core.environment_manager.killProbes says why).
# ``shutdown`` stops the keepalive, cancels the warm-up and ping tasks, kills
# their process trees and waits (bounded) until the loop has seen them end; a
# caller awaits it before stopping the loop (App.quit).
_warmupTasks = set()
_warmUpUntracked = EnvironmentWarmup._warmUp


async def _warmUpTracked(self):
    task = asyncio.current_task()
    if task is not None:
        _warmupTasks.add(task)
    try:
        return await _warmUpUntracked(self)
    finally:
        _warmupTasks.discard(task)


async def _pingTracked(self):
    from foamflow_core.environment_manager import _inFlightProbes, _killTree
    task = asyncio.current_task()
    if task is not None:
        _warmupTasks.add(task)
    proc = None
    try:
        from foamflow.coredb.app_settings import AppSettings
        cmd = ['wsl.exe']
        distro = AppSettings.getV13WslDistro()
        if distro:
            cmd += ['-d', distro]
        cmd += ['true']
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            **_no_window_kwargs(),
        )
        _inFlightProbes.add(proc)
        await asyncio.wait_for(proc.wait(), timeout=15)
    except asyncio.CancelledError:
        if proc is not None and proc.returncode is None:
            _killTree(proc.pid)
        raise
    except Exception as e:
        logger.info('WSL keepalive ping failed: %s', e)
    finally:
        if proc is not None:   # a ping that timed out (WSL hung) is ended: it must not pile up, one per tick
            (_killTree(proc.pid) if proc.returncode is None else None); _inFlightProbes.discard(proc)
        _warmupTasks.discard(task)
        _clearPing(self, task)


async def _shutdown(self, timeout: float = 5.0) -> None:
    """End the warm-up's in-flight probes before the event loop stops."""
    from foamflow_core.environment_manager import closeProbes
    self.stop()
    tasks = [t for t in _warmupTasks if not t.done()]
    for t in tasks:
        t.cancel()
    procs = closeProbes()      # and refuse new probes: a validate would start its next one
    waits = [asyncio.ensure_future(p.wait()) for p in procs if p.returncode is None]
    pending = tasks + waits
    if pending:
        await asyncio.wait(pending, timeout=timeout)
    await asyncio.sleep(0.2)     # the pipe transports see EOF and close


def _hasInFlight(self) -> bool:
    from foamflow_core.environment_manager import _inFlightProbes
    return any(not t.done() for t in _warmupTasks) or bool(_inFlightProbes)


_warmUpTracked.__doc__ = _warmUpUntracked.__doc__
EnvironmentWarmup._warmUp = _warmUpTracked
EnvironmentWarmup._ping = _pingTracked
EnvironmentWarmup.shutdown = _shutdown
EnvironmentWarmup.hasInFlight = _hasInFlight


# --------------------------------------------------------------------------- #
# Host environment: before the first probe, FoamFlow on its own in managed WSL mode looks whether
# another program already looks after an OpenFOAM machine here (services.host_marker; it does nothing
# in every other case). The probe then runs on the machine that is used.
# --------------------------------------------------------------------------- #
_warmUpWithoutMarker = EnvironmentWarmup._warmUp


async def _warmUpAfterMarker(self):
    from foamflow.services import host_marker
    task = asyncio.current_task()
    if task is not None:
        _warmupTasks.add(task)          # quitting ends the search as it ends the probe
    try:
        await host_marker.ensure(again=False)
    except Exception as e:  # noqa: BLE001 - warm-up is an optimization, never a gate
        logger.debug('marker search failed: %s', e)
    return await _warmUpWithoutMarker(self)


_warmUpAfterMarker.__doc__ = _warmUpUntracked.__doc__
EnvironmentWarmup._warmUp = _warmUpAfterMarker


# --------------------------------------------------------------------------- #
# Hosted-window handover item 5: the keepalive never stops for good.
#
# The tick used to spawn the ping task straight from the QTimer. When that timer fired inside a nested Qt
# event loop run by another asyncio task (a modal dialog awaited in a coroutine), qasync refused to step the
# new task ("Cannot enter into task ... while another task ... is being executed"): the ping coroutine never
# ran, its ``finally`` never cleared ``_pinging``, and no ping was sent again in that session.
#
# Now the tick (1) treats a flag older than the ping timeout (or whose task is done) as stale and clears it,
# (2) starts the ping from ``loop.call_soon`` and only when no other task is executing, and (3) clears the
# flag from the task's done-callback however the task ends. A skipped tick and a failed ping log at INFO.
# --------------------------------------------------------------------------- #
import time as _time  # noqa: E402

_PING_TIMEOUT_S = 15.0                      # _pingTracked's wait_for timeout
_STALE_AFTER_S = _PING_TIMEOUT_S + 5.0      # a ping flag older than this has lost its task


def _clearPing(self, task=None) -> None:
    """Clear the ping flag; with ``task``, only when it is still the current ping's (a late stale task
    must not clear a newer ping's flag)."""
    if task is not None and getattr(self, '_pingTask', None) not in (None, task):
        return
    self._pinging = False
    self._pingTask = None
    self._pingSince = None


def _onPingDone(self, task) -> None:
    if task.cancelled():
        logger.info('WSL keepalive ping was cancelled')
    else:
        exc = task.exception()
        if exc is not None:
            logger.info('WSL keepalive ping failed: %s', exc)
    _clearPing(self, task)


def _keepaliveTickWatched(self):
    now = _time.monotonic()
    if self._pinging:
        task = getattr(self, '_pingTask', None)
        since = getattr(self, '_pingSince', None)
        stale = since is None or now - since > _STALE_AFTER_S or (task is not None and task.done())
        if not stale:
            logger.info('WSL keepalive tick skipped: the previous ping is still running (%.0f s)', now - since)
            return
        logger.info('WSL keepalive: the previous ping never finished; its flag is cleared and a new ping sent')
        if task is not None and not task.done():
            task.cancel()
        _clearPing(self)
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError as e:
        logger.info('WSL keepalive tick skipped: no event loop (%s)', e)
        return
    self._pinging = True
    self._pingTask = None
    self._pingSince = now
    try:
        loop.call_soon(_startPing, self)
    except RuntimeError as e:          # loop closed
        logger.info('WSL keepalive tick skipped: %s', e)
        _clearPing(self)


def _startPing(self):
    """Spawn the ping from a plain loop callback, never inside another running task."""
    try:
        busy = asyncio.current_task()
    except RuntimeError:
        busy = None
    if busy is not None:
        logger.info('WSL keepalive tick skipped: another task (%s) is executing; the next tick pings',
                    busy.get_name() if hasattr(busy, 'get_name') else busy)
        _clearPing(self)
        return
    try:
        task = tasks.spawn(self._ping(), owner=self, name='WSL keepalive ping', report=False)
    except Exception as e:  # noqa: BLE001 - the keepalive must survive a refused start
        logger.info('WSL keepalive ping could not start: %s', e)
        _clearPing(self)
        return
    self._pingTask = task
    task.add_done_callback(lambda t, s=self: _onPingDone(s, t))


EnvironmentWarmup._onKeepaliveTick = _keepaliveTickWatched
