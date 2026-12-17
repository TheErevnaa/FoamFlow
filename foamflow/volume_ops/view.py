#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""``VolumeView``: what a volume operation sees of the volume (A2.4 P1).

A compute function gets a ``VolumeView`` and plain ``params``.  The view gives
the volume the process holds:

- ``internal(region)``: the merged internal mesh (one ``vtkUnstructuredGrid``);
- ``pieces(region)``: the ``internalMesh`` leaves as read (one per region; for
  processor folders the reader's pieces);
- ``patch(name, region)``: one boundary patch (``vtkPolyData``);
- ``patches(region)``: every boundary patch, ``name -> vtkPolyData``;
- ``zone(name, region)``: one cell zone;
- ``pointField(name, region)``: point values of one field (the point-field
  rule, ``rules.pointFieldArray``);
- ``layout``: ``'reconstructed'`` (one folder) or ``'decomposed'``;
- ``hasPolyhedra``, ``cellTypes``: the cell-type census of the held grid;
- ``range(field, component, points)``: the field range (``rules.fieldRange``),
  cached per view.

In local mode (until A2.3's server runs the functions) the view wraps the
block read in this process.  In server mode the server builds the same view
over the block it holds.  Functions never see a ``VolumeRef`` method other than
its metadata, and never Qt or CoreDB.
"""
from __future__ import annotations

import threading
from typing import Optional

from vtkmodules.vtkCommonDataModel import vtkCompositeDataSet, vtkMultiBlockDataSet

from foamflow.volume_ops import rules
from foamflow.volume_ops.ref import VolumeRef


def _named(block) -> dict:
    out = {}
    if block is None or not hasattr(block, 'GetNumberOfBlocks'):
        return out
    for i in range(block.GetNumberOfBlocks()):
        meta = block.GetMetaData(i) if block.HasMetaData(i) else None
        name = meta.Get(vtkCompositeDataSet.NAME()) if meta is not None else None
        if name is not None:
            out[name] = block.GetBlock(i)
    return out


def regionBlock(block, region: Optional[str]):
    """The block of ``region`` inside a reader block (the block itself for the
    single-region case or when ``block`` already is the region's view)."""
    if not region:
        return block
    children = _named(block)
    if 'internalMesh' in children or 'boundary' in children:
        return block
    sub = children.get(region)
    return sub if isinstance(sub, vtkMultiBlockDataSet) else block


def internalLeaves(block) -> list:
    """Every ``internalMesh`` dataset under ``block`` in traversal order."""
    leaves = []
    if block is None:
        return leaves
    if not hasattr(block, 'NewIterator'):
        return [block]
    iterator = block.NewIterator()
    while not iterator.IsDoneWithTraversal():
        if (iterator.HasCurrentMetaData()
                and iterator.GetCurrentMetaData().Get(vtkCompositeDataSet.NAME()) == 'internalMesh'):
            dataSet = iterator.GetCurrentDataObject()
            if dataSet is not None:
                leaves.append(dataSet)
        iterator.GoToNextItem()
    return leaves


def boundaryPatches(block) -> dict:
    """``name -> vtkPolyData`` of every patch under the ``boundary`` blocks of ``block``."""
    out = {}

    def walk(node):
        children = _named(node)
        boundary = children.get('boundary')
        if isinstance(boundary, vtkMultiBlockDataSet):
            for name, ds in _named(boundary).items():
                if ds is not None and ds.IsA('vtkPolyData'):
                    out[name] = ds
        for name, child in children.items():
            if name not in ('boundary', 'internalMesh', 'zones') and isinstance(child, vtkMultiBlockDataSet):
                walk(child)
    walk(block)
    return out


def cellZones(block) -> dict:
    out = {}

    def walk(node):
        children = _named(node)
        zones = children.get('zones')
        if isinstance(zones, vtkMultiBlockDataSet):
            cz = _named(zones).get('cellZones')
            for name, ds in _named(cz).items():
                if ds is not None:
                    out[name] = ds
        for name, child in children.items():
            if name not in ('boundary', 'internalMesh', 'zones') and isinstance(child, vtkMultiBlockDataSet):
                walk(child)
    walk(block)
    return out


def boundaryOnly(mBlock) -> vtkMultiBlockDataSet:
    """A copy of ``mBlock`` with every volume leaf (internal mesh, cell zones)
    left out: only polydata blocks (patches, face zones) and their structure.
    What the window keeps of a read once the volume is held elsewhere."""
    out = vtkMultiBlockDataSet()
    kept = 0
    for i in range(mBlock.GetNumberOfBlocks()):
        child = mBlock.GetBlock(i)
        if isinstance(child, vtkMultiBlockDataSet):
            child = boundaryOnly(child)
        elif child is not None and not child.IsA('vtkPolyData'):
            continue
        out.SetBlock(kept, child)
        if mBlock.HasMetaData(i):
            out.GetMetaData(kept).Set(vtkCompositeDataSet.NAME(),
                                      mBlock.GetMetaData(i).Get(vtkCompositeDataSet.NAME()))
        kept += 1
    return out


class VolumeView:
    """The interface (see the module notes).  ``LocalVolumeView`` implements it."""

    ref: VolumeRef

    @property
    def layout(self) -> str:
        return self.ref.layout

    def internal(self, region=None):
        raise NotImplementedError

    def pieces(self, region=None) -> list:
        raise NotImplementedError

    def patch(self, name: str, region=None):
        return self.patches(region).get(name)

    def patches(self, region=None) -> dict:
        raise NotImplementedError

    def zone(self, name: str, region=None):
        raise NotImplementedError

    def pointField(self, name: str, region=None):
        raise NotImplementedError

    @property
    def cellTypes(self) -> dict:
        raise NotImplementedError

    @property
    def hasPolyhedra(self) -> bool:
        return rules.polyhedraIn(self.cellTypes) > 0

    def range(self, name: str, component=None, points: bool = False):
        raise NotImplementedError


class LocalVolumeView(VolumeView):
    """The view over a block held in this process (local mode, and the server's own view)."""

    def __init__(self, ref: VolumeRef, block, merged=None):
        self.ref = ref
        self.block = block          # the reader block the volume came from (with boundary, zones)
        self._merged = {}           # region -> merged internal mesh
        if merged is not None:
            self._merged[self._key(None)] = merged
        self._pointFields = {}      # (region, name) -> vtkDataArray
        self._ranges = {}
        self._census = None
        self._lock = threading.RLock()

    def _key(self, region) -> str:
        """The ref's own region when ``region`` is not given."""
        return str(region) if region else (self.ref.region or '')

    # -- volume ----------------------------------------------------------------
    def pieces(self, region=None) -> list:
        if self.block is None:      # held as one grid (the Setup mesh of a region)
            grid = self._merged.get(self._key(region))
            return [grid] if grid is not None else []
        return internalLeaves(regionBlock(self.block, region))

    def internal(self, region=None):
        key = self._key(region)
        with self._lock:
            grid = self._merged.get(key)
            if grid is None:
                grid = rules.mergePieces(self.pieces(region))
                self._merged[key] = grid
            return grid

    def patches(self, region=None) -> dict:
        return boundaryPatches(regionBlock(self.block, region)) if self.block is not None else {}

    def zone(self, name: str, region=None):
        return cellZones(regionBlock(self.block, region)).get(name) if self.block is not None else None

    # -- fields ----------------------------------------------------------------
    def pointField(self, name: str, region=None):
        key = (self._key(region), name)
        with self._lock:
            if key not in self._pointFields:
                self._pointFields[key] = rules.pointFieldArray(self.internal(region), name, self.layout)
            return self._pointFields[key]

    @property
    def cellTypes(self) -> dict:
        with self._lock:
            if self._census is None:
                self._census = rules.cellTypeCensus(self.internal())
            return self._census

    def range(self, name: str, component=None, points: bool = False):
        key = (name, component, bool(points))
        with self._lock:
            if key not in self._ranges:
                grid = self.internal()
                if points:
                    array = self.pointField(name)
                else:
                    array = grid.GetCellData().GetArray(name)
                self._ranges[key] = rules.arrayRange(array, component)
                self.ref.meta.ranges[key] = self._ranges[key]
            return self._ranges[key]

    def release(self) -> None:
        with self._lock:
            self._merged.clear()
            self._pointFields.clear()
            self._ranges.clear()
            self._census = None
            self.block = None
