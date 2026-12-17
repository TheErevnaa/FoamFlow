# -*- coding: utf-8 -*-
"""ZoneSource display item (G1-T1): renders a named cellZone shell or
faceZone surface from the reader's multiblock output (ReadZonesOn is set).

R11.14 A2.4 P4: the shell is made where the volume is held (``zone.surface``
request of ``foamflow.volume_ops``), by the outer-surface rule (FF-1115p): the
faces two processor pieces share are not part of a zone's shell.  The window
keeps only the shell polydata.  The tree walks moved to
``foamflow.volume_ops._zones`` and are re-exported here.

No Qt imports.
"""
from __future__ import annotations

import logging
from typing import Optional

from vtkmodules.vtkCommonDataModel import vtkPolyData

from foamflow.base.render.pipeline_item import DisplayItemBase
from foamflow.volume_ops._zones import (  # noqa: F401  (re-exported)
    blockName as _blockName, findZoneBlock, listZoneBlocks, regionZonesRoot, zoneLeaves)

logger = logging.getLogger(__name__)


def zoneShell(block, zoneName: str, region: Optional[str] = None):
    """``(shell polydata, found)`` of a zone in ``block`` (no volume held for it:
    scripts, tests), by the same rule as the ``zone.surface`` request."""
    from foamflow.volume_ops import locate_ops
    from foamflow.volume_ops.view import LocalVolumeView
    from foamflow.volume_ops.ref import VolumeRef
    view = LocalVolumeView(VolumeRef('window', ''), block)
    result = locate_ops.zoneSurface(view, {'name': zoneName, 'region': region})
    return result.value, bool(result.info.get('found'))


class ZoneSource(DisplayItemBase):
    """Shell surface of one cellZone / faceZone."""

    ITEM_TYPE = 'zone'

    def __init__(self, polyMesh, zoneName: str, name: str = '', region: Optional[str] = None):
        super().__init__(name or f'zone:{zoneName}')
        self._polyMesh = polyMesh           # reader multiblock output (tagged with its VolumeRef)
        self._zoneName = zoneName
        self._region = region               # B-17: None = search the whole tree
        self._shell: Optional[vtkPolyData] = None
        self._producer = None
        self.onShellChanged = None          # called after a late (server mode) shell arrives

    @property
    def zoneName(self) -> str:
        return self._zoneName

    def shell(self) -> Optional[vtkPolyData]:
        """The zone's shell as drawn (None before ``build``)."""
        return self._shell

    def setPolyMesh(self, polyMesh):
        """Rebind after a time change (Graphic.updatePolyMesh)."""
        self._polyMesh = polyMesh
        if self._shell is not None:
            self._fetch(raiseMissing=False)

    def _fill(self, shell, found: bool, raiseMissing: bool):
        if not found:
            if raiseMissing:
                raise ValueError(f'zone "{self._zoneName}" not found in reader output — '
                                 'ensure the mesh defines it and zones are read')
            logger.warning('zone "%s" not found in reader output', self._zoneName)
            shell = vtkPolyData()
        self._shell.ShallowCopy(shell)
        self._shell.Modified()
        if self._producer is not None:
            self._producer.Modified()

    def _fetch(self, raiseMissing: bool = True):
        from foamflow import volume_ops
        ref = volume_ops.refOf(self._polyMesh)
        if ref is None or not volume_ops.isHeld(ref):
            shell, found = zoneShell(self._polyMesh, self._zoneName, self._region)
            self._fill(shell, found, raiseMissing)
            return
        from foamflow.view.results.volume_refs import blockingOr, localMode
        local = localMode(ref)

        def arrived(result):
            self._fill(result.value, bool(result.info.get('found')), raiseMissing and local)
            if not local and callable(self.onShellChanged):
                self.onShellChanged(self)
        blockingOr('zone.surface', {'name': self._zoneName, 'region': self._region}, ref, arrived,
                   name=f'zone shell {self._zoneName}')

    def _buildSource(self):
        from vtkmodules.vtkCommonExecutionModel import vtkTrivialProducer
        self._shell = vtkPolyData()
        self._producer = vtkTrivialProducer()
        self._producer.SetOutput(self._shell)
        self._fetch()
        return self._producer.GetOutputPort()
