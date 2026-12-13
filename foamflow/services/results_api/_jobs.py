# -*- coding: utf-8 -*-
"""Async jobs, cancellation and stale-generation delivery (API_CONTRACTS §2.5).

A :class:`Job` wraps one producer coroutine (report compute, expression
evaluate, sampling, media export ...) started on the running asyncio loop --
the qasync loop in the GUI, a plain loop in tests.

* ``cancel()`` cancels the task and runs every registered cancel hook (a
  producer registers the terminate of its child process with
  ``job.on_cancel(fn)``; ``runStandalone`` gets one, G18).  ``result()`` then
  raises ``ResultsCancelledError``.
* Stale delivery: a job records ``(case_id, coredb token, started_generation)``.
  At completion a case/project switch raises ``StaleResultError`` and delivers
  nothing.  A generation advance alone is stale only when an invalidation
  since the start intersects what the job read (ALL / LAYOUT / MESH, or TIMES
  naming a time it read or naming none); otherwise the result is delivered and
  ``job.note`` says the generation advanced.
* ``JobRegistry`` refuses a second job on the same object key while one runs
  (``BusyError(reason='job_running', job_id=...)``).

The invalidation history is read from ``ResultsService.resultsInvalidated``
(the one generation authority, G5) through a tracker connected on first use;
when the tracker cannot account for every generation step since the start,
the job is treated as stale (conservative, never a silent repaint).
"""
from __future__ import annotations

import asyncio
import collections
import contextvars
import itertools
import logging
import threading
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Awaitable, Callable, Generic, Iterable, Optional, TypeVar

from .errors import (BusyError, ResultsApiError, ResultsCancelledError, RuntimeExecutionError,
                     StaleResultError)

logger = logging.getLogger(__name__)

T = TypeVar('T')

QUEUED, RUNNING, DONE, FAILED, CANCELLED, STALE = ('queued', 'running', 'done', 'failed',
                                                   'cancelled', 'stale')
JOB_STATES = (QUEUED, RUNNING, DONE, FAILED, CANCELLED, STALE)

_ids = itertools.count(1)

# The job whose factory is running in this context.  An invalidation emitted
# synchronously from inside a job's own factory (e.g. a report announcing the
# fields it just wrote) is tagged with that job and does not make it stale.
_currentJob: contextvars.ContextVar = contextvars.ContextVar('_currentJob', default=None)
EXCLUDES_OWN_EMITS = True


# --------------------------------------------------------------------- invalidation tracking
class _InvalidationTracker:
    """Remembers ``(generation, payload, job id)`` of recent ``resultsInvalidated`` emits
    (job id = the job whose factory emitted it, else None)."""

    def __init__(self, service, maxlen: int = 256):
        self._events = collections.deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self.connected_at = service.generation
        service.resultsInvalidated.connect(self._on)

    def _on(self, generation, payload) -> None:
        with self._lock:
            self._events.append((int(generation), payload, _currentJob.get()))

    def since(self, generation: int, exclude=None):
        """``(all_events, kept)`` with a generation above ``generation`` -- both lists
        of ``(generation, payload)``; ``kept`` drops the emits of job ``exclude`` --
        or None when the history cannot cover the whole span (tracker connected
        later, or the deque dropped entries)."""
        with self._lock:
            tagged = [e for e in self._events if e[0] > generation]
            full = len(self._events) == self._events.maxlen
            oldest = self._events[0][0] if self._events else None
        if generation < self.connected_at:
            return None
        if full and oldest is not None and oldest > generation:
            return None                      # entries after `generation` may have been dropped
        all_events = [(g, p) for g, p, _j in tagged]
        kept = [(g, p) for g, p, j in tagged if exclude is None or j != exclude]
        return all_events, kept


_tracker: Optional[_InvalidationTracker] = None
_tracker_lock = threading.Lock()


def _results_service():
    from foamflow.services.results.results_service import ResultsService
    return ResultsService.instance()


def invalidation_tracker() -> _InvalidationTracker:
    global _tracker
    with _tracker_lock:
        if _tracker is None:
            _tracker = _InvalidationTracker(_results_service())
        return _tracker


def _as_decimal_set(times) -> Optional[frozenset]:
    if times is None:
        return None
    from foamflow.services.results.results_context import to_decimal
    return frozenset(to_decimal(t) for t in times)


def stale_scope(events, read_times: Optional[frozenset]):
    """The first event that invalidates a job which read ``read_times``
    (None = unknown/all), or None when every event is disjoint from it."""
    for generation, payload in events:
        if isinstance(payload, tuple) and payload and payload[0] == 'TIMES':
            touched = payload[1] if len(payload) > 1 else ()
            if not touched or read_times is None:
                return payload
            if read_times & _as_decimal_set(touched):
                return payload
            continue
        return payload                                  # ALL / LAYOUT / MESH / unknown
    return None


# --------------------------------------------------------------------- job
@dataclass(frozen=True)
class JobInputs:
    """What a job read: ``times`` (values or spellings; None = unknown/all)."""
    times: Optional[frozenset] = None

    @classmethod
    def of(cls, times: Optional[Iterable] = None) -> 'JobInputs':
        return cls(_as_decimal_set(times))


class Job(Generic[T]):
    """``Job[T]`` of §1.6.  Create with :func:`start_job`."""

    def __init__(self, op_id: str, ctx, factory: Callable[['Job'], Awaitable[T]], *,
                 inputs: JobInputs = JobInputs(), key: Optional[tuple] = None):
        self.id = f'job-{next(_ids)}'
        self.op_id = op_id
        self.ctx = ctx
        self.key = key
        self.inputs = inputs
        self.started_generation = ctx.current_generation() if ctx is not None else 0
        self.state = QUEUED
        self.progress: Optional[float] = None
        self.note = ''
        self._factory = factory
        self._task: Optional[asyncio.Task] = None
        self._cancel_hooks: list = []
        self._cancel_requested = False
        self._outcome = None            # ('ok', value) | ('err', exc)
        invalidation_tracker()          # history must cover this job's span

    # -- producer side
    def on_cancel(self, hook: Callable[[], Any]) -> None:
        """Register a cancel hook (e.g. terminate the child process)."""
        if self._cancel_requested:
            hook()
        else:
            self._cancel_hooks.append(hook)

    def set_progress(self, fraction: Optional[float]) -> None:
        self.progress = None if fraction is None else max(0.0, min(1.0, float(fraction)))

    @property
    def cancelled(self) -> bool:
        return self._cancel_requested

    # -- lifecycle
    def _start(self) -> 'Job[T]':
        loop = asyncio.get_event_loop()
        self.state = RUNNING
        self._task = loop.create_task(self._run())
        return self

    async def _run(self):
        token = _currentJob.set(self.id)
        try:
            value = await self._factory(self)
        except asyncio.CancelledError:
            self.state = CANCELLED
            self._outcome = ('err', ResultsCancelledError(f'{self.op_id} was cancelled', job_id=self.id))
            return
        except ResultsApiError as exc:
            self.state = CANCELLED if self._cancel_requested else FAILED
            self._outcome = ('err', exc if not self._cancel_requested
                             else ResultsCancelledError(f'{self.op_id} was cancelled', job_id=self.id))
            return
        except Exception as exc:
            if self._cancel_requested:
                self.state = CANCELLED
                self._outcome = ('err', ResultsCancelledError(f'{self.op_id} was cancelled', job_id=self.id))
                return
            self.state = FAILED
            err = RuntimeExecutionError(f'{self.op_id} failed: {exc}', cause=type(exc).__name__)
            err.__cause__ = exc
            self._outcome = ('err', err)
            return
        finally:
            _currentJob.reset(token)
            _registry().release(self)
        if self._cancel_requested:
            self.state = CANCELLED
            self._outcome = ('err', ResultsCancelledError(f'{self.op_id} was cancelled', job_id=self.id))
            return
        stale = self._staleness()
        if stale is not None:
            self.state = STALE
            self._outcome = ('err', stale)
            return
        self.state = DONE
        self._outcome = ('ok', value)

    def _staleness(self) -> Optional[StaleResultError]:
        if self.ctx is None:
            return None
        current = self.ctx.current_generation()
        if not self.ctx.is_current():
            return StaleResultError('the case changed while the job ran; nothing is delivered',
                                    started_generation=self.started_generation,
                                    current_generation=current, scope='CASE', job_id=self.id)
        if current == self.started_generation:
            return None
        span = invalidation_tracker().since(self.started_generation, exclude=self.id)
        all_events, kept = span if span is not None else ([], [])
        if not all_events:          # the generation moved without a recorded emit (own emits count)
            return StaleResultError(started_generation=self.started_generation,
                                    current_generation=current, scope='UNKNOWN', job_id=self.id)
        scope = stale_scope(kept, self.inputs.times)
        if scope is not None:
            return StaleResultError(started_generation=self.started_generation,
                                    current_generation=current, scope=scope, job_id=self.id)
        self.note = (f'generation advanced ({self.started_generation} -> {current}; '
                     f'scope {", ".join(str(p) for _g, p in kept) or "none"})')
        return None

    def cancel(self) -> None:
        if self.state in (DONE, FAILED, CANCELLED, STALE):
            return
        self._cancel_requested = True
        hooks, self._cancel_hooks = self._cancel_hooks, []
        for hook in hooks:
            try:
                hook()
            except Exception:
                logger.exception('cancel hook of %s failed', self.id)
        if self._task is not None and not self._task.done():
            self._task.cancel()

    def done(self) -> bool:
        return self.state in (DONE, FAILED, CANCELLED, STALE)

    async def result(self) -> T:
        if self._task is not None:
            try:
                await asyncio.shield(self._task)
            except asyncio.CancelledError:
                if not self._task.done():
                    raise
        if self._outcome is None:          # task cancelled before _run started
            self.state = CANCELLED
            self._outcome = ('err', ResultsCancelledError(f'{self.op_id} was cancelled', job_id=self.id))
            _registry().release(self)
        kind, value = self._outcome
        if kind == 'err':
            raise value
        return value

    def __repr__(self) -> str:
        return f'Job({self.id}, {self.op_id}, {self.state})'


class JobRegistry:
    """Running jobs by object key; refuses a duplicate (§2.2 step 2)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._running: dict = {}

    def claim(self, job: Job) -> None:
        if job.key is None:
            return
        with self._lock:
            other = self._running.get(job.key)
            if other is not None and not other.done():
                raise BusyError(f'{other.op_id} is already running for {job.key!r}',
                                reason='job_running', job_id=other.id)
            self._running[job.key] = job

    def release(self, job: Job) -> None:
        if job.key is None:
            return
        with self._lock:
            if self._running.get(job.key) is job:
                del self._running[job.key]

    def running(self, key) -> Optional[Job]:
        with self._lock:
            return self._running.get(key)


_job_registry: Optional[JobRegistry] = None


def _registry() -> JobRegistry:
    global _job_registry
    if _job_registry is None:
        _job_registry = JobRegistry()
    return _job_registry


def start_job(op_id: str, ctx, factory: Callable[[Job], Awaitable[T]], *,
              times: Optional[Iterable] = None, key: Optional[tuple] = None) -> Job[T]:
    """Start ``factory(job)`` on the running loop and return the :class:`Job`.

    ``times``: the time values the job reads (for TIMES-scoped staleness; None
    = unknown, any invalidation makes it stale).  ``key``: the object key for
    the duplicate-run refusal.
    """
    job = Job(op_id, ctx, factory, inputs=JobInputs.of(times), key=key)
    _registry().claim(job)
    try:
        return job._start()
    except Exception:
        _registry().release(job)
        raise


__all__ = ['Job', 'JobInputs', 'JobRegistry', 'start_job', 'stale_scope', 'invalidation_tracker',
           'JOB_STATES', 'QUEUED', 'RUNNING', 'DONE', 'FAILED', 'CANCELLED', 'STALE']
