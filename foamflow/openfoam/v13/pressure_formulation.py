# -*- coding: utf-8 -*-
"""T8-S2 / D7: one rule for "which pressure formulation does this case run".

Every writer that decides p vs p_rgh, whether constant/hRef is written, and
whether the buoyancyForce fvModel carries gravity reads `pressure_formulation()`:

    solver.usePrgh()                       (potentialFoam -pName, residual and
                                            monitor names, limitPressure, BC commands)
    boundary_conditions/p.py build0        (writes 0/p_rgh, calculated p patches)
    adapters fluid / isothermal_fluid / single_phase_energy / multicomponent_fluid /
    xi_fluid  required_initial_fields + field_objects (0/p_rgh) + writer_objects (hRef)

v13 truth:
  * src/finiteVolume/cfdTools/general/buoyancy/buoyancy.C:99-112 -- the buoyant
    formulation is on exactly when 0/p_rgh exists (headerOk). Then constant/g is
    MUST_READ (:36-45) and hRef / pRef are READ_IF_PRESENT with default 0 (:48-70).
  * applications/modules/isothermalFluid/isothermalFluid.H:101-105 -- the optional
    buoyancy belongs to isothermalFluid, and fluid, multicomponentFluid
    (multicomponentFluid.H:77) and XiFluid (XiFluid.H:143) derive from it. So all
    four take the same rule. incompressibleFluid, shockFluid,
    incompressibleDenseParticleFluid and the film modules have no p_rgh field.
  * VoF / Euler / driftFlux modules always solve p_rgh (VoFSolver, multiphaseEuler).
  * src/fvModels/general/buoyancyForce/buoyancyForce.C:76-80 -- the plain-p
    formulation adds rho*g through the fvModel; the General page offers it only
    while the pressure formulation is p (FeatureAvailability.supports_plain_p_buoyancy).

Precedence, written once:
  1. module without a p_rgh formulation         -> 'p'
  2. VoF / Euler / driftFlux family             -> 'p_rgh' ('ph_rgh' if chosen)
  3. explicit /models/pressureMode p_rgh|ph_rgh -> that mode (an explicit choice
     wins over a buoyancyForce toggle left over from plain p; the toggle is
     inactive then, so no buoyancyForce fvModel is written)
  4. buoyancyForce toggle on                    -> 'p+buoyancyForce'
  5. non-zero gravity                           -> 'p_rgh'
  6. otherwise                                  -> 'p'
"""
from __future__ import annotations

P = 'p'
P_BUOYANCY_FORCE = 'p+buoyancyForce'
P_RGH = 'p_rgh'
PH_RGH = 'ph_rgh'

# isothermalFluid.H:101-105 and its derived modules
BUOYANT_CAPABLE_MODULES = frozenset({'fluid', 'isothermalFluid', 'multicomponentFluid', 'XiFluid'})

ALWAYS_PRGH_FAMILIES = frozenset({
    'vof_two_phase', 'vof_multiphase', 'vof_cavitation', 'compressible_vof',
    'compressible_multiphase_vof', 'multiphase_euler', 'euler_euler', 'drift_flux'})

# CHT fluid regions run fluid / multicomponentFluid (control_dict regionSolvers).
BUOYANT_CAPABLE_FAMILIES = frozenset({'conjugate_heat_transfer'})


def _stored_mode(db=None) -> str:
    """The resolved buoyant pressure mode: CaseSpec's resolution (FF-0097 ph_rgh
    promotion, WB-125 toggle) with the stored leaf as the fallback."""
    mode = 'p'
    try:
        from foamflow.openfoam.v13.case_spec import CaseSpec
        mode = CaseSpec.from_db().buoyant_pressure_mode or 'p'
    except Exception as exc:  # noqa: BLE001 - recorded, then the stored leaf decides
        from foamflow.openfoam.generation_report import writer_fault
        writer_fault('pressure_formulation._stored_mode', exc)
    if mode == 'p':
        mode = leaf_mode(db)
    return mode


def leaf_mode(db=None) -> str:
    """The stored /models/pressureMode leaf when it names a buoyant mode, else 'p'."""
    try:
        from foamflow.coredb import coredb
        live = (db or coredb.CoreDB()).getValue('/models/pressureMode')
        if live in (P_RGH, PH_RGH):
            return live
    except (AssertionError, LookupError, ValueError, TypeError, AttributeError):
        pass
    return P


def _buoyancy_force_on(db=None) -> bool:
    try:
        from foamflow.coredb.models_db import ModelsDB
        return bool(ModelsDB.isBuoyancyForceOn(db))
    except Exception:  # noqa: BLE001 - absent leaf = off
        return False


def pressure_formulation(cmd=None, db=None, spec=None, module=None) -> str:
    """'p' | 'p+buoyancyForce' | 'p_rgh' | 'ph_rgh' for the current case.

    A region adapter passes its own `module` and the CaseSpec it writes from
    (`spec.buoyant_pressure_mode` is the resolved stored mode); every other
    caller lets the rule find the solver and read the stored mode itself."""
    if module is not None:
        family = ''
    else:
        if cmd is None:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver()
        family = getattr(cmd, 'physics_family', '') or ''
        module = getattr(cmd, 'solver_module', '') or ''
    spec_mode = getattr(spec, 'buoyant_pressure_mode', None) if spec is not None else None
    mode = (spec_mode or P) if isinstance(spec_mode, str) else _stored_mode(db)
    if family in ALWAYS_PRGH_FAMILIES:
        return PH_RGH if mode == PH_RGH else P_RGH
    if family not in BUOYANT_CAPABLE_FAMILIES and module not in BUOYANT_CAPABLE_MODULES:
        return P
    if family == 'density_based_compressible':
        return P
    if mode in (P_RGH, PH_RGH):
        return mode
    if _buoyancy_force_on(db):
        return P_BUOYANCY_FORCE
    from foamflow.openfoam.v13.adapters.base import gravity_enabled
    return P_RGH if gravity_enabled() else P


def solves_p_rgh(cmd=None, db=None, spec=None, module=None) -> bool:
    """True when 0/p_rgh is written (and the solver therefore runs buoyant)."""
    return pressure_formulation(cmd, db, spec, module) in (P_RGH, PH_RGH)


def writes_href(cmd=None, db=None, spec=None, module=None) -> bool:
    """constant/hRef is read only by the buoyant formulation (buoyancy.C:48-58)."""
    return solves_p_rgh(cmd, db, spec, module)
