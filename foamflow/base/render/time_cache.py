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
        #: FF-1114b: {case id: meshStamp} of the mesh on disk the cached blocks of the
        #: case were read against; dropped with the case's entries by ``invalidate``.
        self._meshStamps = {}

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
            source=None, fingerprint=None, meshStamp=None) -> bool:
        """Store ``value``; refused (returns False) when ``generation`` is stale.

        ``meshStamp`` (FF-1114b): ``meshStamp(caseRoot)`` taken before the read."""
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
        if meshStamp is not None:
            self._meshStamps[key[0]] = meshStamp
        self._evict()
        return True

    def meshStampOf(self, caseRoot: Path):
        """FF-1114b: the mesh stamp the case's cached blocks were read against, or None."""
        return self._meshStamps.get(str(Path(caseRoot).resolve()))

    def latestBlock(self, caseRoot: Path, source=_ANY):
        """FF-1114b: ``(time key, block)`` of the latest current-generation entry of the
        case (of ``source`` when given), or None.  The block is a shallow copy and does
        not count as a hit or a miss."""
        case = str(Path(caseRoot).resolve())
        found = None
        for key, entry in self._items.items():
            if key[0] != case or entry['generation'] != self.generation:
                continue
            if source is not _ANY and entry['source'] != source:
                continue
            if found is None or key[1] > found[0]:
                found = (key[1], entry['value'])
        return None if found is None else (found[0], _clone(found[1]))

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
            self._meshStamps.clear()
        else:
            case = str(Path(caseRoot).resolve())
            if times is None:
                self._meshStamps.pop(case, None)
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


#: FF-1114b: the polyMesh members whose identity (size, mtime) makes the mesh stamp.
MESH_STAMP_MEMBERS = ('points', 'faces', 'owner', 'neighbour', 'boundary',
                      'cellZones', 'faceZones', 'pointZones')


def _polyMeshDirs(constant: Path) -> list:
    """``constant/polyMesh`` and ``constant/<region>/polyMesh`` that exist."""
    dirs = []
    try:
        if (constant / 'polyMesh').is_dir():
            dirs.append(constant / 'polyMesh')
        for child in sorted(constant.iterdir()):
            if child.is_dir() and (child / 'polyMesh').is_dir():
                dirs.append(child / 'polyMesh')
    except OSError:
        pass
    return dirs


def meshStamp(caseRoot) -> tuple:
    """FF-1114b: the identity of the mesh on disk, cheap enough for every cache miss.

    (path, size, mtime_ns) of the polyMesh members (plain or ``.gz``) of every region,
    in ``constant`` and in every ``processor*/constant``, plus the time directories
    that hold a polyMesh.  Any re-mesh, import, transform, refine, zone write or
    decomposition rewrites one of them, so a changed mesh never has an equal stamp."""
    root = Path(caseRoot)
    out = []
    constants = [root / 'constant']
    try:
        constants += [p / 'constant' for p in sorted(root.glob('processor*')) if p.is_dir()]
    except OSError:
        pass
    for constant in constants:
        for meshDir in _polyMeshDirs(constant):
            for name in MESH_STAMP_MEMBERS:
                for fileName in (name, name + '.gz'):
                    path = meshDir / fileName
                    try:
                        st = path.stat()
                    except OSError:
                        continue
                    out.append((str(path.relative_to(root)), st.st_size, st.st_mtime_ns))
    try:
        out += [('time-mesh', str(p.relative_to(root)))
                for p in sorted(root.glob('[0-9]*/polyMesh')) + sorted(root.glob('[0-9]*/*/polyMesh'))]
    except OSError:
        pass
    return tuple(out)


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
    meshStampBefore = meshStamp(caseRoot)       # FF-1114b: taken before the read

    mBlock = await _readResolved(caseRoot, resolution, wasStale, generation)
    GLOBAL_TIME_CACHE.put(caseRoot, resolution.value, mBlock, generation=generation,
                          source=resolution.source, fingerprint=stamp, meshStamp=meshStampBefore)
    GLOBAL_TIME_CACHE.lastReadSeconds = time.perf_counter() - started
    GLOBAL_TIME_CACHE.lastReadWasHit = False
    logger.info('time cache miss case=%s time=%s (%s %s) seconds=%.6f',
                caseRoot, timeValue, resolution.source, resolution.dir_name,
                GLOBAL_TIME_CACHE.lastReadSeconds)
    return _clone(mBlock)


async def _readResolved(caseRoot, resolution, wasStale, generation):
    """FF-1115a (R11.14 A2.3): the read itself.  In the data server when the window started it (no VTK
    ``Update()`` in the window: it holds the GIL for the whole read), else in this process as before
    (unit tests, headless tools)."""
    from foamflow.services.data_server.client import DataServerClient
    client = DataServerClient.active()
    if client is None:
        from foamflow.openfoam.openfoam_reader import OpenFOAMReader
        async with OpenFOAMReader() as reader:
            return await reader.readResolved(resolution, refreshInfo=wasStale)
    return await readResolvedInServer(client, caseRoot, resolution, refresh=wasStale, generation=generation, keep=True)


async def readResolvedInServer(client, caseRoot, resolution, refresh=False, generation=None, keep=False):
    """``OpenFOAMReader.readResolved`` through the data server: the same output (mesh and every field of the
    time, macro fields expanded, symmTensor components added), as a copy built in the window.

    The server's reader is rescanned when the caller saw stale data or the cache generation moved since the
    case's last server read (``ResultsService.invalidate``: the disk changed)."""
    from foamflow.base import tensor_components
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.openfoam.openfoam_reader import OpenFOAMReader, TimeMismatch
    from foamflow.services.data_server import protocol
    from foamflow.services.data_server.client import DataServerError
    from foamflow.services.results.results_context import TimeUnavailable
    case = str(Path(caseRoot).resolve())
    generation = GLOBAL_TIME_CACHE.generation if generation is None else generation
    rescan = refresh or client.generations.get(case) != generation
    foamFile = FileSystem.foamFilePath() if FileSystem.caseRoot() is not None and \
        Path(FileSystem.caseRoot()).resolve() == Path(caseRoot).resolve() else None
    if foamFile is None:
        foamFile = _foamFileOf(caseRoot)
    try:
        mBlock, warnings = await _serverRead(client, caseRoot, foamFile, resolution, rescan, generation, keep)
    except DataServerError as error:
        if error.kind == protocol.TIME_UNAVAILABLE:
            raise TimeUnavailable(str(error)) from error
        if error.kind == protocol.TIME_MISMATCH:
            raise TimeMismatch(str(error)) from error
        raise
    client.generations[case] = generation
    if warnings:
        OpenFOAMReader().readerError.emit(_warningSummary(warnings))
    return mBlock


class _ServerReaderContext:
    """``async with readerContext() as reader`` for the call sites that used the reader directly: the same
    ``readResolved`` / ``update`` / ``getOutput`` calls, answered by the data server."""

    def __init__(self, client):
        self._client = client
        self._output = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return None

    async def readResolved(self, resolution, refreshInfo: bool = False):
        from foamflow.openfoam.file_system import FileSystem
        self._output = await readResolvedInServer(self._client, FileSystem.caseRoot(), resolution,
                                                  refresh=refreshInfo)
        return self._output

    async def update(self):
        """The mesh of a case with no time directory (nothing else to read)."""
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.openfoam.openfoam_reader import OpenFOAMReader
        caseRoot = FileSystem.caseRoot()
        self._output, _warnings = await self._client.readMesh(
            caseRoot, FileSystem.foamFilePath(), OpenFOAMReader._defaultSource(caseRoot))

    def getOutput(self):
        return self._output


def readerContext():
    """FF-1115a: the data server's reader when the window started it, else the window's OpenFOAMReader."""
    from foamflow.services.data_server.client import DataServerClient
    client = DataServerClient.active()
    if client is None:
        from foamflow.openfoam.openfoam_reader import OpenFOAMReader
        return OpenFOAMReader()
    return _ServerReaderContext(client)


def _foamFileOf(caseRoot) -> Path:
    root = Path(caseRoot)
    found = sorted(root.glob('*.foam'))
    if found:
        return found[0]
    return root / f'{root.name}.foam'


def _warningSummary(lines) -> str:
    """As ``openfoam_reader._ReaderErrors.summary``: the last line, and how many more."""
    text = lines[-1]
    more = len(lines) - 1
    return text[:240] + (f' (and {more} more)' if more > 0 else '')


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


async def _serverRead(client, caseRoot, foamFile, resolution, rescan, generation, keep=False):
    """FF-1116p (R11.14 A2 server switch, lane a23x): the time read of ``readTime`` (open, time change, prefetch,
    all-times range) in the data server.  ``keep`` (``readTime`` only, the reads the time cache stores): the server
    keeps the volume (core's ``readTimeKeep``) and the window's block is tagged with its ref
    (``volume_ops.client.adoptRead``), so the volume work that follows (``holdTime`` of this time) needs no second
    read.  The time cache holds that ref while the block is cached and releases it when the entry goes.  With
    ``ENFORCE`` on, only the boundary crosses.  Other callers (``readerContext``) read without keep, as in A2.3."""
    from foamflow.base import tensor_components
    from foamflow import volume_ops
    common = dict(refresh=rescan, tensors=tensor_components.registered(), timeName=resolution.dir_name)
    readKeep = getattr(client, 'readTimeKeep', None)
    adopt = getattr(volume_ops.client, 'adoptRead', None)
    if not keep or readKeep is None or adopt is None:
        return await client.readTime(caseRoot, foamFile, resolution.source, float(resolution.value), **common)
    # r1114-enf: only the boundary crosses when volume_ops serves the volume from the server (server mode)
    enforce = bool(volume_ops.client.ENFORCE and volume_ops.client.serverActive())
    want = {'generation': generation, 'boundaryOnly': enforce}
    if enforce:       # the graphics' volume is this read: the coordinate vector is added there
        want['coordinates'] = volume_ops.client._coordinatesName()
    mBlock, warnings, refState = await readKeep(caseRoot, foamFile, resolution.source, float(resolution.value),
                                                keep=want, **common)
    if refState is not None and mBlock is not None:
        _adopted[id(mBlock)] = adopt(mBlock, refState, timeValue=float(resolution.value))
    return mBlock, warnings


#: FF-1116p: refs adopted by ``_serverRead`` for the block ``readTime`` is about to ``put`` (keyed by id(block)).
_adopted: dict = {}


def _releaseRef(ref):
    if ref is None:
        return
    try:
        from foamflow import volume_ops
        volume_ops.client.release(ref)
    except Exception:  # noqa: BLE001 - a release that fails leaves the server's LRU to drop the read
        logger.debug('time cache: release of %s failed', ref, exc_info=True)


def _holdingRefs(method):
    """``TimeCache.put`` / ``invalidate``: an entry stored takes the ref adopted for its block; an entry that leaves
    the cache (replaced, evicted, invalidated) releases its ref; a refused put releases the adopted ref at once."""
    def wrapper(self, *args, **kwargs):
        value = args[2] if method.__name__ == 'put' and len(args) > 2 else kwargs.get('value')
        ref = _adopted.pop(id(value), None) if value is not None else None
        before = {id(e): e for e in self._items.values()}
        out = method(self, *args, **kwargs)
        stored = None
        if ref is not None:
            if out and args[:2]:
                stored = self._items.get(self.key(args[0], args[1]))
            if stored is not None:
                stored['ref'] = ref
            else:
                _releaseRef(ref)
        after = {id(e) for e in self._items.values()}
        for key, entry in before.items():
            if key not in after:
                _releaseRef(entry.get('ref'))
        return out
    wrapper.__wrapped__ = method
    wrapper.__name__ = method.__name__
    return wrapper


TimeCache.put = _holdingRefs(TimeCache.put)
TimeCache.invalidate = _holdingRefs(TimeCache.invalidate)
