# -*- coding: utf-8 -*-
"""Shared OpenFOAM v13 six-DoF rigid-body dictionary builders.

Verified against the v13 source
(``src/rigidBodyMotion/sixDoFRigidBodyMotion``, ``libsixDoFRigidBodyMotion.so``):

* ``sixDoFSolver``     -> symplectic | Newmark | CrankNicolson
* constraints          -> axis | line | orientation | plane | point
                          (selector keyword ``sixDoFRigidBodyMotionConstraint``)
* restraints           -> linearSpring | linearDamper | linearAxialAngularSpring
                          | axialAngularSpring | sphericalAngularSpring
                          | sphericalAngularDamper
                          (selector keyword ``sixDoFRigidBodyMotionRestraint``)

The same three blocks are consumed by the ``sixDoFRigidBodyMotion`` *motionSolver*
mover in ``constant/dynamicMeshDict``, so they live here rather than being
duplicated per writer.
"""
from foamflow.base.dynamic_mesh.moving_boundary import (RotationalConstraintType,
                                                        TranslationalConstraintType)
from foamflow.base.dynamic_mesh.restraint import RestraintType
from foamflow.base.dynamic_mesh.rigid_body_solver import RigidBodyDynamicsSolverType
from foamflow_core.natural_name_uuid import uuidToNnstr


def buildSolver(rbm):
    """The required ``solver`` sub-dictionary."""
    solverType = rbm.solver.solverType
    if solverType == RigidBodyDynamicsSolverType.NEWMARK:
        return {
            'type': 'Newmark',
            'gamma': float(rbm.solver.velocityIntegrationCoefficient),
            'beta': float(rbm.solver.positionIntegrationCoefficient),
        }
    if solverType == RigidBodyDynamicsSolverType.CRANK_NICOLSON:
        return {
            'type': 'CrankNicolson',
            'aoc': float(rbm.solver.offCenteringAccelerationCoefficient),
            'voc': float(rbm.solver.offCenteringVelocityCoefficient),
        }
    if solverType == RigidBodyDynamicsSolverType.SYMPLECTIC:
        return {'type': 'symplectic'}
    raise AssertionError(f'Unsupported six-DoF solver type: {solverType}')


def buildConstraints(rbm, normalizedOrientationTensor):
    """The optional ``constraints`` sub-dictionary (one entry per constrained DoF)."""
    constraints = {}

    if rbm.translationalConstraintType == TranslationalConstraintType.PLANE:
        constraints['translation'] = {
            'sixDoFRigidBodyMotionConstraint': 'plane',
            'normal': rbm.normal.toFloatList(),
            'centreOfRotation': rbm.centerOfRotation.toFloatList(),
        }
    elif rbm.translationalConstraintType == TranslationalConstraintType.LINE:
        constraints['translation'] = {
            'sixDoFRigidBodyMotionConstraint': 'line',
            'direction': rbm.direction.toFloatList(),
            'centreOfRotation': rbm.centerOfRotation.toFloatList(),
        }
    elif rbm.translationalConstraintType == TranslationalConstraintType.FIXED:
        constraints['translation'] = {
            'sixDoFRigidBodyMotionConstraint': 'point',
            'centreOfRotation': rbm.centerOfRotation.toFloatList(),
        }

    if rbm.rotationalConstraintType == RotationalConstraintType.AXIS:
        constraints['rotation'] = {
            'sixDoFRigidBodyMotionConstraint': 'axis',
            'axis': rbm.axis.toFloatList(),
        }
        # FA-RB-004: no angle limit; sixDoFRigidBodyMotionAxisConstraint.C:88-104 reads only axis.
    elif rbm.rotationalConstraintType == RotationalConstraintType.FIXED:
        constraints['rotation'] = {
            'sixDoFRigidBodyMotionConstraint': 'orientation',
        }

    return constraints


def buildRestraints(rbm, normalizedOrientationTensor):
    """The optional ``restraints`` sub-dictionary (springs / dampers)."""
    restraints = {}
    for r in rbm.restraints:
        if r.restraintType == RestraintType.SIMPLE_DAMPER:
            restraints[uuidToNnstr(r.uuid)] = {
                'sixDoFRigidBodyMotionRestraint': 'linearDamper',
                'coeff': float(r.dampingConstant),
            }
        elif r.restraintType == RestraintType.TRANSLATIONAL_SPRING:
            restraints[uuidToNnstr(r.uuid)] = {
                'sixDoFRigidBodyMotionRestraint': 'linearSpring',
                'refAttachmentPt': r.attachmentPoint.toFloatList(),
                'anchor': r.anchorPoint.toFloatList(),
                'restLength': float(r.restLength),
                'stiffness': float(r.springConstant),
                'damping': float(r.dampingConstant),
            }
        elif r.restraintType == RestraintType.ROTATIONAL_SPRING:
            orientation = (rbm.orientation if rbm.useBoundaryOrientation and r.useBoundaryOrientation
                           else r.orientation)
            restraints[uuidToNnstr(r.uuid)] = {
                'sixDoFRigidBodyMotionRestraint': 'linearAxialAngularSpring',
                'axis': r.axis.toFloatList(),
                'stiffness': float(r.springConstant),
                'damping': float(r.dampingConstant),
                'referenceOrientation': normalizedOrientationTensor(orientation),
            }
        elif r.restraintType == RestraintType.AXIAL_ANGULAR_SPRING:
            # axialAngularSpring.C:138,149,164-171,186: referenceOrientation, axis,
            # moment (Function1 of the angle; FA-RB-006: no stiffness), damping.
            # The spring constant gives the linear moment -stiffness*theta
            # (Polynomial1.H: coefficients by increasing exponent).
            orientation = (rbm.orientation if rbm.useBoundaryOrientation and r.useBoundaryOrientation
                           else r.orientation)
            restraints[uuidToNnstr(r.uuid)] = {
                'sixDoFRigidBodyMotionRestraint': 'axialAngularSpring',
                'axis': r.axis.toFloatList(),
                'moment': {'type': 'polynomial', 'coeffs': [0.0, -float(r.springConstant)]},
                'damping': float(r.dampingConstant),
                'referenceOrientation': normalizedOrientationTensor(orientation),
            }
        elif r.restraintType == RestraintType.SPHERICAL_ANGULAR_SPRING:
            # sphericalAngularSpring.C:125,136-137
            orientation = (rbm.orientation if rbm.useBoundaryOrientation and r.useBoundaryOrientation
                           else r.orientation)
            restraints[uuidToNnstr(r.uuid)] = {
                'sixDoFRigidBodyMotionRestraint': 'sphericalAngularSpring',
                'stiffness': float(r.springConstant),
                'damping': float(r.dampingConstant),
                'referenceOrientation': normalizedOrientationTensor(orientation),
            }
        elif r.restraintType == RestraintType.SPHERICAL_ANGULAR_DAMPER:
            # sphericalAngularDamper.C:99
            restraints[uuidToNnstr(r.uuid)] = {
                'sixDoFRigidBodyMotionRestraint': 'sphericalAngularDamper',
                'coeff': float(r.dampingConstant),
            }
        else:
            # AUD-041: v13 sixDoFRigidBodyMotion/restraints has no externalForce; the dialog does not offer
            # it, but a project that carries one must not lose it without a word.
            from foamflow.openfoam.generation_report import GenerationReport
            GenerationReport.current().warn(
                f'The {r.restraintType.value} restraint is not written for the six-DoF rigid-body motion: '
                f'v13 sixDoFRigidBodyMotion has no such restraint. Remove it or use the rigid-body motion solver.')
    return restraints


def buildBody(rbm, normalizedOrientationTensor):
    """Mass/inertia/state keys shared by every six-DoF consumer."""
    return {
        'mass': float(rbm.mass),
        'centreOfMass': rbm.centerOfMass.toFloatList(),
        'momentOfInertia': [float(i) for i in rbm.momentOfInertia],
        'orientation': [float(i) for i in rbm.orientation],
        'centreOfRotation': rbm.centerOfRotation.toFloatList(),
        'accelerationRelaxation': float(rbm.accelerationRelaxationFactor),
        'accelerationDamping': float(rbm.accelerationDampingFactor),
        'solver': buildSolver(rbm),
        'constraints': buildConstraints(rbm, normalizedOrientationTensor),
        'restraints': buildRestraints(rbm, normalizedOrientationTensor),
    }


# DMPHYS phase 3 (owner 2026-11-19): a six-DoF body's mass and momentOfInertia have no FoamFlow
# default (OpenFOAM 13 requires them, sixDoFRigidBodyMotion.C:129-130). One not entered is not
# written: OpenFOAM 13 then stops with "keyword mass is undefined", which the Save and the
# preflight refuse first (solver_limits.six_dof_mass_refusal, six_dof_moment_required).
_buildBody_with_every_key = buildBody


def buildBody(rbm, normalizedOrientationTensor):     # noqa: F811
    missing = [key for key, blank in (('mass', rbm.mass is None),
                                      ('momentOfInertia', None in list(rbm.momentOfInertia))) if blank]
    if not missing:
        return _buildBody_with_every_key(rbm, normalizedOrientationTensor)
    import copy
    stand_in = copy.copy(rbm)
    stand_in.mass = rbm.mass if rbm.mass is not None else 0
    stand_in.momentOfInertia = [0 if m is None else m for m in rbm.momentOfInertia]
    body = _buildBody_with_every_key(stand_in, normalizedOrientationTensor)
    for key in missing:
        body.pop(key, None)
    from foamflow.openfoam.generation_report import GenerationReport
    GenerationReport.current().warn(
        f'The six-DoF rigid body has no {" and no ".join(missing)}: OpenFOAM 13 requires '
        f'{"them" if len(missing) > 1 else "it"} (sixDoFRigidBodyMotion.C:129-130). Enter '
        f'{"them" if len(missing) > 1 else "it"} in the Rigid Body Motion dialog.')
    return body
