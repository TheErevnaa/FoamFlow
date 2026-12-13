# -*- coding: utf-8 -*-
"""Step O1 (T9, refuse at save, not at generate): the combination refusals the S streams added to
case generation, raised by the save of the operation whose choice completes the combination.

Registered into :mod:`foamflow.commands.save_rules` (imported at its tail). Each check calls the
generator's own function, so the save refuses with generation's text and generation stays the
backstop. The executor hook judges a rule before and after the owning operation and refuses only
a message the save introduces, so a loaded project that already holds a combination is not blocked
on an unrelated save.

Every rule rests on OpenFOAM 13 (tag 20260212; paths relative to its source root):

U-SPECIES-OFF-MIXTURE (SP-011, S1): a mixture region with species transport off. v13 reads every
    specie field or Ydefault MUST_READ (src/thermophysicalModels/multicomponentThermo/
    multicomponentThermo/multicomponentThermo.C:143-157), which FoamFlow writes only with species on.
U-PHYSICS-COMBINATION (D5, D8, SP-006, SP-007, A4-1, S2): energy off with species
    (applications/modules/multicomponentFluid/thermophysicalPredictor.C:80-86, fluid/fluid.C:56),
    energy off on a multi-region case (fluid.C:56), radiation with a multiphase model
    (src/radiationModels/fvModels/radiation/radiation.C:60-66 looks up the one physicalProperties
    thermo), opaqueSolid on a fluid region, energy off on compressibleVoF.
U-SPECIES-COMBUSTION (FF-0041, S3): validation/species_combustion_validator.py (no mixture, no
    balancing specie, transport model not registered for the regime, missing binary pairs,
    chemistry without a mechanism, chemistry method other than chemistryModel), each with its
    own v13 cite in that file.
U-PRE-SOLVER (SP-012, S3): an all-zero initial composition (multicomponentThermo.C:59-62 "Sum of
    mass fractions is zero") and a model combination no v13 module runs (findSolver conflict, e.g.
    premixed combustion needs XiFluid's psiuMulticomponentThermo).
U-CELL-ZONE-CONDITIONS (S4): the cell-zone and limit checks of CellZoneConditionsValidator, without
    the MRF wall rule (that one is completed by the walls, set after the zone: generate-only, as
    U_REPORT lists it).
U-BOUNDARY-TYPE-OFFERED (A4-2, A4-3, A4-5, S6): a stored boundary type the offer rule withholds after
    a model changed: thermoCoupledWall in a single-region case (coupledTemperatureFvPatchScalarField.C
    :330-339 needs the partner patch in another region), supersonicInflow in a multiphase case,
    ablInlet with a model whose field no v13 ABL inlet writes.
The coupled-partner sentence of _validate (a coupled type with no partner) stays inline at generation:
    the partner is chosen after the type, so it is generate-only by nature, and extracting the sentence
    moves lines the register cites (FF-0574), which this step does not edit.
U-DYNAMIC-MESH-ENABLED (S7): a disabled region motion that carries writer output (generate-only,
    see the note; the operations now keep the flag as the page's Save does).
"""
from __future__ import annotations

from .save_rules import SaveRule, _CG, _SR, _gen, _reader, _setup_rule, _v13, register

_RSR = 'foamflow/coredb/region_solver_rule.py'
_CZV = 'foamflow/openfoam/validation/cell_zone_conditions_validator.py'


def _lines(text) -> list:
    return [t for t in str(text or '').split('\n') if t.strip()]


def _species_off_mixture(db):
    if not _v13():
        return []
    from foamflow.coredb.region_solver_rule import species_off_mixture_refusals
    return species_off_mixture_refusals(db)


def _species_combustion(db):
    if not _v13():
        return []
    from foamflow.openfoam import case_generator
    from foamflow.openfoam.constant.combustion_properties_xi import xiProfileModelError
    # The Xi profile model line is rule U-XI-PROFILE-MODEL's (save_rules.py), owned by the Species &
    # Combustion save where the model is chosen: left out here, so that save names it once and a
    # save_transport staging (the dialog's preview) is not refused for a choice it does not carry.
    xi = set(_lines(xiProfileModelError(_reader(db))))
    lines = [m for e in case_generator.CaseGenerator._speciesCombustionErrors(_gen(db)) for m in _lines(e)
             if m not in xi]
    # FF-H1314: Materials > Add > Create Mixture is offered only while the species model is on
    # (material_add_dialog.py, commands/materials/cards.py mixture_create), and the species model is
    # turned on by this save. With no mixture material in the case yet, the "no mixture selected" line
    # therefore cannot be met at this save: it stays with Generate (the backstop) until a mixture exists.
    from foamflow.coredb.material_db import MaterialDB
    if not MaterialDB.getMaterials('mixture'):
        lines = [m for m in lines if 'no mixture material is selected' not in m]
    return lines


PRE_SOLVER_AT_SAVE = ('has an initial species composition that sums to 0',      # multicomponentThermo.C:59-62
                      'Premixed combustion requires compressible flow')       # XiFluid.C:49 psiuMulticomponentThermo


def _pre_solver(db):
    """The lines of preSolverRefusals that rest on a v13 fatal (PRE_SOLVER_AT_SAVE). The other conflicts
    findSolver reports (capability_registry: DPM with multiphase, combustion with multiphase) are left at
    Generate: no v13 source line is cited for them, and a save refusal must not spread an uncited rule."""
    if not _v13():
        return []
    from foamflow.openfoam import case_generator
    return [m for m in _lines(case_generator.preSolverRefusals(_reader(db)))
            if any(key in m for key in PRE_SOLVER_AT_SAVE)]


def _cell_zone_conditions(db):
    if not _v13():
        return []
    from foamflow.openfoam.validation import cell_zone_conditions_validator as czv
    # the validator without its MRF wall tail (czv._validate_config_no_mrf_wall): the walls are set
    # after the MRF zone, so that rule cannot be refused at the zone's save
    return czv._validate_config_no_mrf_wall(czv.CellZoneConditionsValidator, _reader(db))


register(SaveRule(
    'U-SPECIES-OFF-MIXTURE', ('models.species_combustion.save', 'models.multiphase.save', 'cell_zones.condition.set'),
    _species_off_mixture, source=f'{_RSR}:species_off_mixture_refusals', register_ids=('SP-011',)))
register(SaveRule(
    'U-PHYSICS-COMBINATION', ('models.energy.save', 'models.species_combustion.save', 'models.multiphase.save',
                              'models.radiation.save', 'cell_zones.condition.set'),
    _setup_rule('physics_combination_refusals'), source=f'{_SR}:physics_combination_refusals',
    register_ids=('D5', 'D8', 'SP-006', 'SP-007', 'A4-1')))
register(SaveRule(
    'U-SPECIES-COMBUSTION', ('models.species_combustion.save', 'models.species_combustion.save_transport',
                             'materials.species.remove', 'materials.mixture.set'),
    _species_combustion, source=f'{_CG}:CaseGenerator._speciesCombustionErrors', register_ids=('FF-0041',)))
register(SaveRule(
    'U-PRE-SOLVER', ('initialization.page.save', 'initialization.section.create', 'initialization.section.edit',
                     'general.settings.set', 'models.energy.save', 'models.species_combustion.save'),
    _pre_solver, source=f'{_CG}:preSolverRefusals', register_ids=('SP-012',)))
register(SaveRule(
    'U-CELL-ZONE-CONDITIONS', ('cell_zones.condition.set', 'cell_zones.condition.copy', 'numerics.page.save'),
    _cell_zone_conditions, source=f'{_CZV}:CellZoneConditionsValidator.validate_config'))
register(SaveRule(
    'U-BOUNDARY-TYPE-OFFERED', ('boundary.type.set', 'models.multiphase.save', 'models.turbulence.save',
                                'boundary.copy',        # FF-0859: a copy gives each target the source's type
                                'fields.set'),          # FF-0860: free_stream_offered sets a boundary's type
    _setup_rule('_boundary_type_refusals'), source=f'{_SR}:_boundary_type_refusals',
    register_ids=('A4-2', 'A4-3', 'A4-5')))
register(SaveRule(
    'U-DYNAMIC-MESH-ENABLED', ('dynamic_mesh.topology.set', 'dynamic_mesh.raw_advanced.set',
                               'dynamic_mesh.motion_type.set'),
    _setup_rule('_dynamic_mesh_refusals'), generate_only=True,
    note='the dynamic-mesh model is held in memory and only persisted by the operation, so a store rollback '
         'cannot undo it; instead every dynamic-mesh edit (commands/dynamic_mesh/ops.edit) sets the region\'s '
         'enabled flag by the page Save\'s own rule (rules.refresh_enabled), so no save leaves a disabled '
         'region carrying writer output; only a loaded project can hold one, and Generate refuses it',
    source=f'{_SR}:_dynamic_mesh_refusals', register_ids=('API_CONTRACTS 12.1',)))


# Q2-A (FF-H1318, FF-H1319): the porous-zone combinations of services/setup_api/rules.py, refused by the
# save that completes them. U-POWER-LAW-FROM-REST: powerLawTemplates.C:40-47 (C1 < 1 with a zone at rest,
# zero to a negative power). U-POROUS-SOLIDIFICATION-ENERGY: solidificationTemplates.C:43-46 reads T,
# which no v13 module registers with energy off.
register(SaveRule(
    'U-POWER-LAW-FROM-REST', ('cell_zones.condition.set', 'cell_zones.condition.copy', 'initialization.page.save',
                              'initialization.section.create', 'initialization.section.edit'),
    _setup_rule('_power_law_from_rest_refusals'), source=f'{_SR}:_power_law_from_rest_refusals',
    register_ids=('FF-H1318',)))
register(SaveRule(
    'U-POROUS-SOLIDIFICATION-ENERGY', ('cell_zones.condition.set', 'cell_zones.condition.copy', 'models.energy.save'),
    _setup_rule('_solidification_energy_off_refusals'), source=f'{_SR}:_solidification_energy_off_refusals',
    register_ids=('FF-H1319',)))


# MRMP lane Z (FF-0841) lifted FF-H1335: every multiphase region module is written as a region of a
# multi-region case (region_solver_rule.WRITTEN_REGION_MODULES; tests/test_mrmp_z_full_case_layouts.py),
# so the multiphase multi-region refusal is gone. U-REGION-MODULE-COUPLING keeps v13's own limits.
#
#
#
#
#

# OD-x2 (FF-H1361): the explicit Free-surface outlet form where v13 cannot run it, refused by the save that
# introduces it: the outlet's own save refuses it in its table check with the same reason
# (commands/boundary/pressure_outlet.py); a later model, gravity or time-scheme save is judged here.
register(SaveRule(
    'U-FREE-SURFACE-OUTLET', ('boundary.fields.set', 'boundary.type.set', 'general.settings.set',
                              'models.energy.save', 'models.multiphase.save', 'numerics.page.save',
                              'numerics.scheme_overrides.set'),
    _setup_rule('_free_surface_outlet_refusals'), source=f'{_SR}:_free_surface_outlet_refusals',
    register_ids=('FF-H1361',)))


# R2T-C (FF-H1381, owner decision 2026-11-27): a flow-driven body in a steady or localEuler run
# (rbd_rules.steady_force_driven_refusal; steadyStateDdtScheme.C:322-333, localEulerDdtScheme.C:692-717 return a
# zero mesh flux while rigidBodyMeshMotion.C:325,361 integrates the body over the pseudo-time step). The motion
# side is refused by every dynamic-mesh edit (ops.edit, combination_refusals) and the page Save; this rule adds
# the saves that complete the pair from the time side: the General page's Time (steady) and the Numerical
# Conditions time scheme or a ddt override (localEuler). Generate and the preflight keep it as the backstop
# (rbd_rules.stored_combination_refusals). The multiphase save does not change steady/transient or the stored
# time scheme (a steady VoF case is already steady), so it does not complete the pair.
def _steady_force_driven(db):
    from foamflow.commands.dynamic_mesh.rbd_rules import steady_force_driven_refusal
    from .save_rules import _dynamic_mesh_now
    dm = _dynamic_mesh_now()
    return [t for m in [dm] + list(getattr(dm, 'regionMotions', None) or []) if (t := steady_force_driven_refusal(m))]


register(SaveRule(
    'U-STEADY-FORCE-DRIVEN-BODY', ('general.settings.set', 'numerics.page.save', 'numerics.scheme_overrides.set'),
    _steady_force_driven,
    source='foamflow/commands/dynamic_mesh/rbd_rules.py:steady_force_driven_refusal', register_ids=('FF-H1381',)))


# R2T-C (FF-H1382, owner decision 2026-11-27): a prescribed mesh motion in a steady or localEuler run
# (rbd_rules.steady_prescribed_motion_refusal; fvcMeshPhi.C:94-96 subtracts a meshPhi that steadyStateDdtScheme.C:
# 322-332 and localEulerDdtScheme.C:692-702 return as zero). The motion side is refused by the dynamic-mesh edits
# (combination_refusals); this rule adds the time / scheme saves, as U-STEADY-FORCE-DRIVEN-BODY does.
def _steady_prescribed_motion(db):
    from foamflow.commands.dynamic_mesh.rbd_rules import steady_prescribed_motion_refusal
    from .save_rules import _dynamic_mesh_now
    dm = _dynamic_mesh_now()
    return [t for m in [dm] + list(getattr(dm, 'regionMotions', None) or [])
            if (t := steady_prescribed_motion_refusal(m))]


register(SaveRule(
    'U-STEADY-PRESCRIBED-MOTION', ('general.settings.set', 'numerics.page.save', 'numerics.scheme_overrides.set'),
    _steady_prescribed_motion,
    source='foamflow/commands/dynamic_mesh/rbd_rules.py:steady_prescribed_motion_refusal', register_ids=('FF-H1382',)))


# UF-B (FF-H1391, T9 guard C3; owner rule 2026-11-27: a combination v13 never runs is refused at save, with the
# reason and what makes it accepted): the one-sided imbalance of FF-H1326 (services/setup_api/rules.py
# _one_sided_imbalance_refusals). Every open boundary fixes the velocity or the flow rate, none fixes p, and the
# fixed outflows are all zero while a fixed inflow is not (or the reverse). OpenFOAM 13 (tag 20260212) never runs
# it: p.needReference() is true, every face flux sits in massIn or fixedMassOut (adjustPhi.C:41, 57-70, fixesValue),
# adjustableMassOut is 0 and |fixedMassOut - massIn|/totalFlux > 1e-8, so adjustPhi stops with FatalError
# "Continuity error cannot be removed by adjusting the outflow" (src/finiteVolume/cfdTools/general/adjustPhi/
# adjustPhi.C:96-109) at the first pressure correction (incompressibleFluid/correctPressure.C:58-62, steady
# isothermalFluid/correctPressure.C:172-175). Refused by the saves that complete it: a boundary's values
# (boundary.fields.set, boundary.window.save: the flow rate or velocity that makes one side flow while the other
# is zero), the General page (steady, or the flow type: transient compressible modules do not call adjustPhi) and
# the Multiphase save (a multiphase model off). boundary.type.set is not an owner: a newly typed boundary's flow is
# entered in its dialog after the type, so the type save would refuse a case on its way to a valid one (as the
# FF-0729 note says); a case left so is refused at Generate, the backstop. A velocity boundary is judged from the
# mesh's patch areas, so without a mesh the save does not judge it (_NotJudged) and Generate does.
register(SaveRule(
    'U-ONE-SIDED-IMBALANCE', ('boundary.fields.set', 'boundary.window.save', 'general.settings.set',
                              'models.multiphase.save',
                              'boundary.copy'),         # FF-0859: a copy gives each target the source's flow
    _setup_rule('_one_sided_imbalance_judged_at_save'),     # FF-0862: VoF judged as Generate judges it
    source=f'{_SR}:_one_sided_imbalance_refusals',
    register_ids=('FF-H1326', 'FF-H1391', 'FF-0862')))


# FF-0862: Supersonic Freestream on a fluid whose written equation of state has psi = 0 (OpenFOAM 13 takes the
# free-stream gas constant as 1/(psi*T); services/setup_api/rules.py supersonic_freestream_psi_refusal). The type
# save refuses it inline (boundary/type_ops.py, supersonic_freestream_psi_refusal); this rule adds the saves that
# complete the pair from the fluid side: the material's density, the energy model (energy off writes rhoConst for
# any density but Perfect Gas) and the flow type (compressible).
register(SaveRule(
    'U-SUPERSONIC-FREESTREAM-PSI', ('materials.material.set', 'models.energy.save', 'general.settings.set',
                                    # FF-0860: the fit, the restore and the generic field write store a density
                                    'materials.material.apply_fit', 'materials.material.restore', 'fields.set'),
    _setup_rule('_supersonic_freestream_refusals'), source=f'{_SR}:_supersonic_freestream_refusals',
    register_ids=('FF-0862',)))


# MRMP / FF-H1475 (owner go 2026-12-02, full v13 multi-region parity): the region-module combinations OpenFOAM 13
# never runs, judged per region by coredb/region_solver_rule.region_module_refusals (one rule function, read by
# this save rule, the Multiphase dialog and Generate):
#   1. a region whose module registers no thermal coupling object (incompressibleVoF, incompressibleMultiphaseVoF,
#      incompressibleDriftFlux, compressibleMultiphaseVoF; region_solver_rule.MODULE_FACTS) with a boundary that
#      couples temperature with a neighbour region: coupledTemperature looks up the region's
#      thermophysicalTransport model (coupledTemperatureFvPatchScalarField.C:44-46, 70-72, 88-90) and
#      multiphaseCoupledTemperature the phaseSystem (multiphaseCoupledTemperatureFvPatchScalarField.C:45-46);
#   2. a film-to-VoF transfer whose target region does not run compressibleVoF (VoFFilmTransfer.C:61 looks up the
#      compressibleVoF solver).
# Refused by the saves that complete the combination: the region's multiphase model, the boundary's type or
# values (Thermo-Coupled Wall / Region Interface), the region's material (cell_zones.condition.set: a phase
# added or removed changes the VoF module) and the film's transfer.
def _region_module_coupling(db):
    if not _v13():
        return []
    from foamflow.coredb.region_solver_rule import region_module_refusals
    return region_module_refusals(db)


register(SaveRule(
    'U-REGION-MODULE-COUPLING', ('models.multiphase.save', 'boundary.type.set', 'boundary.fields.set',
                                 'boundary.window.save', 'boundary.copy', 'cell_zones.condition.set',
                                 'models.film.save'),
    _region_module_coupling, source=f'{_SR}:_region_module_coupling_refusals', register_ids=('FF-H1475',)))
