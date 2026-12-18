# -*- coding: utf-8 -*-
"""The discovery file: how a program on this PC finds a running window's
local API.

Two places, under the user's settings folder (``~/.FoamFlow``):

* ``local-api/<pid>.json`` -- one file per running window, so several
  windows never overwrite each other;
* ``local-api.json`` -- the same content for the window that started its API
  last (the name a single-window client reads first). When that window
  exits, the file is pointed at another running window, or removed.

Content (``format`` 1)::

    {"format": 1, "api": "v1", "endpoint": "http://127.0.0.1:<port>",
     "host": "127.0.0.1", "port": <int>, "token": "<pairing token>",
     "pid": <int>, "version": "...", "build": <int>, "commit": "...",
     "project_folder": "<--project-folder>" | null, "hosted": <bool>,
     "started_utc": "2026-11-17T10:00:00Z", "started_epoch": <float>}

``pid`` is always this window's own process id, so a host that recorded the
pid of the window it shows (``FOAMFLOW_HOST_WINDOW_FILE``; ``hosted`` is then
true) can tell its window from one started by hand.

Each file is written to a temporary name and renamed into place (atomic on
the same volume), created with mode 0600. On Windows the mode cannot narrow
access; the file inherits the access list of the user's profile folder,
which only the user (and administrators) can read. The token is never
logged.

Stale files (a pid that no longer runs, or a pid that now belongs to a
process started after the file was written) are removed when an API starts.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

FORMAT = 1
DISCOVERY_NAME = 'local-api.json'
PER_PID_DIR = 'local-api'


def default_folder() -> Path:
    try:
        from foamflow.coredb.app_settings import AppSettings
        return Path(AppSettings.settingsPath())
    except Exception:                    # noqa: BLE001 - settings not set up (tests, tools)
        return Path.home() / '.FoamFlow'


# --------------------------------------------------------------------------- process liveness
def _process_start_epoch(pid: int) -> Optional[float]:
    """When ``pid`` started (seconds since the epoch), None when it does not
    run or cannot be asked."""
    if pid <= 0:
        return None
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:
                return None                      # 259 = STILL_ACTIVE
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                return 0.0                       # alive, start unknown
            created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            return created / 1e7 - 11644473600.0
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        return 0.0
    except OSError:
        return None
    return 0.0


def pid_alive(pid: int, started_epoch: Optional[float] = None) -> bool:
    """``pid`` runs and (when ``started_epoch`` is given) is the same process
    that wrote the file: it did not start after the file's time."""
    start = _process_start_epoch(int(pid))
    if start is None:
        return False
    if started_epoch and start and start > float(started_epoch) + 2.0:
        return False                             # the pid was reused by a newer process
    return True


# --------------------------------------------------------------------------- files
def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(json.dumps(payload, indent=2, sort_keys=True) + '\n')
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def read(path: Path) -> Optional[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _is_live(data: Optional[dict]) -> bool:
    if not data:
        return False
    try:
        return pid_alive(int(data.get('pid', 0)), data.get('started_epoch'))
    except (TypeError, ValueError):
        return False


class Discovery:
    """The discovery files of this window's API."""

    def __init__(self, folder: Optional[Path] = None, *, explicit_file: Optional[Path] = None,
                 pid: Optional[int] = None):
        self.folder = Path(folder) if folder is not None else default_folder()
        self.explicit_file = Path(explicit_file) if explicit_file else None
        self.pid = pid or os.getpid()
        self.written: list = []

    @property
    def shared_file(self) -> Path:
        return self.explicit_file or self.folder / DISCOVERY_NAME

    @property
    def own_file(self) -> Optional[Path]:
        return None if self.explicit_file else self.folder / PER_PID_DIR / f'{self.pid}.json'

    def payload(self, *, port: int, token: str, info: dict) -> dict:
        now = time.time()
        return {'format': FORMAT, 'api': 'v1', 'endpoint': f'http://127.0.0.1:{port}', 'host': '127.0.0.1',
                'port': int(port), 'token': token, 'pid': self.pid,
                'version': info.get('version'), 'build': info.get('build'), 'commit': info.get('commit'),
                'project_folder': info.get('project_folder'), 'hosted': bool(info.get('hosted')),
                'started_utc': datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                'started_epoch': round(now, 3)}

    def clean_stale(self) -> list:
        """Remove the files of windows that no longer run; returns what was removed."""
        removed = []
        candidates = [self.shared_file]
        per_pid = self.folder / PER_PID_DIR
        if not self.explicit_file and per_pid.is_dir():
            candidates += sorted(per_pid.glob('*.json'))
        for path in candidates:
            if not path.exists():
                continue
            if not _is_live(read(path)):
                try:
                    path.unlink()
                    removed.append(path)
                except OSError:
                    logger.debug('could not remove the stale discovery file %s', path, exc_info=True)
        if removed:
            logger.info('Removed %d stale local API discovery file(s)', len(removed))
        return removed

    def write(self, payload: dict) -> None:
        self.written = []
        own = self.own_file
        if own is not None:
            _write_atomic(own, payload)
            self.written.append(own)
        _write_atomic(self.shared_file, payload)
        self.written.append(self.shared_file)

    def remove(self) -> None:
        """At exit: remove this window's files; point the shared file at another
        running window if there is one."""
        own = self.own_file
        if own is not None:
            try:
                own.unlink(missing_ok=True)
            except OSError:
                logger.debug('could not remove %s', own, exc_info=True)
        shared = read(self.shared_file)
        if shared is not None and int(shared.get('pid', -1) or -1) != self.pid:
            self.written = []
            return                               # another window owns it now
        successor = None
        per_pid = self.folder / PER_PID_DIR
        if not self.explicit_file and per_pid.is_dir():
            live = [d for d in (read(p) for p in per_pid.glob('*.json')) if _is_live(d)]
            live.sort(key=lambda d: d.get('started_epoch') or 0, reverse=True)
            successor = live[0] if live else None
        try:
            if successor is not None:
                _write_atomic(self.shared_file, successor)
            else:
                self.shared_file.unlink(missing_ok=True)
        except OSError:
            logger.debug('could not update %s', self.shared_file, exc_info=True)
        self.written = []


__all__ = ['Discovery', 'pid_alive', 'read', 'default_folder', 'DISCOVERY_NAME', 'PER_PID_DIR', 'FORMAT']
