#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Facade-owned results lifecycle service (W1-B).

* ``context()`` -- the one :class:`ResultsContext` of the open case.  A cheap
  stamp (root / processor0 mtimes, postProcessing, mesh file stats) decides
  whether it is rebuilt; a rebuilt context is diffed against the previous one
  and an external change (new layout, new mesh, a time removed or rewritten)
  invalidates exactly what it affects.
* ``invalidate(reason, scope, times)`` -- the single invalidation entry:
  bump the cache generation, cancel the prefetch, drop the matching cache
  entries, flag the reader for re-setup (LAYOUT/MESH) or an information
  refresh, drop the context and emit ``resultsInvalidated(generation, scope)``
  so open graphics rebind (also for the same uuid).
* ``fields_written(times)`` -- hook for writers of new/rewritten fields
  (W2-C, collateral fields, mesh quality, wall shear stress).
"""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from .results_context import (ResultsContext, build_context, diff_scope, iter_values,
                              stamps)

logger = logging.getLogger(__name__)

ALL = 'ALL'
TIMES = 'TIMES'
MESH = 'MESH'
LAYOUT = 'LAYOUT'
SCOPES = (ALL, TIMES, MESH, LAYOUT)


class ResultsService(QObject):
    resultsInvalidated = Signal(int, object)   # (generation, scope)

    _instance = None
    _instanceLock = threading.Lock()

    @classmethod
    def instance(cls) -> 'ResultsService':
        with cls._instanceLock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._context: Optional[ResultsContext] = None
        self._generation = 0
        self.log: list = []          # (generation, reason, scope) -- last 50
        self._notices: set = set()
        try:   # FA-A55-7: a file the reader could not read is told, not dropped silently
            from foamflow.openfoam.openfoam_reader import OpenFOAMReader
            OpenFOAMReader().readerError.connect(self._readerError)
        except Exception:
            logger.debug('results: reader errors are not told', exc_info=True)

    # ------------------------------------------------------------------ context
    @staticmethod
    def _currentRoot():
        from foamflow.openfoam.file_system import FileSystem
        # caseRoot() is Path('.') before a case is set (FF-H650): no case.
        has = getattr(FileSystem, 'hasCase', None)
        if has is not None and not has():
            return None
        return FileSystem.caseRoot()

    def context(self, root=None) -> ResultsContext:
        """Synchronous snapshot for ``root`` (default: the open case)."""
        root = Path(root) if root is not None else self._currentRoot()
        if root is None:
            return build_context(Path('.'), self._generation)
        if not self._isCurrent(root):
            return build_context(root, self._generation)
        with self._lock:
            ctx = self._context
        if ctx is not None and ctx.case_root == root and ctx.stamp == stamps(root):
            return ctx
        return self._adopt(build_context(root, self._generation))

    def _isCurrent(self, root: Path) -> bool:
        current = self._currentRoot()
        return current is not None and Path(current) == Path(root)

    def _adopt(self, new: ResultsContext) -> ResultsContext:
        with self._lock:
            old = self._context
            self._context = new
        scope, times = diff_scope(old, new)
        if scope is not None:
            logger.info('results: on-disk change detected (%s)', scope)
            self.invalidate('disk change', scope, times, _keepContext=new)
            new = dataclasses.replace(new, generation=self._generation)
            with self._lock:
                self._context = new
        return new

    async def refresh_context(self, root=None) -> ResultsContext:
        """Build the context in a worker thread (paths only) and adopt it."""
        root = Path(root) if root is not None else self._currentRoot()
        if root is None:
            return self.context()
        new = await asyncio.to_thread(build_context, root, self._generation)
        if not self._isCurrent(root):
            return new
        return self._adopt(new)

    def times(self, include_generated: bool = True) -> list:
        return self.context().times(include_generated)

    @property
    def generation(self) -> int:
        return self._generation

    # ------------------------------------------------------------------ invalidation
    def invalidate(self, reason: str, scope: str = ALL, times=None, _keepContext=None) -> int:
        if scope not in SCOPES:
            raise ValueError(f'unknown invalidation scope {scope!r}')
        from foamflow.base.render import time_cache
        root = self._currentRoot()
        time_cache.cancelPrefetch()
        if scope == TIMES and times is not None and root is not None:
            generation = time_cache.GLOBAL_TIME_CACHE.invalidate(root, iter_values(times))
        else:
            generation = time_cache.GLOBAL_TIME_CACHE.invalidate()
        self._generation = generation
        try:
            from foamflow.openfoam.openfoam_reader import OpenFOAMReader
            reader = OpenFOAMReader()
            # flags only: VTK is touched under the reader lock on next entry
            if scope in (LAYOUT, MESH):
                reader._needsSetup = True
            else:
                reader._needsRefresh = True
        except Exception:
            logger.debug('reader flag not set', exc_info=True)
        with self._lock:
            if _keepContext is None:
                self._context = None
        self.log.append((generation, reason, scope))
        del self.log[:-50]
        logger.info('results invalidated: %s scope=%s times=%s generation=%s',
                    reason, scope, sorted(map(str, times)) if times else '-', generation)
        payload = scope if scope != TIMES else (TIMES, tuple(sorted(iter_values(times))) if times else ())
        try:
            self.resultsInvalidated.emit(generation, payload)
        except RuntimeError:
            logger.debug('resultsInvalidated emit failed', exc_info=True)
        return generation

    async def ainvalidate(self, reason: str, scope: str = ALL, times=None) -> int:
        """invalidate() then wait for an orphaned VTK job to drain, so a
        following setupReader for a new root cannot overlap it."""
        generation = self.invalidate(reason, scope, times)
        from foamflow_core import vtk_threads
        await vtk_threads.wait_idle()
        return generation

    def fields_written(self, times=None, reason: str = 'fields written') -> int:
        """Hook for anything that writes fields into existing time directories."""
        if times:
            return self.invalidate(reason, TIMES, times)
        return self.invalidate(reason, ALL)

    async def refresh(self, reason: str = 'refresh', hard: bool = True):
        """The Refresh path.

        hard (Refresh button, solver end): invalidate ALL -- every cached block
        and every bound graphic is re-read -- and rescan the reader.
        soft (page shown): rescan the disk off the GUI thread; only what the
        diff against the previous context shows as changed is invalidated,
        and the reader applies the resulting flags when it is next entered."""
        from foamflow.openfoam.openfoam_reader import OpenFOAMReader
        if not hard:
            await self.refresh_context()
            async with OpenFOAMReader():
                pass
            return
        async with OpenFOAMReader() as reader:
            await reader.refresh(reason)      # invalidate(ALL) + rescan

    def notice_once(self, key) -> bool:
        """True the first time ``key`` is seen (one-shot user notices)."""
        with self._lock:
            if key in self._notices:
                return False
            self._notices.add(key)
            return True

    @staticmethod
    def collated_processor_dirs(root) -> list:
        """Sorted names of the collated ``processors<N>`` folders of ``root``
        (OpenFOAM 13 fileOperation.C:70, processorsBaseDir "processors");
        [] when there are none or the folder cannot be read."""
        try:
            return sorted(p.name for p in Path(root).glob('processors[0-9]*') if p.is_dir())
        except OSError:
            return []

    def cell_set_names(self, region: str = '') -> list:
        """The readable cell sets of ``region`` in the open case
        (cell_selection_eval.cellSetNames); [] with no case open."""
        root = self._currentRoot()
        if root is None:
            return []
        from foamflow.base.selection.cell_selection_eval import cellSetNames
        return cellSetNames(root, region or '')


    def _readerError(self, text: str) -> None:
        """FA-A55-7: tell (once per message) that the reader could not read a
        file; the field it holds is missing at that time."""
        if not self.notice_once(('readerError', text)):
            return
        try:
            from foamflow.view.results.graphics import results_notice
            results_notice.tell(f'A results file could not be read, so its field is missing at '
                                f'this time: {text}')
        except Exception:   # noqa: BLE001 - the message is in the log already
            logger.debug('results: reader error not shown', exc_info=True)

def results_service() -> ResultsService:
    return ResultsService.instance()


def notify_invalidate(reason: str, scope: str = ALL, times=None):
    """Best-effort hook for call sites that must never fail because of it."""
    try:
        return ResultsService.instance().invalidate(reason, scope, times)
    except Exception:
        logger.exception('results invalidation failed (%s)', reason)
        return None

