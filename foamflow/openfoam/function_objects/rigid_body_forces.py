#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""GG-265: the rigidBodyForces function object (v13 src/rigidBodyMotion/rigidBodyForces).

rigidBodyForces is forces with the centre of rotation taken from the rigid
body's current position: rigidBodyForces::CofR() refCasts the mesh mover to an
RBD::rigidBodyMotion and asks it for the body (`body`, required) by name. Only
the `rigidBodyMotion` motion solver (rigidBodyMeshMotion) is one;
sixDoFRigidBodyMotion is not, and a case without that mover stops at the first
write. So the object is offered, and written, only while the region's mesh
motion is Rigid Body Dynamics, for a body that motion has.

Written the way the v13 tutorials write it (incompressibleVoF/floatingObject
and DTCHullMoving system/functions): type, body, patches, log on,
writeControl timeStep, writeInterval. Output:
postProcessing/<name>/<time>/rigidBodyForces.dat (the forces.dat layout).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def _rigidBodyMotion(rname: str = ''):
    """The region's RigidBodyDynamics when its mover is rigidBodyMotion, else None."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import (
        MotionType, MoverType, resolveMotionSolverFlavor, resolveMoverType)
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService

    dynamicMesh = DynamicMeshService().getDynamicMesh()
    mesh = dynamicMesh.motionForRegion(rname) if rname else dynamicMesh
    if (resolveMoverType(mesh) != MoverType.MOTION_SOLVER
            or resolveMotionSolverFlavor(mesh) != MotionType.RIGID_BODY_DYNAMICS):
        return None
    return getattr(mesh, 'rigidBodyDynamics', None)


def rigidBodies(rname: str = '') -> dict:
    """{body name as dynamicMeshDict writes it: [bcid, ...]} of the region's
    rigid-body motion; {} when the region's motion is not rigidBodyMotion."""
    try:
        rbd = _rigidBodyMotion(rname)
    except Exception:  # noqa: BLE001 -- no project / dynamic mesh: nothing to offer
        logger.debug('rigid body probe failed', exc_info=True)
        return {}
    if rbd is None:
        return {}
    from foamflow.openfoam.constant.dynamic_mesh_dict import _rigidBodyNames
    names = _rigidBodyNames(rbd.bodies)
    return {names[body.uuid]: list(body.boundaries) for body in rbd.bodies}


def rigidBodyForcesRefusal(rname: str, body: str) -> str:
    """Why v13 cannot run rigidBodyForces on `body` in region `rname`, or ''."""
    bodies = rigidBodies(rname)
    if not bodies:
        return ('Rigid Body Forces reads the body position from the rigidBodyMotion mesh motion '
                '(v13 rigidBodyForces.C refCasts the mover to RBD::rigidBodyMotion). Set the mesh motion '
                'of this region to Rigid Body Dynamics first.')
    if body not in bodies:
        return f'Choose a rigid body: {", ".join(bodies)}.'
    return ''


def foRigidBodyForcesMonitor(patches: list[str], region: str, interval: int, options: dict) -> dict | None:
    body = (options or {}).get('body', '')
    if rigidBodyForcesRefusal(region, body):
        logger.warning('rigidBodyForces on body "%s" left out: region "%s" has no such rigid body', body, region)
        return None

    from foamflow.openfoam.system.control_dict import _forcesRhoEntries  # rhoInf on incompressibleFluid
    data = {
        'type': 'rigidBodyForces',
        'body': body,
        'patches': patches,
        'log': 'on',
        'executeControl': 'timeStep',  # the v13 default, explicit like the other monitors
        'writeControl': 'timeStep',
        'writeInterval': interval,
    }
    if (rho := _forcesRhoEntries()).get('rho') != 'rho':  # `rho rho` is the default the tutorials leave out
        data.update(rho)
    if region:
        data['region'] = region
    return data
