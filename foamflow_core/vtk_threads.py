#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import functools
import contextvars
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

logger = logging.getLogger(__name__)

_WORKER_PREFIX = 'foamflow-vtk'
_pool = ThreadPoolExecutor(1, thread_name_prefix=_WORKER_PREFIX)  # To make only one thread running for VTK

# vtkThreadLock = asyncio.Lock()
vtkThreadLock: asyncio.Lock = None  # it should be initialized in main as soon as main loop is created

# Executor jobs whose awaiting task was cancelled while the job still ran
# (GFX-FU-001).  Their protections (rendering hold, vtkThreadLock) stay held
# until the job exits; callWhenIdle() defers reader-ownership release likewise.
_draining: set = set()
_idleCallbacks: list = []
# FF-1114A: called on the event-loop (GUI) thread after every job, e.g. the drain of VTK's
# output into the 'vtk' logger (core_utils.diagnostics.drain_vtk_output).
_jobEndHooks: list = []


def addJobEndHook(hook):
    """Call ``hook()`` on the event-loop thread after each vtk_run_in_thread job ends."""
    if hook not in _jobEndHooks:
        _jobEndHooks.append(hook)


def removeJobEndHook(hook):
    if hook in _jobEndHooks:
        _jobEndHooks.remove(hook)


def _runJobEndHooks():
    for hook in list(_jobEndHooks):
        try:
            hook()
        except Exception:
            logger.exception('vtk job-end hook failed')


# Copied from asyncio.to_thread
async def _to_vtk_thread(func, /, *args, **kwargs):
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    func_call = functools.partial(ctx.run, func, *args, **kwargs)
    return await loop.run_in_executor(_pool, func_call)


_holdRendering = False


def holdRendering():
    """Holds VTK rendering while VTK is working in background

    Raises:
        AssertionError: Rendering is already on hold
    """
    global _holdRendering

    if _holdRendering:
        raise AssertionError

    _holdRendering = True


def resumeRendering():
    """Resume VTK rendering

    Raises:
        AssertionError: Rendering is not hold
    """
    global _holdRendering

    if not _holdRendering:
        raise AssertionError

    _holdRendering = False


def isRenderingHold():
    return _holdRendering


def isDraining() -> bool:
    """True while an orphaned (cancelled-awaiter) VTK job is still running."""
    return bool(_draining)


def callWhenIdle(callback):
    """Run ``callback()`` now if no orphaned VTK job runs, else when the last one exits."""
    if not _draining:
        callback()
    else:
        _idleCallbacks.append(callback)


async def wait_idle():
    """Await until no orphaned VTK job is running."""
    while _draining:
        fut = next(iter(_draining))
        try:
            await asyncio.shield(fut)
        except BaseException:   # noqa: BLE001 - only waiting for it to finish
            pass
        _draining.discard(fut)


def isWorkerThread() -> bool:
    """True on the VTK worker thread."""
    return threading.current_thread().name.startswith(_WORKER_PREFIX)


def waitWorkerIdleBlocking(timeout=None) -> bool:
    """Block the calling thread until the VTK worker has finished the job it
    runs now and every job already queued in its pool (GH S11: a capture
    that cannot await).  The event loop is NOT re-entered; jobs that still
    wait for ``vtkThreadLock`` are not in the pool and are not waited for.
    Returns False on timeout, and at once (True) on the worker itself."""
    if isWorkerThread():
        return True
    try:
        _pool.submit(lambda: None).result(timeout)
    except TimeoutError:
        return False
    return True


def _runIdleCallbacks():
    if _draining:
        return
    callbacks = list(_idleCallbacks)
    _idleCallbacks.clear()
    for cb in callbacks:
        try:
            cb()
        except Exception:
            logger.exception('vtk idle callback failed')


async def vtk_run_in_thread(func, /, *args, **kwargs):
    lock = vtkThreadLock
    await lock.acquire()
    holdRendering()
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    fut = asyncio.wrap_future(
        _pool.submit(functools.partial(ctx.run, func, *args, **kwargs)), loop=loop)

    def release(_=None):
        # Always resume, even if the VTK call raised or the awaiting task was
        # cancelled -- otherwise rendering stays held and every later VTK
        # operation wedges on the next holdRendering() assert.
        try:
            resumeRendering()
        finally:
            lock.release()
            _runJobEndHooks()

    try:
        result = await asyncio.shield(fut)
    except asyncio.CancelledError:
        if fut.done():
            release()
            raise
        # GFX-FU-001: the awaiting task is cancelled but the executor job is
        # still running on the VTK reader.  Keep the rendering hold and the
        # VTK lock until the job exits, so no main-thread caller can touch the
        # reader (SetTimeValue/Modified/...) while its Update runs.  The task
        # itself unwinds now; the job's result/exception is consumed here.
        _draining.add(fut)

        def drained(f):
            _draining.discard(f)
            if not f.cancelled():
                f.exception()       # consume; logged below if any
            release()
            _runIdleCallbacks()

        fut.add_done_callback(drained)
        raise
    except BaseException:
        release()
        raise
    release()
    return result
