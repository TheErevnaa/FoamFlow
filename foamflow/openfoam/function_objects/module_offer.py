# -*- coding: utf-8 -*-
"""Which function objects a case can run (offer only what works).

A function object that looks up an object only one OpenFOAM 13 solver module builds
stops the run on any other module. The monitor dialogs hide such a choice.

OpenFOAM 13 (applications/modules/multiphaseEuler/functionObjects/{phaseMap/phaseMap.C:53,
phaseForces/phaseForces.C:59-64, populationBalanceMoments/populationBalanceMoments.C:858}: the
phaseSystem / phaseModel / populationBalanceModel lookups; reactionRates.C:88 and
adjustTimeStepToChemistry.C:107-110: basicChemistryModel lookups; MachNo.C:54-55: fluidThermo;
rigidBodyState.C:51-56 and sixDoFRigidBodyState: the mesh mover's motion).
"""
from __future__ import annotations

MULTIPHASE_EULER_KEYS = frozenset({
    'phaseForces', 'phaseMap', 'wallBoilingProperty', 'adjustTimeStepToNucleation',
    'populationBalanceMoments', 'populationBalanceSetSizeDistribution', 'populationBalanceSizeDistribution',
})
#: chemistryProperties exists on these modules only (multicomponentFluid, and the reacting phases of multiphaseEuler)
CHEMISTRY_KEYS = frozenset({'reactionRates', 'specieReactionRates', 'adjustTimeStepToChemistry'})
CHEMISTRY_MODULES = frozenset({'multicomponentFluid', 'multiphaseEuler'})


def _module():
    from foamflow.openfoam.function_objects.case_density import caseSolverModule
    return caseSolverModule()


def _clouds() -> list:
    from foamflow.openfoam.function_objects.cloud_reports import v13CloudNames
    return v13CloudNames()


def _parcelClouds() -> list:
    """Names of the clouds of the parcel (cloudProperties) framework: cloudInfo.C:126 looks up a parcelCloud."""
    try:
        from foamflow.base.model.DPM_model import DPMModelManager, DPMParticleType
        if DPMModelManager.particleType() == DPMParticleType.NONE:
            return []
        clouds = DPMModelManager.properties().clouds or []
    except Exception:  # noqa: BLE001 -- no DPM model: no clouds
        return []
    return [c.name for c in clouds if getattr(c, 'framework', '') != 'v13Lagrangian']


def _machOffered() -> bool:
    from foamflow.coredb import coredb
    if not coredb.loaded():
        return True
    try:
        from foamflow.openfoam.solver_field import _machNumberIfDefined
        return bool(_machNumberIfDefined())
    except Exception:  # noqa: BLE001 -- a thermo that cannot be built has no Mach number
        return False


def _rigidBodyMover() -> bool:
    from foamflow.openfoam.function_objects.rigid_body_forces import rigidBodies
    from foamflow.coredb import coredb
    regions = coredb.CoreDB().getRegions() if coredb.loaded() else ['']
    return any(rigidBodies(r) for r in regions)


def _sixDoFMover() -> bool:
    try:
        from foamflow.base.dynamic_mesh.dynamic_mesh import MotionType, MoverType, resolveMotionSolverFlavor, resolveMoverType
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        dm = DynamicMeshService().getDynamicMesh()
        return (resolveMoverType(dm) == MoverType.MOTION_SOLVER
                and resolveMotionSolverFlavor(dm) == MotionType.MOVING_BOUNDARY
                and getattr(dm.advancedOptions, 'movingBoundaryMotionSolver', '') == 'sixDoFRigidBodyMotion')
    except Exception:  # noqa: BLE001 -- no project / no dynamic mesh: no mover
        return False


def _multiValveEngineMover() -> bool:
    try:
        from foamflow.base.dynamic_mesh.dynamic_mesh import MoverType, resolveMoverType
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        return resolveMoverType(DynamicMeshService().getDynamicMesh()) == MoverType.MULTI_VALVE_ENGINE
    except Exception:  # noqa: BLE001 -- no project / no dynamic mesh: no mover
        return False


def _meshToMeshChanger() -> bool:
    """meshToMeshAdjustTimeStep.C:58-62 refCasts the mesh topoChanger to meshToMesh."""
    try:
        from foamflow.base.dynamic_mesh.topo_changer import TopoChangerType
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        topo = DynamicMeshService().getDynamicMesh().topoChanger
        return bool(topo.enabled) and topo.changerType == TopoChangerType.MESH_TO_MESH
    except Exception:  # noqa: BLE001 -- no project / no dynamic mesh: no topology changer
        return False


#: step E: the motion-state objects look up the motion of one mesh mover (multiValveEngineState.C,
#: rigidBodyState.C:51-56, sixDoFRigidBodyState.C) and stop the run without it
MOVER_KEYS = {'multiValveEngineState': '_multiValveEngineMover', 'rigidBodyState': '_rigidBodyMover',
              'rigidBodyPoints': '_rigidBodyMover', 'sixDoFRigidBodyState': '_sixDoFMover',
              'sixDoFRigidBodyControl': '_sixDoFMover'}


def isOffered(key: str) -> bool:
    """True when function object `key` can run on the loaded case (also when that cannot be told)."""
    if key in MOVER_KEYS:
        return bool(globals()[MOVER_KEYS[key]]())
    if key in ('cloudInfo', 'stopAtEmptyClouds'):     # stopAtEmptyClouds.C:61-70 looks up parcelClouds
        return bool(_parcelClouds())
    if key == 'meshToMeshAdjustTimeStep':
        return _meshToMeshChanger()
    if key == 'moleFractions':     # moleFractions.C:76-85: a fluidMulticomponentThermo
        return _module() in CHEMISTRY_MODULES
    from foamflow.openfoam.function_objects import cloud_reports
    if key in cloud_reports.CLOUD_GROUP_KEYS:
        return bool(cloud_reports.massiveCloudNames() if key in cloud_reports.MASSIVE_ONLY_KEYS and _clouds() else _clouds())  # F5610 F5
    if key == 'MachNo':
        return _machOffered()
    module = _module() if key in MULTIPHASE_EULER_KEYS or key in CHEMISTRY_KEYS else None
    if module is None:
        return True
    if key in MULTIPHASE_EULER_KEYS:
        return module == 'multiphaseEuler'
    return module in CHEMISTRY_MODULES


def isStarterOffered(name: str) -> bool:
    """The same for the Custom dialog's v13 templates (STARTERS keys)."""
    if name == 'rigidBodyState':
        return _rigidBodyMover()
    if name == 'sixDoFRigidBodyState':
        return _sixDoFMover()
    from foamflow.openfoam.function_objects.custom_starters import DENSITY_ONLY, KINEMATIC_ONLY
    if name in KINEMATIC_ONLY or name in DENSITY_ONLY:
        from foamflow.openfoam.function_objects.case_density import KINEMATIC_PRESSURE_MODULES
        module = _module()
        return module is None or (module in KINEMATIC_PRESSURE_MODULES) == (name in KINEMATIC_ONLY)
    return isOffered(name)


# Owner rule 2026-11-19: a conditional refusal states its reason and what makes it accepted.
_NOT_OFFERED_WHY = {
    '_rigidBodyMover': 'it reads the motion of a Rigid Body Dynamics mesh mover; set the mesh motion to '
                       'Rigid Body Dynamics with at least one body (Dynamic Mesh)',
    '_sixDoFMover': 'it reads the motion of a six-DoF rigid-body mesh mover; give a moving boundary the '
                    'six-DoF Rigid Body Motion (Dynamic Mesh)',
    '_multiValveEngineMover': 'it reads the motion of the multiValveEngine mesh mover; set that mesh motion '
                              '(Dynamic Mesh)',
}


def whyNotOffered(key: str) -> str:
    """Why `key` is not offered on the loaded case and what makes it offered, or '' when it is offered."""
    if isOffered(key):
        return ''
    if key in MOVER_KEYS:
        return _NOT_OFFERED_WHY[MOVER_KEYS[key]] + '.'
    if key in ('cloudInfo', 'stopAtEmptyClouds'):
        return 'it needs a parcel cloud of this case; add one in the Discrete Phase Model.'
    if key == 'meshToMeshAdjustTimeStep':
        return 'it runs only with the meshToMesh topology changer; set it in Dynamic Mesh.'
    if key == 'moleFractions':
        return 'it needs a multicomponent fluid; use the multicomponentFluid solver module (species on).'
    from foamflow.openfoam.function_objects import cloud_reports
    if key in cloud_reports.CLOUD_GROUP_KEYS:
        return (cloud_reports.massiveOnlyNotOfferedText(key) if key in cloud_reports.MASSIVE_ONLY_KEYS and _clouds() else cloud_reports.cloudReportRefusal(key, {}, clouds=[]))  # F5610 F5
    if key == 'MachNo':
        return ('it needs a single-phase case whose every fluid region has a compressible thermo; '
                'switch the multiphase model off or make the fluid compressible.')
    if key in MULTIPHASE_EULER_KEYS:
        return 'it runs only with the multiphaseEuler solver module.'
    if key in CHEMISTRY_KEYS:
        return 'it needs chemistry; use multicomponentFluid or multiphaseEuler with reacting phases.'
    return ''
