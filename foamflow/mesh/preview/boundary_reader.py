"""Bounded boundary-face reader for ``constant/polyMesh``.

Ported from FoamMesh ``core/mesh/poly_mesh_boundary.py``
(``read_poly_mesh_boundary``, ``read_counts``) and ``core/mesh/mesh_preview.py``
(``case_layout``, ``case_counts``, ``_bounded_parts``); same owner, same
licence. Adapted for FoamFlow:

* ASCII and binary lists (binary was decoded by the source but never
  connected to the boundary read), ``.gz`` members, label 32/64 and scalar
  64/32 from the FoamFile ``arch`` entry;
* multi-region cases (``constant/<region>/polyMesh``);
* decomposed cases (``processor*/constant[/<region>]/polyMesh``): each rank's
  boundary is read, processor patches are dropped, patches are merged by name;
* the cell count comes from the ``owner`` header note; owner, neighbour and the
  internal faces are never parsed. The internal faces of an ASCII ``faces`` are
  counted by their closing parens; a binary ``faces`` is memory-mapped and only
  the boundary's slice is copied.

A case this reader cannot read exactly is answered with a typed
:class:`Unsupported` (a stable ``reason`` token) so a caller can fall back to
``vtkOpenFOAMReader``; it never guesses.

No Qt. VTK is imported only to build the per-patch ``vtkPolyData``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

from foamflow.mesh.preview import _ascii_reader, _binary
from foamflow.mesh.preview._foam_file import (
    PROCESSOR_TYPES, BoundaryPatch, PolyMeshReadError, PreviewCancelled,
    head_count, note_counts, read_boundary, uncompressed_size)

logger = logging.getLogger(__name__)

#: Every ``reason`` an :class:`Unsupported` can carry.
REASONS = (
    'no_mesh',                  # no polyMesh where the case says one is
    'region_required',          # no default mesh; regions exist, name one
    'no_such_region',
    'incomplete_poly_mesh',     # a required file is missing
    'not_a_foam_file',
    'malformed_list',
    'malformed_boundary',
    'inconsistent_mesh',
    'unsupported_encoding',     # big-endian, uniform binary list, odd widths
    'binary_width_ambiguous',   # binary, no arch entry, both widths fit
    'unreadable',               # an OS error reading a file
)

LAYOUTS = ('auto', 'reconstructed', 'decomposed')


@dataclass(frozen=True)
class Unsupported:
    """This case form is not read here; the caller falls back."""

    reason: str
    message: str
    path: str | None = None
    details: dict = field(default_factory=dict)

    def __bool__(self) -> bool:      # ``if result:`` reads as "got a mesh"
        return False


@dataclass
class PatchSurface:
    """One boundary patch as drawable polydata (float32 points, polygons)."""

    name: str
    patch_type: str
    n_faces: int
    polydata: object                 # vtkPolyData
    entries: dict = field(default_factory=dict)


@dataclass
class BoundaryMesh:
    """The boundary of one region of a case, read without its cell volume."""

    case_dir: str
    region: str                       # '' for the default region
    layout: str                       # 'reconstructed' | 'decomposed'
    formats: dict                     # {'faces': 'ascii', 'points': 'binary', ...}
    patches: list                     # [PatchSurface] in boundary-file order
    n_cells: int | None               # from the owner note(s); None if absent
    n_points: int                     # points in the file(s)
    n_faces: int                      # faces in the file(s)
    bounds: tuple | None              # (xmin, xmax, ymin, ymax, zmin, zmax)
    ranks: int = 0                    # processor directories read (decomposed)
    mesh_in_time_dirs: bool = False   # a time directory holds a newer polyMesh

    def __bool__(self) -> bool:
        return True

    def patch(self, name: str) -> PatchSurface:
        for item in self.patches:
            if item.name == name:
                return item
        raise KeyError(name)


# --------------------------------------------------------------------------- #
# Where the mesh is
# --------------------------------------------------------------------------- #

def _poly_mesh(root: Path, region: str) -> Path:
    return root / 'constant' / region / 'polyMesh' if region else \
        root / 'constant' / 'polyMesh'


def _has_mesh(mesh: Path) -> bool:
    return mesh.is_dir() and any(
        (mesh / name).is_file() or (mesh / f'{name}.gz').is_file()
        for name in ('faces', 'points'))


def ranks(case: Path, region: str = '') -> list:
    """The processor directories holding a mesh of ``region``, in rank order."""
    found = []
    for path in Path(case).glob('processor[0-9]*'):
        suffix = path.name[len('processor'):]
        if suffix.isdigit() and _has_mesh(_poly_mesh(path, region)):
            found.append((int(suffix), path))
    return [path for _rank, path in sorted(found)]


def find_regions(case, *, decomposed: bool = False) -> list:
    """Region names with their own polyMesh, ``''`` first when a default exists."""
    case = Path(case)
    root = case
    if decomposed:
        found = ranks(case)
        root = Path(case) / 'processor0' if not found else found[0]
    names = []
    if _has_mesh(root / 'constant' / 'polyMesh'):
        names.append('')
    constant = root / 'constant'
    if constant.is_dir():
        names.extend(sorted(path.parent.name for path in constant.glob('*/polyMesh')
                            if _has_mesh(path)))
    return names


def _faces_written_at(mesh: Path) -> float | None:
    for name in ('faces', 'faces.gz'):
        path = mesh / name
        if path.is_file():
            return path.stat().st_mtime
    return None


def case_layout(case, region: str = '') -> str | None:
    """``'reconstructed'``, ``'decomposed'`` or None when there is no mesh.

    The reconstructed mesh wins unless it is missing or older than the
    processor mesh (rule of the source's ``case_layout``).
    """
    case = Path(case)
    reconstructed = _poly_mesh(case, region)
    rank_dirs = ranks(case, region)
    if not rank_dirs:
        return 'reconstructed' if _has_mesh(reconstructed) else None
    if not _has_mesh(reconstructed):
        return 'decomposed'
    serial = _faces_written_at(reconstructed)
    parallel = _faces_written_at(_poly_mesh(rank_dirs[0], region))
    if serial is None or (parallel is not None and parallel > serial):
        return 'decomposed'
    return 'reconstructed'


def _resolve(case: Path, region: str | None, layout: str):
    """``(region, layout, [polyMesh dirs])`` or an :class:`Unsupported`."""
    if layout not in LAYOUTS:
        raise ValueError(f'layout must be one of {LAYOUTS}, not {layout!r}')
    if region is None:
        region = ''
    if layout == 'auto':
        found = case_layout(case, region)
        if found is None:
            regions = [name for name in find_regions(case) if name] or \
                [name for name in find_regions(case, decomposed=True) if name]
            if not region and regions:
                return Unsupported(
                    'region_required',
                    f'{case} has no default mesh; it holds the regions '
                    f'{", ".join(regions)}: read each one by name',
                    str(case), {'regions': regions})
            reason = 'no_such_region' if region else 'no_mesh'
            return Unsupported(reason, f'no polyMesh for region {region!r} in {case}',
                               str(case))
        layout = found
    if layout == 'decomposed':
        dirs = [_poly_mesh(rank, region) for rank in ranks(case, region)]
        if not dirs:
            return Unsupported('no_mesh', f'{case} has no processor mesh for '
                               f'region {region!r}', str(case))
    else:
        mesh = _poly_mesh(case, region)
        if not _has_mesh(mesh):
            return Unsupported('no_mesh', f'no polyMesh at {mesh}', str(mesh))
        dirs = [mesh]
    return region, layout, dirs


def _newer_time_mesh(case: Path, region: str) -> bool:
    sub = f'{region}/polyMesh' if region else 'polyMesh'
    return any(path.is_dir() for path in case.glob(f'[0-9]*/{sub}'))


# --------------------------------------------------------------------------- #
# Header counts (no list is parsed)
# --------------------------------------------------------------------------- #

@dataclass
class MeshCounts:
    points: int = 0
    faces: int = 0
    internal_faces: int = 0
    cells: int | None = 0
    boundary_faces: int = 0
    file_bytes: dict = field(default_factory=dict)
    formats: dict = field(default_factory=dict)
    patches: list = field(default_factory=list)   # [(name, type, nFaces)]


def _mesh_counts(mesh: Path) -> tuple[dict, dict, dict, dict]:
    counts, formats, sizes, notes = {}, {}, {}, {}
    for name in ('points', 'faces', 'owner', 'neighbour'):
        path, header, count = head_count(mesh, name)
        counts[name] = count
        formats[name] = header.get('format', 'ascii')
        if name == 'faces':
            formats['faces_class'] = header.get('class', 'faceList')
        sizes[name] = uncompressed_size(path)
        if name == 'owner':
            notes = note_counts(header)
    return counts, formats, sizes, notes


def read_counts(case, region: str | None = None, *, layout: str = 'auto'):
    """Header counts of the mesh the reader would draw, or :class:`Unsupported`.

    A decomposed case is the sum of its ranks, less the processor patches.
    Only headers, list counts and the boundary tables are read.
    """
    case = Path(case)
    try:
        resolved = _resolve(case, region, layout)
        if isinstance(resolved, Unsupported):
            return resolved
        _region, _layout, dirs = resolved
        total = MeshCounts()
        merged: dict[str, list] = {}
        for mesh in dirs:
            counts, formats, sizes, notes = _mesh_counts(mesh)
            total.points += counts['points']
            total.faces += counts['faces']
            total.internal_faces += counts['neighbour']
            if total.cells is not None and 'nCells' in notes:
                total.cells += notes['nCells']
            else:
                total.cells = None
            for key, value in sizes.items():
                total.file_bytes[key] = total.file_bytes.get(key, 0) + value
            for key, value in formats.items():
                total.formats.setdefault(key, value)
            for patch in read_boundary(mesh):
                if patch.patch_type in PROCESSOR_TYPES:
                    continue
                entry = merged.setdefault(patch.name, [patch.patch_type, 0])
                entry[1] += patch.n_faces
        total.patches = [(name, kind, count) for name, (kind, count) in merged.items()]
        total.boundary_faces = int(sum(count for _n, _k, count in total.patches))
        return total
    except PolyMeshReadError as error:
        return _unsupported(error)
    except OSError as error:
        return Unsupported('unreadable', str(error), getattr(error, 'filename', None))


def _unsupported(error: PolyMeshReadError) -> Unsupported:
    reason = error.reason if error.reason in REASONS else 'malformed_list'
    return Unsupported(reason, str(error), str(error.path) if error.path else None)


# --------------------------------------------------------------------------- #
# One polyMesh directory
# --------------------------------------------------------------------------- #

@dataclass
class _RankBoundary:
    patches: tuple                # BoundaryPatch, every patch incl. processor
    points: np.ndarray            # (n_used, 3) float64
    face_vertices: np.ndarray     # flat, into ``points``
    face_offsets: np.ndarray      # (n_boundary_faces + 1,)
    face_base: int
    n_cells: int | None
    n_points: int
    n_faces: int
    formats: dict


def _read_one(mesh: Path, check: Callable[[], None], *,
              skip_processor: bool) -> _RankBoundary:
    counts, formats, _sizes, notes = _mesh_counts(mesh)
    patches = read_boundary(mesh)
    face_count = counts['faces']
    if counts['owner'] != face_count:
        raise PolyMeshReadError(
            'inconsistent_mesh',
            f'{mesh} has {face_count} faces but {counts["owner"]} owner entries',
            path=mesh)
    if counts['neighbour'] > face_count:
        raise PolyMeshReadError(
            'inconsistent_mesh', f'{mesh} has more neighbour entries than faces',
            path=mesh)
    for item in patches:
        if item.end_face > face_count or item.start_face < 0 or item.n_faces < 0:
            raise PolyMeshReadError(
                'inconsistent_mesh',
                f'patch {item.name} ends at face {item.end_face} of {face_count}',
                path=mesh)
    wanted = [item for item in patches
              if item.n_faces and not (skip_processor
                                       and item.patch_type in PROCESSOR_TYPES)]
    starts = [item.start_face for item in patches if item.n_faces]
    face_base = int(max(0, min([counts['neighbour'], face_count] + starts)))
    if not wanted:
        empty = np.empty(0, dtype=np.int64)
        return _RankBoundary(patches, np.empty((0, 3)), empty,
                             np.zeros(1, dtype=np.int64), face_base,
                             notes.get('nCells'), counts['points'], face_count,
                             formats)
    check()
    if formats['faces'] == 'ascii':
        flat, offsets = _ascii_reader.read_boundary_faces(
            mesh, face_base, compact=formats['faces_class'] == 'faceCompactList',
            check=check)
    else:
        flat, offsets, _width = _binary.read_boundary_faces(mesh, face_base, check=check)
    if offsets.size - 1 != face_count - face_base:
        raise PolyMeshReadError(
            'malformed_list',
            f'{mesh}: read {offsets.size - 1} boundary faces, the header '
            f'promises {face_count - face_base}', path=mesh)
    check()
    used = np.unique(flat)
    if used.size and (int(used[0]) < 0 or int(used[-1]) >= counts['points']):
        raise PolyMeshReadError(
            'inconsistent_mesh',
            f'{mesh} addresses point {int(used[-1])} of {counts["points"]}', path=mesh)
    if formats['points'] == 'ascii':
        points = _ascii_reader.read_used_points(mesh, used, check=check)
    else:
        points = _binary.read_used_points(mesh, used, check=check)
    vertices = np.searchsorted(used, flat).astype(np.int64)
    del flat, used
    return _RankBoundary(patches, points, vertices, offsets, face_base,
                         notes.get('nCells'), counts['points'], face_count, formats)


def _patch_arrays(rank: _RankBoundary, patch: BoundaryPatch):
    """``(points, vertices, offsets)`` of one patch, compacted to its points."""
    first = patch.start_face - rank.face_base
    offsets = np.asarray(rank.face_offsets[first:first + patch.n_faces + 1],
                         dtype=np.int64)
    vertices = rank.face_vertices[offsets[0]:offsets[-1]]
    used = np.unique(vertices)
    return (rank.points[used], np.searchsorted(used, vertices).astype(np.int64),
            offsets - offsets[0])


def poly_data(points, face_vertices, face_offsets):
    """A polygon ``vtkPolyData`` from compacted numpy arrays (VTK 9 cells)."""
    from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData

    data = vtkPolyData()
    node = vtkPoints()
    node.SetDataTypeToFloat()
    if len(points):
        node.SetData(numpy_to_vtk(
            np.ascontiguousarray(points, dtype=np.float32).reshape(-1, 3), deep=True))
    data.SetPoints(node)
    cells = vtkCellArray()
    if len(face_offsets) > 1:
        cells.SetData(
            numpy_to_vtkIdTypeArray(np.ascontiguousarray(face_offsets, dtype=np.int64),
                                    deep=True),
            numpy_to_vtkIdTypeArray(np.ascontiguousarray(face_vertices, dtype=np.int64),
                                    deep=True))
    data.SetPolys(cells)
    return data


def _merge(pieces: Iterable[tuple]) -> tuple:
    """Concatenate ``(points, vertices, offsets)`` of several ranks."""
    points, vertices, offsets = [], [], [np.zeros(1, dtype=np.int64)]
    point_base = vertex_base = 0
    for p, v, o in pieces:
        points.append(p)
        vertices.append(v + point_base)
        offsets.append(o[1:] + vertex_base)
        point_base += len(p)
        vertex_base += int(o[-1])
    if not points:
        return np.empty((0, 3)), np.empty(0, dtype=np.int64), offsets[0]
    return (np.concatenate(points), np.concatenate(vertices),
            np.concatenate(offsets))


def _bounds_of(arrays: list) -> tuple | None:
    low = np.full(3, np.inf)
    high = np.full(3, -np.inf)
    for points in arrays:
        if len(points):
            low = np.minimum(low, points.min(axis=0))
            high = np.maximum(high, points.max(axis=0))
    if not np.all(np.isfinite(low)):
        return None
    return (float(low[0]), float(high[0]), float(low[1]), float(high[1]),
            float(low[2]), float(high[2]))


def _checker(cancelled: Callable[[], bool] | None) -> Callable[[], None]:
    if cancelled is None:
        return lambda: None

    def check() -> None:
        if cancelled():
            raise PreviewCancelled('the boundary read was cancelled')
    return check


def read_boundary_mesh(case_dir, region: str | None = None, *,
                       layout: str = 'auto',
                       progress: Callable[[float, str], None] | None = None,
                       cancelled: Callable[[], bool] | None = None):
    """Read the boundary patches of one region without its cell volume.

    ``region``: None or ``''`` for the default mesh, else the region name.
    ``layout``: ``'auto'`` (newest of the reconstructed and processor meshes),
    ``'reconstructed'`` or ``'decomposed'``.
    ``progress(fraction, message)`` is called between steps; ``cancelled()``
    returning True stops the read with :class:`PreviewCancelled`.

    Returns a :class:`BoundaryMesh`, or an :class:`Unsupported` for any case
    form this reader cannot read exactly.
    """
    case = Path(case_dir)
    check = _checker(cancelled)
    report = progress or (lambda _fraction, _message: None)
    try:
        resolved = _resolve(case, region, layout)
        if isinstance(resolved, Unsupported):
            return resolved
        region_name, used_layout, dirs = resolved
        decomposed = used_layout == 'decomposed'
        rank_reads = []
        for index, mesh in enumerate(dirs):
            check()
            report(0.9 * index / len(dirs), f'Reading the boundary ({index + 1}/{len(dirs)})')
            rank_reads.append(_read_one(mesh, check, skip_processor=decomposed))
        report(0.9, 'Building the patches')
        order: dict[str, list] = {}
        for rank in rank_reads:
            for patch in rank.patches:
                if patch.patch_type in PROCESSOR_TYPES:
                    if not decomposed:
                        logger.debug('processor patch %s in a reconstructed mesh',
                                     patch.name)
                    else:
                        continue
                order.setdefault(patch.name, []).append((rank, patch))
        patches = []
        patch_points = []
        for name, members in order.items():
            check()
            first_patch = members[0][1]
            pieces = [_patch_arrays(rank, patch) for rank, patch in members
                      if patch.n_faces]
            points, vertices, offsets = _merge(pieces)
            patch_points.append(points)
            patches.append(PatchSurface(
                name=name, patch_type=first_patch.patch_type,
                n_faces=int(sum(patch.n_faces for _r, patch in members)),
                polydata=poly_data(points, vertices, offsets),
                entries=dict(first_patch.entries)))
        cells = [rank.n_cells for rank in rank_reads]
        formats = {}
        for rank in rank_reads:
            for key, value in rank.formats.items():
                formats.setdefault(key, value)
        result = BoundaryMesh(
            case_dir=str(case), region=region_name, layout=used_layout,
            formats=formats, patches=patches,
            n_cells=None if any(value is None for value in cells) else int(sum(cells)),
            n_points=int(sum(rank.n_points for rank in rank_reads)),
            n_faces=int(sum(rank.n_faces for rank in rank_reads)),
            bounds=_bounds_of(patch_points),
            ranks=len(dirs) if decomposed else 0,
            mesh_in_time_dirs=_newer_time_mesh(case, region_name))
        report(1.0, 'Boundary read')
        return result
    except PolyMeshReadError as error:
        return _unsupported(error)
    except OSError as error:
        return Unsupported('unreadable', str(error), getattr(error, 'filename', None))
