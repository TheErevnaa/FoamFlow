# -*- coding: utf-8 -*-
"""Reader-level LRU cache for transient OpenFOAM timesteps."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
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


class TimeCache:
    def __init__(self, maxBytes: int = 4 * 1024 ** 3):
        self.maxBytes = int(maxBytes)
        self._items = OrderedDict()
        self._bytes = 0
        self.hits = 0
        self.misses = 0
        self.lastReadSeconds = 0.0
        self.lastReadWasHit = False

    def key(self, caseRoot: Path, timeValue: float):
        return str(Path(caseRoot).resolve()), float(timeValue)

    def get(self, caseRoot: Path, timeValue: float):
        key = self.key(caseRoot, timeValue)
        if key not in self._items:
            self.misses += 1
            self.lastReadWasHit = False
            return None
        size, value = self._items.pop(key)
        self._items[key] = (size, value)
        self.hits += 1
        self.lastReadWasHit = True
        logger.debug('time cache hit for %s', key)
        return _clone(value)

    def contains(self, caseRoot: Path, timeValue: float) -> bool:
        return self.key(caseRoot, timeValue) in self._items

    def put(self, caseRoot: Path, timeValue: float, value):
        if value is None:
            return
        key = self.key(caseRoot, timeValue)
        if key in self._items:
            size, _ = self._items.pop(key)
            self._bytes -= size
        cells = _countCells(value)
        size = estimateFilterBytes(cells, copies=1)
        self._items[key] = (size, _clone(value))
        self._bytes += size
        self._evict()

    def _evict(self):
        while self._bytes > self.maxBytes and self._items:
            _, (size, _) = self._items.popitem(last=False)
            self._bytes -= size

    def clear(self):
        self._items.clear()
        self._bytes = 0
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
            'lastReadSeconds': self.lastReadSeconds,
            'lastReadWasHit': self.lastReadWasHit,
        }


GLOBAL_TIME_CACHE = TimeCache()
_prefetchTask: Optional[asyncio.Task] = None
_prefetchKey = None


async def readTime(caseRoot: Path, timeValue: float):
    started = time.perf_counter()
    cached = GLOBAL_TIME_CACHE.get(caseRoot, timeValue)
    if cached is not None:
        GLOBAL_TIME_CACHE.lastReadSeconds = time.perf_counter() - started
        logger.info('time cache hit case=%s time=%s seconds=%.6f',
                    caseRoot, timeValue, GLOBAL_TIME_CACHE.lastReadSeconds)
        return cached

    from foamflow.openfoam.openfoam_reader import OpenFOAMReader
    async with OpenFOAMReader() as reader:
        reader.setTimeValue(float(timeValue))
        await reader.update()
        mBlock = reader.getOutput()
    GLOBAL_TIME_CACHE.put(caseRoot, timeValue, mBlock)
    GLOBAL_TIME_CACHE.lastReadSeconds = time.perf_counter() - started
    GLOBAL_TIME_CACHE.lastReadWasHit = False
    logger.info('time cache miss case=%s time=%s seconds=%.6f',
                caseRoot, timeValue, GLOBAL_TIME_CACHE.lastReadSeconds)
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
