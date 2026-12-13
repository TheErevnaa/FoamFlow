# -*- coding: utf-8 -*-
"""T8-S1: what a region is and which OpenFOAM-13 solver module runs it.

One rule, read by every site that used to decide it on its own (T8-RS D1, D2,
D3; _logs/T8_RS/WRITERS_AGREE.md):

* system/controlDict regionSolvers      (system/control_dict.py)
* the foamMultiRun label                (capability_registry.format_solver_command)
* CaseSpec.region_roles / region_solver_modules (v13/case_spec.py)
* the CHT region adapter                (v13/adapters/conjugate_heat_transfer.py),
  chosen FROM the module, never re-derived
* constant/<r>/physicalProperties       (constant/physical_properties.py)
* 0/<r>/<specie>                        (v13/adapters/cross_physics.species_field_objects)

OpenFOAM-13 (tag 20260212) facts behind it:

* foamMultiRun builds every region from the module named for it in
  regionSolvers; nothing ties the modules of two regions together
  (applications/solvers/foamMultiRun/regionSolvers/regionSolvers.C:36-46).
* Each module builds its thermo from its own region mesh, so the mixture is
  per region (multicomponentFluid.C:49, isothermalFluid.C:93, basicThermo.C:310).
  There is no case-wide species switch.
* fluid and multicomponentFluid regions couple through coupledTemperature,
  which reads only the base thermophysicalTransportModel of each side
  (coupledTemperatureFvPatchScalarField.C:44-48,70-78): any pairing of the two,
  directly or through a solid, is valid. No pairing is refused.
* Every thermo fluid module of a CHT case constructs a fluidThermo
  (isothermalFluid.C:93) and solves energy (fluid.C:56); a CHT fluid region is
  therefore never an incompressibleFluid region, whatever the energy switch
  says (the GUI turns energy on for every multi-region mesh:
  commands/mesh/window_steps_vf4.py:185-198, commands/models/energy.py:43).
* isothermalFilm / film read constant/<r>/g and 0/<r>/delta MUST_READ
  (isothermalFilm.C:307,378); the film thermo comes from the film settings
  (constant/film_physical_properties.py, ModelsDB.getFilmMaterial), never from
  the region's material, so the film identity wins over the material phase.
"""
from __future__ import annotations

ROLE_FILM = 'film'
ROLE_SOLID = 'solid'
ROLE_FLUID = 'fluid'


def _db(db=None):
    if db is not None:
        return db
    from foamflow.coredb.coredb_reader import CoreDBReader
    return CoreDBReader()


def film_region_name(db=None):
    """The film region's name when the film model is on, else None."""
    from foamflow.coredb.models_db import ModelsDB
    if not ModelsDB.isFilmModelOn():
        return None
    return ModelsDB.getFilmParams().get('filmRegionName', 'film')


def region_role(rname, db=None) -> str:
    """'film' | 'solid' | 'fluid'. The film identity is checked first, the
    same order regionSolvers has always used (D3)."""
    if rname == film_region_name(db):
        return ROLE_FILM
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    mid = RegionDB.getMaterial(rname)
    if mid and not MaterialDB.isFluid(mid):  # the material phase (CoreDBReader Region.isSolid)
        return ROLE_SOLID
    return ROLE_FLUID


def region_mixture_material(rname):
    """The region's OWN material id when it is a mixture, else None."""
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    mid = RegionDB.getMaterial(rname)
    if mid and MaterialDB.getType(mid) == MaterialType.MIXTURE:
        return mid
    return None


def is_premixed_xi_case() -> bool:
    """The premixed (XiFluid) combustion workflow is chosen."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    return SpeciesCombustionModelDB.getWorkflowType() == 'premixedXi'


def is_multicomponent_region(rname, db=None) -> bool:
    """D1: a fluid region is multi-species iff species transport is on AND its
    own material is a mixture. A plain-fluid region next to a mixture region
    runs `fluid` with its own pure thermo and no specie fields."""
    from foamflow.coredb.models_db import ModelsDB
    if region_role(rname, db) != ROLE_FLUID:
        return False
    return ModelsDB.isSpeciesModelOn() and region_mixture_material(rname) is not None


def region_solver_module(rname, db=None) -> str:
    """D2: the v13 module foamMultiRun runs for the region."""
    from foamflow.coredb.models_db import ModelsDB
    role = region_role(rname, db)
    if role == ROLE_FILM:
        return ModelsDB.filmRegionSolverModule()  # FA-A46-2
    if role == ROLE_SOLID:
        return 'solid'
    if is_premixed_xi_case():
        # SP-005: premixedXi writes the XiFluid thermo (heheuPsiThermo,
        # constant/physical_properties.py) into every fluid region; only XiFluid
        # constructs it (psiuMulticomponentThermo, XiFluid.C:49), and XiFluid
        # registers as a solver module (XiFluid.C:37) that foamMultiRun can run
        # in a region (regionSolvers.C:154 solver::New).
        return 'XiFluid'
    return 'multicomponentFluid' if is_multicomponent_region(rname, db) else 'fluid'


def region_solver_modules(regions=None, db=None) -> dict:
    """{region: module} for every region of the case (or the ones given)."""
    db = _db(db)
    if regions is None:
        regions = db.getRegions()
    return {r: region_solver_module(r, db) for r in regions}


def module_role(module: str) -> str:
    """The region kind a module implies (for readers that hold only the module)."""
    return {'solid': ROLE_SOLID, 'isothermalFilm': ROLE_FILM, 'film': ROLE_FILM}.get(module, ROLE_FLUID)


def species_off_mixture_refusals(db=None) -> list:
    """SP-011: refuse a region whose material is a mixture while species
    transport is off (a DB / API / old-project state: the Species switch
    already refuses to turn off while a mixture is a region's material,
    coredb/region_db.py SpecieModelObserver). Such a region writes a
    multicomponent thermo with no specie fields, and v13 then reads
    0/<r>/Ydefault MUST_READ (multicomponentThermo.C:140-157).

    One message per region; empty when generation may proceed."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.models_db import ModelsDB
    if ModelsDB.isSpeciesModelOn():  # MRMP / FF-0841: multiphase judged per region below
        # a multiphase region writes per-phase thermo (phaseProperties), not
        # the single-phase physicalProperties this refusal is about
        return []
    out = []
    for rname in _db(db).getRegions():
        if region_role(rname, db) != ROLE_FLUID or _is_multiphase_region(rname, db):
            continue
        mid = region_mixture_material(rname)
        if mid is None:
            continue
        label = f'"{rname}"' if rname else 'the default region'
        out.append(
            f'Species transport is off, but region {label} has the mixture material '
            f'"{MaterialDB.getName(mid)}". OpenFOAM-13 reads a mixture region\'s mass '
            f'fractions (0/<region>/<specie> or Ydefault, multicomponentThermo.C:140-157), '
            f'and FoamFlow writes them only while species transport is on. '
            f'Assign a plain (single-component) material to the region, or turn '
            f'species transport on.')
    return out


# ---- MRMP / FF-0841, FF-H1475: the multiphase region modules ------------------------------------------
# foamMultiRun builds every region from the module regionSolvers names for it (regionSolvers.C:122-158), so a
# multiphase region runs its own multiphase module next to fluid / solid / film regions. The facts below are
# what the save rules, the region dialog and Generate read about a module; every row cites OpenFOAM-13
# (tag 20260212) applications/modules/<module>/. Appended so no register-cited line moves.
from collections import namedtuple  # noqa: E402

#: solves_energy: the module solves an energy equation (its thermophysicalPredictor is not empty).
#: couples_thermally: the module registers the object coupledTemperature looks up in its region
#:   (``lookupType<thermophysicalTransportModel>()``, src/ThermophysicalTransportModels/
#:   coupledThermophysicalTransportModels/coupledTemperature/coupledTemperatureFvPatchScalarField.C:44-46,
#:   70-72, 88-90), or the phaseSystem multiphaseCoupledTemperature looks up (multiphaseEuler/
#:   thermophysicalTransportModels/derivedFvPatchFields/multiphaseCoupledTemperature/
#:   multiphaseCoupledTemperatureFvPatchScalarField.C:45-46, 51-86, 104-124).
#: vof_solver: the module derives from VoFSolver, whose maxDeltaT reads maxAlphaCo from the ROOT controlDict
#:   with lookup, no default (VoFSolver/VoFSolver.C:183-196).
ModuleFacts = namedtuple('ModuleFacts', 'solves_energy couples_thermally vof_solver citation')

MODULE_FACTS = {
    'fluid': ModuleFacts(True, True, False,
                         'fluid.C:36 registers; fluid/thermophysicalPredictor.C:32 energy; '
                         'fluid.H:78 thermophysicalTransport'),
    'multicomponentFluid': ModuleFacts(True, True, False,
                                       'multicomponentFluid.C:37 registers; multicomponentFluid/'
                                       'thermophysicalPredictor.C:31 energy; multicomponentFluid.H:101 '
                                       'thermophysicalTransport'),
    'XiFluid': ModuleFacts(True, True, False,
                           'XiFluid.C:37 registers; XiFluid/thermophysicalPredictor.C:335 energy; XiFluid.H:174 '
                           'thermophysicalTransport'),
    'shockFluid': ModuleFacts(True, True, False,
                              'shockFluid.C:43 registers; shockFluid/thermophysicalPredictor.C:33 energy; '
                              'shockFluid.H:117 thermophysicalTransport'),
    'isothermalFluid': ModuleFacts(False, False, False,
                                   'isothermalFluid.C:43 registers; isothermalFluid.C:353-356 '
                                   'thermophysicalPredictor only corrects the thermo; isothermalFluid.H has no '
                                   'thermophysicalTransport'),
    'incompressibleFluid': ModuleFacts(False, False, False,
                                       'incompressibleFluid.C:38 registers; incompressibleFluid.C:216-217 '
                                       'thermophysicalPredictor {}'),
    'incompressibleDenseParticleFluid': ModuleFacts(False, False, False,
                                                    'incompressibleDenseParticleFluid.C:40 registers; '
                                                    'incompressibleDenseParticleFluid.C:358-359 '
                                                    'thermophysicalPredictor {}'),
    'incompressibleVoF': ModuleFacts(False, False, True,
                                     'incompressibleVoF.C:39 registers; incompressibleVoF.C:159-160 '
                                     'thermophysicalPredictor {}; incompressibleVoF.H:78 twoPhaseVoFSolver -> '
                                     'twoPhaseSolver.H:74 VoFSolver'),
    'incompressibleMultiphaseVoF': ModuleFacts(False, False, True,
                                               'incompressibleMultiphaseVoF.C:38 registers; '
                                               'incompressibleMultiphaseVoF.C:162-163 thermophysicalPredictor {}; '
                                               'incompressibleMultiphaseVoF.H:71 multiphaseVoFSolver -> '
                                               'multiphaseVoFSolver.H:68 VoFSolver'),
    'compressibleVoF': ModuleFacts(True, True, True,
                                   'compressibleVoF.C:39 registers; compressibleVoF/thermophysicalPredictor.C:35 '
                                   'energy; compressibleVoF.H:131 thermophysicalTransport '
                                   '(compressibleInterPhaseThermophysicalTransportModel, built compressibleVoF.C:124); '
                                   'compressibleVoF.H:79 twoPhaseVoFSolver -> VoFSolver'),
    'compressibleMultiphaseVoF': ModuleFacts(True, False, True,
                                             'compressibleMultiphaseVoF.C:39 registers; compressibleMultiphaseVoF/'
                                             'thermophysicalPredictor.C:35 energy, but compressibleMultiphaseVoF.H '
                                             'registers no thermophysicalTransport and no phaseSystem; '
                                             'compressibleMultiphaseVoF.H:72 multiphaseVoFSolver -> VoFSolver'),
    'incompressibleDriftFlux': ModuleFacts(False, False, True,
                                           'incompressibleDriftFlux.C:41 registers; incompressibleDriftFlux.C:242-243 '
                                           'thermophysicalPredictor {}; incompressibleDriftFlux.H:77 '
                                           'twoPhaseSolver -> VoFSolver'),
    'multiphaseEuler': ModuleFacts(True, True, False,
                                   'multiphaseEuler.C:41 registers; multiphaseEuler/thermophysicalPredictor.C:125 '
                                   'energy; couples through multiphaseCoupledTemperature (phaseSystem lookup, '
                                   'multiphaseCoupledTemperatureFvPatchScalarField.C:45-46)'),
    'solid': ModuleFacts(True, True, False,
                         'solid.C:39 registers; solid.C:169 thermophysicalPredictor energy; solid.H:78 '
                         'thermophysicalTransport (solidThermophysicalTransportModel)'),
    'solidDisplacement': ModuleFacts(True, True, False,
                                     'solidDisplacement.C:41 registers; solidDisplacement.C:169-173 energy only '
                                     'with thermalStress (solid::thermophysicalPredictor); solidDisplacement.H:59 '
                                     'derives from solid (solid.H:78 thermophysicalTransport)'),
    'film': ModuleFacts(True, True, False,
                        'film.C:36 registers; film/thermophysicalPredictor.C:32 energy; film.H:71 '
                        'thermophysicalTransport (filmThermophysicalTransportModel)'),
    'isothermalFilm': ModuleFacts(False, False, False,
                                  'isothermalFilm.C:47 registers; isothermalFilm.C:488-491 thermophysicalPredictor '
                                  'only corrects the thermo'),
    'movingMesh': ModuleFacts(False, False, False,
                              'movingMesh.C:36 registers; movingMesh.C:105-106 thermophysicalPredictor {}'),
    'functions': ModuleFacts(False, False, False,
                             'functions.C:36 registers; functions.C:132-133 thermophysicalPredictor {}'),
}

#: The modules derived from VoFSolver (maxAlphaCo from the root controlDict, VoFSolver.C:183-196).
VOF_SOLVER_MODULES = frozenset(m for m, f in MODULE_FACTS.items() if f.vof_solver)

#: The multiphase region modules of the a4 table (design MRMP DESIGN.md a4).
MULTIPHASE_REGION_MODULES = ('incompressibleVoF', 'incompressibleMultiphaseVoF', 'compressibleVoF',
                             'compressibleMultiphaseVoF', 'incompressibleDriftFlux', 'multiphaseEuler')

#: The modules FoamFlow writes as a region of a multi-region case. Lane Z added the six multiphase modules with
#: their full-case layouts (tests/test_mrmp_z_full_case_layouts.py), which lifted FF-H1335: no region module is
#: refused for being unwritten.
WRITTEN_REGION_MODULES = frozenset({'fluid', 'multicomponentFluid', 'XiFluid', 'solid', 'film', 'isothermalFilm'}) | frozenset(MULTIPHASE_REGION_MODULES)

#: Labels for refusal texts and the region dialog.
MODULE_LABELS = {
    'incompressibleVoF': 'Volume of Fluid, incompressible, two phases (incompressibleVoF)',
    'incompressibleMultiphaseVoF': 'Volume of Fluid, incompressible, more than two phases '
                                   '(incompressibleMultiphaseVoF)',
    'compressibleVoF': 'Volume of Fluid, compressible, two phases (compressibleVoF)',
    'compressibleMultiphaseVoF': 'Volume of Fluid, compressible, more than two phases (compressibleMultiphaseVoF)',
    'incompressibleDriftFlux': 'Drift Flux (incompressibleDriftFlux)',
    'multiphaseEuler': 'Euler-Euler (multiphaseEuler)',
}


def _is_multiphase_region(rname, db=None) -> bool:
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.isMultiphaseRegion(rname, _db(db))


def region_phase_count(rname, db=None) -> int:
    """Primary + secondary materials of the region: the phases its multiphase case writes."""
    from foamflow.coredb.region_db import RegionDB
    try:
        return len(RegionDB.getSecondaryMaterials(rname)) + 1
    except (LookupError, AttributeError):
        return 1


def multiphase_region_module(rname, db=None):
    """The multiphase module of the region (a4 table), or None when its multiphase model is off.

    Euler-Euler runs multiphaseEuler, Drift Flux runs incompressibleDriftFlux, and a VoF model runs the VoF
    module the phase count and compressibility choose (openfoam/v13/services/family_router.py; twoPhaseMixture
    takes phases[0..1] only, so a third phase selects the multiphase module). Compressibility is
    RegionDB.isCompressibleVoFRegion: the case flow type in a single-region case, the region's stored
    solver family in a multi-region case."""
    from foamflow.coredb.models_db import MultiphaseModel
    from foamflow.coredb.region_db import RegionDB
    db = _db(db)
    model = RegionDB.getMultiphaseModel(rname, db)
    if model == MultiphaseModel.OFF:
        return None
    if model == MultiphaseModel.EULER_EULER:
        return 'multiphaseEuler'
    if model == MultiphaseModel.DRIFT_FLUX:
        return 'incompressibleDriftFlux'
    from foamflow.openfoam.v13.services.family_router import MultiphaseFamilyRouter
    return MultiphaseFamilyRouter.resolve(model.value, region_phase_count(rname, db),
                                          RegionDB.isCompressibleVoFRegion(rname, db))


_regionSolverModuleWithoutMultiphase = region_solver_module


def region_solver_module(rname, db=None) -> str:  # noqa: F811 - MRMP: the multiphase branch first
    """D2 + MRMP: the v13 module foamMultiRun runs for the region. A fluid region with a multiphase model
    runs its multiphase module (a4); otherwise the film / solid / XiFluid / multicomponentFluid / fluid rule."""
    if region_role(rname, db) == ROLE_FLUID:
        module = multiphase_region_module(rname, db)
        if module is not None:
            return module
    return _regionSolverModuleWithoutMultiphase(rname, db)


region_solver_module.__wrapped__ = _regionSolverModuleWithoutMultiphase


def _region_label(rname) -> str:
    return f'"{rname}"' if rname else 'the default region'


# MRMP lane Z (FF-0841) lifted FF-H1335: every multiphase region module is written as a region of a
# multi-region case (region_solver_rule.WRITTEN_REGION_MODULES; tests/test_mrmp_z_full_case_layouts.py),
# so the multiphase multi-region refusal is gone. U-REGION-MODULE-COUPLING keeps v13's own limits.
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
#
#
#
#


def thermally_coupled_boundaries(rname, db=None) -> list:
    """The region's boundaries that write coupledTemperature towards a neighbour region: Thermo-Coupled Wall
    and Region Interface (openfoam/boundary_conditions/t.py _constructCompressibleTurbulentTemperatureCoupledMixed,
    _constructInterfaceT)."""
    from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType, InterfaceMode
    db = _db(db)
    out = []
    for bcid, bname, btype in db.getBoundaryConditions(rname):
        if btype == BoundaryType.THERMO_COUPLED_WALL.value:
            out.append(bname)
        elif btype == BoundaryType.INTERFACE.value:
            xpath = BoundaryDB.getXPath(bcid) + '/interface/mode'
            if db.exists(xpath) and db.getValue(xpath) == InterfaceMode.REGION_INTERFACE.value:
                out.append(bname)
    return out


_COUPLING_CITE = ('coupledTemperature looks up the region\'s thermophysicalTransport model, '
                  'coupledTemperatureFvPatchScalarField.C:44-46, 70-72, 88-90; multiphaseCoupledTemperature looks '
                  'up the phaseSystem, multiphaseCoupledTemperatureFvPatchScalarField.C:45-46')


def region_coupling_refusals(rname, db=None) -> list:
    """FF-H1475 (1): the region runs a module with no thermal coupling object (MODULE_FACTS couples_thermally
    False) and has a boundary that couples temperature with a neighbour region."""
    db = _db(db)
    if not _is_multiphase_region(rname, db) or region_role(rname, db) != ROLE_FLUID:
        return []
    module = region_solver_module(rname, db)
    facts = MODULE_FACTS.get(module)
    if facts is None or facts.couples_thermally:
        return []
    coupled = thermally_coupled_boundaries(rname, db)
    if not coupled:
        return []
    label = _region_label(rname)
    names = ', '.join(f'"{b}"' for b in coupled)
    return [f'Region {label} runs the OpenFOAM-13 module {module}, which registers no thermal coupling object '
            f'({facts.citation}), but its boundary {names} couples temperature with a neighbour region '
            f'({_COUPLING_CITE}). Accepted when no boundary of region {label} couples temperature with a '
            f'neighbour region, or with Compressible VoF (two phases) or Euler-Euler.']


def film_vof_transfer_refusals(db=None) -> list:
    """FF-H1475 (2): the film-to-VoF transfer looks up a compressibleVoF solver in its target region
    (applications/modules/isothermalFilm/fvModels/filmVoFTransfer/VoFFilmTransfer.C:61
    ``mesh.lookupObject<solvers::compressibleVoF>``)."""
    from foamflow.coredb.models_db import ModelsDB
    db = _db(db)
    try:
        if not ModelsDB.isFilmModelOn():
            return []
        fvt = ModelsDB.getFilmInteractions().get('filmVoFTransfer', {})
    except (LookupError, ValueError, TypeError, AttributeError):
        return []
    if not fvt.get('enabled'):
        return []
    target = fvt.get('targetVoFRegion', '')
    if target not in db.getRegions():
        return []
    module = region_solver_module(target, db)
    if module == 'compressibleVoF':
        return []
    return [f'The film-to-VoF transfer targets region {_region_label(target)}, which runs {module}; OpenFOAM-13 '
            f'VoFFilmTransfer needs a compressibleVoF region (VoFFilmTransfer.C:61 looks up the compressibleVoF '
            f'solver). Accepted when region {_region_label(target)} is set to Compressible VoF with two phases, '
            f'or with the film-to-VoF transfer turned off.']


def region_module_refusals(db=None) -> list:
    """FF-H1475 / U-REGION-MODULE-COUPLING: every region-module refusal of the case (thermal coupling per
    region, then the film-to-VoF transfer). Empty when the region modules may be written as they are."""
    db = _db(db)
    out = []
    for rname in db.getRegions():
        out.extend(region_coupling_refusals(rname, db))
    out.extend(film_vof_transfer_refusals(db))
    return out


# ---- FF-0769: structural solid regions -------------------------------------------------------------------------
# A solid region of a multi-region case whose /regions/region/structural analysisType is structural runs
# solidDisplacement: foamMultiRun loads any registered module per region (regionSolvers.C:118 solver::load,
# :154-155 solver::New; solidDisplacement.C:40-41 registers, solidDisplacement.H:57-59 derives from solid). A
# single-region case keeps the case command (models/structuralModels). Appended so no register-cited line moves.
WRITTEN_REGION_MODULES = WRITTEN_REGION_MODULES | frozenset({'solidDisplacement'})
MODULE_LABELS['solidDisplacement'] = 'Structural solid (solidDisplacement)'
MODULE_LABELS['solid'] = 'Solid (solid)'

_regionSolverModuleWithoutStructural = region_solver_module


def region_solver_module(rname, db=None) -> str:  # noqa: F811 - FF-0769: the structural branch
    """D2 + MRMP + FF-0769: a structural solid region of a multi-region case runs solidDisplacement; otherwise
    the multiphase / film / solid / XiFluid / multicomponentFluid / fluid rule."""
    module = _regionSolverModuleWithoutStructural(rname, db)
    if module == 'solid':
        from foamflow.coredb.structural_db import StructuralDB
        d = _db(db)
        if len(d.getRegions()) > 1 and StructuralDB.isStructuralRegion(rname, d):
            return 'solidDisplacement'
    return module


region_solver_module.__wrapped__ = _regionSolverModuleWithoutStructural

_moduleRoleWithoutStructural = module_role


def module_role(module: str) -> str:  # noqa: F811 - FF-0769: solidDisplacement is a solid region
    if module == 'solidDisplacement':
        return ROLE_SOLID
    return _moduleRoleWithoutStructural(module)


module_role.__wrapped__ = _moduleRoleWithoutStructural


def _structural_material_name(rname):
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    mid = RegionDB.getMaterial(rname)
    try:
        return mid, MaterialDB.getName(mid)
    except Exception:  # noqa: BLE001 - only the label of a refusal text
        return mid, str(mid)


def structural_region_anisotropic(rname, db=None) -> bool:
    """The structural region conducts anisotropically: its material is constAnisoSolidThermo or the region's
    solidTransport model is anisotropic. solidDisplacementThermo is built on constSolidThermo, whose Kappa() is
    NotImplemented (constSolidThermo.C:372-376)."""
    from foamflow.coredb.region_db import RegionDB
    d = _db(db)
    xp = RegionDB.getXPath(rname) + '/solidTransport/model'
    if d.exists(xp) and d.getValue(xp) == 'anisotropic':
        return True
    mid, _ = _structural_material_name(rname)
    mxp = f'/materials/material[@mid="{mid}"]/thermoType/solidModel'
    return bool(mid) and d.exists(mxp) and d.getValue(mxp) == 'constAnisoSolidThermo'


def structural_anisotropic_refusal(rname) -> str:
    _, name = _structural_material_name(rname)
    return (f'Region "{rname}" uses anisotropic conduction (solid material "{name}"). solidDisplacement builds '
            f'solidDisplacementThermo on constSolidThermo, whose Kappa() is NotImplemented '
            f'(constSolidThermo.C:372-376). Make the material\'s conduction isotropic, or keep the region a plain '
            f'solid.')


def structural_region_refusals(db=None) -> list:
    """FF-0769: the store-level refusals of the structural regions (anisotropic conduction, amendment 1). The
    generation guards (LTS solid.C:87-93, material, singular-matrix anchor) run per region in CaseGenerator."""
    d = _db(db)
    if len(d.getRegions()) < 2:
        return []
    return [structural_anisotropic_refusal(r) for r in d.getRegions()
            if region_solver_module(r, d) == 'solidDisplacement' and structural_region_anisotropic(r, d)]


# AB1.FXQ: one answer to "does region rname of a multi-region case run solidDisplacement", read from the db given
# (a writer built on its own db asks it without opening the live CoreDB; fv_models_constant.hydrostatic_g_region).
def is_structural_region(rname, db=None) -> bool:
    return region_solver_module(rname, db) == 'solidDisplacement'


# ---- AB1.C2-FIX round 3 G4 / NEW-G2-7 (owner decision 2026-12-07 ~09:05): isothermal film + solid coupling ------
# OpenFOAM 13 cannot run an isothermal film that couples temperature with a solid region. isothermalFilm constructs no
# thermophysical transport model: its thermophysicalTransportPredictor / Corrector are empty
# (applications/modules/isothermalFilm/isothermalFilm.C:476-477, 506-507); the `film` module adds one
# (applications/modules/film/film.C:47-52, film.H:71). coupledTemperature looks the model up in its own region
# (coupledTemperatureFvPatchScalarField.C:44-46, getThis) and in the neighbour region through the neighbour patch
# field (:322-328 neighbour patch, :381-386 getNbr, :69-71 / :89-91 lookupType<thermophysicalTransportModel>), so
# foamMultiRun stops with "request for thermophysicalTransport from objectRegistry film failed" (G2, census I15).
# Refused, with the remedy; FoamFlow never switches the model itself. The switch is the film save with
# model 'thermal' (models.film.save), made only on the person's click (film dialog) or by an API caller.
ISOTHERMAL_FILM_SOLID_REASON = 'isothermal_film_coupled_to_solid'
SWITCH_TO_THERMAL_FILM = {'operation': 'models.film.save', 'params': {'model': 'thermal'},
                          'label': 'Switch the film to Thermal film'}

_ISOTHERMAL_FILM_CITE = ('isothermalFilm constructs no thermophysical transport model (isothermalFilm.C:476-477, '
                         '506-507; the film module adds it, film.C:47-52, film.H:71), and coupledTemperature looks '
                         'that model up on both sides of the coupling (coupledTemperatureFvPatchScalarField.C:44-46, '
                         '69-71, 381-386)')


def _boundary_region_of(db, bcid):
    from foamflow.coredb.boundary_db import BoundaryDB
    xp = BoundaryDB.getXPath(bcid)
    if not bcid or str(bcid) == '0' or not db.exists(xp + '/name'):
        return None, None
    return db.getValue(xp + '/../../name'), db.getValue(xp + '/name')


def _coupled_bcid(db, bcid):
    from foamflow.coredb.boundary_db import BoundaryDB
    xp = BoundaryDB.getXPath(bcid) + '/coupledBoundary'
    return db.getValue(xp) if db.exists(xp) else None


def isothermal_film_solid_couplings(db=None) -> list:
    """[(film boundary, solid region, solid boundary or '')]: the boundaries that couple temperature between the
    isothermal film region and a solid region. The film side couples when its film BC T is coupledTemperature
    (openfoam/boundary_conditions/t.py film branch); its neighbour is the boundary's coupled boundary, else every
    solid region of the case. The solid side couples through Thermo-Coupled Wall / Region Interface
    (thermally_coupled_boundaries) whose coupled boundary lies in the film region."""
    from foamflow.coredb.models_db import FilmModel, ModelsDB
    d = _db(db)
    try:
        if not ModelsDB.isFilmModelOn() or ModelsDB.getFilmModel() != FilmModel.ISOTHERMAL:
            return []
        regions = list(d.getRegions())
        film = film_region_name(d)
    except (LookupError, ValueError, TypeError, AttributeError):
        return []
    if len(regions) < 2 or film not in regions:
        return []
    found = []

    def add(item):
        if item not in found:
            found.append(item)

    solids = [r for r in regions if r != film and region_role(r, d) == ROLE_SOLID]
    for bcid, bname, _btype in d.getBoundaryConditions(film):
        if ModelsDB.getFilmBoundary(bcid).get('T') != 'coupledTemperature':
            continue
        nregion, nname = _boundary_region_of(d, _coupled_bcid(d, bcid))
        if nregion is None:   # no coupled boundary stored: the film's own coupledTemperature already needs the
            for s in solids:  # model it lacks (getThis, :44-46); name the solid regions it can face
                add((bname, s, ''))
        elif nregion in solids:
            add((bname, nregion, nname or ''))
    for rname in regions:
        if rname == film or region_role(rname, d) != ROLE_SOLID:
            continue
        coupled = set(thermally_coupled_boundaries(rname, d))
        for bcid, bname, _btype in d.getBoundaryConditions(rname):
            if bname not in coupled:
                continue
            nregion, nname = _boundary_region_of(d, _coupled_bcid(d, bcid))
            if nregion != film:
                continue
            if (nname, rname, '') in found:          # the film side named only the region
                found[found.index((nname, rname, ''))] = (nname, rname, bname)
            else:
                add((nname, rname, bname))
    return found


def isothermal_film_solid_refusals(db=None) -> list:
    """NEW-G2-7: the refusal text (reason in v13 terms + the two remedies), or [] when accepted."""
    d = _db(db)
    pairs = isothermal_film_solid_couplings(d)
    if not pairs:
        return []
    film = film_region_name(d)
    solids = sorted({s for _f, s, _b in pairs})
    links = '; '.join(f'boundary "{f}" of "{film}" with ' + (f'boundary "{b}" of "{s}"' if b else f'region "{s}"')
                      for f, s, b in pairs)
    solid_text = ', '.join(f'"{s}"' for s in solids)
    return [f'The film region "{film}" uses the Isothermal film model (OpenFOAM-13 module isothermalFilm) and is '
            f'thermally coupled to the solid region {solid_text} ({links}). OpenFOAM 13 cannot run this: '
            f'{_ISOTHERMAL_FILM_CITE}, so foamMultiRun stops with "request for thermophysicalTransport from '
            f'objectRegistry {film} failed". Switch the film region "{film}" to the Thermal film model, or remove '
            f'the thermal coupling between "{film}" and {solid_text}.']


_regionModuleRefusalsBeforeIsothermalFilm = region_module_refusals


def region_module_refusals(db=None) -> list:  # noqa: F811 - NEW-G2-7 appended to the region-module refusals
    """FF-H1475 + NEW-G2-7: the region-module refusals, then the isothermal film coupled to a solid region."""
    d = _db(db)
    return _regionModuleRefusalsBeforeIsothermalFilm(d) + isothermal_film_solid_refusals(d)


region_module_refusals.__wrapped__ = _regionModuleRefusalsBeforeIsothermalFilm


# ---- AB1.C2-FIX round 3 G6 / G4-1 (owner decision 2026-12-07 ~11:50): isothermal film + FLUID coupling ----------
# The same v13 lookup fails when the isothermal film's neighbour across a coupledTemperature boundary is a fluid
# region (the v13 film tutorials with a fluid neighbour, multiRegion/film/cylinder, hotBoxes, splashPanel, VoFToFilm,
# all run the `film` module for that reason). The fluid side's coupledTemperature (a Thermo-Coupled Wall or Region
# Interface towards the film, or multiphaseCoupledTemperature, which derives from it,
# multiphaseCoupledTemperatureFvPatchScalarField.H:55-57) requires the film patch field to be coupledTemperature
# (coupledTemperatureFvPatchScalarField.C:322-340) and calls its getNbr, which looks the thermophysical transport
# model up in the film region (:381-386 -> :69-71); the film side's own coupledTemperature looks it up in the film
# region too (getThis, :44-46). isothermalFilm registers none (isothermalFilm.C:476-477, 506-507). Refused with the
# same remedy as the solid case (SWITCH_TO_THERMAL_FILM); FoamFlow never switches the model itself. A fluid
# neighbour that does not couple temperature with the film is not this rule.
ISOTHERMAL_FILM_FLUID_REASON = 'isothermal_film_coupled_to_fluid'


def isothermal_film_fluid_couplings(db=None) -> list:
    """[(film boundary, fluid region, fluid boundary or '')]: the boundaries that couple temperature between the
    isothermal film region and a fluid region (same reading as isothermal_film_solid_couplings, role fluid). A film
    coupledTemperature with no coupled boundary stored names the fluid regions only when the case has no solid
    region (the solid rule already refuses that film boundary then)."""
    from foamflow.coredb.models_db import FilmModel, ModelsDB
    d = _db(db)
    try:
        if not ModelsDB.isFilmModelOn() or ModelsDB.getFilmModel() != FilmModel.ISOTHERMAL:
            return []
        regions = list(d.getRegions())
        film = film_region_name(d)
    except (LookupError, ValueError, TypeError, AttributeError):
        return []
    if len(regions) < 2 or film not in regions:
        return []
    found = []

    def add(item):
        if item not in found:
            found.append(item)

    others = [r for r in regions if r != film]
    fluids = [r for r in others if region_role(r, d) == ROLE_FLUID]
    has_solid = any(region_role(r, d) == ROLE_SOLID for r in others)
    for bcid, bname, _btype in d.getBoundaryConditions(film):
        if ModelsDB.getFilmBoundary(bcid).get('T') != 'coupledTemperature':
            continue
        nregion, nname = _boundary_region_of(d, _coupled_bcid(d, bcid))
        if nregion is None:
            if not has_solid:
                for f in fluids:
                    add((bname, f, ''))
        elif nregion in fluids:
            add((bname, nregion, nname or ''))
    for rname in fluids:
        coupled = set(thermally_coupled_boundaries(rname, d))
        for bcid, bname, _btype in d.getBoundaryConditions(rname):
            if bname not in coupled:
                continue
            nregion, nname = _boundary_region_of(d, _coupled_bcid(d, bcid))
            if nregion != film:
                continue
            if (nname, rname, '') in found:
                found[found.index((nname, rname, ''))] = (nname, rname, bname)
            else:
                add((nname, rname, bname))
    return found


def isothermal_film_fluid_refusals(db=None) -> list:
    """G4-1: the refusal text (reason in v13 terms + the two remedies), or [] when accepted."""
    d = _db(db)
    pairs = isothermal_film_fluid_couplings(d)
    if not pairs:
        return []
    film = film_region_name(d)
    fluids = sorted({f for _b, f, _n in pairs})
    links = '; '.join(f'boundary "{b}" of "{film}" with ' + (f'boundary "{n}" of "{f}"' if n else f'region "{f}"')
                      for b, f, n in pairs)
    fluid_text = ', '.join(f'"{f}"' for f in fluids)
    return [f'The film region "{film}" uses the Isothermal film model (OpenFOAM-13 module isothermalFilm) and is '
            f'thermally coupled to the fluid region {fluid_text} ({links}). OpenFOAM 13 cannot run this: '
            f'{_ISOTHERMAL_FILM_CITE}; the fluid side\'s coupledTemperature needs the film\'s patch field to be '
            f'coupledTemperature too (coupledTemperatureFvPatchScalarField.C:322-340), so foamMultiRun stops with '
            f'"request for thermophysicalTransport from objectRegistry {film} failed". Switch the film region '
            f'"{film}" to the Thermal film model, or remove the thermal coupling between "{film}" and {fluid_text}.']


_regionModuleRefusalsBeforeIsothermalFilmFluid = region_module_refusals


def region_module_refusals(db=None) -> list:  # noqa: F811 - G4-1 appended to the region-module refusals
    """FF-H1475 + NEW-G2-7 + G4-1: the region-module refusals, then the isothermal film coupled to a fluid region."""
    d = _db(db)
    return _regionModuleRefusalsBeforeIsothermalFilmFluid(d) + isothermal_film_fluid_refusals(d)


# __wrapped__ stays the function before any isothermal-film refusal (FF-H1475 only), as G4 set it; the G4 layer is
# _regionModuleRefusalsBeforeIsothermalFilmFluid.
region_module_refusals.__wrapped__ = _regionModuleRefusalsBeforeIsothermalFilm
