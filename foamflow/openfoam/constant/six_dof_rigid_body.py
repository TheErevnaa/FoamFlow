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
            'beta': float(rbm.solver.offCenteringVelocityCoefficient),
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
        if rbm.limitAngle:
            orientation = (rbm.orientation if rbm.useBoundaryOrientation
                           else rbm.constraintOrientation)
            constraints['rotation'].update({
                'thetaUnits': 'degrees',
                'maxClockwiseTheta': float(rbm.clockwise),
                'maxCounterclockwiseTheta': float(rbm.counterclockwise),
                'referenceOrientation': normalizedOrientationTensor(orientation),
            })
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
            orientation = (rbm.orientation if rbm.useBoundaryOrientation
                           else r.orientation)
            restraints[uuidToNnstr(r.uuid)] = {
                'sixDoFRigidBodyMotionRestraint': 'linearAxialAngularSpring',
                'axis': r.axis.toFloatList(),
                'stiffness': float(r.springConstant),
                'damping': float(r.dampingConstant),
                'referenceOrientation': normalizedOrientationTensor(orientation),
            }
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
