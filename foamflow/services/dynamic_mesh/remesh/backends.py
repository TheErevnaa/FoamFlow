"""snappyHexMesh region backend for moving-body local remeshing.

``SnappyRegionBackend`` meshes the volume bounded by a closed, outward-oriented
surface (``RegionRebuildRequest.boundary``, from ``extract.region_boundary``)
with OpenFOAM v13 tools run in WSL: ``blockMesh`` (background box),
``snappyHexMesh -overwrite`` (castellate + snap, no layers) and ``checkMesh``.
No FoamMesh dependency.

Pipeline
--------
1. ``write_stl_files``: one ASCII STL per boundary patch (``<patch>.stl``,
   ``solid <patch>``) in ``<workdir>/constant/geometry/``. Facets keep the
   outward orientation of the boundary faces; coordinates are written with 17
   significant digits so shared edges coincide exactly.
2. ``system/blockMeshDict``: a box around the region, cells of size
   ``bg = default_background(...)`` (adjusted to a whole number of cells): the median target size, or
   its 95th percentile when the interface sizes spread 1.5x or more; origin shifted off the surface planes
   so a flat boundary does not sit exactly on a background cell face.
3. ``system/snappyHexMeshDict``: every patch is a ``triSurfaceMesh`` with a
   refinement level ``L = round(log2(bg / target size))`` (>= 0), so surface cells match the target size;
   the ``inner``/``outer`` interface faces are grouped by their own level (``split_interface_classes``,
   one geometry per size class, the other patches use their median); one ``insidePoint`` per
   disconnected part (``choose_inside_points``; several are written as ``insidePoints``).
4. ``blockMesh``, ``snappyHexMesh -overwrite``, standard ``checkMesh``. The gate
   is ``Mesh OK`` of the standard checkMesh, not ``-allGeometry`` (Phase 0 C).
5. The polyMesh is read with ``polymesh_io.read_polymesh``; snappy's patch
   names are mapped back to the request's patch names (see
   ``snappy_patch_name``); background-box patches must hold no faces.

Recovery strategies (``rebuild(request, strategy)``)
----------------------------------------------------
* 0: recorded settings (``request.settings``) over the defaults: snap
  tolerance 2.0, 30 solve iterations, ``nCellsBetweenLevels 1`` (2 until Phase 3: 1 gives 20-40 % fewer
  region cells and equal or better coverage on every Phase 3 interface), interface patches split by local
  size class (see ``split_interface_classes``), step edges refined ``featureExtraLevels`` 1. Explicit feature
  snapping (``surfaceFeatures``, see 1) is switched on automatically
  when the boundary has sharp edges (dihedral > 30 degrees or a junction of two
  patches) unless ``explicitFeatureSnap`` is recorded: without it box corners
  and edges round off by up to half a cell and the interface no longer matches
  the retained side (Phase 0 measurement in planning/remesh_p0/SNAPPY_BACKEND.md).
* 1: the ``inner``/``outer`` surfaces themselves one level finer (``interfaceLevels 1``), explicit feature
  snapping (``surfaceFeatures`` per patch STL, included angle 150 degrees; open edges, i.e. patch junctions,
  are features) with at least 25 feature-snap iterations. Helps graded and mixed interfaces; it lowers coverage
  on uniform ones, which strategy 0 already meets.
* 2: finer background cell (0.75 x), so every cell is smaller; refinement
  levels are recomputed against the finer background.
* 3: relaxed ``meshQualityControls`` (non-orthogonality 70 = checkMesh's own
  severe limit, twist, determinant, face weight, volume ratio and tet quality
  loosened) with 8 relax iterations. Never above what checkMesh accepts.
* >= 4: strategies 1, 2 and 3 together.

Recorded settings
-----------------
``request.settings`` (or its ``snappyHexMesh`` sub-dictionary) overrides the
defaults for keys it names. Accepted keys, snappy spellings and snake_case:
``nCellsBetweenLevels``, ``snapTolerance`` / ``tolerance``, ``nSolveIter``,
``nRelaxIter``, ``nSmoothPatch``, ``nFeatureSnapIter``, ``resolveFeatureAngle``,
``maxNonOrtho`` etc. (any ``meshQualityControls`` key by name; without one, ``maxNonOrtho`` is the
Acceptance non-orthogonality fail line minus 5 degrees and ``maxInternalSkewness`` the skewness fail line,
``quality.apply_fail_line_margin``),
``featureExtraLevels`` (0 = off), ``interfaceLevels`` (extra levels on the whole
``inner``/``outer`` surfaces), ``featureAngle``, ``backgroundCellSize``,
``timeout``. Strategy changes apply on top of them.

2D mode (automatic): when the request boundary has `empty` patches (a one-cell-thick case)
SnappyRegionBackend meshes a 3-cell thick slab in 3D (snappy cannot make 1-cell cells), then twod.extrude_slab
rebuilds the front-cap polygons as exactly one cell thick between the original planes with the
original empty patch names. See twod.py and planning/remesh_p0/TWO_D.md.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

from .contracts import (FailureClass, Generator, Patch, PolyMeshTopology,
                        RegionRebuildRequest, RegionRebuildResult)
from . import polymesh_io, quality, sizing, twod

DISTRO = 'OpenFOAM13Runtime'
OPENFOAM_BASHRC = '/opt/openfoam13/etc/bashrc'
GEOMETRY_DIR = os.path.join('constant', 'geometry')
DEFAULT_TIMEOUT = 1800.0

# Exit codes of the generated script.
RC_WORKDIR = 90
RC_BLOCKMESH = 11
RC_SNAPPY = 12
RC_FEATURES = 13
RC_TIMEOUT = 124


# --------------------------------------------------------------------------
# WSL runner
# --------------------------------------------------------------------------

@dataclass
class RunResult:
    returncode: int
    timed_out: bool = False
    output: str = ''


Runner = Callable[[str, str, float], RunResult]


def wsl_path(path: str) -> str:
    """Windows path -> /mnt/<drive>/... (paths already POSIX are returned unchanged)."""
    p = os.path.abspath(str(path)).replace('\\', '/') if re.match(r'^[A-Za-z]:', str(path)) else str(path)
    m = re.match(r'^([A-Za-z]):/(.*)$', p)
    if m:
        return '/mnt/' + m.group(1).lower() + '/' + m.group(2)
    if p.startswith('/'):
        return p
    raise ValueError(f'cannot map {path!r} into WSL')


def run_wsl(script_text: str, cwd: str, timeout: float = DEFAULT_TIMEOUT, name: str = 'run') -> RunResult:
    """Write ``script_text`` to ``<cwd>/<name>.sh`` and run it as ``foamuser`` in the OpenFOAM13 distro.

    The script is a file (never ``bash -c``) so ``$VARS`` are not expanded by
    Windows. ``timeout`` (seconds) bounds the whole call.
    """
    os.makedirs(cwd, exist_ok=True)
    script = os.path.join(cwd, name + '.sh')
    with open(script, 'w', newline='\n') as fh:
        fh.write(script_text)
    env = dict(os.environ, MSYS_NO_PATHCONV='1')
    try:
        r = subprocess.run(['wsl', '-d', _machine()[0], '-u', _machine()[1], 'bash', wsl_path(script)],
                           capture_output=True, text=True, timeout=timeout, env=env,
                           encoding='utf-8', errors='replace', **no_window_kwargs())
    except subprocess.TimeoutExpired as e:
        out = e.stdout if isinstance(e.stdout, str) else ''
        return RunResult(returncode=RC_TIMEOUT, timed_out=True, output=out or '')
    except OSError as e:                                   # wsl.exe missing
        return RunResult(returncode=127, output=str(e))
    return RunResult(returncode=r.returncode, output=(r.stdout or '') + (r.stderr or ''))


def wsl_available() -> bool:
    try:
        r = subprocess.run(['wsl', '-d', _machine()[0], '-u', _machine()[1], *_machine_test()],
                           capture_output=True, timeout=60, **no_window_kwargs())
        return r.returncode == 0
    except Exception:
        return False


# --------------------------------------------------------------------------
# Surface helpers
# --------------------------------------------------------------------------

def _patch_of_face(boundary: PolyMeshTopology) -> np.ndarray:
    """Patch index (into boundary.patches) of every face."""
    out = np.full(len(boundary.faces), -1, dtype=np.int64)
    for i, p in enumerate(boundary.patches):
        out[p.startFace:p.startFace + p.nFaces] = i
    return out


def triangulate_surface(boundary: PolyMeshTopology):
    """Triangles of the boundary surface keeping orientation.

    Returns ``(tri_ids (T,3) point ids or -1, tri_pts (T,3,3), face_of_tri (T,))``.
    Triangles and quads use existing points (a quad is cut along its shorter
    diagonal); larger polygons are fanned about their mean point, which gets a
    synthetic coordinate and id -1.
    """
    pts = boundary.points
    ids, tris, face_of = [], [], []
    for fi, f in enumerate(boundary.faces):
        f = np.asarray(f, dtype=np.int64)
        n = f.size
        if n == 3:
            ids.append(f)
            tris.append(pts[f])
            face_of.append(fi)
        elif n == 4:
            d02 = np.linalg.norm(pts[f[0]] - pts[f[2]])
            d13 = np.linalg.norm(pts[f[1]] - pts[f[3]])
            split = ((0, 1, 2), (0, 2, 3)) if d02 <= d13 else ((0, 1, 3), (1, 2, 3))
            for a, b, c in split:
                t = f[[a, b, c]]
                ids.append(t)
                tris.append(pts[t])
                face_of.append(fi)
        elif n > 4:
            c0 = pts[f].mean(axis=0)
            for k in range(n):
                t = np.array([f[k], f[(k + 1) % n], -1], dtype=np.int64)
                ids.append(t)
                tris.append(np.vstack([pts[f[k]], pts[f[(k + 1) % n]], c0]))
                face_of.append(fi)
    if not tris:
        return (np.zeros((0, 3), dtype=np.int64), np.zeros((0, 3, 3)), np.zeros(0, dtype=np.int64))
    return np.array(ids, dtype=np.int64), np.array(tris), np.array(face_of, dtype=np.int64)


def open_edge_count(boundary: PolyMeshTopology) -> int:
    """Number of edges that are not used exactly once in each direction (0 for a closed oriented surface)."""
    directed = {}
    for f in boundary.faces:
        n = len(f)
        for k in range(n):
            e = (int(f[k]), int(f[(k + 1) % n]))
            directed[e] = directed.get(e, 0) + 1
    bad = 0
    for (a, b), c in directed.items():
        if c != 1 or directed.get((b, a), 0) != 1:
            bad += 1
    return bad


def write_stl_files(boundary: PolyMeshTopology, directory: str) -> list:
    """One ASCII STL per patch in ``directory``; returns ``[(patch name, path)]``.

    Each file holds a single ``solid <patch name>``. Empty patches are skipped.
    """
    os.makedirs(directory, exist_ok=True)
    _, tri_pts, face_of = triangulate_surface(boundary)
    pidx = _patch_of_face(boundary)[face_of] if face_of.size else np.zeros(0, dtype=np.int64)
    written = []
    for i, p in enumerate(boundary.patches):
        sel = np.nonzero(pidx == i)[0]
        if sel.size == 0:
            continue
        T = tri_pts[sel]
        nrm = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
        ln = np.linalg.norm(nrm, axis=1)
        nrm = nrm / np.where(ln > 0, ln, 1.0)[:, None]
        lines = [f'solid {p.name}']
        for t, nv in zip(T, nrm):
            lines.append(f'  facet normal {nv[0]:.17g} {nv[1]:.17g} {nv[2]:.17g}')
            lines.append('    outer loop')
            for v in t:
                lines.append(f'      vertex {v[0]:.17g} {v[1]:.17g} {v[2]:.17g}')
            lines.append('    endloop')
            lines.append('  endfacet')
        lines.append(f'endsolid {p.name}')
        path = os.path.join(directory, f'{p.name}.stl')
        with open(path, 'w', newline='\n') as fh:
            fh.write('\n'.join(lines) + '\n')
        written.append((p.name, path))
    return written


def read_stl_solids(path: str):
    """Parse an ASCII STL: ``[(solid name, (T,3,3) array)]`` (used by tests)."""
    solids, cur, name, verts = [], None, None, []
    with open(path) as fh:
        for line in fh:
            w = line.split()
            if not w:
                continue
            if w[0] == 'solid':
                name, verts = ' '.join(w[1:]), []
            elif w[0] == 'vertex':
                verts.append([float(x) for x in w[1:4]])
            elif w[0] == 'endsolid':
                solids.append((name, np.array(verts).reshape(-1, 3, 3)))
    return solids


def _ray_inside(points, tri_pts, direction):
    """Parity of ray crossings (Moller-Trumbore) for each point along ``direction``."""
    d = np.asarray(direction, dtype=float)
    d = d / np.linalg.norm(d)
    v0, v1, v2 = tri_pts[:, 0], tri_pts[:, 1], tri_pts[:, 2]
    e1, e2 = v1 - v0, v2 - v0
    h = np.cross(d, e2)
    a = np.einsum('ij,ij->i', e1, h)
    ok = np.abs(a) > 1e-14 * (np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1) + 1e-300)
    inv = np.zeros_like(a)
    inv[ok] = 1.0 / a[ok]
    out = np.zeros(len(points), dtype=bool)
    for k, p in enumerate(points):
        s = p - v0
        u = inv * np.einsum('ij,ij->i', s, h)
        q = np.cross(s, e1)
        v = inv * (q @ d)
        t = inv * np.einsum('ij,ij->i', e2, q)
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)
        out[k] = (int(hit.sum()) % 2) == 1
    return out


_RAYS = ((0.5773, 0.3421, 0.7396), (-0.2903, 0.8151, 0.5021), (0.1747, -0.4429, 0.8801))


def points_inside(points, tri_pts) -> np.ndarray:
    """Majority vote of three oblique rays: is each point inside the closed surface?"""
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    votes = sum(_ray_inside(points, tri_pts, r).astype(int) for r in _RAYS)
    return votes >= 2


def choose_inside_point(boundary: PolyMeshTopology, target_size, max_candidates: int = 48):
    """A point strictly inside the closed ``boundary`` surface, away from it.

    Candidates sit ``f * h`` inward (against the outward normal) of boundary
    face centres, ``h`` the target cell size there and ``f`` in (0.5, 1, 0.25).
    Candidates are verified by ray parity against the whole surface; of those
    inside, the one furthest from the surface (distance to the nearest facet
    vertex or centroid) wins. Works for concave regions. Raises ValueError when
    no candidate is inside.
    """
    from scipy.spatial import cKDTree
    ids, tri_pts, face_of = triangulate_surface(boundary)
    if tri_pts.shape[0] == 0:
        raise ValueError('empty boundary surface')
    n_faces = len(boundary.faces)
    h = np.asarray(target_size, dtype=float)
    if h.shape[0] != n_faces:
        raise ValueError('target_cell_size must have one entry per boundary face')
    # facet normals and per-face area-weighted centres from the triangles
    nv = np.cross(tri_pts[:, 1] - tri_pts[:, 0], tri_pts[:, 2] - tri_pts[:, 0])
    area = 0.5 * np.linalg.norm(nv, axis=1)
    centroid = tri_pts.mean(axis=1)
    sf = np.zeros((n_faces, 3))
    cf = np.zeros((n_faces, 3))
    af = np.zeros(n_faces)
    np.add.at(sf, face_of, 0.5 * nv)
    np.add.at(cf, face_of, centroid * area[:, None])
    np.add.at(af, face_of, area)
    cf = cf / np.where(af > 0, af, 1.0)[:, None]
    nrm = sf / np.where(np.linalg.norm(sf, axis=1) > 0, np.linalg.norm(sf, axis=1), 1.0)[:, None]
    order = np.argsort(-af)                                  # larger faces first, stable
    pick = order[np.unique(np.linspace(0, n_faces - 1, min(max_candidates, n_faces)).astype(int))]
    tree = cKDTree(np.vstack([centroid, boundary.points]))
    best, best_clear = None, -1.0
    for frac in (0.5, 1.0, 0.25):
        cand = cf[pick] - nrm[pick] * (frac * h[pick])[:, None]
        inside = points_inside(cand, tri_pts)
        if inside.any():
            c = cand[inside]
            clear, _ = tree.query(c)
            k = int(np.argmax(clear))
            if clear[k] > best_clear:
                best, best_clear = c[k], float(clear[k])
        if best is not None:
            break
    if best is None:
        raise ValueError('no interior point found: the boundary is probably not closed/outward')
    jitter = 1e-3 * float(np.median(h)) * np.array([0.311, 0.173, 0.239])
    for cand in (best + jitter, best):
        if points_inside(cand, tri_pts)[0]:
            return cand
    return best


def cell_components(mesh: PolyMeshTopology) -> int:
    """Number of face-connected groups of cells."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    n = mesh.nCells
    nb = np.asarray(mesh.neighbour, dtype=np.int64)
    ow = np.asarray(mesh.owner, dtype=np.int64)[:len(nb)]
    a = coo_matrix((np.ones(len(nb)), (ow, nb)), shape=(n, n))
    return int(connected_components(a, directed=False)[0])


def surface_shells(boundary: PolyMeshTopology) -> list:
    """Connected shells of a closed surface: ``[(face ids, signed volume)]``.

    A positive volume is a shell whose outward normals enclose its volume (an outer boundary of the region);
    a negative one encloses a hole (a body surface, normals pointing into the hole).
    """
    n = len(boundary.faces)
    parent = np.arange(n)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first = {}
    for fi, f in enumerate(boundary.faces):
        k = len(f)
        for j in range(k):
            a, b = int(f[j]), int(f[(j + 1) % k])
            e = (a, b) if a < b else (b, a)
            if e in first:
                ra, rb = find(first[e]), find(fi)
                if ra != rb:
                    parent[ra] = rb
            else:
                first[e] = fi
    roots = np.array([find(i) for i in range(n)])
    _, tri_pts, face_of = triangulate_surface(boundary)
    vol = 0.5 * np.einsum('ij,ij->i', tri_pts[:, 0], np.cross(tri_pts[:, 1], tri_pts[:, 2])) / 3.0
    out = []
    for r in np.unique(roots):
        ids = np.nonzero(roots == r)[0]
        out.append((ids, float(vol[np.isin(face_of, ids)].sum())))
    return out


def choose_inside_points(boundary: PolyMeshTopology, target_size, max_candidates: int = 48) -> list:
    """One inside point per connected part of the region the closed ``boundary`` encloses.

    A region is a positive (outer) shell with the negative shells (holes) inside it; shells that enclose no
    outer shell are refused. Several outer shells (a window around each of several bodies) give several points,
    which snappyHexMesh v13 takes as ``insidePoints``. A single part gives exactly ``choose_inside_point``.
    """
    shells = surface_shells(boundary)
    outer = [s for s in shells if s[1] > 0]
    holes = [s for s in shells if s[1] <= 0]
    if len(outer) <= 1:
        return [choose_inside_point(boundary, target_size, max_candidates)]
    h = np.asarray(target_size, dtype=float)
    _, tri_pts, face_of = triangulate_surface(boundary)
    groups = [[ids] for ids, _ in outer]
    for ids, _ in holes:
        probe = boundary.points[np.asarray(boundary.faces[int(ids[0])], dtype=np.int64)].mean(axis=0)[None, :]
        best, best_vol = None, np.inf
        for k, (oids, ovol) in enumerate(outer):
            if ovol < best_vol and points_inside(probe, tri_pts[np.isin(face_of, oids)])[0]:
                best, best_vol = k, ovol
        if best is None:
            raise ValueError('a hole shell lies outside every outer shell of the region boundary')
        groups[best].append(ids)
    points = []
    for g in groups:
        sel = np.sort(np.concatenate(g))
        sub = PolyMeshTopology(points=boundary.points, faces=[boundary.faces[i] for i in sel],
                               owner=np.zeros(0, dtype=np.int64), neighbour=np.zeros(0, dtype=np.int64),
                               patches=[Patch('all', 'patch', 0, len(sel))])
        points.append(choose_inside_point(sub, h[sel], max_candidates))
    return points


# --------------------------------------------------------------------------
# Settings and strategies
# --------------------------------------------------------------------------

@dataclass
class SnappyParams:
    nCellsBetweenLevels: int = 1
    tolerance: float = 2.0
    nSolveIter: int = 30
    nRelaxIter: int = 5
    nSmoothPatch: int = 3
    nFeatureSnapIter: int = 10
    resolveFeatureAngle: float = 30.0
    explicitFeatureSnap: Optional[bool] = None   # None = automatic: on when the boundary has sharp edges
    featureAngle: float = 150.0          # includedAngle for surfaceFeatures
    interface_levels: int = 0            # extra refinement levels on the inner/outer interface patches
    # 3dshrink: interfaces whose coverage failed (setting ``strategyInterfaces``, "outer" or "inner,outer"): backend
    # strategy 1 then refines only these one level, not both whole interfaces (t2-box.L.oscillate: the outer corner
    # alone failed, strategy 1 rebuilt a 1184-cell window as 1920 cells, refining the outer interface alone gives 1447)
    strategy_interfaces: str = ''
    interface_levels_by_patch: dict = field(default_factory=dict)
    feature_extra_levels: int = 1        # extra levels on the feature edges of the inner/outer patches (stepped interfaces)
    # WP2.3: False (today) refines a cell-wide band along the whole stepped interface by feature_extra_levels; True
    # refines only the stair corners, convex and concave (corner_refine.py), by the same number of levels
    interface_corners_only: bool = False
    interface_corner_kinds: str = 'convex,concave'    # which corners (not a GUI setting; the experiments' knob)
    interface_corner_half: float = 1.5                # box half-width in cells of the corner's level
    interface_corner_angle: float = 30.0              # FA-A76-11: an interface edge turning more than this is a corner
    size_classes: bool = True            # refine each part of an interface at its own local size (graded / mixed interfaces)
    bg_factor: float = 1.0               # multiplies the background cell size
    background_cell_size: Optional[float] = None
    quality: dict = field(default_factory=dict)
    timeout: float = DEFAULT_TIMEOUT
    # acceptance of the rebuilt mesh (the driver's ValidationThresholds, via ``qualityLimits``); the defaults are
    # checkMesh's own limits, so nothing changes unless a caller passes others
    limit_non_orthogonality: float = 70.0
    limit_skewness: float = 4.0
    # S1: cells of the old window finer than the background become interior refinement regions (remesh/sizing.py)
    keep_interior_refinement: bool = True
    interior_box_cap: int = 32           # at most this many boxes per refinement level
    # the cells the interior boxes add (estimated, in 2D over the slab's layers) stay within this x (old window cells x
    # the slab layers at the base level); the highest levels are coarsened or dropped first. 0 = no budget.
    interior_cell_budget_factor: float = 3.0
    interior_budget_3d: float = 1.0      # FA-A76-11: 3D cap of the factor above (INTERIOR_BUDGET_3D)
    # total-cell allowance for the boxes (sizing.interior_allowance, set from max_total_cells by the steps); 0 = none
    interior_cell_cap: float = 0.0
    # no interior box finer than the finest interface / surface level + this many levels (None = no such cap). V1
    # (layered cylinder, 2D): original cells of 5 levels above the inner interface's 2 made snappy fail checkMesh
    # (non-orthogonality 129, inverted pyramids); +2 (cells of 4 levels) meshed in 47 s, +1 in 29 s.
    interior_level_headroom: Optional[int] = 2
    # C1: snappy ``gapLevelIncrement`` on every surface: a cell cut by two surfaces (a gap narrower than the cell) is
    # refined this many levels beyond the surfaces' own level; 0 = off. The steps layer sets 1 for a narrow gap.
    gap_level_increment: int = 0
    # WP2.4: a rebuilt region checkMesh rejects on non-orthogonality or skewness (or a face pyramid) gets its interior
    # points smoothed (remesh/quality.py) and is checked again before the attempt fails. It only
    # turns a candidate that would be thrown away into one that is checked. A user setting (remeshDict postSnapSmoothing).
    post_snap_smoothing: bool = True
    # 2D: interior cap points are moved to cure faces above this skewness (0 = skewness not looked at; checkMesh limit 4)
    smooth_skew: float = 3.0
    checkmesh_timeout: float = 600.0     # FA-A76-10: the backend's own checkMesh runs
    min_cell_volume_fraction: float = 1e-3   # FA-A76-13: the 3D sliver gate (MIN_CELL_VOLUME_FRACTION)
    layer_controls: dict = field(default_factory=dict)   # FA-A76-11: addLayersControls entries over LAYER_CONTROL_DEFAULTS


DEFAULT_QUALITY = {
    'maxNonOrtho': 65, 'maxBoundarySkewness': 20, 'maxInternalSkewness': 4, 'maxConcave': 80,
    'minVol': 1e-13, 'minTetQuality': 1e-15, 'minArea': -1, 'minTwist': 0.02,
    'minDeterminant': 0.001, 'minFaceWeight': 0.05, 'minVolRatio': 0.01, 'minTriangleTwist': -1,
    'nSmoothScale': 4, 'errorReduction': 0.75,
}
RELAXED_QUALITY = {
    'maxNonOrtho': 70, 'minTwist': 0.005, 'minDeterminant': 0.0001, 'minFaceWeight': 0.02,
    'minVolRatio': 0.005, 'minTetQuality': 1e-30,
}

_ALIASES = {
    'snapTolerance': 'tolerance', 'snap_tolerance': 'tolerance', 'tolerance': 'tolerance',
    'nSolveIter': 'nSolveIter', 'n_solve_iter': 'nSolveIter', 'snap_n_solve_iter': 'nSolveIter',
    'nRelaxIter': 'nRelaxIter', 'n_relax_iter': 'nRelaxIter',
    'nSmoothPatch': 'nSmoothPatch', 'n_smooth_patch': 'nSmoothPatch',
    'nFeatureSnapIter': 'nFeatureSnapIter', 'n_feature_snap_iter': 'nFeatureSnapIter',
    'nCellsBetweenLevels': 'nCellsBetweenLevels', 'n_cells_between_levels': 'nCellsBetweenLevels',
    'resolveFeatureAngle': 'resolveFeatureAngle', 'resolve_feature_angle': 'resolveFeatureAngle',
    'explicitFeatureSnap': 'explicitFeatureSnap', 'explicit_feature_snap': 'explicitFeatureSnap',
    'interfaceLevels': 'interface_levels', 'interface_levels': 'interface_levels',
    'strategyInterfaces': 'strategy_interfaces',
    'featureExtraLevels': 'feature_extra_levels', 'feature_extra_levels': 'feature_extra_levels',
    'interfaceCornersOnly': 'interface_corners_only', 'interface_corners_only': 'interface_corners_only',
    'featureAngle': 'featureAngle', 'feature_angle': 'featureAngle',
    'interfaceSizeClasses': 'size_classes', 'size_classes': 'size_classes',
    'backgroundCellSize': 'background_cell_size', 'background_cell_size': 'background_cell_size',
    'timeout': 'timeout',
    'keepInteriorRefinement': 'keep_interior_refinement', 'keep_interior_refinement': 'keep_interior_refinement',
    'postSnapSmoothing': 'post_snap_smoothing', 'post_snap_smoothing': 'post_snap_smoothing',
    'smoothSkew': 'smooth_skew', 'smooth_skew': 'smooth_skew',
    'interiorBoxCap': 'interior_box_cap', 'interior_box_cap': 'interior_box_cap',
    'interiorCellBudgetFactor': 'interior_cell_budget_factor',
    'interiorLevelHeadroom': 'interior_level_headroom', 'interior_level_headroom': 'interior_level_headroom',
    'interior_cell_budget_factor': 'interior_cell_budget_factor',
    'interiorCellCap': 'interior_cell_cap', 'interior_cell_cap': 'interior_cell_cap',
    'gapLevelIncrement': 'gap_level_increment', 'gap_level_increment': 'gap_level_increment',
    # FA-A76-10, -11, -13 (the Advanced group of the remeshing panel)
    'interface_corner_kinds': 'interface_corner_kinds', 'interfaceCornerKinds': 'interface_corner_kinds',
    'interface_corner_half': 'interface_corner_half', 'interfaceCornerHalf': 'interface_corner_half',
    'interface_corner_angle': 'interface_corner_angle', 'interfaceCornerAngle': 'interface_corner_angle',
    'interior_budget_3d': 'interior_budget_3d', 'interiorBudget3d': 'interior_budget_3d',
    'checkmesh_timeout': 'checkmesh_timeout', 'checkmeshTimeout': 'checkmesh_timeout',
    'min_cell_volume_fraction': 'min_cell_volume_fraction', 'minCellVolumeFraction': 'min_cell_volume_fraction',
}
_INT_FIELDS = {'interface_levels', 'feature_extra_levels', 'nCellsBetweenLevels', 'nSolveIter', 'nRelaxIter', 'nSmoothPatch', 'nFeatureSnapIter',
               'interior_box_cap', 'gap_level_increment', 'interior_level_headroom'}


def params_from_settings(settings: Optional[dict]) -> SnappyParams:
    """Defaults overridden by the recorded settings where keys match."""
    p = SnappyParams()
    s = dict(settings or {})
    sub = s.get('snappyHexMesh')
    if isinstance(sub, dict):
        s = {**s, **sub}
    for key, val in s.items():
        if key in _ALIASES and val is not None and not isinstance(val, dict):
            name = _ALIASES[key]
            if name in _INT_FIELDS:
                val = int(val)
            elif name in ('strategy_interfaces', 'interface_corner_kinds'):
                val = str(val)
            elif name in ('explicitFeatureSnap', 'interface_corners_only', 'size_classes', 'keep_interior_refinement', 'post_snap_smoothing'):
                val = bool(val)
            else:
                val = float(val)
            setattr(p, name, val)
        elif key in DEFAULT_QUALITY and isinstance(val, (int, float)):
            p.quality[key] = val
    ql = s.get('qualityLimits')
    if isinstance(ql, dict):
        if ql.get('maxNonOrthogonality') is not None:
            p.limit_non_orthogonality = float(ql['maxNonOrthogonality'])
        if ql.get('maxSkewness') is not None:
            p.limit_skewness = float(ql['maxSkewness'])
    mq = s.get('meshQualityControls')
    if isinstance(mq, dict):
        for key, val in mq.items():
            if key in DEFAULT_QUALITY and isinstance(val, (int, float)):
                p.quality[key] = val
    lc = s.get('layerControls')
    if isinstance(lc, dict):
        p.layer_controls = {k: v for k, v in lc.items() if k in LAYER_CONTROL_DEFAULTS and isinstance(v, (int, float))}
    return p


def mesh_accepted(chk_text: str, metrics: dict, params: SnappyParams):
    """``(ok, reason)``: is the checkMesh result acceptable under the limits of ``params``?

    With the default limits (70 degrees, skewness 4) this is exactly "Mesh OK". Tighter limits also reject a
    mesh checkMesh passes. Looser ones accept a mesh checkMesh fails only because of non-orthogonality or
    skewness (every failed check is one of the two and its value is within the limit).
    """
    no, sk = metrics.get('max_non_orthogonality'), metrics.get('max_skewness')
    if no is not None and no > params.limit_non_orthogonality:
        return False, f'max non-orthogonality {no:g} above {params.limit_non_orthogonality:g}'
    if sk is not None and sk > params.limit_skewness:
        return False, f'max skewness {sk:g} above {params.limit_skewness:g}'
    if metrics.get('mesh_ok'):
        return True, ''
    if params.limit_non_orthogonality <= 70.0 and params.limit_skewness <= 4.0:
        return False, 'checkMesh did not report Mesh OK'
    m = re.search(r'Failed\s+(\d+)\s+mesh checks', chk_text)
    flagged = len(re.findall(r'\*\*\*Max skewness', chk_text)) + len(
        re.findall(r'\*\*\*Number of severely non-orthogonal', chk_text))
    if m and int(m.group(1)) == flagged > 0:
        return True, ''
    return False, 'checkMesh did not report Mesh OK'


def apply_strategy(params: SnappyParams, strategy: int) -> SnappyParams:
    """Return a copy of ``params`` altered for recovery strategy ``strategy`` (module docstring)."""
    q = SnappyParams(**{**params.__dict__, 'quality': dict(params.quality),
                        'interface_levels_by_patch': dict(params.interface_levels_by_patch)})
    use = {1, 2, 3} if strategy >= 4 else ({strategy} if strategy in (1, 2, 3) else set())
    if 1 in use:
        # whole interface surfaces one level finer, with explicit feature snapping (more snap iterations alone
        # never improved coverage and broke checkMesh skewness; see planning/remesh_p0/PHASE3_INTERFACES.md)
        q.nFeatureSnapIter = max(q.nFeatureSnapIter, 25)
        q.explicitFeatureSnap = True
        only = [n for n in (s.strip() for s in q.strategy_interfaces.split(',')) if n in INTERFACE_PATCHES]
        if only:
            for n in only:
                q.interface_levels_by_patch[n] = max(q.interface_levels_by_patch.get(n, 0), 1)
        else:
            q.interface_levels = max(q.interface_levels, 1)
    if 2 in use:
        q.bg_factor = 0.75
    if 3 in use:
        q.nRelaxIter = max(q.nRelaxIter, 8)
        for k, v in RELAXED_QUALITY.items():
            # FA-A76-5: the relaxed maxNonOrtho never goes over the Acceptance fail line (70 by default)
            q.quality[k] = min(max(v, q.quality.get(k, v)), q.limit_non_orthogonality) if k == 'maxNonOrtho' else v
    return q


# --------------------------------------------------------------------------
# Dictionary generation
# --------------------------------------------------------------------------

_HDR = 'FoamFile\n{\n    version 2.0;\n    format ascii;\n    class dictionary;\n    object %s;\n}\n\n'


INTERFACE_PATCHES = ('inner', 'outer')


def _extra(interface_extra, name: str) -> int:
    """Extra levels for patch ``name``: ``interface_extra`` is one number for both interface patches, or a dict by name."""
    if isinstance(interface_extra, dict):
        return max(0, int(interface_extra.get(name, 0)))
    return max(0, int(interface_extra)) if name in INTERFACE_PATCHES else 0


def patch_levels(boundary: PolyMeshTopology, target_size, bg: float, interface_extra=0) -> dict:
    """Refinement level per patch name: round(log2(bg / median target size)), >= 0.

    ``interface_extra`` levels are added on the ``inner``/``outer`` interface patches (a number for both, or a
    dict ``{patch name: levels}``).
    """
    h = np.asarray(target_size, dtype=float)
    out = {}
    for p in boundary.patches:
        if p.nFaces == 0:
            continue
        t = float(np.median(h[p.startFace:p.startFace + p.nFaces]))
        out[p.name] = max(0, int(round(math.log2(bg / t)))) if t > 0 else 0
        if p.name in INTERFACE_PATCHES:
            out[p.name] += _extra(interface_extra, p.name)
    return out


CLASS_SEP = '__c'          # an interface patch split by local size: "<patch>__c<level>"


LATTICE_TOL = 0.05         # a vertex is on the interface lattice within this fraction of its spacing (the stairs
                           # carry snappy smoothing and written-precision noise of 1-2 % of a cell)
LATTICE_MIN_SHARE = 0.9    # ... and the lattice is used when this share of the inner interface vertices is on it
MIN_CELL_VOLUME_FRACTION = 1e-3   # 3D: a region cell below this fraction of (smallest target size)^3 is a sliver
                                  # (B03 slivers 2.4e-4; the phase 3 mixed-size interface at strategy 1, 2.6e-3)


def interface_lattice(boundary: PolyMeshTopology, target_size, reference: Optional[PolyMeshTopology] = None,
                      patch: str = 'inner', tol: float = LATTICE_TOL):
    """``(spacing, origin (3,))`` of the Cartesian lattice the ``inner`` interface vertices sit on, or None.

    The protected zone around a body is a set of the original snappy mesh's cells moved rigidly with it, so its
    interface is a staircase of axis-aligned faces on that mesh's (translated) refinement lattice. Snapping a
    background lattice of another phase onto the stairs leaves sliver cells at every step (D21: B03 cells 135x
    smaller than any original cell, the solver diverged) and rounds the corners (coverage 0.973). Read from the
    retained side (``reference``) when the request has it. None when fewer than ``LATTICE_MIN_SHARE`` of the
    vertices are on one lattice (a rotated body, a snapped interface): the default background is used then.
    """
    src, h = boundary, np.asarray(target_size, dtype=float)
    if reference is not None and any(p.name == patch and p.nFaces for p in reference.patches):
        src = reference
    p = next((q for q in src.patches if q.name == patch and q.nFaces), None)
    if p is None:
        return None
    faces = src.faces[p.startFace:p.startFace + p.nFaces]
    ids = np.unique(np.concatenate(faces))
    x = src.points[ids]
    # axis-aligned edges: their lengths are the lattice spacing (or multiples / halves at level changes)
    lens = []
    for f in faces:
        e = src.points[np.roll(f, -1)] - src.points[f]
        a = np.abs(e)
        m = a.max(axis=1)
        ok = (m > 0) & (np.sort(a, axis=1)[:, 1] <= tol * m)
        lens.append(m[ok])
    lens = np.concatenate(lens) if lens else np.zeros(0)
    if lens.size < 4:
        return None
    lo = np.percentile(lens, 10)
    s = float(np.median(lens[(lens > 0.7 * lo) & (lens < 1.3 * lo)]))
    if not s > 0:
        return None
    # the stair faces lie on lattice planes: cluster each axis's coordinates into planes, then fit plane = a_k + s n
    # over all three axes (a spacing read from edge lengths alone is off by the smoothing, ~1 %, and that error
    # walks the residue half a cell across a zone 40 cells wide)
    rows, rhs, sol = [], [], None
    for _ in range(2):
        rows, rhs = [], []
        for k in range(3):
            v = np.sort(x[:, k])
            cut = np.flatnonzero(np.diff(v) > 0.3 * s) + 1
            planes = [float(np.median(c)) for c in np.split(v, cut) if c.size >= 3]
            if len(planes) < 2:
                continue
            n = np.round((np.asarray(planes) - planes[0]) / s)
            rows += [(k, ni) for ni in n]
            rhs += planes
        if len(rhs) < 4:
            return None
        A = np.zeros((len(rhs), 4))
        for i, (k, ni) in enumerate(rows):
            A[i, k] = 1.0
            A[i, 3] = ni
        sol = np.linalg.lstsq(A, np.asarray(rhs), rcond=None)[0]
        s = float(sol[3])
        if not s > 0:
            return None
    origin = np.mod(sol[:3], s)
    on = np.ones(len(x), dtype=bool)
    for k in range(3):
        d = (x[:, k] - origin[k]) / s
        on &= np.abs(d - np.round(d)) <= tol
    if on.mean() < LATTICE_MIN_SHARE:
        return None
    return s, origin


ESCALATION_BEYOND_SETTING = 1   # the coverage escalation may go this many levels past feature_extra_levels on an interface that
                                # still fails (t3-box.plain.exit event 4: a 12-triangle outer interface at the domain corner,
                                # coverage 0.943 at 1 level, 1.000 at 2 for 112 more cells)
INTERIOR_BUDGET_3D = 1.0    # 3D: the old window's fine interior may add at most as many cells as the old window held
                            # (t3-box.plain.translate event 2: factor 3 gave 27,103 cells for a 6,265 cell window; its boxes
                            # estimate 17,336 cells for 1,703 fine cells, the rest of the budget was overshoot)
LATTICE_CANDIDATES = (('inner', 0.15), ('outer', 0.05))     # (interface patch, vertex tolerance in cells) tried in this order


def interface_lattices(boundary: PolyMeshTopology, target_size, reference: Optional[PolyMeshTopology] = None) -> list:
    """``[(patch name, lattice), ...]``: the interface patches of ``LATTICE_CANDIDATES`` that sit on a Cartesian lattice.

    A 3D rebuild aligns its background to one of them (``SnappyRegionBackend._rebuild_3d`` tries them in order and
    keeps the one the rebuilt interfaces cover best). The ``inner`` interface is the moved body zone: aligned to it,
    the finest stairs are reproduced exactly and the coarse ``outer`` stairs are off by at most half an inner cell,
    a few percent of an outer cell (t3-two approach-g2 event 1: 13,883 cells, coverage 1.000 on both interfaces, no
    feature levels; aligned to the outer lattice, 32,828 cells). Its smoothing noise needs the wider tolerance (0.15:
    the zone beside a wall layer stack is smoothed harder, 87.5 % of its vertices within 0.1 cell and 95.1 % within 0.15 -
    t3-wall.L.pass-g2 event 1 read no lattice at 0.1 and rebuilt 49,215 cells; aligned, 11,440 with coverage 1.000). When
    the inner stairs are not one lattice (t3-box.L.exit, two size classes) the ``outer`` lattice is the other
    candidate; its stairs are the retained mesh's faces and read cleanly at the strict tolerance.
    """
    out = []
    for name, tol in LATTICE_CANDIDATES:
        lat = interface_lattice(boundary, target_size, reference, name, tol)
        if lat is not None:
            out.append((name, lat))
    return out


def aligned_background(bg: float, lattice, factor: float = 1.0) -> float:
    """The background cell size nearest ``bg / factor`` that is the lattice spacing times a power of two (never
    finer than the spacing), one power finer when the strategy asks for a finer background (``factor`` < 1:
    rounding ``0.75 x`` to the nearest power would give the same cell back)."""
    s = lattice[0]
    k = max(0, int(round(math.log2(bg / factor / s))))
    return s * 2.0 ** (k - 1 if factor < 1.0 else k)


def _weighted_percentile(values: np.ndarray, weights: np.ndarray, q) -> np.ndarray:
    """Percentiles ``q`` (0..100) of ``values`` where each value counts ``weights`` (the step function of the
    weighted empirical distribution; equal weights give the lower-interpolated plain percentile)."""
    order = np.argsort(values, kind='stable')
    v, w = values[order], np.asarray(weights, dtype=float)[order]
    cum = np.cumsum(w) / w.sum()
    idx = np.minimum(np.searchsorted(cum, np.asarray(q, dtype=float) / 100.0, side='left'), v.size - 1)
    return v[idx]


def default_background(boundary: PolyMeshTopology, target_size, area_weighted: Optional[bool] = None) -> float:
    """Background cell size: the median target size, or the coarse end of a graded / mixed interface.

    When the interface target sizes spread by 1.5x or more (5th to 95th percentile) the 95th percentile is
    used, so the coarsest part of the interface sits on the background and finer parts get their own level
    (``split_interface_classes``). A uniform interface keeps the median of all faces, as before: the
    background lattice phase moves snapped corners (a circle's stair corners changed coverage from 0.997 to
    0.981 with a 5 % different background cell).

    3D (``area_weighted``; None = on when the boundary is not a 2D slab): a face count says little about how much
    surface (and so volume) sits at a size. A fine body surface of 7320 faces and a coarse outer interface of 100
    faces read as uniform by count (median = the fine size), so the background lattice over the whole window box was
    built at the fine size: 342 170 cells where the window had 19 082 (t3-box translate, event 2). The percentiles
    are therefore also taken weighted by face area, and the larger of the two readings wins. A boundary whose count
    reading already shows a spread keeps its value unless the area reading is coarser.
    """
    h = np.asarray(target_size, dtype=float)
    ids = [np.arange(p.startFace, p.startFace + p.nFaces) for p in boundary.patches
           if p.nFaces and p.name in INTERFACE_PATCHES]
    if area_weighted is None:
        try:
            area_weighted = twod.detect_plane(boundary) is None
        except twod.TwoDError:
            area_weighted = False
    out = float(np.median(h))
    if ids:
        sel = np.concatenate(ids)
        hi = h[sel]
        q5, q95 = np.percentile(hi, [5, 95])
        if q95 >= 1.5 * q5:
            out = float(q95)
        elif area_weighted:
            area = face_sizes(boundary)[sel] ** 2
            if np.all(area > 0):
                a5, a95 = _weighted_percentile(hi, area, [5, 95])
                if a95 >= 1.5 * a5:
                    out = float(a95)
    return out


def background_size(boundary: PolyMeshTopology, target_size, params: SnappyParams,
                    area_weighted: Optional[bool] = None) -> float:
    """The background cell size of a request: recorded, else ``default_background``, times the strategy factor."""
    return float((params.background_cell_size or default_background(boundary, target_size, area_weighted))
                 * params.bg_factor)


CAP_OVERSHOOT = 1.0        # 2D slab: lateral surfaces reach this many background cells beyond the cap planes
CAP_INSET = 0.05           # ... and carry a row of vertices this many background cells inside each cap plane


def lateral_surface(work: PolyMeshTopology, levels: dict, cap_patches: tuple, bg: float):
    """The 2D slab's surfaces without its caps: ``(surface, levels, region_box, lateral boundary)``.

    The cap patches leave the STL set (they are faces of the background block, never snapped, so the caps stay
    planar). The lateral quads (``[a, c, c', a']``, lower edge ``a -> c``) are rebuilt as three stacked quads
    per edge on the rows ``z0 - pad``, ``z0 + inset``, ``z1 - inset``, ``z1 + pad``: the surface runs through
    the caps (no surface edge lies in a block face) and its feature edges have vertices inside the first and
    last cell layer, where snappy marks cells for feature refinement (it looks at feature vertices only: a feature
    line whose ends are outside the block refines nothing). The cap level becomes a box region the size of the
    slab, so the interior keeps the cell size the caps used to request.
    """
    caps = set(cap_patches)
    z0, z1 = float(work.points[:, 2].min()), float(work.points[:, 2].max())
    zmid = 0.5 * (z0 + z1)
    rows = [z0 - CAP_OVERSHOOT * bg, z0 + CAP_INSET * bg, z1 - CAP_INSET * bg, z1 + CAP_OVERSHOOT * bg]
    col = {}                                         # (lower point id) -> first new point id of its column
    npts = []

    def column(i):
        if i not in col:
            col[i] = len(npts)
            x, y = work.points[i, 0], work.points[i, 1]
            npts.extend((x, y, z) for z in rows)
        return col[i]

    faces, patches, plain_faces = [], [], []
    for p in work.patches:
        if p.name in caps or p.nFaces == 0:
            continue
        start = len(faces)
        for f in work.faces[p.startFace:p.startFace + p.nFaces]:
            f = [int(i) for i in f]
            if len(f) != 4 or not (work.points[f[0], 2] < zmid and work.points[f[1], 2] < zmid
                                   and work.points[f[2], 2] > zmid and work.points[f[3], 2] > zmid):
                raise ValueError('2D slab lateral face is not a vertical quad on the cap planes')
            plain_faces.append(np.array(f, dtype=np.int64))
            ca, cc = column(f[0]), column(f[1])
            for r in range(3):
                faces.append(np.array([ca + r, cc + r, cc + r + 1, ca + r + 1], dtype=np.int64))
        patches.append(Patch(name=p.name, type=p.type, startFace=start, nFaces=len(faces) - start,
                             entries=dict(p.entries)))
    surf = PolyMeshTopology(points=np.array(npts), faces=faces, owner=np.zeros(0, dtype=np.int64),
                            neighbour=np.zeros(0, dtype=np.int64), patches=patches)
    plain = PolyMeshTopology(points=work.points, faces=plain_faces, owner=np.zeros(0, dtype=np.int64),
                             neighbour=np.zeros(0, dtype=np.int64),
                             patches=[Patch(name=q.name, type=q.type, startFace=0, nFaces=0, entries={}) for q in []])
    # patches of the unmodified lateral surface (for the sharp-edge test)
    pl, k = [], 0
    for p in patches:
        n = p.nFaces // 3
        pl.append(Patch(name=p.name, type=p.type, startFace=k, nFaces=n, entries=dict(p.entries)))
        k += n
    plain = PolyMeshTopology(points=work.points, faces=plain_faces, owner=np.zeros(0, dtype=np.int64),
                             neighbour=np.zeros(0, dtype=np.int64), patches=pl)
    cap_level = max([levels[n] for n in caps if n in levels] or [0])
    lo = work.points.min(axis=0) - 2.0 * bg
    hi = work.points.max(axis=0) + 2.0 * bg
    return surf, {n: lv for n, lv in levels.items() if n not in caps}, (lo, hi, cap_level), plain


def face_sizes(boundary: PolyMeshTopology) -> np.ndarray:
    """sqrt(area) of every boundary face (a face split by a hanging node is smaller than its cell)."""
    _, tri_pts, face_of = triangulate_surface(boundary)
    area = 0.5 * np.linalg.norm(np.cross(tri_pts[:, 1] - tri_pts[:, 0], tri_pts[:, 2] - tri_pts[:, 0]), axis=1)
    tot = np.zeros(len(boundary.faces))
    np.add.at(tot, face_of, area)
    return np.sqrt(tot)


def split_interface_classes(boundary: PolyMeshTopology, target_size, bg: float, interface_extra=0,
                            size_classes: bool = True, min_fraction: float = 0.02):
    """``(boundary', levels)``: interface patches split by the local refinement level of their faces.

    Every face of ``inner``/``outer`` gets ``round(log2(bg / target size))`` (>= 0) plus ``interface_extra``;
    faces of one level form the patch ``<patch>__c<level>`` (one patch, original name, when all faces agree
    or ``size_classes`` is off, with the level of the median size as ``patch_levels`` gives). A level held
    by fewer than ``min_fraction`` of the faces joins the nearest populated level. Faces smaller than their target
    (hanging-node faces) count at their own size, except on a patch whose target is one value everywhere (second
    event: the retained side's median), which is taken at its word. Other patches keep one level.
    Returned ``levels`` maps the new patch names to levels; ``boundary'`` has the same points and faces,
    regrouped by the new patches.
    """
    h = np.asarray(target_size, dtype=float)
    base = patch_levels(boundary, h, bg, interface_extra)
    fs = face_sizes(boundary) if size_classes else h
    faces, patches = [], []
    levels = {}
    for p in boundary.patches:
        if p.nFaces == 0:
            continue
        ids = np.arange(p.startFace, p.startFace + p.nFaces)
        groups = {base[p.name]: ids}
        if size_classes and p.name in INTERFACE_PATCHES:
            # faces smaller than their cell target (hanging-node faces of a graded or snappy mesh) refine too;
            # a patch with ONE stated target size (second event: the retained side's median) is taken at its word,
            # its faces are the old region's snapped faces, whose sizes say nothing about the retained side
            hp = h[ids]
            hf = hp if float(np.ptp(hp)) <= 1e-9 * float(hp.max()) else np.minimum(hp, fs[ids])
            lv = np.maximum(0, np.rint(np.log2(bg / hf)).astype(int)) + _extra(interface_extra, p.name)
            keep = [int(u) for u in np.unique(lv) if (lv == u).sum() >= max(3, min_fraction * ids.size)]
            if len(keep) > 1:
                near = np.array([min(keep, key=lambda k: abs(k - int(v))) for v in lv])
                groups = {k: ids[near == k] for k in keep}
            elif len(keep) == 1:
                groups = {keep[0]: ids}
        for k, gi in groups.items():
            name = p.name if len(groups) == 1 else f'{p.name}{CLASS_SEP}{k}'
            patches.append(Patch(name=name, type=p.type, startFace=len(faces), nFaces=int(gi.size),
                                 entries=dict(p.entries)))
            faces.extend(boundary.faces[int(i)] for i in gi)
            levels[name] = int(k)
    out = PolyMeshTopology(points=boundary.points, faces=faces, owner=np.zeros(0, dtype=np.int64),
                           neighbour=np.zeros(0, dtype=np.int64), patches=patches)
    return out, levels


def base_patch_name(name: str) -> str:
    """The request patch a (possibly size-class) patch name belongs to."""
    i = name.rfind(CLASS_SEP)
    return name[:i] if i > 0 and name[i + len(CLASS_SEP):].isdigit() else name


def background_box(boundary: PolyMeshTopology, bg: float, lattice=None):
    """``(origin (3,), counts (3,), cell size)``: a box around the surface, whole number of cells.

    The padding is about three background cells; the origin is moved off the
    lattice of the bounding box by 0.37 cells so flat boundary patches do not
    lie exactly on background cell faces. With ``lattice`` (``interface_lattice``) the origin is a lattice
    point instead, so the refined cells reproduce the interface stairs without snapping.
    """
    lo, hi = boundary.points.min(axis=0), boundary.points.max(axis=0)
    pad = 3.0 * bg
    origin = lo - pad - 0.37 * bg
    if lattice is not None:
        r = np.asarray(lattice[1], dtype=float)
        origin = r + np.floor((origin - r) / bg) * bg
    top = hi + pad
    n = np.maximum(np.ceil((top - origin) / bg).astype(int), 4)
    return origin, n, bg


def block_mesh_dict(origin, counts, cell, cap_patches: tuple = ()) -> str:
    """blockMeshDict of one box block; ``cell`` is the cell size (a number, or one per axis).

    ``cap_patches = (low, high)`` makes the z-min and z-max faces patches of those names (the 2D slab: block
    faces are never snapped, so the caps stay exactly planar); the other four faces are ``background``.
    """
    o = np.asarray(origin, dtype=float)
    e = o + np.asarray(counts) * np.asarray(cell, dtype=float)
    v = [(o[0], o[1], o[2]), (e[0], o[1], o[2]), (e[0], e[1], o[2]), (o[0], e[1], o[2]),
         (o[0], o[1], e[2]), (e[0], o[1], e[2]), (e[0], e[1], e[2]), (o[0], e[1], e[2])]
    vtxt = '\n    '.join('(%.17g %.17g %.17g)' % x for x in v)
    if cap_patches:
        lo, hi = cap_patches
        bnd = ('boundary\n(\n'
               '    background\n    {\n        type patch;\n        faces ( (0 4 7 3) (1 2 6 5) (0 1 5 4) (3 7 6 2) );\n    }\n'
               f'    {lo}\n    {{\n        type patch;\n        faces ( (0 3 2 1) );\n    }}\n'
               f'    {hi}\n    {{\n        type patch;\n        faces ( (4 5 6 7) );\n    }}\n);\n')
    else:
        bnd = ('boundary\n(\n    background\n    {\n        type patch;\n        faces\n        (\n'
               '            (0 3 2 1) (4 5 6 7) (0 4 7 3) (1 2 6 5) (0 1 5 4) (3 7 6 2)\n        );\n    }\n);\n')
    return (_HDR % 'blockMeshDict' + 'scale 1;\n\nvertices\n(\n    ' + vtxt + '\n);\n\n'
            f'blocks ( hex (0 1 2 3 4 5 6 7) ({counts[0]} {counts[1]} {counts[2]}) simpleGrading (1 1 1) );\n\n'
            + bnd)


def snappy_patch_name(geometry: str, solid: str) -> str:
    """Name snappyHexMesh v13 gives the patch of the single region ``solid`` of geometry ``geometry``.

    Verified in v13: a triSurfaceMesh with one solid yields a patch named after the
    geometry (``inner.stl`` -> ``inner``); the ``<geometry>_<region>`` form only
    appears for geometries with several regions, which this backend never writes.
    """
    return geometry


# FA-A76-11: the addLayersControls entries besides count / first thickness / expansion, in the order written; the
# values the backend always wrote (OpenFOAM 13 etc/caseDicts/mesh/generation/snappyHexMeshDict.cfg:44-62 holds the
# same keys). ``relaxedMaxNonOrtho`` is ``relaxed { maxNonOrtho }``.
LAYER_CONTROL_DEFAULTS = {
    'nGrow': 0, 'featureAngle': 130, 'maxFaceThicknessRatio': 0.5, 'nSmoothSurfaceNormals': 1,
    'nSmoothThickness': 10, 'minMedialAxisAngle': 90, 'maxThicknessToMedialRatio': 0.3, 'nSmoothNormals': 3,
    'slipFeatureAngle': 30, 'nRelaxIter': 5, 'nBufferCellsNoExtrude': 0, 'nLayerIter': 50, 'nRelaxedIter': 20,
    'relaxedMaxNonOrtho': 75,
}
_LAYER_INT = {'nGrow', 'nSmoothSurfaceNormals', 'nSmoothThickness', 'nSmoothNormals', 'nRelaxIter',
              'nBufferCellsNoExtrude', 'nLayerIter', 'nRelaxedIter'}


def _layer_entry(value, key) -> str:
    return str(int(value)) if key in _LAYER_INT else f'{float(value):g}'


def layers_block(layers: dict, controls: Optional[dict] = None) -> str:
    """snappy ``addLayersControls`` for ``layers`` ({patch: LayerSpec}, absolute sizes): count, first-layer thickness and
    expansion ratio per patch (the recipe of ``remesh_validation/common/mesh2d.layers_block``). ``controls`` overrides
    the other entries (``LAYER_CONTROL_DEFAULTS``)."""
    per = ''.join(f'        {n}\n        {{\n            nSurfaceLayers {l.n};\n'
                  f'            expansionRatio {l.expansion:.10g};\n            firstLayerThickness {l.first:.10g};\n'
                  f'            minThickness {l.min_thickness:.10g};\n        }}\n' for n, l in layers.items())
    g = next(iter(layers.values()))
    c = {**LAYER_CONTROL_DEFAULTS, **(controls or {})}
    rest = ''.join(f'    {k} {_layer_entry(c[k], k)};\n' for k in LAYER_CONTROL_DEFAULTS if k != 'relaxedMaxNonOrtho')
    return ('addLayersControls\n{\n    relativeSizes false;\n'
            f'    expansionRatio {g.expansion:.10g};\n    firstLayerThickness {g.first:.10g};\n'
            f'    minThickness {g.min_thickness:.10g};\n    layers\n    {{\n{per}    }}\n'
            f'{rest}    relaxed {{ maxNonOrtho {_layer_entry(c["relaxedMaxNonOrtho"], "relaxedMaxNonOrtho")}; }}\n}}\n')


def request_layers(request) -> dict:
    """``{patch: LayerSpec}`` a rebuild request asks for (``settings['bodyLayers']``, set by the steps layer when body
    layers are rebuilt); empty otherwise."""
    from foamflow.services.dynamic_mesh.remesh.ownership import LayerSpec
    raw = (request.settings or {}).get('bodyLayers') or {}
    names = {p.name for p in request.boundary.patches if p.nFaces}
    return {n: (v if isinstance(v, LayerSpec) else LayerSpec.from_dict(v)) for n, v in raw.items() if n in names}


def snappy_hex_mesh_dict(levels: dict, inside_point, params: SnappyParams, features: bool = False,
                         feature_levels: Optional[dict] = None, region_box: Optional[tuple] = None,
                         distance_regions: Optional[dict] = None, interior_boxes: Optional[dict] = None,
                         layers: Optional[dict] = None) -> str:
    """``layers = {patch: LayerSpec}`` turns ``addLayers`` on for those surfaces (``layers_block``).
    ``region_box = (min, max, level)``: a volume refined to ``level`` (the 2D slab's interior size); a
    refinement region, not a snapped surface. ``distance_regions = {surface: (distance, level)}`` refines the cells
    within ``distance`` of a surface to ``level``. ``interior_boxes = {level: [(min, max), ...]}`` are the old window's
    fine interior (``sizing.refinement_boxes``), one ``searchableBox`` refinement region ``mode inside`` per box.
    ``params.gap_level_increment`` > 0 is written as ``gapLevelIncrement`` on every surface."""
    names = list(levels)
    geom = '\n'.join(f'    {n}\n    {{\n        type triSurfaceMesh;\n        file "{n}.stl";\n    }}' for n in names)
    entries = []
    if region_box is not None and region_box[2] > 0:
        lo, hi, lv = region_box
        geom += ('\n    refineBox\n    {\n        type searchableBox;\n'
                 f'        min ({lo[0]:.17g} {lo[1]:.17g} {lo[2]:.17g});\n'
                 f'        max ({hi[0]:.17g} {hi[1]:.17g} {hi[2]:.17g});\n    }}')
        entries.append(f'        refineBox\n        {{\n            mode inside;\n            levels ((1e15 {int(lv)}));\n        }}')
    for lvl, boxes in sorted((interior_boxes or {}).items()):
        for k, (lo, hi) in enumerate(boxes):
            nm = f'interior_L{int(lvl)}_{k}'
            geom += (f'\n    {nm}\n    {{\n        type searchableBox;\n'
                     f'        min ({lo[0]:.17g} {lo[1]:.17g} {lo[2]:.17g});\n'
                     f'        max ({hi[0]:.17g} {hi[1]:.17g} {hi[2]:.17g});\n    }}')
            entries.append(f'        {nm}\n        {{\n            mode inside;\n            levels ((1e15 {int(lvl)}));\n        }}')
    for n, (dist, lv) in (distance_regions or {}).items():
        entries.append(f'        {n}\n        {{\n            mode distance;\n            levels (({dist:.17g} {int(lv)}));\n        }}')
    regions = ('    refinementRegions\n    {\n' + '\n'.join(entries) + '\n    }\n') if entries else '    refinementRegions {}\n'
    gap = f'            gapLevelIncrement {int(params.gap_level_increment)};\n' if params.gap_level_increment > 0 else ''
    refs = '\n'.join(f'        {n}\n        {{\n            level ({levels[n]} {levels[n]});\n{gap}'
                     f'            patchInfo {{ type patch; }}\n        }}' for n in names)
    if features:
        fl = feature_levels or levels
        feats = '\n'.join(f'        {{ file "{n}.eMesh"; level {fl[n]}; }}' for n in names)
        feat_block = f'    features\n    (\n{feats}\n    );'
    else:
        feat_block = '    features ();'
    q = {**DEFAULT_QUALITY, **params.quality}
    qtxt = '\n'.join(f'    {k} {v:.17g};' if isinstance(v, float) else f'    {k} {v};' for k, v in q.items())
    pts = np.asarray(inside_point, dtype=float).reshape(-1, 3)
    if len(pts) == 1:
        ip_line = f'    insidePoint ({pts[0][0]:.17g} {pts[0][1]:.17g} {pts[0][2]:.17g});' + chr(10)
    else:       # v13 reads a list of points, one per disconnected part of the region
        ip_line = '    insidePoints (' + ' '.join('(%.17g %.17g %.17g)' % tuple(q) for q in pts) + ');' + chr(10)
    return (_HDR % 'snappyHexMeshDict' +
            f'castellatedMesh true;\nsnap true;\naddLayers {"true" if layers else "false"};\n\n'
            f'geometry\n{{\n{geom}\n}}\n\n'
            'castellatedMeshControls\n{\n'
            '    maxLocalCells 20000000;\n    maxGlobalCells 20000000;\n    minRefinementCells 0;\n'
            f'    nCellsBetweenLevels {params.nCellsBetweenLevels};\n'
            f'{feat_block}\n'
            f'    refinementSurfaces\n    {{\n{refs}\n    }}\n'
            f'    resolveFeatureAngle {params.resolveFeatureAngle:g};\n'
            f'{regions}'
            f'{ip_line}'
            '    allowFreeStandingZoneFaces true;\n}\n\n'
            'snapControls\n{\n'
            f'    nSmoothPatch {params.nSmoothPatch};\n    tolerance {params.tolerance:g};\n'
            f'    nSolveIter {params.nSolveIter};\n    nRelaxIter {params.nRelaxIter};\n'
            f'    nFeatureSnapIter {params.nFeatureSnapIter};\n'
            '    implicitFeatureSnap false;\n'
            f'    explicitFeatureSnap {"true" if params.explicitFeatureSnap else "false"};\n'
            '    multiRegionFeatureSnap false;\n}\n\n'
            + (layers_block(layers, params.layer_controls) if layers else 'addLayersControls {}\n') + '\n'
            f'meshQualityControls\n{{\n{qtxt}\n}}\n\n'
            'mergeTolerance 1e-6;\n')


def has_sharp_edges(boundary: PolyMeshTopology, angle_deg: float = 30.0) -> bool:
    """True when an edge joins faces of different patches or turns by more than ``angle_deg``."""
    pidx = _patch_of_face(boundary)
    n = len(boundary.faces)
    nrm = np.zeros((n, 3))
    for i, f in enumerate(boundary.faces):
        f = np.asarray(f, dtype=np.int64)
        P = boundary.points[f]
        c = P.mean(axis=0)
        nrm[i] = np.cross(P - c, np.roll(P, -1, axis=0) - c).sum(axis=0)
    ln = np.linalg.norm(nrm, axis=1)
    nrm = nrm / np.where(ln > 0, ln, 1.0)[:, None]
    cos_lim = math.cos(math.radians(angle_deg))
    first = {}
    for i, f in enumerate(boundary.faces):
        k = len(f)
        for j in range(k):
            a, b = int(f[j]), int(f[(j + 1) % k])
            key = (a, b) if a < b else (b, a)
            o = first.setdefault(key, i)
            if o != i:
                if pidx[o] != pidx[i] or float(nrm[o] @ nrm[i]) < cos_lim:
                    return True
    return False


def surface_features_dict(names, included_angle: float) -> str:
    surfs = ' '.join(f'"{n}.stl"' for n in names)
    return (_HDR % 'surfaceFeaturesDict' +
            f'surfaces ({surfs});\nincludedAngle {included_angle:g};\n'
            'subsetFeatures { nonManifoldEdges no; openEdges yes; }\n')


def control_dict() -> str:
    return (_HDR % 'controlDict' + 'application snappyHexMesh;\nstartFrom startTime;\nstartTime 0;\n'
            'stopAt endTime;\nendTime 1;\ndeltaT 1;\nwriteControl timeStep;\nwriteInterval 1;\n'
            'writeFormat ascii;\nwritePrecision 15;\n')


def fv_files() -> dict:
    return {
        'fvSchemes': _HDR % 'fvSchemes' + 'ddtSchemes{default Euler;} gradSchemes{default Gauss linear;} '
                     'divSchemes{default none;} laplacianSchemes{default Gauss linear corrected;} '
                     'interpolationSchemes{default linear;} snGradSchemes{default corrected;}\n',
        'fvSolution': _HDR % 'fvSolution' + 'solvers{}\n',
    }


def build_script(workdir: str, features: bool, timeout: float) -> str:
    """Bash script: blockMesh, [surfaceFeatures], snappyHexMesh, checkMesh (logs in the case dir)."""
    tmo = max(30, int(timeout))
    lines = ['#!/bin/bash', f'source {_machine()[2]}', f'cd "{wsl_path(workdir)}" || exit {RC_WORKDIR}',
             f'blockMesh > log.blockMesh 2>&1 || exit {RC_BLOCKMESH}']
    if features:
        lines.append(f'timeout -k 10 {tmo} surfaceFeatures > log.surfaceFeatures 2>&1 || exit {RC_FEATURES}')
    lines += [f'timeout -k 10 {tmo} snappyHexMesh -overwrite > log.snappyHexMesh 2>&1; rc=$?',
              f'if [ $rc -eq 124 ] || [ $rc -eq 137 ]; then exit {RC_TIMEOUT}; fi',
              f'if [ $rc -ne 0 ]; then exit {RC_SNAPPY}; fi',
              'checkMesh > log.checkMesh 2>&1',
              'exit 0', '']
    return '\n'.join(lines)


# --------------------------------------------------------------------------
# Result handling
# --------------------------------------------------------------------------

def map_patches(mesh: PolyMeshTopology, boundary: PolyMeshTopology):
    """Rename snappy's patches to the request's patch names; drop empty ones.

    Returns ``(new mesh, problems)``. Patch order follows ``boundary.patches``;
    each result patch takes the type and entries of the request patch. A
    non-empty patch that matches no request patch (for example the background
    box) is reported in ``problems``.
    """
    want = {snappy_patch_name(p.name, p.name): p for p in boundary.patches if p.nFaces}
    problems = []
    for p in mesh.patches:
        if p.nFaces and base_patch_name(p.name) not in want:
            problems.append(f'patch {p.name!r} holds {p.nFaces} faces (not one of the region patches)')
    # face ranges per request patch; faces re-grouped in boundary order (size-class parts "<patch>__c<n>" join)
    faces, owner, patches = [], [], []
    missing = []
    for bp in boundary.patches:
        if bp.nFaces == 0:
            continue
        parts = [q for q in mesh.patches if q.nFaces and base_patch_name(q.name) == snappy_patch_name(bp.name, bp.name)]
        nf = sum(q.nFaces for q in parts)
        if nf == 0:
            missing.append(bp.name)
            continue
        start = mesh.nInternalFaces + sum(q.nFaces for q in patches)
        patches.append(Patch(name=bp.name, type=bp.type, startFace=start, nFaces=nf, entries=dict(bp.entries)))
        faces.extend(np.arange(q.startFace, q.startFace + q.nFaces) for q in parts)
    if missing:
        problems.append('region patches without faces in the mesh: ' + ', '.join(missing))
    nInt = mesh.nInternalFaces
    order = np.concatenate([np.arange(nInt)] + faces) if faces else np.arange(nInt)
    out = PolyMeshTopology(
        points=mesh.points, faces=[mesh.faces[i] for i in order],
        owner=mesh.owner[order], neighbour=mesh.neighbour, patches=patches,
        cellZones={}, faceZones={}, pointZones={})
    return out, problems


def _read_text(path: str) -> str:
    try:
        with open(path, errors='replace') as fh:
            return fh.read()
    except OSError:
        return ''


def _tail(text: str, n: int = 6) -> str:
    return ' | '.join(ln.strip() for ln in text.strip().splitlines()[-n:] if ln.strip())


# --------------------------------------------------------------------------
# Backend
# --------------------------------------------------------------------------

def interface_coverage(mesh: PolyMeshTopology, boundary: PolyMeshTopology, eps: float = 5e-3) -> dict:
    """``{interface patch: coverage}`` of the rebuilt ``mesh``'s inner / outer patches by the request ``boundary``'s
    (the smaller of the two directions; 1.0 = every face of each lies on the other). This is the quantity the
    assembly gates on (``assemble.coverage``), taken before merging so that the rebuild can react to it."""
    from . import assemble as asm
    out = {}
    for name in INTERFACE_PATCHES:
        try:
            if not (mesh.patch(name).nFaces and boundary.patch(name).nFaces):
                continue
        except (KeyError, ValueError, StopIteration):
            continue
        a = asm.patch_surface(mesh, name)
        r = asm.patch_surface(boundary, name)
        r = PolyMeshTopology(points=r.points, faces=[np.asarray(f)[::-1] for f in r.faces], owner=r.owner,
                             neighbour=r.neighbour, patches=r.patches)
        c = asm.coverage(a, r, name, eps=eps, delta=0.5)
        out[name] = float(min(c.coverage_a, c.coverage_b))
    return out


class SnappyRegionBackend:
    """RegionBackend that meshes the region with snappyHexMesh (see module docstring).

    ``runner(script_text, cwd, timeout) -> RunResult`` defaults to ``run_wsl``;
    tests inject a fake. ``last_failure`` holds the FailureClass of the last
    unsuccessful ``rebuild`` (``BACKEND`` for crashes, timeouts and leftover
    patches, ``QUALITY`` when checkMesh does not say Mesh OK).
    """
    generator = Generator.SNAPPY

    coverage_eps = 5e-3        # = steps.COVERAGE_TOLERANCE for snappy: an interface below 1 - eps fails the assembly gate

    def __init__(self, runner: Optional[Runner] = None):
        self.runner = runner or run_wsl
        self.last_failure: Optional[FailureClass] = None
        self.last_metrics: dict = {}
        self.last_interior: dict = {}        # what the last prepare kept of the old window's fine interior
        self.last_layers: dict = {}          # WP2.2: what the last 2D rebuild added as prism layers, per wall
        self.last_smoothing: dict = {}       # WP2.4: the report of the last post-snap smoothing (empty when none ran)

    def _fail(self, cls, msg, t0):
        self.last_failure = cls
        return RegionRebuildResult(ok=False, mesh=None, message=msg, seconds=time.time() - t0)

    def _check_mesh(self, mesh: PolyMeshTopology, directory: str, timeout: float = 600.0):
        """Write ``mesh`` to ``directory`` and run checkMesh there: ``(log text, metrics)`` or ``(None, None)``."""
        for sub in ('system', '0'):
            os.makedirs(os.path.join(directory, sub), exist_ok=True)
        for name, text in {'controlDict': control_dict(), **fv_files()}.items():
            with open(os.path.join(directory, 'system', name), 'w', newline='\n') as fh:
                fh.write(text)
        polymesh_io.write_polymesh(mesh, directory)
        try:
            os.remove(os.path.join(directory, 'log.checkMesh'))
        except OSError:
            pass
        script = '\n'.join(['#!/bin/bash', f'source {_machine()[2]}', f'cd "{wsl_path(directory)}" || exit {RC_WORKDIR}',
                            'checkMesh > log.checkMesh 2>&1', 'exit 0', ''])
        rr = self.runner(script, directory, timeout)
        if rr.returncode != 0:
            return None, None
        chk = _read_text(os.path.join(directory, 'log.checkMesh'))
        from .driver import parse_checkmesh_output
        return chk, parse_checkmesh_output(chk)

    def _smooth_candidate(self, mesh: PolyMeshTopology, params: SnappyParams, wd: str, chk: str):
        """WP2.4: smooth the interior points of a candidate checkMesh rejected and check it again.

        Returns ``(mesh, chk, metrics, report)`` of the smoothed candidate when it is accepted under ``params``,
        else ``None`` (the caller keeps the original rejection). Boundary points never move, so the interfaces stay on
        the request; the verdict is checkMesh's, not the Python measures'."""
        targets = quality.SmoothTargets.under(params.limit_non_orthogonality, params.limit_skewness)
        sm, rep = quality.smooth_region(mesh, targets)
        self.last_smoothing = rep.as_dict()
        if rep.moved == 0:
            return None
        chk2, met2 = self._check_mesh(sm, os.path.join(wd, 'smoothed'), params.checkmesh_timeout)
        if chk2 is None:
            return None
        self.last_smoothing['checkmesh_after'] = {k: met2.get(k) for k in
                                                  ('max_non_orthogonality', 'max_skewness', 'mesh_ok')}
        ok2, _ = mesh_accepted(chk2, met2, params)
        return (sm, chk2, met2, rep) if ok2 else None

    def prepare(self, request: RegionRebuildRequest, strategy: int = 0, cap_patches: tuple = (), feature_extras: Optional[dict] = None,
                lattice_patch: Optional[str] = None):
        """Write the case inputs; returns ``(script, params, info)``. Raises ValueError on bad input.

        ``cap_patches = (low, high)`` (the 2D slab, see ``twod``): those two patches are the z-min / z-max faces
        of the background block itself instead of STL surfaces. Block faces are never snapped, so the
        caps stay planar; the lateral surfaces run through them (``CAP_OVERSHOOT`` background cells beyond) so
        that no surface edge lies in a block face; the slab interior is refined by a box region.
        """
        b = request.boundary
        if not b.faces:
            raise ValueError('empty region boundary')

        def fe(name):
            """extra feature levels of an interface patch: ``feature_extras`` (the 3D coverage escalation) or the setting"""
            if feature_extras is None:
                return params.feature_extra_levels
            return int(feature_extras.get(base_patch_name(name), params.feature_extra_levels))
        h = np.asarray(request.target_cell_size, dtype=float)
        if h.shape[0] != len(b.faces) or not np.all(h > 0):
            raise ValueError('target_cell_size must be positive, one per boundary face')
        bad = open_edge_count(b)
        if bad:
            raise ValueError(f'region boundary is not a closed oriented surface ({bad} bad edges)')
        params = params_from_settings(request.settings)
        # FA-A76-5: snappy's maxNonOrtho / maxInternalSkewness keep their margin to the Acceptance fail lines
        quality.apply_fail_line_margin(params.quality, params.limit_non_orthogonality, params.limit_skewness)
        params = apply_strategy(params, strategy)
        if not cap_patches:             # 3D: snappy holds boundary-face skewness to the acceptance limit (quality.py)
            quality.apply_boundary_skew(params.quality, params.limit_skewness)
        self.last_interior = {}
        wd = request.workdir
        for sub in ('system', GEOMETRY_DIR, '0'):
            os.makedirs(os.path.join(wd, sub), exist_ok=True)
        bg = background_size(b, h, params, area_weighted=False if cap_patches else None)
        lattice, lat_name = None, ''
        if not cap_patches and lattice_patch != 'none':
            found = interface_lattices(b, h, request.interface_reference)
            pick = [f for f in found if lattice_patch in (None, f[0])]
            if pick:
                lat_name, lattice = pick[0]
        if lattice is not None:
            bg = aligned_background(bg, lattice, params.bg_factor)
        extra = {n: params.interface_levels + params.interface_levels_by_patch.get(n, 0) for n in INTERFACE_PATCHES}
        for n, k in (request.interface_extra_levels or {}).items():
            extra[n] = extra.get(n, 0) + int(k)
        work, levels = split_interface_classes(b, h, bg, extra, params.size_classes)
        if cap_patches and (request.settings or {}).get('slabBaseFromInterface'):     # remesh/windows.py (3dshrink)
            from foamflow.services.dynamic_mesh.remesh import windows as _windows
            levels = _windows.slab_base_levels(levels, cap_patches, extra)
        sharp_src = b
        region_box = None
        dist_regions = None
        interior, interior_report = self._interior_boxes(request, params, work, levels, bg, cap_patches)
        if cap_patches:
            work, levels, region_box, sharp_src = lateral_surface(work, levels, cap_patches, bg)
            # the corners of a stepped interface are only as true as the cells around them: refine one cell of each
            # interface's own feature level around its surface through the whole slab (the old cap-edge features did this
            # at the cap planes only)
            if not params.interface_corners_only:
                dist_regions = {n: (bg / 2.0 ** fl, fl) for n, fl in
                                ((n, lv + fe(n)) for n, lv in levels.items()
                                 if base_patch_name(n) in INTERFACE_PATCHES) if fl > 0}
        corner_extra = {}
        if params.interface_corners_only and params.feature_extra_levels > 0:
            corner_extra = self._corner_boxes(b, levels, bg, params, cap_patches)
            for lvl, boxes in corner_extra.items():
                interior = dict(interior or {})
                interior[lvl] = list(interior.get(lvl, [])) + boxes
        written = write_stl_files(work, os.path.join(wd, GEOMETRY_DIR))
        ips = choose_inside_points(b, h)
        ip = ips[0] if len(ips) == 1 else ips
        origin, counts, cell = background_box(b, bg, lattice)
        if cap_patches:
            z0, z1 = float(b.points[:, 2].min()), float(b.points[:, 2].max())
            nz = max(2, int(round((z1 - z0) / bg)))
            origin = np.array([origin[0], origin[1], z0])
            counts = np.array([counts[0], counts[1], nz])
            cell = np.array([bg, bg, (z1 - z0) / nz])
        if params.explicitFeatureSnap is None:
            params.explicitFeatureSnap = has_sharp_edges(sharp_src)
            recorded = {_ALIASES.get(k) for k in dict(request.settings or {})}
            if params.explicitFeatureSnap and 'nFeatureSnapIter' not in recorded:
                params.nFeatureSnapIter = max(params.nFeatureSnapIter, 25)
        features = bool(params.explicitFeatureSnap)
        files = {
            'blockMeshDict': block_mesh_dict(origin, counts, cell, cap_patches),
            'snappyHexMeshDict': snappy_hex_mesh_dict(levels, ip, params, features=features,
                                                       feature_levels={n: lv + (fe(n) if base_patch_name(n) in INTERFACE_PATCHES
                                                                                and not params.interface_corners_only else 0)
                                                                       for n, lv in levels.items()},
                                                       region_box=region_box, distance_regions=dist_regions,
                                                       interior_boxes=interior,
                                                       layers=None if cap_patches else (request_layers(request) or None)),
            'controlDict': control_dict(),
            **fv_files(),
        }
        if features:
            files['surfaceFeaturesDict'] = surface_features_dict([n for n, _ in written], params.featureAngle)
        for name, text in files.items():
            with open(os.path.join(wd, 'system', name), 'w', newline='\n') as fh:
                fh.write(text)
        script = build_script(wd, features, params.timeout)
        info = {'levels': levels, 'inside_point': ips[0], 'inside_points': [list(map(float, q)) for q in ips], 'background_cells': tuple(int(c) for c in counts),
                'background_cell_size': float(np.max(cell)), 'strategy': strategy,
                'interior_boxes': {int(k): len(v) for k, v in (interior or {}).items()},
                'interior': interior_report,
                'gap_level_increment': int(params.gap_level_increment),
                'lattice': None if lattice is None else [float(lattice[0])] + [float(v) for v in lattice[1]],
                'lattice_patch': lat_name,
                'feature_extras': None if feature_extras is None else dict(feature_extras)}
        self.last_interior = interior_report
        return script, params, info

    @staticmethod
    def _corner_boxes(b, levels, bg, params, cap_patches):
        """``{level: [(min, max), ...]}``: boxes around the stair corners of the interface patches (corner_refine.py).

        Each corner is refined to its patch's level + ``feature_extra_levels``; a box is 1.5 fine cells either side."""
        from .corner_refine import corner_boxes, interface_corners
        kinds = tuple(k for k in params.interface_corner_kinds.replace(' ', '').split(',') if k)
        slab = (float(b.points[:, 2].min()), float(b.points[:, 2].max())) if cap_patches else None
        lv_of = {base_patch_name(n): lv for n, lv in levels.items() if base_patch_name(n) in INTERFACE_PATCHES}
        out = {}
        for p in b.patches:
            if p.name not in INTERFACE_PATCHES or p.nFaces == 0:
                continue
            faces = b.faces[p.startFace:p.startFace + p.nFaces]
            corners = interface_corners(b.points, faces, params.interface_corner_angle, kinds)
            lvl = lv_of.get(p.name, 0) + params.feature_extra_levels
            half = params.interface_corner_half * bg / 2.0 ** lvl
            out.setdefault(lvl, []).extend(corner_boxes(b.points, corners, half, slab))
        return {k: v for k, v in out.items() if v}

    @staticmethod
    def _interior_boxes(request, params, work, levels, bg, cap_patches):
        """``(boxes, report)``: ``{level: [(min, max), ...]}`` for the old window's fine interior (S1; boxes None when
        off or nothing to keep) and what was kept, coarsened or dropped to fit the budget (``sizing.fit_budget``).

        The base level is the one every cell already gets (the 2D slab's interior level); cells whose level the nearby
        interface faces already give are skipped (``sizing.interior_levels``). On the 2D slab the boxes span it.
        The budget is ``interior_cell_budget_factor`` x the cells the old window would cost snappy at its own sizes
        (``sizing.window_cost``: in 2D every cell is a cube, so a cell of level L costs depth / (bg / 2**L) layers
        across the slab, none less than the base level's)."""
        if (not params.keep_interior_refinement or request.interior_sizes is None
                or request.interior_centres is None or len(request.interior_sizes) == 0):
            return None, {}
        caps = set(cap_patches)
        base = max([levels[n] for n in caps if n in levels] or [0])
        fc, fl = [], []
        for p in work.patches:
            if p.nFaces and p.name not in caps:
                c = sizing._face_centres(work, range(p.startFace, p.startFace + p.nFaces))
                fc.append(c)
                fl.append(np.full(len(c), levels[p.name], dtype=np.int64))
        lv = sizing.interior_levels(request.interior_centres, request.interior_sizes, bg,
                                    np.vstack(fc) if fc else None, np.concatenate(fl) if fl else None, base)
        if params.interior_level_headroom is not None and levels:
            lv = np.minimum(lv, max(levels.values()) + int(params.interior_level_headroom)) * (lv > 0)
        if not (lv > 0).any():
            return None, {}
        ext = depth = None
        if caps:
            z = request.boundary.points[:, 2]
            ext = (float(z.min()) - 2.0 * bg, float(z.max()) + 2.0 * bg)
            depth = float(z.max() - z.min())
        boxes = sizing.refinement_boxes(request.interior_centres, lv, bg, params.interior_box_cap, ext)
        factor = params.interior_cell_budget_factor if caps else min(params.interior_cell_budget_factor, params.interior_budget_3d)
        budget = factor * sizing.window_cost(request.interior_sizes, bg, base, depth)
        if params.interior_cell_cap > 0:          # exit: the total-cell limit leaves the boxes this much (sizing.interior_allowance)
            budget = min(budget, params.interior_cell_cap)
        boxes, report = sizing.fit_budget(boxes, bg, budget, base, depth, params.interior_box_cap)
        report['candidate_cells'] = int((lv > 0).sum())
        report['levels_wanted'] = {int(u): int((lv == u).sum()) for u in np.unique(lv[lv > 0])}
        return boxes or None, report

    def rebuild(self, request: RegionRebuildRequest, strategy: int = 0) -> RegionRebuildResult:
        """Mesh the region; a boundary with ``empty`` front/back patches is rebuilt in 2D (see ``twod``)."""
        t0 = time.time()
        self.last_failure = None
        self.last_metrics = {}
        self.last_interior = {}
        self.last_smoothing = {}
        self.last_layers = {}
        try:
            plane = twod.detect_plane(request.boundary)
        except twod.TwoDError as e:
            return self._fail(FailureClass.MISSING_INPUT, f'snappy backend 2D input: {e}', t0)
        if plane is not None:
            return self._rebuild_2d(request, strategy, plane, t0)
        return self._rebuild_3d(request, strategy, t0)

    def _rebuild_2d(self, request: RegionRebuildRequest, strategy: int, plane, t0: float) -> RegionRebuildResult:
        """snappyHexMesh on a slab, front cap extruded one layer to the original planes, standard checkMesh."""
        layers = request_layers(request)
        meshed, reference = request, None
        try:
            if layers:           # WP2.2: the slab is meshed outside the layered walls' offset outline (twod_layers.py)
                from foamflow.services.dynamic_mesh.remesh import twod_layers
                meshed, reference = twod_layers.offset_request(request, plane, layers)
            slab_req, ctx = twod.make_slab_request(meshed, plane)
        except twod.TwoDError as e:
            return self._fail(FailureClass.MISSING_INPUT, f'snappy backend 2D input: {e}', t0)
        # the slab is SLAB_LAYERS background cells thick: whole cells between the (unsnapped) block faces that are its caps
        bg = background_size(slab_req.boundary, slab_req.target_cell_size,
                             apply_strategy(params_from_settings(request.settings), strategy), area_weighted=False)
        ts = twod.SLAB_LAYERS * bg
        if abs(ts - ctx.slab_thickness) > 1e-9 * ts:
            slab_req, ctx = twod.make_slab_request(meshed, plane, thickness=ts)
        _p2d = params_from_settings(request.settings)
        ctx.smooth_skew = _p2d.smooth_skew
        # FA-A76-14: the cap repair follows the Acceptance fail lines, as quality.SmoothTargets.under does in 3D
        ctx.smooth_nonorth = min(ctx.smooth_nonorth, max(10.0, _p2d.limit_non_orthogonality - 10.0))
        ctx.merge_nonorth = min(ctx.merge_nonorth, max(10.0, _p2d.limit_non_orthogonality - 5.0))
        ctx.skew_limit = min(ctx.skew_limit, 0.975 * _p2d.limit_skewness)
        ctx.layer_specs = layers or None
        ctx.layer_reference = reference
        res = self._rebuild_3d(slab_req, strategy, t0, gate=False, cap_patches=(twod.SLAB_LOW, twod.SLAB_HIGH))
        if not res.ok:
            return res
        slab_metrics = dict(self.last_metrics)
        try:
            mesh = twod.extrude_slab(res.mesh, request, ctx)
        except twod.TwoDError as e:
            return self._fail(FailureClass.BACKEND, f'2D extrusion of the snappy slab failed: {e}', t0)
        final = os.path.join(request.workdir, 'final2d')
        for sub in ('system', '0'):
            os.makedirs(os.path.join(final, sub), exist_ok=True)
        for name, text in {'controlDict': control_dict(), **fv_files()}.items():
            with open(os.path.join(final, 'system', name), 'w', newline='\n') as fh:
                fh.write(text)
        polymesh_io.write_polymesh(mesh, final)
        script = '\n'.join(['#!/bin/bash', f'source {_machine()[2]}', f'cd "{wsl_path(final)}" || exit {RC_WORKDIR}',
                            'checkMesh > log.checkMesh 2>&1', 'exit 0', ''])
        try:
            os.remove(os.path.join(final, 'log.checkMesh'))
        except OSError:
            pass
        rr = self.runner(script, final, params_from_settings(request.settings).checkmesh_timeout)
        if rr.returncode != 0:
            return self._fail(FailureClass.BACKEND, f'checkMesh of the 2D mesh failed (rc {rr.returncode})', t0)
        chk = _read_text(os.path.join(final, 'log.checkMesh'))
        from .driver import parse_checkmesh_output
        self.last_metrics = parse_checkmesh_output(chk)
        self.last_metrics['slab'] = slab_metrics
        okq, why = mesh_accepted(chk, self.last_metrics, params_from_settings(request.settings))
        if not okq:
            return self._fail(FailureClass.QUALITY, f'checkMesh of the 2D mesh did not report Mesh OK ({why}): ' + _tail(chk, 8), t0)
        self.last_layers = dict(ctx.layer_report or {})
        self.last_metrics.update({'two_d': True, 'thickness': plane.thickness, 'slab_cells': res.mesh.nCells,
                                  'cap_smoothing': {'moved': ctx.smoothed, 'reshaped': ctx.merged,
                                                    'nonorth_before': ctx.nonorth_before, 'nonorth_after': ctx.nonorth_after,
                                                    'skew_before': ctx.skew_before, 'skew_after': ctx.skew_after}})
        return RegionRebuildResult(ok=True, mesh=mesh, seconds=time.time() - t0,
                                   message=f'snappyHexMesh 2D strategy {strategy}: {mesh.nCells} cells '
                                           f'(slab {res.mesh.nCells}), checkMesh OK')

    def _rebuild_3d(self, request: RegionRebuildRequest, strategy: int, t0: float,
                    gate: bool = True, cap_patches: tuple = ()) -> RegionRebuildResult:
        """Rebuild a region. The 2D slab (``cap_patches``) takes ``feature_extra_levels`` on both interfaces as set.

        A 3D region is built with no extra feature levels, aligned to each interface lattice in turn
        (``interface_lattices``) until the rebuilt interfaces cover the request's to 1 - ``coverage_eps``; if neither
        does, the better lattice is kept and only the interface still below target gets one more feature level, up to
        ``feature_extra_levels``. A cell-wide band of finer cells along every stepped interface is what inflated a 3D
        window 3-9x (REPORT_windows2), and most of an interface needs none of it. ``coverage_escalations`` lists what
        each pass measured.
        """
        if cap_patches:
            return self._rebuild_3d_once(request, strategy, t0, gate, cap_patches, None)
        cap = max(0, int(params_from_settings(request.settings).feature_extra_levels))
        extras = {p: 0 for p in INTERFACE_PATCHES}
        self.coverage_escalations = []
        names = [n for n, _ in interface_lattices(request.boundary, np.asarray(request.target_cell_size, dtype=float),
                                                  request.interface_reference)] or ['none']
        best = None                                   # (min coverage, lattice name, result, coverage)
        failure = None
        for lat in names:
            res = self._rebuild_3d_once(request, strategy, t0, gate, cap_patches, extras, lat)
            if not res.ok:
                failure = res
                continue
            cov = interface_coverage(res.mesh, request.boundary, self.coverage_eps)
            self.coverage_escalations.append({'lattice': lat, 'extras': dict(extras), 'coverage': dict(cov),
                                              'cells': int(res.mesh.nCells)})
            low = min(cov.values()) if cov else 1.0
            # coverage in 5 % steps, then the lower skewness: two lattices that both nearly cover are told apart by
            # the quality of the mesh (t3-box.L.translate event 1: inner 0.973 / skew 2.06, outer 0.965 / skew 0.68)
            # then the cost of the escalation still to come: one more level on a patch adds cells in proportion to its
            # faces (t3-wall.L.approach-g1 event 1: inner lattice leaves the 680-face outer at 0.978, outer lattice the
            # 2112-face inner at 0.994; 6,588 -> 16,692 cells escalating the inner, a few thousand the outer), in
            # powers of two so that similar costs are still told apart by skewness
            nf = {q.name: q.nFaces for q in getattr(request.boundary, 'patches', ())}
            todo = sum(nf.get(n, 0) for n, c in cov.items() if c < 1.0 - self.coverage_eps)
            rank = (math.floor(low / 0.05), -int(round(math.log2(todo))) if todo > 0 else 0,
                    -float(self.last_metrics.get('max_skewness') or 0.0))
            if best is None or rank > best[0]:
                best = (rank, lat, res, cov, dict(self.last_metrics))
            if low >= 1.0 - self.coverage_eps:
                best = (rank, lat, res, cov, dict(self.last_metrics))
                break
        if best is None:
            return failure
        _, lat, res, cov, metrics = best
        self.last_metrics = metrics
        while cap > 0:
            bad = [n for n, c in cov.items() if c < 1.0 - self.coverage_eps and extras.get(n, 0) < cap + ESCALATION_BEYOND_SETTING]
            if not bad:
                break
            for n in bad:
                extras[n] += 1
            nxt = self._rebuild_3d_once(request, strategy, t0, gate, cap_patches, extras, lat)
            if not nxt.ok:
                if failure is None:
                    failure = nxt
                for n in bad:                     # the finer pass failed (quality): keep the last good one
                    extras[n] -= 1
                self.last_metrics = metrics
                break
            res, metrics = nxt, dict(self.last_metrics)
            cov = interface_coverage(res.mesh, request.boundary, self.coverage_eps)
            self.coverage_escalations.append({'lattice': lat, 'extras': dict(extras), 'coverage': dict(cov),
                                              'cells': int(res.mesh.nCells)})
        self.last_metrics['interface_coverage'] = cov
        self.last_metrics['feature_extras'] = dict(extras)
        return res

    def _rebuild_3d_once(self, request: RegionRebuildRequest, strategy: int, t0: float,
                         gate: bool, cap_patches: tuple, feature_extras: Optional[dict],
                         lattice_patch: Optional[str] = None) -> RegionRebuildResult:
        try:
            script, params, info = self.prepare(request, strategy, cap_patches, feature_extras, lattice_patch)
        except ValueError as e:
            # a refused boundary (an open or pinched window surface) is the window's geometry: MISSING_INPUT makes the
            # recovery grow the window by a ring; filed as BACKEND it got a strategy and a smaller dt, which rebuild the
            # same window and meet the same refusal (t3-box translate event 4: four candidates, 15 bad edges each)
            return self._fail(FailureClass.MISSING_INPUT if ('target_cell_size' in str(e) or 'empty' in str(e)
                                                             or 'not a closed oriented surface' in str(e))
                              else FailureClass.BACKEND, f'snappy backend input: {e}', t0)
        wd = request.workdir
        for stale in ('log.blockMesh', 'log.snappyHexMesh', 'log.checkMesh', 'log.surfaceFeatures'):
            try:
                os.remove(os.path.join(wd, stale))
            except OSError:
                pass
        res = self.runner(script, wd, params.timeout + 120)
        if res.timed_out or res.returncode == RC_TIMEOUT:
            return self._fail(FailureClass.BACKEND, f'snappyHexMesh timed out after {params.timeout:g} s', t0)
        if res.returncode != 0:
            step = {RC_WORKDIR: 'cd', RC_BLOCKMESH: 'blockMesh', RC_SNAPPY: 'snappyHexMesh',
                    RC_FEATURES: 'surfaceFeatures'}.get(res.returncode, f'script (rc {res.returncode})')
            log = {'blockMesh': 'log.blockMesh', 'snappyHexMesh': 'log.snappyHexMesh',
                   'surfaceFeatures': 'log.surfaceFeatures'}.get(step)
            tail = _tail(_read_text(os.path.join(wd, log))) if log else _tail(res.output)
            return self._fail(FailureClass.BACKEND, f'{step} failed: {tail}', t0)
        chk = _read_text(os.path.join(wd, 'log.checkMesh'))
        from .driver import parse_checkmesh_output
        self.last_metrics = parse_checkmesh_output(chk)
        try:
            raw = polymesh_io.read_polymesh(wd)
        except Exception as e:                              # missing or unreadable polyMesh
            return self._fail(FailureClass.BACKEND, f'cannot read snappy polyMesh: {e}', t0)
        if raw.nCells == 0:
            return self._fail(FailureClass.BACKEND, 'snappyHexMesh produced no cells (insidePoint outside?)', t0)
        mesh, problems = map_patches(raw, request.boundary)
        if problems:
            return self._fail(FailureClass.BACKEND, '; '.join(problems), t0)
        expected = len(info['inside_points'])
        found = cell_components(mesh)
        if found < expected:      # a part of the region without an insidePoint is silently left out by snappyHexMesh
            return self._fail(FailureClass.BACKEND, f'snappyHexMesh meshed {found} connected part(s) of the '
                                                    f'{expected} the region boundary encloses', t0)
        okq, why = mesh_accepted(chk, self.last_metrics, params)
        if gate and not okq and params.post_snap_smoothing:
            fixed = self._smooth_candidate(mesh, params, wd, chk)
            if fixed is not None:
                mesh, chk, metrics2, _ = fixed
                self.last_metrics = metrics2
                okq, why = True, ''
        if gate and not okq:
            note = self.last_smoothing.get('note') if self.last_smoothing else ''
            return self._fail(FailureClass.QUALITY, f'checkMesh did not report Mesh OK ({why}): ' + _tail(chk, 8)
                              + (f' [smoothing: {note}]' if note else ''), t0)
        # slivers pass checkMesh but the solver diverges on them within a few steps (D21)
        vmin, hmin = self.last_metrics.get('min_volume'), float(np.min(request.target_cell_size))
        frac = params.min_cell_volume_fraction
        if gate and vmin is not None and vmin < frac * hmin ** 3:
            return self._fail(FailureClass.QUALITY, f'sliver cells: min volume {vmin:.3g} below '
                                                    f'{frac:g} x (smallest target size {hmin:.3g})^3', t0)
        self.last_metrics.update(info)
        if self.last_smoothing:
            self.last_metrics['smoothing'] = dict(self.last_smoothing)
        return RegionRebuildResult(ok=True, mesh=mesh, seconds=time.time() - t0,
                                   message=f'snappyHexMesh strategy {strategy}: {mesh.nCells} cells, checkMesh OK'
                                           + (' (interior points smoothed)' if self.last_smoothing.get('moved') else ''))


# --------------------------------------------------------------------------
# Host environment: the machine, user and bashrc the program that started FoamFlow set for this session
# (or the marked machine another program looks after) replace the runtime's own here too.
# --------------------------------------------------------------------------

def _machine() -> tuple:
    """(distribution, user, bashrc) the meshing scripts run with."""
    from foamflow.services.dynamic_mesh.remesh.wsl_runner import session_machine
    return session_machine((DISTRO, 'foamuser', OPENFOAM_BASHRC))


def _machine_test() -> list:
    bashrc = _machine()[2]
    return ['test', '-d', '/opt/openfoam13'] if bashrc == OPENFOAM_BASHRC else ['test', '-f', bashrc]

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402
