#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One merged internal mesh per (time, region set), shared by graphics (GH S11, FRZ-10).

``Graphic.updatePolyMesh`` used ``foamflow_core.openfoam.polymesh.collectInternalMesh``
per graphic and per time change: a ``vtkAppendFilter`` deep copy of the whole
internal mesh each time, with the NaN padding of missing fields
(``_addArrayIfNotExists``) on the GUI thread.

``collectInternalMesh`` here is a drop-in with the same output:

* the padding AND the append run in one job of the VTK worker;
* the merged mesh is cached under the identity of what it was built from: the
  ``internalMesh`` leaves' points array and field arrays (the reader's arrays,
  shared by every shallow copy of a time-cache entry), so two graphics at the
  same time and region set share one merge.  Arrays a graphic derives itself
  (the coordinate vector ``addCoordinateVector`` adds per call) are named in
  ``derived`` and left out of the identity: they are a function of the points;
* entries carry ``GLOBAL_TIME_CACHE.generation`` and are dropped when it moves
  (``TimeCache.invalidate``: mesh reload, case switch), the same rule as the
  time cache itself; a re-read time has new arrays, hence a new identity;
* each consumer gets its own shallow copy (own attribute containers, shared
  arrays), so adding an array to one graphic's mesh does not reach another.
  No consumer edits array VALUES in place (stream tracer, section cut, bounds,
  vector scale are readers).

``addCoordinateVector`` (GH R3T) is the same rule for the coordinate vector a
graphic adds to its block: computed once per block (the identity of every
leaf's points and arrays), each caller gets a new composite with its own leaf
datasets over the shared arrays.  Before, every graphic computed its own
(24 bytes per point plus 24 per cell: about 1 GB per graphic at 20 M cells).
"""
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict

from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkUnstructuredGrid
from vtkmodules.vtkFiltersCore import vtkAppendFilter

from foamflow_core.openfoam.polymesh import (
    _addArrayIfNotExists, _collectArrayFields, _mergeFieldTypes)
from foamflow_core.openfoam.polymesh import addCoordinateVector as computeCoordinateVector
from foamflow_core.vtk_threads import vtk_run_in_thread

logger = logging.getLogger(__name__)

MAX_ENTRIES = 4

_entries: OrderedDict = OrderedDict()   # key -> {'mesh', 'leaves', 'generation'}
_inflight: dict = {}                    # key -> asyncio.Future
_coordinateEntries: OrderedDict = OrderedDict()   # key -> {'block', 'generation'}
stats = {'builds': 0, 'hits': 0, 'coordinateBuilds': 0, 'coordinateHits': 0}


def _generation() -> int:
    try:
        from foamflow.base.render.time_cache import GLOBAL_TIME_CACHE
        return GLOBAL_TIME_CACHE.generation
    except Exception:   # noqa: BLE001 - no time cache: one generation
        logger.debug('time cache generation unavailable', exc_info=True)
        return 0


def clear() -> None:
    """Drop every cached merge and coordinate block (tests; a case close)."""
    _entries.clear()
    _coordinateEntries.clear()


def internalLeaves(mBlock) -> list:
    """The ``internalMesh`` datasets of ``mBlock``, in collectInternalMesh's order."""
    leaves = []
    iterator = mBlock.NewIterator()
    while not iterator.IsDoneWithTraversal():
        if (iterator.HasCurrentMetaData()
                and iterator.GetCurrentMetaData().Get(vtkCompositeDataSet.NAME()) == 'internalMesh'):
            dataSet = iterator.GetCurrentDataObject()
            if dataSet is not None:
                leaves.append(dataSet)
        iterator.GoToNextItem()
    return leaves


def _address(obj):
    return None if obj is None else obj.__this__


def _arraysKey(dsa, derived) -> tuple:
    out = []
    for i in range(dsa.GetNumberOfArrays()):
        array = dsa.GetAbstractArray(i)
        if array is None or array.GetName() in derived:
            continue
        out.append((array.GetName(), _address(array)))
    return tuple(out)


def leavesKey(leaves, derived=()) -> tuple:
    derived = frozenset(derived)
    key = []
    for ds in leaves:
        points = ds.GetPoints() if hasattr(ds, 'GetPoints') else None
        key.append((ds.GetClassName(), ds.GetNumberOfPoints(), ds.GetNumberOfCells(),
                    _address(points.GetData() if points is not None else None),
                    _arraysKey(ds.GetPointData(), derived),
                    _arraysKey(ds.GetCellData(), derived)))
    return tuple(key)


def mergeLeaves(leaves) -> vtkUnstructuredGrid:
    """Pad and append ``leaves`` exactly as collectInternalMesh does (worker)."""
    cellFields = _mergeFieldTypes([_collectArrayFields(ds.GetCellData()) for ds in leaves])
    pointFields = _mergeFieldTypes([_collectArrayFields(ds.GetPointData()) for ds in leaves])
    appendFilter = vtkAppendFilter()
    for dataSet in leaves:
        copy = dataSet.NewInstance()
        copy.ShallowCopy(dataSet)
        cellData = copy.GetCellData()
        for name, (numComponents, dataType) in cellFields.items():
            _addArrayIfNotExists(cellData, name, numComponents, copy.GetNumberOfCells(), dataType)
        pointData = copy.GetPointData()
        for name, (numComponents, dataType) in pointFields.items():
            _addArrayIfNotExists(pointData, name, numComponents, copy.GetNumberOfPoints(), dataType)
        appendFilter.AddInputData(copy)
    appendFilter.Update()
    merged = appendFilter.GetOutput()
    merged.GetCellData().SetActiveVectors('U')
    merged.GetPointData().SetActiveVectors('U')
    return merged


def _consumerCopy(shared) -> vtkUnstructuredGrid:
    out = shared.NewInstance()
    out.ShallowCopy(shared)
    out.GetCellData().SetActiveVectors('U')
    out.GetPointData().SetActiveVectors('U')
    return out


def _lookup(key, generation):
    entry = _entries.get(key)
    if entry is None:
        return None
    if entry['generation'] != generation:
        _entries.pop(key, None)
        return None
    _entries.move_to_end(key)
    return entry['mesh']


def _store(key, mesh, leaves, generation) -> None:
    if generation != _generation():
        return          # invalidated while building: never publish (as TimeCache.put)
    for stale in [k for k, e in _entries.items() if e['generation'] != generation]:
        _entries.pop(stale, None)
    _entries[key] = {'mesh': mesh, 'leaves': list(leaves), 'generation': generation}
    _entries.move_to_end(key)
    while len(_entries) > MAX_ENTRIES:
        _entries.popitem(last=False)


async def collectInternalMesh(mBlock, derived=()) -> vtkUnstructuredGrid:
    """Shared, off-thread ``collectInternalMesh``; see the module notes."""
    leaves = internalLeaves(mBlock)
    generation = _generation()
    key = leavesKey(leaves, derived)
    shared = _lookup(key, generation)
    if shared is not None:
        stats['hits'] += 1
        return _consumerCopy(shared)
    pending = _inflight.get(key)
    if pending is not None and pending[0] == generation:
        await asyncio.wait({pending[1]})     # never cancels the builder
        if not pending[1].cancelled() and pending[1].exception() is None:
            stats['hits'] += 1
            return _consumerCopy(pending[1].result())
        # the build this graphic waited for failed or was cancelled: build here
    future = asyncio.get_running_loop().create_future()
    _inflight[key] = (generation, future)
    try:
        shared = await vtk_run_in_thread(mergeLeaves, leaves)
    except BaseException as exc:
        if not future.done():
            if isinstance(exc, asyncio.CancelledError):
                future.cancel()
            else:
                future.set_exception(exc)
                future.exception()   # consumed: the raise below reports it
        raise
    finally:
        if _inflight.get(key, (None, None))[1] is future:
            _inflight.pop(key, None)
    stats['builds'] += 1
    _store(key, shared, leaves, generation)
    if not future.done():
        future.set_result(shared)
    return _consumerCopy(shared)


def allLeaves(mBlock) -> list:
    """Every non-empty leaf dataset of ``mBlock``, in traversal order."""
    leaves = []
    iterator = mBlock.NewIterator()
    iterator.SkipEmptyNodesOn()
    while not iterator.IsDoneWithTraversal():
        leaves.append(iterator.GetCurrentDataObject())
        iterator.GoToNextItem()
    return leaves


def _structuralCopy(block):
    """A new composite whose leaves are new datasets over the same arrays."""
    out = block.NewInstance()
    out.ShallowCopy(block)
    return out


async def addCoordinateVector(mBlock, name: str):
    """``foamflow_core.openfoam.polymesh.addCoordinateVector``, computed once
    per block and shared (see the module notes).  Not shared when the caller
    is not a composite (nothing to key on)."""
    if not hasattr(mBlock, 'NewIterator'):
        return await computeCoordinateVector(mBlock, name)
    key = (name, leavesKey(allLeaves(mBlock), (name,)))
    generation = _generation()
    entry = _coordinateEntries.get(key)
    if entry is not None and entry['generation'] == generation:
        _coordinateEntries.move_to_end(key)
        stats['coordinateHits'] += 1
        return _structuralCopy(entry['block'])
    block = await computeCoordinateVector(mBlock, name)
    stats['coordinateBuilds'] += 1
    if generation == _generation():      # invalidated while computing: never publish
        for stale in [k for k, e in _coordinateEntries.items() if e['generation'] != generation]:
            _coordinateEntries.pop(stale, None)
        _coordinateEntries[key] = {'block': block, 'generation': generation}
        _coordinateEntries.move_to_end(key)
        while len(_coordinateEntries) > MAX_ENTRIES:
            _coordinateEntries.popitem(last=False)
    return _structuralCopy(block)
