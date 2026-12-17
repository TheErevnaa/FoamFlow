"""R11.14 A2 step f (``volume_ops.client.ENFORCE``): Setup volume blocks the data server holds.

With the data server running and ENFORCE on, a time read crosses to the window as its boundary
only; the cells stay in the server's held read.  The Setup view then takes its internal meshes
and cell zones from that read instead of from a copy of its own:

- ``HeldVolumeInfo`` stands where a ``DeferredVolumeInfo`` stood.  Its ``dataSet`` is the
  ``VolumeRef`` of the region (cell and point counts and bounds from the metadata; a point test
  is the ``locate.point`` request, ``cell_locator_cache``), and a cell zone's surface is the
  ``zone.surface`` request on that ref.  No cells are read into the window.
- An internal-mesh info is one holder of the read (``holdTime``); it lets go of it when the
  mesh model drops it (``release``) or, at the latest, when it is collected.
"""
from __future__ import annotations

import logging
import weakref

from foamflow.mesh.mesh_model import DeferredVolumeInfo, actorFromSurface

logger = logging.getLogger(__name__)


def releaseWithOwner(owner, ref) -> weakref.finalize:
    """Release one holder of ``ref`` when ``owner`` is collected (unless released before)."""
    from foamflow import volume_ops
    return weakref.finalize(owner, _releaseQuietly, volume_ops, ref)


def _releaseQuietly(volume_ops, ref) -> None:
    try:
        volume_ops.release(ref)
    except Exception:       # noqa: BLE001 - interpreter exit or the server already gone
        logger.debug('held volume %r not released', ref, exc_info=True)


class HeldVolumeInfo(DeferredVolumeInfo):
    """A Setup volume block held in the data server (see the module notes).

    ``zone`` None: the internal mesh of the ref's region (owns one holder of ``ref``).
    ``zone`` a name: the cell zone ``zone`` of that region (holds nothing of its own)."""

    def __init__(self, ref, zone: str | None = None):
        super().__init__(None)
        self._ref = ref
        self._zone = zone
        self._finalizer = releaseWithOwner(self, ref) if zone is None else None
        self._readDone.set()

    @property
    def ref(self):
        return self._ref

    def isRead(self) -> bool:
        return True

    def isReading(self) -> bool:
        return False

    @property
    def dataSet(self):
        """The region's ``VolumeRef`` (internal mesh); None for a cell zone (its cells are not here)."""
        return self._ref if self._zone is None else None

    async def dataSetAsync(self):
        return self.dataSet

    @property
    def face(self):
        return self._face

    async def faceAsync(self):
        """The surface actor: a cell zone's shell from ``zone.surface``; the internal mesh has
        none here (its outer surface is the patches the Setup view shows)."""
        if self._face is not None or self._zone is None:
            return self._face
        from foamflow import volume_ops
        try:
            result = await volume_ops.request('zone.surface', {'name': str(self._zone), 'region': None},
                                              self._ref)
        except Exception:       # noqa: BLE001 - released meanwhile or no server: no surface
            logger.warning('cell zone %s: surface not built in the data server', self._zone, exc_info=True)
            return None
        if not result.info.get('found', True) or result.value is None:
            return None
        if self._face is None:
            self._face = actorFromSurface(result.value)
        return self._face

    def containsPoint(self, point) -> bool:
        from foamflow.mesh import cell_locator_cache
        return cell_locator_cache.pointInDataSet(point, self.dataSet)

    async def containsPointAsync(self, point) -> bool:
        from foamflow.mesh import cell_locator_cache
        return await cell_locator_cache.pointInDataSetAsync(point, self.dataSet)

    def abandon(self):
        pass

    def release(self):
        """The mesh model dropped this block: its built actor goes, and so does its holder."""
        self._face = None
        self._feature = None
        finalizer, self._finalizer = self._finalizer, None
        if finalizer is not None:
            finalizer()
