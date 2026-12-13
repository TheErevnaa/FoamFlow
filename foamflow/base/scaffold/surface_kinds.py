#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Shared helpers for the Regions and Curves scaffold kinds (WP-40, N-24).

Both kinds are stored like every other scaffold (a ``<kind>`` element inside a
``/scaffolds/<container>`` element of the case file).  Case files saved before
these kinds existed have no such container, so ``ensureContainer`` adds the
empty one before the first element is stored.
"""
from __future__ import annotations

from foamflow.coredb import coredb
from foamflow.coredb.libdb import E


def ensureContainer(path: str, tag: str):
    """Make sure ``<path>/<tag>`` exists (empty) in the case file."""
    db = coredb.CoreDB()
    if not db.getElements(f'{path}/{tag}'):
        db.addElement(path, E(tag))


def parsePoints(text: str) -> list[tuple[float, float, float]]:
    """``'1 -1 0; 2.5 -0.3 0'`` -> [(1, -1, 0), (2.5, -0.3, 0)].

    Raises ValueError when a point is not three finite numbers.
    """
    import math
    points = []
    for chunk in str(text or '').replace('\n', ';').split(';'):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.replace(',', ' ').split()
        if len(parts) != 3:
            raise ValueError(f'"{chunk}" is not an "x y z" point')
        xyz = tuple(float(p) for p in parts)
        if not all(math.isfinite(v) for v in xyz):
            raise ValueError(f'"{chunk}" has a non-finite coordinate')
        points.append(xyz)
    return points


def findNamedDataSet(mBlock, name: str, exclude: tuple[str, ...] = ('internalMesh',)):
    """First leaf of ``mBlock`` whose block name is ``name`` (or ends in ``/name``)."""
    from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet

    iterator = mBlock.NewIterator()
    iterator.SkipEmptyNodesOn()
    iterator.InitTraversal()
    while not iterator.IsDoneWithTraversal():
        if iterator.HasCurrentMetaData():
            blockName = iterator.GetCurrentMetaData().Get(vtkCompositeDataSet.NAME())
            if blockName and blockName not in exclude and (
                    blockName == name or blockName.endswith('/' + name)):
                return iterator.GetCurrentDataObject()
        iterator.GoToNextItem()
    return None
