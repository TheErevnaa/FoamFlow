#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Map the cells of a cell-zone leaf to internal-mesh cell ids.

The reader returns a cell zone as its own unstructured grid (an extracted
copy, points renumbered), so its cells carry no internal-mesh id.  They are
matched by cell centre: an exact hash of the centre first, then, for a zone
cell with no exact match, the internal centres within a tolerance relative to
the nearest internal cell's size.

Nothing is guessed: a zone cell with no match is ``unmatched``; a zone cell
with more than one candidate, or an internal cell claimed by two zone cells,
is ``doubled``.  Callers treat either as an unusable map.

Pure module: numpy and VTK only.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

DEFAULT_REL_TOL = 1e-5


@dataclass
class ZoneMap:
    ids: np.ndarray                                   # internal id per zone cell (int64; -1 = no usable match)
    unmatched: list = field(default_factory=list)     # zone cell indices with no match
    doubled: list = field(default_factory=list)       # zone cell indices with an ambiguous match
    zoneCount: int = 0

    @property
    def ok(self) -> bool:
        return not self.unmatched and not self.doubled

    def problem(self, zoneName: str = '') -> str:
        """'' when the map is complete; otherwise a sentence for the user."""
        if self.ok:
            return ''
        name = f'cell zone "{zoneName}"' if zoneName else 'the cell zone'
        bits = []
        if self.unmatched:
            bits.append(f'{len(self.unmatched)} of {self.zoneCount} cells match no cell of the region mesh')
        if self.doubled:
            bits.append(f'{len(self.doubled)} of {self.zoneCount} cells match more than one cell '
                        'or share a cell with another zone cell')
        return f'{name}: ' + '; '.join(bits)


def cellCentres(dataSet) -> np.ndarray:
    """VTK cell centres of ``dataSet`` as an (n, 3) float64 array (one row per cell)."""
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkFiltersCore import vtkCellCenters
    n = dataSet.GetNumberOfCells()
    if n == 0:
        return np.zeros((0, 3))
    centers = vtkCellCenters()
    centers.SetInputData(dataSet)
    centers.VertexCellsOff()
    centers.CopyArraysOff()
    centers.Update()
    pts = centers.GetOutput().GetPoints()
    if pts is None or pts.GetNumberOfPoints() != n:
        raise ValueError('cell centres could not be computed for every cell (empty cells?)')
    return vtk_to_numpy(pts.GetData()).astype(np.float64)


def matchCentres(zoneCentres, internalCentres, cellSizes, relTol: float = DEFAULT_REL_TOL) -> ZoneMap:
    """Match each zone centre to one internal centre.

    ``cellSizes``: a length scale per internal cell (the cube root of its
    volume); the tolerance for a zone cell is ``relTol`` times the size of the
    internal cell nearest to it."""
    zone = np.asarray(zoneCentres, dtype=np.float64).reshape(-1, 3)
    internal = np.asarray(internalCentres, dtype=np.float64).reshape(-1, 3)
    sizes = np.asarray(cellSizes, dtype=np.float64).reshape(-1)
    nz = len(zone)
    ids = np.full(nz, -1, dtype=np.int64)
    unmatched: list = []
    doubled: list = []

    exact: dict = {}
    for i, row in enumerate(internal):
        exact.setdefault(row.tobytes(), []).append(i)

    leftover = []
    for j, row in enumerate(zone):
        hit = exact.get(row.tobytes())
        if hit is None:
            leftover.append(j)
        elif len(hit) == 1:
            ids[j] = hit[0]
        else:
            doubled.append(j)

    if leftover and len(internal):
        from scipy.spatial import cKDTree
        tree = cKDTree(internal)
        for j in leftover:
            dist, nearest = tree.query(zone[j])
            size = sizes[nearest] if nearest < len(sizes) and sizes[nearest] > 0 else 0.0
            tol = relTol * size
            if size <= 0.0 or dist > tol:
                unmatched.append(j)
                continue
            candidates = tree.query_ball_point(zone[j], r=tol)
            if len(candidates) == 1:
                ids[j] = int(candidates[0])
            else:
                doubled.append(j)
    else:
        unmatched.extend(leftover)

    matched = ids >= 0
    if matched.any():
        values, counts = np.unique(ids[matched], return_counts=True)
        shared = set(values[counts > 1].tolist())
        if shared:
            for j in np.flatnonzero(matched):
                if int(ids[j]) in shared:
                    doubled.append(int(j))
                    ids[j] = -1
    # ids keeps one entry per zone cell; -1 marks an unmatched or doubled one
    return ZoneMap(ids=ids, unmatched=sorted(unmatched), doubled=sorted(set(doubled)), zoneCount=nz)


def mapZoneCells(zone, internal, internalVolumes=None, *, relTol: float = DEFAULT_REL_TOL,
                 internalCentres=None) -> ZoneMap:
    """Map the cells of the VTK data set ``zone`` to ids of ``internal``."""
    if internalCentres is None:
        internalCentres = cellCentres(internal)
    if internalVolumes is None:
        from foamflow.base.selection.cell_selection_eval import cellVolumes
        internalVolumes = cellVolumes(internal)
    sizes = np.cbrt(np.abs(np.asarray(internalVolumes, dtype=np.float64)))
    return matchCentres(cellCentres(zone), internalCentres, sizes, relTol)
