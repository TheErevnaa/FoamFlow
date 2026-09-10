#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Dynamic Mesh Preflight Service — Full V2-9 implementation.

Aggregates all dynamic mesh validation checks into a single service
callable before export or WSL execution.

Severity levels:
  INFO    : background context, no action required
  WARNING : potential problem, case may still run
  ERROR   : configuration is invalid, case will likely fail
  BLOCKED : feature not supported by OF13, export should be prevented

Registered checks (in order):
  1. _check_capability_catalog        — catalog lookups for mover/topoChanger
  2. _check_mesh_sequence             — delegate to MeshSequenceValidator
  3. _check_mesh_sequence_structure   — structural (no I/O) sequence checks
  4. _check_advanced_dict_collision   — writer overwrite-risk detection (C3)
  5. _check_refiner                   — RefinerTopoChanger field validation
  6. _check_distributor               — DynamicMeshDistributor validation
  7. _check_zones_generator           — ZonesGenerator duplicate/missing zones
  8. _check_ncc_workflow              — NccInterfaceWorkflow structural checks
  9. _check_composition               — TopoChangerComposition compatibility
 10. _check_moving_boundary_physics   — normal vectors and prescribed/rigid setup
 11. _check_rigid_body_dynamics_physics — bodies, inertia, orientation, axes
 12. _check_rigid_body_solver_stability — Newmark/relaxation/damping stability (warn)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import List

_log = logging.getLogger(__name__)


class PreflightSeverity(Enum):
    INFO    = "info"
    WARNING = "warning"
    ERROR   = "error"
    BLOCKED = "blocked"


@dataclass
class PreflightIssue:
    severity: PreflightSeverity
    code: str
    message: str
    source: str = ""


@dataclass
class PreflightResult:
    issues: List[PreflightIssue] = field(default_factory=list)

    def add(self, severity: PreflightSeverity, code: str, message: str, source: str = "") -> None:
        self.issues.append(PreflightIssue(severity, code, message, source))

    @property
    def ok(self) -> bool:
        return not any(
            i.severity in (PreflightSeverity.ERROR, PreflightSeverity.BLOCKED)
            for i in self.issues
        )

    @property
    def has_errors(self) -> bool:
        return not self.ok

    @property
    def has_warnings(self) -> bool:
        return any(i.severity == PreflightSeverity.WARNING for i in self.issues)

    @property
    def blocked(self) -> bool:
        return any(i.severity == PreflightSeverity.BLOCKED for i in self.issues)

    def errors(self) -> List[PreflightIssue]:
        return [i for i in self.issues
                if i.severity in (PreflightSeverity.ERROR, PreflightSeverity.BLOCKED)]

    def warnings(self) -> List[PreflightIssue]:
        return [i for i in self.issues if i.severity == PreflightSeverity.WARNING]

    def summary(self) -> str:
        lines = []
        for issue in self.issues:
            lines.append(f"[{issue.severity.value.upper()}] {issue.code}: {issue.message}")
        return "\n".join(lines) if lines else "OK"


class DynamicMeshPreflightService:
    """Aggregates all dynamic mesh preflight checks.

    Checks are registered in priority order and run sequentially.
    Each check is a callable(dynamic_mesh, result, **kwargs).
    """

    def __init__(self):
        self._checks = []
        self._register_default_checks()

    def register(self, check_fn) -> None:
        self._checks.append(check_fn)

    def _register_default_checks(self) -> None:
        self.register(_check_capability_catalog)
        self.register(_check_mesh_sequence)
        self.register(_check_mesh_sequence_structure)
        self.register(_check_advanced_dict_collision)
        self.register(_check_refiner)
        self.register(_check_distributor)
        self.register(_check_zones_generator)
        self.register(_check_ncc_workflow)
        self.register(_check_composition)
        self.register(_check_moving_boundary_physics)
        self.register(_check_rigid_body_dynamics_physics)
        self.register(_check_rigid_body_solver_stability)
        self.register(_check_six_dof_mover)

    def run(self, dynamic_mesh, backend: str = "openfoam_v13") -> PreflightResult:
        result = PreflightResult()
        for check in self._checks:
            try:
                check(dynamic_mesh, result, backend=backend)
            except Exception as exc:
                _log.error("Preflight check %s raised: %s", check.__name__, exc)
                result.add(
                    PreflightSeverity.WARNING,
                    "CHECK_ERROR",
                    f"Preflight check '{check.__name__}' failed unexpectedly: {exc}",
                )
        return result


# ── Check implementations ─────────────────────────────────────────────────────

def _check_capability_catalog(dynamic_mesh, result: PreflightResult, backend: str = "openfoam_v13", **_) -> None:
    """Check mover and topoChanger types against the capability catalog."""
    try:
        from foamflow.openfoam.dynamic_mesh_capabilities import DynamicMeshCapabilityCatalog
    except ImportError:
        return
    catalog = DynamicMeshCapabilityCatalog.load()

    mover_type = getattr(dynamic_mesh, 'moverType', None)
    if mover_type is not None and hasattr(mover_type, 'value') and mover_type.value != 'none':
        diag = catalog.diagnostic_for(mover_type.value, backend)
        if diag:
            sev = PreflightSeverity.BLOCKED if catalog.is_blocked(mover_type.value) else PreflightSeverity.WARNING
            result.add(sev, "UNSUPPORTED_MOVER", diag, source="moverType")

    topo = getattr(dynamic_mesh, 'topoChanger', None)
    if topo is not None:
        changer_type = getattr(topo, 'changerType', None)
        if changer_type is not None and hasattr(changer_type, 'value') and changer_type.value != 'none':
            diag = catalog.diagnostic_for(changer_type.value, backend)
            if diag:
                sev = PreflightSeverity.BLOCKED if catalog.is_blocked(changer_type.value) else PreflightSeverity.WARNING
                result.add(sev, "UNSUPPORTED_TOPO_CHANGER", diag, source="topoChanger")


def _check_mesh_sequence(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Delegate disk-level mesh sequence checks to MeshSequenceValidator."""
    try:
        from foamflow.services.dynamic_mesh.mesh_sequence_validator import MeshSequenceValidator
    except ImportError:
        return
    sequence = getattr(dynamic_mesh, 'meshSequence', None)
    if sequence is None or not getattr(sequence, 'enabled', False):
        return
    topo = getattr(dynamic_mesh, 'topoChanger', None)
    validation = MeshSequenceValidator().validate(sequence, topo=topo)
    for err in validation.errors:
        result.add(PreflightSeverity.ERROR, "MESH_SEQUENCE", err, source="meshSequence")
    for warn in validation.warnings:
        result.add(PreflightSeverity.WARNING, "MESH_SEQUENCE", warn, source="meshSequence")


def _check_mesh_sequence_structure(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Run structural (no-I/O) mesh sequence validation (V2-3)."""
    sequence = getattr(dynamic_mesh, 'meshSequence', None)
    if sequence is None or not getattr(sequence, 'enabled', False):
        return
    if not hasattr(sequence, 'validate_structure'):
        return
    topo = getattr(dynamic_mesh, 'topoChanger', None)
    for err in sequence.validate_structure(topo=topo):
        result.add(PreflightSeverity.ERROR, "MESH_SEQUENCE_STRUCTURE", err, source="meshSequence")


def _check_advanced_dict_collision(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Warn on first-class + advanced-raw dict collision risk (audit C3)."""
    adv = getattr(dynamic_mesh, 'advancedOptions', None)
    if adv is None:
        return
    topo = getattr(dynamic_mesh, 'topoChanger', None)
    topo_enabled = topo is not None and getattr(topo, 'enabled', False)
    if topo_enabled and getattr(adv, 'topoChangerEnabled', False):
        result.add(
            PreflightSeverity.WARNING, "TOPO_CHANGER_COLLISION",
            "Both the first-class topoChanger model and the advanced topoChanger dict "
            "are enabled. The advanced dict will overwrite the structured block during export.",
            source="advancedOptions.topoChangerEnabled",
        )

    from foamflow.base.dynamic_mesh.distributor import DynamicMeshDistributor
    dist = getattr(dynamic_mesh, 'distributor', None)
    dist_enabled = (dist is not None and isinstance(dist, DynamicMeshDistributor) and dist.enabled)
    if dist_enabled and getattr(adv, 'distributorEnabled', False):
        result.add(
            PreflightSeverity.WARNING, "DISTRIBUTOR_COLLISION",
            "Both the first-class distributor model and advanced distributorEnabled are set. "
            "The advanced dict will overwrite.",
            source="advancedOptions.distributorEnabled",
        )

    raw = getattr(adv, 'rawAdvancedDict', '')
    if raw and raw.strip():
        result.add(
            PreflightSeverity.WARNING, "RAW_DICT_PRESENT",
            "rawAdvancedDict is set. This will overwrite any matching structured keys at export. "
            "Verify intentional usage.",
            source="advancedOptions.rawAdvancedDict",
        )


def _check_refiner(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Validate RefinerTopoChanger fields (V2-1)."""
    topo = getattr(dynamic_mesh, 'topoChanger', None)
    if topo is None:
        return
    from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
    from foamflow.base.dynamic_mesh.refiner import RefinerTopoChanger
    if getattr(topo, 'changerType', None) != TopoChangerType.REFINER:
        return
    refiner = getattr(topo, 'refiner', None)
    if refiner is None or not isinstance(refiner, RefinerTopoChanger):
        result.add(
            PreflightSeverity.WARNING, "REFINER_NOT_STRUCTURED",
            "topoChanger type is 'refiner' but no structured RefinerTopoChanger model "
            "is present. Using raw coefficients passthrough.",
            source="topoChanger.refiner",
        )
        return
    for err in refiner.validate():
        result.add(PreflightSeverity.ERROR, "REFINER_VALIDATION", err, source="topoChanger.refiner")


def _check_distributor(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Validate DynamicMeshDistributor (V2-2)."""
    from foamflow.base.dynamic_mesh.distributor import DynamicMeshDistributor
    dist = getattr(dynamic_mesh, 'distributor', None)
    if dist is None or not isinstance(dist, DynamicMeshDistributor) or not dist.enabled:
        return
    for err in dist.validate(is_parallel=True):
        result.add(PreflightSeverity.WARNING, "DISTRIBUTOR_VALIDATION", err, source="distributor")


def _check_zones_generator(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Validate ZonesGenerator zone definitions (V2-4)."""
    # Collect required zones from refiner cellZone
    required = []
    topo = getattr(dynamic_mesh, 'topoChanger', None)
    if topo is not None:
        refiner = getattr(topo, 'refiner', None)
        if refiner is not None:
            zone = getattr(refiner, 'cellZone', '').strip()
            if zone:
                required.append(zone)

    zg = getattr(dynamic_mesh, 'zonesGenerator', None)
    if zg is None:
        if required:
            result.add(
                PreflightSeverity.ERROR, "ZONES_GENERATOR",
                f'Required zone "{required[0]}" is not defined.',
                source="zonesGenerator",
            )
        return
    if not hasattr(zg, 'validate'):
        return

    for err in zg.validate(required_zone_names=required or None):
        result.add(PreflightSeverity.ERROR, "ZONES_GENERATOR", err, source="zonesGenerator")


def _check_ncc_workflow(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Validate NccInterfaceWorkflow patch pairs (V2-5)."""
    ncc = getattr(dynamic_mesh, 'nccWorkflow', None)
    if ncc is None or not getattr(ncc, 'enabled', False):
        return
    try:
        from foamflow.services.dynamic_mesh.ncc_workflow_validator import NccWorkflowValidator
    except ImportError:
        return
    validation = NccWorkflowValidator().validate(ncc)
    for err in validation.errors:
        result.add(PreflightSeverity.ERROR, "NCC_WORKFLOW", err, source="nccWorkflow")
    for warn in validation.warnings:
        result.add(PreflightSeverity.WARNING, "NCC_WORKFLOW", warn, source="nccWorkflow")


def _check_composition(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Validate topoChanger + distributor composition (V2-7)."""
    try:
        from foamflow.base.dynamic_mesh.topo_changer_composition import TopoChangerComposition
        from foamflow.base.dynamic_mesh.distributor import DynamicMeshDistributor
    except ImportError:
        return

    topo = getattr(dynamic_mesh, 'topoChanger', None)
    dist = getattr(dynamic_mesh, 'distributor', None)
    if topo is None and dist is None:
        return

    from foamflow.base.dynamic_mesh.topo_changer import TopoChanger
    from foamflow.base.dynamic_mesh.distributor import DynamicMeshDistributor

    if not isinstance(topo, TopoChanger):
        topo = TopoChanger()
    if not isinstance(dist, DynamicMeshDistributor):
        dist = DynamicMeshDistributor()

    composition = TopoChangerComposition(topoChanger=topo, distributor=dist)
    for err in composition.compatibility_errors():
        result.add(PreflightSeverity.ERROR, "COMPOSITION_BLOCKED", err, source="topoChanger+distributor")
    for warn in composition.compatibility_warnings():
        result.add(PreflightSeverity.WARNING, "COMPOSITION_UNCONFIRMED", warn, source="topoChanger+distributor")


def _check_moving_boundary_physics(dynamic_mesh, result: PreflightResult, **_) -> None:
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType

    for mesh in _iter_dynamic_mesh_payloads(dynamic_mesh):
        if resolveMotionSolverFlavor(mesh) != MotionType.MOVING_BOUNDARY:
            continue
        for entry in getattr(mesh, 'movingBoundaries', []):
            source = f"movingBoundary[{getattr(entry, 'boundary', '')}]"
            if not getattr(entry, 'boundary', ''):
                result.add(PreflightSeverity.ERROR, "MOVING_BOUNDARY_NO_PATCH",
                           "Moving boundary entry has no patch reference.", source=source)

            if entry.pointMotionType == PointMotionType.PRESCRIBED_MOTION and not entry.motionFunctions:
                result.add(PreflightSeverity.ERROR, "MOVING_BOUNDARY_NO_MOTION",
                           "Prescribed moving boundary requires at least one motion function.", source=source)

            if entry.pointMotionType == PointMotionType.SLIP and getattr(entry, 'useFixedNormal', False):
                mag = entry.normal.magnitude()
                if mag == 0:
                    result.add(PreflightSeverity.ERROR, "MOVING_BOUNDARY_ZERO_NORMAL",
                               "Fixed-normal slip requires a non-zero normal vector.", source=source)
                elif abs(mag - 1.0) > 1e-6:
                    result.add(PreflightSeverity.WARNING, "MOVING_BOUNDARY_NON_UNIT_NORMAL",
                               "Fixed-normal slip normal is not unit length.", source=source)

            if entry.pointMotionType == PointMotionType.RIGID_BODY_MOTION:
                try:
                    mass = float(entry.rigidBodyMotion.mass)
                except (TypeError, ValueError):
                    mass = 0
                if mass <= 0:
                    result.add(PreflightSeverity.ERROR, "MOVING_BOUNDARY_RIGID_BODY_MASS",
                               "Rigid-body moving boundary requires positive mass.", source=source)


def _check_rigid_body_dynamics_physics(dynamic_mesh, result: PreflightResult, **_) -> None:
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import JointType
    from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.inertia_helper import validateBodyInertia
    from foamflow.view.setup.dynamic_mesh.rigid_body_dynamics.orientation_helper import validateOrientation

    for mesh in _iter_dynamic_mesh_payloads(dynamic_mesh):
        if resolveMotionSolverFlavor(mesh) != MotionType.RIGID_BODY_DYNAMICS:
            continue

        bodies = getattr(getattr(mesh, 'rigidBodyDynamics', None), 'bodies', [])
        names = set()
        used_boundaries = set()
        for body in bodies:
            source = f"rigidBodyDynamics.body[{getattr(body, 'name', '')}]"
            if not getattr(body, 'name', '').strip():
                result.add(PreflightSeverity.ERROR, "RBD_BODY_NAME", "Rigid body name must not be empty.", source=source)
            elif body.name in names:
                result.add(PreflightSeverity.ERROR, "RBD_BODY_DUPLICATE_NAME",
                           f'Rigid body name "{body.name}" is duplicated.', source=source)
            names.add(body.name)

            if not getattr(body, 'boundaries', []):
                result.add(PreflightSeverity.ERROR, "RBD_BODY_NO_BOUNDARIES",
                           f'Rigid body "{body.name}" has no selected boundaries.', source=source)
            for boundary in getattr(body, 'boundaries', []):
                if boundary in used_boundaries:
                    result.add(PreflightSeverity.ERROR, "RBD_BOUNDARY_REUSED",
                               f'Boundary "{boundary}" is assigned to more than one rigid body.', source=source)
                used_boundaries.add(boundary)

            try:
                mass = float(body.mass)
            except (TypeError, ValueError):
                mass = 0
            if mass <= 0:
                result.add(PreflightSeverity.ERROR, "RBD_BODY_MASS",
                           f'Rigid body "{body.name}" requires positive mass.', source=source)

            for err in validateBodyInertia(getattr(body, 'momentOfInertia', [])):
                result.add(PreflightSeverity.ERROR, "RBD_BODY_INERTIA", err, source=source)
            for err in validateOrientation(getattr(body, 'orientation', []), tolerance=1e-4):
                result.add(PreflightSeverity.ERROR, "RBD_BODY_ORIENTATION", err, source=source)

            for joint in getattr(body, 'joints', []):
                if joint.jointType == JointType.PRISMATIC and joint.direction.magnitude() == 0:
                    result.add(PreflightSeverity.ERROR, "RBD_JOINT_AXIS",
                               f'Prismatic joint on "{body.name}" requires a non-zero direction.', source=source)
                if joint.jointType == JointType.REVOLUTE and joint.axis.magnitude() == 0:
                    result.add(PreflightSeverity.ERROR, "RBD_JOINT_AXIS",
                               f'Revolute joint on "{body.name}" requires a non-zero axis.', source=source)

            for restraint in getattr(body, 'restraints', []):
                axis = getattr(restraint, 'axis', None)
                if axis is not None and hasattr(axis, 'magnitude') and axis.magnitude() == 0:
                    result.add(PreflightSeverity.ERROR, "RBD_RESTRAINT_AXIS",
                               f'Restraint on "{body.name}" requires a non-zero axis.', source=source)


def _check_rigid_body_solver_stability(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Warn (not block) when rigid-body solver coefficients sit outside the
    numerically-stable range. The hard [0,1] bounds are enforced in the dialog;
    this surfaces the looser stability heuristics that a guided user would miss.

    Newmark is unconditionally stable for gamma >= 1/2 and beta >= 1/4
    (velocity / position integration coefficients). Acceleration relaxation /
    damping factors outside (0, 1] tend to diverge or stall.
    """
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodyDynamicsSolverType

    def _f(value, default=0.0):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    for mesh in _iter_dynamic_mesh_payloads(dynamic_mesh):
        if resolveMotionSolverFlavor(mesh) != MotionType.RIGID_BODY_DYNAMICS:
            continue
        rbd = getattr(mesh, 'rigidBodyDynamics', None)
        if rbd is None:
            continue

        solver = getattr(rbd, 'solver', None)
        if solver is not None and solver.solverType == RigidBodyDynamicsSolverType.NEWMARK:
            gamma = _f(solver.velocityIntegrationCoefficient)
            beta = _f(solver.positionIntegrationCoefficient)
            if gamma < 0.5 or beta < 0.25:
                result.add(PreflightSeverity.WARNING, "RBD_SOLVER_UNSTABLE",
                           "Newmark solver is only unconditionally stable for "
                           "velocity coefficient >= 0.5 and position coefficient >= 0.25.",
                           source="rigidBodyDynamics.solver")

        relaxation = _f(getattr(rbd, 'accelerationRelaxationFactor', 1.0), 1.0)
        if relaxation <= 0.0 or relaxation > 1.0:
            result.add(PreflightSeverity.WARNING, "RBD_SOLVER_RELAXATION",
                       "Acceleration relaxation factor should be within (0, 1].",
                       source="rigidBodyDynamics.accelerationRelaxationFactor")

        damping = _f(getattr(rbd, 'accelerationDampingFactor', 1.0), 1.0)
        if damping <= 0.0 or damping > 1.0:
            result.add(PreflightSeverity.WARNING, "RBD_SOLVER_DAMPING",
                       "Acceleration damping factor should be within (0, 1].",
                       source="rigidBodyDynamics.accelerationDampingFactor")


def _iter_dynamic_mesh_payloads(dynamic_mesh):
    region_motions = getattr(dynamic_mesh, 'regionMotions', None)
    if region_motions:
        yield from region_motions
    else:
        yield dynamic_mesh


def _check_six_dof_mover(dynamic_mesh, result: PreflightResult, **_) -> None:
    """OpenFOAM v13 sixDoFRigidBodyMotion mover consistency.

    The mover reads `patches`, `innerDistance` and `outerDistance` as REQUIRED
    entries and takes the body (mass / momentOfInertia) from the moving boundary
    that carries rigid-body motion. Selecting the solver without also setting a
    boundary's point motion to Rigid Body Motion produces a dictionary the solver
    rejects, so catch it here rather than at run time.
    """
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType

    for mesh in _iter_dynamic_mesh_payloads(dynamic_mesh):
        adv = getattr(mesh, 'advancedOptions', None)
        if adv is None or getattr(adv, 'movingBoundaryMotionSolver', '') != 'sixDoFRigidBodyMotion':
            continue
        if resolveMotionSolverFlavor(mesh) != MotionType.MOVING_BOUNDARY:
            continue

        source = 'sixDoFRigidBodyMotion'
        entries = list(getattr(mesh, 'movingBoundaries', []) or [])
        if not any(e.pointMotionType == PointMotionType.RIGID_BODY_MOTION for e in entries):
            result.add(PreflightSeverity.ERROR, "SIXDOF_NO_RIGID_BODY",
                       "Six-DoF rigid body motion is selected but no moving boundary has "
                       "point motion 'Rigid Body Motion' — the mover would carry no body "
                       "(mass / momentOfInertia are required).", source=source)

        def _positive(value):
            try:
                return float(value) > 0
            except (TypeError, ValueError):
                return False

        inner, outer = adv.sixDoFInnerDistance, adv.sixDoFOuterDistance
        if not _positive(inner) or not _positive(outer):
            result.add(PreflightSeverity.ERROR, "SIXDOF_MORPH_DISTANCES",
                       "Six-DoF rigid body motion requires positive inner and outer "
                       "distances (the mesh-morphing band around the moving patches).",
                       source=source)
        elif float(outer) <= float(inner):
            result.add(PreflightSeverity.ERROR, "SIXDOF_DISTANCE_ORDER",
                       "Six-DoF outer distance must be greater than the inner distance.",
                       source=source)
