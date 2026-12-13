"""Shared data contracts for moving-body local remeshing.

See planning/MOVING_BODY_REMESHING_PLAN.md. Every remesh module imports its
inputs and outputs from here, so modules written in parallel fit together.
Change this file only through the integration branch (rm-int).

Conventions
-----------
* Cell, face and point ids are 0-based OpenFOAM labels of one polyMesh.
* Faces 0..nInternalFaces-1 are internal (owner < neighbour); the rest belong
  to patches in order, as in constant/polyMesh/boundary.
* Arrays are numpy; ids are int64, coordinates float64.
* Nothing here touches Qt, CoreDB or the file system.
"""
from __future__ import annotations

import enum
import hashlib
from dataclasses import dataclass, field
from typing import Optional, Protocol

import numpy as np


# --------------------------------------------------------------------------
# Mesh
# --------------------------------------------------------------------------

@dataclass
class Patch:
    name: str
    type: str                      # e.g. 'wall', 'patch', 'symmetryPlane'
    startFace: int
    nFaces: int
    entries: dict = field(default_factory=dict)   # other boundary-dict keys, verbatim


@dataclass
class PolyMeshTopology:
    """An OpenFOAM polyMesh held in memory."""
    points: np.ndarray             # (nPoints, 3) float64
    faces: list                    # list of int64 arrays, point ids per face
    owner: np.ndarray              # (nFaces,) int64
    neighbour: np.ndarray          # (nInternalFaces,) int64
    patches: list                  # list[Patch], in boundary order
    cellZones: dict = field(default_factory=dict)    # name -> int64 array of cell ids
    faceZones: dict = field(default_factory=dict)    # name -> (face ids, flipMap bool array)
    pointZones: dict = field(default_factory=dict)   # name -> int64 array of point ids

    @property
    def nPoints(self) -> int:
        return int(self.points.shape[0])

    @property
    def nFaces(self) -> int:
        return len(self.faces)

    @property
    def nInternalFaces(self) -> int:
        return int(self.neighbour.shape[0])

    @property
    def nCells(self) -> int:
        top = int(self.owner.max()) if self.owner.size else -1
        if self.neighbour.size:
            top = max(top, int(self.neighbour.max()))
        return top + 1

    def patch(self, name: str) -> Patch:
        for p in self.patches:
            if p.name == name:
                return p
        raise KeyError(name)


def mesh_fingerprint(mesh: PolyMeshTopology) -> str:
    """sha256 of the mesh's geometry and topology (not its zones).

    Points are rounded to 12 significant digits so an ASCII write/read
    round trip keeps the fingerprint. Patch names, types and ranges are
    included; other patch entries and zones are not.
    """
    h = hashlib.sha256()
    pts = np.asarray(mesh.points, dtype=np.float64)
    h.update(np.array(pts.shape, dtype=np.int64).tobytes())
    h.update(np.char.mod('%.12g', pts).tobytes())
    for f in mesh.faces:
        a = np.asarray(f, dtype=np.int64)
        h.update(np.int64(a.size).tobytes())
        h.update(a.tobytes())
    h.update(np.asarray(mesh.owner, dtype=np.int64).tobytes())
    h.update(b'|')
    h.update(np.asarray(mesh.neighbour, dtype=np.int64).tobytes())
    for p in mesh.patches:
        h.update(f'{p.name}\0{p.type}\0{p.startFace}\0{p.nFaces}\n'.encode())
    return h.hexdigest()


# --------------------------------------------------------------------------
# Provenance and eligibility
# --------------------------------------------------------------------------

class Generator(enum.Enum):
    SNAPPY = 'snappyHexMesh'
    GMSH = 'gmsh'
    UNKNOWN = 'unknown'


class ProvenanceStatus(enum.Enum):
    MATCHED = 'matched'            # record fingerprint == mesh on disk
    STALE = 'stale'                # record exists, fingerprint differs
    MISSING = 'missing'            # no record


class Remeshability(enum.Enum):
    ELIGIBLE = 'eligible'
    ELIGIBLE_RECONSTRUCTED = 'eligible_reconstructed'
    INELIGIBLE = 'ineligible'


@dataclass
class MeshProvenance:
    generator: Generator
    status: ProvenanceStatus
    fingerprint: str                         # of the mesh on disk
    record: dict = field(default_factory=dict)       # the matched record, verbatim
    evidence: list = field(default_factory=list)     # human-readable supporting clues


@dataclass
class RuleResult:
    rule: str                      # stable id, e.g. 'zone.protected.encloses_body'
    passed: bool
    detail: str = ''               # one sentence, shown to the user
    cells: Optional[np.ndarray] = None   # offending cell ids, if any


@dataclass
class EligibilityReport:
    remeshability: Remeshability
    generator: Generator
    rules: list = field(default_factory=list)        # list[RuleResult]
    missing: list = field(default_factory=list)      # items the user must supply

    @property
    def ok(self) -> bool:
        return self.remeshability is not Remeshability.INELIGIBLE


# --------------------------------------------------------------------------
# Zones
# --------------------------------------------------------------------------

@dataclass
class BodySpec:
    name: str
    patches: list                  # boundary patch names forming the body


@dataclass
class ZoneParameters:
    extra_protected_rings: int = 2           # k
    min_buffer_cells: int = 6
    displacement_safety: float = 2.0
    predicted_displacement: float = 0.0       # metres over one remesh interval
    clearance_factor: float = 2.0            # c: clearance >= c * local cell size
    min_body_gap_factor: float = 4.0         # protected zones of two bodies keep this * cell size apart
    max_interface_normal_turn_deg: float = 60.0
    layer_aspect_min: float = 3.0            # cell counts as a layer cell above this aspect ratio
    layer_growth_tol: float = 0.35           # relative tolerance on layer growth ratio


@dataclass
class WallContactParameters:
    """Layered static walls, adaptive narrowing and named contact stops (kept apart from ZoneParameters, which the
    settings file and the GUI enumerate; a later GUI step can move these into the settings)."""
    # prism-layer stacks of static (non-body) walls: never part of a buffer or a rebuilt window; the walls clearance
    # and the buffer thickness are measured to the top of the stack (False: layers are treated as plain cells)
    keep_wall_layers: bool = True
    # a zone set that fails only its clearance/gap rules is rebuilt with fewer protected rings (down to
    # min_protected_rings), then fewer buffer cells (down to min_buffer_cells_floor) before it is refused
    adaptive_narrowing: bool = True
    min_protected_rings: int = 0
    min_buffer_cells_floor: int = 3
    # a body closer than this many local cell sizes to a wall (or its layer top), another body or an open boundary
    # stops the event with a named contact/boundary stop before any zones are tried (<= 0: off)
    contact_gap_cells: float = 1.0


@dataclass
class ZoneSet:
    protected: dict                # body name -> int64 cell ids
    buffer: np.ndarray             # int64 cell ids (all bodies; merged where buffers overlap)
    protected_points: dict         # body name -> int64 point ids (pointZone for rigidBodyMotion)
    interface_inner: tuple         # (face ids, flip bool array): protected | buffer faces
    interface_outer: tuple         # (face ids, flip bool array): buffer | retained faces
    min_buffer_thickness: float    # metres, measured by point distance from protected points
    report: EligibilityReport
    manifest: dict = field(default_factory=dict)  # parameters, rules passed, mesh fingerprint

    PROTECTED_CELLZONE = 'protected_{body}'
    BUFFER_CELLZONE = 'buffer'
    PROTECTED_POINTZONE = 'protected_{body}_points'
    INNER_FACEZONE = 'interface_inner'
    OUTER_FACEZONE = 'interface_outer'


# --------------------------------------------------------------------------
# Region rebuild (backends)
# --------------------------------------------------------------------------

@dataclass
class RegionRebuildRequest:
    """Mesh the volume bounded by `boundary` (a closed surface mesh)."""
    generator: Generator
    boundary: PolyMeshTopology     # surface-only topology: points + faces, patches name the
                                   # interface pieces; owner/neighbour unused (empty)
    target_cell_size: np.ndarray   # (nBoundaryFaces,) metres, size to match at each face
    settings: dict                 # recorded meshing settings from provenance
    workdir: str                   # empty directory the backend may use
    interface_reference: Optional[PolyMeshTopology] = None
    # the retained side of the interface patches (same names, faces facing out of the region) when the boundary's
    # interface faces are only an earlier rebuild's approximation of it; snapping targets this one
    interior_centres: Optional[np.ndarray] = None
    interior_sizes: Optional[np.ndarray] = None
    # the old window's cell centres (n, 3) and sizes (n,; cbrt(volume), in 2D the in-plane sqrt(volume / thickness)):
    # cells finer than the background become interior refinement regions of the rebuild (remesh/sizing.py, S1);
    # None = sized from the interfaces only
    interface_extra_levels: Optional[dict] = None
    # extra refinement levels per interface patch name ({'inner': 1}) on top of the recorded settings (L5)


@dataclass
class RegionRebuildResult:
    ok: bool
    mesh: Optional[PolyMeshTopology]
    message: str = ''
    seconds: float = 0.0


class RegionBackend(Protocol):
    generator: Generator

    def rebuild(self, request: RegionRebuildRequest, strategy: int = 0) -> RegionRebuildResult:
        """strategy 0 = recorded settings; higher = alternate settings for recovery."""
        ...


# --------------------------------------------------------------------------
# Interfaces and assembly
# --------------------------------------------------------------------------

@dataclass
class CoverageResult:
    interface: str
    coverage_a: float              # fraction of side A area covered by side B
    coverage_b: float
    max_gap: float                 # metres
    max_overlap: float             # metres
    ok: bool
    detail: str = ''


# --------------------------------------------------------------------------
# Field transfer
# --------------------------------------------------------------------------

@dataclass
class CellMap:
    """old -> new for retained cells; replaced cells listed separately."""
    retained_old: np.ndarray       # int64
    retained_new: np.ndarray       # int64, same length, retained_new[i] is retained_old[i]
    replaced_new: np.ndarray       # int64 new cells filled by interpolation
    replaced_old: np.ndarray       # int64 old cells that no longer exist


@dataclass
class ConservationDelta:
    quantity: str                  # 'mass', 'momentum', 'energy', 'scalar:<name>'
    before: float
    after: float
    reference: float               # normalising scale (nonzero)

    @property
    def relative(self) -> float:
        return abs(self.after - self.before) / self.reference


# --------------------------------------------------------------------------
# Recovery
# --------------------------------------------------------------------------

class FailureClass(enum.Enum):
    QUALITY = 'quality'
    COVERAGE = 'coverage'
    BOUNDS_OR_CONSERVATION = 'bounds_or_conservation'
    CLEARANCE = 'clearance'
    BACKEND = 'backend'
    MISSING_INPUT = 'missing_input'


@dataclass
class RecoveryLimits:
    max_candidates_per_event: int = 4
    max_window_growth: float = 3.0
    max_dt_halvings: int = 3
    max_extra_rings: int = 2         # rings of cells added to the window after the backend refused its input geometry
    # largest continuity error ("sum local") the restart trial may print; 0 = gate off. Default from B01/B02
    # restart chunks: worst healthy 1.6e-8 (start-up chunks 5.5e-8), see _logs/REPORT_gates.md
    max_continuity_error: float = 1e-5


@dataclass
class AttemptRecord:
    attempt: int
    window_cells: int
    strategy: int
    dt_halvings: int
    accepted: bool
    failure: Optional[FailureClass] = None
    detail: str = ''
    seconds: float = 0.0
