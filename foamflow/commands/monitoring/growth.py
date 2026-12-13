# -*- coding: utf-8 -*-
"""Growth events: the solver's files of the open case are watched without the
window, and a small event is published when one grows, so a caller can wait
instead of polling.

Topics (on ``foamflow.commands.events.publisher()``, so the local API's
``/v1/events`` socket carries them):

* ``monitoring.log.grew`` -- ``{stream: stdout|stderr, file, size, restarted}``;
* ``monitoring.residuals.grew`` -- ``{stream: residuals, name, file, size, restarted}``
  (a file under ``postProcessing`` whose function-object folder is a
  residuals / solverInfo one; rows are not parsed here);
* ``monitoring.monitor.grew`` -- the same for every other ``.dat`` / ``.csv``
  / ``.xy`` file under ``postProcessing`` (force, point, surface, volume
  monitors and other function objects);
* ``run.solve_ended`` -- ``{state, previous}``: the run state left a running
  state for an end state (forwarded from ``run.state``; see
  :func:`install_end_event`).

Rate: at most one event per watched file per ``interval`` seconds (default
1 s); growth within the interval is coalesced into one event carrying the
newest size. ``restarted`` is true when the file got shorter (a new run
truncates its logs).

The watcher (:class:`GrowthWatcher`) is a polling thread started by
``monitoring.watch.start`` and stopped by ``monitoring.watch.stop``, by the
``case.closed`` event, or by itself when the open case folder changes or no
project is loaded any more. Events are handed to the event loop it was
started from (the GUI thread in the window) when there is one, else emitted
on the watcher thread.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from ..operations import Operation, Param

logger = logging.getLogger(__name__)

FAMILY = 'monitoring'
TOPIC_LOG = 'monitoring.log.grew'
TOPIC_RESIDUALS = 'monitoring.residuals.grew'
TOPIC_MONITOR = 'monitoring.monitor.grew'
TOPIC_SOLVE_ENDED = 'run.solve_ended'
TOPICS = (TOPIC_LOG, TOPIC_RESIDUALS, TOPIC_MONITOR, TOPIC_SOLVE_ENDED)

LOG_STREAMS = ('stdout', 'stderr')
DATA_SUFFIXES = ('.dat', '.csv', '.xy')
RESIDUAL_PREFIXES = ('residuals', 'solverinfo')
MAX_DEPTH = 5                        # postProcessing/<region>/<function object>/<time>/<file>
MAX_FILES = 5000
RUNNING_STATES = ('SERIAL_RUNNING', 'PARALLEL_RUNNING', 'STOPPING')
END_STATES = ('RUN_COMPLETED', 'RUN_FAILED', 'NAMED_STOP', 'STOPPED', 'IDLE')


class RateLimiter:
    """At most one emission per key per ``interval``; offers in between are
    coalesced (the newest data wins)."""

    def __init__(self, interval: float = 1.0, clock: Callable[[], float] = time.monotonic):
        self.interval = float(interval)
        self.clock = clock
        self._last: dict = {}
        self._pending: dict = {}

    def offer(self, key, data) -> None:
        self._pending[key] = data

    def due(self) -> list:
        now = self.clock()
        out = []
        for key in list(self._pending):
            last = self._last.get(key)
            if last is None or now - last >= self.interval:
                out.append((key, self._pending.pop(key)))
                self._last[key] = now
        return out

    def pending(self) -> int:
        return len(self._pending)


def _scan_data_files(root: Path) -> dict:
    """``{relative path: size}`` of the data files under ``postProcessing``."""
    out = {}
    base = root / 'postProcessing'

    def walk(d: Path, depth: int):
        if depth > MAX_DEPTH or len(out) >= MAX_FILES:
            return
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            return
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    walk(Path(e.path), depth + 1)
                elif e.name.lower().endswith(DATA_SUFFIXES):
                    out[Path(e.path).relative_to(root).as_posix()] = e.stat().st_size
            except OSError:
                continue
            if len(out) >= MAX_FILES:
                return

    if base.is_dir():
        walk(base, 1)
    return out


def classify(rel: str) -> tuple:
    """``(topic, name)`` of a data file: the function-object folder names the stream."""
    parts = rel.split('/')[1:-1]            # without postProcessing and the file name
    name = ''
    for part in parts:
        try:
            float(part)
            continue                         # a time folder
        except ValueError:
            name = part                      # the innermost non-time folder: the function object
    low = name.lower()
    topic = TOPIC_RESIDUALS if any(low.startswith(p) for p in RESIDUAL_PREFIXES) else TOPIC_MONITOR
    return topic, name


class GrowthWatcher:
    def __init__(self, root: Path, *, publish: Optional[Callable] = None, interval: float = 1.0,
                 poll: float = 0.5, clock: Callable[[], float] = time.monotonic,
                 still_open: Optional[Callable[[], bool]] = None, loop=None):
        self.root = Path(root)
        self.interval = interval
        self.poll = poll
        self.limiter = RateLimiter(interval, clock)
        self._publish = publish
        self._still_open = still_open or (lambda: True)
        self._loop = loop
        self._sizes: dict = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.emitted = 0
        self.stopped_reason = ''
        self._sizes = self._measure()        # the baseline: what exists now is not news

    # -- measuring
    def _measure(self) -> dict:
        sizes = {}
        for stream in LOG_STREAMS:
            try:
                sizes[f'{stream}.log'] = (self.root / f'{stream}.log').stat().st_size
            except OSError:
                pass
        sizes.update(_scan_data_files(self.root))
        return sizes

    def _event(self, rel: str, size: int, restarted: bool) -> tuple:
        if rel.endswith('.log') and '/' not in rel:
            return TOPIC_LOG, {'stream': rel[:-4], 'file': rel, 'size': size, 'restarted': restarted}
        topic, name = classify(rel)
        stream = 'residuals' if topic == TOPIC_RESIDUALS else 'monitor'
        return topic, {'stream': stream, 'name': name, 'file': rel, 'size': size, 'restarted': restarted}

    def tick(self) -> list:
        """One look at the files; returns the events published now."""
        if not self._still_open():
            self.stop('the case was closed')
            return []
        sizes = self._measure()
        for rel, size in sizes.items():
            before = self._sizes.get(rel)
            if before == size:
                continue
            restarted = before is not None and size < before
            pending = self.limiter._pending.get(rel)
            if pending is not None and pending[1].get('restarted'):
                restarted = True             # keep a truncation seen inside the interval
            self.limiter.offer(rel, self._event(rel, size, restarted))
        self._sizes = sizes
        out = []
        for _rel, (topic, data) in self.limiter.due():
            self._emit(topic, data)
            out.append((topic, data))
        return out

    def _emit(self, topic: str, data: dict) -> None:
        self.emitted += 1
        publish = self._publish
        if publish is None:
            from ..events import publisher
            publish = publisher().emit
        call = functools.partial(publish, topic, **data)
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(call)
                return
            except RuntimeError:
                pass
        call()

    # -- the thread
    def start(self) -> 'GrowthWatcher':
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name='foamflow-growth-watcher', daemon=True)
            self._thread.start()
        return self

    def _run(self) -> None:
        while not self._stop.wait(self.poll):
            try:
                self.tick()
            except Exception:                 # noqa: BLE001 - one bad look never ends the watch
                logger.debug('growth watcher tick failed', exc_info=True)

    def stop(self, reason: str = 'stopped') -> None:
        if not self._stop.is_set():
            self.stopped_reason = reason
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()

    def describe(self) -> dict:
        return {'running': self.running, 'root': str(self.root), 'interval_s': self.interval,
                'poll_s': self.poll, 'events_emitted': self.emitted, 'stopped_reason': self.stopped_reason,
                'files': [{'file': rel, 'size': size, 'stream': self._event(rel, size, False)[1]['stream']}
                          for rel, size in sorted(self._sizes.items())]}


# --------------------------------------------------------------------------- the one watcher
_lock = threading.Lock()
_watcher: Optional[GrowthWatcher] = None
_close_token = None


def _case_root_now() -> Optional[Path]:
    from foamflow.coredb import coredb
    from foamflow.openfoam.file_system import FileSystem
    if not coredb.loaded():
        return None
    try:
        root = FileSystem.caseRoot()
    except AttributeError:
        return None
    return Path(root) if root else None


def _same(a: Optional[Path], b: Path) -> bool:
    try:
        return a is not None and Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False


def current_watcher() -> Optional[GrowthWatcher]:
    return _watcher


def start_watch(interval: float = 1.0, poll: float = 0.5, *, root: Optional[Path] = None,
                still_open: Optional[Callable[[], bool]] = None, publish: Optional[Callable] = None,
                clock: Callable[[], float] = time.monotonic) -> GrowthWatcher:
    global _watcher, _close_token
    from ..errors import PreconditionFailed
    from ..events import publisher
    with _lock:
        root = root or _case_root_now()
        if root is None:
            raise PreconditionFailed('no case folder is open', reason='no_case_folder')
        if _watcher is not None and _watcher.running and _same(_watcher.root, root):
            return _watcher
        if _watcher is not None:
            _watcher.stop('replaced')
        if still_open is None:
            def still_open(_root=root):
                return _same(_case_root_now(), _root)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        _watcher = GrowthWatcher(root, publish=publish, interval=interval, poll=poll, clock=clock,
                                 still_open=still_open, loop=loop).start()
        if _close_token is None:
            _close_token = publisher().subscribe(lambda _e: stop_watch('the case was closed'),
                                                 topics=('case.closed',))
        return _watcher


def stop_watch(reason: str = 'stopped') -> Optional[GrowthWatcher]:
    global _close_token
    with _lock:
        w = _watcher
        if _close_token is not None:
            from ..events import publisher
            publisher().unsubscribe(_close_token)
            _close_token = None
    if w is not None:
        w.stop(reason)
    return w


# --------------------------------------------------------------------------- the end of a solve
_end_links: dict = {}


def install_end_event(pub) -> int:
    """Publish ``run.solve_ended`` on ``pub`` when a ``run.state`` event moves
    from a running state (serial, parallel, stopping) to an end state. Once
    per publisher; returns the subscription token."""
    key = id(pub)
    if key in _end_links:
        return _end_links[key]
    last = {'state': None}

    def on_state(event):
        state = (event.get('data') or {}).get('state')
        state = getattr(state, 'name', state)          # the window's signal carries the RunState enum
        previous, last['state'] = last['state'], state
        if state in END_STATES and previous in RUNNING_STATES:
            pub.emit(TOPIC_SOLVE_ENDED, state=state, previous=previous)

    token = pub.subscribe(on_state, topics=('run.state',))
    _end_links[key] = token
    return token


def _running() -> bool:
    from .. import run_state
    return bool(run_state.solver_busy()) or run_state.run_state() in RUNNING_STATES


async def wait_for_end(timeout_s: Optional[float] = None, poll_s: float = 0.25) -> dict:
    started = time.monotonic()
    was_running = _running()
    while _running():
        if timeout_s is not None and time.monotonic() - started >= timeout_s:
            from .. import run_state
            return {'ended': False, 'was_running': True, 'state': run_state.run_state(),
                    'waited_s': round(time.monotonic() - started, 3)}
        await asyncio.sleep(poll_s)
    from .. import run_state
    return {'ended': True, 'was_running': was_running, 'state': run_state.run_state(),
            'waited_s': round(time.monotonic() - started, 3)}


# --------------------------------------------------------------------------- operations
WATCH_SCHEMA = {
    'type': 'object', 'required': ['running', 'root', 'interval_s', 'poll_s', 'events_emitted', 'files'],
    'properties': {
        'running': {'type': 'boolean'}, 'root': {'type': ['string', 'null']},
        'interval_s': {'type': ['number', 'null'], 'description': 'at most one event per file per interval'},
        'poll_s': {'type': ['number', 'null']}, 'events_emitted': {'type': 'integer'},
        'stopped_reason': {'type': 'string'},
        'topics': {'type': 'array', 'items': {'type': 'string'}},
        'files': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'file': {'type': 'string'}, 'size': {'type': 'integer'},
            'stream': {'type': 'string', 'enum': ['stdout', 'stderr', 'residuals', 'monitor']}}}}}}
WAIT_SCHEMA = {
    'type': 'object', 'required': ['ended', 'was_running', 'state', 'waited_s'],
    'properties': {'ended': {'type': 'boolean', 'description': 'false only when timeout_s ran out'},
                   'was_running': {'type': 'boolean', 'description': 'a solve was running when called'},
                   'state': {'type': ['string', 'null'], 'description': 'the run state at the end'},
                   'waited_s': {'type': 'number'}}}


def _describe(w: Optional[GrowthWatcher]) -> dict:
    if w is None:
        return {'running': False, 'root': None, 'interval_s': None, 'poll_s': None, 'events_emitted': 0,
                'stopped_reason': '', 'files': [], 'topics': list(TOPICS)}
    return dict(w.describe(), topics=list(TOPICS))


def _watch_start(interval_s=1.0):
    from ..errors import FieldError, ValidationFailed
    if isinstance(interval_s, bool) or not 0.2 <= float(interval_s) <= 60:
        raise ValidationFailed(errors=[FieldError('interval_s', 'out_of_range', '0.2 to 60 seconds')])
    return _describe(start_watch(float(interval_s), min(0.5, float(interval_s) / 2)))


def _watch_stop():
    return _describe(stop_watch('stopped by monitoring.watch.stop'))


def _watch_get():
    return _describe(_watcher)


def _solve_wait(timeout_s=None):
    from ..errors import FieldError, ValidationFailed
    if timeout_s is not None and (isinstance(timeout_s, bool) or float(timeout_s) <= 0):
        raise ValidationFailed(errors=[FieldError('timeout_s', 'out_of_range', 'a positive number of seconds')])
    return wait_for_end(None if timeout_s is None else float(timeout_s))


def operations() -> list:
    return [
        Operation('monitoring.watch.start', FAMILY, _watch_start, (
            Param('interval_s', 'number', required=False, default=1.0,
                  description='at most one event per watched file per this many seconds (0.2-60)'),),
                  result='object', result_schema=WATCH_SCHEMA,
                  errors=('validation_failed', 'precondition_failed', 'no_case'),
                  description='Start watching the open case\'s solver logs and postProcessing data files: '
                              'monitoring.log.grew, monitoring.residuals.grew and monitoring.monitor.grew '
                              'events are published when they grow (no window needed; stops when the case '
                              'closes). Returns the watch state; a second start on the same case keeps the '
                              'running watch.'),
        Operation('monitoring.watch.stop', FAMILY, _watch_stop, (), result='object', result_schema=WATCH_SCHEMA,
                  needs_case=False, description='Stop the file watch (nothing happens when none runs); '
                                                'returns its last state.'),
        Operation('monitoring.watch.get', FAMILY, _watch_get, (), result='object', result_schema=WATCH_SCHEMA,
                  needs_case=False, description='The file watch: running, the case folder, the rate, the '
                                                'events published and the files watched with their sizes.'),
        Operation('monitoring.solve.wait', FAMILY, _solve_wait, (
            Param('timeout_s', 'number', required=False, default=None, nullable=True,
                  description='give up after this many seconds (ended false); none: wait for the end'),),
                  result='object', result_schema=WAIT_SCHEMA, long_running=True, needs_case=False,
                  errors=('validation_failed', 'precondition_failed', 'cancelled'),
                  description='A job that ends when the running solve ends (run.start, run.generate_and_run, '
                              'run.existing_case and run.continue jobs end there too): its result is the run state at the end. Ends '
                              'at once when no solve runs (was_running false). The event run.solve_ended says the '
                              'same on the event channel.'),
    ]


__all__ = ['RateLimiter', 'GrowthWatcher', 'classify', 'start_watch', 'stop_watch', 'current_watcher',
           'install_end_event', 'wait_for_end', 'operations', 'TOPICS']
