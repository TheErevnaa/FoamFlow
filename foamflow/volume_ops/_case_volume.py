#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Volumes for code that has no graphic: the Results API and the Plots page (R11.14 A2.4 P5).

- ``volumeAt(caseRoot, time, region)``: the ``VolumeRef`` of a case time.  Local
  mode: the time cache's read (``time_cache.readTime``, A2.3's read path),
  held by ``client.hold``.  The last ``MAX_CASE_REFS`` are kept (a probe or a
  plot asked again at the same time reuses the volume and its merged mesh);
  older ones are released, so a series over many times holds one or two
  volumes, not sixteen.  Server mode (``client.serverActive()``): ``client.holdTime``,
  the data server holds the read and nothing crosses the pipe.
- ``volumeOf(obj)``: an async context giving the ref of ``obj``: a ref, a
  graphic, a block ``readGraphicMesh`` tagged, or (injected test readers,
  report-phase grids) a block or grid held for the length of the context and
  released after it.

Private module (``_``): the registry does not scan it.  No Qt import.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path

from foamflow.volume_ops import client
from foamflow.volume_ops.ref import VolumeRef

#: API / plot volumes kept at once (each may carry merged meshes of its regions)
MAX_CASE_REFS = 2

_refs: 'OrderedDict[tuple, VolumeRef]' = OrderedDict()
_lock = threading.Lock()


def _remember(key, ref) -> list:
    """Keep ``ref`` under ``key``; the refs pushed out (to release)."""
    gone = []
    with _lock:
        old = _refs.pop(key, None)
        if old is not None and old is not ref:
            gone.append(old)
        _refs[key] = ref
        while len(_refs) > MAX_CASE_REFS:
            gone.append(_refs.popitem(last=False)[1])
    return gone


async def volumeAt(caseRoot, timeValue, region=None) -> VolumeRef:
    """The ref of the whole read of ``caseRoot`` at ``timeValue`` (``region``
    picks the time directory as ``readTime`` does; the region rule of each
    request is in its params).  Raises what ``readTime`` raises
    (``TimeUnavailable``, ``AmbiguousTime``, ``TimeMismatch``)."""
    from foamflow.base.render.time_cache import GLOBAL_TIME_CACHE, readTime
    from foamflow.services.results.results_context import fingerprint
    from foamflow.services.results.results_service import ResultsService
    root = Path(caseRoot)
    resolution = ResultsService.instance().context(root).resolve(timeValue, region)
    generation = GLOBAL_TIME_CACHE.generation
    key = (str(root), str(resolution.value), resolution.source, fingerprint(resolution.path), generation)
    with _lock:
        ref = _refs.get(key)
    if ref is not None and client.isHeld(ref):
        with _lock:
            _refs.move_to_end(key)
        return ref
    if client.serverActive():       # the data server holds the read; nothing crosses
        source = resolution.source if isinstance(resolution.source, str) else 'SERIAL'
        ref = await client.holdTime(str(root), float(resolution.value), '', source, generation,
                                    timeName=resolution.dir_name)
        for old in _remember(key, ref):
            client.release(old)
        return ref
    block = await readTime(root, timeValue, region)
    ref = await client.holdAsync(str(root), resolution.dir_name, block, None, region='',
                                 source=resolution.source if isinstance(resolution.source, str) else 'SERIAL',
                                 generation=generation)
    for old in _remember(key, ref):
        client.release(old)
    return ref


def forget() -> int:
    """Release every volume ``volumeAt`` keeps (a case switch, tests)."""
    with _lock:
        refs = list(_refs.values())
        _refs.clear()
    for ref in refs:
        client.release(ref)
    return len(refs)


@asynccontextmanager
async def volumeOf(obj, case: str = '', time: str = ''):
    """The ref of ``obj`` for the length of the context (see the module notes)."""
    ref = client.refOf(obj)
    if ref is not None and client.isHeld(ref):
        yield ref
        return
    if obj is None or isinstance(obj, VolumeRef):
        raise client.VolumeReleased(f'{obj!r} names no held volume')
    if obj.IsA('vtkMultiBlockDataSet'):
        ref = await client.holdAsync(case, time, obj, None)
    else:
        ref = await client.holdAsync(case, time, None, obj)
    try:
        yield ref
    finally:
        client.release(ref)


# --------------------------------------------------------------------------- the graphics' read (R11.14 A2 enforce)
async def caseTimeBlock(caseRoot, timeValue):
    """The block of one case time for a graphic (``time_cache.readTime``).  Server mode
    with ``client.ENFORCE``: the boundary blocks only, tagged with the ref of the read the
    data server holds; local mode: the whole read, as before."""
    from foamflow.base.render.time_cache import readTime
    return await readTime(caseRoot, timeValue)


async def caseMeshBlock():
    """The mesh of the case with no time (``readerContext``: the data server's reader)."""
    from foamflow.base.render.time_cache import readerContext
    async with readerContext() as reader:
        await reader.update()
        return reader.getOutput()


def volumeInServer() -> bool:
    """The graphics' volume stays in the data server: server mode and ``ENFORCE``."""
    return bool(client.ENFORCE and client.serverActive())


async def localInternalMesh(polyMesh, derived=(), merge=None):
    """Local mode: the merged internal mesh of ``polyMesh`` (one per time and region set,
    ``internal_mesh_cache``), built in this process for volume_ops to hold."""
    if merge is None:
        from foamflow.base.graphic.internal_mesh_cache import collectInternalMesh as merge
    return await merge(polyMesh, derived)

