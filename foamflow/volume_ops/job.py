#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The running request as an op sees it: progress and soft cancel (R11.14 A2 switch, core).

Inside an op (``fn(view, params)``)::

    from foamflow.volume_ops import job
    j = job.current()
    for i, t in enumerate(times):
        j.checkpoint()                  # raises OpCancelled after a soft cancel
        ...one step...
        j.progress((i + 1) / len(times), f'time {t}')

- ``progress(fraction, text)`` goes to the window (server: a ``progress`` frame; local
  mode: the caller's callback through its loop), at most ``RATE`` per second.
- ``checkpoint()`` gives other threads the GIL for a moment (the server's pipe
  thread sees a ``soft_cancel`` frame there), then raises ``OpCancelled`` when the
  request was cancelled or superseded.  Algorithms given to ``watch`` get
  ``AbortExecuteOn()`` first.
- A single VTK ``Update()`` cannot be stopped from outside: VTK keeps the GIL for
  the whole call and FF-1114a forbids a Python observer on a filter (it may fire
  on SMP pool threads).  Long work is split into steps with a checkpoint between.

No Qt import.  Outside a request ``current()`` is a job that never cancels and
whose progress goes nowhere.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Callable, Optional

#: progress messages per second, at most (the first and the last always go)
RATE = 10.0

_local = threading.local()


class OpCancelled(Exception):
    """The request was soft-cancelled (or superseded) while its op ran."""


class Job:
    __slots__ = ('rid', '_send', '_isCancelled', '_watched', '_last', 'reason')

    def __init__(self, rid=None, send: Optional[Callable] = None,
                 isCancelled: Optional[Callable[[], bool]] = None):
        self.rid = rid
        self._send = send
        self._isCancelled = isCancelled
        self._watched = []
        self._last = 0.0
        self.reason = 'cancelled'

    @property
    def cancelled(self) -> bool:
        return bool(self._isCancelled is not None and self._isCancelled())

    def progress(self, fraction: float, text: str = '') -> None:
        if self._send is None:
            return
        fraction = min(1.0, max(0.0, float(fraction)))
        now = time.perf_counter()
        if fraction < 1.0 and self._last and now - self._last < 1.0 / RATE:
            return
        self._last = now
        try:
            self._send(fraction, str(text or ''))
        except Exception:  # noqa: BLE001 - progress never breaks the op
            pass

    def watch(self, *algorithms) -> None:
        self._watched.extend(a for a in algorithms if a is not None)

    def checkpoint(self) -> None:
        time.sleep(0)       # let the pipe thread run (soft_cancel frames)
        if self.cancelled:
            for algorithm in self._watched:
                try:
                    algorithm.AbortExecuteOn()
                except Exception:  # noqa: BLE001
                    pass
            raise OpCancelled(f'request {self.rid} {self.reason}')


_IDLE = Job()


def current() -> Job:
    """The job of the request running on this thread (an idle job outside one)."""
    return getattr(_local, 'job', None) or _IDLE


@contextmanager
def running(j: Job):
    """Make ``j`` the current job of this thread for the length of the block."""
    old = getattr(_local, 'job', None)
    _local.job = j
    try:
        yield j
    finally:
        _local.job = old
