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
