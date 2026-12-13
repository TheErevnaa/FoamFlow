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
        self.register(_check_remesh_morph_band)
        self.register(_check_remesh_rebase_joints)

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
        _motion_function_frequencies(mesh, result)      # DMPHYS phase 3: both the boundary and the zone motions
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
                _six_dof_mass(entry.rigidBodyMotion, result, source)
                _six_dof_moments(entry.rigidBodyMotion, result, source)
                # b10-8: only the v13 sixDoFRigidBodyMotion motionSolver moves a
                # rigid-body patch. Under any other solver the writer gives the
                # patch a `calculated` pointDisplacement of zero, so the body
                # would silently never move.
                adv = getattr(mesh, 'advancedOptions', None)
                if getattr(adv, 'movingBoundaryMotionSolver', '') != 'sixDoFRigidBodyMotion':
                    result.add(PreflightSeverity.ERROR, "MOVING_BOUNDARY_RIGID_BODY_SOLVER",
                               "Rigid-body moving boundary needs the motion solver "
                               "'sixDoFRigidBodyMotion'; with any other solver the patch never moves.",
                               source=source)


def _check_propeller_disk_force(mesh, body, result: PreflightResult, source: str) -> None:
    """GAP-V04-23: propellerDiskForce.C:83 refCasts the model to rigidBodyMeshMotion (the interpolating
    mover) and :88-114 stops with "Cannot find rigidBodyPropellerDisk fvModel for body" without one."""
    if getattr(getattr(mesh, 'rigidBodyDynamics', None), 'meshSolver', ''):
        result.add(PreflightSeverity.ERROR, "RBD_PROPELLER_MOVER",
                   f'The propeller disk force on "{body.name}" works only with the interpolated mesh motion '
                   '(rigidBodyMotion), not with a mesh solver.', source=source)
    try:
        import yaml
        from foamflow.coredb import coredb
        from foamflow.view.setup.models.additional_fvmodels_editor import LEAF
        from foamflow.view.setup.models.fvmodel_editor import FV_MODELS_XPATH
        items = yaml.safe_load(coredb.CoreDB().getValue(f'{FV_MODELS_XPATH}/{LEAF}') or '') or []
    except Exception:
        return  # no project to read: nothing to say
    if not any(isinstance(i, dict) and i.get('kind') == 'rigidBodyPropellerDisk' and str(i.get('body')) == body.name
               for i in (items if isinstance(items, list) else [])):
        result.add(PreflightSeverity.ERROR, "RBD_PROPELLER_NO_DISK",
                   f'The propeller disk force on "{body.name}" needs a rigidBodyPropellerDisk fvModel with '
                   f'body {body.name} (Additional v13 fvModels).', source=source)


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

            _body_mass(body, result, source)

            for err in validateBodyInertia(_effective_inertia(body)):
                result.add(PreflightSeverity.ERROR, "RBD_BODY_INERTIA", err, source=source)
            _body_inertia_warnings(body, result, source)
            for err in validateOrientation(getattr(body, 'orientation', []), tolerance=1e-4):
                result.add(PreflightSeverity.ERROR, "RBD_BODY_ORIENTATION", err, source=source)

            for joint in getattr(body, 'joints', []):
                if joint.jointType == JointType.PRISMATIC and joint.direction.magnitude() == 0:
                    result.add(PreflightSeverity.ERROR, "RBD_JOINT_AXIS",
                               f'Prismatic joint on "{body.name}" requires a non-zero direction.', source=source)
                if joint.jointType == JointType.REVOLUTE and joint.axis.magnitude() == 0:
                    result.add(PreflightSeverity.ERROR, "RBD_JOINT_AXIS",
                               f'Revolute joint on "{body.name}" requires a non-zero axis.', source=source)
                if joint.jointType == JointType.ROTATING:
                    from foamflow.services.dynamic_mesh.remesh import motion_input
                    try:
                        motion_input.vector_spec(joint.motion, joint.axis.toFloatList())
                    except (motion_input.MotionInputError, KeyError, TypeError, ValueError) as exc:
                        result.add(PreflightSeverity.ERROR, "RBD_JOINT_MOTION",
                                   f'Rotating joint on "{body.name}": {exc}', source=source)
                if joint.jointType in (JointType.FUNCTION, JointType.FUNCTION_DOT):
                    # function.C jcalc: model_.lambda()[index_] is the parent body; its joint's own
                    # index, so the joint must be the body's only one, under a body (not root)
                    from uuid import UUID as _UUID
                    if len(body.joints) != 1 or body.parent == _UUID(int=0):
                        result.add(PreflightSeverity.ERROR, "RBD_JOINT_FUNCTION",
                                   f'The {joint.jointType.value} joint on "{body.name}" must be its only joint, '
                                   'and the body must have a parent body whose joint it follows.', source=source)

            for restraint in getattr(body, 'restraints', []):
                if getattr(getattr(restraint, 'restraintType', None), 'value', None) == 'propellerDiskForce':
                    _check_propeller_disk_force(mesh, body, result, source)
                axis = getattr(restraint, 'axis', None)
                if axis is not None and hasattr(axis, 'magnitude') and axis.magnitude() == 0:
                    result.add(PreflightSeverity.ERROR, "RBD_RESTRAINT_AXIS",
                               f'Restraint on "{body.name}" requires a non-zero axis.', source=source)


def _transient_run():
    """True / False for the open case's time mode; None when it cannot be read (no project)."""
    try:
        from foamflow.coredb.general_db import GeneralDB
        return bool(GeneralDB.isTimeTransient())
    except Exception:
        return None


def _solver_setting_issues(result: PreflightResult, owner, code: str, source: str, codes=None,
                           transient_code: str = '') -> None:
    """DMPHYS A1 (owner rule 2026-11-19): the rigid-body solver rules of the dialogs
    (commands/dynamic_mesh/solver_limits.py, OpenFOAM 13 sources there) for a stored setting
    ``owner`` (a RigidBodyDynamics or a moving boundary's RigidBodyMotion: solver,
    accelerationRelaxationFactor, accelerationDampingFactor). A project keeps its values. The one
    ERROR is a Newmark beta below 0.25(gamma+0.5)^2, which OpenFOAM 13 silently replaces
    (Newmark.C:51-57); every other value v13 runs but whose physics breaks is a WARNING with the
    consequence. accelerationDamping below 1 on a transient run is a WARNING under
    ``transient_code`` (sixDoFRigidBodyMotion.H:110: it is for steady-state runs)."""
    from foamflow.commands.dynamic_mesh import solver_limits

    solver = getattr(owner, 'solver', None)
    args = (solver.solverType if solver is not None else None,
            getattr(solver, 'velocityIntegrationCoefficient', 0.5),
            getattr(solver, 'positionIntegrationCoefficient', 0.25),
            getattr(solver, 'offCenteringAccelerationCoefficient', 0.5),
            getattr(solver, 'offCenteringVelocityCoefficient', 0.5),
            getattr(owner, 'accelerationRelaxationFactor', 1.0),
            getattr(owner, 'accelerationDampingFactor', 1.0))
    try:
        refusals = solver_limits.solver_refusals(*args)
        warnings = solver_limits.solver_warnings(*args, transient=False)
    except (TypeError, ValueError) as exc:
        result.add(PreflightSeverity.ERROR, code, f'A rigid-body solver setting is not a number: {exc}', source=source)
        return
    for severity, issues in ((PreflightSeverity.ERROR, refusals), (PreflightSeverity.WARNING, warnings)):
        for field, sentence in issues:
            result.add(severity, codes.get(field, code) if codes else code, sentence, source=f'{source}.{field}')
    damping = getattr(owner, 'accelerationDampingFactor', 1.0)
    try:
        text = solver_limits.damping_on_transient(damping)
    except (TypeError, ValueError):
        text = ''
    if text and _transient_run():
        result.add(PreflightSeverity.WARNING, transient_code, text,
                   source=f'{source}.acceleration_damping_factor')


# the codes the rigid-body solver check always gave, per field (ERROR only for the beta floor,
# WARNING for the rest: DMPHYS A1)
_RBD_SOLVER_CODES = {'velocity_integration_coefficient': 'RBD_SOLVER_UNSTABLE',
                     'position_integration_coefficient': 'RBD_SOLVER_UNSTABLE',
                     'off_centering_acceleration_coefficient': 'RBD_SOLVER_UNSTABLE',
                     'off_centering_velocity_coefficient': 'RBD_SOLVER_UNSTABLE',
                     'acceleration_relaxation_factor': 'RBD_SOLVER_RELAXATION',
                     'acceleration_damping_factor': 'RBD_SOLVER_DAMPING'}


def _check_rigid_body_solver_stability(dynamic_mesh, result: PreflightResult, **_) -> None:
    """The rigid-body solver settings against the rules the dialogs apply (DMPHYS A1): rigid body
    dynamics (codes RBD_SOLVER_UNSTABLE / _RELAXATION / _DAMPING, as before) and each six-DoF
    moving boundary (code MOVING_BOUNDARY_RIGID_BODY_SOLVER_RANGE). ERROR only for a Newmark beta
    OpenFOAM 13 would replace; a gamma or off-centering below 0.5, a relaxation or damping outside
    (0, 1] are WARNINGs with the consequence (solver_limits.py)."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.moving_boundary import PointMotionType

    for mesh in _iter_dynamic_mesh_payloads(dynamic_mesh):
        flavor = resolveMotionSolverFlavor(mesh)
        if flavor == MotionType.RIGID_BODY_DYNAMICS:
            rbd = getattr(mesh, 'rigidBodyDynamics', None)
            if rbd is not None:
                _solver_setting_issues(result, rbd, "RBD_SOLVER", "rigidBodyDynamics", codes=_RBD_SOLVER_CODES,
                                       transient_code="RBD_SOLVER_TRANSIENT_DAMPING")
        elif flavor == MotionType.MOVING_BOUNDARY:
            for entry in getattr(mesh, 'movingBoundaries', []):
                if entry.pointMotionType == PointMotionType.RIGID_BODY_MOTION:
                    _solver_setting_issues(result, entry.rigidBodyMotion, "MOVING_BOUNDARY_RIGID_BODY_SOLVER_RANGE",
                                           f"movingBoundary[{getattr(entry, 'boundary', '')}].rigidBody",
                                           transient_code="MOVING_BOUNDARY_RIGID_BODY_TRANSIENT_DAMPING")


def _check_remesh_morph_band(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Warn when a remeshed rigid body's morph band is thin for the time step: the fluid-body outer iteration
    diverges (PHASE7_VALIDATION open item 14). The zone cap, which can only narrow the band, needs the mesh and
    is applied in the zone preview."""
    from foamflow.base.dynamic_mesh.remesh_settings import RemeshFormulation
    from foamflow.services.dynamic_mesh.remesh import case_zones

    payloads = [m for m in _iter_dynamic_mesh_payloads(dynamic_mesh)
                if getattr(getattr(m, 'remesh', None), 'formulation', None) == RemeshFormulation.LOCAL_WINDOW]
    if not payloads:
        return
    try:
        dt = case_zones.case_time_step()
    except Exception:
        return      # no case loaded
    for mesh in payloads:
        for msg in case_zones.band_warnings(mesh, dt):
            result.add(PreflightSeverity.WARNING, "REMESH_MORPH_BAND_THIN", msg,
                       source="rigidBodyDynamics.bodies.deformationDistance")


def _check_remesh_rebase_joints(dynamic_mesh, result: PreflightResult, **_) -> None:
    """Moving-body remeshing re-bases every joint chain at each event; a rotating joint cannot be re-based, so the
    run would stop at the first event. Say so before the run (the reason text is the one the run would give)."""
    from foamflow.base.dynamic_mesh.remesh_settings import RemeshFormulation
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import JointType
    from foamflow.services.dynamic_mesh.remesh import joint_rebase

    for mesh in _iter_dynamic_mesh_payloads(dynamic_mesh):
        if getattr(getattr(mesh, 'remesh', None), 'formulation', None) != RemeshFormulation.LOCAL_WINDOW:
            continue
        rbd = getattr(mesh, 'rigidBodyDynamics', None)
        for body in getattr(rbd, 'bodies', None) or []:
            for joint in getattr(body, 'joints', []):
                if joint.jointType == JointType.ROTATING:
                    result.add(PreflightSeverity.ERROR, "REMESH_REBASE_JOINT",
                               f'Body "{body.name}": ' + joint_rebase.refusal_reason('rotating'),
                               source="rigidBodyDynamics.bodies.joints")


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


def _effective_inertia(body) -> list:
    """DMPHYS item 3: the inertia OpenFOAM 13 runs with: a cuboid / sphere derives it from the
    mass and L / radius (cuboidI.H:28-45, sphereI.H:28-35; the stored tensor is not written), a
    masslessBody has none ([1 0 0 1 0 1], always valid), a rigidBody reads the stored tensor."""
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import BodyType
    from foamflow.commands.dynamic_mesh import solver_limits
    bt = getattr(body, 'bodyType', BodyType.RIGID_BODY)
    try:
        if bt == BodyType.CUBOID:
            return solver_limits.cuboid_inertia(body.mass, body.cuboidSize.toFloatList())
        if bt == BodyType.SPHERE:
            return solver_limits.sphere_inertia(body.mass, body.sphereRadius)
    except (TypeError, ValueError):
        pass
    if bt == BodyType.MASSLESS_BODY:
        return [1.0, 0.0, 0.0, 1.0, 0.0, 1.0]
    return getattr(body, 'momentOfInertia', [])


def _body_inertia_warnings(body, result: PreflightResult, source: str) -> None:
    """DMPHYS A2/A3: a body inertia OpenFOAM 13 runs but no real body has (indefinite, triangle
    inequality) and a cuboid side typed negative (cuboidI.H:35-37 squares it): WARNINGs. A cuboid
    with two zero sides has a singular derived inertia: the RBD_BODY_INERTIA ERROR covers it."""
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import BodyType
    from foamflow.commands.dynamic_mesh import solver_limits
    from foamflow.commands.dynamic_mesh.rbd_rules import bodyInertiaWarnings
    try:
        if getattr(body, 'bodyType', None) == BodyType.CUBOID:
            L = body.cuboidSize.toFloatList()
            if solver_limits.cuboid_refusal(L):
                return      # two zero sides: the singular-inertia ERROR (RBD_BODY_INERTIA) reports it
            for text in solver_limits.cuboid_warnings(L):
                result.add(PreflightSeverity.WARNING, "RBD_BODY_CUBOID_SIDE", text, source=source)
        for text in bodyInertiaWarnings(_effective_inertia(body)):
            result.add(PreflightSeverity.WARNING, "RBD_BODY_INERTIA_UNPHYSICAL", text, source=source)
    except (TypeError, ValueError, AttributeError):
        return


def _six_dof_moments(rbm, result: PreflightResult, source: str) -> None:
    """DMPHYS A2: a six-DoF moving boundary's momentOfInertia: 0 is a division by zero in
    OpenFOAM 13 (sixDoFRigidBodyMotionI.H:82-98), an ERROR; a negative moment or moments outside
    the triangle inequality run, a WARNING with the consequence."""
    from foamflow.commands.dynamic_mesh import solver_limits
    if required := solver_limits.six_dof_moment_required(list(getattr(rbm, 'momentOfInertia', []))):
        result.add(PreflightSeverity.ERROR, "MOVING_BOUNDARY_RIGID_BODY_INERTIA", required, source=source)
        return
    try:
        moments = [float(v) for v in getattr(rbm, 'momentOfInertia', [])]
    except (TypeError, ValueError):
        return
    if len(moments) != 3:
        return
    if refusal := solver_limits.six_dof_moment_refusal(moments):
        result.add(PreflightSeverity.ERROR, "MOVING_BOUNDARY_RIGID_BODY_INERTIA", refusal, source=source)
    for text in solver_limits.six_dof_moment_warnings(moments):
        result.add(PreflightSeverity.WARNING, "MOVING_BOUNDARY_RIGID_BODY_INERTIA_UNPHYSICAL", text, source=source)


def _six_dof_mass(rbm, result: PreflightResult, source: str) -> None:
    """DMPHYS phase 3: OpenFOAM 13 requires a six-DoF body's mass (sixDoFRigidBodyMotion.C:129,
    no default) and divides by it (:289): missing or 0 is an ERROR with that reason; a negative
    mass runs, a WARNING with the consequence."""
    from foamflow.commands.dynamic_mesh import solver_limits
    mass = getattr(rbm, 'mass', None)
    reason, text = solver_limits.six_dof_mass_refusal(mass)
    if reason:
        result.add(PreflightSeverity.ERROR, "MOVING_BOUNDARY_RIGID_BODY_MASS", text, source=source)
        return
    for text in solver_limits.six_dof_mass_warnings(mass):
        result.add(PreflightSeverity.WARNING, "MOVING_BOUNDARY_RIGID_BODY_MASS_NEGATIVE", text, source=source)


def _body_mass(body, result: PreflightResult, source: str) -> None:
    """DMPHYS phase 3: a rigid body dynamics body with mass 0 has a singular spatial inertia
    (rigidBodyInertiaI.H:121-130), which OpenFOAM 13 inverts (forwardDynamics.C:161-162): an ERROR;
    a negative mass runs, a WARNING; a masslessBody reads no mass (bodies/masslessBody)."""
    from foamflow.base.dynamic_mesh.rigid_body_dynamics import BodyType
    from foamflow.commands.dynamic_mesh import solver_limits
    if getattr(body, 'bodyType', None) == BodyType.MASSLESS_BODY:
        return
    name = getattr(body, 'name', '')
    if solver_limits._num(getattr(body, 'mass', None)) is None:
        result.add(PreflightSeverity.ERROR, "RBD_BODY_MASS",
                   f'Rigid body "{name}": Mass is required: OpenFOAM 13 reads it with no default '
                   '(rigidBodyInertiaI.H:66, dict.lookup<scalar>("mass")). Enter the mass of the body.', source=source)
        return
    if text := solver_limits.body_mass_refusal(body.mass):
        result.add(PreflightSeverity.ERROR, "RBD_BODY_MASS", f'Rigid body "{name}": {text}', source=source)
    for text in solver_limits.body_mass_warnings(body.mass):
        result.add(PreflightSeverity.WARNING, "RBD_BODY_MASS_NEGATIVE", f'Rigid body "{name}": {text}', source=source)
    if getattr(body, 'bodyType', None) == BodyType.SPHERE:
        for text in solver_limits.sphere_radius_warnings(getattr(body, 'sphereRadius', 0)):
            result.add(PreflightSeverity.WARNING, "RBD_BODY_SPHERE_RADIUS", f'Rigid body "{name}": {text}',
                       source=source)


def _motion_function_frequencies(mesh, result: PreflightResult) -> None:
    """DMPHYS phase 3: OpenFOAM 13 requires the frequency of an oscillating motion
    (oscillatingLinearMotion.C:93, Square.C:40): a linearOscillation or squareWave without one is an
    ERROR with that reason; 0 or a negative frequency runs, a WARNING with the consequence."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, resolveMotionSolverFlavor
    from foamflow.base.dynamic_mesh.motion_function import MotionFunctionType
    from foamflow.commands.dynamic_mesh import solver_limits
    flavor = resolveMotionSolverFlavor(mesh)
    owners = []
    if flavor == MotionType.MOVING_BOUNDARY:
        owners = [(f"movingBoundary[{getattr(e, 'boundary', '')}]", e.motionFunctions)
                  for e in getattr(mesh, 'movingBoundaries', [])]
    elif flavor == MotionType.MOVING_CELL_ZONE:
        owners = [(f"motionDefinition[{getattr(d, 'name', '')}]", d.motionFunctions)
                  for d in getattr(mesh, 'motionDefinitions', [])]
    kinds = {MotionFunctionType.LINEAR_OSCILLATION: 'linearOscillation', MotionFunctionType.SQUARE_WAVE: 'squareWave'}
    for source, functions in owners:
        for f in functions:
            ftype = kinds.get(f.functionType)
            if ftype is None:
                continue
            if text := solver_limits.frequency_refusal(ftype, f.frequency):
                result.add(PreflightSeverity.ERROR, "MOTION_FUNCTION_FREQUENCY", text, source=source)
                continue
            for text in solver_limits.frequency_warnings(ftype, f.frequency):
                result.add(PreflightSeverity.WARNING, "MOTION_FUNCTION_FREQUENCY_UNPHYSICAL", text, source=source)


# T8-S7 A5-1 (2026-11-23), at the tail (FF-H712): the backstop of the deformation-range rule the Body
# dialog, the wizard and dynamic_mesh.rigid_body.body.add / .update enforce (rbd_rules,
# deformation_range_refusal): OpenFOAM 13 reads innerDistance / outerDistance with no default
# (rigidBodyMeshMotion.C:120-121) and divides by outerDistance - innerDistance (:263) in the
# constructor, so a body written with 0 / 0 stopped every run with a floating point exception.
def _check_rigid_body_deformation_range(dynamic_mesh, result: PreflightResult, **_) -> None:
    from foamflow.commands.dynamic_mesh.rbd_rules import stored_body_refusals     # + the joint (RX1-005)
    for name, sentence in stored_body_refusals(dynamic_mesh):
        result.add(PreflightSeverity.ERROR, "RBD_BODY_DEFORMATION_RANGE", f'Rigid body "{name}": {sentence}',
                   source="rigidBodyDynamics.bodies.deformationDistance")


_register_default_checks_no_range = DynamicMeshPreflightService._register_default_checks


def _register_default_checks(self) -> None:
    _register_default_checks_no_range(self)
    self.register(_check_rigid_body_deformation_range)


_register_default_checks.__wrapped__ = _register_default_checks_no_range
DynamicMeshPreflightService._register_default_checks = _register_default_checks


# T8-M3 F-1 (2026-11-24), at the tail (FF-H712): the backstop of the multi-region rigid body rule
# (rbd_rules.multi_region_rigid_refusal; v13 rigidBodyMeshMotion.C:339-350,
# sixDoFRigidBodyMotionSolver.C:216-228, regionFunctionObject.C:55).
def _check_multi_region_rigid_body(dynamic_mesh, result: PreflightResult, **_) -> None:
    from foamflow.commands.dynamic_mesh.rbd_rules import stored_multi_region_refusals
    for region, sentence in stored_multi_region_refusals(dynamic_mesh):
        result.add(PreflightSeverity.ERROR, "RBD_MULTI_REGION", f'{region}: {sentence}' if region else sentence,
                   source="motionType")


_register_default_checks_single_region = DynamicMeshPreflightService._register_default_checks


def _register_default_checks_multi_region(self) -> None:
    _register_default_checks_single_region(self)
    self.register(_check_multi_region_rigid_body)


_register_default_checks_multi_region.__wrapped__ = _register_default_checks_single_region
DynamicMeshPreflightService._register_default_checks = _register_default_checks_multi_region


# T8-M4 items 1 and 2 (2026-11-24), at the tail (FF-H712): the backstop of rigid body motion with the
# multiphaseEuler module and of a refiner paired with a mover without topoChange
# (rbd_rules.combination_refusals; v13 forcesBase.C:180-189, fvMesh.C:1417-1420).
def _check_motion_combinations(dynamic_mesh, result: PreflightResult, **_) -> None:
    from foamflow.commands.dynamic_mesh.rbd_rules import stored_combination_refusals
    for region, sentence in stored_combination_refusals(dynamic_mesh):
        result.add(PreflightSeverity.ERROR, "MOTION_COMBINATION", f'{region}: {sentence}' if region else sentence,
                   source="motionType")


_register_default_checks_before_m4 = DynamicMeshPreflightService._register_default_checks


def _register_default_checks_m4(self) -> None:
    _register_default_checks_before_m4(self)
    self.register(_check_motion_combinations)


_register_default_checks_m4.__wrapped__ = _register_default_checks_before_m4
DynamicMeshPreflightService._register_default_checks = _register_default_checks_m4


# FF-0583 (owner decision 2026-11-24: warn, do not refuse), at the tail (FF-H712): a mesh-moving motion in a
# steady run is a WARNING (rbd_rules.STEADY_MESH_MOTION_WARNING; v13 steadyStateDdtScheme.C:322-347 meshPhi
# returns zero, so the geometric conservation law is not met). Nothing is blocked.
def _check_steady_mesh_motion(dynamic_mesh, result: PreflightResult, **_) -> None:
    from foamflow.commands.dynamic_mesh.rbd_rules import stored_steady_motion_warnings
    for region, sentence in stored_steady_motion_warnings(dynamic_mesh):
        result.add(PreflightSeverity.WARNING, "STEADY_MESH_MOTION", f'{region}: {sentence}' if region else sentence,
                   source="motionType")


_register_default_checks_before_ff0583 = DynamicMeshPreflightService._register_default_checks


def _register_default_checks_ff0583(self) -> None:
    _register_default_checks_before_ff0583(self)
    self.register(_check_steady_mesh_motion)


_register_default_checks_ff0583.__wrapped__ = _register_default_checks_before_ff0583
DynamicMeshPreflightService._register_default_checks = _register_default_checks_ff0583
