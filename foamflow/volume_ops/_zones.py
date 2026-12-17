# -*- coding: utf-8 -*-
"""Zone blocks of a reader output (R11.14 A2.4 P4; moved from base/render/zone_source.py).

Pure tree walks: no filter, no Qt.  ``zone_source`` (the window's display item)
and ``locate_ops.zone.surface`` (where the volume is held) share them.
"""
from __future__ import annotations

from typing import List, Optional, Tuple

from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet

ZONE_GROUPS = ('zones', 'cellzones', 'facezones', 'pointzones')


def blockName(mb: vtkMultiBlockDataSet, i: int) -> str:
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
            name = blockName(mb, i)
            group = inZoneGroup
            if name.lower() in ZONE_GROUPS:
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
    names = [blockName(root, i) for i in range(root.GetNumberOfBlocks())]
    if region:
        for i, name in enumerate(names):
            if name == region and isinstance(root.GetBlock(i), vtkMultiBlockDataSet):
                return root.GetBlock(i)
        return None
    groups = [i for i, name in enumerate(names) if name.lower() in ZONE_GROUPS]
    if not groups:
        return root
    scoped = vtkMultiBlockDataSet()
    for j, i in enumerate(groups):
        scoped.SetBlock(j, root.GetBlock(i))
        scoped.GetMetaData(j).Set(vtkCompositeDataSet.NAME(), names[i])
    return scoped


def _matches(root, zoneName: str) -> list:
    """[(group block, leaf)] of every leaf named ``zoneName`` under a zones group, in tree order."""
    result = []

    def walk(mb, inZoneGroup):
        if not isinstance(mb, vtkMultiBlockDataSet):
            return
        for i in range(mb.GetNumberOfBlocks()):
            child = mb.GetBlock(i)
            name = blockName(mb, i)
            group = inZoneGroup or (name.lower() in ZONE_GROUPS)
            if isinstance(child, vtkMultiBlockDataSet):
                walk(child, group)
            elif child is not None and inZoneGroup and name == zoneName:
                result.append((mb, child))

    walk(root, False)
    return result


def findZoneBlock(root, zoneName: str, region: Optional[str] = None):
    """The first leaf dataset for zoneName under a zones group, within
    ``region``'s part of the tree when a region is given (B-17)."""
    root = regionZonesRoot(root, region)
    if root is None:
        return None
    found = _matches(root, zoneName)
    return found[0][1] if found else None


def zoneLeaves(root, zoneName: str, region: Optional[str] = None) -> list:
    """Every piece of zone ``zoneName``: the leaves of that name in the same kind
    of zone group as the first match (a cell zone and a face zone may share a
    name; the first kind found wins, as ``findZoneBlock``).  A reader that keeps
    processor pieces apart gives one leaf per piece."""
    root = regionZonesRoot(root, region)
    if root is None:
        return []
    found = _matches(root, zoneName)
    if not found:
        return []

    def kind(leaf):
        return 'poly' if leaf.IsA('vtkPolyData') else 'volume'
    first = kind(found[0][1])
    return [leaf for _group, leaf in found if kind(leaf) == first]
