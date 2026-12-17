"""The section tool's door to the section cut (R11.14 A2.4 P4).

The cut engine (``LiveSectionCut``, ``prepared_cut``, ``merge_mesh``,
``snapshot_mesh``) moved to ``foamflow.volume_ops._section``: it runs where the
volume is held, behind the ``section.*`` requests of
``foamflow.volume_ops.locate_ops``.  It is re-exported here for its old
importers.

The window holds:

- ``SectionHandle``: one prepared cut of one graphic's volume, named by a
  handle; every cut is a ``section.cut`` request on the graphic's
  ``VolumeRef``.  In local mode (until A2.3's data server runs the requests)
  the sync methods (``cut``, ``preview``, ``preview_reduced``) run the request
  here and now, as the engine ran before; the async ones run it on the VTK
  worker.  In server mode only the async ones exist (a sync call raises).
- ``LatestCut``: "latest wins" for one graphic.  At most one cut is in flight;
  a newer plane replaces the one waiting, so a cut that has not started is
  never run.  The frame always shows the newest finished cut.  A2.3's server
  answers frames in order and cannot read its pipe while a filter runs, so the
  coalescing happens before a frame is sent; it works the same in local mode.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from foamflow.volume_ops._section import (  # noqa: F401  (re-exported)
    LiveSectionCut, _REDUCED_LONGEST_SIDE, _leaves, _to_polydata, cell_count, merge_mesh,
    prepared_cut, snapshot_mesh)

logger = logging.getLogger(__name__)


def _bounds(bmin, bmax):
    if bmin is None or bmax is None:
        return None, None
    return [float(v) for v in bmin], [float(v) for v in bmax]


class SectionHandle:
    """A prepared section cut held where the volume is (see the module notes)."""

    def __init__(self, ref, handle: str, bounds_min=None, bounds_max=None):
        self.ref = ref
        self.handle = str(handle)
        self._bmin, self._bmax = _bounds(bounds_min, bounds_max)
        self.last_ms: float = 0.0
        self.over_budget: bool = False
        self.reduced_ready: bool = False
        self.released = False

    # -- plumbing ----------------------------------------------------------
    @staticmethod
    def canBlock(ref=None) -> bool:
        """Sync requests: ``ref`` may be waited for on this thread (no ref: no data server running)."""
        from foamflow.volume_ops import client
        return client.canBlock(ref) if ref is not None else not client.serverActive()

    def _params(self, **extra) -> dict:
        params = {'handle': self.handle, 'boundsMin': self._bmin, 'boundsMax': self._bmax}
        params.update(extra)
        return params

    def _blocking(self, kind: str, **extra):
        if not self.canBlock(self.ref):
            raise RuntimeError(f'{kind}: a sync section request needs local mode; use the async form')
        from foamflow import volume_ops
        return volume_ops.requestBlocking(kind, self._params(**extra), self.ref)

    async def _request(self, kind: str, **extra):
        from foamflow import volume_ops
        return await volume_ops.request(kind, self._params(**extra), self.ref)

    def _send(self, kind: str, **extra) -> None:
        """A request whose answer nobody waits for (drag state, release)."""
        if self.canBlock(self.ref):
            try:
                self._blocking(kind, **extra)
            except LookupError:         # the volume went first: nothing to tell it
                pass
            return
        import asyncio
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        from foamflow.core_utils import tasks
        tasks.spawn(self._request(kind, **extra), owner=tasks.PROJECT, name=kind, report=False)

    def _took(self, result):
        self.last_ms = float(result.info.get('ms', 0.0))
        return result.value

    # -- setup -------------------------------------------------------------
    def set_bounds_clip(self, bounds_min, bounds_max) -> None:
        self._bmin, self._bmax = _bounds(bounds_min, bounds_max)

    def prepare(self, reduced: bool = True) -> 'SectionHandle':
        result = self._blocking('section.prepare', reduced=reduced)
        self.reduced_ready = bool(result.value.get('reducedReady'))
        return self

    async def prepareAsync(self, reduced: bool = True) -> 'SectionHandle':
        result = await self._request('section.prepare', reduced=reduced)
        self.reduced_ready = bool(result.value.get('reducedReady'))
        return self

    # -- cuts (sync: local mode) -------------------------------------------
    def cut(self, origin, normal):
        return self._took(self._blocking('section.cut', origin=list(origin), normal=list(normal),
                                         mode='exact'))

    def preview(self, origin, normal, budget_ms: float = 50.0):
        result = self._blocking('section.cut', origin=list(origin), normal=list(normal),
                                mode='preview', budgetMs=float(budget_ms))
        exact = bool(result.info.get('exact', True))
        self.over_budget = self.over_budget or not exact
        return self._took(result), exact

    def preview_reduced(self, origin, normal):
        return self._took(self._blocking('section.cut', origin=list(origin), normal=list(normal),
                                         mode='reduced'))

    # -- cuts (async: both modes) ------------------------------------------
    async def cutAsync(self, origin, normal, mode: str = 'exact'):
        result = await self._request('section.cut', origin=list(origin), normal=list(normal), mode=mode)
        return self._took(result)

    # -- drag and release --------------------------------------------------
    def begin_drag(self) -> None:
        self.over_budget = False
        self._send('section.drag', state='begin')

    def end_drag(self) -> None:
        self.over_budget = False
        self._send('section.drag', state='end')

    @property
    def exact_filter(self):
        """No filter lives in the window any more (nothing to abort here)."""
        return None

    def release(self) -> None:
        if self.released:
            return
        self.released = True
        self._send('section.release')


class LatestCut:
    """Latest wins for one graphic's cuts (see the module notes)."""

    def __init__(self, alive: Callable[[], bool] = lambda: True, name: str = 'section cut'):
        self.name = name
        self.generation = 0
        self._alive = alive
        self._dropBelow = 0         # results of generations up to this one are dropped
        self._pending: Optional[tuple] = None
        self._task = None
        self.sent = 0               # cuts requested (tests, diagnostics)
        self.applied = 0
        self.dropped = 0            # waiting cuts replaced before they started, or stale results

    @property
    def pending(self) -> bool:
        return self._task is not None and not self._task.done()

    def submit(self, handle: SectionHandle, origin, normal, apply, mode: str = 'exact'):
        """Queue a cut of ``handle``; ``apply(polydata)`` runs on the window
        when it arrives, unless the owner closed or ``supersede`` dropped it."""
        self.generation += 1
        if self._pending is not None:
            self.dropped += 1       # never started: the newer plane replaces it
        self._pending = (self.generation, handle, tuple(origin), tuple(normal), mode, apply)
        if not self.pending:
            from foamflow.core_utils import tasks
            from foamflow.view.results.graphics import offthread_jobs
            self._task = tasks.spawn(self._run(), owner=tasks.PROJECT, name=f'{self.name} job',
                                     report=False)
            offthread_jobs.track(self._task)
        return self._task

    async def _run(self) -> None:
        while self._pending is not None:
            generation, handle, origin, normal, mode, apply = self._pending
            self._pending = None
            self.sent += 1
            try:
                pd = await handle.cutAsync(origin, normal, mode)
            except LookupError:     # VolumeReleased: a newer read replaced the volume
                self.dropped += 1
                continue
            except Exception:       # noqa: BLE001 - one failed cut must not stop the drag
                logger.exception('%s failed', self.name)
                self.dropped += 1
                continue
            if generation <= self._dropBelow or not self._alive():
                self.dropped += 1
                continue
            apply(pd)
            self.applied += 1

    def supersede(self) -> int:
        """Drop the waiting cut and the result of the one in flight."""
        self.generation += 1
        self._dropBelow = self.generation
        if self._pending is not None:
            self._pending = None
            self.dropped += 1
        return self.generation
