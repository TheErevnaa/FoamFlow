#!/usr/bin/env python
# -*- coding: utf-8 -*-

from __future__ import annotations

from typing import Optional
from foamflow.base.model.DPM_model import DPMModelManager
from foamflow.base.model.model import DPMParticleType
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import MultiphaseModel, ModelsDB
from foamflow.coredb.region_db import RegionDB, CavitationModel
from foamflow.openfoam.capability_registry import SolverCommand


class SolverNotFound(Exception):
    def __init__(self, message, family=None):
        super().__init__(message)
        self.family = family


def findSolver() -> SolverCommand:
    """Resolve the correct OpenFOAM v13 solver for the current case configuration."""
    from foamflow.openfoam.capability_registry import CapabilityRegistry
    registry = CapabilityRegistry.instance()

    db = CoreDB()
    is_transient = GeneralDB.isTimeTransient()
    is_multi_region = RegionDB.isMultiRegion()
    multiphase_model = ModelsDB.getMultiphaseModel()
    energy_on = ModelsDB.isEnergyModelOn()
    compressible = GeneralDB.isCompressible()
    dpm_type_enum = DPMModelManager.particleType()

    dpm_map = {
        DPMParticleType.NONE: 'none',
        DPMParticleType.INERT: 'inert',
        DPMParticleType.DROPLET: 'droplet',
        DPMParticleType.COMBUSTING: 'combusting',
        DPMParticleType.DENSE: 'dense',
    }
    dpm_type = dpm_map.get(dpm_type_enum, 'none')

    dense_collision_model = 'dem'
    if dpm_type == 'dense':
        try:
            dense_collision_model = DPMModelManager.denseCollisionModel()
        except Exception:
            dense_collision_model = 'dem'

    mp_map = {
        MultiphaseModel.OFF: 'off',
        MultiphaseModel.VOLUME_OF_FLUID: 'volumeOfFluid',
        MultiphaseModel.EULER_EULER: 'eulerEuler',
        MultiphaseModel.DRIFT_FLUX: 'driftFlux',
        MultiphaseModel.COMPRESSIBLE_VOF: 'compressibleVoF',
    }
    multiphase_str = mp_map.get(multiphase_model, 'off')

    num_phases = 1
    has_cavitation = False
    if multiphase_model == MultiphaseModel.VOLUME_OF_FLUID:
        for rname in db.getRegions():
            n = len(RegionDB.getSecondaryMaterials(rname)) + 1
            num_phases = max(num_phases, n)
            cavitationModelPath = RegionDB.getXPath(rname) + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]/cavitation/model'
            if db.exists(cavitationModelPath):
                try:
                    cavitation_val = db.getValue(cavitationModelPath)
                except Exception:
                    cavitation_val = CavitationModel.NONE.value
            else:
                cavitation_val = CavitationModel.NONE.value
            if cavitation_val != CavitationModel.NONE.value:
                has_cavitation = True

    from foamflow.coredb.combustion_model_db import CombustionModelDB
    combustion_model = CombustionModelDB.getCombustionModel().value
    film_model = ModelsDB.getFilmModel().value

    try:
        solver_algorithm = db.getValue('/general/solverAlgorithm')
    except Exception:
        solver_algorithm = 'pressure_based'
    if not solver_algorithm:
        solver_algorithm = 'pressure_based'

    try:
        solid_analysis = db.getValue('/models/structuralModels/analysisType') or 'thermal'
    except Exception:
        solid_analysis = 'thermal'

    return registry.resolve(
        is_multi_region=is_multi_region,
        multiphase_model=multiphase_str,
        num_phases=num_phases,
        cavitation=has_cavitation,
        dpm_type=dpm_type,
        energy_on=energy_on,
        compressible=compressible,
        is_transient=is_transient,
        solver_algorithm=solver_algorithm,
        combustion_model=combustion_model,
        film_model=film_model,
        dense_collision_model=dense_collision_model,
        solid_analysis=solid_analysis,
        species_on=ModelsDB.isSpeciesModelOn(),
    )


def previewSolver(*,
                  is_multi_region: Optional[bool] = None,
                  multiphase_model: Optional[str] = None,
                  num_phases: Optional[int] = None,
                  cavitation: Optional[bool] = None,
                  dpm_type: Optional[str] = None,
                  energy_on: Optional[bool] = None,
                  compressible: Optional[bool] = None,
                  solver_algorithm: Optional[str] = None,
                  combustion_model: Optional[str] = None,
                  film_model: Optional[str] = None,
                  dense_collision_model: Optional[str] = None,
                  solid_analysis: Optional[str] = None) -> SolverCommand:
    """Resolve solver command for a candidate/preview state."""
    from foamflow.openfoam.capability_registry import CapabilityRegistry
    registry = CapabilityRegistry.instance()
    db = CoreDB()

    if is_multi_region is None:
        is_multi_region = RegionDB.isMultiRegion()
    if multiphase_model is None:
        from foamflow.coredb.models_db import ModelsDB, MultiphaseModel
        mp_map = {
            MultiphaseModel.OFF: 'off',
            MultiphaseModel.VOLUME_OF_FLUID: 'volumeOfFluid',
            MultiphaseModel.EULER_EULER: 'eulerEuler',
            MultiphaseModel.DRIFT_FLUX: 'driftFlux',
            MultiphaseModel.COMPRESSIBLE_VOF: 'compressibleVoF',
        }
        multiphase_model = mp_map.get(ModelsDB.getMultiphaseModel(), 'off')
    if num_phases is None:
        num_phases = 1
        for rname in db.getRegions():
            n = len(RegionDB.getSecondaryMaterials(rname)) + 1
            num_phases = max(num_phases, n)
    if cavitation is None:
        cavitation = False
        for rname in db.getRegions():
            cavitationModelPath = RegionDB.getXPath(rname) + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]/cavitation/model'
            if db.exists(cavitationModelPath):
                from foamflow.coredb.region_db import CavitationModel
                cavitation_val = db.getValue(cavitationModelPath)
                if cavitation_val != CavitationModel.NONE.value:
                    cavitation = True
    if dpm_type is None:
        from foamflow.base.model.DPM_model import DPMModelManager
        from foamflow.base.model.model import DPMParticleType
        dpm_map = {
            DPMParticleType.NONE: 'none',
            DPMParticleType.INERT: 'inert',
            DPMParticleType.DROPLET: 'droplet',
            DPMParticleType.COMBUSTING: 'combusting',
            DPMParticleType.DENSE: 'dense',
        }
        dpm_type = dpm_map.get(DPMModelManager.particleType(), 'none')
    if energy_on is None:
        from foamflow.coredb.models_db import ModelsDB
        energy_on = ModelsDB.isEnergyModelOn()
    if compressible is None:
        compressible = GeneralDB.isCompressible()
    if solver_algorithm is None:
        solver_algorithm = db.getValue('/general/solverAlgorithm') or 'pressure_based'
    if combustion_model is None:
        from foamflow.coredb.combustion_model_db import CombustionModelDB
        combustion_model = CombustionModelDB.getCombustionModel().value
    if film_model is None:
        from foamflow.coredb.models_db import ModelsDB
        film_model = ModelsDB.getFilmModel().value
    if dense_collision_model is None:
        try:
            dense_collision_model = DPMModelManager.denseCollisionModel()
        except Exception:
            dense_collision_model = 'dem'
    if solid_analysis is None:
        solid_analysis = db.getValue('/models/structuralModels/analysisType') or 'thermal'

    try:
        return registry.resolve(
            is_multi_region=is_multi_region,
            multiphase_model=multiphase_model,
            num_phases=num_phases,
            cavitation=cavitation,
            dpm_type=dpm_type,
            energy_on=energy_on,
            compressible=compressible,
            is_transient=GeneralDB.isTimeTransient(),
            solver_algorithm=solver_algorithm,
            combustion_model=combustion_model,
            film_model=film_model,
            dense_collision_model=dense_collision_model,
            solid_analysis=solid_analysis,
        )
    except Exception:
        # Return fallback command representation or re-raise if needed
        raise



def is_density_based() -> bool:
    """True if current solver uses density-based (KT/KNP) algorithm."""
    cmd = findSolver()
    return cmd.physics_family == 'density_based_compressible'


def is_vof_multiphase() -> bool:
    cmd = findSolver()
    return cmd.physics_family == 'vof_multiphase'


def is_cht_solver() -> bool:
    cmd = findSolver()
    return cmd.physics_family == 'conjugate_heat_transfer'


def solver_application_name() -> str:
    cmd = findSolver()
    return cmd.controldict_application


def usePrgh() -> bool:
    """Return True if the current solver uses p_rgh, False if it uses p directly.

    In OpenFOAM Foundation v13 the 'fluid' module switches to the buoyant
    (p_rgh) formulation based on the presence of 0/p_rgh plus a non-zero
    gravity vector. VoF/multiphase modules use p_rgh as well (for surface
    tension and the dynamic pressure split), independent of gravity.
    Density-based solvers (shockFluid) always use p directly.
    This must agree with the adapter's gravity_enabled() check so that BC
    writers and field adapters produce consistent pressure field names.
    """
    try:
        cmd = findSolver()
        if cmd.physics_family == 'density_based_compressible':
            return False
        # VoF/multiphase families always use p_rgh.
        if cmd.physics_family in ('vof_two_phase', 'vof_multiphase', 'vof_cavitation',
                                   'compressible_vof',
                                   'compressible_multiphase_vof',
                                   'multiphase_euler', 'euler_euler',
                                   'drift_flux'):
            return True
        # Plain-p buoyancy formulation: the momentum equation carries a
        # buoyancyForce fvModel body force and the solver keeps the static
        # pressure p (e.g. multicomponentFluid/verticalChannel). Takes
        # precedence over the gravity-driven p_rgh default below.
        from foamflow.coredb.models_db import ModelsDB
        if ModelsDB.isBuoyancyForceOn():
            return False
        # Explicit pressure-formulation override. buoyant_pressure_mode
        # (from /models/pressureMode) is the canonical p_rgh signal for
        # fluid-family solvers where p_rgh is a modeling choice rather than
        # gravity-derivable — e.g. reverseBurner (multicomponentFluid, g=0)
        # uses p_rgh. Purely additive: unset mode ('p') falls through to the
        # existing gravity-driven default, so no existing case changes.
        try:
            from foamflow.openfoam.v13.case_spec import CaseSpec
            if CaseSpec.from_db().buoyant_pressure_mode in ('p_rgh', 'ph_rgh'):
                return True
        except Exception:
            pass
        from foamflow.openfoam.v13.adapters.base import gravity_enabled
        return gravity_enabled()
    except Exception:
        return True


def useGaugePressureInPrgh() -> bool:
    from foamflow.openfoam.backend import get_backend, OpenFoamBackend
    if get_backend() == OpenFoamBackend.OPENFOAM_V13:
        return True
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    return not (GeneralDB.isCompressible() or ModelsDB.isEnergyModelOn())


def allRoundSolver() -> bool:
    return ModelsDB.getMultiphaseModel() in (
        MultiphaseModel.VOLUME_OF_FLUID,
        MultiphaseModel.EULER_EULER,
        MultiphaseModel.DRIFT_FLUX,
        MultiphaseModel.COMPRESSIBLE_VOF,
    )


def is_structural_solid() -> bool:
    """True if current solver is solidDisplacement (structural solid)."""
    cmd = findSolver()
    return cmd.physics_family == 'solid_displacement'


def is_film_region_solver() -> bool:
    cmd = findSolver()
    return cmd.physics_family in ('isothermal_film_standalone', 'isothermal_film_coupled')


def is_dense_particle_solver() -> bool:
    cmd = findSolver()
    return cmd.physics_family in ('dpm_dense_colliding', 'dpm_dense_mppic')


def is_xi_combustion_solver() -> bool:
    cmd = findSolver()
    return cmd.physics_family == 'premixed_combustion'
