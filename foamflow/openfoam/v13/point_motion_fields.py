# -*- coding: utf-8 -*-
"""The point-motion field a v13 case's motion solver reads, in ONE place.

OpenFOAM v13 (src/motionSolvers) reads a different 0/ point field per
motionSolver family, each IOobject::MUST_READ:

  velocityLaplacian                -> pointMotionU            (pointVectorField)
  velocityComponentLaplacian (c)   -> pointMotionU<c>         (pointScalarField)
  displacementComponentLaplacian (c)
                                   -> pointDisplacement<c>    (pointScalarField)
  displacement* (Laplacian, SBRStress, Layered, ...)
                                   -> pointDisplacement       (pointVectorField)

``pointDisplacement`` is already written by ``PointDisplacement`` in every
adapter's ``field_objects``; this module decides the solver-specific point
field: the velocity fields and the scalar component displacement field
(componentDisplacementMotionSolver reads "pointDisplacement" + component).
Before it existed each adapter hard-coded one name regardless of the solver:
shockFluid/isothermalFluid wrote ``pointMotionU`` and incompressibleFluid
``pointMotionUx``, so shockFluid/movingCone (velocityComponentLaplacian,
component x) aborted with "cannot find file 0/pointMotionUx".

The motion solver is read from the same model the dynamicMeshDict writer
uses (``DynamicMeshDict._buildMovingBoundary``): the region's moving-boundary
``advancedOptions.movingBoundaryMotionSolver`` / ``movingBoundaryComponent``,
with a ``mover`` block in ``rawAdvancedDict`` overriding it exactly as it
overrides the written dictionary.
"""

import logging; from foamflow.openfoam.generation_report import writer_fault
from typing import Any, List, Optional, Tuple

logger = logging.getLogger(__name__)

POINT_VECTOR_FIELD = 'pointVectorField'
POINT_SCALAR_FIELD = 'pointScalarField'

_COMPONENTS = ('x', 'y', 'z')

# Same aliasing the dynamicMeshDict writer applies to legacy saved names.
_MOTION_SOLVER_ALIASES = {
    'displacementLayeredMotion': 'displacementLayered',
}


def point_motion_field_spec(motion_solver: Optional[str],
                            component: Optional[str] = None) -> Optional[Tuple[str, str]]:
    """Return ``(object name, class)`` of the solver-specific point field
    *motion_solver* reads, or None when it reads none beyond the vector
    ``pointDisplacement`` (displacement solvers, solidBody, ...)."""
    solver = _MOTION_SOLVER_ALIASES.get(motion_solver or '', motion_solver or '')
    if solver in ('velocityComponentLaplacian', 'displacementComponentLaplacian'):
        cmpt = (component or 'x').strip() or 'x'
        if cmpt not in _COMPONENTS:
            cmpt = 'x'
        base = 'pointMotionU' if solver.startswith('velocity') else 'pointDisplacement'
        return base + cmpt, POINT_SCALAR_FIELD
    if solver == 'velocityLaplacian':
        return 'pointMotionU', POINT_VECTOR_FIELD
    return None


def configured_motion_solver(region: str) -> Optional[Tuple[str, str]]:
    """``(motionSolver, component)`` the dynamicMeshDict writer emits for
    *region*, or None when the region has no motionSolver mover."""
    from foamflow.base.dynamic_mesh.dynamic_mesh import (
        MotionType, MoverType, resolveMotionSolverFlavor, resolveMoverType)
    from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService

    root = DynamicMeshService().getDynamicMesh()
    mesh = root.motionForRegion(region) if region else root
    adv = getattr(mesh, 'advancedOptions', None)

    solver = component = None
    if (resolveMoverType(mesh) == MoverType.MOTION_SOLVER
            and resolveMotionSolverFlavor(mesh) == MotionType.MOVING_BOUNDARY):
        solver = (adv.movingBoundaryMotionSolver if adv and adv.movingBoundaryMotionSolver
                  else 'displacementLaplacian')
        component = (getattr(adv, 'movingBoundaryComponent', None) or 'x') if adv else 'x'

    raw_text = getattr(adv, 'rawAdvancedDict', '') if adv else ''
    if raw_text:
        try:
            import yaml
            raw = yaml.safe_load(raw_text) or {}
            mover = raw.get('mover') if isinstance(raw, dict) else None
            if isinstance(mover, dict) and mover.get('motionSolver'):
                solver = str(mover['motionSolver'])
                component = str(mover.get('component') or component or 'x')
        except Exception:
            logger.debug('rawAdvancedDict unreadable for point-motion field', exc_info=True)

    if not solver:
        return None
    return solver, component or 'x'


def configured_point_motion_field(spec: Any, region: str) -> Optional[Tuple[str, str]]:
    """``(name, class)`` of the solver-specific point field the case's motion
    solver reads for *region*; None without dynamic mesh or when it reads none."""
    if not region_dynamic_mesh_enabled(spec, region):  # T8-S2 D11: per region
        return None
    try:
        configured = configured_motion_solver(region)
    except Exception as exc:
        writer_fault('point_motion_fields.configured_point_motion_field', exc, dropped=True); logger.exception('Could not resolve the motion solver for region %r; '
                         'no point-motion velocity field written.', region)
        return None
    if configured is None:
        return None
    return point_motion_field_spec(*configured)


def point_motion_field_names(spec: Any, region: str) -> List[str]:
    """Required-initial-field names contributed by the motion solver."""
    resolved = configured_point_motion_field(spec, region)
    return [resolved[0]] if resolved else []


def point_motion_field_objects(spec: Any, region: str, reg_prop: Any, time: str,
                               processor_no: Optional[int] = None) -> List[Any]:
    """0/ writer objects for the solver-specific point field the motion solver
    reads. Boundary conditions follow the region's moving-boundary entries
    (``_PointMotionBase``): fixed, slip and uniform prescribed motion."""
    resolved = configured_point_motion_field(spec, region)
    if not resolved:
        return []
    name, class_name = resolved
    from foamflow.openfoam.boundary_conditions.point_motion import (
        PointDisplacementComponent, PointMotionU, PointMotionUComponent)
    if class_name == POINT_VECTOR_FIELD:
        return [PointMotionU(reg_prop, time, processor_no)]
    if name.startswith('pointDisplacement'):
        return [PointDisplacementComponent(reg_prop, time, processor_no,
                                           name[len('pointDisplacement'):])]
    return [PointMotionUComponent(reg_prop, time, processor_no, name[len('pointMotionU'):])]


def region_dynamic_mesh_enabled(spec: Any, region: str) -> bool:
    """T8-S2 D11: is the mesh of *region* moving? The one per-region rule.

    CaseSpec.dynamic_mesh_enabled asks hasMotionForRegion('') -- the case-level
    motion -- and is False when only a region's own motion (regionMotions) is
    set, while constant/<region>/dynamicMeshDict is written per region. v13
    reads dynamicMeshDict per mesh (region), and a velocity motion solver reads
    0/<region>/pointMotionU MUST_READ (motionSolvers/velocity/
    velocityMotionSolver.C:48-55), so the region's own motion decides."""
    if getattr(spec, 'dynamic_mesh_enabled', False):
        return True
    try:
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        return bool(DynamicMeshService().hasMotionForRegion(region or ''))
    except Exception as exc:  # noqa: BLE001
        writer_fault('point_motion_fields.region_dynamic_mesh_enabled', exc)
        return False
