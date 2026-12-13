#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Cell locators built once per mesh dataset (FRZ-01, S10a).

Point location used to build a whole-mesh vtkStaticCellLocator on every call,
on the GUI thread.  Here one locator per dataset is built on first use and kept
until the next mesh is published (MeshDatasetProvider.replace/clear calls
``clear``).  The async accessors build it in the VTK worker thread.

No rendering imports: services/results_api/_geometry.py uses this module too.
"""
from __future__ import annotations

import logging
import threading

from vtkmodules.vtkCommonDataModel import vtkPointLocator, vtkStaticCellLocator

logger = logging.getLogger(__name__)

_lock = threading.Lock()
# id(dataset) -> (dataset, signature, locator); the dataset is held so its id stays unique.
_cellLocators: dict = {}
# id(dataset) -> (dataset, signature, (cellCentres, pointLocator))
_centreLocators: dict = {}


def _signature(dataSet):
    """What the locator depends on: the cells and the points object (by its VTK
    address: Python wrappers of a returned object are not stable)."""
    points = dataSet.GetPoints() if hasattr(dataSet, 'GetPoints') else None
    address = points.GetAddressAsString('vtkPoints') if points is not None else None
    return dataSet.GetNumberOfCells(), address


def _cached(store, dataSet):
    with _lock:
        entry = store.get(id(dataSet))
    if entry is None or entry[0] is not dataSet or entry[1] != _signature(dataSet):
        return None
    return entry[2]


def _store(store, dataSet, value):
    with _lock:
        store[id(dataSet)] = (dataSet, _signature(dataSet), value)


def cachedLocator(dataSet):
    """The locator of ``dataSet`` if it is already built, else None (never builds)."""
    return _cached(_cellLocators, dataSet)


def buildLocator(dataSet):
    """The cell locator of ``dataSet``, built on the calling thread the first time."""
    locator = cachedLocator(dataSet)
    if locator is None:
        locator = vtkStaticCellLocator()
        locator.SetDataSet(dataSet)
        locator.BuildLocator()
        _store(_cellLocators, dataSet, locator)
    return locator


def outsideBounds(point, dataSet) -> bool:
    """True when ``point`` is clearly outside the bounding box of ``dataSet``.

    A small margin keeps points on the boundary for the exact locator test."""
    bounds = dataSet.GetBounds()
    if bounds[1] < bounds[0]:
        return True
    span = max(bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4], 0.0)
    margin = span * 1e-6
    for axis in range(3):
        value = float(point[axis])
        if value < bounds[2 * axis] - margin or value > bounds[2 * axis + 1] + margin:
            return True
    return False


def pointInDataSet(point, dataSet) -> bool:
    """Synchronous point-in-mesh test: bounding-box pre-check, then the cached locator
    (built here, once, if no async caller built it yet)."""
    if dataSet is None or dataSet.GetNumberOfCells() == 0:
        return False
    if outsideBounds(point, dataSet):
        return False
    return buildLocator(dataSet).FindCell(list(point)) > -1


async def _inWorker(func, *args):
    from foamflow_core import vtk_threads
    if vtk_threads.vtkThreadLock is None:      # no event loop set up (scripts, tests)
        return func(*args)
    return await vtk_threads.vtk_run_in_thread(func, *args)


async def locatorAsync(dataSet):
    """The cell locator of ``dataSet``; the first call builds it in the VTK worker."""
    locator = cachedLocator(dataSet)
    if locator is None:
        locator = await _inWorker(buildLocator, dataSet)
    return locator


async def pointInDataSetAsync(point, dataSet) -> bool:
    """Like ``pointInDataSet``; a locator that is not built yet is built off the GUI thread."""
    if dataSet is None or dataSet.GetNumberOfCells() == 0:
        return False
    if outsideBounds(point, dataSet):
        return False
    locator = await locatorAsync(dataSet)
    return locator.FindCell(list(point)) > -1


def cellCentreLocator(dataSet):
    """(cell centres polydata, point locator over them) of ``dataSet``, built once."""
    value = _cached(_centreLocators, dataSet)
    if value is None:
        from vtkmodules.vtkFiltersCore import vtkCellCenters
        centres = vtkCellCenters()
        centres.SetInputData(dataSet)
        centres.Update()
        out = centres.GetOutput()
        locator = vtkPointLocator()
        locator.SetDataSet(out)
        locator.BuildLocator()
        value = (out, locator)
        _store(_centreLocators, dataSet, value)
    return value


def clear() -> None:
    """Drop every cached locator (a new mesh was published or the project closed)."""
    with _lock:
        _cellLocators.clear()
        _centreLocators.clear()


def size() -> int:
    with _lock:
        return len(_cellLocators) + len(_centreLocators)
