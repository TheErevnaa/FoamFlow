#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Rules every volume operation follows (R11.14 A2.4 P1, sub-plan section 4).

Pure functions: no Qt, no CoreDB, no event loop.  They run where the volume is
(the VTK worker in local mode, the data server in server mode).

- ``mergePieces``: the merged internal mesh, exactly as ``collectInternalMesh``
  builds it (NaN padding of fields a piece lacks, ``vtkAppendFilter``, points
  NOT merged).
- Point-field rule (sub-plan FF-1115q, reader side is A2.3's): ``pointFieldArray``
  gives the point values of ONE field.  When the reader made point data (today
  every read; after A2.3 only processor-folder reads) its array is used as is.
  When the reader made none (A2.3: one-folder reads), ``vtkCellDataToPointData``
  runs on that one field only.  Nothing else runs cell-to-point on a volume.
- Outer-surface rule (FF-1115p): ``outerSurface(datasets)`` is the surface of a
  volume made of several pieces (processor folders, or one grid appended from
  pieces without merging points) WITHOUT the faces the pieces share.  A face is
  keyed by the sorted coordinates of its points; a key met twice is a shared
  face and is dropped.  Cost grows with the surface, not the cells.  The outer
  surface of the whole mesh is the patch blocks, never this filter.
- Iso choice (fault 14, FF-1115n): ``contourFilterFor(cellTypes)`` picks
  ``vtkContour3DLinearGrid`` only when every cell is a linear 3D cell (no
  polyhedra), from the census of the grid the process holds.
- Range answer (fault 15, FF-1115o): ``isoAnswer`` / ``isoClipAnswer`` say,
  from the field range, when the filter would give nothing (or everything) and
  must not run.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional

import numpy as np

from vtkmodules.util import numpy_support
from vtkmodules.vtkCommonCore import VTK_DOUBLE, VTK_FLOAT, VTK_ID_TYPE
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData, vtkUnstructuredGrid

# VTK cell type ids (vtkCellType.h)
VTK_TETRA = 10
VTK_VOXEL = 11
VTK_HEXAHEDRON = 12
VTK_WEDGE = 13
VTK_PYRAMID = 14
VTK_PENTAGONAL_PRISM = 15
VTK_HEXAGONAL_PRISM = 16
VTK_POLYHEDRON = 42

#: The cells vtkContour3DLinearGrid contours; any other cell is skipped by it.
LINEAR_3D_CELLS = frozenset({VTK_TETRA, VTK_VOXEL, VTK_HEXAHEDRON, VTK_WEDGE, VTK_PYRAMID})

READER_POINT_DATA = 'reader'
INTERPOLATED_POINT_DATA = 'cellToPoint'


# --------------------------------------------------------------------------- merge
def mergePieces(leaves) -> vtkUnstructuredGrid:
    """The merged internal mesh of ``leaves`` (collectInternalMesh's output)."""
    from foamflow_core.openfoam.polymesh import mergeInternalLeaves
    return mergeInternalLeaves(list(leaves))


# --------------------------------------------------------------------------- census
def cellTypeCensus(grid) -> dict:
    """``VTK cell type -> count`` of ``grid`` (empty for None or no cells)."""
    if grid is None or grid.GetNumberOfCells() == 0:
        return {}
    array = _cellTypesArray(grid)
    if array is None:
        counts: dict = {}
        for i in range(grid.GetNumberOfCells()):
            t = grid.GetCellType(i)
            counts[t] = counts.get(t, 0) + 1
        return counts
    counts = np.bincount(numpy_support.vtk_to_numpy(array))    # O(cells), no sort
    return {int(t): int(counts[t]) for t in np.nonzero(counts)[0]}


def _cellTypesArray(grid):
    """The per-cell type array: ``GetCellTypes()`` (VTK >= 9.6), ``GetCellTypesArray()`` before."""
    try:
        array = grid.GetCellTypes()
        if array is not None and array.IsA('vtkDataArray'):
            return array
    except TypeError:       # older VTK: GetCellTypes(vtkCellTypes) needs an argument
        pass
    getter = getattr(grid, 'GetCellTypesArray', None)
    return getter() if getter is not None else None


def polyhedraIn(census: dict) -> int:
    return int(census.get(VTK_POLYHEDRON, 0))


def contourFilterFor(census: dict) -> str:
    """Fault 14: the contour filter for a grid with this census.

    ``vtkContour3DLinearGrid`` only when the grid has cells and every one is a
    linear 3D cell; otherwise (polyhedra, prisms, 2D cells, empty census)
    ``vtkContourFilter``.  The census is the held grid's, never the files'."""
    if census and set(census) <= LINEAR_3D_CELLS:
        return 'vtkContour3DLinearGrid'
    return 'vtkContourFilter'


# --------------------------------------------------------------------------- ranges
def arrayRange(array, component=None) -> tuple:
    """``(min, max)`` of a VTK array, NaN-aware; ``(nan, nan)`` when there is none.

    ``component``: None -> the only component, or the magnitude of a vector;
    ``'magnitude'`` -> the magnitude; an int -> that component."""
    nan = (math.nan, math.nan)
    if array is None or array.GetNumberOfTuples() == 0:
        return nan
    values = numpy_support.vtk_to_numpy(array)
    if values.ndim == 2 and values.shape[1] == 1:
        values = values[:, 0]
    if values.ndim == 2:
        if component is None or component == 'magnitude':
            values = np.sqrt(np.einsum('ij,ij->i', values.astype(np.float64), values.astype(np.float64)))
        else:
            values = values[:, int(component)]
    elif component not in (None, 0, 'magnitude'):
        return nan
    with np.errstate(all='ignore'):
        if values.size == 0 or np.all(np.isnan(values)):
            return nan
        return float(np.nanmin(values)), float(np.nanmax(values))


def fieldRange(grid, name: str, component=None, points: bool = False) -> tuple:
    if grid is None:
        return (math.nan, math.nan)
    data = grid.GetPointData() if points else grid.GetCellData()
    return arrayRange(data.GetArray(name), component)


def _finite(rng) -> bool:
    return rng is not None and all(isinstance(v, (int, float)) and math.isfinite(v) for v in rng)


@dataclass(frozen=True)
class Answer:
    """What a range rule says: ``action`` is 'run', 'empty' or 'all'."""
    action: str
    reason: Optional[str] = None

    @property
    def run(self) -> bool:
        return self.action == 'run'


def isoAnswer(values: Iterable[float], rng) -> Answer:
    """Fault 15: run the contour only when some iso value can cut the field.

    Empty at once (with the reason) when the field is constant or every value
    lies outside ``[min, max]``.  An unknown range (None, NaN) runs."""
    values = [float(v) for v in values]
    if not values:
        return Answer('empty', 'no iso value is set')
    if not _finite(rng):
        return Answer('run')
    lo, hi = float(rng[0]), float(rng[1])
    if lo == hi:
        return Answer('empty', f'the field is constant ({lo:g}); an iso-surface has no faces')
    if all(v < lo or v > hi for v in values):
        return Answer('empty', f'every iso value lies outside the field range [{lo:g}, {hi:g}]')
    return Answer('run')


def isoClipAnswer(lower: float, upper: float, rng) -> Answer:
    """Fault 15 for the iso-clip (cells with ``lower <= value <= upper``).

    'empty' when the range misses ``[lower, upper]``; 'all' when it lies inside
    it (the answer is the whole volume's outer surface, no threshold); else 'run'."""
    if not _finite(rng):
        return Answer('run')
    lo, hi = float(rng[0]), float(rng[1])
    lower, upper = float(lower), float(upper)
    if lower > upper:
        lower, upper = upper, lower
    if hi < lower or lo > upper:
        return Answer('empty', f'the field range [{lo:g}, {hi:g}] lies outside [{lower:g}, {upper:g}]')
    if lower <= lo and hi <= upper:
        return Answer('all', f'the field range [{lo:g}, {hi:g}] lies inside [{lower:g}, {upper:g}]')
    return Answer('run')


# --------------------------------------------------------------------------- point fields
def pointFieldSource(grid, name: str) -> str:
    """Where ``pointFieldArray`` takes ``name`` from: the reader's array or one interpolation."""
    if grid is not None and grid.GetPointData().GetArray(name) is not None:
        return READER_POINT_DATA
    return INTERPOLATED_POINT_DATA


def pointFieldArray(grid, name: str, layout: str = 'reconstructed'):
    """Point values of ONE field on ``grid`` (see the module notes).

    ``layout`` is kept for the A2.3 switch: processor-folder reads keep the
    reader's own interpolation (no seams); one-folder reads come without point
    data and get one ``vtkCellDataToPointData`` on this field only."""
    if grid is None:
        return None
    existing = grid.GetPointData().GetArray(name)
    if existing is not None:
        return existing
    if grid.GetCellData().GetArray(name) is None:
        return None
    from vtkmodules.vtkFiltersCore import vtkCellDataToPointData
    conv = vtkCellDataToPointData()
    conv.ProcessAllArraysOff()
    conv.AddCellDataArray(name)
    conv.PassCellDataOff()
    conv.SetInputData(grid)
    conv.Update()
    return conv.GetOutput().GetPointData().GetArray(name)


# --------------------------------------------------------------------------- outer surface
def _surfaceOf(dataSet) -> vtkPolyData:
    from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
    if dataSet.IsA('vtkPolyData'):
        return dataSet
    geometry = vtkGeometryFilter()
    geometry.SetInputData(dataSet)
    geometry.MergingOff()
    geometry.Update()
    return geometry.GetOutput()


def _polys(pd):
    polys = pd.GetPolys()
    if polys is None or polys.GetNumberOfCells() == 0:
        return np.zeros(1, np.int64), np.zeros(0, np.int64)
    offsets = numpy_support.vtk_to_numpy(polys.GetOffsetsArray()).astype(np.int64)
    conn = numpy_support.vtk_to_numpy(polys.GetConnectivityArray()).astype(np.int64)
    return offsets, conn


def _keepPolys(pd, keep: np.ndarray) -> vtkPolyData:
    """``pd`` with only the polygons where ``keep``; points and point data shared."""
    offsets, conn = _polys(pd)
    sizes = np.diff(offsets)
    keptIdx = np.nonzero(keep)[0]
    keptSizes = sizes[keptIdx]
    newOffsets = np.zeros(keptIdx.size + 1, np.int64)
    np.cumsum(keptSizes, out=newOffsets[1:])
    if keptIdx.size:
        starts = offsets[:-1][keptIdx]
        gather = np.repeat(starts - newOffsets[:-1], keptSizes) + np.arange(newOffsets[-1], dtype=np.int64)
        newConn = conn[gather]
    else:
        newConn = np.zeros(0, np.int64)
    cells = vtkCellArray()
    cells.SetData(numpy_support.numpy_to_vtk(newOffsets, deep=1, array_type=VTK_ID_TYPE),
                  numpy_support.numpy_to_vtk(newConn, deep=1, array_type=VTK_ID_TYPE))
    out = vtkPolyData()
    out.SetPoints(pd.GetPoints())
    out.GetPointData().ShallowCopy(pd.GetPointData())
    out.SetPolys(cells)
    first = pd.GetNumberOfVerts() + pd.GetNumberOfLines()       # polygon cell ids follow verts, lines
    cellIds = keptIdx + first
    source = pd.GetCellData()
    target = out.GetCellData()
    for i in range(source.GetNumberOfArrays()):
        array = source.GetArray(i)
        if array is None:           # string arrays: not carried
            continue
        values = numpy_support.vtk_to_numpy(array)[cellIds]
        copy = numpy_support.numpy_to_vtk(np.ascontiguousarray(values), deep=1,
                                          array_type=array.GetDataType())
        copy.SetName(array.GetName())
        copy.SetNumberOfComponents(array.GetNumberOfComponents())
        target.AddArray(copy)
    for attr in ('Scalars', 'Vectors'):
        active = getattr(source, f'Get{attr}')()
        if active is not None and active.GetName():
            getattr(target, f'SetActive{attr}')(active.GetName())
    return out


def _sortedRuns(rows: np.ndarray):
    """``order`` sorting the rows of ``rows`` and, in that order, True where a new row value starts."""
    order = np.lexsort(rows.T[::-1])
    ordered = rows[order]
    starts = np.ones(len(rows), bool)
    if len(rows) > 1:
        starts[1:] = np.any(ordered[1:] != ordered[:-1], axis=1)
    return order, starts


def _rowIds(rows: np.ndarray) -> np.ndarray:
    """One id per distinct row (equal rows, equal ids); numeric sorts only."""
    order, starts = _sortedRuns(rows)
    ids = np.empty(len(rows), np.int64)
    ids[order] = np.cumsum(starts) - 1
    return ids


def _rowCounts(rows: np.ndarray) -> np.ndarray:
    """For each row, how many rows equal it."""
    order, starts = _sortedRuns(rows)
    run = np.cumsum(starts) - 1
    sizes = np.bincount(run)
    counts = np.empty(len(rows), np.int64)
    counts[order] = sizes[run]
    return counts


def outerSurface(dataSets) -> vtkPolyData:
    """The outer surface of the volume made of ``dataSets`` (FF-1115p).

    Each piece's surface, then every face two pieces share is dropped (also the
    pairs inside one grid appended from pieces without merging points).  The
    result keeps each piece's points, point data and the polygons' cell data."""
    from vtkmodules.vtkFiltersCore import vtkAppendPolyData

    surfaces = [_surfaceOf(ds) for ds in dataSets
                if ds is not None and ds.GetNumberOfCells() > 0]
    surfaces = [pd for pd in surfaces if pd.GetNumberOfPolys() > 0]
    if not surfaces:
        return vtkPolyData()

    # one id per distinct coordinate of the points the faces use, over every surface
    faceData = [_polys(pd) for pd in surfaces]
    used = [np.unique(conn) for _, conn in faceData]
    coords = [numpy_support.vtk_to_numpy(pd.GetPoints().GetData())[u].astype(np.float64, copy=False)
              for pd, u in zip(surfaces, used)]
    ids = _rowIds(np.concatenate(coords))
    base = np.cumsum([0] + [u.size for u in used])

    # faces grouped by size: (surface, face index, sorted coordinate ids)
    bySize: dict = {}
    keeps = []
    for s, ((offsets, conn), u) in enumerate(zip(faceData, used)):
        sizes = np.diff(offsets)
        keeps.append(np.ones(sizes.size, bool))
        globalConn = ids[np.searchsorted(u, conn) + base[s]]
        for k in np.unique(sizes):
            faces = np.nonzero(sizes == k)[0]
            idx = offsets[:-1][faces][:, None] + np.arange(k)[None, :]
            keys = np.sort(globalConn[idx], axis=1)
            bySize.setdefault(int(k), []).append((s, faces, keys))

    for k, parts in bySize.items():
        shared = _rowCounts(np.concatenate([p[2] for p in parts])) > 1
        start = 0
        for s, faces, partKeys in parts:
            n = partKeys.shape[0]
            keeps[s][faces[shared[start:start + n]]] = False
            start += n

    append = vtkAppendPolyData()
    for pd, keep in zip(surfaces, keeps):
        append.AddInputData(pd if keep.all() else _keepPolys(pd, keep))
    append.Update()
    out = vtkPolyData()
    out.ShallowCopy(append.GetOutput())
    return out


def fillPointFields(surface):
    """RG-83: ``surface`` with point values for every field it has per cell only.

    A case with couplings between non-matching patches is read with some fields
    (U and its parts) as cell values only; a contour of point values then found
    no array and drew one plain colour.  Each missing field is interpolated on
    the surface (``vtkCellDataToPointData``), never on the volume.  Returns the
    same object when nothing is missing, else a shallow copy; anything but a
    surface is returned as it is."""
    if not isinstance(surface, vtkPolyData) or not surface.GetNumberOfPoints() or not surface.GetNumberOfCells():
        return surface
    cells, points = surface.GetCellData(), surface.GetPointData()
    missing = []
    for i in range(cells.GetNumberOfArrays()):
        array = cells.GetArray(i)       # None for a text array
        name = array.GetName() if array is not None else None
        if (name and array.GetDataType() in (VTK_FLOAT, VTK_DOUBLE) and name != 'Normals'
                and not name.startswith('vtk') and points.GetArray(name) is None):
            missing.append(name)
    if not missing:
        return surface
    from vtkmodules.vtkFiltersCore import vtkCellDataToPointData
    conv = vtkCellDataToPointData()
    conv.ProcessAllArraysOff()
    for name in missing:
        conv.AddCellDataArray(name)
    conv.SetInputData(surface)
    conv.Update()
    made = conv.GetOutput().GetPointData()
    filled = surface.NewInstance()
    filled.ShallowCopy(surface)
    for name in missing:
        array = made.GetArray(name)
        if array is not None:
            filled.GetPointData().AddArray(array)
    return filled


async def withPointFields(surface):
    """``fillPointFields`` on the VTK worker (a large boundary must not hold the window)."""
    if not isinstance(surface, vtkPolyData):
        return surface
    from foamflow.volume_ops import client
    return await client._runOnWorker(fillPointFields, surface)
