"""Bounded boundary-only mesh preview (Qt-free).

Reads the boundary patches of ``constant/polyMesh`` (ASCII or binary, ``.gz``,
multi-region, decomposed) without reading the cell volume, and builds a
bounded preview (decimation, feature edges, outline fallback). See
:func:`build_boundary_preview` and :func:`read_boundary_mesh`.

Ported from FoamMesh (same owner, same licence); FoamFlow never imports
FoamMesh at runtime.
"""
from foamflow.mesh.preview._foam_file import PolyMeshReadError, PreviewCancelled
from foamflow.mesh.preview.boundary_reader import (
    REASONS, BoundaryMesh, MeshCounts, PatchSurface, Unsupported, case_layout,
    find_regions, read_boundary_mesh, read_counts)
from foamflow.mesh.preview.preview_builder import (
    DECIMATE_MIN_TRIANGLES, DEFAULT_MAX_BYTES, DEFAULT_TRIANGLE_BUDGET,
    FEATURE_ANGLE, STATUS_CANCELLED, STATUS_OK, STATUS_OUTLINE,
    STATUS_UNSUPPORTED, PreviewPatch, PreviewResult, build_boundary_preview,
    estimate_peak_bytes)

__all__ = [
    'REASONS', 'BoundaryMesh', 'MeshCounts', 'PatchSurface', 'PolyMeshReadError',
    'PreviewCancelled', 'Unsupported', 'case_layout', 'find_regions',
    'read_boundary_mesh', 'read_counts',
    'DECIMATE_MIN_TRIANGLES', 'DEFAULT_MAX_BYTES', 'DEFAULT_TRIANGLE_BUDGET',
    'FEATURE_ANGLE', 'STATUS_CANCELLED', 'STATUS_OK', 'STATUS_OUTLINE',
    'STATUS_UNSUPPORTED', 'PreviewPatch', 'PreviewResult',
    'build_boundary_preview', 'estimate_peak_bytes',
]
