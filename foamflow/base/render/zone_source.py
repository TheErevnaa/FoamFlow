# -*- coding: utf-8 -*-
"""ZoneSource display item (G1-T1): renders a named cellZone shell or
faceZone surface from the reader's multiblock output (ReadZonesOn is set).

No Qt imports.
"""
from __future__ import annotations

import logging
from typing import List, Optional, Tuple

from vtkmodules.vtkCommonDataModel import vtkDataObject, vtkMultiBlockDataSet
from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter

from foamflow.base.render.pipeline_item import DisplayItemBase

logger = logging.getLogger(__name__)


def _blockName(mb: vtkMultiBlockDataSet, i: int) -> str:
    if mb.HasMetaData(i):
        meta = mb.GetMetaData(i)
        name = meta.Get(vtkDataObject.DATA_NAME()) if meta.Has(vtkDataObject.DATA_NAME()) else None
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


def findZoneBlock(root, zoneName: str):
    """Locate the leaf dataset for zoneName under a zones group."""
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

    def __init__(self, polyMesh, zoneName: str, name: str = ''):
        super().__init__(name or f'zone:{zoneName}')
        self._polyMesh = polyMesh           # reader multiblock output
        self._zoneName = zoneName
        self._geometry: Optional[vtkGeometryFilter] = None

    @property
    def zoneName(self) -> str:
        return self._zoneName

    def setPolyMesh(self, polyMesh):
        """Rebind after a time change (Graphic.updatePolyMesh)."""
        self._polyMesh = polyMesh
        if self._geometry is not None:
            block = findZoneBlock(self._polyMesh, self._zoneName)
            if block is not None:
                self._geometry.SetInputDataObject(block)
                self._geometry.Modified()

    def _buildSource(self):
        block = findZoneBlock(self._polyMesh, self._zoneName)
        if block is None:
            raise ValueError(f'zone "{self._zoneName}" not found in reader output — '
                             'ensure the mesh defines it and zones are read')
        self._geometry = vtkGeometryFilter()
        self._geometry.SetInputDataObject(block)
        return self._geometry.GetOutputPort()
