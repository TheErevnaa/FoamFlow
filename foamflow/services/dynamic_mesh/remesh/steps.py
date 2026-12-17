"""The real remesh steps: glue between zones, extract, a backend, assemble, transfer and the solver.

``RealRemeshSteps`` implements ``recovery.RemeshSteps``. One event, for the
live case ``case_dir`` stopped at ``ctx.time_name``:

select_window   reads the moved mesh (``<time>/polyMesh/points`` if the solver
                wrote one), takes the zones from ``constant/polyMesh``
                (``build_zones`` if the case has none yet) and returns the
                buffer, or a grown/smoothed version of it.
extract         ``split_mesh`` / ``region_boundary`` / ``target_cell_size``;
                lays out the candidate like the case (constant/*, system/*).
assemble        ``merge``, interface coverage, zones of the new mesh,
                ``write_polymesh``, ``createNonConformalCouples`` in WSL.
transfer        ``build_cell_map`` + ``transfer_case`` onto the coupled mesh,
                the rigid-body re-baseline (below), pointDisplacement, the
                conservation deltas.
validate        ``checkMesh``, field ranges, and a short restart test through
                the solver runner inside the candidate.

Points the pipeline has to get right and the tests check
---------------------------------------------------------
* The solver's mesh at time T is the *moved* mesh. ``<T>/polyMesh/points``
  holds it; ``constant/polyMesh`` holds the initial one. The extractor works on
  the moved points.
* ``rigidBodyMotion`` builds the mesh from ``points0`` (= ``constant/polyMesh``)
  and the body state ``q``. The new ``constant/polyMesh`` is already in the
  moved configuration, so the candidate is *re-baselined*: the body
  ``transform`` in ``constant/dynamicMeshDict`` absorbs the joint motion ``q``
  (translation and rotation, ``rebase_rigid_body``), ``q`` is reset to 0
  (velocities kept) in ``<T>/uniform/rigidBodyMotionState`` and
  ``pointDisplacement`` is reset to 0. Joint chains the re-baseline cannot
  represent are refused (``StepFailure(MISSING_INPUT)``).
* Both sides of the inner interface must move rigidly. The protected pointZone
  of the new mesh is therefore the protected points plus the points of the
  region's ``region_inner`` patch (a region point at weight < 1 would shear
  the interface). The zones are rewritten every event (point numbering
  changes; FINDINGS A).
* The flux of new faces is rebuilt and not divergence free (transfer.py); the
  restart test and the first chunk after the event run with nCorrectors >= 2.

Limits (documented, enforced)
-----------------------------
Single region. A second event on a mesh that already carries the non-conformal interfaces of an
earlier event rebuilds the earlier region (``_split_restitch``): the retained side's
``nonConformal_*`` patches stay, the old region side is replaced and the couples are recreated. When the
body has come within ``grow_trigger * outerDistance`` of the window edge the region grows with the body
(``_grow_restitch``: the whole first retained ring plus the cells near the body; a wall is reached only when
it is far from the body and has no prism layers).
The recovery ladder's growth or smoothing of such a window is still refused with ``StepFailure(QUALITY)``.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np
from scipy import sparse

from foamflow.services.dynamic_mesh.remesh import acceptance
from foamflow.services.dynamic_mesh.remesh import assemble as asm
from foamflow.services.dynamic_mesh.remesh import extract as ext
from foamflow.services.dynamic_mesh.remesh import field_rules as fr
from foamflow.services.dynamic_mesh.remesh import window_rules as wr
from foamflow.services.dynamic_mesh.remesh import joint_rebase as _jr
from foamflow.services.dynamic_mesh.remesh import multibody as mbd
from foamflow.services.dynamic_mesh.remesh import ownership as ownr
from foamflow.services.dynamic_mesh.remesh import sizing
from foamflow.services.dynamic_mesh.remesh import thin_geometry
from foamflow.services.dynamic_mesh.remesh import transfer as trf
from foamflow.services.dynamic_mesh.remesh import flux_transfer
from foamflow.services.dynamic_mesh.remesh import morph
from foamflow.services.dynamic_mesh.remesh import zones as zn
from foamflow.services.dynamic_mesh.remesh.case_zones import recap_outer_distance
from foamflow.services.dynamic_mesh.remesh.contracts import (
    BodySpec, ConservationDelta, FailureClass, Generator, Patch, PolyMeshTopology, RegionRebuildRequest, RegionRebuildResult,
    WallContactParameters, ZoneParameters, ZoneSet,
)
from foamflow.services.dynamic_mesh.remesh.driver import (
    RemeshDriver, TriggerThresholds, make_trigger, parse_checkmesh_output,
)
from foamflow.services.dynamic_mesh.remesh.polymesh_io import (
    _find_file, _read_points, mesh_dir, read_polymesh, write_polymesh, write_zones,
)
from foamflow.services.dynamic_mesh.remesh.recovery import (
    AttemptPlan, EventContext, RecoveryController, RestartRequirements, StepFailure,
    TransferResult, ValidationReport, ValidationThresholds, WindowSelection, remesh_root,
)
from foamflow.services.dynamic_mesh.remesh import windows as win
from foamflow.services.dynamic_mesh.remesh.wsl_runner import (
    WslExecutor, WslSolverRunner, find_block, get_block_entry, get_entry, is_yes, latest_time, set_block_entry,
    time_dirs,
)

NCC_LOG = 'log.createNonConformalCouples'
MAPPING_LEVELS = {'conservative': 1, 'inverseDistance': 2, 'cellPoint': 0, 'nearest': 0}
# Interface-coverage gate per region generator: (eps, delta) of ``assemble.coverage``. A snapped or
# unstructured region does not reproduce the retained side exactly (convex corners of a snapped
# interface read coverage 0.9999 and a gap of ~0.1 cell), yet OpenFOAM's own stitcher accepts it; the
# solver-side stitching log (``stitch_coverage_problems``) is the authoritative check. Identity and
# structured regions (Generator.UNKNOWN, the test mesher) keep the strict defaults.
STRICT_COVERAGE = (1e-6, 0.01)
COVERAGE_TOLERANCE = {Generator.SNAPPY: (5e-3, 0.5), Generator.GMSH: (5e-3, 0.5)}
_NUMF = r'([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)'
_REGION_PATCHES = (asm.REGION_SIDE_INNER, asm.REGION_SIDE_OUTER, ext.INNER_PATCH, ext.OUTER_PATCH)


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

@dataclass
class StepsConfig:
    bodies: list                                   # list[BodySpec]
    zone_params: ZoneParameters = field(default_factory=ZoneParameters)
    wall_contact: WallContactParameters = field(default_factory=WallContactParameters)   # layered walls, narrowing, contact stops
    u_ref: float = 1.0                             # momentum normalisation speed (nonzero)
    rho_ref: float = 1.0                           # 1 for kinematic (incompressible) solvers
    velocity_field: str = 'U'
    restart_steps: int = 3                         # short restart test; 0 disables it
    restart_blowup_factor: float = 10.0            # |U|max after / before the test
    field_bounds: dict = field(default_factory=dict)   # name -> (lo, hi), on top of transfer defaults
    generator: Generator = Generator.UNKNOWN
    backend_settings: dict = field(default_factory=dict)
    ncc_timeout: float = 900.0
    checkmesh_timeout: float = 600.0
    pointdisplacement_name: str = 'pointDisplacement'
    coverage_eps: Optional[float] = None           # None: COVERAGE_TOLERANCE[generator] or the strict default
    coverage_delta: Optional[float] = None
    # growing restitch window (a later event moves with the body; see ``RealRemeshSteps._grow_restitch``):
    # grow when the body is closer than ``grow_trigger * outerDistance`` to the window edge, then take every
    # retained cell within ``grow_target * outerDistance`` of the body (plus the whole first ring)
    grow_window: bool = True
    grow_trigger: float = 1.25
    grow_target: float = 2.0
    # experiment (wave 4, 2dwall; OFF: measured worse on t2-wall.L.approach-g0.5, see contact_case.wall_corridor_points):
    # a growing window also takes the cells along the path from the body to the nearest wall layer top
    grow_wall_corridor: bool = False
    # a grown window may take the cells of a wall that is far from the body (beyond ``grow_target *
    # outerDistance``) and carries no prism layers (open item 2: B03's window reached the tank lid behind the
    # falling sphere and could no longer grow); False keeps every wall out
    grow_through_walls: bool = True
    # FA-A76-13: body-layer acceptance of a released rebuild (ownership.COVERAGE_MIN, FIRST_CELL_TOL, WALL_ERROR_TOL)
    layer_coverage_min: float = 0.9
    first_cell_tol: float = 0.10
    wall_error_tol: float = 0.25
    layer_aspect: float = 0.3      # a wall whose cells are thinner than this x their face size has layers
    # compressible field transfer (transfer.py): 'auto' = mass-weighted U/T where rho is available, 'on' warns
    # when it is not, 'off' = component-wise; gas_constant (specific R) gives rho = p/(R T) when rho is not
    # written; cv (specific heat) puts T on the total-energy basis
    compressible_transfer: str = 'auto'
    gas_constant: Optional[float] = None
    cv: Optional[float] = None
    # what the transfer preserves when the rebuilt window's volume differs from the removed cells' volume:
    # 'preserveConstants' (uniform fields stay uniform, the integral follows the volume) or 'conserveIntegral'
    volume_policy: str = 'preserveConstants'
    # accuracy of the transfer onto the rebuilt window: 'first' (volume-weighted mean) or 'second' (limited gradient on
    # the exact supermesh, transfer_order2.py); dt_after_event 'courant' reduces the step to the rebuilt cells' limit
    transfer_order: str = 'first'
    dt_after_event: str = 'off'
    # WP1.5 (flux_transfer.py): write Uf / Uf_0 / phi on the rebuilt window, divergence free with the retained
    # interface fluxes fixed. Off = today's behaviour (the solver rebuilds Uf from U and projects everywhere).
    flux_transfer: bool = False
    keep_rate_state: bool = False        # transfer interpolates CrankNicolson ddt0 fields instead of dropping them
    sharpen_interface: bool = True       # VoF alpha interface sharpened on the rebuilt window (field_rules.vof_rule)
    # C1 narrow gaps: a body-to-wall or body-to-body passage in the window narrower than ``gap_cells`` old cell sizes
    # sets snappy ``gapLevelIncrement`` 1 for the rebuild (``auto_gap_refinement``; an explicit backend setting wins)
    gap_cells: float = 3.0
    auto_gap_refinement: bool = True
    # L5 layer size jump: when the rebuilt cells next to the protected interface are more than this many times the
    # thickness of the protected cell behind it, the inner interface gets extra levels (1 per halving, at most 2)
    max_layer_size_jump: float = 4.0
    # WP2.3 bounded windows (``remesh/windows.py``): fine window cells farther than ``window_release_distance`` x
    # outerDistance from the body (never inside ``grow_target * (1 + window_release_hysteresis)``) return to the
    # background sizing, one level per event; 0 = off (today's behaviour). ``max_total_cells`` > 0 stops the run with
    # the named ``budget`` stop when the mesh would hold more cells; 0 = off.
    window_release_distance: float = 0.0     # the settings default is 3 (remesh_settings.py); a bare config stays off
    window_release_hysteresis: float = win.DEFAULT_HYSTERESIS
    max_total_cells: int = 0
    # S1 target sizes come from the case's own mesh (see ``_interior_target_sizes``), not from the last rebuild
    interior_from_original: bool = True
    # WP2.1/2.2 (``remesh/ownership.py``): release the protected zone into the window and rebuild the body's layers
    # there; count / first thickness / expansion 0 = measured from the mesh
    rebuild_body_layers: bool = False
    body_layer_count: int = 0
    body_layer_first: float = 0.0
    body_layer_expansion: float = 0.0
    # Acceptance setting (acceptance.py): base relative volume mismatch of the replaced region; None: volume_rtol() decides
    volume_rtol_override: Optional[float] = None

    def volume_rtol(self) -> float:
        """Allowed relative volume difference between the removed window and the rebuilt region. A snapped
        or unstructured region follows the interface only to its tolerance (about 3e-6 measured), the
        non-conformal coupling absorbs the rest; the conservative transfer matches the integrals exactly."""
        if self.volume_rtol_override is not None:        # the Acceptance setting, when it was changed from its default
            return self.volume_rtol_override
        return 1e-6 if self.generator == Generator.UNKNOWN else 1e-3

    def coverage_kwargs(self) -> dict:
        eps, delta = COVERAGE_TOLERANCE.get(self.generator, STRICT_COVERAGE)
        return {'eps': self.coverage_eps if self.coverage_eps is not None else eps,
                'delta': self.coverage_delta if self.coverage_delta is not None else delta}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def _retained_interfaces(mesh: PolyMeshTopology, pairs) -> PolyMeshTopology:
    """Surface of the retained interface patches, ``pairs`` = ``((retained patch, region name), ...)``: one patch per
    pair under the region name, faces reversed so that they face out of the region like the region boundary."""
    faces, patches = [], []
    for iface, name in pairs:
        p = mesh.patch(iface)
        start = len(faces)
        faces.extend(np.asarray(mesh.faces[i], dtype=np.int64)[::-1] for i in range(p.startFace, p.startFace + p.nFaces))
        patches.append(Patch(name, 'patch', start, len(faces) - start))
    used = np.unique(np.concatenate(faces)) if faces else np.zeros(0, dtype=np.int64)
    pm = np.full(mesh.nPoints, -1, dtype=np.int64)
    pm[used] = np.arange(used.size)
    return PolyMeshTopology(points=mesh.points[used].copy(), faces=[pm[f] for f in faces],
                            owner=np.zeros(0, dtype=np.int64), neighbour=np.zeros(0, dtype=np.int64),
                            patches=patches)


def _read_text(path: str) -> str:
    # R11.14 A2.2: a binary file (a result time or mesh a binary run wrote) is read as its exact
    # ASCII text, so the text edits below never pass raw bytes through UTF-8
    with open(path, 'rb') as fh:
        raw = fh.read()
    from foamflow.openfoam import foam_binary
    if foam_binary.is_binary_bytes(raw[:8192]):
        return foam_binary.ascii_text_of_bytes(raw, path)
    return raw.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\r', '\n')


_BINARY_FORMAT_RE = re.compile(r'format\s+binary\s*;')


def _read_field_text(path: str) -> str:
    """A field file of a result time as ascii text (FF-1114r). A ``format binary`` file (the solver writes one when
    controlDict ``writeFormat`` is binary) is read as latin-1 bytes and its raw lists become ascii
    (``transfer.binary_to_ascii``), so a regex edit and the ascii file written from it never carry raw bytes."""
    with open(path, 'rb') as fh:
        raw = fh.read()
    if path.endswith('.gz') or raw[:2] == b'\x1f\x8b':
        import gzip
        raw = gzip.decompress(raw)
    head = raw[:4096].decode('latin-1')
    if _BINARY_FORMAT_RE.search(head):
        return trf.binary_to_ascii(raw.decode('latin-1'), path)
    return raw.decode('utf-8', errors='replace')


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='\n', encoding='utf-8') as fh:
        fh.write(text)


def _outer_distance(case_dir: str) -> Optional[float]:
    """Smallest ``outerDistance`` of the rigidBodyMotion bodies in constant/dynamicMeshDict (None when absent)."""
    try:
        text = _read_text(os.path.join(case_dir, 'constant', 'dynamicMeshDict'))
    except OSError:
        return None
    vals = [float(v) for v in re.findall(r'outerDistance\s+([-+0-9.eE]+)\s*;', text)]
    return min(vals) if vals else None


def _has_layers(mesh: PolyMeshTopology, patch: Patch, volumes: np.ndarray, aspect: float) -> bool:
    """True when the cells on ``patch`` are prism layers: their median thickness (volume / face area) is under
    ``aspect`` x the face size (sqrt of its area). A snappy cell without layers has about 1."""
    if not patch.nFaces:
        return False
    sf, _ = ext.face_geometry(mesh.points, mesh.faces[patch.startFace:patch.startFace + patch.nFaces])
    area = np.linalg.norm(sf, axis=1)
    cells = mesh.owner[patch.startFace:patch.startFace + patch.nFaces]
    ok = area > 0
    if not ok.any():
        return False
    ratio = volumes[cells[ok]] / area[ok] / np.sqrt(area[ok])
    return bool(np.median(ratio) < aspect)


def _cell_centres(mesh: PolyMeshTopology) -> np.ndarray:
    """Mean of the face centres of every cell (the estimate ``extract.cell_volumes`` starts from)."""
    nC, nI = mesh.nCells, mesh.nInternalFaces
    _, cf = ext.face_geometry(mesh.points, mesh.faces)
    cnt = np.bincount(mesh.owner, minlength=nC) + np.bincount(mesh.neighbour, minlength=nC)
    cc = np.zeros((nC, 3))
    for d in range(3):
        cc[:, d] = np.bincount(mesh.owner, weights=cf[:, d], minlength=nC) +             np.bincount(mesh.neighbour, weights=cf[:nI, d], minlength=nC)
    return cc / np.maximum(cnt, 1)[:, None]


def load_current_mesh(case_dir: str, time_name: str) -> PolyMeshTopology:
    """The mesh the solver had at ``time_name`` (moved points) with the zones of constant/polyMesh."""
    mesh = read_polymesh(case_dir)
    d = os.path.join(case_dir, time_name, 'polyMesh')
    if os.path.isfile(os.path.join(d, 'points')) or os.path.isfile(os.path.join(d, 'points.gz')):
        pts = _read_points(d)
        if pts.shape != mesh.points.shape:
            raise StepFailure(FailureClass.MISSING_INPUT,
                              f'{time_name}/polyMesh/points has {len(pts)} points, constant/polyMesh {mesh.nPoints}')
        mesh.points = pts
    return mesh


def _cell_point_matrix(mesh: PolyMeshTopology):
    rows, cols = [], []
    own, nei = mesh.owner, mesh.neighbour
    nI = mesh.nInternalFaces
    for f, face in enumerate(mesh.faces):
        fa = np.asarray(face, dtype=np.int64)
        rows.append(np.full(fa.size, own[f], dtype=np.int64))
        cols.append(fa)
        if f < nI:
            rows.append(np.full(fa.size, nei[f], dtype=np.int64))
            cols.append(fa)
    r, c = np.concatenate(rows), np.concatenate(cols)
    return sparse.csr_matrix((np.ones(r.size, dtype=np.int8), (r, c)), shape=(mesh.nCells, mesh.nPoints))


def _grow_window(mesh: PolyMeshTopology, cells: np.ndarray, protected: np.ndarray, target: int) -> np.ndarray:
    """Add point-connected rings (never protected cells) until at least ``target`` cells, then close the pinches.

    A ring that stops at a stair corner can leave two window cells that touch only along an edge with the two
    other cells around that edge outside the window. The window's boundary then uses that edge four times (a
    non-manifold surface that no region mesher accepts: 1776 bad edges on the stair-cased sphere). The pinches
    are closed by :func:`_close_pinches` before the window is returned.
    """
    B = _cell_point_matrix(mesh)
    BT = B.T.tocsr()
    inwin = np.zeros(mesh.nCells, dtype=bool)
    inwin[cells] = True
    block = np.zeros(mesh.nCells, dtype=bool)
    block[protected] = True
    for _ in range(100):
        if int(inwin.sum()) >= target:
            break
        reach = (B @ (BT @ inwin.astype(np.int8))) > 0
        new = reach & ~inwin & ~block
        if not new.any():
            break
        inwin |= new
    return _close_pinches(mesh, np.flatnonzero(inwin).astype(np.int64), protected, locked=cells)


def _boundary_edge_faces(mesh: PolyMeshTopology, inwin: np.ndarray) -> dict:
    """{undirected edge: [face ids]} over the faces of the window's boundary surface: faces between a window
    cell and a non-window cell, and the domain-boundary faces of window cells."""
    nI = mesh.nInternalFaces
    own = mesh.owner
    sel = np.zeros(mesh.nFaces, dtype=bool)
    sel[:nI] = inwin[own[:nI]] != inwin[mesh.neighbour]
    sel[nI:] = inwin[own[nI:]]
    edges: dict = {}
    for f in np.flatnonzero(sel):
        fa = mesh.faces[f]
        n = len(fa)
        for k in range(n):
            a, b = int(fa[k]), int(fa[(k + 1) % n])
            edges.setdefault((a, b) if a < b else (b, a), []).append(int(f))
    return edges


def _close_pinches(mesh: PolyMeshTopology, cells: np.ndarray, protected: np.ndarray, locked: np.ndarray,
                   max_rounds: int = 25) -> np.ndarray:
    """Make the window's boundary surface manifold: no edge shared by more than two boundary faces.

    At such an edge two window cells touch diagonally. The two outside cells there are added to the window
    unless protected; if both are protected one of the two window cells (never one of ``locked``, the cells the
    window had before it grew) is dropped. Returns the cell ids of the closed window.
    """
    nI = mesh.nInternalFaces
    inwin = np.zeros(mesh.nCells, dtype=bool)
    inwin[cells] = True
    block = np.zeros(mesh.nCells, dtype=bool)
    block[protected] = True
    keep = np.zeros(mesh.nCells, dtype=bool)
    keep[locked] = True
    for _ in range(max_rounds):
        pinches = [fl for fl in _boundary_edge_faces(mesh, inwin).values() if len(fl) > 2]
        if not pinches:
            break
        for fl in pinches:
            outside, inside = set(), set()
            for f in fl:
                o = int(mesh.owner[f])
                n = int(mesh.neighbour[f]) if f < nI else -1
                if f >= nI:
                    inside.add(o)
                elif inwin[o]:
                    inside.add(o)
                    outside.add(n)
                else:
                    inside.add(n)
                    outside.add(o)
            free = [c for c in outside if not block[c]]
            if free and len(free) == len([c for c in outside]):
                for c in free:
                    inwin[c] = True
            elif free:
                for c in free:
                    inwin[c] = True
            else:
                drop = [c for c in inside if not keep[c]]
                if drop:
                    inwin[drop[0]] = False
    return np.flatnonzero(inwin).astype(np.int64)


def _add_rings(mesh: PolyMeshTopology, cells: np.ndarray, block: np.ndarray, rings: int) -> np.ndarray:
    """``cells`` plus ``rings`` point-connected rings of cells that are not ``block`` (a boolean cell mask), with the
    pinches closed. The recovery asks for it when the backend refused the window's geometry: the cut moves outwards."""
    if rings <= 0:
        return cells
    B = _cell_point_matrix(mesh)
    BT = B.T.tocsr()
    inwin = np.zeros(mesh.nCells, dtype=bool)
    inwin[cells] = True
    for _ in range(rings):
        reach = (B @ (BT @ inwin.astype(np.int8))) > 0
        new = reach & ~inwin & ~block
        if not new.any():
            break
        inwin |= new
    return _close_pinches(mesh, np.flatnonzero(inwin).astype(np.int64), np.flatnonzero(block), locked=cells)


def _smooth_window(mesh: PolyMeshTopology, cells: np.ndarray, protected: np.ndarray) -> np.ndarray:
    """Fill retained cells with at least two thirds of their face neighbours in the window."""
    nC, nI = mesh.nCells, mesh.nInternalFaces
    inwin = np.zeros(nC, dtype=bool)
    inwin[cells] = True
    block = np.zeros(nC, dtype=bool)
    block[protected] = True
    nf = np.zeros(nC)
    for f, face in enumerate(mesh.faces):
        nf[mesh.owner[f]] += 1
    nf[mesh.neighbour] += 1
    for _ in range(10):
        cnt = np.bincount(mesh.owner[:nI], weights=inwin[mesh.neighbour].astype(float), minlength=nC) + \
            np.bincount(mesh.neighbour, weights=inwin[mesh.owner[:nI]].astype(float), minlength=nC)
        fill = ~inwin & ~block & (3.0 * cnt >= 2.0 * nf)
        if not fill.any():
            break
        inwin |= fill
    return np.flatnonzero(inwin).astype(np.int64)


# -- rigid-body re-baseline ------------------------------------------------

_TRANSLATION = {'Px': 0, 'Py': 1, 'Pz': 2}
_ROTATION = ('Rx', 'Ry', 'Rz')


def _joint_types(body_dict: dict) -> list:
    j = body_dict.get('joint')
    if j is None:
        return []
    jt = j.get('type') if isinstance(j, dict) else None
    if jt == 'composite':
        return [x.get('type') for x in j.get('joints', [])]
    return [jt]


def read_dynamic_mesh_bodies(case_dir: str) -> dict:
    """{body: {'patches': [...], 'joints': [...], 'raw': dict}} from constant/dynamicMeshDict (rigidBodyMotion)."""
    from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
    path = os.path.join(case_dir, 'constant', 'dynamicMeshDict')
    d = ParsedParameterFile(path).content
    coeffs = (d.get('mover') or {}).get('rigidBodyMotionCoeffs') or d.get('rigidBodyMotionCoeffs') or {}
    out = {}
    for name, bd in (coeffs.get('bodies') or {}).items():
        out[name] = {'patches': list(bd.get('patches', [])), 'joints': _joint_types(bd), 'raw': bd}
    return out


def _parse_floats(s: str) -> list:
    return [float(x) for x in re.findall(r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', s)]


_AXIS = {'Px': (1.0, 0.0, 0.0), 'Py': (0.0, 1.0, 0.0), 'Pz': (0.0, 0.0, 1.0),
         'Rx': (1.0, 0.0, 0.0), 'Ry': (0.0, 1.0, 0.0), 'Rz': (0.0, 0.0, 1.0)}


def _rodrigues(axis, angle: float) -> np.ndarray:
    """OpenFOAM ``Ra(axis, angle)``: the standard right-handed rotation matrix (row major)."""
    a = np.asarray(axis, dtype=float)
    c, s = np.cos(angle), np.sin(angle)
    K = np.array([[0.0, -a[2], a[1]], [a[2], 0.0, -a[0]], [-a[1], a[0], 0.0]])
    return c * np.eye(3) + (1.0 - c) * np.outer(a, a) + s * K


def _compose(A, B):
    """OpenFOAM ``spatialTransform::operator&``: (E_A E_B, r_B + r_A & E_B). B is applied first."""
    return A[0] @ B[0], B[1] + A[1] @ B[0]


def _joint_transform(jt: str, q: float):
    """``joint::jcalc`` X: Px -> Xt(q e), Rz -> Xrz(q) = (Rz(-q), 0)."""
    ax = np.asarray(_AXIS[jt])
    if jt in _TRANSLATION:
        return np.eye(3), ax * q
    return _rodrigues(ax, -q), np.zeros(3)


def body_pose_transform(E0, r0, joints: list, q: list):
    """X0 of the body relative to its parent: ``J_n(q_n) & ... & J_1(q_1) & XT`` (rigidBodyModel::join)."""
    X = (np.asarray(E0, dtype=float).reshape(3, 3), np.asarray(r0, dtype=float))
    for jt, qi in zip(joints, q):
        X = _compose(_joint_transform(jt, qi), X)
    return X


def _fmt_num(x: float) -> str:
    return f'{float(x) + 0.0:.15g}'


def _state_vector(st: str, key: str):
    """(match, values) of ``key N ( v ... );`` or ``key N { v };`` in a state file, or (None, None)."""
    m = re.search(r'(?m)^' + key + r'\s+(\d+)\s*(?:\(([^)]*)\)|\{([^}]*)\})\s*;', st)
    if not m:
        return None, None
    n = int(m.group(1))
    vals = _parse_floats(m.group(2)) if m.group(2) is not None else _parse_floats(m.group(3)) * n
    return m, vals


def rebase_rigid_body(live_case: str, cand: str, time_name: str) -> dict:
    """Re-baseline rigidBodyMotion in the candidate at the moved configuration.

    The candidate's mesh is the moved mesh, so every joint coordinate must be 0 there while the bodies
    stay where they are: the body ``transform`` becomes the pose ``J_n(q_n) & ... & J_1(q_1) & XT`` at the
    state ``q`` (``rigidBodyModel::join``, ``forwardDynamics``), ``q`` is reset to 0, and the joints that
    act after another joint are re-expressed so the same motion continues from there. The algebra, the
    joint types it covers (P*, R*, Rs, Pxyz, Rxyz / Rzyx / Ryxz, composite, floating) and what it refuses
    (a rotation about an axis that moves with a later translation off that axis, joints that depend on
    time or on another joint's coordinate) are in ``joint_rebase``; the joint block of the candidate's
    ``dynamicMeshDict`` is rewritten only when an axis or type changes. Velocities (``qDot``, ``qDdot``)
    are carried into the new coordinates. A refused chain raises ``StepFailure(MISSING_INPUT)``.
    Returns a summary per body.
    """
    dm = os.path.join(live_case, 'constant', 'dynamicMeshDict')
    if not os.path.isfile(dm):
        return {}
    text = _read_text(dm)
    if 'rigidBodyMotion' not in text:
        return {}
    st_path = os.path.join(live_case, time_name, 'uniform', 'rigidBodyMotionState')
    if not os.path.isfile(st_path):
        raise StepFailure(FailureClass.MISSING_INPUT, f'{time_name}/uniform/rigidBodyMotionState is missing',
                          [f'{time_name}/uniform/rigidBodyMotionState'])
    st = _read_text(st_path)
    mq, q = _state_vector(st, 'q')
    if mq is None:
        raise StepFailure(FailureClass.MISSING_INPUT, 'rigidBodyMotionState has no q entry')
    _, qd = _state_vector(st, 'qDot')
    _, qdd = _state_vector(st, 'qDdot')
    bodies = read_dynamic_mesh_bodies(live_case)
    new_text = text
    i = 0
    summary = {}
    new_qd, new_qdd = (list(qd) if qd else None), (list(qdd) if qdd else None)
    for name, info in bodies.items():
        try:
            elems = _jr.parse_joint(info['raw'].get('joint'))
        except _jr.JointRebaseError as exc:
            raise StepFailure(FailureClass.MISSING_INPUT, f'body {name}: {exc}')
        n = _jr.n_dof(elems)
        qb = q[i:i + n]
        if len(qb) != n:
            raise StepFailure(FailureClass.MISSING_INPUT, f'q has {len(q)} entries, joints define more')
        tm = re.search(r'(?s)(\b' + re.escape(name) + r'\b\s*\{.*?\btransform\s*)\(\s*([^)]*)\)\s*\(([^)]*)\)\s*;',
                       new_text)
        if tm is None:
            raise StepFailure(FailureClass.MISSING_INPUT, f'body {name}: no "transform (R) (t);" in dynamicMeshDict')
        E0 = _parse_floats(tm.group(2))
        if len(E0) != 9:
            raise StepFailure(FailureClass.MISSING_INPUT, f'body {name}: transform tensor has {len(E0)} entries')
        r0 = _parse_floats(tm.group(3))
        try:
            res = _jr.rebase_chain(elems, (np.array(E0).reshape(3, 3), np.array(r0)), qb,
                                   new_qd[i:i + n] if new_qd is not None else [0.0] * n,
                                   new_qdd[i:i + n] if new_qdd is not None else None)
        except _jr.JointRebaseError as exc:
            raise StepFailure(FailureClass.MISSING_INPUT, f'body {name}: {exc}')
        E1, r1 = res.XT
        if new_qd is not None:
            new_qd[i:i + n] = res.qDot
        if new_qdd is not None and res.qDdot is not None:
            new_qdd[i:i + n] = res.qDdot
        new_text = new_text[:tm.start()] + tm.group(1) + '(' + ' '.join(_fmt_num(x) for x in E1.ravel()) + ') (' +             ' '.join(_fmt_num(x) for x in r1) + ');' + new_text[tm.end():]
        if res.changed:
            try:
                new_text = _jr.replace_joint_block(new_text, name, res.elems)
            except _jr.JointRebaseError as exc:
                raise StepFailure(FailureClass.MISSING_INPUT, f'body {name}: {exc}')
        summary[name] = {'shift': (r1 - np.array(r0)).tolist(), 'transform_translation': r1.tolist(),
                         'transform_rotation': E1.ravel().tolist(), 'q': list(qb),
                         'joints_rewritten': bool(res.changed), 'notes': list(res.notes)}
        i += n
    if i != len(q):
        raise StepFailure(FailureClass.MISSING_INPUT, f'q has {len(q)} entries, joints define {i}')
    _write_text(os.path.join(cand, 'constant', 'dynamicMeshDict'), new_text)
    new_state = st
    for key, vals, new in (('qDdot', qdd, new_qdd), ('qDot', qd, new_qd)):
        if vals is not None and new is not None and list(vals) != list(new):
            m, _ = _state_vector(new_state, key)
            new_state = new_state[:m.start()] + f'{key.ljust(15)} {len(new)} ( ' +                 ' '.join(_fmt_num(x) for x in new) + ' );' + new_state[m.end():]
    mq, _ = _state_vector(new_state, 'q')
    zeros = ' '.join('0' for _ in q)
    new_state = new_state[:mq.start()] + f'q               {len(q)} ( {zeros} );' + new_state[mq.end():]
    _write_text(os.path.join(cand, time_name, 'uniform', 'rigidBodyMotionState'), new_state)
    return summary


_STITCH_BLOCK = re.compile(
    r'source patch (\S+) with \d+ faces and \.\.\.\s*target patch (\S+) with \d+ faces\s*'
    r'Source min/average/max coverage = ' + _NUMF + r'/' + _NUMF + r'/' + _NUMF + r'\s*'
    r'Target min/average/max coverage = ' + _NUMF + r'/' + _NUMF + r'/' + _NUMF)


def stitch_coverage(log_text: str) -> list:
    """OpenFOAM's own coverage of every non-conformal couple, from a solver log (``patchToPatch`` blocks).

    Returns ``[{'source', 'target', 'source_min', 'target_min', 'source_avg', 'target_avg'}]`` for the last block of each couple.
    ``checkMesh`` does not stitch (its ``nonConformalError`` patches always list 0 faces), so the solver
    log is where OpenFOAM reports what its stitcher found.
    """
    seen = {}
    for m in _STITCH_BLOCK.finditer(log_text):
        seen[(m.group(1), m.group(2))] = {'source': m.group(1), 'target': m.group(2),
                                          'source_min': float(m.group(3)), 'target_min': float(m.group(6)),
                                          'source_avg': float(m.group(4)), 'target_avg': float(m.group(7))}
    return list(seen.values())


def stitch_coverage_problems(log_text: str, eps: float) -> list:
    """Couples whose area-averaged stitched coverage is below ``1 - eps`` on either side (empty: accepted).

    The per-face minimum is not gated: a snapped corner face can be partly uncovered while the interface as
    a whole is covered to 0.9999 and the stitcher still takes it."""
    return [f"{c['source']}|{c['target']}: average coverage {c['source_avg']:.6f} / {c['target_avg']:.6f}"
            for c in stitch_coverage(log_text) if min(c['source_avg'], c['target_avg']) < 1.0 - eps]


# --------------------------------------------------------------------------
# The steps
# --------------------------------------------------------------------------

@dataclass
class Extracted:
    request: RegionRebuildRequest
    mesh: PolyMeshTopology
    window_cells: np.ndarray
    protected: np.ndarray
    retained: PolyMeshTopology
    retained_cell_map: np.ndarray        # new -> old
    retained_point_map: np.ndarray       # new -> old
    cut: Any
    candidate_dir: str


@dataclass
class Assembled:
    merged: PolyMeshTopology             # before the non-conformal couples
    mesh: PolyMeshTopology               # as written (after createNonConformalCouples)
    coverage: list
    extracted: Extracted
    ncc_pairs: list
    zones_summary: dict = field(default_factory=dict)


class RealRemeshSteps:
    def __init__(self, config: StepsConfig, runner: Optional[WslSolverRunner] = None,
                 executor: Optional[WslExecutor] = None):
        self.cfg = config
        self.runner = runner
        self.exe = executor or (runner.exe if runner is not None else WslExecutor())
        self._mesh_cache: dict = {}
        self.last_transfer_report = None
        self.last_flux_report = None
        self.last_coverage: list = []
        self.last_rebase: dict = {}
        self.last_outer_distance: dict = {}
        self.last_pair_outer: dict = {}
        self.last_assembly: dict = {}
        self._dt_plan = None             # dt_adapt.DtPlan of the last transfer (dt_after_event)
        self._sizing_facts: dict = {}
        self._ref_sizes: dict = {}
        self.last_zone_parameters_used: Optional[dict] = None   # what the zone builder used in this event (narrowing)
        self._wl_cache = None
        self._contact_cache = None
        self._release_report: dict = {}
        # WP2.1/2.2 (ownership.py): the protected zones joined this event's window; the layers to rebuild
        self._released = False
        self._release_skipped = ''
        self._layer_specs: dict = {}

    # -- mesh and zones -------------------------------------------------------
    def _mesh(self, ctx: EventContext) -> PolyMeshTopology:
        f = os.path.join(ctx.case_dir, 'constant', 'polyMesh', 'faces')
        key = (ctx.case_dir, ctx.time_name, os.stat(f).st_mtime_ns if os.path.isfile(f) else 0)
        if key not in self._mesh_cache:
            self._mesh_cache.clear()
            self._mesh_cache[key] = load_current_mesh(ctx.case_dir, ctx.time_name)
        return self._mesh_cache[key]

    def _wall_layers(self, mesh: PolyMeshTopology) -> np.ndarray:
        """Boolean cell mask of the prism-layer stacks on the static walls (all False without them or with
        ``keep_wall_layers`` off). These cells are never part of a buffer or a rebuilt window."""
        zp = self.cfg.zone_params
        if not self.cfg.wall_contact.keep_wall_layers:
            return np.zeros(mesh.nCells, dtype=bool)
        if self._wl_cache is not None and self._wl_cache[0] is mesh:
            return self._wl_cache[1]
        body_patches = {pn for b in self.cfg.bodies for pn in b.patches}
        ids = [np.arange(p.startFace, p.startFace + p.nFaces) for p in mesh.patches
               if p.nFaces and p.type == 'wall' and p.name not in body_patches]
        mask = (zn.wall_layer_cells(zn._Geo(mesh), np.concatenate(ids), zp) if ids
                else np.zeros(mesh.nCells, dtype=bool))
        self._wl_cache = (mesh, mask)
        return mask

    def _contact_check(self, ctx: EventContext, mesh: PolyMeshTopology) -> None:
        """Named stop (C2, C3, C5): a body closer than ``contact_gap_cells`` local cells to a wall (or its layer
        top), another body or an open boundary cannot be remeshed; stop before any zones or candidates."""
        zp, wc = self.cfg.zone_params, self.cfg.wall_contact
        if wc.contact_gap_cells <= 0:
            return
        if self._contact_cache is None or self._contact_cache[0] is not mesh:
            entries = zn.contact_diagnosis(mesh, self.cfg.bodies, zp, None, wc)
            self._contact_cache = (mesh, self._with_stack_under_window(mesh, entries))
        msg = zn.named_stop_from_gap(self._contact_cache[1], wc, ctx.time_name)
        if msg:
            raise StepFailure(FailureClass.CLEARANCE, msg, named_stop=True)
        state, e = self._fit_state(ctx, mesh)
        if state == 'stop':
            raise StepFailure(FailureClass.CLEARANCE, zn.contact_stop_message(
                e, ctx.time_name, 'inside the window-fit gap no window can be rebuilt, and the morph strain of the next step '
                'is over its limit'), named_stop=True)
        msg = self._layer_squeeze_stop(ctx, mesh)                  # 2dwall hook: contact.predicted_layer_squeeze
        if msg:
            raise StepFailure(FailureClass.CLEARANCE, msg, named_stop=True)
        msg = self._body_pair_stop(ctx)                            # 2dwall hook: contact.predicted_body_gaps
        if msg:
            raise StepFailure(FailureClass.CLEARANCE, msg, named_stop=True)

    def _fit_state(self, ctx: EventContext, mesh: PolyMeshTopology) -> tuple:
        """``('rebuild' | 'carry' | 'stop', entry)``: ``contact_case.window_fit_decision`` for the body over a wall layer
        stack at the event's pose; ``('rebuild', None)`` without the predictive morph, a stack or a readable gap."""
        ms = getattr(self, 'morph_settings', None)
        wc = self.cfg.wall_contact
        if ms is None or not ms.predictive or not getattr(self.cfg, 'window_fit_carry', True) or wc.contact_gap_cells <= 0:
            return 'rebuild', None
        layer = self._wall_layers(mesh)
        if not layer.any():
            return 'rebuild', None
        if self._contact_cache is None or self._contact_cache[0] is not mesh:
            entries = zn.contact_diagnosis(mesh, self.cfg.bodies, self.cfg.zone_params, None, wc)
            self._contact_cache = (mesh, self._with_stack_under_window(mesh, entries))
        entry = next((e for e in self._contact_cache[1] if e['kind'] == 'wall' and e['other'] == zn.WALL_LAYER_TOP), None)
        if entry is None:
            return 'rebuild', None
        from foamflow.services.dynamic_mesh.remesh import contact_case as cc, morph as mph
        try:
            s1 = mph.safe_steps(ctx.case_dir, 1, ms.max_strain)[1]
        except (OSError, ValueError, KeyError):
            s1 = None
        fit = cc.window_fit_cells(wc.min_protected_rings if wc.adaptive_narrowing else 0,
                                  self.cfg.zone_params.clearance_factor)
        state = cc.window_fit_decision(entry['cells'], fit, s1, ms.max_strain)
        if state == 'carry':                                        # the wall layer cells must carry the step as well
            try:
                from foamflow.services.dynamic_mesh.remesh import contact as ctm
                r = ctm.predicted_layer_squeeze(ctx.case_dir, layer, 1, ms.max_strain)
            except (OSError, ValueError, KeyError):
                r = None
            if r is not None and r[2]:
                state = 'stop'
        return state, entry

    def defer_event(self, ctx: EventContext, metrics: Optional[dict] = None) -> str:
        """'' or why the driver skips this event and runs the next chunk: the body is inside the window-fit gap, so no
        window can be rebuilt, and the morph still carries the next step (``contact_case.window_fit_decision``)."""
        if (metrics or {}).get('mesh_ok') is False:
            return ''                                               # a mesh that fails its checks is not carried
        state, e = self._fit_state(ctx, self._mesh(ctx))
        if state != 'carry' or e['cells'] < self.cfg.wall_contact.contact_gap_cells:
            return ''                                               # below the contact gap the event runs and stops, named
        return (f"body {e['cells']:.2f} local cells ({e['gap']:.4g} m) above the wall layer stack, inside the window-fit gap: "
                'no window fits, the morph carries the next step')

    def _with_stack_under_window(self, mesh: PolyMeshTopology, entries: list) -> list:
        """``entries`` with the wall layer-top gap re-measured to the stack top that lies under a window interface
        (``contact_case.stack_top_faces``); unchanged without a wall layer stack or such an interface."""
        layer = self._wall_layers(mesh)
        if not layer.any() or not any(p.nFaces and p.name.endswith(('_inner', '_outer')) for p in mesh.patches):
            return entries
        from foamflow.services.dynamic_mesh.remesh import contact_case as cc
        out = []
        for e in entries:
            if e['kind'] == 'wall' and e['other'] == zn.WALL_LAYER_TOP:
                e = cc.layer_top_entry(mesh, layer, self._body_points(mesh), e) or e
            out.append(e)
        return out

    def _body_pair_stop(self, ctx: EventContext) -> str:
        """'' or the named ``contact: body - body`` stop: two moving bodies that the joint state brings below
        ``contact_gap_cells`` local cells within the next chunk (the gap check alone reads the gap at the event, and two
        bodies closing at their joint speed cross the threshold inside one chunk)."""
        wc = self.cfg.wall_contact
        ms = getattr(self, 'morph_settings', None)
        if ms is None or not ms.predictive or len(self.cfg.bodies) < 2 or wc.contact_gap_cells <= 0:
            return ''
        from foamflow.services.dynamic_mesh.remesh import contact as ctm
        n = int(getattr(self, 'chunk_steps_hint', 1) or 1)
        try:
            gaps = ctm.predicted_body_gaps(ctx.case_dir, n)
        except (OSError, ValueError, KeyError, StepFailure):
            return ''
        if not gaps:
            return ''
        for e in (x for x in self._contact_cache[1] if x['kind'] == 'body'):
            g = gaps.get((e['body'], e['other'])) or gaps.get((e['other'], e['body']))
            if not g or e['local'] <= 0.0:
                continue
            k = next((i for i, v in enumerate(g) if v < wc.contact_gap_cells * e['local']), None)
            if k is not None:
                return zn.contact_stop_message(
                    e, ctx.time_name, f'step {k + 1} of the next chunk brings it to {g[k]:.4g} m '
                    f'({g[k] / e["local"]:.2f} local cells), below the contact gap of {wc.contact_gap_cells:g} local cells')
        return ''

    def _layer_squeeze_stop(self, ctx: EventContext, mesh: PolyMeshTopology) -> str:
        """'' or the named ``contact`` stop: the next chunk would squeeze a wall layer cell past the morph strain limit
        (see ``contact.predicted_layer_squeeze``). Off unless the predictive morph is on and the wall has layers."""
        ms = getattr(self, 'morph_settings', None)
        if ms is None or not ms.predictive or not getattr(self.cfg, 'contact_squeeze_stop', True):
            return ''
        layer = self._wall_layers(mesh)
        if not layer.any():
            return ''
        from foamflow.services.dynamic_mesh.remesh import contact as ctm, morph as mph
        n = int(getattr(self, 'chunk_steps_hint', 1) or 1)
        try:
            # only the steps the chunk planner will run: it cuts the chunk where the predicted strain passes the limit, so
            # a squeeze at step 4 of 6 is a 3-step chunk and one more event, not a contact (ladder t2-wall.L.approach-g2:
            # the stop fired 0.27 m from the layer top, the rung goes to 0.125 m)
            n = max(1, min(n, mph.safe_steps(ctx.case_dir, n, ms.max_strain)[0]))
            r = ctm.predicted_layer_squeeze(ctx.case_dir, layer, n, ms.max_strain)
        except (OSError, ValueError, KeyError):
            return ''
        if r is None or not r[2]:
            return ''
        entry = next((e for e in (self._contact_cache[1] if self._contact_cache else [])
                      if e['kind'] == 'wall' and e['other'] == zn.WALL_LAYER_TOP), None)      # the detector's own gap and local size
        if entry is None:
            gap, local = self._layer_top_gap(mesh, layer)           # from the current pose (the time directory's points)
            entry = {'kind': 'wall', 'body': self.cfg.bodies[0].name, 'other': zn.WALL_LAYER_TOP, 'gap': gap,
                     'cells': gap / local if local > 0.0 else float('nan'), 'local': local}
        return zn.contact_stop_message(entry, ctx.time_name, f'step {r[2]} of the next chunk would squeeze wall layer cell '
                                       f'{r[1]} to volume ratio {1.0 - r[0]:.3g} (limit {1.0 - ms.max_strain:.3g}); the '
                                       'layer stack is retained and pinned, so no remesh can cure it')

    def _budget_check(self, ctx: EventContext, total_cells: int, when: str) -> None:
        """Named stop ``budget`` (WP2.3): the mesh holds, or the candidate would hold, more than ``max_total_cells``."""
        msg = win.budget_message(total_cells, self.cfg.max_total_cells, ctx.time_name, when)
        if msg:
            raise StepFailure(FailureClass.QUALITY, msg, named_stop=True)

    def _release_trail(self, mesh: PolyMeshTopology, case_dir: str, centres: np.ndarray, csizes: np.ndarray,
                       boundary: PolyMeshTopology, sizes: np.ndarray, settings: dict):
        """``(csizes', report)``: the old window's cell sizes with the fine cells the body has left coarsened
        (``windows.release_sizes``); unchanged and ``{}`` when ``window_release_distance`` is 0."""
        radius = self._release_radius(case_dir)
        if radius is None:
            return csizes, {}
        bg = self._background_size(boundary, sizes, settings)
        return win.release_sizes(centres, csizes, mesh.points[self._body_points(mesh)], radius, bg)

    def _release_radius(self, case_dir: str):
        return win.effective_release_radius(_outer_distance(case_dir), self.cfg.window_release_distance,
                                            self.cfg.window_release_hysteresis, self.cfg.grow_target)

    @staticmethod
    def _background_size(boundary: PolyMeshTopology, sizes: np.ndarray, settings: dict) -> float:
        sub = settings.get('snappyHexMesh') if isinstance(settings.get('snappyHexMesh'), dict) else {}
        bg = next((float(d[k]) for d in (settings, sub) for k in ('backgroundCellSize', 'background_cell_size')
                   if d.get(k)), None)
        if bg is None:
            from foamflow.services.dynamic_mesh.remesh.backends import default_background
            bg = default_background(boundary, sizes)
        return bg

    def _zones(self, mesh: PolyMeshTopology, time_name: str = ''):
        """(protected {body: cells}, buffer cells, protected point ids {body: ids})."""
        names = {b.name: ZoneSet.PROTECTED_CELLZONE.format(body=b.name) for b in self.cfg.bodies}
        if ZoneSet.BUFFER_CELLZONE in mesh.cellZones and all(n in mesh.cellZones for n in names.values()):
            prot = {b: np.asarray(mesh.cellZones[n], dtype=np.int64) for b, n in names.items()}
            pp = {b: np.asarray(mesh.pointZones.get(ZoneSet.PROTECTED_POINTZONE.format(body=b), []),
                                dtype=np.int64) for b in names}
            return prot, np.asarray(mesh.cellZones[ZoneSet.BUFFER_CELLZONE], dtype=np.int64), pp
        zs = zn.build_zones(mesh, self.cfg.bodies, self.cfg.zone_params, robust=self.cfg.wall_contact)
        self.last_zone_parameters_used = zs.manifest.get('zone_parameters_used')
        if not zs.report.ok:
            named = zn.named_stop_from_zones(zs, time_name)
            if named:
                raise StepFailure(FailureClass.CLEARANCE, named, named_stop=True)
            failed = [r for r in zs.report.rules if not r.passed]
            text = '; '.join(f'{r.rule}: {r.detail}' for r in failed)
            clearance = any('clearance' in r.rule for r in failed)
            raise StepFailure(FailureClass.CLEARANCE if clearance else FailureClass.MISSING_INPUT,
                              f'zone construction failed: {text}')
        return zs.protected, zs.buffer, zs.protected_points

    def _has_ncc(self, mesh: PolyMeshTopology) -> bool:
        return any(p.nFaces and p.name in (ext.INNER_PATCH, asm.REGION_SIDE_INNER, ext.OUTER_PATCH,
                                           asm.REGION_SIDE_OUTER) for p in mesh.patches)

    # -- body ownership (ownership.py, planning/remesh_p0/ZONE_OWNERSHIP.md) ------------------------------
    def _release_state(self, mesh: PolyMeshTopology) -> bool:
        """A mesh of an earlier released event: non-conformal couples, but no inner one (the body is in the region)."""
        return self._has_ncc(mesh) and not any(
            p.nFaces and p.name in (ext.INNER_PATCH, asm.REGION_SIDE_INNER) for p in mesh.patches)

    def _release_blocker(self, mesh: PolyMeshTopology, prot: dict) -> str:
        """'' or why the protected zones cannot join the window (rule R1): two bodies' zones touch, or a zone shares
        a cell ring with a static wall's layer stack."""
        lab = np.full(mesh.nCells, -1, dtype=np.int64)
        for i, c in enumerate(prot.values()):
            lab[np.asarray(c, dtype=np.int64)] = i
        nI = mesh.nInternalFaces
        o, n = mesh.owner[:nI], mesh.neighbour
        lo, ln = lab[o], lab[n]
        if ((lo >= 0) & (ln >= 0) & (lo != ln)).any():
            return 'the protected zones of two bodies touch'
        lay = self._wall_layers(mesh)
        inp = lab >= 0
        if lay.any() and ((inp[o] & lay[n]) | (inp[n] & lay[o])).any():
            return 'a protected zone shares a cell ring with the layer stack of a static wall'
        return ''

    def _body_layer_specs(self, ctx: EventContext, mesh: PolyMeshTopology) -> dict:
        """Layer spec per body patch: measured once on the case's own mesh (kept in the remesh folder), then the
        settings' overrides (0 = measured)."""
        path = os.path.join(remesh_root(ctx.case_dir), 'body_layers.json')
        measured = ownr.load_specs(path)
        if not measured:
            patches = [pn for b in self.cfg.bodies for pn in b.patches]
            measured = ownr.measure_layers(mesh, patches, self.cfg.zone_params)
            if measured:
                try:
                    ownr.save_specs(path, measured)
                except OSError:
                    pass
        return ownr.resolve_specs(measured, self.cfg.body_layer_count, self.cfg.body_layer_first,
                                  self.cfg.body_layer_expansion)

    def _decide_release(self, ctx: EventContext, mesh: PolyMeshTopology, prot: dict) -> None:
        """Set ``_released``: this event's window takes the protected zones with it (setting on and not blocked, or the
        mesh is already in the released state, which has no inner couple to fall back on)."""
        self._released, self._release_skipped, self._layer_specs = False, '', {}
        state = self._release_state(mesh)
        if not (state or (self.cfg.rebuild_body_layers and not self._has_ncc(mesh))):
            return
        if not state:
            why = self._release_blocker(mesh, prot)
            if why:
                self._release_skipped = why
                return
        self._released = True
        self._layer_specs = self._body_layer_specs(ctx, mesh)

    # -- select_window --------------------------------------------------------
    def _check_buffer_left(self, ctx: EventContext, mesh: PolyMeshTopology) -> None:
        """Stop an event that cannot help: the body is already inside ``outerDistance`` of the window's edge.

        rigidBodyMotion moves every point closer than ``outerDistance`` to the body patch by a weight. A later event
        rebuilds exactly the earlier region and keeps its outer interface, so once the body is that close the
        retained cells next to the interface are being dragged and no rebuild of the region undoes it (measured on
        the fast cube: skewness 20-50 and negative volumes within 0.2 s of the second event). The stop leaves the
        case at the last accepted state with the reason; the cure is a thicker buffer (``min_buffer_cells``)."""
        od = _outer_distance(ctx.case_dir)
        outer = next((p for p in mesh.patches if p.name == asm.REGION_SIDE_OUTER), None)
        if od is None or outer is None or not outer.nFaces:
            return
        ids = self._body_points(mesh)
        if ids.size == 0:
            return
        from scipy.spatial import cKDTree
        body = mesh.points[ids]
        edge = self._moving_edge_points(mesh, outer)
        if not edge.size:
            return
        clearance = float(cKDTree(edge).query(body)[0].min())
        if clearance < od * (1.0 - 1e-9):
            dx = float(np.median(np.cbrt(np.abs(ext.cell_volumes(mesh))[:max(1, min(mesh.nCells, 1000))])))
            more = int(np.ceil((od - clearance) / max(dx, 1e-12)))
            raise StepFailure(FailureClass.MISSING_INPUT,
                              f'buffer exhausted: the body is {clearance:.4g} m from the window edge, inside '
                              f'outerDistance {od:.4g} m, so the retained cells there are being dragged and a rebuild '
                              f'of the same region cannot fix it; use at least {more} more buffer cells '
                              '(min_buffer_cells) for this much travel', ['window edge clearance'])

    def _moving_edge_points(self, mesh: PolyMeshTopology, edge_patch) -> np.ndarray:
        """Points of the window's outer edge (the old region's side of the outer interface) that the body's motion can
        drag. The part of the edge that lies on the top of a wall layer stack is left out: the stack is retained and
        pinned (ladder t2-wall.L.approach-g2, case at t = 1.875: the wall and layer-top points moved 0.0 while the
        body moved 0.18 m), so a body approaching the wall is not 'close to a dragged cell' there. Edge points within
        half a cell of the retained layer-top faces of ``nonConformal_outer`` are taken as lying on it."""
        ids = np.unique(np.concatenate([np.asarray(mesh.faces[i]) for i in
                                        range(edge_patch.startFace, edge_patch.startFace + edge_patch.nFaces)]))
        edge = mesh.points[ids]
        ring = next((p for p in mesh.patches if p.name == ext.OUTER_PATCH and p.nFaces), None)
        if ring is None:
            return edge
        lay = self._wall_layers(mesh)
        fid = np.arange(ring.startFace, ring.startFace + ring.nFaces)
        fid = fid[lay[mesh.owner[fid]]]
        if not fid.size:
            return edge
        from scipy.spatial import cKDTree
        top = mesh.points[np.unique(np.concatenate([np.asarray(mesh.faces[i]) for i in fid]))]
        sf, _ = ext.face_geometry(mesh.points, [mesh.faces[i] for i in fid])
        tol = 0.5 * float(np.median(np.sqrt(np.linalg.norm(sf, axis=1))))
        return edge[cKDTree(top).query(edge)[0] > tol]

    def _body_surface_points(self, mesh: PolyMeshTopology) -> np.ndarray:
        """Points of the body patches only (the same set at every event, unlike the protected zone's)."""
        rows = []
        for b in self.cfg.bodies:
            for pn in b.patches:
                pp = next((p for p in mesh.patches if p.name == pn), None)
                if pp is not None and pp.nFaces:
                    rows.append(np.unique(np.concatenate([np.asarray(mesh.faces[i]) for i in
                                                          range(pp.startFace, pp.startFace + pp.nFaces)])))
        return np.unique(np.concatenate(rows)) if rows else np.zeros(0, dtype=np.int64)

    def _body_points(self, mesh: PolyMeshTopology) -> np.ndarray:
        """Points that ``rigidBodyMotion`` measures its blending distance from: the body patches plus the
        body's protected pointZone (OpenFOAM's ``pointDist`` starts from both, so every point within
        ``outerDistance`` of a protected point moves, not just those near the body patch)."""
        rows = []
        for b in self.cfg.bodies:
            for pn in b.patches:
                pp = next((p for p in mesh.patches if p.name == pn), None)
                if pp is not None and pp.nFaces:
                    rows.append(np.unique(np.concatenate([np.asarray(mesh.faces[i]) for i in
                                                          range(pp.startFace, pp.startFace + pp.nFaces)])))
            pz = (mesh.pointZones or {}).get(ZoneSet.PROTECTED_POINTZONE.format(body=b.name))
            if pz is not None and len(pz):
                rows.append(np.asarray(pz, dtype=np.int64))
        return np.unique(np.concatenate(rows)) if rows else np.zeros(0, dtype=np.int64)

    def _grow_restitch(self, ctx: EventContext, mesh: PolyMeshTopology, region: np.ndarray,
                       protected: np.ndarray) -> np.ndarray:
        """Retained cells to add to the restitch window so that it follows the body; empty when no growth is
        needed or possible (the clearance check then decides).

        The earlier region meets the retained mesh only through the non-conformal outer interface, whose two
        sides do not match face by face. A grown window therefore takes the WHOLE first ring of retained cells
        (every owner of ``nonConformal_outer``): both sides of the old interface then lie inside the window and
        are dropped, and the new outer interface is an ordinary internal-face cut of the retained mesh, as in a
        first event. On top of the ring it takes every retained cell whose centre is within
        ``grow_target * outerDistance`` of the body (and its protected points). Protected cells are never taken.
        Cells on a wall and their neighbours are not taken (and a first ring that touches them stops the growth)
        when the wall carries prism layers (a rebuild would lose them) or is within ``grow_target *
        outerDistance`` of the body; other wall cells are taken like any retained cell (``grow_through_walls``;
        the wall faces in the window are then reproduced by the region, flat, and joined to the retained wall
        faces along the old seam by ``close_seams``). Retained pockets the window encloses are taken with it. The
        region only grows: cells behind the body stay in it."""
        empty = np.zeros(0, dtype=np.int64)
        if not self.cfg.grow_window:
            return empty
        od = _outer_distance(ctx.case_dir)
        ring_patch = next((p for p in mesh.patches if p.name == ext.OUTER_PATCH), None)
        edge_patch = next((p for p in mesh.patches if p.name == asm.REGION_SIDE_OUTER), None)
        if od is None or ring_patch is None or not ring_patch.nFaces or edge_patch is None:
            return empty
        body = mesh.points[self._body_points(mesh)]
        if body.size == 0:
            return empty
        from scipy.spatial import cKDTree
        edge = self._moving_edge_points(mesh, edge_patch)
        if not edge.size:
            return empty
        layer_block = self._wall_layers(mesh)
        corridor = (self._wall_corridor(mesh, body, layer_block, od) if self.cfg.grow_wall_corridor
                    else np.zeros((0, 3)))                                  # 2dwall hook: path body -> wall layer top
        reach = np.concatenate([body, corridor]) if corridor.size else body
        clearance = float(cKDTree(edge).query(reach)[0].min())
        if clearance >= self.cfg.grow_trigger * od:
            return empty
        nC = mesh.nCells
        own = mesh.owner
        blocked = np.zeros(nC, dtype=bool)
        blocked[region] = True                              # already in the window
        blocked[protected] = True
        wall = np.zeros(nC, dtype=bool)
        body_patches = {pn for b in self.cfg.bodies for pn in b.patches}
        centres = _cell_centres(mesh)
        near_body = cKDTree(reach).query(centres, distance_upper_bound=self.cfg.grow_target * od)[0] < np.inf
        vol = np.abs(ext.cell_volumes(mesh)) if self.cfg.grow_through_walls else None
        # prism-layer stacks of static walls are never taken (a rebuild would lose them); the cells above their top
        # are, so a layered wall no longer stops the growth
        # walls (and symmetry, cyclic... planes) are never reached; an open ``patch`` (inlet, outlet) may be: the
        # grown window then holds old-region and retained boundary faces meeting along the old seam with
        # T-junctions, which ``ext.region_boundary`` closes (``close_seams``; in 2D ``twod.close_cap_seams``)
        ncc = {ext.INNER_PATCH, ext.OUTER_PATCH, asm.REGION_SIDE_INNER, asm.REGION_SIDE_OUTER}
        for p in mesh.patches:
            if (p.nFaces and p.name not in body_patches and p.name not in ncc
                    and p.type not in ('patch', 'empty', 'wedge') and not p.type.startswith('nonConformal')):
                cw = own[p.startFace:p.startFace + p.nFaces]
                if layer_block[cw].any():
                    cw = cw[~layer_block[cw]]               # the stack is blocked; the bare columns count as wall
                if self.cfg.grow_through_walls and not _has_layers(mesh, p, vol, self.cfg.layer_aspect):
                    cw = cw[near_body[cw]]                  # a far, layer-free wall may be reached
                wall[cw] = True
        # the cells next to a wall-touching cell stay out too: the next event takes the ring around this window,
        # and that ring must not touch a wall either
        nI = mesh.nInternalFaces
        o, n = own[:nI], mesh.neighbour
        near_wall = wall.copy()
        near_wall[o[wall[n]]] = True
        near_wall[n[wall[o]]] = True
        ring = np.unique(own[ring_patch.startFace:ring_patch.startFace + ring_patch.nFaces])
        if layer_block[ring].any():
            # the old interface lies on the top of a wall layer stack (the window reached a layered wall): the layer
            # cells stay retained, but a grown window must hold every owner of the old interface (``_split_restitch``
            # refuses it otherwise; ladder t2-wall.L.approach-g2 event 6). Not grown: the window is the earlier region.
            return empty
        if near_wall[ring].any():
            return empty                                    # the first ring is at a wall: cannot grow
        take = (near_body & ~blocked & ~near_wall & ~layer_block)
        take[ring] = True
        # smooth the staircase of the distance cut (as a first event's smoothed cut): snappy snaps a concave
        # stepped surface poorly and the interface coverage check then fails
        inwin = np.zeros(nC, dtype=bool)
        inwin[_smooth_window(mesh, np.flatnonzero(take | np.isin(np.arange(nC), region)), protected)] = True
        take |= inwin & ~blocked & ~near_wall & ~layer_block
        n_by_rule = {'region': int(region.size), 'ring': int(ring.size), 'near_body': int((near_body & ~blocked & ~near_wall & ~layer_block).sum()),
                     'after_smoothing': int(take.sum())}
        # pockets: retained (non-protected) cells cut off from the bulk of the retained mesh by the new window
        free = ~blocked & ~take
        m = free[o] & free[n]
        idx = np.flatnonzero(free)
        pos = np.full(nC, -1, dtype=np.int64)
        pos[idx] = np.arange(idx.size)
        if idx.size:
            g = sparse.coo_matrix((np.ones(int(m.sum())), (pos[o[m]], pos[n[m]])), shape=(idx.size, idx.size))
            from scipy.sparse.csgraph import connected_components
            ncomp, lab = connected_components(g, directed=False)
            if ncomp > 1:
                big = np.bincount(lab).argmax()
                pocket = idx[lab != big]
                n_by_rule['pocket'] = int(pocket.size)
                take[pocket[~near_wall[pocket] & ~layer_block[pocket]]] = True
        n_by_rule['total_taken'] = int(take.sum())
        self._grow_log(ctx, n_by_rule, 'grown')
        return np.flatnonzero(take).astype(np.int64)

    def _grow_log(self, ctx: EventContext, counts: dict, outcome: str) -> None:
        """One line per growth decision in ``remesh/grow_log.jsonl``: the cells each rule added, and the outcome."""
        try:
            with open(os.path.join(ctx.case_dir, 'remesh', 'grow_log.jsonl'), 'a', encoding='utf-8') as fh:
                fh.write(json.dumps({'time': getattr(ctx, 'time_name', ''), 'outcome': outcome, **counts}) + '\n')
        except OSError:
            pass

    def _layer_top_gap(self, mesh: PolyMeshTopology, layer: np.ndarray) -> tuple:
        """``(gap, local cell size)``: the distance from the body's points to the nearest wall layer top, on ``mesh``
        (the mesh at the event's time, so the current pose), and the median cell size of the layer-top cells."""
        from foamflow.services.dynamic_mesh.remesh import contact_case as cc
        f = cc.stack_top_faces(mesh, layer)                         # incl. the stack top under a window interface
        ids = self._body_points(mesh)
        if not f.size or not ids.size:
            return float('nan'), 0.0
        from scipy.spatial import cKDTree
        _, fc = ext.face_geometry(mesh.points, [mesh.faces[i] for i in f])
        gap = float(cKDTree(fc).query(mesh.points[ids])[0].min())
        sf, _ = ext.face_geometry(mesh.points, [mesh.faces[i] for i in f])
        area = np.linalg.norm(sf, axis=1)
        # the in-plane size, not sqrt(area): a 2D slab face is length x slab thickness, and the thickness is no cell size
        short = np.array([min(np.linalg.norm(mesh.points[np.roll(mesh.faces[i], -1)] - mesh.points[mesh.faces[i]], axis=1))
                          for i in f])
        return gap, float(np.median(area / np.maximum(short, 1e-30)))

    def _wall_corridor(self, mesh: PolyMeshTopology, body: np.ndarray, layer: np.ndarray, od: float) -> np.ndarray:
        """Points on the way from the body to the nearest layer top of a static wall (``contact_case.wall_corridor_
        points``); empty without wall layers. The growing window then reaches the layer top once, with a margin."""
        if not layer.any():
            return np.zeros((0, 3))
        from foamflow.services.dynamic_mesh.remesh import contact_case as cc0
        f = cc0.stack_top_faces(mesh, layer)
        if not f.size:
            return np.zeros((0, 3))
        _, fc = ext.face_geometry(mesh.points, [mesh.faces[i] for i in f])
        from foamflow.services.dynamic_mesh.remesh import contact_case as cc
        return cc.wall_corridor_points(body, fc, od)

    def _ring_block(self, mesh: PolyMeshTopology, protected: np.ndarray) -> np.ndarray:
        """Cells the extra rings never take: protected cells, wall-layer stacks and cells on a static wall."""
        block = np.zeros(mesh.nCells, dtype=bool)
        block[protected] = True
        block |= self._wall_layers(mesh)
        body_patches = {pn for b in self.cfg.bodies for pn in b.patches}
        for p in mesh.patches:
            if (p.nFaces and p.name not in body_patches and p.type not in ('patch', 'empty', 'wedge')
                    and not p.type.startswith('nonConformal')):
                block[mesh.owner[p.startFace:p.startFace + p.nFaces]] = True
        return block

    def can_change_window(self, ctx: EventContext) -> bool:
        """False once the mesh has non-conformal interfaces: a later event rebuilds exactly the earlier region."""
        return not self._has_ncc(self._mesh(ctx))

    def select_window(self, ctx: EventContext, plan: AttemptPlan) -> WindowSelection:
        mesh = self._mesh(ctx)
        self.last_zone_parameters_used = None
        self._budget_check(ctx, mesh.nCells, 'holds')
        self._contact_check(ctx, mesh)
        prot, buffer, _ = self._zones(mesh, ctx.time_name)
        protected = np.unique(np.concatenate(list(prot.values()))) if prot else np.zeros(0, dtype=np.int64)
        self._decide_release(ctx, mesh, prot)
        if self._released:                       # hook: the rigid zones join the window; no cell is protected
            buffer = np.unique(np.concatenate([buffer, protected]))
            protected = np.zeros(0, dtype=np.int64)
        default = int(buffer.size)
        cells = buffer
        if self._has_ncc(mesh):
            if plan.window_scale > 1.0 + 1e-9 or plan.smoothed_cut:
                raise StepFailure(FailureClass.QUALITY,
                                  'window cannot change on a mesh that already has non-conformal interfaces')
            extra = self._grow_restitch(ctx, mesh, cells, protected)
            if extra.size:
                cells = np.unique(np.concatenate([cells, extra]))
            else:
                self._check_buffer_left(ctx, mesh)
            if plan.extra_rings:
                cells = _add_rings(mesh, cells, self._ring_block(mesh, protected), plan.extra_rings)
            return WindowSelection(window_cells=int(cells.size), default_cells=default, handle=cells)
        never = protected
        layers = self._wall_layers(mesh)
        if layers.any():
            never = np.unique(np.concatenate([protected, np.flatnonzero(layers)]))   # wall layer stacks stay retained
        if plan.smoothed_cut:
            cells = _smooth_window(mesh, cells, never)
        if plan.window_scale > 1.0 + 1e-9:
            cells = _grow_window(mesh, cells, never, int(np.ceil(plan.window_scale * default)))
        if plan.extra_rings:
            cells = _add_rings(mesh, cells, self._ring_block(mesh, protected), plan.extra_rings)
        return WindowSelection(window_cells=int(cells.size), default_cells=default, handle=cells)

    # -- extract --------------------------------------------------------------
    def extract(self, ctx: EventContext, plan: AttemptPlan, window: WindowSelection,
                candidate_dir: str) -> Extracted:
        mesh = self._mesh(ctx)
        prot, _, _ = self._zones(mesh)
        protected = np.unique(np.concatenate(list(prot.values()))) if prot else np.zeros(0, dtype=np.int64)
        released_cells = protected
        if self._released:                       # hook: nothing is cut off as protected
            protected = np.zeros(0, dtype=np.int64)
        cells = np.asarray(window.handle, dtype=np.int64)
        if cells.size == 0:
            raise StepFailure(FailureClass.MISSING_INPUT, 'empty window')
        audit = wr.window_audit(mesh, cells, ctx.time_name, {pn for b in self.cfg.bodies for pn in b.patches})   # WP4.6
        if not audit.ok:
            raise StepFailure(FailureClass.MISSING_INPUT, audit.stop, named_stop=True)
        if self._has_ncc(mesh):
            retained, rcell, rpoint, cut, boundary, sizes, reference = self._split_restitch(mesh, cells, protected)
        else:
            reference = None
            retained, rcell, rpoint, cut = ext.split_mesh(mesh, cells, protected)
            boundary = ext.region_boundary(mesh, cells, protected)
            fids = ext.region_boundary_face_ids(mesh, cells, protected)
            sizes = ext.target_cell_size(mesh, fids, cells)
        names = {p.name for p in boundary.patches}
        if self._released:
            sizes = self._body_surface_sizes(mesh, boundary, sizes)
        elif ext.REGION_INNER not in names:
            raise StepFailure(FailureClass.MISSING_INPUT, 'the window has no inner interface (no protected zone inside)')
        self._lay_out_candidate(ctx.case_dir, candidate_dir)
        workdir = os.path.join(candidate_dir, 'region_work')
        os.makedirs(workdir, exist_ok=True)
        settings = self._backend_settings(ctx)
        if not self._released and not settings.get('backgroundCellSize') and not settings.get('background_cell_size'):
            bg_out = ext.outerless_background(boundary, sizes)      # exit: a window with no outer interface
            if bg_out:
                settings['backgroundCellSize'] = settings['background_cell_size'] = bg_out
        if self.cfg.max_total_cells > 0 and not settings.get('interiorCellCap') and self._is_3d(boundary):    # boxes only as far as the limit allows
            settings['interiorCellCap'] = sizing.interior_allowance(self.cfg.max_total_cells, retained.nCells, cells.size)
        if self._release_radius(ctx.case_dir) is not None:      # 3dshrink: a released window keeps its grading
            turned = win.body_rotation(remesh_root(ctx.case_dir), mesh.points[self._body_surface_points(mesh)]) is not None
            if win.slab_base_wanted(turned):                 # a turning body has no trail to save cells on
                settings.setdefault(win.SLAB_BASE_KEY, True)
        if plan.strategy >= 1:                   # 3dshrink: refine only the interface whose coverage failed
            only = win.failed_interfaces(self.last_coverage)
            if only:
                settings.setdefault(win.STRATEGY_KEY, only)
        s_cells = cells[~np.isin(cells, released_cells)] if self._released else cells   # layers are not a size target
        centres, csizes, extra, facts = self._sizing(mesh, s_cells, protected, boundary, sizes, settings, ctx.case_dir)
        if self._released:
            facts['body_released_cells'] = int(released_cells.size)
            facts['body_layers_requested'] = int(sum(s.n for s in self._layer_specs.values()))
        elif self._release_skipped:
            facts['release_skipped'] = self._release_skipped
        self._sizing_facts = facts
        req = RegionRebuildRequest(generator=self.cfg.generator, boundary=boundary, target_cell_size=sizes,
                                   settings=settings, workdir=workdir,
                                   interface_reference=reference, interior_centres=centres, interior_sizes=csizes,
                                   interface_extra_levels=extra or None)
        return Extracted(request=req, mesh=mesh, window_cells=cells, protected=protected, retained=retained,
                         retained_cell_map=rcell, retained_point_map=rpoint, cut=cut,
                         candidate_dir=candidate_dir)

    @staticmethod
    def _is_3d(boundary: PolyMeshTopology) -> bool:
        from foamflow.services.dynamic_mesh.remesh import twod
        try:
            return twod.detect_plane(boundary) is None
        except twod.TwoDError:
            return False

    def _body_surface_sizes(self, mesh: PolyMeshTopology, boundary: PolyMeshTopology, sizes: np.ndarray) -> np.ndarray:
        """Target sizes with the body wall faces set to their own tangential size (R3), not the layer cell behind them."""
        sizes = np.array(sizes, dtype=float, copy=True)
        G = zn._Geo(mesh)
        for b in self.cfg.bodies:
            for pn in b.patches:
                mp = next((p for p in mesh.patches if p.name == pn and p.nFaces), None)
                bp = next((p for p in boundary.patches if p.name == pn and p.nFaces), None)
                if mp is None or bp is None or mp.nFaces != bp.nFaces:
                    continue
                ids = np.arange(mp.startFace, mp.startFace + mp.nFaces)
                sizes[bp.startFace:bp.startFace + bp.nFaces] = ownr.body_wall_size(mesh, ids, G)
        return sizes

    def _sizing(self, mesh: PolyMeshTopology, cells: np.ndarray, protected: np.ndarray, boundary: PolyMeshTopology,
                sizes: np.ndarray, settings: dict, case_dir: Optional[str] = None):
        """``(centres, sizes, interface_extra_levels, facts)`` of the rebuild request (``remesh/sizing.py``).

        * S1: the window's old cell centres (where the cells are now) and sizes (the backend keeps the fine interior;
          the sizes are those of the undeformed ``constant/polyMesh`` of ``case_dir`` when it matches the live mesh:
          a cell the morph squashed would otherwise read as a fine cell);
        * C1: a body-to-wall / body-to-body passage narrower than ``gap_cells`` old cells sets ``gapLevelIncrement``
          1 in ``settings`` (in place) unless the recorded settings name it;
        * L5: ``layer_size_jump`` = rebuilt interface size / thickness of the protected cell behind it; above
          ``max_layer_size_jump`` the inner interface gets extra levels.
        ``facts`` is recorded with the event (``layer_size_jump``, ``gap_cells_min``, ...)."""
        facts: dict = {}
        vol = ext.cell_volumes(mesh)
        centres = _cell_centres(mesh)[cells]
        csizes = (self._interior_target_sizes(mesh, cells, centres, case_dir, self._background_size(boundary, sizes, settings))
                  if case_dir else ext.cell_sizes(mesh, vol)[cells])
        self._release_report = {}
        if case_dir:
            csizes, self._release_report = self._release_trail(mesh, case_dir, centres, csizes, boundary, sizes, settings)
        gap = sizing.narrowest_gap(boundary, sizes)
        if gap is not None:
            facts['gap_cells_min'] = float(gap)
        sub = settings.get('snappyHexMesh') if isinstance(settings.get('snappyHexMesh'), dict) else {}
        named = any(k in d for d in (settings, sub) for k in ('gapLevelIncrement', 'gap_level_increment'))
        if gap is not None and gap < self.cfg.gap_cells and self.cfg.auto_gap_refinement and not named:
            local = self._body_gap_box(boundary, sizes, centres, csizes)       # twofold: a narrow BODY-BODY gap, a local box
            wcg = float(getattr(getattr(self.cfg, 'wall_contact', None), 'contact_gap_cells', 0.0) or 0.0)
            ms = getattr(self, 'morph_settings', None)
            if local is not None and ms is not None and ms.predictive and 0.0 < wcg and local['body_gap'] < wcg:
                # the two bodies' interface layers are closer than the lattice can resolve (coverage cannot reach 1):
                # no window fits; the driver keeps morphing (morph.pair_event_gate) or ends with the named stop
                raise StepFailure(FailureClass.CLEARANCE, mbd.NO_WINDOW + f' the narrowest body - body passage is '
                                  f'{local["body_gap"]:.3g} window cells wide, below the contact gap of {wcg:g}', named_stop=True)
            if local is not None:
                csizes = local.pop('csizes')
                facts.update({'gap_box_cells': local['flagged'], 'gap_box_body_gap': local['body_gap']})
            else:
                settings['gapLevelIncrement'] = 1
                facts['gap_level_increment'] = 1
        extra: dict = {}
        jump = self._layer_jump(mesh, cells, protected, boundary, sizes, np.abs(vol))
        if jump is not None:
            facts['layer_size_jump'] = float(jump)
            n = sizing.extra_levels_for_jump(jump, self.cfg.max_layer_size_jump)
            if n:
                extra[ext.REGION_INNER] = n
                facts['layer_extra_levels'] = n
            if n and jump / 2 ** n > self.cfg.max_layer_size_jump * (1 + 1e-9):
                facts['layer_jump_capped'] = True   # FA-A76-15: the 2-level cap left the jump above the setting
        return centres, csizes, extra, facts

    @staticmethod
    def _interior_facts(ctx: EventContext) -> dict:
        """What the backend kept of the old window's fine interior (S1), flat for the event record."""
        rep = getattr(getattr(ctx, 'backend', None), 'last_interior', None) or {}
        if not rep:
            return {}
        fmt = lambda d: ','.join(f'L{k}:{v}' for k, v in sorted(d.items()))
        out = {'interior_boxes': fmt(rep.get('boxes', {})),
               'interior_est_cells': float(rep.get('estimated_cells', 0.0)),
               'interior_budget': float(rep.get('budget', 0.0))}
        if rep.get('coarsened'):
            out['interior_coarsened'] = fmt(rep['coarsened'])
        if rep.get('dropped'):
            out['interior_dropped'] = fmt(rep['dropped'])
        return out

    def _interior_target_sizes(self, mesh: PolyMeshTopology, cells: np.ndarray, centres: np.ndarray,
                               case_dir: str, bg: Optional[float] = None) -> np.ndarray:
        """Sizes the rebuild keeps in the window's interior (S1). The first event takes the window's own cells (the case
        mesh); the case mesh's cell sizes are kept in ``remesh/original_sizes.npz`` and every later event samples that
        field at the window's cell centres, so a restitch window asks for the sizing the case asked for and not for the
        cells the previous rebuild produced (``windows.original_size_field``; compounding 1.4x per event otherwise). With ``window_release_distance`` on, the field is
        read relative to the body (``windows.follow_sizes``): the fine zone moves with the body, cells farther than the release
        radius are background.
        ``cfg.interior_from_original`` False keeps the earlier behaviour (the sizes of ``constant/polyMesh``)."""
        own = self._reference_sizes(mesh, case_dir)[cells]
        if not self.cfg.interior_from_original:
            return own
        ref = self._ref_sizes
        if ref.get('n') == mesh.nCells and ref.get('centres') is not None:
            rc, rs = ref['centres'], ref['sizes']
        else:
            rc, rs = _cell_centres(mesh), ext.cell_sizes(mesh)
        fc, fs, fresh = win.original_size_field(remesh_root(case_dir), rc, rs)
        if fresh:
            if bg is not None and self._release_radius(case_dir) is not None:
                body = mesh.points[self._body_points(mesh)]
                surf = mesh.points[self._body_surface_points(mesh)]
                try:        # the size field is the undeformed case mesh's: the start pose is that mesh's, not the live one
                    ref = read_polymesh(case_dir)
                    if ref.nCells == mesh.nCells:
                        body = ref.points[self._body_points(ref)]
                        surf = ref.points[self._body_surface_points(ref)]
                except Exception as exc:
                    logger.debug('reference mesh unreadable: %s', exc)
                if body.size:
                    win.body_displacement(remesh_root(case_dir), body.mean(axis=0))    # the start position, once
                    win.record_body(remesh_root(case_dir), surf)                       # and its shape, for a turning body
            return own
        radius = self._release_radius(case_dir) if bg is not None else None
        body = mesh.points[self._body_points(mesh)] if radius is not None else np.zeros((0, 3))
        if radius is None or not body.size:
            return win.sample_sizes(fc, fs, centres)
        # window release on: the case's fine zone around the body travels with the body, the rest is background
        disp = win.body_displacement(remesh_root(case_dir), body.mean(axis=0))
        surf = mesh.points[self._body_surface_points(mesh)]
        turn = win.body_rotation(remesh_root(case_dir), surf) if surf.size else None
        if turn is not None:                    # a turned body: shift and turn the field about the surface centroids
            return win.follow_sizes(fc, fs, centres, body, surf.mean(axis=0) - turn[1], radius, bg,
                                    rotation=turn[0], pivot=surf.mean(axis=0))
        return win.follow_sizes(fc, fs, centres, body, disp, radius, bg)

    def _reference_sizes(self, mesh: PolyMeshTopology, case_dir: str) -> np.ndarray:
        """Cell sizes of the undeformed mesh (``constant/polyMesh``: the mesh as the case or the last event built it);
        the live mesh's own when the reference has other cells."""
        f = os.path.join(case_dir, 'constant', 'polyMesh', 'faces')
        key = (case_dir, os.stat(f).st_mtime_ns if os.path.isfile(f) else 0)
        if self._ref_sizes.get('key') != key:
            try:
                ref = read_polymesh(case_dir)
                self._ref_sizes = {'key': key, 'n': ref.nCells, 'sizes': ext.cell_sizes(ref),
                                   'centres': _cell_centres(ref)}
            except Exception:
                self._ref_sizes = {'key': key, 'n': -1, 'sizes': None}
        if self._ref_sizes['n'] != mesh.nCells:
            return ext.cell_sizes(mesh)
        return self._ref_sizes['sizes']

    def _layer_jump(self, mesh: PolyMeshTopology, cells: np.ndarray, protected: np.ndarray,
                    boundary: PolyMeshTopology, sizes: np.ndarray, vol: np.ndarray):
        """Rebuilt inner-interface cell size over the thickness (volume / face area) of the protected cell behind
        the interface face (upper quartile over the interface faces, see sizing.layer_size_jump); None without an inner interface."""
        bp = next((p for p in boundary.patches if p.name == ext.REGION_INNER and p.nFaces), None)
        if bp is None:
            return None
        h = sizes[bp.startFace:bp.startFace + bp.nFaces]
        ip = next((p for p in mesh.patches if p.name == ext.INNER_PATCH and p.nFaces), None)
        if ip is not None:                                   # restitch: the retained side of the earlier interface
            fid = np.arange(ip.startFace, ip.startFace + ip.nFaces)
            behind = mesh.owner[fid]
            h = np.full(fid.size, float(np.median(h)))
        else:                                                # first event: the cut faces, the retained cell behind
            inwin = np.zeros(mesh.nCells, dtype=bool)
            inwin[cells] = True
            fids = ext.region_boundary_face_ids(mesh, cells, protected)
            fid = fids[bp.startFace:bp.startFace + bp.nFaces]
            behind = np.where(inwin[mesh.owner[fid]], mesh.neighbour[fid], mesh.owner[fid])
        sf, _ = ext.face_geometry(mesh.points, [mesh.faces[i] for i in fid])
        area = np.linalg.norm(sf, axis=1)
        return sizing.layer_size_jump(h, vol[behind] / np.where(area > 0, area, np.inf))

    def _backend_settings(self, ctx: EventContext) -> dict:
        """Recorded backend settings plus the mesh-quality limits of the driver's ValidationThresholds
        (``qualityLimits``, read by the snappy backend's checkMesh acceptance); explicit settings win."""
        out = dict(self.cfg.backend_settings)
        if self._released and self._layer_specs:
            out['bodyLayers'] = {k: v.as_dict() for k, v in self._layer_specs.items()}
        t = getattr(ctx, 'thresholds', None)
        if t is not None and 'qualityLimits' not in out:
            out['qualityLimits'] = {'maxNonOrthogonality': float(t.max_non_orthogonality),
                                    'maxSkewness': float(t.max_skewness)}
        return out

    def _split_restitch(self, mesh: PolyMeshTopology, cells: np.ndarray, protected: np.ndarray):
        """Window, retained mesh and backend boundary for a mesh that already carries the non-conformal
        interfaces of an earlier event.

        The window is the earlier region, or that region grown by retained cells (``_grow_restitch``; the
        grown case is described there: both sides of the old outer interface are dropped and the new outer
        surface is the internal-face cut). For the exact region, the cut is not an internal-face cut but the two
        interface patch pairs: ``nonConformal_inner|outer`` (retained side, kept as ordinary boundary
        patches) and ``region_inner|outer`` (the old region side, dropped with the old region cells; its
        faces, renamed ``inner``/``outer``, are the surface the backend must fill). The
        ``nonConformalCyclic``/``nonConformalError`` patches carry no faces and are dropped; the next
        ``createNonConformalCouples`` recreates them. The old region side is an earlier rebuild's approximation of
        the retained side; snapping the new region to it would let the interface drift event by event (D18), so the
        retained side of the same interfaces is returned as the snapping ``reference``. Returns
        ``(retained, retained_cell_map, retained_point_map, cut, boundary, sizes, reference)``.
        """
        coupling = ('nonConformalCyclic', 'nonConformalError', 'nonConformalProcessorCyclic')
        for p in mesh.patches:
            if p.type in coupling and p.nFaces:
                raise StepFailure(FailureClass.MISSING_INPUT,
                                  f'patch {p.name} ({p.type}) has {p.nFaces} faces in constant/polyMesh; '
                                  'expected the unstitched mesh')
        base = copy.copy(mesh)
        base.patches = [p for p in mesh.patches if p.type not in coupling]
        inwin = np.zeros(mesh.nCells, dtype=bool)
        inwin[cells] = True
        nI = mesh.nInternalFaces
        # a grown window (``_grow_restitch``) adds retained cells: it then has an internal-face cut and must hold
        # every owner of the retained side's outer interface, so that both sides of the old interface are inside
        grown = bool((inwin[mesh.owner[:nI]] != inwin[mesh.neighbour]).any()) or ext.window_swallows_outer(mesh, inwin)
        if grown:
            rp = next((p for p in base.patches if p.name == ext.OUTER_PATCH), None)
            if rp is None or not inwin[mesh.owner[rp.startFace:rp.startFace + rp.nFaces]].all():
                raise StepFailure(FailureClass.MISSING_INPUT,
                                  'a window grown beyond the earlier region must take every retained cell on its '
                                  'outer interface (it touches retained cells through internal faces and through '
                                  'the old interface)')
            pin = np.zeros(mesh.nCells, dtype=bool)
            pin[protected] = True
            cut = np.flatnonzero(inwin[mesh.owner[:nI]] != inwin[mesh.neighbour])
            if (pin[mesh.owner[cut]] | pin[mesh.neighbour[cut]]).any():
                raise StepFailure(FailureClass.MISSING_INPUT, 'a grown window touches a protected zone')
        have = {p.name: p.nFaces for p in base.patches}
        for iface, side in ((ext.INNER_PATCH, asm.REGION_SIDE_INNER), (ext.OUTER_PATCH, asm.REGION_SIDE_OUTER)):
            if self._released and iface == ext.INNER_PATCH and have.get(iface, 0) == 0 and have.get(side, 0) == 0:
                continue                                   # released body: no inner couple
            if iface == ext.OUTER_PATCH and have.get(iface, 0) == 0 and have.get(side, 0) == 0:
                continue                                   # the window took the whole fluid domain: no outer couple (exit)
            if have.get(iface, 0) == 0 or have.get(side, 0) == 0:
                raise StepFailure(FailureClass.MISSING_INPUT, f'interface patches {iface}/{side} are missing')
        retained, rcell, rpoint, cut = ext.split_mesh(base, cells, protected)
        # split_mesh appends inner/outer patches for its cut: empty for an exact restitch (the real ones exist
        # already), the new outer interface for a grown window (the old one is then empty). Keep one of each name,
        # the one with faces.
        with_faces = {p.name for p in retained.patches if p.nFaces}
        seen, keep = set(), []
        for p in retained.patches:
            if p.name in (asm.REGION_SIDE_INNER, asm.REGION_SIDE_OUTER):
                continue                                   # the old region side: no retained faces
            if p.name in seen or (p.nFaces == 0 and p.name in with_faces):
                continue
            seen.add(p.name)
            keep.append(p)
        retained.patches = keep
        drop = (asm.REGION_SIDE_OUTER, ext.OUTER_PATCH) if grown else ()
        boundary = ext.region_boundary(base, cells, protected, drop_patches=drop, close_seams=grown)
        fids = ext.region_boundary_face_ids(base, cells, protected, drop_patches=drop)
        sizes = ext.target_cell_size(base, fids, cells)
        if getattr(boundary, 'fill_src', None) is not None:      # holes at domain corners were closed (ext.fill_seam_holes)
            sizes = sizes[boundary.fill_src]
        rename = {asm.REGION_SIDE_INNER: ext.REGION_INNER, asm.REGION_SIDE_OUTER: ext.REGION_OUTER}
        for p in boundary.patches:
            p.name = rename.get(p.name, p.name)
        # the retained cell next to the interface sets the target size, not the old region cell
        pairs = ((ext.INNER_PATCH, ext.REGION_INNER),) if grown else             ((ext.INNER_PATCH, ext.REGION_INNER), (ext.OUTER_PATCH, ext.REGION_OUTER))
        pairs = tuple((i, s) for i, s in pairs if any(p.name == i and p.nFaces for p in base.patches))
        for iface, side in pairs:      # a grown window's outer cut is sized like a first event's
            rp = base.patch(iface)
            bp = boundary.patch(side)
            if rp.nFaces and bp.nFaces:
                vol = np.abs(ext.cell_volumes(base))
                sz = ext.target_cell_size(base, np.arange(rp.startFace, rp.startFace + rp.nFaces), volumes=vol)  # 2D-aware
                sizes[bp.startFace:bp.startFace + bp.nFaces] = float(np.median(sz))
        reference = _retained_interfaces(base, [(i, s) for i, s in pairs if base.patch(i).nFaces])
        return retained, rcell, rpoint, cut, boundary, sizes, reference

    @staticmethod
    def _lay_out_candidate(case_dir: str, cand: str) -> None:
        for sub in ('constant', 'system'):
            src, dst = os.path.join(case_dir, sub), os.path.join(cand, sub)
            if not os.path.isdir(src):
                continue
            os.makedirs(dst, exist_ok=True)
            for n in os.listdir(src):
                p = os.path.join(src, n)
                if sub == 'constant' and os.path.isdir(p) and (n == 'polyMesh' or
                                                               os.path.isdir(os.path.join(p, 'polyMesh'))):
                    continue                       # meshes are rebuilt, never copied
                d = os.path.join(dst, n)
                if os.path.isdir(p):
                    shutil.copytree(p, d, dirs_exist_ok=True)
                else:
                    shutil.copy2(p, d)

    # -- assemble -------------------------------------------------------------
    def assemble(self, ctx: EventContext, plan: AttemptPlan, window: WindowSelection, extracted: Extracted,
                 rebuilt: RegionRebuildResult, candidate_dir: str) -> Assembled:
        retained, region = extracted.retained, rebuilt.mesh
        try:
            merged = asm.merge(retained, region)
        except ValueError as exc:
            raise StepFailure(FailureClass.BACKEND, f'region cannot be merged: {exc}')
        pairs = [(a, b) for a, b in asm.INTERFACE_PAIRS
                 if merged.patch(a).nFaces > 0 and merged.patch(b).nFaces > 0]
        cov = asm.merged_interface_coverage(merged, pairs=pairs, **self.cfg.coverage_kwargs())
        self.last_coverage = [{'interface': c.interface, 'coverage_a': c.coverage_a, 'coverage_b': c.coverage_b,
                               'ok': bool(c.ok)} for c in cov]
        if self._released:           # hook: no inner couple exists; the empty inner patches are not carried
            merged.patches = [p for p in merged.patches
                              if p.nFaces or p.name not in (ext.INNER_PATCH, asm.REGION_SIDE_INNER)]
        asm_out = Assembled(merged=merged, mesh=merged, coverage=cov, extracted=extracted, ncc_pairs=pairs)
        self.last_assembly = {'window_cells': int(extracted.window_cells.size),
                              'rebuilt_cells': int(merged.nCells - retained.nCells),
                              'retained_cells': int(retained.nCells), 'merged_cells': int(merged.nCells),
                              **self._sizing_facts, **self._interior_facts(ctx)}
        cells_before = int(extracted.mesh.nCells)
        self.last_assembly.update(win.window_report(
            cells_before, merged.nCells, extracted.window_cells.size, merged.nCells - retained.nCells,
            win.initial_cells(remesh_root(ctx.case_dir), cells_before), self._release_report))
        self._budget_check(ctx, merged.nCells, 'would hold')
        if not all(c.ok for c in cov):
            return asm_out                       # the controller rejects; no point in coupling
        nR = retained.nCells
        old2new = np.full(extracted.mesh.nCells, -1, dtype=np.int64)
        old2new[extracted.retained_cell_map] = np.arange(nR)
        if self._released:
            zoned = self._released_zones(merged, nR)
            cap_rep = thin_geometry.capture_report(extracted.mesh, merged, [pn for b in self.cfg.bodies for pn in b.patches])   # WP2.11
            self.last_assembly.update(cap_rep.facts())
            self.last_assembly['feature_edges_ok'] = cap_rep.ok          # recorded, not a gate: no released run has measured the tolerance
            built = getattr(getattr(ctx, 'backend', None), 'last_layers', None) or {}
            bad = ownr.wall_problem(built, self._layer_specs, self.cfg.wall_error_tol)
            if bad:
                raise StepFailure(FailureClass.QUALITY, bad, ['body layers'])
            for pn, r in built.items():
                for k in ('wall_error_max', 'wall_error_median'):
                    if k in r:
                        self.last_assembly[f'layer_build_{pn}_{k}'] = float(f'{r[k]:.5g}')
            if self._layer_specs:
                rep = ownr.layer_report(merged, self._layer_specs, self.cfg.zone_params)
                self.last_assembly.update(ownr.flat_report(rep))
                bad = ownr.layer_problem(rep, self.cfg.layer_coverage_min, self.cfg.first_cell_tol)
                if bad:
                    raise StepFailure(FailureClass.QUALITY, bad, ['body layers'])
        else:
            zoned = self._zone_arrays(extracted, merged, old2new, nR)
        merged.cellZones = zoned['cell']
        merged.pointZones = zoned['point']
        facts, bad = mbd.audit_event(remesh_root(ctx.case_dir), merged, self.cfg.bodies, np.arange(nR, merged.nCells))   # WP3.2
        self.last_assembly.update(facts)
        if bad:
            raise StepFailure(FailureClass.QUALITY, 'body identity lost: ' + '; '.join(bad), ['body identity'])
        merged.faceZones = wr.user_face_zones(merged)          # WP4.6: retained user faceZones are kept
        asm_out.zones_summary = {k: int(len(v)) for k, v in {**zoned['cell'], **zoned['point']}.items()}
        write_polymesh(merged, candidate_dir)
        asm.write_ncc_dict(candidate_dir, pairs, fields=False)
        self._run_ncc(candidate_dir)
        self._ensure_stitching_switches(candidate_dir)
        coupled = read_polymesh(candidate_dir)
        # the utility must not renumber anything
        if coupled.nCells != merged.nCells or coupled.nPoints != merged.nPoints or \
                coupled.nFaces != merged.nFaces:
            raise StepFailure(FailureClass.BACKEND, 'createNonConformalCouples changed the mesh size')
        coupled.cellZones, coupled.pointZones = merged.cellZones, merged.pointZones
        kept_fz, dropped_fz = wr.verify_face_zones(merged, coupled, merged.faceZones)
        coupled.faceZones = merged.faceZones = kept_fz
        if dropped_fz:
            self.last_assembly['face_zones_dropped'] = dropped_fz
        write_zones(mesh_dir(candidate_dir), cellZones=merged.cellZones, pointZones=merged.pointZones,
                    faceZones=kept_fz)
        asm_out.mesh = coupled
        return asm_out

    def _released_zones(self, merged: PolyMeshTopology, nR: int) -> dict:
        """Zones of a released event, rebuilt from the new mesh (R6): the stacks above the new body wall."""
        z = ownr.regenerate_zones(merged, nR, self.cfg.bodies, self.cfg.zone_params)
        if z['touches_retained']:
            raise StepFailure(FailureClass.QUALITY,
                              'the rebuilt body zone touches the retained mesh: the window is too thin for the body',
                              ['body zone'])
        cell, point = {}, {}
        for b in self.cfg.bodies:
            cell[ZoneSet.PROTECTED_CELLZONE.format(body=b.name)] = np.sort(z['protected'][b.name])
            point[ZoneSet.PROTECTED_POINTZONE.format(body=b.name)] = np.sort(z['points'][b.name])
        cell[ZoneSet.BUFFER_CELLZONE] = z['buffer']
        self.last_assembly['body_zone_rings'] = int(z['rings'])
        return {'cell': cell, 'point': point}

    def _zone_arrays(self, ex: Extracted, merged: PolyMeshTopology, old2new_cell: np.ndarray, nR: int) -> dict:
        prot, _, ppoints = self._zones(ex.mesh)
        old2new_pt = np.full(ex.mesh.nPoints, -1, dtype=np.int64)
        old2new_pt[ex.retained_point_map] = np.arange(ex.retained_point_map.size)
        cell, point = {}, {}
        for b in self.cfg.bodies:
            c = old2new_cell[np.asarray(prot[b.name], dtype=np.int64)]
            cell[ZoneSet.PROTECTED_CELLZONE.format(body=b.name)] = np.sort(c[c >= 0])
            pts = old2new_pt[np.asarray(ppoints.get(b.name, []), dtype=np.int64)]
            pts = pts[pts >= 0]
            pt_name = ZoneSet.PROTECTED_POINTZONE.format(body=b.name)
            # region_inner points move with the body as well (see the module docstring); with one
            # body they are its skin. With several bodies they are shared out by nearest protected point.
            rp = merged.patch(asm.REGION_SIDE_INNER)
            skin = np.unique(np.concatenate([merged.faces[i] for i in range(rp.startFace, rp.startFace + rp.nFaces)])) \
                if rp.nFaces else np.zeros(0, dtype=np.int64)
            point[pt_name] = pts
            point.setdefault('_skin', skin)
        skin = point.pop('_skin', np.zeros(0, dtype=np.int64))
        if len(self.cfg.bodies) == 1:
            name = ZoneSet.PROTECTED_POINTZONE.format(body=self.cfg.bodies[0].name)
            point[name] = np.unique(np.concatenate([point[name], skin]))
        else:
            # one connected piece of the interface goes to one body (multibody.py, WP3.2)
            rpf = [merged.faces[i] for i in range(rp.startFace, rp.startFace + rp.nFaces)]
            shared, amb = mbd.assign_skin(merged.points, rpf, {n: v for n, v in point.items()})
            self.last_assembly['skin_ambiguous_pieces'] = len(amb)
            for n, v in shared.items():
                point[n] = np.unique(np.concatenate([point[n], v]))
        nTot = merged.nCells
        cell[ZoneSet.BUFFER_CELLZONE] = np.arange(nR, nTot, dtype=np.int64)
        return {'cell': cell, 'point': point}

    @staticmethod
    def _ensure_stitching_switches(cand: str) -> None:
        """A stitched (non-conformal) moving mesh makes the PIMPLE solvers require these switches.

        With ``correctMeshPhi`` on, OpenFOAM 13's moving stitcher solves a ``MeshPhi`` potential once the mesh has
        non-conformal couples; a case meshed without them has no solver for it and the restart stops ("keyword
        MeshPhi is undefined"). The entry added is the one of the Foundation tutorials (engine2Valve2D)."""
        path = os.path.join(cand, 'system', 'fvSolution')
        if not os.path.isfile(path):
            return
        text = _read_text(path)
        changed = False
        for key, val in (('correctPhi', 'yes'), ('correctMeshPhi', 'no')):
            try:
                if get_block_entry(text, 'PIMPLE', key) is None:
                    text = set_block_entry(text, 'PIMPLE', key, val)
                    changed = True
            except ValueError:
                return
        on = is_yes(get_block_entry(text, 'PIMPLE', 'correctMeshPhi') or 'no')
        span = find_block(text, 'solvers')
        if on and span is not None and not re.search(r'MeshPhi', text[span[0]:span[1]]):
            entry = ('\n    MeshPhi\n    {\n        solver          smoothSolver;\n        smoother        symGaussSeidel;\n'
                     '        tolerance       1e-2;\n        relTol          0;\n    }\n')
            text = text[:span[1]].rstrip() + entry + text[span[1]:]
            changed = True
        if changed:
            _write_text(path, text)

    def _run_ncc(self, cand: str) -> None:
        hidden = None
        dm = os.path.join(cand, 'constant', 'dynamicMeshDict')
        if os.path.isfile(dm):
            hidden = dm + '.hidden'
            os.replace(dm, hidden)
        try:
            res = self.exe.run(cand, ['createNonConformalCouples', '-noFunctionObjects'], NCC_LOG,
                               self.cfg.ncc_timeout)
        finally:
            if hidden is not None:
                os.replace(hidden, dm)
        if not res.ok:
            raise StepFailure(FailureClass.COVERAGE, 'createNonConformalCouples failed: ' + res.tail(5))

    # -- transfer -------------------------------------------------------------
    def transfer(self, ctx: EventContext, plan: AttemptPlan, window: WindowSelection, assembled: Assembled,
                 mapping_method: str, candidate_dir: str) -> TransferResult:
        t0 = time.perf_counter()
        ex = assembled.extracted
        old, new = ex.mesh, assembled.mesh
        try:
            cmap = trf.build_cell_map(old, new, ex.window_cells)
        except trf.UnmatchedCellsError as exc:
            raise StepFailure(FailureClass.BACKEND, f'retained cells not found in the new mesh: {exc}')
        level = MAPPING_LEVELS.get(mapping_method, 1)
        bounds = dict(self.cfg.field_bounds)
        src_case, scratch = self._transfer_source(ctx, candidate_dir, self._has_ncc(old))
        try:
            report = trf.transfer_case(src_case, candidate_dir, ctx.time_name, cmap, old_mesh=old,
                                       new_mesh=new, bounds=bounds or None,
                                       velocity_field=self.cfg.velocity_field, level=level,
                                       volume_rtol=self.cfg.volume_rtol(),
                                       coverage_min=self._gated_coverage_min(assembled),
                                       compressible_transfer=self.cfg.compressible_transfer,
                                       gas_constant=self.cfg.gas_constant, cv=self.cfg.cv,
                                       volume_mode=self.cfg.volume_policy, order=self.cfg.transfer_order,
                                       keep_rate_state=self.cfg.keep_rate_state)
            if self.cfg.dt_after_event != 'off':
                self._plan_dt_after_event(ctx, src_case, candidate_dir, old, new, cmap)
            self.last_flux_report = None
            if self.cfg.flux_transfer:      # WP1.5: Uf / phi on the window (flux_transfer.py), after the fields exist
                self.last_flux_report = flux_transfer.transfer_fluxes(
                    src_case, candidate_dir, ctx.time_name, old, new, cmap, velocity_field=self.cfg.velocity_field,
                    live_case=ctx.case_dir)
        except (trf.FieldFormatError, ValueError) as exc:
            raise StepFailure(FailureClass.BOUNDS_OR_CONSERVATION, f'field transfer failed: {exc}')
        finally:
            if scratch:
                shutil.rmtree(scratch, ignore_errors=True)
        self.last_transfer_report = report
        self._field_rules(ctx, candidate_dir, src_case, old, new, cmap, report, assembled, level)    # WP4.1/4.3/4.5/4.6
        self._record_transfer_facts(old, new, cmap, report, assembled)
        self._repair_uniform_vectors(ctx.case_dir, candidate_dir, ctx.time_name)
        self._fix_point_displacement(ctx, candidate_dir, new)
        self._strip_empty_ncc_values(candidate_dir, ctx.time_name)
        self.last_rebase = rebase_rigid_body(ctx.case_dir, candidate_dir, ctx.time_name)
        self.last_outer_distance = recap_outer_distance(ctx.case_dir, candidate_dir, new, self.cfg.bodies,
                                                        remesh_root(ctx.case_dir))      # 3dzones: cap at a fixed patch
        self.last_pair_outer = self._recap_pair_outer(candidate_dir)       # twofold: cap at half the body-body gap
        cons = self._conservation(ctx, candidate_dir, old, new, cmap)
        return TransferResult(seconds=time.perf_counter() - t0, conservation=cons, handle=(cmap, report))

    def _recap_pair_outer(self, candidate_dir: str) -> dict:
        """twofold hook: morph.recap_pair_outer when the predictive morph is on and the case has two bodies or more."""
        ms = getattr(self, 'morph_settings', None)
        if ms is None or not ms.predictive or len(self.cfg.bodies) < 2:
            return {}
        from foamflow.services.dynamic_mesh.remesh import morph
        return morph.recap_pair_outer(candidate_dir, int(getattr(self, 'chunk_steps_hint', 1) or 1))

    def _body_gap_box(self, boundary, sizes, centres, csizes):
        """twofold hook (multibody.body_gap_refinement): the refinement of a narrow body-body gap as finer target sizes in the
        cells around it, instead of ``gapLevelIncrement`` on every surface. None unless the narrow passage is between two
        bodies only (a body-wall passage keeps ``gapLevelIncrement``)."""
        try:
            r = mbd.body_gap_refinement(boundary, sizes, centres, csizes, self.cfg.gap_cells)
        except (ValueError, IndexError):
            return None
        if r is None or r['body_gap'] is None or r['body_gap'] >= self.cfg.gap_cells:
            return None
        if r['wall_gap'] is not None and r['wall_gap'] < self.cfg.gap_cells:
            return None
        return r

    def _field_rules(self, ctx, candidate_dir, src_case, old, new, cmap, report, assembled, level) -> None:
        """Per-field rules (field_rules.py: VoF interface, turbulence, fieldAverage second moment) and the zone and
        reference rules (window_rules.py). A violation the rules cannot repair rejects the candidate."""
        try:
            res = fr.apply_after_transfer(
                src_case if os.path.isdir(os.path.join(src_case, ctx.time_name)) else ctx.case_dir, candidate_dir,
                ctx.time_name, old, new, cmap, report, level=level, coverage_min=self._gated_coverage_min(assembled),
                volume_mode=self.cfg.volume_policy, volume_rtol=self.cfg.volume_rtol(),
                sharpen_interface=self.cfg.sharpen_interface)
            inherited = wr.inherit_cell_zones(old, new, cmap, res.interp) if res.interp is not None else {'zones': {}}
            wr.write_inherited_zones(candidate_dir, new, inherited)
            res.errors.extend(wr.audit_references(candidate_dir, new))
            probes = wr.probe_report(candidate_dir, old, new)
            res.errors.extend(probes['errors'])
        except (ValueError, OSError) as exc:
            raise StepFailure(FailureClass.BOUNDS_OR_CONSERVATION, f'field rules failed: {exc}')
        self.last_assembly.update(res.as_record())
        if res.errors:
            raise StepFailure(FailureClass.BOUNDS_OR_CONSERVATION, 'field rules: ' + '; '.join(res.errors[:4]))

    def _plan_dt_after_event(self, ctx: EventContext, src_case: str, candidate_dir: str, old, new, cmap) -> None:
        """WP1.7: the step factor for the rebuilt cells (dt_adapt.py); the driver applies it after the accept."""
        from foamflow.services.dynamic_mesh.remesh import dt_adapt
        self._dt_plan = None
        try:
            plan = dt_adapt.plan_after_event(old, new, cmap, src_case, candidate_dir, ctx.time_name,
                                             control_case_dir=ctx.case_dir, velocity_field=self.cfg.velocity_field)
        except (OSError, ValueError) as exc:         # unreadable fields: the step is left alone, the event goes on
            self.last_assembly['dt_note'] = f'step not adapted: {str(exc)[:160]}'
            return
        self._dt_plan = plan
        self.last_assembly.update(plan.as_record())

    @staticmethod
    def _gated_coverage_min(assembled: Assembled) -> float:
        """The smallest interface coverage the coverage gate accepted (1.0 when there is no interface)."""
        vals = [min(c.coverage_a, c.coverage_b) for c in assembled.coverage]
        return float(min(vals)) if vals else 1.0

    def _record_transfer_facts(self, old, new, cmap, report, assembled: Assembled) -> None:
        """Phase 4 facts of the transfer, kept in ``last_assembly`` (the driver logs it with the event):
        the gated coverage that widened the volume tolerance, the relative volume mismatch between the
        removed window and the rebuilt region, and the old-time fields that fell back to first order."""
        mismatch = getattr(report, 'volume_mismatch', None)
        try:                    # window volume / domain volume: the drift ledger sums the mismatch in domain terms
            vdom = float(np.abs(ext.cell_volumes(old)).sum())
            share = float(np.abs(ext.cell_volumes(old))[cmap.replaced_old].sum()) / vdom if vdom > 0 else 1.0
        except Exception:
            share = 1.0
        if mismatch is None:
            vo = float(np.abs(ext.cell_volumes(old))[cmap.replaced_old].sum())
            vn = float(np.abs(ext.cell_volumes(new))[cmap.replaced_new].sum())
            mismatch = (vn - vo) / vo if vo else 0.0
        self.last_assembly.update({
            'coverage_min': self._gated_coverage_min(assembled),
            'volume_mismatch': float(mismatch),
            'window_volume_share': share,
            'volume_rtol': self.cfg.volume_rtol(),
            'first_order_fallback': list(getattr(report, 'first_order_fallback', [])),
            'transfer_warnings': len(getattr(report, 'warnings', [])),
            'flux_transfer': json.dumps(flux_transfer.summary(getattr(self, 'last_flux_report', None)), default=str),   # str: the driver's event log keeps scalars only
            **asm.seam_event_record(old, new, cmap.replaced_old),     # WP2.5: seams before / after / absorbed
        })

    # a stitched solver run writes the coupled faces of nonConformalCyclic / nonConformalError patches as
    # ``value nonuniform List<T> N ( ... )`` although the polyMesh lists them with 0 faces
    _STITCHED_NCC_VALUE = re.compile(
        r'(type[ \t]+nonConformal(?:Cyclic|Error);\s*value[ \t]+)nonuniform[ \t]+List<(\w+)>\s*'
        r'\d+\s*\(\r?\n.*?\r?\n\)\s*;', re.S)

    def _transfer_source(self, ctx: EventContext, cand: str, has_ncc: bool):
        """(case dir transfer_case reads, scratch dir to delete or None).

        On a mesh that already has non-conformal couples (second event) the live time directory is copied to
        ``<cand>/remesh_src`` with the runtime-sized ``value`` lists of the couple and error patches replaced
        by ``uniform 0``; those faces do not exist in constant/polyMesh and the live files are never touched.
        The flux through a stitched interface lives in those lists and is not transferred: the retained cells
        next to the interface get their continuity back from the first pressure correction (restart boost).
        """
        tdir = os.path.join(ctx.case_dir, ctx.time_name)
        if not has_ncc:
            return ctx.case_dir, None
        scratch = os.path.join(cand, 'remesh_src')
        dst = os.path.join(scratch, ctx.time_name)
        os.makedirs(dst, exist_ok=True)
        for n in os.listdir(tdir):
            path = os.path.join(tdir, n)
            if os.path.isdir(path):
                if n == 'uniform':
                    shutil.copytree(path, os.path.join(dst, n), dirs_exist_ok=True)
                continue
            try:
                text = _read_field_text(path)      # FF-1114r: a binary result field is copied as ascii, not mangled
            except trf.FieldFormatError:
                shutil.copyfile(path, os.path.join(dst, n))   # a binary list the converter does not know: bytes kept
                continue
            if 'nonConformal' in text:
                text = self._STITCHED_NCC_VALUE.sub(self._zero_of, text)
            _write_text(os.path.join(dst, n[:-3] if n.endswith('.gz') else n), text)
        return scratch, scratch

    _UNIFORM_LINE = re.compile(r'(?m)^internalField +uniform +([^;]*);')

    @classmethod
    def _repair_uniform_vectors(cls, live_case: str, cand: str, time_name: str) -> None:
        """transfer_case writes a uniform vector/tensor internalField with its first component only
        (``format_value`` treats a 1-D array as a scalar). A uniform field maps to itself, so the live
        file's own entry is copied back (workaround, see the report)."""
        ldir, cdir = os.path.join(live_case, time_name), os.path.join(cand, time_name)
        for name in os.listdir(cdir):
            cpath, lpath = os.path.join(cdir, name), os.path.join(ldir, name)
            if not (os.path.isfile(cpath) and os.path.isfile(lpath)):
                continue
            ctext = _read_text(cpath)
            cm = cls._UNIFORM_LINE.search(ctext)
            if cm is None or cm.group(1).strip().startswith('('):
                continue
            try:
                lm = cls._UNIFORM_LINE.search(_read_field_text(lpath))
            except trf.FieldFormatError:
                continue
            if lm is None or not lm.group(1).strip().startswith('('):
                continue
            _write_text(cpath, ctext[:cm.start()] + lm.group(0) + ctext[cm.end():])

    _EMPTY_NCC_VALUE = re.compile(
        r'(type[ \t]+nonConformalCyclic;[ \t\r\n]*value[ \t]+)nonuniform[ \t]+List<(\w+)>[ \t\r\n]*0[ \t\r\n]*'
        r'\([ \t\r\n]*\)[ \t\r\n]*;')

    @staticmethod
    def _zero_of(m) -> str:
        zero = {'scalar': '0', 'vector': '(0 0 0)', 'symmTensor': '(0 0 0 0 0 0)',
                'tensor': '(0 0 0 0 0 0 0 0 0)'}.get(m.group(2), '0')
        return f'{m.group(1)}uniform {zero};'

    @classmethod
    def _strip_empty_ncc_values(cls, cand: str, time_name: str) -> None:
        """Surface fields are written with a zero-length ``value`` on the new couple patches; the
        solver connects the interfaces on read and then expects one value per coupled face, so the
        entry becomes ``uniform 0`` (sized by the solver; the first corrector pass sets it)."""
        tdir = os.path.join(cand, time_name)
        for name in os.listdir(tdir):
            path = os.path.join(tdir, name)
            if not os.path.isfile(path):
                continue
            text = _read_text(path)
            if 'nonConformalCyclic' not in text:
                continue
            new_text, n = cls._EMPTY_NCC_VALUE.subn(cls._zero_of, text)
            if n:
                _write_text(path, new_text)

    def _fix_point_displacement(self, ctx: EventContext, cand: str, new: PolyMeshTopology) -> None:
        path = os.path.join(cand, ctx.time_name, self.cfg.pointdisplacement_name)
        if not os.path.isfile(path):
            return
        # point fields are not transferred (the displacement restarts at 0 on the re-baselined mesh), so
        # the file is rebuilt: patch blocks of the live file for original patches, new ones by role
        live = os.path.join(ctx.case_dir, ctx.time_name, self.cfg.pointdisplacement_name)
        blocks = {}
        if os.path.isfile(live):
            try:
                ltext = _read_field_text(live)    # FF-1114r: binary patch value lists become ascii first
            except trf.FieldFormatError:
                ltext = ''
            at = ltext.find('boundaryField')
            for m in re.finditer(r'(?m)^[ \t]*([\w.]+)[ \t]*\n?[ \t]*\{([^{}]*)\}', ltext[at:] if at >= 0 else ''):
                blocks[m.group(1)] = m.group(2).strip()
        zero = 'value           uniform (0 0 0);'
        out = ['FoamFile\n{\n    version     2.0;\n    format      ascii;\n    class       pointVectorField;\n'
               f'    location    "{ctx.time_name}";\n    object      {self.cfg.pointdisplacement_name};\n}}\n',
               'dimensions      [0 1 0 0 0 0 0];\n', 'internalField   uniform (0 0 0);\n', 'boundaryField\n{']
        for p in new.patches:
            if p.type in ('nonConformalCyclic', 'nonConformalError'):
                body = f'type            {p.type};'
            elif p.name in (ext.INNER_PATCH, asm.REGION_SIDE_INNER):
                body = 'type            calculated;'
            elif p.name in (ext.OUTER_PATCH, asm.REGION_SIDE_OUTER):
                body = f'type            fixedValue;\n        {zero}'
            elif p.name in blocks:
                body = blocks[p.name]
            elif p.type == 'empty':
                body = 'type            empty;'
            else:
                body = f'type            fixedValue;\n        {zero}'
            out.append(f'    {p.name}\n    {{\n        {body}\n    }}')
        out.append('}\n')
        _write_text(path, '\n'.join(out) + '\n')

    def _read_vol(self, path: str):
        ff = trf.read_field_file(path)
        if ff.values is not None:
            return ff.values
        return None

    def _conservation(self, ctx: EventContext, cand: str, old, new, cmap) -> list:
        # the transfer computed its own mass / momentum / energy deltas for what the solver conserves
        # (compressible: mass-weighted, per region density); those are the acceptance values, not a fixed rho_ref
        own = dict(getattr(self.last_transfer_report, 'conservation_deltas', None) or {})
        if own:
            return [ConservationDelta(q, 0.0, float(v), 1.0) for q, v in own.items()]
        vname = self.cfg.velocity_field
        po, pn = os.path.join(ctx.case_dir, ctx.time_name, vname), os.path.join(cand, ctx.time_name, vname)
        if not (os.path.isfile(po) and os.path.isfile(pn)):
            return []
        fo, fn = trf.read_field_file(po), trf.read_field_file(pn)
        Uo = fo.values if fo.values is not None else np.tile(fo.uniform, (old.nCells, 1))
        Un = fn.values if fn.values is not None else np.tile(fn.uniform, (new.nCells, 1))
        return trf.conservation(old, new, {'U': (Uo, Un)}, self.cfg.rho_ref, self.cfg.u_ref, cmap)

    # -- validate -------------------------------------------------------------
    @staticmethod
    def _checkmesh_limits(ctx: EventContext) -> list:
        """``-nonOrthThreshold`` / ``-skewThreshold`` of checkMesh (OpenFOAM 13 checkMesh.C, defaults 70 and 4) when
        the Acceptance fail lines differ, so that its "Mesh OK" follows the setting."""
        th, out = ctx.thresholds, []
        if abs(th.max_non_orthogonality - 70.0) > 1e-9:
            out += ['-nonOrthThreshold', f'{th.max_non_orthogonality:g}']
        if abs(th.max_skewness - 4.0) > 1e-9:
            out += ['-skewThreshold', f'{th.max_skewness:g}']
        return out

    def validate(self, ctx: EventContext, plan: AttemptPlan, candidate_dir: str, assembled: Assembled,
                 transferred: TransferResult) -> ValidationReport:
        rep = ValidationReport(coverage=list(assembled.coverage))
        self._note_transfer_facts(rep)
        res = self.exe.run(candidate_dir, ['checkMesh', '-constant', *self._checkmesh_limits(ctx)], 'log.checkMesh',
                           self.cfg.checkmesh_timeout)
        if not res.ok:
            rep.quality = {'mesh_ok': False}
            rep.restart_ok = False
            rep.restart_detail = 'checkMesh did not run: ' + res.tail(4)
            return rep
        rep.quality = parse_checkmesh_output(res.log_text())
        rep.field_ranges = self._field_ranges(os.path.join(candidate_dir, ctx.time_name))
        rep.conservation = list(transferred.conservation)
        if self.runner is not None and self.cfg.restart_steps > 0:
            rep.restart_ok, rep.restart_detail = self._restart_test(ctx, candidate_dir, rep)
        return rep

    def _note_transfer_facts(self, rep: ValidationReport) -> None:
        """What the transfer report says about conservation, for the acceptance gate (WP0a)."""
        tr, la = self.last_transfer_report, self.last_assembly
        if tr is not None:
            rep.first_order_fallback = list(getattr(tr, 'first_order_fallback', []) or [])
            rep.transfer_warnings = list(getattr(tr, 'warnings', []) or [])
            rep.compressible_mode = str(getattr(tr, 'compressible_mode', 'off'))
            rep.nonconservative_fallbacks = list(getattr(tr, 'nonconservative_fallbacks', []) or [])
            rep.compressible = bool(getattr(tr, 'mass_weighted', None) or getattr(tr, 'eos_model', '')
                                    or str(getattr(tr, 'compressible_mode', 'off')) != 'off')
            rep.eos_mismatch_max = dict(getattr(tr, 'eos_mismatch_max', {}) or {})
            ev = getattr(tr, 'conservation_event', {}) or {}
            keys = getattr(tr, 'conserved_quantities', None) or list(ev)
            rep.remap_defects = {k: ev[k].get('remap_defect', 0.0) for k in keys
                                 if isinstance(ev.get(k), dict)}
        if la and la.get('volume_mismatch') is not None:
            rep.volume_mismatch = la['volume_mismatch']
            rep.volume_tolerance = float(la.get('volume_rtol', self.cfg.volume_rtol()))                 + max(0.0, 1.0 - float(la.get('coverage_min', 1.0)))

    @staticmethod
    def _field_ranges(tdir: str) -> dict:
        out = {}
        for fn in sorted(os.listdir(tdir)):
            p = os.path.join(tdir, fn)
            if not os.path.isfile(p) or trf._DERIVED.match(fn):
                continue
            try:
                ff = trf.read_field_file(p)
            except trf.FieldFormatError:
                continue
            if not trf._FIELD_RE.match(ff.cls) or ff.kind[0] != 'vol' or ff.values is None:
                continue
            v = ff.values
            out[fn] = (float(np.linalg.norm(v, axis=1).min() if v.shape[1] > 1 else v.min()),
                       float(np.linalg.norm(v, axis=1).max() if v.shape[1] > 1 else v.max()))
        return out

    def _restart_test(self, ctx: EventContext, cand: str, rep: ValidationReport):
        sysd = os.path.join(cand, 'system')
        saved = {n: open(os.path.join(sysd, n), 'rb').read() for n in os.listdir(sysd)
                 if os.path.isfile(os.path.join(sysd, n))}
        before = rep.field_ranges.get(self.cfg.velocity_field, (0.0, 0.0))[1]
        # the live controlDict endTime is the end of the current chunk; the runner state holds the real one
        live_state = os.path.join(ctx.case_dir, 'remesh', 'runner.json')
        if os.path.isfile(live_state):
            os.makedirs(os.path.join(cand, 'remesh'), exist_ok=True)
            shutil.copyfile(live_state, os.path.join(cand, 'remesh', 'runner.json'))
        tail, bad = {}, []
        try:
            chunk = self.runner.run_chunk(cand, self.cfg.restart_steps, boost_correctors=True)
            # read the trial's results before the cleanup below deletes its time directories
            if chunk.ok:
                tail = self._field_ranges_at(cand, chunk.time_name)
                bad = self._stitch_problems(cand)
        finally:
            for n, data in saved.items():
                with open(os.path.join(sysd, n), 'wb') as fh:
                    fh.write(data)
            for t, name in time_dirs(cand):
                if name != ctx.time_name and t > float(ctx.time_name):
                    shutil.rmtree(os.path.join(cand, name), ignore_errors=True)
            shutil.rmtree(os.path.join(cand, 'remesh'), ignore_errors=True)
        flow = self.cfg.velocity_field in rep.field_ranges
        rep.restart_metrics = {'flow': flow}
        for k in ('first_continuity_error', 'max_continuity_error'):
            if k in chunk.metrics:
                rep.restart_metrics[k] = chunk.metrics[k]
        if not chunk.ok:
            return False, chunk.message
        if chunk.metrics.get('mesh_ok') is False:
            return False, 'checkMesh failed after the restart test'
        if bad:
            return False, 'OpenFOAM stitching coverage below the gate: ' + '; '.join(bad)
        if self.cfg.velocity_field not in rep.field_ranges:
            # mesh-only run (movingMesh): no flow field to check
            return True, (f'{self.cfg.restart_steps} steps to t={chunk.time_name}; '
                          f'no {self.cfg.velocity_field} (mesh only)')
        if self.cfg.velocity_field not in tail:
            return False, (f'restart test wrote no {self.cfg.velocity_field} at t={chunk.time_name}: '
                           'nothing to check, not a pass')
        after = tail[self.cfg.velocity_field][1]
        if not np.isfinite(after) or after > self.cfg.restart_blowup_factor * max(before, self.cfg.u_ref):
            return False, f'|{self.cfg.velocity_field}| grew from {before:g} to {after:g} in the restart test'
        return True, f'{self.cfg.restart_steps} steps to t={chunk.time_name}; |U|max {after:g}; ' \
                     f'first continuity error {chunk.metrics.get("first_continuity_error", float("nan")):.3g}'

    def _stitch_problems(self, cand: str) -> list:
        """Authoritative coverage check: the stitcher's own report in the newest solver log of ``cand``."""
        logs = [os.path.join(cand, n) for n in os.listdir(cand) if n.startswith('log.') and n.endswith('foamRun')]
        if not logs:
            return []
        newest = max(logs, key=os.path.getmtime)
        return stitch_coverage_problems(_read_text(newest), self.cfg.coverage_kwargs()['eps'])

    def _field_ranges_at(self, cand: str, time_name: str) -> dict:
        d = os.path.join(cand, time_name)
        return self._field_ranges(d) if os.path.isdir(d) else {}


# --------------------------------------------------------------------------
# Factory
# --------------------------------------------------------------------------

def _is_derived(name: str) -> bool:
    return bool(trf._DERIVED.match(name))


def requirements_from_case(case_dir: str, time_name: str) -> RestartRequirements:
    """What a restart from ``time_name`` needs: every transferable file the live time directory has."""
    tdir = os.path.join(case_dir, time_name)
    fields = [n for n in sorted(os.listdir(tdir))
              if os.path.isfile(os.path.join(tdir, n)) and not _is_derived(n) and not n.startswith('.')]
    udir = os.path.join(tdir, 'uniform')
    uni = [n for n in sorted(os.listdir(udir)) if os.path.isfile(os.path.join(udir, n))] \
        if os.path.isdir(udir) else []
    return RestartRequirements(fields=fields, uniform_files=uni, require_uniform_dir=os.path.isdir(udir))


logger = logging.getLogger(__name__)


def read_remesh_dict(case_dir: str):
    """``RemeshSettings`` from ``system/remeshDict`` (the file the writer produces)."""
    from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
    from foamflow.base.dynamic_mesh.remesh_settings import (
        BackendOverride, MappingMethod, RemeshFormulation, RemeshSettings, TriggerSettings,
    )
    from foamflow.services.dynamic_mesh.remesh.contracts import RecoveryLimits
    d = ParsedParameterFile(os.path.join(case_dir, 'system', 'remeshDict')).content
    s = RemeshSettings()
    try:
        s.formulation = RemeshFormulation(d.get('formulation', 'off'))
    except ValueError:
        s.formulation = RemeshFormulation.OFF
    z = d.get('zones', {})
    zdef = ZoneParameters()
    camel = {'extra_protected_rings': 'extraProtectedRings', 'min_buffer_cells': 'minBufferCells',
             'displacement_safety': 'displacementSafety', 'predicted_displacement': 'predictedDisplacement',
             'clearance_factor': 'clearanceFactor', 'min_body_gap_factor': 'minBodyGapFactor',
             'max_interface_normal_turn_deg': 'maxInterfaceNormalTurnDeg', 'layer_aspect_min': 'layerAspectMin',
             'layer_growth_tol': 'layerGrowthTol'}
    s.zones = ZoneParameters(**{k: type(getattr(zdef, k))(z.get(v, getattr(zdef, k))) for k, v in camel.items()})
    t = d.get('trigger', {})
    tdef = TriggerSettings()
    s.trigger = TriggerSettings(**{k: type(getattr(tdef, k))(t.get(tag, getattr(tdef, k)))
                                   for k, (tag, _cast) in TriggerSettings._TAGS.items()})
    r = d.get('recovery', {})
    rdef = RecoveryLimits()
    s.recovery = RecoveryLimits(
        max_candidates_per_event=int(r.get('maxCandidatesPerEvent', rdef.max_candidates_per_event)),
        max_window_growth=float(r.get('maxWindowGrowth', rdef.max_window_growth)),
        max_dt_halvings=int(r.get('maxDtHalvings', rdef.max_dt_halvings)),
        max_extra_rings=int(r.get('maxExtraRings', rdef.max_extra_rings)),
        max_continuity_error=float(r.get('maxContinuityError', rdef.max_continuity_error)))
    tr = d.get('transfer', {})
    try:
        s.mapping_method = MappingMethod(tr.get('mappingMethod', 'conservative'))
    except ValueError:
        pass
    s.u_ref = float(tr.get('Uref', 0.0))
    ov = d.get('backendOverride', 'none')
    try:
        s.backend_override = BackendOverride(ov) if ov and ov != 'none' else None
    except ValueError:
        s.backend_override = None
    _read_extra_settings(d, s)
    from foamflow.base.dynamic_mesh.remesh_settings import migrate_keep_history   # FA-RB-002: an old remeshDict
    s.checkpoints_kept = migrate_keep_history({'checkpoints_kept': s.checkpoints_kept},
                                              tr.get('keepHistory', False))['checkpoints_kept']
    from foamflow.base.dynamic_mesh import remesh_advanced
    s.advanced = remesh_advanced.from_dictionary(d.get('advanced', {}))      # FA-A76-8 .. FA-A77-9
    return s


def _dict_bool(value, default):
    if isinstance(value, bool):
        return value
    if not isinstance(value, (int, float)):
        text = str(value).strip().lower()      # str, or PyFoam's BoolProxy ('yes' / 'no')
        if text in ('true', 'yes', 'on', '1'):
            return True
        if text in ('false', 'no', 'off', '0', 'none'):
            return False
    return default


def _read_extra_settings(d, s):
    """The GUI-exposed keys of ``system/remeshDict`` (sizing, layers, contact, transfer, run) into ``s``.

    A missing or malformed key keeps the default, so a remeshDict written before these keys existed
    reads exactly as before.
    """
    from foamflow.base.dynamic_mesh import remesh_settings as rs
    for attr, group, tag, kind in rs._EXTRA:
        section = d.get(group, {})
        if not hasattr(section, 'get') or tag not in section:
            continue
        raw, default = section.get(tag), getattr(s, attr)
        try:
            if kind == 'bool':
                value = _dict_bool(raw, default)
            elif kind == 'int':
                value = int(raw)
            elif kind == 'float':
                value = float(raw)
            elif kind == 'str':
                value = '' if raw is None else str(raw).strip('"')
            else:
                value = kind(str(raw))
        except (TypeError, ValueError):
            value = default
        setattr(s, attr, value)


# remeshDict key -> candidates ``((config role, field name), ...)``; the first candidate whose config
# object has the field receives the value, and a key no candidate accepts is skipped with a debug log
# (the backend side of a setting may not exist yet, or may be added on another branch). This table is
# the ONE place that says which backend field a remeshDict key drives. Roles: ``snappy`` (the snappy
# backend parameters), ``zones`` (ZoneParameters), ``steps`` (StepsConfig), ``driver`` (RemeshDriver), ``controller`` (RecoveryController), ``wall_contact`` (StepsConfig.wall_contact, WallContactParameters).
# An optional third element converts the stored value for that field.
REMESH_DICT_BACKEND_MAP = {
    'keepInteriorRefinement': (('snappy', 'keep_interior_refinement'),),
    'gapCells':               (('steps', 'gap_cells', float),),
    'maxLayerSizeJump':       (('steps', 'max_layer_size_jump', float),),
    'windowReleaseDistance':  (('steps', 'window_release_distance', float),),
    'windowReleaseHysteresis': (('steps', 'window_release_hysteresis', float),),
    'maxTotalCells':          (('steps', 'max_total_cells', int),),
    'rebuildBodyLayers':      (('steps', 'rebuild_body_layers'),),
    'bodyLayerCount':         (('steps', 'body_layer_count', int),),
    'bodyLayerFirstThickness': (('steps', 'body_layer_first', float),),
    'bodyLayerExpansion':     (('steps', 'body_layer_expansion', float),),
    'backgroundCellSize':     (('snappy', 'background_cell_size', lambda v: v if v > 0 else None),),
    'interfaceLevels':        (('snappy', 'interface_levels'),),
    'featureExtraLevels':     (('snappy', 'feature_extra_levels'),),
    'interfaceCornersOnly':   (('snappy', 'interface_corners_only'),),
    'keepWallLayers':         (('wall_contact', 'keep_wall_layers'),),
    'adaptiveNarrowing':      (('wall_contact', 'adaptive_narrowing'),),
    'minProtectedRings':      (('wall_contact', 'min_protected_rings'),),
    'minBufferCellsFloor':    (('wall_contact', 'min_buffer_cells_floor'),),
    'contactGapCells':        (('wall_contact', 'contact_gap_cells'),),
    'compressibleTransfer':   (('steps', 'compressible_transfer'),),
    'gasConstant':            (('steps', 'gas_constant', lambda v: v if v > 0 else None),),     # 0 = not set
    'cv':                     (('steps', 'cv', lambda v: v if v > 0 else None),),
    'volumePolicy':           (('steps', 'volume_policy'),),
    'transferOrder':          (('steps', 'transfer_order'),),
    'dtAfterEvent':           (('steps', 'dt_after_event'),),
    'fluxTransfer':           (('steps', 'flux_transfer'),),
    'keepRateState':          (('steps', 'keep_rate_state'),),
    'sharpenInterface':       (('steps', 'sharpen_interface'),),
    'morphPredictive':        (('morph', 'predictive'),),
    'morphMaxStrain':         (('morph', 'max_strain', float),),
    'morphQuadraticLookAhead': (('morph', 'look_ahead_quadratic'),),
    'archiveOldTimes':        (('driver', 'archive_old_times'),),
    'keepTimes':              (('driver', 'keep_times'),),
    'archiveMode':            (('driver', 'archive_mode'),),
    'archiveDir':             (('driver', 'archive_dir'),),
    'diskBudgetGB':           (('driver', 'disk_budget_gb'),),
    'diskFreeFloorGB':        (('driver', 'disk_free_floor_gb'),),
    'checkpointsKept':        (('driver', 'checkpoint_keep'),),
    'compressOldCheckpoints': (('driver', 'compress_old_checkpoints'),),
    'postSnapSmoothing':      (('snappy', 'post_snap_smoothing'),),
    'smoothSkew':             (('snappy', 'smooth_skew'),),
    'lastResortWindow':       (('controller', 'last_resort'),),
}


# Fields set IN ADDITION to the first match above (each applied when its config object has the field).
REMESH_DICT_BACKEND_EXTRA = {
    'gapCells': (('steps', 'auto_gap_refinement', lambda v: v > 0),),     # gapCells 0 turns automatic gap refinement off
}


class SnappyBackendSettings:
    """The snappy backend's parameters, as the ``backend_settings`` dict that reaches
    ``params_from_settings``: a field is accepted when ``SnappyParams`` has it, and is written under its
    field name unless the caller already supplied that key."""

    def __init__(self, settings: dict):
        from foamflow.services.dynamic_mesh.remesh.backends import SnappyParams
        self.settings = settings
        self._known = SnappyParams()

    def __getattr__(self, name):
        if name.startswith('_') or name == 'settings' or not hasattr(self._known, name):
            raise AttributeError(name)
        return self.settings.get(name, getattr(self._known, name))

    def __setattr__(self, name, value):
        if name in ('settings', '_known'):
            object.__setattr__(self, name, value)
        elif name not in self.settings:
            self.settings[name] = value
            parts = name.split('_')                       # params_from_settings also reads the camelCase alias
            self.settings.setdefault(parts[0] + ''.join(p.title() for p in parts[1:]), value)


# FA-A76-3, -8 .. -13, FA-A77-8, -9: the Advanced group (remesh_advanced.ROWS) -> the pipeline objects that used the
# constant. Every target listed is set (a value can feed several objects); roles as above, plus ``runner`` (the
# WslSolverRunner), ``thresholds`` (TriggerThresholds), ``context`` (the EventContext options of make_context),
# ``validation`` (ValidationThresholds, only when make_driver builds it), ``snappy_quality`` / ``snappy_layers``
# (the meshQualityControls / layerControls entries of the snappy backend settings). An explicit backend setting
# wins, as for REMESH_DICT_BACKEND_MAP.
def _feature_snap(v):
    return {'on': True, 'off': False}.get(v)          # auto: None, the backend decides from the sharp edges


def _corner_kinds(v):
    return {'convex': 'convex', 'concave': 'concave'}.get(v, 'convex,concave')


ADVANCED_BACKEND_MAP = {
    'windowEdgeDistanceCells': (('thresholds', 'window_edge_distance_cells', float),),
    'tightenPerHalving':       (('driver', 'tighten', float),),
    'minChunksBetweenEvents':  (('driver', 'min_chunks', int),),
    'restartSteps':            (('steps', 'restart_steps', int),),
    'restartBlowupFactor':     (('steps', 'restart_blowup_factor', float),),
    'postRemeshCorrectors':    (('runner', 'post_remesh_correctors', int),),
    'postAcceptChunks':        (('driver', 'post_accept_chunks', int),),
    'maxEvents':               (('driver', 'max_events', int),),
    'transferFallbacks':       (('context', 'transfer_fallbacks', bool),),
    'windowGrowthStep':        (('context', 'window_growth_step', float),),
    'maxStrategies':           (('context', 'max_strategies', int),),
    'allowRelaxationChange':   (('runner', 'allow_relaxation_change', bool),),
    'minRelaxation':           (('runner', 'min_relaxation', float),),
    'solverTimeout':           (('runner', 'solver_timeout', float),),
    'checkMeshTimeout':        (('runner', 'checkmesh_timeout', float), ('steps', 'checkmesh_timeout', float),
                                ('snappy', 'checkmesh_timeout', float)),
    'nccTimeout':              (('steps', 'ncc_timeout', float),),
    'snappyTimeout':           (('snappy', 'timeout', float),),
    'growWindow':              (('steps', 'grow_window', bool),),
    'growTrigger':             (('steps', 'grow_trigger', float),),
    'growTarget':              (('steps', 'grow_target', float),),
    'growThroughWalls':        (('steps', 'grow_through_walls', bool),),
    'maxConcave':              (('snappy_quality', 'maxConcave', float),),
    'minVol':                  (('snappy_quality', 'minVol', float),),
    'minTetQuality':           (('snappy_quality', 'minTetQuality', float),),
    'minTwist':                (('snappy_quality', 'minTwist', float),),
    'minDeterminant':          (('snappy_quality', 'minDeterminant', float),),
    'minFaceWeight':           (('snappy_quality', 'minFaceWeight', float),),
    'minVolRatio':             (('snappy_quality', 'minVolRatio', float),),
    'nSmoothScale':            (('snappy_quality', 'nSmoothScale', int),),
    'errorReduction':          (('snappy_quality', 'errorReduction', float),),
    'nCellsBetweenLevels':     (('snappy', 'nCellsBetweenLevels', int),),
    'tolerance':               (('snappy', 'tolerance', float),),
    'nSolveIter':              (('snappy', 'nSolveIter', int),),
    'nRelaxIter':              (('snappy', 'nRelaxIter', int),),
    'nSmoothPatch':            (('snappy', 'nSmoothPatch', int),),
    'nFeatureSnapIter':        (('snappy', 'nFeatureSnapIter', int),),
    'resolveFeatureAngle':     (('snappy', 'resolveFeatureAngle', float),),
    'featureAngle':            (('snappy', 'featureAngle', float),),
    'explicitFeatureSnap':     (('snappy', 'explicitFeatureSnap', _feature_snap),),
    'layerNGrow':              (('snappy_layers', 'nGrow', int),),
    'layerFeatureAngle':       (('snappy_layers', 'featureAngle', float),),
    'layerMaxFaceThicknessRatio': (('snappy_layers', 'maxFaceThicknessRatio', float),),
    'layerNSmoothSurfaceNormals': (('snappy_layers', 'nSmoothSurfaceNormals', int),),
    'layerNSmoothThickness':   (('snappy_layers', 'nSmoothThickness', int),),
    'layerMinMedialAxisAngle': (('snappy_layers', 'minMedialAxisAngle', float),),
    'layerMaxThicknessToMedialRatio': (('snappy_layers', 'maxThicknessToMedialRatio', float),),
    'layerNSmoothNormals':     (('snappy_layers', 'nSmoothNormals', int),),
    'layerSlipFeatureAngle':   (('snappy_layers', 'slipFeatureAngle', float),),
    'layerNRelaxIter':         (('snappy_layers', 'nRelaxIter', int),),
    'layerNBufferCellsNoExtrude': (('snappy_layers', 'nBufferCellsNoExtrude', int),),
    'layerNLayerIter':         (('snappy_layers', 'nLayerIter', int),),
    'layerNRelaxedIter':       (('snappy_layers', 'nRelaxedIter', int),),
    'layerRelaxedMaxNonOrtho': (('snappy_layers', 'relaxedMaxNonOrtho', float),),
    'interiorBoxCap':          (('snappy', 'interior_box_cap', int),),
    'interiorCellBudgetFactor': (('snappy', 'interior_cell_budget_factor', float),),
    'interiorBudget3D':        (('snappy', 'interior_budget_3d', float),),
    'interiorLevelHeadroom':   (('snappy', 'interior_level_headroom', int),),
    'cornerKinds':             (('snappy', 'interface_corner_kinds', _corner_kinds),),
    'cornerHalfWidth':         (('snappy', 'interface_corner_half', float),),
    'cornerAngle':             (('snappy', 'interface_corner_angle', float),),
    'sliverVolumeFraction':    (('snappy', 'min_cell_volume_fraction', float),),
    'checkAllGeometry':        (('runner', 'check_all_geometry', bool),),
    'layerCoverageMin':        (('steps', 'layer_coverage_min', float),),
    'firstCellTolerance':      (('steps', 'first_cell_tol', float),),
    'wallErrorTolerance':      (('steps', 'wall_error_tol', float),),
    'maxEosMismatch':          (('validation', 'max_eos_mismatch', float),),
    'fieldBounds':             (('validation', 'field_bounds', None),),
}


class EntryTarget:
    """A dict of the backend settings (``meshQualityControls`` / ``layerControls``) as a config object whose
    attributes are the entries in ``known``; an entry already present (an explicit setting) is kept."""

    def __init__(self, entries: dict, known):
        object.__setattr__(self, '_entries', entries)
        object.__setattr__(self, '_known', set(known))

    def __getattr__(self, name):
        if name.startswith('_') or name not in self._known:
            raise AttributeError(name)
        return self._entries.get(name)

    def __setattr__(self, name, value):
        self._entries.setdefault(name, value)


def apply_advanced_to_backends(settings, **configs) -> dict:
    """Push the Advanced group of ``settings`` into the pipeline objects named in ``configs`` as
    ``ADVANCED_BACKEND_MAP`` says. Returns ``{tag: ['role.field', ...]}`` for what was applied."""
    from foamflow.base.dynamic_mesh import remesh_advanced
    adv = getattr(settings, 'advanced', None) or remesh_advanced.RemeshAdvanced()
    values = remesh_advanced.values(adv)
    applied = {}
    for tag, targets in ADVANCED_BACKEND_MAP.items():
        for role, field_name, *conv in targets:
            target = configs.get(role)
            if target is None or not hasattr(target, field_name):
                continue
            value = values[tag]
            if tag == 'fieldBounds':          # explicit bounds of the caller win over the setting
                value = {**remesh_advanced.parse_field_bounds(value), **(getattr(target, field_name) or {})}
            elif conv and conv[0] is not None:
                value = conv[0](value)
            setattr(target, field_name, value)
            applied.setdefault(tag, []).append(f'{role}.{field_name}')
    return applied


def remesh_dict_values(settings) -> dict:
    """``{remeshDict key: value}`` for every key in ``REMESH_DICT_BACKEND_MAP``."""
    from foamflow.base.dynamic_mesh import remesh_settings as rs
    out = {}
    for attr, group, tag, kind in rs._EXTRA:
        value = getattr(settings, attr)
        out[tag] = value.value if hasattr(value, 'value') else value
    out['checkMeshEveryStep'] = settings.checks_every_step
    return out


def apply_remesh_dict_to_backends(settings, **configs) -> dict:
    """Push the settings' remeshDict values into the backend config objects named in ``configs``
    (``snappy=``, ``zones=``, ``steps=``, ``driver=``) as ``REMESH_DICT_BACKEND_MAP`` says.

    Returns ``{key: 'role.field'}`` for what was applied. Keys with no accepting field are skipped
    with a debug log.
    """
    values = remesh_dict_values(settings)
    applied = {}
    for key, candidates in REMESH_DICT_BACKEND_MAP.items():
        for cand in candidates:
            role, field_name = cand[0], cand[1]
            target = configs.get(role)
            if target is None or not hasattr(target, field_name):
                continue
            value = cand[2](values[key]) if len(cand) > 2 else values[key]
            setattr(target, field_name, value)
            applied[key] = f'{role}.{field_name}'
            break
        else:
            logger.debug('remeshDict key %s has no backend field yet; skipped', key)
        for role, field_name, convert in REMESH_DICT_BACKEND_EXTRA.get(key, ()):
            target = configs.get(role)
            if target is not None and hasattr(target, field_name):
                setattr(target, field_name, convert(values[key]))
    return _applyCheckEveryStep(values, configs, applied)  # FA-RB-001


def _typical_size(vol: np.ndarray) -> float:
    v = vol[vol > 0]
    return float(np.median(v) ** (1.0 / 3.0)) if v.size else 0.0


def python_trigger_metrics(case_dir: str, time_name: str, look_ahead_steps: int = 5, body_patches=(),
                           reference: Optional[tuple] = None, look_ahead_order: int = 1) -> dict:
    """Trigger metrics computed from the moved mesh, without checkMesh.

    ``max_volume_ratio``: the largest ``max(V/V0, V0/V)`` over the buffer cells (every cell before the first
    event, when there is no buffer zone), V0 being the volume in ``constant/polyMesh``, the mesh the case (or
    the last event's candidate) was built with. ``lookahead_min_volume``: the smallest cell volume over the
    same cells after extrapolating the points linearly ``look_ahead_steps`` steps (rate from the previous
    written time, or from the reference mesh at the first written time); ``lookahead_volume_ratio`` is
    ``max_volume_ratio`` on those extrapolated points, so a band compressing between two checks fires before it
    collapses (B02: 3.71 at the check, an FPE 47 steps later). ``window_edge_distance_cells``: the
    shortest distance from the moving bodies' patches and protected pointZones (where rigidBodyMotion's blending distance starts) to the window's ``*_outer`` interface patches, in
    typical (median) buffer cell sizes; only after an event. ``body_patches`` names the moving bodies' patches. ``reference`` may carry
    ``(ref_mesh, ref_volumes)`` to avoid re-reading ``constant/polyMesh``. ``look_ahead_order`` 2 (WP2.10) extrapolates
    quadratically from the two previous written times when both exist (a body that accelerates or turns round, as in
    an oscillation); with fewer it is linear, as order 1 always is.
    """
    case_dir = str(case_dir)
    ref, ref_vol = reference if reference is not None else (None, None)
    if ref is None:
        ref = read_polymesh(case_dir)
        ref_vol = ext.cell_volumes(ref)
    cur = copy.copy(ref)
    pdir = os.path.join(case_dir, time_name, 'polyMesh')
    if os.path.isfile(os.path.join(pdir, 'points')) or os.path.isfile(os.path.join(pdir, 'points.gz')):
        pts = _read_points(pdir)
        if pts.shape == ref.points.shape:
            cur.points = pts
    zone = ref.cellZones.get(ZoneSet.BUFFER_CELLZONE)
    cells = np.asarray(zone, dtype=np.int64) if zone is not None and len(zone) else np.arange(ref.nCells)
    vol = ext.cell_volumes(cur)
    out: dict = {}
    v0, v1 = ref_vol[cells], vol[cells]
    with np.errstate(divide='ignore', invalid='ignore'):
        ratio = np.where((v0 > 0) & (v1 > 0), np.maximum(v1 / v0, v0 / v1), np.inf)
    out['max_volume_ratio'] = float(ratio.max()) if ratio.size else 1.0
    # look-ahead
    times = [(t, n) for t, n in time_dirs(case_dir) if t <= float(time_name) + 1e-12]
    try:
        t_now = float(time_name)
        dt = float(get_entry(_read_text(os.path.join(case_dir, 'system', 'controlDict')), 'deltaT') or 0.0)
    except (OSError, ValueError):
        dt = 0.0
    if look_ahead_steps > 0 and dt > 0 and times:
        prev_pts, t_prev = ref.points, times[0][0]
        for t, n in reversed(times):
            if t < t_now - 1e-12 and _find_file(os.path.join(case_dir, n, 'polyMesh'), 'points') is not None:   # FF-0901: points.gz too
                prev_pts, t_prev = _read_points(os.path.join(case_dir, n, 'polyMesh')), t
                break
        if t_now - t_prev > 1e-12 and prev_pts.shape == cur.points.shape:
            fut = copy.copy(cur)
            horizon = look_ahead_steps * dt
            fut.points = cur.points + (cur.points - prev_pts) * (horizon / (t_now - t_prev))
            if look_ahead_order >= 2:
                quad = _quadratic_points(case_dir, times, t_now, t_prev, cur.points, prev_pts, horizon)
                if quad is not None:
                    fut.points = quad
            vf = ext.cell_volumes(fut)[cells]
            out['lookahead_min_volume'] = float(vf.min()) if cells.size else 0.0
            with np.errstate(divide='ignore', invalid='ignore'):
                fr = np.where((v0 > 0) & (vf > 0), np.maximum(vf / v0, v0 / vf), np.inf)
            out['lookahead_volume_ratio'] = float(fr.max()) if fr.size else 1.0
    # distance of the bodies to the window's outer interface, in cells
    outer = [p for p in ref.patches if re.search(r'(^|_)outer$', p.name) and p.nFaces]
    body_names = set(body_patches)
    if zone is not None and outer and body_names:
        body_pts = [np.concatenate(cur.faces[p.startFace:p.startFace + p.nFaces]) for p in ref.patches
                    if p.name in body_names and p.nFaces]
        if body_pts:                     # rigidBodyMotion's distance starts from the protected pointZones too
            body_pts += [np.asarray(z, dtype=np.int64) for n, z in (ref.pointZones or {}).items()
                         if re.fullmatch(r'protected_.+_points', n) and len(z)]
        if body_pts:
            from scipy.spatial import cKDTree
            op = np.unique(np.concatenate([np.concatenate(cur.faces[p.startFace:p.startFace + p.nFaces])
                                           for p in outer]))
            bp = np.unique(np.concatenate(body_pts))
            h = _typical_size(v1)
            if h > 0:
                out['window_edge_distance_cells'] = float(cKDTree(cur.points[op]).query(cur.points[bp])[0].min() / h)
    return out


def _quadratic_points(case_dir, times, t_now, t_prev, cur_pts, prev_pts, horizon):
    """Points ``horizon`` seconds after ``t_now`` from the three latest written times (velocity and acceleration of
    every point from the divided differences), or None when there is no earlier time with the same points."""
    for t, n in reversed(times):
        if t < t_prev - 1e-12 and _find_file(os.path.join(case_dir, n, 'polyMesh'), 'points') is not None:   # FF-0901: points.gz too
            p2 = _read_points(os.path.join(case_dir, n, 'polyMesh'))
            if p2.shape != cur_pts.shape:
                return None
            v1 = (cur_pts - prev_pts) / (t_now - t_prev)
            v0 = (prev_pts - p2) / (t_prev - t)
            acc = (v1 - v0) / (0.5 * (t_now - t))
            # velocity at t_now: the secant velocity v1 belongs to the midpoint of [t_prev, t_now]
            vel = v1 + acc * 0.5 * (t_now - t_prev)
            return cur_pts + vel * horizon + 0.5 * acc * horizon * horizon
    return None


def make_metrics_hook(case_dir: str, bodies: list, look_ahead_steps: int = 5, morph_settings=None):
    """``metrics_hook(case_dir, time_name, metrics)`` for ``RemeshDriver``: Python-side trigger metrics.

    The reference mesh (constant/polyMesh) and its volumes are read once per ``constant/polyMesh`` stamp, so a
    hook outliving an event (which replaces constant/polyMesh) re-reads them.
    """
    cache: dict = {}
    patch_names = {p for b in bodies for p in b.patches}

    def hook(cdir: str, time_name: str, metrics: dict) -> dict:
        try:
            pfile = os.path.join(str(cdir), 'constant', 'polyMesh', 'faces')
            stamp = (str(cdir), os.stat(pfile).st_mtime_ns if os.path.isfile(pfile) else None)
            if cache.get('stamp') != stamp:
                ref = read_polymesh(str(cdir))
                cache.update(stamp=stamp, ref=ref, vol=ext.cell_volumes(ref))
            out = python_trigger_metrics(cdir, time_name, look_ahead_steps, patch_names, (cache['ref'], cache['vol']),
                                         look_ahead_order=2 if morph_settings and morph_settings.look_ahead_quadratic else 1)
            if morph_settings is not None and morph_settings.predictive:      # WP2.10: motion-based look-ahead
                out.update(morph.trigger_metrics(str(cdir), morph_settings))
            return out
        except (OSError, ValueError, KeyError, StepFailure):
            return {}
    return hook


def make_driver(case_dir: str, settings=None, backend=None, *, runner: Optional[WslSolverRunner] = None,
                bodies: Optional[list] = None, thresholds: Optional[TriggerThresholds] = None,
                validation: Optional[ValidationThresholds] = None, rho_ref: float = 1.0,
                generator: Generator = Generator.UNKNOWN, backend_settings: Optional[dict] = None,
                restart_steps: Optional[int] = None, chunk_steps: Optional[int] = None,
                field_bounds: Optional[dict] = None,
                mapping_methods: Optional[tuple] = None) -> RemeshDriver:
    """Build a ready-to-run ``RemeshDriver`` for ``case_dir``.

    ``settings`` is a ``RemeshSettings``; when None it is read from
    ``system/remeshDict``. Bodies come from ``bodies`` or from the
    rigidBodyMotion bodies of ``constant/dynamicMeshDict``. Trigger limits come
    from ``settings.trigger`` unless ``thresholds`` is given (min_volume_ratio
    r maps to a symmetric volume ratio limit 1/r). The Advanced group of ``settings`` (``ADVANCED_BACKEND_MAP``)
    sets the former constants; ``restart_steps``, ``thresholds``, ``validation``, ``mapping_methods`` and explicit
    ``backend_settings`` given here win over it.
    """
    case_dir = str(case_dir)
    if settings is None:
        settings = read_remesh_dict(case_dir)
    if bodies is None:
        bodies = [BodySpec(name=n, patches=info['patches']) for n, info in read_dynamic_mesh_bodies(case_dir).items()]
    if not bodies:
        raise ValueError('no moving bodies found (constant/dynamicMeshDict has no rigidBodyMotion bodies)')
    if getattr(settings, 'contact_model', False):             # WP3.3 hook: the logic is in contact_case
        from foamflow.services.dynamic_mesh.remesh.contact_case import prepare_case
        prepare_case(case_dir, settings)
    if runner is None:
        from foamflow.services.dynamic_mesh.remesh.gui_adapter import make_runner
        runner = make_runner(settings)
    if generator == Generator.UNKNOWN and backend is not None:
        generator = getattr(backend, 'generator', Generator.UNKNOWN)
    cfg = StepsConfig(bodies=list(bodies), zone_params=settings.zones, u_ref=settings.u_ref or 1.0,
                      rho_ref=rho_ref, restart_steps=3 if restart_steps is None else restart_steps, generator=generator,
                      backend_settings=dict(backend_settings or {}), field_bounds=dict(field_bounds or {}),
                      # FA-A76-7: the one GUI layer aspect also decides which far walls carry layers
                      layer_aspect=(1.0 / settings.zones.layer_aspect_min
                                    if settings.zones.layer_aspect_min > 0 else 0.3))
    steps = RealRemeshSteps(cfg, runner)
    t = settings.trigger
    th = thresholds or TriggerThresholds(
        max_non_orthogonality=t.max_non_orthogonality, max_skewness=t.max_skewness,
        max_volume_ratio=1.0 / t.min_volume_ratio if t.min_volume_ratio > 0 else 10.0)
    val = validation or acceptance.validation_from_settings(settings)        # the Acceptance tab
    acceptance.apply_to_steps_config(cfg, settings)
    cfg.backend_settings.setdefault('qualityLimits', acceptance.quality_limits(settings))
    ctx_opts = _ContextOptions()                               # FA-A76-9 / FA-A77-9: set from the Advanced group below

    def methods() -> tuple:
        if mapping_methods:
            return tuple(mapping_methods)
        out = ('conservative', 'inverseDistance', 'cellPoint') if ctx_opts.transfer_fallbacks else ('conservative',)
        if settings.mapping_method.value == 'nearest':
            out = ('nearest',) + out if ctx_opts.transfer_fallbacks else ('nearest',)
        return out

    def make_context(cdir: str, time_name: str, steps_, backend_) -> EventContext:
        return EventContext(case_dir=cdir, time_name=time_name, backend=backend_, steps=steps_,
                            thresholds=val, requirements=requirements_from_case(cdir, time_name),
                            mapping_methods=methods(), halve_dt=lambda n: runner.halve_dt(cdir),
                            keep_checkpoints=driver.checkpoint_keep, max_strategies=ctx_opts.max_strategies,
                            window_growth_step=ctx_opts.window_growth_step)

    controller = RecoveryController(settings.recovery)
    ms = morph.MorphSettings()                                 # WP2.10: filled from the remeshDict keys below
    driver = RemeshDriver(case_dir, steps, controller, make_trigger(th), runner, backend=backend,
                          make_context=make_context, chunk_steps=chunk_steps or t.check_interval_steps,
                          metrics_hook=make_metrics_hook(case_dir, list(bodies),
                                                       max(t.look_ahead_steps, chunk_steps or t.check_interval_steps), ms),
                          thresholds=th)
    driver.drift_limit_percent = float(settings.max_cumulative_drift)       # Acceptance: the cumulative drift cap
    apply_remesh_dict_to_backends(settings, snappy=SnappyBackendSettings(cfg.backend_settings),
                                  zones=cfg.zone_params, steps=cfg, driver=driver, controller=controller,
                                  wall_contact=getattr(cfg, 'wall_contact', None), morph=ms)
    _apply_advanced(settings, cfg, driver, runner, ctx_opts, th if thresholds is None else None,
                    val if validation is None else None)
    if restart_steps is not None:
        cfg.restart_steps = restart_steps
    driver.morph = ms
    steps.morph_settings = ms                                  # 2dwall: the contact check reads it
    steps.chunk_steps_hint = int(chunk_steps or t.check_interval_steps)
    if ms.predictive:                                          # WP2.10: plan chunks from the predicted morph strain
        driver.chunk_planner = morph.make_chunk_planner(ms)
        if len(bodies) > 1:                                    # twofold: closest approach of two bodies, see morph.pair_event_gate
            wc = getattr(cfg, 'wall_contact', None)
            gap_cells = float(getattr(wc, 'contact_gap_cells', 0.0) or 0.0)
            driver.event_gate = lambda cdir, n, tn, refused='': morph.pair_event_gate(cdir, n, ms.max_strain, gap_cells, tn, refused)
        th.max_morph_strain = ms.max_strain
    return driver


@dataclass
class _ContextOptions:
    """EventContext options of ``make_driver``'s context factory; defaults are EventContext's own."""
    transfer_fallbacks: bool = True
    max_strategies: int = 3
    window_growth_step: float = 1.5


def _apply_advanced(settings, cfg, driver, runner, ctx_opts, thresholds, validation) -> dict:
    """FA-A76-3, -8 .. -13, FA-A77-8, -9: the Advanced group into the objects ``make_driver`` built."""
    from foamflow.services.dynamic_mesh.remesh.backends import DEFAULT_QUALITY, LAYER_CONTROL_DEFAULTS
    bs = cfg.backend_settings
    sub = bs.get('snappyHexMesh') if isinstance(bs.get('snappyHexMesh'), dict) else {}
    quality = EntryTarget(bs, [k for k in DEFAULT_QUALITY if k not in sub])
    layers = EntryTarget(bs.setdefault('layerControls', {}), LAYER_CONTROL_DEFAULTS)
    return apply_advanced_to_backends(settings, snappy=SnappyBackendSettings(bs), snappy_quality=quality,
                                      snappy_layers=layers, steps=cfg, driver=driver,
                                      runner=getattr(runner, '_inner', runner), context=ctx_opts,
                                      thresholds=thresholds, validation=validation)


def _applyCheckEveryStep(values: dict, configs: dict, applied: dict) -> dict:
    """FA-RB-001: checkMeshEveryStep on -> the driver runs one-step chunks, so the mesh
    quality check follows every time step; off leaves checkIntervalSteps as it is."""
    driver = configs.get('driver')
    if values.get('checkMeshEveryStep') and driver is not None and hasattr(driver, 'chunk_steps'):
        driver.chunk_steps = 1
        applied['checkMeshEveryStep'] = 'driver.chunk_steps'
    return applied
