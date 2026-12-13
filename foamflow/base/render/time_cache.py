# -*- coding: utf-8 -*-
"""Reader-level LRU cache for transient OpenFOAM timesteps.

W1-B: entries are keyed by (case, exact time value) and carry the source,
the cache generation and the time directory's file fingerprint they were read
at.  ``invalidate()`` bumps the generation; a read captures the generation at
its start and its ``put`` is refused when the generation moved meanwhile, so a
read in flight across an invalidation can never publish a stale block
(GFX-001).  ``get`` treats a fingerprint or source mismatch as a miss
(same-time overwrite, new field written into a cached time).
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from decimal import Decimal
from pathlib import Path
from typing import Optional

from vtkmodules.vtkCommonDataModel import vtkMultiBlockDataSet

from foamflow.base.render.performance import estimateFilterBytes

logger = logging.getLogger(__name__)


def _clone(obj):
    if obj is None:
        return None
    out = obj.NewInstance()
    out.ShallowCopy(obj)
    return out


def _countCells(obj) -> int:
    if obj is None:
        return 0
    if isinstance(obj, vtkMultiBlockDataSet):
        total = 0
        for i in range(obj.GetNumberOfBlocks()):
            total += _countCells(obj.GetBlock(i))
        return total
    try:
        return int(obj.GetNumberOfCells())
    except Exception:
        return 0


def _timeKey(timeValue) -> Decimal:
    if isinstance(timeValue, Decimal):
        return timeValue
    if isinstance(timeValue, str):
        return Decimal(timeValue.strip())
    return Decimal(repr(float(timeValue)))


_ANY = object()


class TimeCache:
    def __init__(self, maxBytes: int = 4 * 1024 ** 3):
        self.maxBytes = int(maxBytes)
        self._items = OrderedDict()
        self._bytes = 0
        self.hits = 0
        self.misses = 0
        self.stale = 0
        self.refusedPuts = 0
        self.generation = 0
        self.lastReadSeconds = 0.0
        self.lastReadWasHit = False

    def key(self, caseRoot: Path, timeValue):
        """(case id, exact time value); 100, 100.0 and '1e2' share one key."""
        return str(Path(caseRoot).resolve()), _timeKey(timeValue)

    def get(self, caseRoot: Path, timeValue, source=_ANY, fingerprint=_ANY):
        key = self.key(caseRoot, timeValue)
        entry = self._items.get(key)
        if entry is not None and (
                entry['generation'] != self.generation
                or (source is not _ANY and entry['source'] != source)
                or (fingerprint is not _ANY and entry['fingerprint'] != fingerprint)):
            self._drop(key)
            self.stale += 1
            logger.debug('time cache entry stale for %s', key)
            entry = None
        if entry is None:
            self.misses += 1
            self.lastReadWasHit = False
            return None
        self._items.move_to_end(key)
        self.hits += 1
        self.lastReadWasHit = True
        logger.debug('time cache hit for %s', key)
        return _clone(entry['value'])

    def contains(self, caseRoot: Path, timeValue) -> bool:
        entry = self._items.get(self.key(caseRoot, timeValue))
        return entry is not None and entry['generation'] == self.generation

    def put(self, caseRoot: Path, timeValue, value, generation: Optional[int] = None,
            source=None, fingerprint=None) -> bool:
        """Store ``value``; refused (returns False) when ``generation`` is stale."""
        if value is None:
            return False
        if generation is not None and generation != self.generation:
            self.refusedPuts += 1
            logger.info('time cache: refused a put for t=%s read at generation %s '
                        '(now %s)', timeValue, generation, self.generation)
            return False
        key = self.key(caseRoot, timeValue)
        self._drop(key)
        cells = _countCells(value)
        size = estimateFilterBytes(cells, copies=1)
        self._items[key] = {'size': size, 'value': _clone(value), 'generation': self.generation,
                            'source': source, 'fingerprint': fingerprint}
        self._bytes += size
        self._evict()
        return True

    def _drop(self, key):
        entry = self._items.pop(key, None)
        if entry is not None:
            self._bytes -= entry['size']

    def _evict(self):
        while self._bytes > self.maxBytes and self._items:
            _, entry = self._items.popitem(last=False)
            self._bytes -= entry['size']

    def invalidate(self, caseRoot: Optional[Path] = None, times=None) -> int:
        """Bump the generation (in-flight reads may not publish) and drop the
        matching entries: all, one case, or the given times of one case."""
        self.generation += 1
        if caseRoot is None:
            self._items.clear()
            self._bytes = 0
        else:
            case = str(Path(caseRoot).resolve())
            wanted = None if times is None else {_timeKey(t) for t in times}
            for key in [k for k in self._items if k[0] == case
                        and (wanted is None or k[1] in wanted)]:
                self._drop(key)
            # entries of other times survive the bump
            for key, entry in self._items.items():
                entry['generation'] = self.generation
        return self.generation

    def clear(self):
        self.invalidate()
        self.hits = 0
        self.misses = 0
        self.lastReadSeconds = 0.0
        self.lastReadWasHit = False

    def stats(self):
        return {
            'items': len(self._items),
            'bytes': self._bytes,
            'maxBytes': self.maxBytes,
            'hits': self.hits,
            'misses': self.misses,
            'stale': self.stale,
            'refusedPuts': self.refusedPuts,
            'generation': self.generation,
            'lastReadSeconds': self.lastReadSeconds,
            'lastReadWasHit': self.lastReadWasHit,
        }


GLOBAL_TIME_CACHE = TimeCache()
_prefetchTask: Optional[asyncio.Task] = None
_prefetchKey = None


async def readTime(caseRoot: Path, timeValue, region: Optional[str] = None):
    """The block of ``timeValue`` read from the source that has it.

    Raises ``AmbiguousTime`` / ``TimeUnavailable`` (results_context) instead of
    letting VTK snap to a neighbouring time."""
    from foamflow.services.results.results_context import fingerprint
    from foamflow.services.results.results_service import ResultsService

    started = time.perf_counter()
    context = ResultsService.instance().context(caseRoot)
    resolution = context.resolve(timeValue, region)
    stamp = fingerprint(resolution.path)
    staleBefore = GLOBAL_TIME_CACHE.stale
    cached = GLOBAL_TIME_CACHE.get(caseRoot, resolution.value, source=resolution.source,
                                   fingerprint=stamp)
    if cached is not None:
        GLOBAL_TIME_CACHE.lastReadSeconds = time.perf_counter() - started
        logger.info('time cache hit case=%s time=%s seconds=%.6f',
                    caseRoot, timeValue, GLOBAL_TIME_CACHE.lastReadSeconds)
        return cached
    wasStale = GLOBAL_TIME_CACHE.stale != staleBefore
    generation = GLOBAL_TIME_CACHE.generation

    from foamflow.openfoam.openfoam_reader import OpenFOAMReader
    async with OpenFOAMReader() as reader:
        mBlock = await reader.readResolved(resolution, refreshInfo=wasStale)
    GLOBAL_TIME_CACHE.put(caseRoot, resolution.value, mBlock, generation=generation,
                          source=resolution.source, fingerprint=stamp)
    GLOBAL_TIME_CACHE.lastReadSeconds = time.perf_counter() - started
    GLOBAL_TIME_CACHE.lastReadWasHit = False
    logger.info('time cache miss case=%s time=%s (%s %s) seconds=%.6f',
                caseRoot, timeValue, resolution.source, resolution.dir_name,
                GLOBAL_TIME_CACHE.lastReadSeconds)
    return _clone(mBlock)


def cancelPrefetch():
    global _prefetchTask, _prefetchKey
    if _prefetchTask is not None and not _prefetchTask.done():
        _prefetchTask.cancel()
    _prefetchTask = None
    _prefetchKey = None


def prefetchStatus():
    return {
        'active': _prefetchTask is not None and not _prefetchTask.done(),
        'key': _prefetchKey,
    }


def schedulePrefetch(caseRoot: Path, currentTime: float, times):
    global _prefetchTask, _prefetchKey
    ordered = sorted(float(t) for t in times)
    try:
        index = ordered.index(float(currentTime))
    except ValueError:
        return
    if index + 1 >= len(ordered):
        return
    nextTime = ordered[index + 1]
    key = GLOBAL_TIME_CACHE.key(caseRoot, nextTime)
    if GLOBAL_TIME_CACHE.contains(caseRoot, nextTime):
        return
    if _prefetchTask is not None and not _prefetchTask.done():
        if _prefetchKey == key:
            return
        _prefetchTask.cancel()
    _prefetchKey = key

    async def _run():
        try:
            await readTime(caseRoot, nextTime)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('time prefetch failed for %s', nextTime)

    try:
        _prefetchTask = asyncio.create_task(_run())
    except RuntimeError:
        _prefetchTask = None
