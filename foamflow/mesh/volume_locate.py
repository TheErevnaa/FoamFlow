# -*- coding: utf-8 -*-
"""Point location on the Setup mesh through volume_ops (R11.14 A2.4 P4, FF-1115w).

The point dialogs (report point, point monitor) ask which region holds a point.
That test ran ``isPointInDataSet`` on the GUI thread (a whole-mesh locator).  Here
it is the ``locate.point`` request on the region's ``VolumeRef``
(``MeshDatasetProvider().volumeRef``): local mode answers on the VTK worker,
server mode where the mesh is held.

A region the provider holds no dataset for (scripts and tests that set the mesh
actors only) is tested on the actor's dataset, off the GUI thread as before.

No Qt here.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

#: What a point dialog tells the user while the data server still reads the cells.
STILL_LOADING_TEXT = 'The mesh cells are still loading. Try again in a moment.'


class CellsStillLoading(RuntimeError):
    """No volume is held for the region yet and the data server is still reading
    its cells: nothing reads them in the window, the caller says "try again"."""


def _stillReading(actor) -> bool:
    try:
        from foamflow.openfoam.polymesh.polymesh_loader import cellsStillReading
    except ImportError:     # pragma: no cover - before lane a23x merges
        return False
    try:
        return bool(cellsStillReading(actor))
    except Exception:   # noqa: BLE001 - not an actor info: not loading
        return False


async def _regionRef(region: str):
    from foamflow.services.mesh_dataset_provider import MeshDatasetProvider
    try:
        return await MeshDatasetProvider().volumeRef(region)
    except Exception:       # noqa: BLE001 - no provider mesh: the actor path below
        logger.debug('volume_locate: no Setup ref for %r', region, exc_info=True)
        return None


async def pointInRegion(point, region: str) -> bool:
    """Is ``point`` inside ``region``'s internal mesh."""
    from foamflow import volume_ops
    point = [float(v) for v in point]
    ref = await _regionRef(region)
    if ref is not None:
        try:
            result = await volume_ops.request('locate.point', {'point': point}, ref)
            return bool(result.value.get('inside'))
        except LookupError:     # the mesh was replaced meanwhile: ask the actor below
            logger.debug('volume_locate: Setup ref of %r released', region)
    from foamflow.app import app
    from foamflow.mesh import cell_locator_cache
    actor = app.internalMeshActor(region)
    if actor is None:
        return False
    if _stillReading(actor):    # R11.14 win: server mode, cells not here yet; never read them here
        raise CellsStillLoading(region)
    loader = getattr(actor, 'dataSetAsync', None)
    dataSet = await loader() if loader is not None else getattr(actor, 'dataSet', None)
    if dataSet is None:
        return False
    return await cell_locator_cache.pointInDataSetAsync(point, dataSet)


_stillLoading = False


def takeStillLoading() -> bool:
    """Was the last ``regionForPoint`` answer None because the data server was still
    reading the cells?  Read once: the dialogs' "no region" message asks it."""
    global _stillLoading
    found, _stillLoading = _stillLoading, False
    return found


async def regionForPoint(point, regions: Iterable[str]) -> Optional[str]:
    """The first of ``regions`` whose internal mesh holds ``point``, or None (also
    while the data server still reads the cells: ``takeStillLoading`` says so)."""
    global _stillLoading
    _stillLoading = False
    loading = False
    for region in regions:
        try:
            if await pointInRegion(point, region):
                return region
        except CellsStillLoading:
            loading = True
    _stillLoading = loading
    return None


def regionForPointNow(point, regions: Iterable[str]) -> Optional[str]:
    """``regionForPoint`` for a caller with no event loop running (scripts, tests).
    The GUI awaits ``regionForPoint``."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(regionForPoint(point, list(regions)))
    raise RuntimeError('regionForPointNow called with an event loop running: await regionForPoint')
