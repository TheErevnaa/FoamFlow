#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Results filters off the GUI thread (GH S11: FRZ-09, FRZ-13).

Vector glyphs, streamlines, stream arrows, contour lines and the exact section
cut of a large mesh run in FoamFlow's single VTK worker
(``foamflow_core.vtk_threads.vtk_run_in_thread``).  The pattern is the one of
the interaction LOD proxy in ``display_control``:

* on the GUI thread the caller configures a filter chain that NO live mapper
  is connected to, on a shallow copy of the input;
* in the worker the chain is updated and its output deep-copied into a plain
  ``vtkPolyData``;
* back on the GUI thread the copy is handed to the live mapper with
  ``SetInputData``.  A live mapper therefore never holds a filter connection,
  and the worker never touches data a mapper may be drawing.

``LatestJob`` keeps one kind of job of one owner: every request gets a
generation number, a newer request supersedes (aborts and cancels) the older
one, a stale or orphaned result is dropped, and at most one job is pending.

``isBusy`` / ``addBusyListener`` expose a busy state the Results UI can show;
``waitSettled`` is the await an image export or an animation frame capture
calls before it grabs the render window.  ``settle`` is the blocking variant
for a capture that cannot await: it is registered with
``foamflow.base.render.capture_settle`` and runs before every capture.  It
waits (without re-entering the event loop) until the VTK worker is idle,
then applies every job's finished result, and computes a job that has not
reached the worker yet right here; the job's own task then drops its result.

A compute over a volume the data server holds (``ref=`` with
``volume_ops.client.isRemote(ref)``) never runs on the GUI thread: its
request waits for the event loop, which the GUI thread is.  ``runSync`` then
goes through the worker (``submit``), ``settle`` leaves such a job to the
worker, and the blocking settle does not wait for the worker while one is in
flight (the worker may be waiting for the loop the GUI thread is blocking).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import weakref
from typing import Callable, Iterable

from foamflow.base.render import capture_settle
from foamflow.core_utils import tasks
from foamflow_core import vtk_threads

logger = logging.getLogger(__name__)

#: Inputs with more cells than this are filtered in the VTK worker.  Smaller
#: ones keep the synchronous path: the output is the same polydata, and the
#: overlay is never one frame behind its surface.  Same threshold as the
#: interaction LOD proxy (``DisplayControl._buildLodProxy``).
OFFTHREAD_MIN_CELLS = 500000

_pending: set = set()
_busyListeners: list = []
_jobs = weakref.WeakSet()     # every LatestJob that submitted work (settle)


def cellCount(data) -> int:
    """Number of cells of ``data`` (a dataset or a composite); 0 if unknown."""
    if data is None:
        return 0
    try:
        return int(data.GetNumberOfCells())
    except Exception:   # noqa: BLE001 - an unknown object is "small"
        logger.debug('cell count unavailable for %r', type(data), exc_info=True)
        return 0


def isLarge(data) -> bool:
    return cellCount(data) > OFFTHREAD_MIN_CELLS


def isBusy() -> bool:
    """True while any Results filter job is pending or running."""
    return bool(_pending)


def addBusyListener(callback: Callable[[bool], None]) -> None:
    """``callback(busy)`` is called on the GUI thread when the busy state flips."""
    if callback not in _busyListeners:
        _busyListeners.append(callback)


def removeBusyListener(callback) -> None:
    try:
        _busyListeners.remove(callback)
    except ValueError:
        pass


def _notify(busy: bool) -> None:
    for callback in list(_busyListeners):
        try:
            callback(busy)
        except Exception:   # noqa: BLE001 - a listener never breaks a job
            logger.warning('results busy listener failed', exc_info=True)


def _untrack(task) -> None:
    _pending.discard(task)
    if not _pending:
        _notify(False)
    _notifyJobs()     # AG A4 P3-3: the overlay's Cancel follows the cancellable jobs


def track(task) -> None:
    """Count ``task`` in the busy state until it is done."""
    if task is None or task.done():
        return
    first = not _pending
    _pending.add(task)
    task.add_done_callback(_untrack)
    if first:
        _notify(True)
    _notifyJobs()     # AG A4 P3-3


async def waitSettled() -> None:
    """Wait until no Results filter job is pending and no orphaned VTK job runs.

    Image export and animation frame capture call this before they grab the
    render window, so they never capture a frame with a stale overlay."""
    loop = asyncio.get_running_loop()
    while True:
        mine = [t for t in _pending if t.get_loop() is loop]
        if not mine:
            break
        await asyncio.wait(mine)
    await vtk_threads.wait_idle()


@contextlib.asynccontextmanager
async def working():
    """Count a multi-step update (e.g. ``executePipeline``) as busy, so
    ``waitSettled`` also waits for the steps that follow a worker job."""
    marker = asyncio.get_running_loop().create_future()
    track(marker)
    try:
        yield
    finally:
        if not marker.done():
            marker.set_result(None)


def isRemoteRef(ref) -> bool:
    """``ref`` names a volume the data server holds (its compute must not run here)."""
    if ref is None:
        return False
    try:
        from foamflow.volume_ops import client
        return bool(client.isRemote(ref))
    except Exception:  # noqa: BLE001 - no volume_ops: nothing is remote
        return False


def settle() -> None:
    """Blocking ``waitSettled`` for a capture that cannot await (GUI thread).

    Waits until the VTK worker is idle, then puts every job's result in
    place: a finished one is applied, one that never reached the worker is
    computed here.  Code a caller runs after awaiting the job runs when the
    event loop resumes."""
    jobs = [job for job in list(_jobs) if job.pending]
    if not jobs:
        return
    if vtk_threads.isWorkerThread():
        return
    if any(job.remote for job in jobs):
        # a remote compute in the worker waits for the event loop (this thread): blocking here
        # would deadlock; the async waitSettled is the way to wait for it
        for job in jobs:
            if not job.remote:
                job.settle()
        return
    vtk_threads.waitWorkerIdleBlocking()
    for job in jobs:
        job.settle()


capture_settle.register(settle)
capture_settle.registerAsync(waitSettled)


def detachedCopy(output):
    """A deep copy of a filter output that no filter will write to again."""
    if output is None:
        return None
    copy = output.NewInstance()
    copy.DeepCopy(output)
    return copy


def shallowInput(data):
    """A shallow copy of ``data`` to hand to a detached chain (GUI thread)."""
    if data is None:
        return None
    copy = data.NewInstance()
    copy.ShallowCopy(data)
    return copy


def _setAbort(filters: Iterable, value: int) -> None:
    for f in filters:
        try:
            f.SetAbortExecute(value)
        except Exception:   # noqa: BLE001 - not every object is an algorithm
            logger.debug('abort flag not set on %r', f, exc_info=True)


class _Box:
    """The worker/GUI hand-over of one submitted request."""

    def __init__(self, generation, compute, apply, abortables, remote=False):
        self.generation = generation
        self.remote = remote
        self.compute = compute
        self.apply = apply
        self.abortables = abortables
        self.lock = threading.Lock()
        self.state = 'queued'       # queued | running | done | failed | claimed
        self.result = None


class LatestJob:
    """One kind of off-thread job of one owner; the latest request wins.

    ``alive()`` is checked on the GUI thread before a result is applied, so a
    result that arrives after the owner closed is dropped without touching it.
    """

    def __init__(self, alive: Callable[[], bool] = lambda: True, name: str = ''):
        self.generation = 0
        self.name = name
        self._alive = alive
        self._task = None
        self._box = None
        self._abortables: tuple = ()
        self.applied = 0      # results applied (tests, diagnostics)
        self.dropped = 0      # results dropped as stale / orphaned

    @property
    def pending(self) -> bool:
        """A request of this job is queued or running."""
        return self._task is not None and not self._task.done()

    @property
    def busy(self) -> bool:
        """``pending``, or a cancelled VTK job still runs in the worker: the
        GUI thread must not configure the filter chain synchronously now."""
        return self.pending or vtk_threads.isDraining()

    async def drain(self) -> None:
        """Supersede the job in flight and wait until the worker left it."""
        self.supersede()
        task = self._task
        if task is not None and not task.done():
            await asyncio.wait({task})
        await vtk_threads.wait_idle()

    def supersede(self) -> int:
        """Invalidate the job in flight (abort + cancel it); returns the new generation."""
        self.generation += 1
        task = self._task
        if task is not None and not task.done():
            _setAbort(self._abortables, 1)
            task.cancel()
            self.dropped += 1   # its result (if any) is never applied
        return self.generation

    @property
    def remote(self) -> bool:
        """The request in flight computes over a volume the data server holds."""
        box = self._box
        return bool(box is not None and box.remote and self.pending)

    def runSync(self, compute, apply, *, ref=None):
        """The synchronous path: compute and apply on the calling thread.

        With a ``ref`` the data server holds (``isRemoteRef``) the compute cannot run on the
        GUI thread: it goes through the worker (``submit``) and None is returned; ``apply``
        runs when the answer is in."""
        if isRemoteRef(ref) and not vtk_threads.isWorkerThread():
            self.submit(compute, apply, ref=ref)
            return None
        self.supersede()
        result = compute()
        apply(result)
        self.applied += 1
        return result

    def submit(self, compute, apply, *, abortables=(), ref=None) -> asyncio.Task:
        """Start ``compute`` in the VTK worker; ``apply(result)`` runs on the
        GUI thread if the request is still the latest and the owner alive."""
        generation = self.supersede()
        abortables = tuple(abortables)
        self._abortables = abortables
        box = _Box(generation, compute, apply, abortables, remote=isRemoteRef(ref))
        self._box = box

        def work():
            with box.lock:
                if box.state == 'claimed':
                    return None        # settle() computed it on the GUI thread
                box.state = 'running'
            _setAbort(abortables, 0)   # a superseded run may have left it set
            try:
                result = compute()
            except BaseException:
                with box.lock:
                    box.state = 'failed'
                raise
            with box.lock:
                box.result = result
                box.state = 'done'
            return result

        task = tasks.spawn(self._job(generation, work, apply), owner=tasks.PROJECT,
                           name=f'{self.name or "off-thread"} job', report=False)
        self._task = task
        _jobs.add(self)
        track(task)
        return task

    def settle(self) -> None:
        """Apply this job's latest result now (see the module ``settle``)."""
        box = self._box
        if box is None or not self.pending or box.generation != self.generation:
            return
        with box.lock:
            state = box.state
            if state == 'queued' and box.remote:
                return                 # a remote compute runs only in the worker
            if state == 'queued':
                box.state = 'claimed'
        if state == 'running':
            logger.warning('%s job still running at settle; not applied', self.name)
            return
        if state == 'failed':
            return                     # the task reports the error
        if state == 'queued':
            _setAbort(box.abortables, 0)
            result = box.compute()
        else:
            result = box.result
        self.generation += 1           # the task now drops its (same) result
        if not self._alive():
            self.dropped += 1
            return
        box.apply(result)
        self.applied += 1

    async def run(self, compute, apply, *, abortables=(), ref=None):
        """``submit`` and wait until this owner has no job in flight.

        A superseded request returns (None) instead of raising, once the
        newer one is settled, so the caller always continues on a settled
        state."""
        extra = {'ref': ref} if ref is not None else {}
        task = self.submit(compute, apply, abortables=abortables, **extra)
        try:
            await task
        except asyncio.CancelledError:
            me = asyncio.current_task()
            if not task.cancelled() or (me is not None and me.cancelling()):
                raise
            # superseded before it started: the newer request carries on
        while self.pending:
            await asyncio.wait({self._task})
        return task.result() if not task.cancelled() else None

    async def _job(self, generation, work, apply):
        try:
            result = await vtk_threads.vtk_run_in_thread(work)
        except asyncio.CancelledError:
            if generation != self.generation:
                return None          # superseded (counted there): the newer request owns it
            raise
        if generation != self.generation:
            return None              # superseded (counted in supersede)
        if not self._alive():
            self.dropped += 1        # the owner closed meanwhile
            return None
        apply(result)
        self.applied += 1
        return result

    def cancel(self) -> bool:
        """AG A4 P3-3: the user's Cancel (busy overlay). Supersede the request in
        flight, as a newer request would: its result is never applied, so the
        last completed display stays. True if one was pending."""
        if not self.pending:
            return False
        logger.info('%s job cancelled by the user', self.name or 'off-thread')
        self.supersede()
        return True


# --------------------------------------------------------------------------- #
# AG A4 P3-3: the busy overlay's Cancel for every job that can stop safely.
#
# Cancellable: every ``LatestJob`` (vector glyphs, streamlines and stream
# arrows, contour lines, the exact section cut, a particle load), whose
# ``cancel`` supersedes the request so the last completed display stays, and
# what ``registerCancellable`` adds (the pathlines / streaklines trace).
# Not cancellable, so the overlay shows no Cancel while only they run: a
# pipeline update held by ``working()`` (several steps that must finish
# together), the section tool's mesh preparation (``track`` only), and any
# other task counted with ``track`` alone.
# --------------------------------------------------------------------------- #
_cancellables = weakref.WeakSet()   # objects with ``pending`` and ``cancel()``
_jobListeners: list = []


def registerCancellable(job) -> None:
    """Offer ``job`` (``pending`` property, ``cancel()``) to the overlay's Cancel."""
    _cancellables.add(job)


def cancellableJobs() -> list:
    """The jobs running now that the overlay's Cancel can stop."""
    found = []
    for job in list(_jobs) + list(_cancellables):
        try:
            if job.pending:
                found.append(job)
        except Exception:   # noqa: BLE001 - a broken job is not offered
            logger.debug('cancellable job state unavailable', exc_info=True)
    return found


def cancelJobs() -> bool:
    """Cancel every cancellable job running now; True if there was one."""
    jobs = cancellableJobs()
    for job in jobs:
        try:
            job.cancel()
        except Exception:   # noqa: BLE001 - one job never blocks the others
            logger.warning('cancel of a Results job failed', exc_info=True)
    return bool(jobs)


def addJobsListener(callback: Callable[[], None]) -> None:
    """``callback()`` on the GUI thread when a tracked job starts or ends."""
    if callback not in _jobListeners:
        _jobListeners.append(callback)


def removeJobsListener(callback) -> None:
    try:
        _jobListeners.remove(callback)
    except ValueError:
        pass


def _notifyJobs() -> None:
    for callback in list(_jobListeners):
        try:
            callback()
        except Exception:   # noqa: BLE001 - a listener never breaks a job
            logger.warning('results jobs listener failed', exc_info=True)
