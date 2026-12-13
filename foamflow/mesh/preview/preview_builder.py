"""Bounded boundary preview: read, decimate, feature edges, outline fallback.

Ported from FoamMesh ``core/mesh/mesh_preview.py`` (``decimate_parts``,
``_decimate``, ``feature_edges``, ``_triangles``, ``_surface_bytes``,
``_bounds``, ``build_preview``) and the preview rows of
``support/resource_budget.py`` (``estimate_peak_bytes``,
``PREVIEW_MAX_TRIANGLES``, ``PREVIEW_MAX_BYTES``); same owner, same licence.
Adapted for FoamFlow: one plain function, :func:`build_boundary_preview`, that
a worker thread or process calls; it returns VTK objects in memory instead of
writing a ``.vtp``; no Qt.

Defaults (all from the source):

* :data:`DEFAULT_TRIANGLE_BUDGET` 2,000,000 triangles and
  :data:`DEFAULT_MAX_BYTES` 256 MiB: above either, every patch larger than
  :data:`DECIMATE_MIN_TRIANGLES` (1,000) is decimated with
  ``vtkQuadricDecimation`` (volume preservation on) by the same share.
* :data:`FEATURE_ANGLE` 30 degrees: boundary and feature edges, no manifold
  or non-manifold edges.
* Memory estimate, :data:`PEAK_FACTORS`: 32 MiB floor + 32 MiB fixed +
  0.15 x (faces + points + boundary file bytes) + 400 B per boundary face +
  8 B per point.  Re-calibrated by GH WB (2026-11-11) on measured peaks of this
  reader (peak working set over the process baseline, no decimation):
  binary 5 M cells 102 MB, binary 20 M cells 202 MB, ASCII 2 M cells 21 MB,
  ASCII 300 k cells 16 MB.  The estimate is 2-10 x those, so a refusal still
  leaves room; the old factors gave 1.15 GB and 3.49 GB for the binary pair.
* :data:`RESERVE_BYTES` 1 GiB kept free for the GUI when the limit is the
  machine's available memory.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from foamflow.mesh.preview._foam_file import PolyMeshReadError, PreviewCancelled
from foamflow.mesh.preview import _ascii_reader, _binary
from foamflow.mesh.preview.boundary_reader import (
    BoundaryMesh, MeshCounts, Unsupported, _resolve, read_boundary_mesh,
    read_counts)

logger = logging.getLogger(__name__)

MIB = 1024 * 1024
GIB = 1024 * MIB

DEFAULT_TRIANGLE_BUDGET = 2_000_000
DEFAULT_MAX_BYTES = 256 * MIB
DECIMATE_MIN_TRIANGLES = 1_000
FEATURE_ANGLE = 30.0
RESERVE_BYTES = 1 * GIB
#: Worker floor (half of the source's 384 MiB) and the preview row.
PEAK_FACTORS = {'floor': 32 * MIB, 'fixed': 32 * MIB, 'file': 0.15,
                'boundary_faces': 400.0, 'points': 8.0}

STATUS_OK = 'ok'
STATUS_OUTLINE = 'outline'
STATUS_UNSUPPORTED = 'unsupported'
STATUS_CANCELLED = 'cancelled'


@dataclass
class PreviewPatch:
    name: str
    patch_type: str
    n_faces: int                      # faces in the mesh files
    surface: object | None            # vtkPolyData drawn (maybe decimated); None in an outline
    feature_edges: object | None      # vtkPolyData lines, or None
    decimated: bool = False
    entries: dict = field(default_factory=dict)


@dataclass
class PreviewResult:
    status: str                       # ok | outline | unsupported | cancelled
    case_dir: str
    region: str = ''
    layout: str | None = None
    formats: dict = field(default_factory=dict)
    patches: list = field(default_factory=list)       # [PreviewPatch]
    n_cells: int | None = None
    bounds: tuple | None = None
    outline: object | None = None     # vtkPolyData box lines (outline status)
    decimated: bool = False
    source_triangles: int = 0
    shown_triangles: int = 0
    estimate_bytes: int | None = None
    limit_bytes: int | None = None
    unsupported: Unsupported | None = None
    message: str = ''
    seconds: dict = field(default_factory=dict)
    mesh_in_time_dirs: bool = False

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK


# --------------------------------------------------------------------------- #
# Memory
# --------------------------------------------------------------------------- #

def estimate_peak_bytes(counts: MeshCounts) -> int:
    """Peak memory of the bounded read for these header counts."""
    files = counts.file_bytes or {}
    read = (int(files.get('faces', 0)) + int(files.get('points', 0))
            + int(files.get('boundary', 0)))
    return int(PEAK_FACTORS['floor'] + PEAK_FACTORS['fixed']
               + PEAK_FACTORS['file'] * read
               + PEAK_FACTORS['boundary_faces'] * counts.boundary_faces
               + PEAK_FACTORS['points'] * counts.points)


def available_limit_bytes() -> int | None:
    """Available RAM less :data:`RESERVE_BYTES`, or None when unknown."""
    try:
        import psutil
    except ImportError:
        return None
    return max(0, int(psutil.virtual_memory().available) - RESERVE_BYTES)


# --------------------------------------------------------------------------- #
# Surface work
# --------------------------------------------------------------------------- #

def triangles(polydata) -> int:
    """Triangles a polygon surface becomes: sum of (n - 2) over its faces."""
    polys = polydata.GetPolys()
    if polys is None or polys.GetNumberOfCells() == 0:
        return 0
    return int(polys.GetNumberOfConnectivityIds() - 2 * polys.GetNumberOfCells())


def surface_bytes(polydatas) -> int:
    total = 0
    for data in polydatas:
        polys = data.GetPolys()
        total += 12 * data.GetNumberOfPoints()
        if polys is not None:
            total += 8 * (polys.GetNumberOfConnectivityIds()
                          + polys.GetNumberOfCells() + 1)
    return total


def decimate(polydata, reduction: float):
    """``vtkQuadricDecimation`` of a triangulated copy, volume preserving."""
    from vtkmodules.vtkFiltersCore import vtkQuadricDecimation, vtkTriangleFilter

    tri = vtkTriangleFilter()
    tri.SetInputData(polydata)
    dec = vtkQuadricDecimation()
    dec.SetInputConnection(tri.GetOutputPort())
    dec.SetTargetReduction(float(min(max(reduction, 0.0), 0.99)))
    dec.VolumePreservationOn()
    dec.Update()
    out = dec.GetOutput()
    result = type(out)()
    result.ShallowCopy(out)
    return result


def feature_edges(polydata):
    """Boundary + feature edges at :data:`FEATURE_ANGLE`, as drawn round a patch."""
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkFeatureEdges

    edges = vtkFeatureEdges()
    edges.BoundaryEdgesOn()
    edges.FeatureEdgesOn()
    edges.SetFeatureAngle(FEATURE_ANGLE)
    edges.ManifoldEdgesOff()
    edges.NonManifoldEdgesOff()
    edges.ColoringOff()
    edges.SetInputData(polydata)
    edges.Update()
    result = vtkPolyData()
    result.ShallowCopy(edges.GetOutput())
    return result


def outline_polydata(bounds):
    """The bounding box as lines (``vtkOutlineSource``)."""
    from vtkmodules.vtkCommonDataModel import vtkPolyData
    from vtkmodules.vtkFiltersSources import vtkOutlineSource

    source = vtkOutlineSource()
    source.SetBounds(*bounds)
    source.Update()
    result = vtkPolyData()
    result.ShallowCopy(source.GetOutput())
    return result


def decimate_surfaces(surfaces: list, *, max_triangles: int, max_bytes: int,
                      check: Callable[[], None] = lambda: None):
    """``(surfaces, flags, decimated)`` fitting the triangle and byte caps."""
    total = sum(triangles(data) for data in surfaces)
    size = surface_bytes(surfaces)
    if total <= max_triangles and size <= max_bytes:
        return surfaces, [False] * len(surfaces), False
    # A triangle costs about 12 bytes of point and 26 of cell once decimated.
    wanted = min(max_triangles, max(1, int(max_bytes / 38)))
    keep = wanted / max(total, 1)
    out, flags = [], []
    for data in surfaces:
        check()
        if triangles(data) > DECIMATE_MIN_TRIANGLES:
            out.append(decimate(data, 1.0 - keep))
            flags.append(True)
        else:
            out.append(data)
            flags.append(False)
    return out, flags, True


# --------------------------------------------------------------------------- #
# Outline fallback
# --------------------------------------------------------------------------- #

def read_points_bounds(case_dir, region: str | None = None, *, layout: str = 'auto',
                       check: Callable[[], None] = lambda: None):
    """``(xmin, xmax, ymin, ymax, zmin, zmax)`` of every point, streamed, or None."""
    from pathlib import Path

    resolved = _resolve(Path(case_dir), region, layout)
    if isinstance(resolved, Unsupported):
        return None
    _region, _layout, dirs = resolved
    low = np.full(3, np.inf)
    high = np.full(3, -np.inf)
    from foamflow.mesh.preview._foam_file import head_member
    for mesh in dirs:
        try:
            _path, header, _raw = head_member(mesh, 'points')
            reader = _ascii_reader if header.get('format', 'ascii') == 'ascii' else _binary
            found = reader.points_bounds(mesh, check=check)
        except (PolyMeshReadError, OSError):
            logger.info('no outline bounds for %s', mesh, exc_info=True)
            return None
        if found is None:
            return None
        low = np.minimum(low, found[0])
        high = np.maximum(high, found[1])
    if not np.all(np.isfinite(low)):
        return None
    return (float(low[0]), float(high[0]), float(low[1]), float(high[1]),
            float(low[2]), float(high[2]))


def resolved_layout(case_dir, region, layout: str) -> str | None:
    from pathlib import Path

    resolved = _resolve(Path(case_dir), region, layout)
    return None if isinstance(resolved, Unsupported) else resolved[1]


# --------------------------------------------------------------------------- #
# The API
# --------------------------------------------------------------------------- #

def build_boundary_preview(case_dir, region: str | None = None, *,
                           triangle_budget: int = DEFAULT_TRIANGLE_BUDGET,
                           max_bytes: int = DEFAULT_MAX_BYTES,
                           memory_limit_bytes: int | None = -1,
                           layout: str = 'auto',
                           with_feature_edges: bool = True,
                           progress: Callable[[float, str], None] | None = None,
                           cancelled: Callable[[], bool] | None = None
                           ) -> PreviewResult:
    """Build the boundary preview of one region of an OpenFOAM case.

    Safe to call from a worker thread or process (no Qt; the VTK objects it
    returns are new and owned by the caller).

    ``memory_limit_bytes``: -1 (default) uses the available RAM less
    :data:`RESERVE_BYTES`; None never refuses; a number is the limit. When the
    estimate exceeds it, the result is an ``outline``: the bounding box from a
    streamed pass over the points, and the patch list without surfaces.

    ``progress(fraction, message)`` reports; ``cancelled()`` returning True
    stops the work and the result's status is ``cancelled``.
    """
    started = time.perf_counter()
    report = progress or (lambda _fraction, _message: None)
    result = PreviewResult(status=STATUS_UNSUPPORTED, case_dir=str(case_dir),
                           region=region or '')

    def check() -> None:
        if cancelled is not None and cancelled():
            raise PreviewCancelled('the preview was cancelled')

    try:
        report(0.0, 'Measuring the mesh')
        counts = read_counts(case_dir, region, layout=layout)
        if isinstance(counts, Unsupported):
            result.unsupported = counts
            result.message = counts.message
            return result
        result.formats = dict(counts.formats)
        result.n_cells = counts.cells
        result.estimate_bytes = estimate_peak_bytes(counts)
        limit = available_limit_bytes() if memory_limit_bytes == -1 else memory_limit_bytes
        result.limit_bytes = limit
        result.seconds['counts'] = time.perf_counter() - started
        check()

        if limit is not None and result.estimate_bytes > limit:
            report(0.1, 'Measuring the mesh extent')
            bounds = read_points_bounds(case_dir, region, layout=layout, check=check)
            result.status = STATUS_OUTLINE
            result.layout = resolved_layout(case_dir, region, layout)
            result.bounds = bounds
            result.outline = outline_polydata(bounds) if bounds is not None else None
            result.patches = [PreviewPatch(name, kind, count, None, None)
                              for name, kind, count in counts.patches]
            result.message = (
                f'Showing the outline only: reading the boundary needs about '
                f'{result.estimate_bytes / GIB:.1f} GB and {limit / GIB:.1f} GB '
                'is free.')
            result.seconds['total'] = time.perf_counter() - started
            return result

        def read_progress(fraction: float, message: str) -> None:
            report(0.05 + 0.7 * fraction, message)

        mesh = read_boundary_mesh(case_dir, region, layout=layout,
                                  progress=read_progress, cancelled=cancelled)
        result.seconds['read'] = time.perf_counter() - started
        if isinstance(mesh, Unsupported):
            result.unsupported = mesh
            result.message = mesh.message
            return result
        _fill_from_mesh(result, mesh)

        surfaces = [patch.polydata for patch in mesh.patches]
        result.source_triangles = sum(triangles(data) for data in surfaces)
        if counts.boundary_faces and not any(data.GetNumberOfCells() for data in surfaces):
            result.status = STATUS_UNSUPPORTED
            result.unsupported = Unsupported(
                'malformed_list', 'the headers promise boundary faces and none were read',
                str(case_dir))
            result.message = result.unsupported.message
            return result
        report(0.78, 'Simplifying the surface')
        shown, flags, result.decimated = decimate_surfaces(
            surfaces, max_triangles=int(triangle_budget), max_bytes=int(max_bytes),
            check=check)
        result.shown_triangles = sum(triangles(data) for data in shown)
        result.seconds['decimate'] = time.perf_counter() - started
        report(0.9, 'Finding the feature edges')
        patches = []
        for patch, data, flag in zip(mesh.patches, shown, flags):
            check()
            patches.append(PreviewPatch(
                name=patch.name, patch_type=patch.patch_type, n_faces=patch.n_faces,
                surface=data,
                feature_edges=feature_edges(data) if with_feature_edges else None,
                decimated=flag, entries=patch.entries))
        result.patches = patches
        result.status = STATUS_OK
        result.seconds['total'] = time.perf_counter() - started
        report(1.0, 'Preview ready')
        return result
    except PreviewCancelled:
        result.status = STATUS_CANCELLED
        result.patches = []
        result.message = 'Cancelled'
        return result


def _fill_from_mesh(result: PreviewResult, mesh: BoundaryMesh) -> None:
    result.region = mesh.region
    result.layout = mesh.layout
    result.formats = dict(mesh.formats)
    result.n_cells = mesh.n_cells
    result.bounds = mesh.bounds
    result.mesh_in_time_dirs = mesh.mesh_in_time_dirs
