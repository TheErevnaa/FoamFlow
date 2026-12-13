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
    multiphase_model = RegionDB.caseMultiphaseModel()
    energy_on = ModelsDB.isEnergyModelOn()
    compressible = GeneralDB.isCompressible()
    dpm_type_enum = DPMModelManager.solverParticleType()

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
        except Exception as e:
            dense_collision_model = _fallback('findSolver.denseCollisionModel', 'the dense particle collision model', 'dem', 'solver', e)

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
    if multiphase_model in VOF_MODELS_WITH_PHASE_LIST:  # T8-S2 D10: every VoF model counts its phases
        for rname in db.getRegions():
            n = vof_phase_count(rname)
            num_phases = max(num_phases, n)
            cavitationModelPath = RegionDB.getXPath(rname) + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]/cavitation/model'
            if db.exists(cavitationModelPath):
                try:
                    cavitation_val = db.getValue(cavitationModelPath)
                except Exception as e:
                    cavitation_val = _fallback(f'findSolver.cavitation[{rname}]', f'the cavitation model of region {rname!r}', CavitationModel.NONE.value, 'solver', e)
            else:
                cavitation_val = CavitationModel.NONE.value
            if cavitation_val != CavitationModel.NONE.value:
                has_cavitation = True

    from foamflow.coredb.combustion_model_db import CombustionModelDB
    combustion_model = CombustionModelDB.getCombustionModel().value
    film_model = ModelsDB.getFilmModel().value

    try:
        solver_algorithm = db.getValue('/general/solverAlgorithm')
    except Exception as e:  # LookupError = optional key absent (debug); anything else is a fault (warning)
        solver_algorithm = _fallback('findSolver.solverAlgorithm', 'the solver algorithm', 'pressure_based', 'solver', e, absent=LookupError)
    if not solver_algorithm:
        solver_algorithm = 'pressure_based'

    try:
        solid_analysis = db.getValue('/models/structuralModels/analysisType') or 'thermal'
    except Exception as e:  # LookupError = optional key absent (debug); anything else is a fault (warning)
        solid_analysis = _fallback('findSolver.solidAnalysis', 'the structural analysis type', 'thermal', 'solver', e, absent=LookupError)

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
        film_coupling=_storedFilmCoupling(db),
        dense_collision_model=dense_collision_model,
        solid_analysis=solid_analysis,
        species_on=ModelsDB.isSpeciesModelOn(),
    )


def _storedFilmCoupling(db) -> str:
    """FF-0190: the film dialog's Standalone / Coupled card, '' when never stored."""
    path = '/models/filmModels/couplingMode'
    try:
        return (db.getValue(path) or '') if db.exists(path) else ''
    except Exception:
        return ''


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
                  film_coupling: Optional[str] = None,
                  dense_collision_model: Optional[str] = None,
                  solid_analysis: Optional[str] = None, species_on: Optional[bool] = None) -> SolverCommand:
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
        multiphase_model = mp_map.get(RegionDB.caseMultiphaseModel(), 'off')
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
        dpm_type = dpm_map.get(DPMModelManager.solverParticleType(), 'none')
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
        except Exception as e:
            dense_collision_model = _fallback('previewSolver.denseCollisionModel', 'the dense particle collision model', 'dem', 'solver', e)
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
            film_coupling=(_storedFilmCoupling(db) if film_coupling is None else film_coupling),
            dense_collision_model=dense_collision_model,
            solid_analysis=solid_analysis, species_on=(ModelsDB.isSpeciesModelOn() if species_on is None else species_on),  # GG-022: as findSolver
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


def useGaugePressureInPrgh() -> bool:
    from foamflow.openfoam.backend import get_backend, OpenFoamBackend
    if get_backend() == OpenFoamBackend.OPENFOAM_V13:
        return True
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.models_db import ModelsDB
    return not (GeneralDB.isCompressible() or ModelsDB.isEnergyModelOn())


def allRoundSolver() -> bool:
    return RegionDB.caseMultiphaseModel() in (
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


# ---------------------------------------------------------------------------
# STB-10: write-path fallbacks log and are recorded.
# Defined here, after every function, so no line above moves (register
# citations FF-0097 / FF-0130 name lines in usePrgh / is_structural_solid).
# ---------------------------------------------------------------------------
import logging  # noqa: E402

logger = logging.getLogger(__name__)

# Every read above that fails with a fault and falls back to a default is
# recorded here, keyed by site (latest wins), so a pre-launch check can tell
# the user that a solver or pressure choice came from a default rather than
# from the project. A key that an older project simply does not have (the
# `absent` exception type) is the normal default: logged at debug, not recorded.
_FALLBACKS: dict = {}


def _fallback(site: str, what: str, default, affects: str, exc: BaseException, absent=()):
    """Log why *what* could not be read, record a fault, and return *default* unchanged."""
    if absent and isinstance(exc, absent):
        logger.debug('%s is not stored; using %r', what, default, exc_info=exc)
        return default
    logger.warning('Could not read %s; using the default %r', what, default, exc_info=exc)
    _FALLBACKS[site] = {
        'site': site,
        'what': what,
        'default': default,
        'affects': affects,
        'error': f'{type(exc).__name__}: {exc}',
    }
    return default


def fallbackDiagnostics() -> list:
    """Fault fallbacks taken since the last clear, one per site (latest wins)."""
    return list(_FALLBACKS.values())


def clearFallbackDiagnostics() -> None:
    _FALLBACKS.clear()


# T8-S2 D10: the VoF models whose module is chosen by the phase count. v13 has a
# two-phase and a multiphase module for both the incompressible and the
# compressible VoF (applications/modules/{incompressible,compressible}VoF and
# {incompressible,compressible}MultiphaseVoF); twoPhaseMixture.C:176-177 takes
# phases[0] and phases[1] only, so a third phase must select the multiphase one.
VOF_MODELS_WITH_PHASE_LIST = (MultiphaseModel.VOLUME_OF_FLUID, MultiphaseModel.COMPRESSIBLE_VOF)


def vof_phase_count(rname: str) -> int:
    """Primary + secondary materials of a region: the phases its VoF case writes
    (phaseProperties `phases`, one alpha.<phase> each)."""
    return len(RegionDB.getSecondaryMaterials(rname)) + 1


# T8-S2 D7: usePrgh() reads the one pressure-formulation rule
# (v13/pressure_formulation.py), as do p.py and the adapters. REG_834b C6: the
# earlier body, overridden here and never called, is removed, so no second copy
# of the p / p_rgh decision (and of the ph_rgh promotion test) remains.


def usePrgh(rname=None) -> bool:
    """True when 0/p_rgh (MRMP: 0/<rname>/p_rgh, judged by findSolver(rname), that region's module) is
    written: v13 buoyancy.C:99-112 switches the buoyant formulation on exactly when 0/p_rgh exists."""
    try:
        from types import SimpleNamespace
        from foamflow.openfoam.v13 import pressure_formulation as pf
        cmd = findSolver() if rname is None else findSolver(rname)
        try:
            from foamflow.openfoam.v13.case_spec import CaseSpec
            spec = CaseSpec.from_db()
        except Exception as e:  # noqa: BLE001 - logged, then the stored leaf decides
            _fallback('usePrgh.buoyantPressureMode', 'the buoyant pressure mode', 'the gravity-based p / p_rgh choice', 'pressure field', e)
            spec = SimpleNamespace(buoyant_pressure_mode=pf.leaf_mode())
        return pf.solves_p_rgh(cmd=cmd, spec=spec)
    except Exception as e:  # noqa: BLE001 - same fallback as before
        return _fallback('usePrgh', 'whether the solver uses p or p_rgh', True, 'pressure field', e)


# ---- MRMP / FF-0841: the REGION solver command --------------------------------------------------------
# findSolver() is the case command (foamMultiRun in a multi-region case, the one module in a single-region
# case). findSolver(rname) is the command of one region: in a single-region case the case command; in a
# multi-region case the module foamMultiRun runs for that region (coredb/region_solver_rule.region_solver_module,
# regionSolvers.C:122-158) with the physics family of that module. A multiphase region is resolved through
# CapabilityRegistry.resolve on the region's own facts with is_multi_region=False, so every combination check
# (cavitation, DPM, combustion) judges the region. Appended so no register-cited line moves.
_MP_VALUES = {
    MultiphaseModel.OFF: 'off',
    MultiphaseModel.VOLUME_OF_FLUID: 'volumeOfFluid',
    MultiphaseModel.EULER_EULER: 'eulerEuler',
    MultiphaseModel.DRIFT_FLUX: 'driftFlux',
    MultiphaseModel.COMPRESSIBLE_VOF: 'compressibleVoF',
}

# The family of a single-phase / solid / film region module. 'solid' has no family in the registry: foamRun
# -solver solid is the command (solid.C:39 registers the module).
_REGION_MODULE_FAMILIES = {
    'fluid': 'compressible_single_phase',
    'multicomponentFluid': 'reacting_multicomponent_combustion',
    'XiFluid': 'premixed_combustion',
    'isothermalFilm': 'isothermal_film_standalone',
    'film': 'isothermal_film_standalone',
}


def _regionCavitation(db, rname) -> bool:
    xpath = (RegionDB.getXPath(rname)
             + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]/cavitation/model')
    if not db.exists(xpath):
        return False
    try:
        value = db.getValue(xpath)
    except Exception as e:
        value = _fallback(f'findSolver.cavitation[{rname}]', f'the cavitation model of region {rname!r}',
                          CavitationModel.NONE.value, 'solver', e)
    return value != CavitationModel.NONE.value


def _moduleCommand(module: str) -> SolverCommand:
    from foamflow.openfoam.capability_registry import CapabilityRegistry
    key = _REGION_MODULE_FAMILIES.get(module)
    family = CapabilityRegistry.instance().get_family(key) if key else None
    if family is None:
        return SolverCommand(executable='foamRun', solver_module=module, controldict_application='foamRun',
                             physics_family=module)
    return SolverCommand(executable='foamRun', solver_module=module,
                         controldict_application=family.controldict_application if family.executable == 'foamRun'
                         else 'foamRun', physics_family=key)


def _multiphaseRegionCommand(rname, module) -> SolverCommand:
    from dataclasses import replace as _replace
    from foamflow.openfoam.capability_registry import CapabilityRegistry
    from foamflow.coredb.combustion_model_db import CombustionModelDB
    db = CoreDB()
    dpm_type = {
        DPMParticleType.NONE: 'none', DPMParticleType.INERT: 'inert', DPMParticleType.DROPLET: 'droplet',
        DPMParticleType.COMBUSTING: 'combusting', DPMParticleType.DENSE: 'dense',
    }.get(DPMModelManager.solverParticleType(), 'none')
    model = RegionDB.getMultiphaseModel(rname, db)
    cmd = CapabilityRegistry.instance().resolve(
        is_multi_region=False,
        multiphase_model=_MP_VALUES.get(model, 'off'),
        num_phases=vof_phase_count(rname),
        cavitation=_regionCavitation(db, rname) if model in VOF_MODELS_WITH_PHASE_LIST else False,
        dpm_type=dpm_type,
        energy_on=ModelsDB.isEnergyModelOn(),
        compressible=RegionDB.isCompressibleVoFRegion(rname, db),
        is_transient=GeneralDB.isTimeTransient(),
        solver_algorithm='pressure_based',
        combustion_model=CombustionModelDB.getCombustionModel().value,
        film_model='off',  # the film runs in its own region
        dense_collision_model='dem',
        solid_analysis='thermal',  # structural analysis runs in a solid region
        species_on=ModelsDB.isSpeciesModelOn(),
    )
    if cmd.solver_module != module:  # the region rule is the one source of the module (a4)
        cmd = _replace(cmd, solver_module=module)
    return cmd


_findCaseSolver = findSolver


def findSolver(rname: Optional[str] = None) -> SolverCommand:  # noqa: F811 - MRMP: the region command
    """The case command (rname None, or a single-region case), else the command of region ``rname``."""
    if rname is None or not RegionDB.isMultiRegion():
        return _findCaseSolver()
    from foamflow.coredb.region_solver_rule import MULTIPHASE_REGION_MODULES, region_solver_module
    module = region_solver_module(rname)
    if module in MULTIPHASE_REGION_MODULES:
        return _multiphaseRegionCommand(rname, module)
    return _moduleCommand(module)


findSolver.__wrapped__ = _findCaseSolver


def _allRoundSolver(rname: Optional[str] = None) -> bool:
    """A multiphase model is on: in region ``rname``, or (None) in any region of the case."""
    if rname is None:
        return ModelsDB.anyMultiphaseRegion()
    return RegionDB.isMultiphaseRegion(rname)


def _isVoFMultiphase(rname: Optional[str] = None) -> bool:
    return findSolver(rname).physics_family == 'vof_multiphase'


_allRoundSolver.__wrapped__ = allRoundSolver
_isVoFMultiphase.__wrapped__ = is_vof_multiphase
allRoundSolver = _allRoundSolver
is_vof_multiphase = _isVoFMultiphase


# ---- FF-0886 (MRMP lane Z): cell-zone availability per region --------------------------------------------------
# A thermal multi-region film case routes to conjugate_heat_transfer, so the case predicate is_film_region_solver
# is false there and MRF was offered on the film region; flipping it true for every film case would hide MRF on
# the coupled fluid region too. The region's own module decides (regionSolvers.C:122-158): film / isothermalFilm
# hold no MRF zone list. A single-region case keeps the case predicate.
def is_film_region_module(rname=None) -> bool:
    if rname is None or not RegionDB.isMultiRegion():
        return is_film_region_solver()
    from foamflow.coredb.region_solver_rule import region_solver_module
    return region_solver_module(rname) in ('film', 'isothermalFilm')


# ---- FF-0769: structural solid regions -------------------------------------------------------------------------
# A solid region of a multi-region case may run solidDisplacement (regionSolvers.C:118,154-155;
# region_solver_rule.region_solver_module). Its command carries the solid_displacement family, so the region
# writers ask is_structural_solid(rname). With no region, or in a single-region case, the case command decides
# (unchanged). Appended so no register-cited line moves.
_REGION_MODULE_FAMILIES['solidDisplacement'] = 'solid_displacement'

_isStructuralCase = is_structural_solid


def is_structural_solid(rname: Optional[str] = None) -> bool:  # noqa: F811 - FF-0769: the region form
    """True if the case (rname None, or a single-region case) or region ``rname`` runs solidDisplacement."""
    if rname is None or not RegionDB.isMultiRegion():
        return _isStructuralCase()
    from foamflow.coredb.region_solver_rule import region_solver_module
    return region_solver_module(rname) == 'solidDisplacement'


is_structural_solid.__wrapped__ = _isStructuralCase
