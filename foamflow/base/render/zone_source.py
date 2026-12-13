# -*- coding: utf-8 -*-
"""ZoneSource display item (G1-T1): renders a named cellZone shell or
faceZone surface from the reader's multiblock output (ReadZonesOn is set).

No Qt imports.
"""
from __future__ import annotations

import logging
from typing import List, Optional, Tuple

from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet
from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter

from foamflow.base.render.pipeline_item import DisplayItemBase

logger = logging.getLogger(__name__)


def _blockName(mb: vtkMultiBlockDataSet, i: int) -> str:
    if mb.HasMetaData(i):
        meta = mb.GetMetaData(i)
        name = meta.Get(vtkCompositeDataSet.NAME()) if meta.Has(vtkCompositeDataSet.NAME()) else None
        return name or ''
    return ''


def listZoneBlocks(root) -> List[Tuple[str, str]]:
    """All (groupName, zoneName) leaves under any 'zones'/'cellZones'/
    'faceZones' group of the multiblock tree."""
    found: List[Tuple[str, str]] = []

    def walk(mb, inZoneGroup: Optional[str]):
        if not isinstance(mb, vtkMultiBlockDataSet):
            return
        for i in range(mb.GetNumberOfBlocks()):
            child = mb.GetBlock(i)
            name = _blockName(mb, i)
            group = inZoneGroup
            if name.lower() in ('zones', 'cellzones', 'facezones', 'pointzones'):
                group = name
            if isinstance(child, vtkMultiBlockDataSet):
                walk(child, group)
            elif child is not None and inZoneGroup is not None:
                found.append((inZoneGroup, name))

    walk(root, None)
    return found


def regionZonesRoot(root, region: Optional[str]):
    """The part of the reader tree a zone of ``region`` may come from (B-17).

    A multi-region reader output has one top-level block per region, each with
    its own ``zones`` group, and two regions may define a zone of the same name.
    ``region`` None keeps the whole tree (the historical search). A named region
    gives that region's block, or None when the output has no such block. The
    default region ``''`` gives the top-level zone groups only, so a region's
    zone is never taken for it; when the top level has none, the whole tree."""
    if region is None or not isinstance(root, vtkMultiBlockDataSet):
        return root
    names = [_blockName(root, i) for i in range(root.GetNumberOfBlocks())]
    if region:
        for i, name in enumerate(names):
            if name == region and isinstance(root.GetBlock(i), vtkMultiBlockDataSet):
                return root.GetBlock(i)
        return None
    groups = [i for i, name in enumerate(names)
              if name.lower() in ('zones', 'cellzones', 'facezones', 'pointzones')]
    if not groups:
        return root
    scoped = vtkMultiBlockDataSet()
    for j, i in enumerate(groups):
        scoped.SetBlock(j, root.GetBlock(i))
        scoped.GetMetaData(j).Set(vtkCompositeDataSet.NAME(), names[i])
    return scoped


def findZoneBlock(root, zoneName: str, region: Optional[str] = None):
    """Locate the leaf dataset for zoneName under a zones group, within
    ``region``'s part of the tree when a region is given (B-17)."""
    root = regionZonesRoot(root, region)
    if root is None:
        return None
    result = []

    def walk(mb, inZoneGroup):
        if not isinstance(mb, vtkMultiBlockDataSet):
            return
        for i in range(mb.GetNumberOfBlocks()):
            child = mb.GetBlock(i)
            name = _blockName(mb, i)
            group = inZoneGroup or (name.lower() in
                                    ('zones', 'cellzones', 'facezones', 'pointzones'))
            if isinstance(child, vtkMultiBlockDataSet):
                walk(child, group)
            elif child is not None and inZoneGroup and name == zoneName:
                result.append(child)

    walk(root, False)
    return result[0] if result else None


class ZoneSource(DisplayItemBase):
    """Shell surface of one cellZone / faceZone."""

    ITEM_TYPE = 'zone'

    def __init__(self, polyMesh, zoneName: str, name: str = '', region: Optional[str] = None):
        super().__init__(name or f'zone:{zoneName}')
        self._polyMesh = polyMesh           # reader multiblock output
        self._zoneName = zoneName
        self._region = region               # B-17: None = search the whole tree
        self._geometry: Optional[vtkGeometryFilter] = None

    @property
    def zoneName(self) -> str:
        return self._zoneName

    def setPolyMesh(self, polyMesh):
        """Rebind after a time change (Graphic.updatePolyMesh)."""
        self._polyMesh = polyMesh
        if self._geometry is not None:
            block = findZoneBlock(self._polyMesh, self._zoneName, self._region)
            if block is not None:
                self._geometry.SetInputDataObject(block)
                self._geometry.Modified()

    def _buildSource(self):
        block = findZoneBlock(self._polyMesh, self._zoneName, self._region)
        if block is None:
            raise ValueError(f'zone "{self._zoneName}" not found in reader output — '
                             'ensure the mesh defines it and zones are read')
        self._geometry = vtkGeometryFilter()
        self._geometry.SetInputDataObject(block)
        return self._geometry.GetOutputPort()
