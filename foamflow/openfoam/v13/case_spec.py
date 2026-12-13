# -*- coding: utf-8 -*-
from dataclasses import dataclass, field; from foamflow.openfoam.generation_report import writer_fault
from typing import List, Dict, Any

from foamflow.coredb.general_db import GeneralDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.turbulence_model_db import TurbulenceModelsDB, TurbulenceModel
from foamflow.openfoam.solver import findSolver
from foamflow.openfoam.v13.combustion_registry import emitted_combustion_type

@dataclass(eq=True, init=False)
class CaseSpec:
    """Specification describing an OpenFOAM v13 case configuration.

    Supports two construction patterns:
      1. ``CaseSpec.from_db()``   – reads the active CoreDB (production path)
      2. ``CaseSpec(db_instance)`` – shorthand that delegates to ``from_db()``;
         the DB instance must already be the active singleton.

    All other keyword-argument construction uses the dataclass defaults
    (used by unit tests and the ``from_db()`` factory itself).
    """

    # ── internal sentinel ───────────────────────────────────────────────
    _DB_INIT_DONE: bool = field(default=False, repr=False, compare=False)

    def __new__(cls, *args, **kwargs):
        """Intercept CaseSpec(db) and delegate to from_db()."""
        if (
            args
            and not kwargs
            and len(args) == 1
            and hasattr(args[0], 'getValue')
        ):
            # Return the fully-populated spec from the live DB.
            # Mark it so __init__ knows to skip re-initialization.
            result = cls.from_db()
            object.__setattr__(result, '_DB_INIT_DONE', True)
            return result
        return object.__new__(cls)

    def __init__(self, *args, **kwargs):
        """Skip dataclass init when __new__ already called from_db()."""
        if getattr(self, '_DB_INIT_DONE', False):
            # Already fully initialized by from_db() inside __new__.
            return
        # Delegate to the auto-generated dataclass __init__ via super().
        # We need to call it manually since we overrode __init__.
        # Extract positional/keyword args and set attributes directly.
        import dataclasses as _dc
        fields = {f.name: f for f in _dc.fields(type(self))}
        all_defaults = {
            f.name: (
                f.default_factory() if f.default_factory is not _dc.MISSING  # type: ignore[misc]
                else f.default
            )
            for f in _dc.fields(type(self))
            if f.name != '_DB_INIT_DONE'
        }
        # Map positional args to field names in order
        field_names = [f.name for f in _dc.fields(type(self)) if f.name != '_DB_INIT_DONE']
        pos_map = dict(zip(field_names, args))
        merged = {**all_defaults, **pos_map, **kwargs, '_DB_INIT_DONE': False}
        for name, val in merged.items():
            object.__setattr__(self, name, val)
    backend: str = "openfoam_foundation_v13"
    runtime_version: int = 13
    case_type: str = "single_region"  # "single_region" or "multi_region"
    regions: List[str] = field(default_factory=list)
    region_roles: Dict[str, str] = field(default_factory=dict)  # rname -> 'fluid' | 'solid' | 'film'
    executable: str = "foamRun"
    solver_module: str = "incompressibleFluid"
    physics_family: str = "incompressible_single_phase"
    time_mode: str = "steady"  # "steady" or "transient"
    compressible: bool = False
    energy_on: bool = False
    turbulence_model: str = "laminar"  # "laminar" | "RAS" | "LES"
    material_ids: Dict[str, str] = field(default_factory=dict)  # rname -> mid
    active_gui_models: Dict[str, Any] = field(default_factory=dict)

    # Cross-physics and solver fields for v13 adapters
    radiation_model: str = "none"
    species_on: bool = False
    species_by_region: Dict[str, List[str]] = field(default_factory=dict)
    user_scalars_by_region: Dict[str, List[str]] = field(default_factory=dict)
    multiphase_model: str = "off"
    phase_materials_by_region: Dict[str, List[str]] = field(default_factory=dict)
    dpm_type: str = "none"
    combustion_model: str = "none"
    film_model: str = "off"
    solid_analysis: str = "thermal"
    solver_algorithm: str = "pressure_based"

    region_solver_modules: Dict[str, str] = field(default_factory=dict)
    coupled_boundaries_by_region: Dict[str, List[str]] = field(default_factory=dict)
    solid_regions: List[str] = field(default_factory=list)
    fluid_regions: List[str] = field(default_factory=list)
    film_regions: List[str] = field(default_factory=list)

    # ── New v13 canonical field gates ───────────────────────────────────────
    # Pressure mode for buoyant multicomponent/fire cases
    buoyant_pressure_mode: str = "p"           # 'p' | 'p_rgh' | 'ph_rgh'
    # Combustion-specific
    fsd_model_enabled: bool = False            # FSD combustion model active
    # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
    # Xi premixed mixture category — gates the inhomogeneous fields (ft/fu/egr) and
    # the heheuPsiThermo mixture label.
    premixed_xi_mixture_type: str = "homogeneous"  # 'homogeneous' | 'inhomogeneous' | 'leanInhomogeneous' | 'inhomogeneousEGR'
    # Generic user-time (controlDict time-control), orthogonal to dynamic mesh.
    user_time_type: str = "real"               # 'real' | 'engine'
    # Euler-Euler model gates
    euler_kinetic_theory_enabled: bool = False # Theta.<phase> fields
    euler_mixture_turbulence: str = "none"     # 'mixtureKEpsilon' | 'none'
    euler_pbe_enabled: bool = False            # f.<phase>, fDefault.<phase>
    euler_iate_enabled: bool = False           # kappai.<phase>, kappaDefault.<phase>
    euler_phase_species_enabled: bool = False  # <species>.<phase>
    # Dynamic mesh
    dynamic_mesh_enabled: bool = False         # pointMotionU / pointMotionUx
    # VOF
    vof_tracer_enabled: bool = False           # tracer.<phase> for VOF tracer workflow
    # Phase/solid temperature
    solid_phase_temperature_enabled: bool = False  # T.<phase>
    # Scalar transport
    scalar_transport_tracers: List[str] = field(default_factory=list)  # ['tracer', 's', ...]

    @classmethod
    def from_db(cls) -> 'CaseSpec':
        db = CoreDBReader()
        regions = db.getRegions()
        case_type = "multi_region" if len(regions) > 1 else "single_region"
        
        region_roles = {}
        material_ids = {}
        film_region_name = ModelsDB.getFilmParams().get('filmRegionName', 'film')
        
        for rname in regions:
            reg = db.getRegionProperties(rname)
            material_ids[rname] = reg.mid
            # T8-S1 (D3): film identity first, then solid, else fluid -- the
            # shared rule (coredb/region_solver_rule.py) regionSolvers reads;
            # isothermalFilm reads constant/<r>/g and 0/<r>/delta MUST_READ
            # (isothermalFilm.C:307,378), so a film region is never a solid.
            from foamflow.coredb.region_solver_rule import region_role
            region_roles[rname] = region_role(rname, db)

        solver = findSolver()
        executable = solver.executable if solver else "foamRun"
        solver_module = solver.solver_module if solver else "incompressibleFluid"
        physics_family = solver.physics_family if solver else "incompressible_single_phase"

        time_mode = "transient" if GeneralDB.isTimeTransient() else "steady"
        compressible = GeneralDB.isCompressible()
        energy_on = ModelsDB.isEnergyModelOn()

        # Determine turbulence model
        t_model = TurbulenceModelsDB.getModel()
        if t_model in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR):
            turbulence_model = "laminar"
        else:
            turbulence_model = TurbulenceModelsDB.getModelKey() or "laminar"

        # Gather active gui models
        from foamflow.base.model.DPM_model import DPMModelManager
        from foamflow.coredb.combustion_model_db import CombustionModelDB
        
        active_gui_models = {
            "multiphase": ModelsDB.anyMultiphaseRegion(),
            "multiphase_type": _caseMultiphaseModel().value,
            "dpm": DPMModelManager.isModelOn(),
            "radiation": ModelsDB.isRadiationModelOn(),
            "combustion": CombustionModelDB.isCombustionModelOn(),
            "film": ModelsDB.isFilmModelOn(),
        }

        # Query new Sprint 2 fields
        radiation_model = ModelsDB.getRadiationModel().value
        species_on = ModelsDB.isSpeciesModelOn()

        from foamflow.coredb.material_db import MaterialDB
        from foamflow.base.material.material import MaterialType
        from foamflow.coredb.region_db import RegionDB
        from foamflow.coredb.coredb import CoreDB
        
        core_db = CoreDB()

        species_by_region = {}
        for rname in regions:
            mid = material_ids.get(rname)
            if mid and MaterialDB.getType(mid) == MaterialType.MIXTURE:
                species_by_region[rname] = list(MaterialDB.getSpecies(mid).values())
            else:
                species_by_region[rname] = []

        user_scalars_by_region = {}
        for rname in regions:
            from foamflow.openfoam.system.scalar_transport import written_scalars  # FA-RP4-1
            scalars = written_scalars(core_db, rname)
            user_scalars_by_region[rname] = [name for _, name in scalars]

        multiphase_model = _caseMultiphaseModel().value

        phase_materials_by_region = {}
        for rname in regions:
            mid = material_ids.get(rname)
            sec_mids = RegionDB.getSecondaryMaterials(rname)
            all_mids = []
            if mid:
                all_mids.append(mid)
            all_mids.extend(sec_mids)
            phase_materials_by_region[rname] = [MaterialDB.getOpenfoamName(m) for m in all_mids]

        from foamflow.base.model.model import DPMParticleType
        dpm_map = {
            DPMParticleType.NONE: 'none',
            DPMParticleType.INERT: 'inert',
            DPMParticleType.DROPLET: 'droplet',
            DPMParticleType.COMBUSTING: 'combusting',
            DPMParticleType.DENSE: 'dense',
        }
        dpm_type = dpm_map.get(DPMModelManager.solverParticleType(), 'none')

        combustion_model = CombustionModelDB.getCombustionModel().value
        film_model = ModelsDB.getFilmModel().value
        
        solid_analysis = core_db.getValue('/models/structuralModels/analysisType') or 'thermal'
        solver_algorithm = core_db.getValue('/general/solverAlgorithm') or 'pressure_based'

        region_solver_modules = {}
        for rname in regions:
            # T8-S1 (D2): the module controlDict regionSolvers writes, from the
            # shared rule (coredb/region_solver_rule.py; FA-A46-2 film module,
            # multicomponentFluid iff the region's own material is a mixture).
            from foamflow.coredb.region_solver_rule import region_solver_module
            region_solver_modules[rname] = region_solver_module(rname, db)
            # (one reader for every site; see coredb/region_solver_rule.py)
            pass

        solid_regions = [r for r, role in region_roles.items() if role == 'solid']
        fluid_regions = [r for r, role in region_roles.items() if role == 'fluid']
        film_regions = [r for r, role in region_roles.items() if role == 'film']

        coupled_boundaries_by_region = {}
        from foamflow.coredb.boundary_db import BoundaryType, BoundaryDB, InterfaceMode
        for rname in regions:
            coupled = []
            for bcid, bcname, ptype in db.getBoundaryConditions(rname):
                try:
                    bt = BoundaryType(ptype)
                    if bt == BoundaryType.THERMO_COUPLED_WALL:
                        coupled.append(bcname)
                    elif bt == BoundaryType.INTERFACE:
                        xpath = BoundaryDB.getXPathByName(rname, bcname)
                        spec = db.getValue(xpath + '/interface/mode')
                        if spec == InterfaceMode.REGION_INTERFACE.value:
                            coupled.append(bcname)
                except Exception as exc:
                    writer_fault('case_spec.from_db', exc)
            coupled_boundaries_by_region[rname] = coupled

        return cls(
            case_type=case_type,
            regions=regions,
            region_roles=region_roles,
            executable=executable,
            solver_module=solver_module,
            physics_family=physics_family,
            time_mode=time_mode,
            compressible=compressible,
            energy_on=energy_on,
            turbulence_model=turbulence_model,
            material_ids=material_ids,
            active_gui_models=active_gui_models,
            radiation_model=radiation_model,
            species_on=species_on,
            species_by_region=species_by_region,
            user_scalars_by_region=user_scalars_by_region,
            multiphase_model=multiphase_model,
            phase_materials_by_region=phase_materials_by_region,
            dpm_type=dpm_type,
            combustion_model=combustion_model,
            film_model=film_model,
            solid_analysis=solid_analysis,
            solver_algorithm=solver_algorithm,
            region_solver_modules=region_solver_modules,
            coupled_boundaries_by_region=coupled_boundaries_by_region,
            solid_regions=solid_regions,
            fluid_regions=fluid_regions,
            film_regions=film_regions,
            # New v13 canonical field gates
            buoyant_pressure_mode=_buoyant_pressure_mode_with_toggle(core_db, combustion_model, dpm_type),
            fsd_model_enabled=_get_fsd_model_enabled(core_db, combustion_model),
            # T9-R2: the legacy xiProfile setting was removed here; lines kept so register citations still land.
            premixed_xi_mixture_type=_get_premixed_xi_mixture_type(core_db, combustion_model),
            user_time_type=_get_user_time_type(core_db),
            euler_kinetic_theory_enabled=_get_euler_kinetic_theory(core_db),
            euler_mixture_turbulence=_get_euler_mixture_turbulence(core_db, turbulence_model),
            euler_pbe_enabled=_get_euler_pbe_enabled(core_db),
            euler_iate_enabled=_get_euler_iate_enabled(core_db),
            euler_phase_species_enabled=_get_euler_phase_species(core_db),
            dynamic_mesh_enabled=_get_dynamic_mesh_enabled(core_db),
            vof_tracer_enabled=_get_vof_tracer_enabled(core_db),
            solid_phase_temperature_enabled=_get_solid_phase_temperature(core_db, physics_family),
            scalar_transport_tracers=_get_scalar_transport_tracers(core_db, regions),
        )


# ─────────────────────────────────────────────────────────────────────────────
# Helper functions for new CaseSpec fields
# ─────────────────────────────────────────────────────────────────────────────

def _get_buoyant_pressure_mode(db, combustion_model: str, dpm_type: str) -> str:
    """Determine whether to use p, p_rgh, or ph_rgh as pressure field.

    FF-0097. A `p_rgh` case whose outlets carry the total-hydrostatic form is
    resolved to `ph_rgh`, because that boundary condition reads the ph_rgh
    field and v13 aborts at the first pressure corrector without it. This is
    what writes `0/ph_rgh`: the manifest entry for that field is gated on
    `spec.buoyant_pressure_mode == "ph_rgh"`, and the multicomponentFluid
    adapter keys its field list off the same attribute.

    The promotion is confined to this resolution and does not touch the stored
    `/models/pressureMode`, which is still the user's answer and is still what
    the General page shows. Every other consumer of the attribute tests
    `in ('p_rgh', 'ph_rgh')` -- `p.py:107,415,466`, `adapters/fluid.py:78`,
    `adapters/multicomponent_fluid.py:215`, `solver.py:267` -- so promoting
    within that pair changes nothing for any of them; the two that read the
    value itself are the two that need ph_rgh.
    """
    try:
        mode = db.getValue('/models/pressureMode')
        if mode in ('p_rgh', 'ph_rgh'):
            if mode == 'p_rgh':
                from foamflow.openfoam.v13.hydrostatic_pressure import (
                    totalHydrostaticOutletExists)
                if totalHydrostaticOutletExists(db):
                    return 'ph_rgh'
            return mode
    except Exception as exc:
        writer_fault('case_spec._get_buoyant_pressure_mode', exc)
    # Default: buoyant/fire DPM cases use ph_rgh
    if dpm_type in ('inert', 'droplet', 'combusting') and combustion_model not in ('none', 'off', 'premixed'):
        return 'ph_rgh'
    return 'p'


def _get_fsd_model_enabled(db, combustion_model: str) -> bool:
    """Return True if the FSD combustion model is selected.

    FF-0076. This compared the STORED value against ('FSD',
    'FlameSurfaceDensity'), which are the v13 type names -- the database holds
    the token the dialog stored (`fsd`), and neither needle is a value the
    combustion enum can hold. So the guard was false for every FSD case a user
    can create, `0/FSDomega` was never written, and v13 stopped on a MUST_READ
    field the product has a writer for.

    What the dialog stores is deliberately unchanged: `combustion_properties`
    and the schema both expect the lowercase form, and changing it would break
    the writer that works. The comparison instead resolves through the same
    registry the writer emits with (`emitted_combustion_type`), so the two
    consumers cannot disagree again after a rename.

    `combustion_model` is the caller's enum-validated key -- the identical
    expression `CombustionProperties.build` starts from -- and `db` is read only
    if the caller had none.
    """
    key = combustion_model
    if not key:
        try:
            key = db.getValue('/models/combustionModels/model')
        except Exception as exc:
            writer_fault('case_spec._get_fsd_model_enabled', exc); return False
    return emitted_combustion_type(key) == 'FSD'

#
#
#
# T9-R2: the legacy xiProfile reader was removed here; lines kept so register citations still land.
#
#
#
#
#
#
#
#
#
#
def _get_premixed_xi_mixture_type(db, combustion_model: str) -> str:
    """Return premixed-Xi mixture category (drives inhomogeneous fields + thermo).

    homogeneous | inhomogeneous | leanInhomogeneous | inhomogeneousEGR.
    """
    if combustion_model != 'premixed':
        return 'homogeneous'
    try:
        mt = db.getValue('/models/premixedXi/mixtureType')
        if mt in ('inhomogeneous', 'leanInhomogeneous', 'inhomogeneousEGR'):
            return mt
    except Exception as exc:
        writer_fault('case_spec._get_premixed_xi_mixture_type', exc)
    return 'homogeneous'


def _get_user_time_type(db) -> str:
    """Generic user-time (controlDict time-control): 'real' | 'engine'."""
    try:
        ut = db.getValue('/runCalculation/runConditions/userTime/type')
        if ut in ('real', 'engine'):
            return ut
    except Exception as exc:
        writer_fault('case_spec._get_user_time_type', exc)
    return 'real'


def _get_euler_kinetic_theory(db) -> bool:
    """Return True if Euler kinetic-theory model is active.

    Active either via the global toggle or whenever any region carries a
    dispersed granular phase (gas-solid fluidised bed), which drives the
    ``Theta.<phase>`` granular-temperature fields.
    """
    try:
        from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
        for rname in db.getRegions():
            if GranularPhaseConfig.hasKineticTheoryPhase(rname):  # FA-A19-3: Theta is kinetic theory only
                return True
    except Exception as exc:
        writer_fault('case_spec._get_euler_kinetic_theory', exc); return False
    return False


def _get_euler_mixture_turbulence(db, turbulence_model: str) -> str:
    """Return Euler mixture turbulence model key."""
    if turbulence_model == 'mixtureKEpsilon':
        return 'mixtureKEpsilon'
    return 'none'


def _get_euler_pbe_enabled(db) -> bool:
    """Return True if population balance is enabled in any region (MRMP: per region, euler_pbe_by_region)."""
    try:
        from foamflow.coredb.region_db import RegionDB
        return any(RegionDB.isPopulationBalanceOn(r, db) for r in db.getRegions())
    except Exception as exc:
        writer_fault('case_spec._get_euler_pbe_enabled', exc); return False


def _get_euler_iate_enabled(db) -> bool:
    """Return True if any Euler pair uses the IATE diameter model."""
    try:
        from foamflow.coredb.region_db import RegionDB
        return any(RegionDB.eulerIATEPhases(rname) for rname in db.getRegions())
    except Exception as exc:
        writer_fault('case_spec._get_euler_iate_enabled', exc); return False


def _get_euler_phase_species(db) -> bool:
    """Return True if Euler phase species (evaporation/dissolution) are active:
    any Euler phase material that is a mixture carries <specie>.<phase> fields."""
    try:
        from foamflow.coredb.region_db import RegionDB  # MRMP: judged per Euler-Euler region
        if not any(RegionDB.isEulerEulerRegion(r, db) for r in db.getRegions()):
            return False
        from foamflow.coredb.region_db import RegionDB
        from foamflow.coredb.material_db import MaterialDB, MaterialType
        for rname in [r for r in db.getRegions() if RegionDB.isEulerEulerRegion(r, db)]:
            primary = RegionDB.getMaterial(rname)
            for mid in [primary] + list(RegionDB.getSecondaryMaterials(rname)):
                if MaterialDB.getType(mid) == MaterialType.MIXTURE:
                    return True
        return False
    except Exception as exc:
        writer_fault('case_spec._get_euler_phase_species', exc); return False


def _get_dynamic_mesh_enabled(db) -> bool:
    """Return True if dynamic mesh is active."""
    try:
        from foamflow.services.dynamic_mesh.dynamic_mesh_service import DynamicMeshService
        return DynamicMeshService().hasMotionForRegion('')
    except Exception as exc:
        writer_fault('case_spec._get_dynamic_mesh_enabled', exc); return False


def _get_vof_tracer_enabled(db) -> bool:
    """Return True if VOF tracer transport is active.

    FF-0836: no schema element, control or operation sets a VOF tracer flag, so the leaf is
    normally absent; an absent leaf is "off", not a writer fault."""
    try:
        xpath = '/models/multiphase/tracerEnabled'
        return db.exists(xpath) and db.getValue(xpath) == 'true'
    except Exception as exc:
        writer_fault('case_spec._get_vof_tracer_enabled', exc); return False


def _get_solid_phase_temperature(db, physics_family: str) -> bool:
    """Return True if porous non-LTE solid-matrix temperature is active.

    When True, adapters for fluid, single_phase_with_energy, and CHT families
    will write a ``T.solid`` initial field alongside the fluid ``T`` field.

    Physics context
    ---------------
    OpenFOAM v13 porous zones support a non-local-thermal-equilibrium (non-LTE)
    model where the solid matrix has its own temperature equation.  The solid
    temperature field is named ``T.solid`` (fixed OF v13 convention; the string
    ``"solid"`` is centralised in ``foamflow.openfoam.v13.field_conventions``).
    Reference: ``tutorials/fluid/blockedChannel/0/T.solid``

    GUI location (target — future sprint)
    -------------------------------------
    Setup → Cell Zones → Porous Zone dialog → Thermal tab
    Checkbox: "Enable solid-phase temperature (porous non-LTE model)"

    Parameters
    ----------
    physics_family : str
        Accepted for future specialisation (e.g. restrict to porous-capable
        families only).  Not used in the current implementation.
    """
    return False


def _get_scalar_transport_tracers(db, regions) -> list:
    """Return list of user-defined scalar names that require 0/ initial fields.

    All user-defined scalar names from the CoreDB are collected unconditionally.
    The writer / adapter layer decides which names have active writers.

    No name-based filtering is performed here — hardcoding workflow-specific
    names (e.g. ``'flueGas'``) in this data-retrieval function would couple
    authoring policy to field discovery, which belongs in the adapter layer.

    Notes
    -----
    * ``flueGas`` — a valid OF v13 passive scalar (tutorials/fluid/stackPlume)
      but deliberately ``deferred`` in the field manifest.  It is handled as a
      generic UDS; no dedicated writer exists yet.  Its presence in the DB will
      populate this list, but the adapter will skip it if no writer is wired.
    """
    tracers = []
    try:
        for region in regions:
            from foamflow.openfoam.system.scalar_transport import written_scalars  # FA-RP4-1
            scalars = written_scalars(db, region)
            for sid, name in scalars:
                if name not in tracers:
                    tracers.append(name)
    except Exception as exc:
        writer_fault('case_spec._get_scalar_transport_tracers', exc)
    return tracers

def _buoyant_pressure_mode_with_toggle(db, combustion_model: str, dpm_type: str) -> str:
    """WB-125: a ticked General > buoyancyForce toggle keeps plain p.

    /models/pressureMode defaults to "p", so it cannot say whether plain p was
    chosen; the toggle can. v13 multicomponentFluid/aachenBomb,
    simplifiedSiwek and verticalChannel run a droplet/combusting cloud with a
    combustion model on plain p plus the buoyancyForce fvModel, so the toggle
    outranks the DPM default of _get_buoyant_pressure_mode. An explicit
    p_rgh/ph_rgh choice still wins. (Defined last so no cited line moves.)
    """
    mode = _get_buoyant_pressure_mode(db, combustion_model, dpm_type)
    if mode == 'ph_rgh':
        try:
            from foamflow.coredb.models_db import ModelsDB
            if (db.getValue('/models/pressureMode') not in ('p_rgh', 'ph_rgh')
                    and ModelsDB.isBuoyancyForceOn(db)):
                return 'p'
        except Exception as exc:
            __import__('logging').getLogger(__name__).debug('buoyancy probe failed, keeping mode: %s', exc)
    return mode


# ---- MRMP / FF-0841: per-region multiphase facts -------------------------------------------------------
# The multiphase model is stored per region (regions/region/multiphase). CaseSpec carries it per region for the
# region writers: multiphase_model_by_region {region: model value}, solver_family_by_region {region: stored
# solver family}, compressible_by_region {region: the region's module solves a compressible thermo},
# euler_pbe_by_region and euler_phase_species_by_region. `multiphase_model` stays the single-region family's
# value. Plain attributes set after construction (not dataclass fields) so no register-cited line moves.

#: The region modules that build a compressible (fluidThermo) thermo: compressibleVoF.C / compressibleMultiphaseVoF.C
#: (two-phase / multiphase fluid thermo), fluid / multicomponentFluid / XiFluid (isothermalFluid.C:93
#: fluidThermo), multiphaseEuler (phaseSystem of rhoThermo phases).
COMPRESSIBLE_REGION_MODULES = frozenset({'compressibleVoF', 'compressibleMultiphaseVoF', 'fluid',
                                         'multicomponentFluid', 'XiFluid', 'multiphaseEuler'})

_PER_REGION_ATTRS = ('multiphase_model_by_region', 'solver_family_by_region', 'compressible_by_region',
                     'euler_pbe_by_region', 'euler_phase_species_by_region')


def _euler_phase_species_in(db, rname) -> bool:
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.material_db import MaterialDB, MaterialType
    if not RegionDB.isEulerEulerRegion(rname, db):
        return False
    primary = RegionDB.getMaterial(rname)
    return any(MaterialDB.getType(mid) == MaterialType.MIXTURE
               for mid in [primary] + list(RegionDB.getSecondaryMaterials(rname)))


def per_region_multiphase(db, regions, region_solver_modules) -> dict:
    """The per-region multiphase maps of a CaseSpec (see the block comment above)."""
    from foamflow.coredb.region_db import RegionDB
    out = {name: {} for name in _PER_REGION_ATTRS}
    for rname in regions:
        try:
            out['multiphase_model_by_region'][rname] = RegionDB.getMultiphaseModel(rname, db).value
            out['solver_family_by_region'][rname] = RegionDB.getSolverFamily(rname, db)
            out['compressible_by_region'][rname] = region_solver_modules.get(rname) in COMPRESSIBLE_REGION_MODULES
            out['euler_pbe_by_region'][rname] = (RegionDB.isEulerEulerRegion(rname, db)
                                                 and RegionDB.isPopulationBalanceOn(rname, db))
            out['euler_phase_species_by_region'][rname] = _euler_phase_species_in(db, rname)
        except Exception as exc:  # noqa: BLE001 - reported like the other case_spec gates
            writer_fault(f'case_spec.per_region_multiphase[{rname}]', exc)
    return out


_caseSpecInitWithoutRegions = CaseSpec.__init__
_caseSpecFromDBWithoutRegions = CaseSpec.from_db.__func__


def _caseSpecInit(self, *args, **kwargs):
    _caseSpecInitWithoutRegions(self, *args, **kwargs)
    for name in _PER_REGION_ATTRS:
        if not isinstance(getattr(self, name, None), dict):
            object.__setattr__(self, name, {})


def _caseSpecFromDB(cls):
    spec = _caseSpecFromDBWithoutRegions(cls)
    from foamflow.coredb.coredb import CoreDB
    maps = per_region_multiphase(CoreDB(), spec.regions, spec.region_solver_modules)
    for name, value in maps.items():
        object.__setattr__(spec, name, value)
    return spec


_caseSpecInit.__wrapped__ = _caseSpecInitWithoutRegions
_caseSpecFromDB.__wrapped__ = _caseSpecFromDBWithoutRegions
CaseSpec.__init__ = _caseSpecInit
CaseSpec.from_db = classmethod(_caseSpecFromDB)


def _caseMultiphaseModel():
    """MRMP lane Z: the case-level model (RegionDB.caseMultiphaseModel); the per-region maps carry each region's."""
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.caseMultiphaseModel()
