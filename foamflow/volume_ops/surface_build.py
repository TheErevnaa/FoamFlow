#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Pure-VTK surface building of the derived surface kinds (R11.14 A2.4 P2).

Moved here from ``foamflow.base.render.surface_ops`` (which re-exports every
name) so the functions run where the volume is: ``scaffold_ops`` calls the
volume ones (``cutParallel`` / ``cutImplicit`` on the internal mesh,
``offsetFromWalls``, ``wallAdjacentCells``, ``streamlines``,
``resampleToGrid`` + ``gridSurface``) inside the ``scaffold.derived`` request.

The window still calls the surface-only ones on surfaces it already has:
``thresholdSurface``, ``cutParallel`` on a parent surface (SURF-24),
``mergeSurfaces``, ``asPolyData``, ``surfaceStats`` (the editor's size row) and
``gridSurface`` on an exported voxel grid.  Those are display-side work on
surfaces, like ``base/render/filters.py``; they never see the volume.

No Qt, no CoreDB, no case reads (this package is imported by A2.3's server).
"""
from __future__ import annotations

import math
from typing import Iterable, Optional, Sequence

import numpy as np
from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
from vtkmodules.vtkCommonDataModel import (vtkDataObject, vtkPlane, vtkPolyData,
                                           vtkUnstructuredGrid)


class SurfaceOpError(ValueError):
    """An input the operation cannot use; the text is shown to the user."""


# ------------------------------------------------------------------ helpers
def _unit(v, what='The normal'):
    v = [float(c) for c in v]
    length = math.sqrt(sum(c * c for c in v))
    if not math.isfinite(length) or length < 1e-30:
        raise SurfaceOpError(f'{what} must not be the zero vector.')
    return [c / length for c in v]


def _empty() -> vtkPolyData:
    return vtkPolyData()


def asPolyData(data) -> vtkPolyData:
    """``data`` as polydata (an unstructured grid / image -> its outer surface)."""
    if data is None:
        return _empty()
    if isinstance(data, vtkPolyData):
        return data
    from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter
    f = vtkDataSetSurfaceFilter()
    f.SetInputData(data)
    f.Update()
    return f.GetOutput()


def _isEmpty(data) -> bool:
    return data is None or data.GetNumberOfPoints() == 0


# ------------------------------------------------------- SURF-03 parallel
def parallelOffsets(count: int, mode: str = 'range', start: float = 0.0, end: float = 0.0,
                    spacing: float = 0.0) -> list[float]:
    """Signed distances (along the unit normal, from the origin) of ``count`` planes.

    ``mode='range'``: evenly from ``start`` to ``end`` inclusive (one plane: ``start``).
    ``mode='spacing'``: ``start``, ``start + spacing``, ... (count planes).
    """
    count = int(count)
    if count < 1:
        raise SurfaceOpError('Number of planes must be at least 1.')
    for value, label in ((start, 'From'), (end, 'To'), (spacing, 'Spacing')):
        if not math.isfinite(float(value)):
            raise SurfaceOpError(f'{label} must be a finite number.')
    if mode == 'spacing':
        if count > 1 and float(spacing) == 0:
            raise SurfaceOpError('Spacing must not be zero for more than one plane.')
        return [float(start) + i * float(spacing) for i in range(count)]
    if count == 1:
        return [float(start)]
    return [float(start) + (float(end) - float(start)) * i / (count - 1) for i in range(count)]


def boundsAlong(bounds: Sequence[float], origin, normal) -> tuple[float, float]:
    """(min, max) signed distance of the box ``bounds`` corners from the plane."""
    n = _unit(normal)
    values = []
    for x in bounds[0:2]:
        for y in bounds[2:4]:
            for z in bounds[4:6]:
                values.append((x - origin[0]) * n[0] + (y - origin[1]) * n[1] + (z - origin[2]) * n[2])
    return min(values), max(values)


def cutParallel(data, origin, normal, offsets: Iterable[float]) -> vtkPolyData:
    """Cut ``data`` (a mesh or a surface) with planes parallel to (origin, normal)
    at the signed ``offsets``.  A volume gives polygons, a surface gives lines."""
    if _isEmpty(data):
        return _empty()
    from vtkmodules.vtkFiltersCore import vtkCutter
    plane = vtkPlane()
    plane.SetOrigin(*[float(c) for c in origin])
    plane.SetNormal(*_unit(normal))
    cutter = vtkCutter()
    cutter.SetInputData(data)
    cutter.SetCutFunction(plane)
    offsets = list(offsets)
    cutter.SetNumberOfContours(len(offsets))
    for i, value in enumerate(offsets):
        cutter.SetValue(i, float(value))
    cutter.Update()
    return cutter.GetOutput()


# ---------------------------------------------------- SURF-11 cylinder / cone
def implicitFunction(shape: str, centre, axis, radius: float = 1.0, angle: float = 30.0):
    """A vtkCylinder (infinite, ``radius``) or a vtkCone (apex at ``centre``,
    half-angle ``angle`` degrees, one nappe along +axis) for a cut."""
    a = _unit(axis, 'The axis')
    if shape == 'cylinder':
        if not math.isfinite(float(radius)) or float(radius) <= 0:
            raise SurfaceOpError('Radius should be greater than zero.')
        from vtkmodules.vtkCommonDataModel import vtkCylinder
        f = vtkCylinder()
        f.SetCenter(*[float(c) for c in centre])
        f.SetAxis(*a)
        f.SetRadius(float(radius))
        return f
    if shape == 'cone':
        if not math.isfinite(float(angle)) or not 0 < float(angle) < 90:
            raise SurfaceOpError('Half-angle must be between 0 and 90 degrees.')
        from vtkmodules.vtkCommonDataModel import vtkCone
        f = vtkCone()
        f.SetOrigin(*[float(c) for c in centre])
        f.SetAxis(*a)
        f.SetAngle(float(angle))
        f.SetIsDoubleCone(False)
        return f
    raise SurfaceOpError(f'Unknown shape {shape!r}.')


def cutImplicit(mesh, function) -> vtkPolyData:
    """The zero level set of ``function`` through ``mesh``, with the mesh fields."""
    if _isEmpty(mesh):
        return _empty()
    from vtkmodules.vtkFiltersCore import vtkCutter
    cutter = vtkCutter()
    cutter.SetInputData(mesh)
    cutter.SetCutFunction(function)
    cutter.SetValue(0, 0.0)
    cutter.Update()
    return cutter.GetOutput()


# --------------------------------------------------------- SURF-14 threshold
def _array(data, name):
    """(association, array) for ``name`` on ``data`` (points first), or (None, None)."""
    for assoc, attrs in ((vtkDataObject.FIELD_ASSOCIATION_POINTS, data.GetPointData()),
                         (vtkDataObject.FIELD_ASSOCIATION_CELLS, data.GetCellData())):
        array = attrs.GetArray(name)
        if array is not None:
            return assoc, array
    return None, None


def thresholdSurface(surface, arrayName: str, component: Optional[int], lo: float,
                     hi: float) -> vtkPolyData:
    """The part of ``surface`` where ``arrayName`` (component 0-2, or None for the
    magnitude / a scalar) lies in [lo, hi]."""
    if _isEmpty(surface):
        return _empty()
    lo, hi = float(lo), float(hi)
    if not (math.isfinite(lo) and math.isfinite(hi)):
        raise SurfaceOpError('The threshold values must be finite numbers.')
    if lo > hi:
        raise SurfaceOpError('The lower value must not be greater than the upper one.')
    assoc, array = _array(surface, arrayName)
    if array is None:
        raise SurfaceOpError(f'The field {arrayName} is not on the parent surface.')
    from vtkmodules.vtkFiltersCore import vtkThreshold
    from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
    t = vtkThreshold()
    t.SetInputData(surface)
    t.SetInputArrayToProcess(0, 0, 0, assoc, arrayName)
    n = array.GetNumberOfComponents()
    if n > 1:
        if component in (0, 1, 2):
            t.SetComponentModeToUseSelected()
            t.SetSelectedComponent(int(component))
        else:
            t.SetComponentModeToUseSelected()
            t.SetSelectedComponent(n)       # == number of components: the magnitude
    t.SetLowerThreshold(lo)
    t.SetUpperThreshold(hi)
    t.SetThresholdFunction(vtkThreshold.THRESHOLD_BETWEEN)
    g = vtkGeometryFilter()
    g.SetInputConnection(t.GetOutputPort())
    g.Update()
    return g.GetOutput()


# ------------------------------------------------------------ SURF-17 merge
def mergeSurfaces(surfaces: Iterable) -> vtkPolyData:
    """One polydata holding every input surface (fields common to all are kept)."""
    from vtkmodules.vtkFiltersCore import vtkAppendPolyData
    inputs = [asPolyData(s) for s in surfaces if not _isEmpty(s)]
    if not inputs:
        return _empty()
    if len(inputs) == 1:
        out = vtkPolyData()
        out.ShallowCopy(inputs[0])
        return out
    append = vtkAppendPolyData()
    for s in inputs:
        append.AddInputData(s)
    append.Update()
    return append.GetOutput()


# --------------------------------------------- SURF-21 / 25 wall distance
def wallDistance(mesh, walls: Iterable) -> np.ndarray:
    """Unsigned distance from every point of ``mesh`` to the union of ``walls``."""
    wall = mergeSurfaces(walls)
    if _isEmpty(wall) or wall.GetNumberOfCells() == 0:
        raise SurfaceOpError('Choose at least one patch with faces in the loaded mesh.')
    from vtkmodules.vtkCommonCore import vtkDoubleArray
    from vtkmodules.vtkFiltersCore import vtkTriangleFilter
    from vtkmodules.vtkFiltersCore import vtkImplicitPolyDataDistance
    tri = vtkTriangleFilter()
    tri.SetInputData(wall)
    tri.Update()
    distance = vtkImplicitPolyDataDistance()
    distance.SetInput(tri.GetOutput())
    out = vtkDoubleArray()
    distance.FunctionValue(mesh.GetPoints().GetData(), out)
    return np.abs(vtk_to_numpy(out).astype(float))


def offsetFromWalls(mesh, walls: Iterable, offset: float) -> vtkPolyData:
    """The surface ``offset`` metres from the patches ``walls`` (inside ``mesh``)."""
    offset = float(offset)
    if not math.isfinite(offset) or offset <= 0:
        raise SurfaceOpError('Distance from the wall should be greater than zero.')
    if _isEmpty(mesh):
        return _empty()
    d = wallDistance(mesh, walls)
    work = mesh.NewInstance()
    work.ShallowCopy(mesh)
    array = numpy_to_vtk(np.ascontiguousarray(d), deep=1)
    array.SetName('wallDistance')
    work.GetPointData().AddArray(array)
    from vtkmodules.vtkFiltersCore import vtkContourFilter
    contour = vtkContourFilter()
    contour.SetInputData(work)
    contour.SetInputArrayToProcess(0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS, 'wallDistance')
    contour.SetValue(0, offset)
    contour.ComputeScalarsOff()
    contour.Update()
    return contour.GetOutput()


def _cellConnectivity(mesh):
    cells = mesh.GetCells()
    offsets = vtk_to_numpy(cells.GetOffsetsArray()).astype(np.int64)
    conn = vtk_to_numpy(cells.GetConnectivityArray()).astype(np.int64)
    return offsets, conn


def wallAdjacentCellIds(mesh, walls: Iterable, layers: int = 1) -> np.ndarray:
    """Ids of the cells of ``mesh`` within ``layers`` cell layers of the patches."""
    layers = int(layers)
    if layers < 1:
        raise SurfaceOpError('Layers must be at least 1.')
    n = mesh.GetNumberOfCells()
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    d = wallDistance(mesh, walls)
    b = mesh.GetBounds()
    diag = math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2)
    marked = d <= max(diag, 1e-30) * 1e-7
    offsets, conn = _cellConnectivity(mesh)
    sizes = np.diff(offsets)
    selected = np.zeros(n, dtype=bool)
    for _ in range(layers):
        hit = np.add.reduceat(marked[conn].astype(np.int64), offsets[:-1]) > 0 \
            if conn.size else np.zeros(n, dtype=bool)
        hit &= sizes > 0
        selected |= hit
        marked = marked.copy()
        marked[conn[np.repeat(selected, sizes)]] = True
    return np.nonzero(selected)[0]


def wallAdjacentCells(mesh, walls: Iterable, layers: int = 1) -> vtkPolyData:
    """The outer surface of the wall-adjacent cell layer(s), carrying the mesh fields."""
    if _isEmpty(mesh):
        return _empty()
    ids = wallAdjacentCellIds(mesh, walls, layers)
    if ids.size == 0:
        return _empty()
    from vtkmodules.vtkFiltersCore import vtkExtractCells
    from vtkmodules.vtkFiltersGeometry import vtkDataSetSurfaceFilter
    from vtkmodules.vtkCommonCore import vtkIdList
    idList = vtkIdList()
    idList.SetNumberOfIds(int(ids.size))
    for i, cid in enumerate(ids.tolist()):
        idList.SetId(i, int(cid))
    extract = vtkExtractCells()
    extract.SetInputData(mesh)
    extract.SetCellList(idList)
    surface = vtkDataSetSurfaceFilter()
    surface.SetInputConnection(extract.GetOutputPort())
    surface.Update()
    return surface.GetOutput()


# ------------------------------------------------------- SURF-22 streamlines
DIRECTIONS = ('forward', 'backward', 'both')


def streamlines(mesh, seeds, vectorName: str = 'U', direction: str = 'both',
                maxLength: float = 0.0, maxSeeds: int = 200) -> vtkPolyData:
    """Lines traced through ``mesh`` along point vector ``vectorName`` from the
    points of ``seeds`` (at most ``maxSeeds`` of them)."""
    if _isEmpty(mesh) or _isEmpty(seeds):
        return _empty()
    if direction not in DIRECTIONS:
        raise SurfaceOpError(f'Unknown direction {direction!r}.')
    assoc, array = _array(mesh, vectorName)
    if array is None or array.GetNumberOfComponents() != 3:
        raise SurfaceOpError(f'The vector field {vectorName} is not loaded on the mesh.')
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkFiltersFlowPaths import vtkStreamTracer
    count = seeds.GetNumberOfPoints()
    step = max(1, int(math.ceil(count / max(1, int(maxSeeds)))))
    pts = vtkPoints()
    for i in range(0, count, step):
        pts.InsertNextPoint(seeds.GetPoint(i))
    source = vtkPolyData()
    source.SetPoints(pts)
    b = mesh.GetBounds()
    diag = math.sqrt((b[1] - b[0]) ** 2 + (b[3] - b[2]) ** 2 + (b[5] - b[4]) ** 2)
    length = float(maxLength) if maxLength and float(maxLength) > 0 else 4.0 * diag
    tracer = vtkStreamTracer()
    tracer.SetInputData(mesh)
    tracer.SetSourceData(source)
    tracer.SetInputArrayToProcess(0, 0, 0, assoc, vectorName)
    tracer.SetIntegratorTypeToRungeKutta45()
    tracer.SetMaximumPropagation(length)
    tracer.SetIntegrationStepUnit(vtkStreamTracer.CELL_LENGTH_UNIT)
    tracer.SetInitialIntegrationStep(0.2)
    tracer.SetMinimumIntegrationStep(0.01)
    tracer.SetMaximumIntegrationStep(0.5)
    tracer.SetMaximumNumberOfSteps(20000)
    tracer.SetIntegrationDirection({'forward': 0, 'backward': 1, 'both': 2}[direction])
    tracer.Update()
    return tracer.GetOutput()


def linePolylines(poly) -> list[np.ndarray]:
    """Every polyline of ``poly`` as an (n, 3) array of its points, in order."""
    if _isEmpty(poly) or poly.GetLines() is None:
        return []
    lines = poly.GetLines()
    if lines.GetNumberOfCells() == 0:
        return []
    offsets = vtk_to_numpy(lines.GetOffsetsArray()).astype(np.int64)
    conn = vtk_to_numpy(lines.GetConnectivityArray()).astype(np.int64)
    points = vtk_to_numpy(poly.GetPoints().GetData()).astype(float)
    return [points[conn[offsets[i]:offsets[i + 1]]] for i in range(len(offsets) - 1)
            if offsets[i + 1] - offsets[i] >= 2]


def polylineLength(points: np.ndarray) -> float:
    if len(points) < 2:
        return 0.0
    return float(np.linalg.norm(np.diff(points, axis=0), axis=1).sum())


def longestLine(poly) -> np.ndarray:
    """The points of the longest polyline in ``poly`` (empty (0, 3) when none)."""
    lines = linePolylines(poly)
    if not lines:
        return np.zeros((0, 3))
    return max(lines, key=polylineLength)


# --------------------------------------------------- SURF-23 voxel resample
def resampleToGrid(mesh, dims: Sequence[int], bounds: Optional[Sequence[float]] = None):
    """The mesh fields sampled on an nx x ny x nz point grid (vtkImageData) over
    ``bounds`` (default: the mesh bounds).  ``vtkValidPointMask`` marks the grid
    points that fall inside the mesh."""
    dims = [int(d) for d in dims]
    if len(dims) != 3 or any(d < 2 for d in dims):
        raise SurfaceOpError('Each grid dimension must be at least 2.')
    if dims[0] * dims[1] * dims[2] > 50_000_000:
        raise SurfaceOpError('The grid is too large (more than 50 million points).')
    if _isEmpty(mesh):
        from vtkmodules.vtkCommonDataModel import vtkImageData
        return vtkImageData()
    from vtkmodules.vtkFiltersCore import vtkResampleToImage
    r = vtkResampleToImage()
    r.SetInputDataObject(mesh)
    r.SetSamplingDimensions(*dims)
    if bounds is not None:
        r.UseInputBoundsOff()
        r.SetSamplingBounds(*[float(v) for v in bounds])
    else:
        r.UseInputBoundsOn()
    r.Update()
    return r.GetOutput()


def gridSurface(image) -> vtkPolyData:
    """The outer faces of the voxels of ``image`` whose corner points all lie in
    the mesh (``vtkValidPointMask`` == 1); the fields come along."""
    if image is None or image.GetNumberOfPoints() == 0:
        return _empty()
    from vtkmodules.vtkFiltersCore import vtkThreshold
    from vtkmodules.vtkFiltersGeometry import vtkGeometryFilter
    source = image
    if image.GetPointData().GetArray('vtkValidPointMask') is not None:
        t = vtkThreshold()
        t.SetInputData(image)
        t.SetInputArrayToProcess(0, 0, 0, vtkDataObject.FIELD_ASSOCIATION_POINTS,
                                 'vtkValidPointMask')
        t.SetLowerThreshold(0.5)
        t.SetUpperThreshold(1.5)
        t.SetThresholdFunction(vtkThreshold.THRESHOLD_BETWEEN)
        t.AllScalarsOn()
        t.Update()
        source = t.GetOutput()
    g = vtkGeometryFilter()
    g.SetInputData(source)
    g.Update()
    return g.GetOutput()


# ---------------------------------------------------------- SURF-18 stats
def surfaceStats(data) -> dict:
    """{'cells', 'points', 'area', 'length', 'bounds'} of a data set.  ``area`` is
    the summed polygon area, ``length`` the summed line length (each 0 when the
    set has none); ``bounds`` is None for an empty set."""
    stats = {'cells': 0, 'points': 0, 'area': 0.0, 'length': 0.0, 'bounds': None}
    if data is None:
        return stats
    stats['cells'] = int(data.GetNumberOfCells())
    stats['points'] = int(data.GetNumberOfPoints())
    if stats['points'] == 0:
        return stats
    stats['bounds'] = tuple(float(v) for v in data.GetBounds())
    poly = asPolyData(data) if data.IsA('vtkDataSet') else None
    if poly is None or poly.GetNumberOfCells() == 0:
        return stats
    from vtkmodules.vtkFiltersVerdict import vtkCellSizeFilter
    sizes = vtkCellSizeFilter()
    sizes.SetInputData(poly)
    sizes.ComputeVertexCountOff()
    sizes.ComputeVolumeOff()
    sizes.ComputeAreaOn()
    sizes.ComputeLengthOn()
    sizes.Update()
    out = sizes.GetOutput().GetCellData()
    for key, name in (('area', 'Area'), ('length', 'Length')):
        array = out.GetArray(name)
        if array is not None and array.GetNumberOfTuples():
            values = vtk_to_numpy(array).astype(float)
            stats[key] = float(np.nansum(values))
    return stats


def statsText(stats: dict) -> str:
    """One line for the editor's Size row."""
    if not stats.get('points'):
        return 'Empty: the surface does not cross the loaded mesh.'
    parts = [f"{stats['cells']:,} cells", f"{stats['points']:,} points"]
    if stats.get('area'):
        parts.append(f"area {stats['area']:.6g} m²")
    if stats.get('length'):
        parts.append(f"length {stats['length']:.6g} m")
    b = stats.get('bounds')
    if b:
        parts.append('bounds x [{:.4g}, {:.4g}] y [{:.4g}, {:.4g}] z [{:.4g}, {:.4g}]'.format(*b))
    return ' · '.join(parts)


def cellMeasures(ds) -> tuple:
    """(area, length) summed over the cells of a sampled surface or line
    (vtkCellSizeFilter; the Results API SCF-12 sample)."""
    if ds is None or ds.GetNumberOfCells() == 0:
        return 0.0, 0.0
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkFiltersVerdict import vtkCellSizeFilter
    f = vtkCellSizeFilter()
    f.SetInputData(ds)
    f.ComputeVertexCountOff()
    f.ComputeVolumeOff()
    f.Update()
    cd = f.GetOutput().GetCellData()
    area = cd.GetArray('Area')
    length = cd.GetArray('Length')
    return (float(vtk_to_numpy(area).sum()) if area is not None else 0.0,
            float(vtk_to_numpy(length).sum()) if length is not None else 0.0)


def cellToPointOnSurface(data):
    """``data`` (a written surface) with its cell fields as point fields (CSV
    export); ``data`` itself when it has no cell fields."""
    if data.GetCellData().GetNumberOfArrays() == 0:
        return data
    from vtkmodules.vtkFiltersCore import vtkCellDataToPointData
    c2p = vtkCellDataToPointData()
    c2p.SetInputData(data)
    c2p.PassCellDataOff()
    c2p.Update()
    return c2p.GetOutput()


def asUnstructuredSurface(data):
    """A written surface as a vtkUnstructuredGrid (EnSight export)."""
    from vtkmodules.vtkFiltersCore import vtkAppendFilter
    append = vtkAppendFilter()
    append.SetInputData(data)
    append.Update()
    return append.GetOutput()


def boundedPlanePolygon(origin, normal, box):
    """The plane clipped to the axis-aligned ``box`` (xmin, xmax, ymin, ymax,
    zmin, zmax): a cut of one voxel, no volume."""
    from vtkmodules.vtkCommonDataModel import vtkImageData, vtkPlane
    from vtkmodules.vtkFiltersCore import vtkCutter
    voxel = vtkImageData()
    voxel.SetDimensions(2, 2, 2)
    voxel.SetOrigin(box[0], box[2], box[4])
    voxel.SetSpacing(box[1] - box[0], box[3] - box[2], box[5] - box[4])
    plane = vtkPlane()
    plane.SetOrigin(*origin)
    plane.SetNormal(*normal)
    cutter = vtkCutter()
    cutter.SetInputData(voxel)
    cutter.SetCutFunction(plane)
    cutter.Update()
    return cutter.GetOutput()
