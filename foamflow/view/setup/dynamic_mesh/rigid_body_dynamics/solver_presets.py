# -*- coding: utf-8 -*-
"""Guided solver presets for OpenFOAM v13 rigid-body dynamics."""

from enum import Enum

from foamflow.base.dynamic_mesh.rigid_body_dynamics import RigidBodyDynamics
from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodyDynamicsSolverType
from foamflow_core.pfloat import PFloat


class RigidBodySolverPreset(Enum):
    STABLE_NEWMARK = "stableNewmark"
    DAMPED_CRANK_NICOLSON = "dampedCrankNicolson"
    SYMPLECTIC = "symplectic"


PRESET_LABELS = {
    RigidBodySolverPreset.STABLE_NEWMARK: "Stable Newmark",
    RigidBodySolverPreset.DAMPED_CRANK_NICOLSON: "Damped Crank-Nicolson",
    RigidBodySolverPreset.SYMPLECTIC: "Symplectic",
}


def applyRigidBodySolverPreset(
        rbd: RigidBodyDynamics,
        preset: RigidBodySolverPreset) -> RigidBodyDynamics:
    """Apply a named solver/coefficient preset to an RBD model."""
    solver = rbd.solver

    if preset == RigidBodySolverPreset.STABLE_NEWMARK:
        solver.solverType = RigidBodyDynamicsSolverType.NEWMARK
        solver.velocityIntegrationCoefficient = PFloat("0.5")
        solver.positionIntegrationCoefficient = PFloat("0.25")
        rbd.accelerationRelaxationFactor = PFloat("0.7")
        rbd.accelerationDampingFactor = PFloat("1.0")
    elif preset == RigidBodySolverPreset.DAMPED_CRANK_NICOLSON:
        solver.solverType = RigidBodyDynamicsSolverType.CRANK_NICOLSON
        solver.offCenteringAccelerationCoefficient = PFloat("0.5")
        solver.offCenteringVelocityCoefficient = PFloat("0.5")
        rbd.accelerationRelaxationFactor = PFloat("0.7")
        rbd.accelerationDampingFactor = PFloat("0.9")
    elif preset == RigidBodySolverPreset.SYMPLECTIC:
        solver.solverType = RigidBodyDynamicsSolverType.SYMPLECTIC
        rbd.accelerationRelaxationFactor = PFloat("1.0")
        rbd.accelerationDampingFactor = PFloat("1.0")
    else:
        raise ValueError(f"Unsupported rigid-body solver preset: {preset}")

    return rbd


# DMPHYS A1 (owner yes 2026-11-19): REMOVED. The solver Preset combo of the Dynamic Mesh page,
# its operation dynamic_mesh.rigid_body.solver_preset.apply and rbd_rules.apply_solver_preset are
# gone: a solver preset is not an OpenFOAM 13 concept, and its 0.7 relaxation / 0.9 damping are
# not v13 values (v13 defaults: 1.0, rigidBodyMotion.C:65-66). Nothing imports this module; it
# stays as a dead stub because its lines are register-cited (FF-H712).
