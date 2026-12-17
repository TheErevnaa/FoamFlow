"""Zones for moving-body local remeshing, at case generation and for the preview.

Qt-free and CoreDB-free except ``bodiesForRegion``. The case generator calls
``plan_zones`` while it gathers files (read only), uses ``ZonePlan.cap`` for
``dynamicMeshDict`` (outerDistance) and ``remeshDict`` (outerDistanceCap), and
calls ``write_plan`` when it writes the files. The zone preview button on the
Dynamic Mesh page calls ``preview_zones`` (plan plus write).

Cap on outerDistance
--------------------
Phase 0 (planning/remesh_p0/FINDINGS.md, FINDINGS A) showed that no point
farther than outerDistance from the protected points moves, so retained cells
keep weight 0 only if ``outerDistance <= min Euclidean distance from the
protected points to the outer interface`` (``ZoneSet.min_buffer_thickness``)
minus about one cell. The "about one cell" margin is ``local_cell_size``: the
largest mean edge length of any outer-interface face, i.e. the coarsest local
cell next to the interface (the conservative choice). The cap never falls
below half the buffer thickness.

Existing zones of the polyMesh (user zones) are read, merged with the remesh
zones and written back; a user zone is never dropped. A zone of the same name
as a remesh zone (``protected_<body>``, ``buffer``, ``interface_inner``,
``interface_outer``, ``protected_<body>_points``) is replaced by the new one.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from foamflow.services.dynamic_mesh.remesh import polymesh_io
from foamflow.services.dynamic_mesh.remesh.contracts import (
    BodySpec, PolyMeshTopology, ZoneParameters, ZoneSet,
)
from foamflow.services.dynamic_mesh.remesh.layer_source import resolve_layers
from foamflow.services.dynamic_mesh.remesh.zones import (
    apply_zones, build_zones, fixed_boundary_distance, outer_distance_from, outer_face_cell_size,
)


class RemeshZoneError(Exception):
    """Zones cannot be built; ``str(error)`` is the message for the user."""

    def __init__(self, message, rules=()):
        super().__init__(message)
        self.rules = list(rules)


@dataclass
class ZonePlan:
    mesh: PolyMeshTopology          # the mesh as read (with the user's zones)
    merged: PolyMeshTopology        # mesh plus remesh zones
    zones: ZoneSet
    cap: float                      # outerDistance cap, metres
    margin: float                   # local cell size subtracted from the thickness
    case_dir: str = ''
    region: str = ''
    layer_source: str = ''          # 'recorded' | 'detected'
    layer_warning: str = ''
    thin_warnings: list = field(default_factory=list)     # WP2.11: bodies thinner than the mesh resolves

    @property
    def ok(self) -> bool:
        return self.zones.report.ok


@dataclass
class ZonePreview:
    plan: ZonePlan
    written: list = field(default_factory=list)   # file paths
    counts: dict = field(default_factory=dict)    # {'cellZones': {name: n}, 'faceZones': ..., 'pointZones': ...}


def region_dir_name(rname) -> str:
    """polyMesh sub-folder of a region ('' for the single/default region)."""
    return '' if rname in ('', None, 'region0') else rname


def local_cell_size(mesh: PolyMeshTopology, zones: ZoneSet) -> float:
    """Largest mean edge length of an outer-interface face (metres)."""
    return outer_face_cell_size(mesh, zones.interface_outer[0])


def outer_distance_cap(mesh: PolyMeshTopology, zones: ZoneSet, bodies=()) -> tuple:
    """(cap, margin) for rigidBodyMotion's outerDistance (same formula as zone.clearance.boundary).

    With ``bodies`` the cap also stays within the distance from the protected points to the nearest fixed boundary
    patch (``zones.fixed_boundary_distance``): the points of that patch do not move, so a wider morph band inverts the
    cells between the body and the patch."""
    margin = local_cell_size(mesh, zones)
    cap = outer_distance_from(zones.min_buffer_thickness, margin)
    if bodies:
        pts = np.concatenate([np.asarray(v, dtype=np.int64) for v in zones.protected_points.values()] or [np.zeros(0, np.int64)])
        cap = min(cap, fixed_boundary_distance(mesh, pts, [n for b in bodies for n in b.patches]))
    return float(f'{float(cap):.12g}'), margin  # T8-M2P: 0.005000000000000001 -> 0.005 (float noise)


ZONE_OUTER_FILE = 'outer_distance_zone.json'


def _body_points(mesh: PolyMeshTopology, body) -> np.ndarray:
    """Protected point zone of ``body`` in ``mesh`` (its patch points when the mesh carries no zone)."""
    from foamflow.services.dynamic_mesh.remesh.contracts import ZoneSet
    z = mesh.pointZones.get(ZoneSet.PROTECTED_POINTZONE.format(body=body.name))
    if z is not None and len(z):
        return np.asarray(z, dtype=np.int64)
    ids = [np.asarray(mesh.faces[i], dtype=np.int64) for p in mesh.patches if p.name in body.patches
           for i in range(p.startFace, p.startFace + p.nFaces)]
    return np.unique(np.concatenate(ids)) if ids else np.zeros(0, np.int64)


def recap_outer_distance(case_dir: str, candidate_dir: str, mesh: PolyMeshTopology, bodies, root: str = '') -> dict:
    """Rewrite ``outerDistance`` of every body in the candidate's dynamicMeshDict as
    min(zone value, distance from the body's protected points to the nearest fixed patch of ``mesh``).

    ``mesh`` is the candidate mesh at the moved configuration. The zone value is the outerDistance the case was
    generated with (kept in ``<root>/outer_distance_zone.json``; first seen in the live dict when the file is absent),
    so a body that moves away from a patch gets its zone value back. Never below 1.5 x innerDistance. Returns
    {body: (old, new)} for the bodies whose value changed."""
    import json
    import re
    dm = os.path.join(candidate_dir, 'constant', 'dynamicMeshDict')
    if not os.path.isfile(dm):
        return {}
    with open(dm, encoding='utf-8') as fh:
        text = fh.read()
    store = os.path.join(root, ZONE_OUTER_FILE) if root else ''
    zone = {}
    if store and os.path.isfile(store):
        try:
            zone = json.load(open(store, encoding='utf-8'))
        except (OSError, ValueError):
            zone = {}
    out, dirty = {}, False
    for b in bodies:
        m = re.search(r'(?s)(\b' + re.escape(b.name) + r'\b\s*\{.*?\bouterDistance\s+)([-+0-9.eE]+)(\s*;)', text)
        if m is None:
            continue
        cur = float(m.group(2))
        if b.name not in zone:
            zone[b.name] = cur
            dirty = True
        im = re.search(r'\binnerDistance\s+([-+0-9.eE]+)\s*;', text[m.start():m.end()])
        inner = float(im.group(1)) if im else 0.0
        new = max(min(float(zone[b.name]), fixed_boundary_distance(mesh, _body_points(mesh, b), [n for bb in bodies for n in bb.patches])),
                  1.5 * inner)
        if abs(new - cur) > 1e-9 * max(cur, 1.0):
            text = text[:m.start(2)] + f'{new:.10g}' + text[m.end(2):]
            out[b.name] = (cur, new)
    if out:
        with open(dm, 'w', encoding='utf-8', newline=chr(10)) as fh:
            fh.write(text)
    if dirty and store:
        os.makedirs(root, exist_ok=True)
        from foamflow.core_utils.atomic_io import atomic_write_text  # FA-A61-2: no half file
        atomic_write_text(store, json.dumps(zone))
    return out


# The fluid-body outer iteration of a free rigid body diverges when the rigidBodyMotion morph band
# (innerDistance -> outerDistance) is thinner than about this speed times the time step (B03, a sphere of
# density ratio 1.15; planning/remesh_p0/PHASE7_VALIDATION.md open item 14).
MORPH_BAND_SPEED = 1.1      # m/s


def morph_band_warning(body: str, inner: float, outer: float, dt: Optional[float],
                       cap: Optional[float] = None) -> str:
    """'' or why ``body``'s morph band is thin for the step ``dt`` (``outer`` is written as min(outer, cap))."""
    if not dt or dt <= 0.0 or outer <= 0.0:
        return ''
    if cap is not None:
        outer = min(outer, cap)
    band, need = outer - inner, MORPH_BAND_SPEED * dt
    if band >= need:
        return ''
    return (f'Body {body}: the morph band (innerDistance {inner:.3g} m to outerDistance {outer:.3g} m) is '
            f'{band:.3g} m, thinner than {need:.3g} m for the time step {dt:.3g} s, so the fluid-body coupling '
            f'of a light body can diverge. Thicken the buffer, lower innerDistance, or use a time step of at '
            f'most {max(band, 0.0) / MORPH_BAND_SPEED:.3g} s. The remesh runner halves the step when it sees '
            f'the coupling diverge.')


def band_warnings(motion, dt: Optional[float], cap: Optional[float] = None) -> list:
    """morph_band_warning of every rigid body of a motion payload (root or region)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor

    if resolveMotionSolverFlavor(motion) != MotionType.RIGID_BODY_DYNAMICS:  # FF-0899
        return []
    out = []
    for body in motion.rigidBodyDynamics.bodies:
        w = morph_band_warning(body.name, float(body.deformationOffset), float(body.deformationDistance), dt, cap)
        if w:
            out.append(w)
    return out


def case_time_step() -> Optional[float]:
    """The case's (initial) time step from CoreDB; None for a steady case."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.run_calculation_db import RunCalculationDB

    if not GeneralDB.isTimeTransient():
        return None
    return float(CoreDBReader().getValue(RunCalculationDB.RUN_CALCULATION_XPATH + '/runConditions/timeStepSize'))


def refusal_message(zones: ZoneSet) -> str:
    failed = [r for r in zones.report.rules if not r.passed]
    lines = ['Moving-body remeshing: the mesh around the moving body cannot be divided into '
             'remeshable zones. Failing rules:']
    for r in failed:
        lines.append(f'  - {r.rule}: {r.detail}' if r.detail else f'  - {r.rule}')
    lines.append('Adjust the zone parameters on the Dynamic Mesh page, refine the mesh around the '
                 'body, or switch the formulation off.')
    return '\n'.join(lines)


def _read(case_dir, region) -> PolyMeshTopology:
    d = polymesh_io.mesh_dir(case_dir, region)
    if not os.path.isfile(os.path.join(d, 'points')) and not os.path.isfile(os.path.join(d, 'points.gz')):
        raise RemeshZoneError(f'Moving-body remeshing needs a mesh: {d} has no polyMesh. '
                              'Import or generate the mesh first.')
    try:
        return polymesh_io.read_polymesh(case_dir, region)
    except polymesh_io.BinaryMeshError:
        # FF-1114x: v13 foamFormatConvert has no -ascii option; it writes in the controlDict writeFormat
        raise RemeshZoneError('Moving-body remeshing cannot read a binary mesh. Set writeFormat ascii in '
                              'system/controlDict, run foamFormatConvert on the case and reload the mesh.') from None
    except polymesh_io.PolyMeshFormatError as ex:
        raise RemeshZoneError(f'Moving-body remeshing could not read the polyMesh: {ex}') from None


def plan_zones(case_dir, bodies, params: ZoneParameters, region: str = '',
               mesh: Optional[PolyMeshTopology] = None, require_eligible: bool = True, robust=None) -> ZonePlan:
    """Read the mesh and build the zones. Writes nothing.

    Raises RemeshZoneError for a missing/binary mesh, no bodies, or (when
    ``require_eligible``) zones that fail their rules.
    """
    region = region_dir_name(region)
    bodies = list(bodies)
    if not bodies or not all(b.patches for b in bodies):
        raise RemeshZoneError('Moving-body remeshing needs at least one rigid body with boundary '
                              'patches. Define the body on the Dynamic Mesh page.')
    if mesh is None:
        mesh = _read(case_dir, region)
    names = {p.name for p in mesh.patches}
    unknown = sorted({p for b in bodies for p in b.patches} - names)
    if unknown:
        raise RemeshZoneError('Moving-body remeshing: body patches not found in the mesh: '
                              + ', '.join(unknown))
    layers = resolve_layers(case_dir, region, mesh)
    zones = build_zones(mesh, bodies, params, layer_membership=layers.membership, robust=robust)  # FA-A77-3
    if require_eligible and not zones.report.ok:
        raise RemeshZoneError(refusal_message(zones), zones.report.rules)
    cap, margin = outer_distance_cap(mesh, zones, bodies)
    from foamflow.services.dynamic_mesh.remesh import thin_geometry
    return ZonePlan(mesh=mesh, merged=apply_zones(mesh, zones), zones=zones, cap=cap, margin=margin,
                    case_dir=str(case_dir), region=region,
                    layer_source=layers.source, layer_warning=layers.warning,
                    thin_warnings=thin_geometry.preview_warnings(mesh, bodies))


def write_plan(plan: ZonePlan) -> list:
    """Write the merged zone files into constant/[<region>/]polyMesh; returns their paths."""
    d = polymesh_io.mesh_dir(plan.case_dir, plan.region)
    m = plan.merged
    polymesh_io.write_zones(d, cellZones=m.cellZones, faceZones=m.faceZones,
                            pointZones=m.pointZones, region=plan.region)
    return [os.path.join(d, n) for n in ('cellZones', 'faceZones', 'pointZones')]


def zone_counts(mesh: PolyMeshTopology) -> dict:
    return {
        'cellZones': {k: int(len(v)) for k, v in mesh.cellZones.items()},
        'faceZones': {k: int(len(v[0])) for k, v in mesh.faceZones.items()},
        'pointZones': {k: int(len(v)) for k, v in mesh.pointZones.items()},
    }


def preview_zones(case_dir, bodies, params: ZoneParameters, region: str = '', robust=None) -> ZonePreview:
    """Build the zones and write them into the polyMesh (same merge rule as case
    generation). Ineligible zones are still written so they can be inspected;
    the plan's report says whether the case could be generated."""
    plan = plan_zones(case_dir, bodies, params, region, require_eligible=False, robust=robust)
    written = write_plan(plan)
    return ZonePreview(plan=plan, written=written, counts=zone_counts(plan.merged))


def bodiesForRegion(dynamicMesh, rname: str = '') -> list:
    """BodySpec list for the rigid bodies of ``rname`` (boundary names from CoreDB)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.coredb.boundary_db import BoundaryDB

    mesh = dynamicMesh.motionForRegion(rname) if rname else dynamicMesh
    if resolveMotionSolverFlavor(mesh) != MotionType.RIGID_BODY_DYNAMICS:  # FF-0899
        return []
    specs = []
    for body in mesh.rigidBodyDynamics.bodies:
        patches = [BoundaryDB.getBoundaryName(bcid) for bcid in body.boundaries]
        specs.append(BodySpec(name=body.name, patches=[p for p in patches if p]))
    return specs


# --------------------------------------------------------------------------
# Hooks used by CaseGenerator (kept here so case_generator.py changes in place)
# --------------------------------------------------------------------------

_PLANS_ATTR = '_remeshPlans'


def region_remesh(dynamicMesh, rname):
    """The RemeshSettings of ``rname`` (the root's when the case has no per-region motions)."""
    fn = getattr(dynamicMesh, 'remeshForRegion', None)
    return fn(rname) if fn is not None else getattr(dynamicMesh, 'remesh', None)


def prepare_generation(generator) -> str:
    """Build the zones for every region with rigid bodies when the formulation
    is local-window remeshing (read only). Returns '' or the user message that
    makes case generation refuse. The plans are kept on ``generator``."""
    from foamflow.base.dynamic_mesh.remesh_settings import RemeshFormulation
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService

    plans = {}
    setattr(generator, _PLANS_ATTR, plans)
    root = DynamicMeshService().getDynamicMesh()
    wanted = False
    for rname in generator._db.getRegions():
        remesh = region_remesh(root, rname)
        if remesh is None or remesh.formulation != RemeshFormulation.LOCAL_WINDOW:
            continue
        wanted = True
        bodies = bodiesForRegion(root, rname)
        if not bodies:
            continue
        try:
            plans[rname] = plan_zones(FileSystem.caseRoot(), bodies, remesh.zones, rname, robust=wall_contact_of(remesh))
        except RemeshZoneError as ex:
            return str(ex)
    if wanted and not plans:
        return ('Moving-body remeshing needs a rigid body with boundary patches. '
                'Define the body on the Dynamic Mesh page or switch the formulation off.')
    return ''


def cap_for(generator, rname) -> Optional[float]:
    """outerDistance cap for ``rname`` (None when no zones were built for it)."""
    plan = getattr(generator, _PLANS_ATTR, {}).get(rname)
    return plan.cap if plan is not None else None


class ZoneFiles:
    """File-like object for CaseGenerator._files: writes a region's zone files."""

    def __init__(self, plan: ZonePlan):
        self._plan = plan

    def build(self):
        return self

    def write(self):
        write_plan(self._plan)


def prune_stale_remesh_dicts(files, regions) -> list:
    """FA-A78-6: remove a remeshDict this generation did not write.

    remeshDict is written only while a region's formulation is on
    (companion_files). Generation targets an existing case, so a remeshDict
    from an earlier remesh-enabled generation stayed, and run_controller.
    enabled_in_case (which reads the disk) still dispatched the remesh driver
    after the user set Formulation Off. remeshDict is a FoamFlow file (no
    OpenFOAM 13 reader), never a user asset. Returns the removed paths."""
    from foamflow.openfoam.file_system import FileSystem
    written = set()
    for f in files:
        p = getattr(f, 'fullPath', None)
        if callable(p):
            try:
                p = p()
            except Exception:
                p = None
        if p:
            written.add(os.path.normcase(str(p)))
    targets = [FileSystem.systemPath() / 'remeshDict']
    targets += [FileSystem.systemPath(r) / 'remeshDict' for r in regions if r and r != 'region0']
    removed = []
    for target in targets:
        if target.is_file() and os.path.normcase(str(target)) not in written:
            target.unlink()       # an OSError rolls the generation back (P1-01)
            removed.append(target)
    return removed


def companion_files(generator, rname, remesh_dict_class) -> list:
    """system/remeshDict (with the cap) and, when zones were built, the zone files."""
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
    remesh = region_remesh(DynamicMeshService().getDynamicMesh(), rname)
    if remesh is None or not remesh.enabled:
        return []              # formulation off in this region: no remesh files
    files = [remesh_dict_class(rname, cap_for(generator, rname))]
    plan = getattr(generator, _PLANS_ATTR, {}).get(rname)
    if plan is not None:
        files.append(ZoneFiles(plan))
    return files


def wall_contact_of(settings):
    """FA-A77-3: the WallContactParameters of a RemeshSettings (Keep wall layers, Adaptive narrowing, Minimum
    protected rings, Minimum buffer cells floor, contact gap), so case generation, the zone preview and the
    eligibility check build the zones the remesh events build (steps.py passes cfg.wall_contact)."""
    from foamflow.services.dynamic_mesh.remesh.contracts import WallContactParameters
    d = WallContactParameters()
    return WallContactParameters(
        keep_wall_layers=bool(getattr(settings, 'keep_wall_layers', d.keep_wall_layers)),
        adaptive_narrowing=bool(getattr(settings, 'adaptive_narrowing', d.adaptive_narrowing)),
        min_protected_rings=int(getattr(settings, 'min_protected_rings', d.min_protected_rings)),
        min_buffer_cells_floor=int(getattr(settings, 'min_buffer_cells_floor', d.min_buffer_cells_floor)),
        contact_gap_cells=float(getattr(settings, 'contact_gap_cells', d.contact_gap_cells)))


# T8-S7 A5-5 (2026-11-23), at the tail. Moving-body remeshing whose zones fail their rules (for
# instance zone.clearance.boundary: a body on a wall that meets an inlet or outlet) was refused only
# by case generation (prepare_generation), after remesh.settings.set and the body operations had
# accepted the setup. ``choice_refusal`` builds the zones generation builds (same bodies, zone
# parameters and wall-contact settings, plan_zones with require_eligible) and returns the same
# refusal (refusal_message), so the choice is refused where it is made: the remesh settings
# (remesh.settings.set, the Dynamic Mesh page Save through remesh rules.apply_values) and the rigid
# bodies (dynamic_mesh.rigid_body.body.add / .update). Generation keeps its check as the backstop:
# with no mesh on disk, no case, or bodies without patches this returns '' and generation says why.
_CHOICE_CACHE: dict = {}


def _mesh_stamp(case_dir, rname) -> Optional[tuple]:
    d = polymesh_io.mesh_dir(case_dir, region_dir_name(rname))
    for n in ('points', 'points.gz'):
        p = os.path.join(d, n)
        if os.path.isfile(p):
            st = os.stat(p)
            return (p, st.st_mtime_ns, st.st_size)
    return None


def choice_refusal(dynamicMesh, rname: str = '', settings=None) -> str:
    """The generation refusal of local-window remeshing for ``rname`` with ``settings`` (default:
    the region's stored settings), or '' when the zones pass or cannot be built yet."""
    from foamflow.base.dynamic_mesh.remesh_settings import RemeshFormulation
    remesh = settings if settings is not None else region_remesh(dynamicMesh, rname)
    if remesh is None or getattr(remesh, 'formulation', None) != RemeshFormulation.LOCAL_WINDOW:
        return ''
    try:
        from foamflow.openfoam.file_system import FileSystem
        case_dir = FileSystem.caseRoot()
        bodies = bodiesForRegion(dynamicMesh, rname)
    except Exception:
        return ''
    if not case_dir or not bodies or not all(b.patches for b in bodies):
        return ''
    stamp = _mesh_stamp(case_dir, rname)
    if stamp is None:
        return ''
    robust = wall_contact_of(remesh)
    key = (str(case_dir), rname or '', stamp, tuple((b.name, tuple(b.patches)) for b in bodies),
           repr(remesh.zones), repr(robust))
    if key in _CHOICE_CACHE:
        return _CHOICE_CACHE[key]
    try:
        plan_zones(case_dir, bodies, remesh.zones, rname, robust=robust)
        text = ''
    except RemeshZoneError as ex:
        text = str(ex) if ex.rules else ''    # a rule failed; otherwise (no mesh, unknown patch) generation says it
    except Exception:
        return ''
    _CHOICE_CACHE.clear()
    _CHOICE_CACHE[key] = text
    return text
