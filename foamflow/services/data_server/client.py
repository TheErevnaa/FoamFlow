# -*- coding: utf-8 -*-
"""Window side of the data server (README "Window side").  asyncio only, no Qt import.

- The server is started with ``subprocess`` and its light entry module.
- A daemon thread blocks in ``read()`` on the server's stdout (the GIL is free while it waits) and wakes the
  window's loop with ``call_soon_threadsafe``: no poll timer for answers.
- Writes go through a writer thread, so the window never blocks on a full pipe while the server reads.
- Datasets come back through shared memory: copied out on a worker thread, acknowledged, then built one leaf
  at a time with the loop running in between.
- Liveness and progress come from the OS (``psutil``): the server cannot answer while it reads.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from foamflow.core_utils import tasks
from foamflow.services.data_server import protocol

logger = logging.getLogger(__name__)

#: progress display timer (the answers themselves wake the loop from the pipe)
PROGRESS_SECONDS = 0.1


class DataServerError(RuntimeError):
    """A request failed in the server (``type`` is the protocol error type)."""

    def __init__(self, kind: str, message: str, details=None):
        super().__init__(message)
        self.kind = kind
        self.details = details or {}


class DataServerCrashed(DataServerError):
    """The server process died before the answer was in (it restarts by itself)."""

    def __init__(self, message='the data server stopped before the answer was in'):
        super().__init__('Crashed', message)


class DataServerKilled(DataServerError):
    """The window killed the server (cancel / force stop); the read was not finished."""

    def __init__(self, message='the read was cancelled (data server stopped)'):
        super().__init__('Killed', message)


class MemoryRefused(DataServerError):
    pass


def _packageRoot() -> Path:
    import foamflow
    return Path(foamflow.__file__).resolve().parents[1]


class _Request:
    __slots__ = ('rid', 'kind', 'future', 'dropped', 'plan', 'planBytes', 'planStart', 'started',
                 'blocks', 'phase', 'onProgress')

    def __init__(self, rid, kind, future):
        self.rid = rid
        self.kind = kind
        self.future = future
        self.dropped = False
        self.plan = None
        self.planBytes = 0
        self.planStart = None
        self.started = time.perf_counter()
        self.blocks = []
        self.phase = None
        self.onProgress = None


class DataServerClient:
    _instance: Optional['DataServerClient'] = None

    @classmethod
    def instance(cls) -> 'DataServerClient':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def active(cls) -> Optional['DataServerClient']:
        """The started client, or None (reads then stay in the process, as before)."""
        current = cls._instance
        return current if current is not None and current.enabled else None

    def __init__(self, python: Optional[str] = None):
        self.python = python or sys.executable
        self.enabled = False
        self._proc: Optional[subprocess.Popen] = None
        self._generation = 0
        self._ids = itertools.count(1)
        self._requests: dict = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._writeQueue: Optional[queue.Queue] = None
        self._progressListeners: list = []
        self._progressTask = None
        self._psutil = None
        self._lock = threading.Lock()
        self.restarts = 0
        self.crashes = 0
        self.lastStartSeconds = 0.0
        #: shared-memory blocks the window was told about and has not acknowledged (unlinked after a kill)
        self._unacked: set = set()
        #: {case: cache generation of its last read} (the window's time cache decides on a refresh)
        self.generations: dict = {}

    # ------------------------------------------------------------------ lifecycle
    def start(self, loop: Optional[asyncio.AbstractEventLoop] = None):
        """Start the server (no wait: it imports in its own process); idempotent."""
        self._loop = loop or asyncio.get_event_loop()
        self.enabled = True
        if self._proc is None or self._proc.poll() is not None:
            self._spawn()
        return self

    def _spawn(self):
        started = time.perf_counter()
        root = _packageRoot()
        env = dict(os.environ)
        env['PYTHONPATH'] = str(root) + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
        env.setdefault('PYTHONUNBUFFERED', '1')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
        proc = subprocess.Popen([self.python, '-m', 'foamflow.services.data_server'],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd=str(root), env=env, creationflags=no_window_flags(flags), bufsize=0)
        self._generation += 1
        generation = self._generation
        self._proc = proc
        self._writeQueue = queue.Queue()
        threading.Thread(target=self._readLoop, args=(proc, generation), daemon=True,
                         name='foamflow-data-server-read').start()
        threading.Thread(target=self._writeLoop, args=(proc, self._writeQueue), daemon=True,
                         name='foamflow-data-server-write').start()
        threading.Thread(target=self._stderrLoop, args=(proc,), daemon=True,
                         name='foamflow-data-server-log').start()
        self.lastStartSeconds = time.perf_counter() - started
        logger.info('data server started, pid %s', proc.pid)

    def pid(self) -> Optional[int]:
        return None if self._proc is None else self._proc.pid

    def stop(self):
        """Shut the server down (project close / exit)."""
        self.enabled = False
        proc, self._proc = self._proc, None
        if proc is None:
            return
        self._generation += 1
        if self._writeQueue is not None:
            self._writeQueue.put(protocol.encode({'kind': protocol.SHUTDOWN}))
            self._writeQueue.put(None)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
        self._failAll(DataServerKilled('the data server was stopped'))

    def cancel(self):
        """Kill and restart (project open cancel, "Force stop"): every pending request fails at once."""
        proc = self._proc
        self._generation += 1           # messages of the old server are ignored from now on
        self._proc = None
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
            if self._writeQueue is not None:
                self._writeQueue.put(None)
        self._failAll(DataServerKilled())
        self._unlinkUnacked()
        if self.enabled:
            self.restarts += 1
            self._spawn()

    forceStop = cancel

    def softCancel(self, rid) -> bool:
        """Stop waiting for ``rid``: the read finishes in the server and its answer is dropped."""
        request = self._requests.get(rid)
        if request is None:
            return False
        request.dropped = True
        if not request.future.done():
            request.future.cancel()
        try:        # an op running it stops at its next checkpoint; a queued one never starts
            self._send({'kind': protocol.SOFT_CANCEL, 'target': rid})
        except DataServerError:
            pass
        return True

    def liveness(self) -> dict:
        """From the OS, never from an answer: alive, CPU seconds, bytes read, working set."""
        proc = self._proc
        out = {'alive': proc is not None and proc.poll() is None, 'pid': self.pid()}
        if out['alive']:
            try:
                p = self._process()
                cpu = p.cpu_times()
                out['cpuSeconds'] = cpu.user + cpu.system
                out['readBytes'] = p.io_counters().read_bytes
                out['workingSet'] = p.memory_info().rss
            except Exception:  # noqa: BLE001 - the process went meanwhile
                out['alive'] = False
        return out

    def _process(self):
        import psutil
        pid = self.pid()
        if self._psutil is None or self._psutil.pid != pid:
            self._psutil = psutil.Process(pid)
        return self._psutil

    # ------------------------------------------------------------------ threads
    def _readLoop(self, proc, generation):
        stream = proc.stdout
        while True:
            try:
                message = protocol.read(stream)
            except Exception:  # noqa: BLE001 - a torn frame is the end of that server
                message = None
            loop = self._loop
            if loop is None or loop.is_closed():
                return
            try:
                if message is None:
                    loop.call_soon_threadsafe(self._onExit, generation, proc)
                    return
                loop.call_soon_threadsafe(self._onMessage, generation, message)
            except RuntimeError:
                return

    @staticmethod
    def _writeLoop(proc, q):
        while True:
            data = q.get()
            if data is None:
                return
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except (OSError, ValueError):
                return

    @staticmethod
    def _stderrLoop(proc):
        for raw in iter(proc.stderr.readline, b''):
            text = raw.decode('utf-8', 'replace').rstrip()
            if text:
                logger.info('data server: %s', text)

    def _send(self, message: dict):
        if self._writeQueue is None:
            raise DataServerCrashed('the data server is not running')
        self._writeQueue.put(protocol.encode(message))

    # ------------------------------------------------------------------ events (loop thread)
    def _onExit(self, generation, proc):
        if generation != self._generation:
            return                      # a server the window killed on purpose
        self.crashes += 1
        code = proc.poll()
        logger.warning('The data server stopped (exit code %s); it is started again.', code)
        self._proc = None
        self._failAll(DataServerCrashed(f'the data server stopped (exit code {code}) before the answer was in'))
        self._unlinkUnacked()
        if self.enabled:
            self.restarts += 1
            self._spawn()

    def _failAll(self, error):
        requests, self._requests = self._requests, {}
        for request in requests.values():
            if not request.future.done():
                request.future.set_exception(error)
                request.future.exception()  # mark retrieved: a dropped request may have no awaiter

    def _unlinkUnacked(self):
        from foamflow.services.data_server import shm_codec
        names, self._unacked = list(self._unacked), set()
        shm_codec.unlinkByName(names)

    def _onMessage(self, generation, message):
        if generation != self._generation:
            if message.get('kind') == protocol.DATASET:
                from foamflow.services.data_server import shm_codec
                shm_codec.unlinkByName(message.get('blocks', ()))
            return
        rid = message.get('id')
        request = self._requests.get(rid)
        kind = message.get('kind')
        if kind == protocol.PLAN:
            if request is not None:
                request.plan = message
                request.phase = message.get('phase')
                request.planBytes = int(message.get('bytes') or 0)
                request.planStart = self._readBytes()
                self._ensureProgress()
            return
        if kind == protocol.PROGRESS:
            if request is not None and not request.dropped:
                request.phase = message.get('phase') or 'volume'
                fraction = float(message.get('fraction') or 0.0)
                if request.onProgress is not None:
                    try:
                        request.onProgress(fraction, message.get('text') or '')
                    except Exception:  # noqa: BLE001 - a callback never breaks a request
                        logger.debug('progress callback failed', exc_info=True)
                self._emitProgress(request, fraction)
            return
        if kind == protocol.DATASET:
            self._unacked.update(message.get('blocks', ()))
            if request is None or request.dropped or request.future.done():
                self._ack(message.get('blocks', ()))
                self._requests.pop(rid, None)
                return
            self._requests.pop(rid, None)
            tasks.spawn(self._receive(request, message, generation), owner=self, name='data server answer')
            return
        self._requests.pop(rid, None)
        if request is None or request.future.done():
            return
        if kind == protocol.RESULT:
            request.future.set_result(message.get('value'))
        elif kind == protocol.ERROR:
            cls = MemoryRefused if message.get('type') == protocol.MEMORY_REFUSED else DataServerError
            request.future.set_exception(cls(message.get('type'), message.get('message', ''),
                                             message.get('details')))
        self._emitProgress(request, 1.0)

    def _ack(self, blocks):
        blocks = list(blocks)
        if not blocks:
            return
        self._unacked.difference_update(blocks)
        try:
            self._send({'kind': protocol.ACK, 'blocks': blocks})
        except DataServerError:
            pass

    async def _receive(self, request, message, generation):
        from foamflow.services.data_server import shm_codec
        blocks = message.get('blocks', ())
        try:
            copies = await asyncio.to_thread(shm_codec.copyOut, message['arrays'])
        except shm_codec.LostAnswer as error:
            self._unacked.difference_update(blocks)
            if not request.future.done():
                request.future.set_exception(DataServerCrashed(f'the answer was lost: {error}'))
            return
        finally:
            if generation == self._generation:
                self._ack(blocks)
        if request.future.done():       # soft-cancelled while copying
            return
        obj = await shm_codec.buildAsync(message['tree'], copies, pause=_yield)
        if not request.future.done():
            request.future.set_result((obj, list(message.get('warnings') or ()), message.get('seconds')))
        self._emitProgress(request, 1.0)

    # ------------------------------------------------------------------ progress
    def addProgressListener(self, fn: Callable):
        """``fn(requestId, phase, fraction, elapsed, cpuSeconds)``."""
        if fn not in self._progressListeners:
            self._progressListeners.append(fn)

    def removeProgressListener(self, fn: Callable):
        if fn in self._progressListeners:
            self._progressListeners.remove(fn)

    def _readBytes(self):
        try:
            return self._process().io_counters().read_bytes
        except Exception:  # noqa: BLE001
            return None

    def _ensureProgress(self):
        if self._progressTask is None or self._progressTask.done():
            self._progressTask = tasks.spawn(self._progressLoop(), owner=self, name='data server progress')

    async def _progressLoop(self):
        while True:
            planned = [r for r in self._requests.values() if r.plan is not None and not r.future.done()]
            if not planned:
                return
            now = self._readBytes()
            for request in planned:
                fraction = 0.0
                if now is not None and request.planStart is not None and request.planBytes > 0:
                    fraction = min(0.99, max(0.0, (now - request.planStart) / request.planBytes))
                self._emitProgress(request, fraction)
            await asyncio.sleep(PROGRESS_SECONDS)

    def _emitProgress(self, request, fraction):
        if not self._progressListeners:
            return
        cpu = None
        try:
            times = self._process().cpu_times()
            cpu = times.user + times.system
        except Exception:  # noqa: BLE001
            pass
        for fn in list(self._progressListeners):
            try:
                fn(request.rid, request.phase, fraction, time.perf_counter() - request.started, cpu)
            except Exception:  # noqa: BLE001 - a listener never breaks a read
                logger.debug('progress listener failed', exc_info=True)

    # ------------------------------------------------------------------ requests
    def submit(self, kind: str, onProgress: Optional[Callable] = None, **fields):
        """``(requestId, future)``; the future gives the result value, or ``(dataset, warnings, seconds)``.
        ``onProgress(fraction, text)`` gets the ``progress`` frames of a volume op (loop thread)."""
        if not self.enabled:
            raise DataServerError('Stopped', 'the data server is not started')
        if self._proc is None or self._proc.poll() is not None:
            self._spawn()
        loop = asyncio.get_running_loop()
        self._loop = loop
        rid = next(self._ids)
        future = loop.create_future()
        request = _Request(rid, kind, future)
        request.onProgress = onProgress
        self._requests[rid] = request
        self._send(dict(fields, id=rid, kind=kind))
        return rid, future

    async def call(self, kind: str, onProgress: Optional[Callable] = None, **fields):
        """Submit and wait.  Cancelling the waiting task is a soft cancel of the request."""
        rid, future = self.submit(kind, onProgress=onProgress, **fields)
        try:
            return await future
        except asyncio.CancelledError:
            self.softCancel(rid)
            raise

    async def hello(self):
        return await self.call(protocol.HELLO)

    async def status(self):
        return await self.call(protocol.STATUS)

    async def open(self, case, foamFile, source, refresh=False):
        return await self.call(protocol.OPEN, case=str(case), foamFile=str(foamFile), source=source,
                               refresh=bool(refresh))

    async def readTime(self, case, foamFile, source, time, refresh=False, tensors=(), timeName=None,
                       **extra):
        dataset, warnings, _seconds = await self.call(
            protocol.READ_TIME, case=str(case), foamFile=str(foamFile), source=source, time=float(time),
            refresh=bool(refresh), tensors=list(tensors), timeName=timeName, **extra)
        return dataset, warnings

    async def readTimeKeep(self, case, foamFile, source, time, refresh=False, tensors=(), timeName=None,
                           keep=None, **extra):
        """``read_time`` with ``keep`` (volume_ops server mode): the server holds the read.

        Returns ``(dataset, warnings, refState)``: the whole read (or, ``keep['boundaryOnly']``, its
        boundary blocks), the VTK warning lines and the plain state of the server's ref
        (``volume_ops.client.adoptRead(dataset, refState)``)."""
        keep = dict(keep or {})
        keep.pop('noBlock', None)
        dataset, warnings, _seconds = await self.call(
            protocol.READ_TIME, case=str(case), foamFile=str(foamFile), source=source, time=float(time),
            refresh=bool(refresh), tensors=list(tensors), timeName=timeName, keep=keep, **extra)
        state = None
        lines = []
        for item in warnings or ():
            if isinstance(item, dict) and 'volume_ref' in item:
                state = item['volume_ref']
            else:
                lines.append(item)
        return dataset, lines, state

    async def readMesh(self, case, foamFile, source, internalOnly=False, refresh=False, time=0.0, **extra):
        dataset, warnings, _seconds = await self.call(
            protocol.MESH, case=str(case), foamFile=str(foamFile), source=source,
            internalOnly=bool(internalOnly), refresh=bool(refresh), time=float(time), **extra)
        return dataset, warnings

    async def readBoundary(self, case, regions, layout='auto'):
        """``({region: {patch: vtkPolyData}}, meshInTimeDirs)`` from FoamFlow's own boundary reader."""
        from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet
        dataset, warnings, _seconds = await self.call(protocol.BOUNDARY, case=str(case), regions=list(regions),
                                                      layout=layout)
        out = {}
        for i in range(dataset.GetNumberOfBlocks()):
            region = dataset.GetBlock(i)
            rname = dataset.GetMetaData(i).Get(vtkCompositeDataSet.NAME())
            out[rname] = {region.GetMetaData(j).Get(vtkCompositeDataSet.NAME()): region.GetBlock(j)
                          for j in range(region.GetNumberOfBlocks())}
        return out, 'mesh_in_time_dirs' in warnings

    async def estimate(self, case, source):
        return await self.call(protocol.ESTIMATE, case=str(case), source=source)

    async def release(self, case=None):
        return await self.call(protocol.RELEASE, case=None if case is None else str(case))


async def _yield():
    await asyncio.sleep(0)

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_flags  # noqa: E402
