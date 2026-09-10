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
        asyncio.ensure_future(self._warmUp())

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
        asyncio.ensure_future(self._ping())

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
    if platform.system() == 'Windows':
        return {
            'creationflags': subprocess.CREATE_NO_WINDOW,
        }
    return {}
