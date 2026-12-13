# -*- coding: utf-8 -*-
"""T8-S2: shared rules for "which equations does the selected v13 module solve".

D5 energy  -- `solves_energy()`. Read by system/fv_schemes.py (div(phi,h|e|K))
              and system/fv_solution.py (the h/e solvers and residual controls).
              The module decides, not the Energy switch alone:
              * fluid / multicomponentFluid / XiFluid validate and solve h or e
                unconditionally: applications/modules/fluid/fluid.C:56
                `thermo.validate(type(), "h", "e")`,
                multicomponentFluid/thermophysicalPredictor.C:83-84
                (`fvc::div(phi, K)` in the energy equation), XiFluid derives from
                isothermalFluid and solves he in its thermophysicalPredictor.
              * shockFluid and the compressible VoF modules solve their energy
                equation unconditionally too.
              * isothermalFluid, incompressibleFluid, the incompressible VoF /
                driftFlux modules solve none.
              The Energy switch still turns energy on for the families that
              choose their module from it (capability_registry: energy on ->
              fluid, off -> isothermalFluid / incompressibleFluid).

D8 radiation -- `radiation_active(db, rname)`. Read by system/fv_solution.py
              (the "G.*" solver). The radiation fvModel is the only thing that
              solves G, and it is constructed from the region's single thermo
              registered as "physicalProperties"
              (src/radiationModels/fvModels/radiation/radiation.C:64); the
              multiphase modules register one thermo per phase or none, so no
              radiation runs there (constant/fv_models_constant.radiationHasAThermo,
              which the fvModels writer already applies).
"""
from __future__ import annotations

ENERGY_SOLVING_MODULES = frozenset({
    'fluid', 'multicomponentFluid', 'XiFluid', 'shockFluid',
    'compressibleVoF', 'compressibleMultiphaseVoF'})


def solves_energy(db=None, cmd=None) -> bool:
    """True when the selected module solves an energy equation (h or e)."""
    from foamflow.coredb.models_db import ModelsDB
    try:
        if ModelsDB.isEnergyModelOn(db):
            return True
    except Exception as exc:  # noqa: BLE001 - an unreadable switch leaves the module to decide
        __import__('foamflow.openfoam.generation_report', fromlist=['writer_fault']).writer_fault('solved_equations.solves_energy.switch', exc)
    try:
        if cmd is None:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver()
        return (getattr(cmd, 'solver_module', '') in ENERGY_SOLVING_MODULES
                or getattr(cmd, 'physics_family', '') == 'conjugate_heat_transfer')
    except Exception as exc:  # noqa: BLE001
        from foamflow.openfoam.generation_report import writer_fault
        writer_fault('solved_equations.solves_energy', exc)
        return False


def radiation_active(db=None, rname: str = '') -> bool:
    """True when region `rname` really runs radiation (and so solves G for P1)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.models_db import ModelsDB
    if db is None:
        db = coredb.CoreDB()
    if not (ModelsDB.isRadiationModelOn() and ModelsDB.isEnergyModelOn(db)):
        return False
    from foamflow.openfoam.constant.fv_models_constant import radiationHasAThermo
    return bool(radiationHasAThermo(db, rname or ''))


# T8-S2 (sweep area 4, cluster A4-1): energy off on the compressibleVoF module.
# compressibleVoF solves T on every time step (OpenFOAM 13 applications/modules/
# compressibleVoF/thermophysicalPredictor.C:35-97, TEqn.solve() at :97; compressibleVoF.H:230),
# so an "energy off" case writes T as a calculated placeholder that the energy
# equation cannot assemble. v13 has no isothermal compressible two-phase VoF module.
# compressibleMultiphaseVoF is kept as before (its energy-off T gets zeroGradient
# patches, boundary_conditions/t.py:37-49).
ENERGY_OFF_COMPRESSIBLE_VOF_MESSAGE = (
    'the compressibleVoF module always solves the energy equation (OpenFOAM 13 '
    'compressibleVoF/thermophysicalPredictor.C:35-97), so its temperature needs real boundary '
    'conditions; v13 has no isothermal compressible two-phase VoF module. Turn Energy on in '
    'Setup > Models, or choose Incompressible flow in Setup > General for an isothermal VoF case.')


# Owner decision 2026-11-23: energy off is never allowed for a compressible
# multiphase VoF module (no PIMPLE `thermophysics no` either).
ENERGY_OFF_COMPRESSIBLE_MULTIPHASE_VOF_MESSAGE = (
    'the compressibleMultiphaseVoF module always solves the energy equation (OpenFOAM 13 '
    'compressibleMultiphaseVoF/thermophysicalPredictor.C:35-62), so its temperature needs real '
    'boundary conditions; v13 has no isothermal compressible multiphase VoF module. Turn Energy on in '
    'Setup > Models, or choose Incompressible flow in Setup > General for an isothermal VoF case.')

# module -> (energy save reason code, stated reason)
ENERGY_OFF_REFUSED_MODULES = {
    'compressibleVoF': ('compressible_vof', ENERGY_OFF_COMPRESSIBLE_VOF_MESSAGE),
    'compressibleMultiphaseVoF': ('compressible_multiphase_vof', ENERGY_OFF_COMPRESSIBLE_MULTIPHASE_VOF_MESSAGE),
}


def energy_off_refusal(cmd=None):
    """(reason code, message) when the case's module cannot run with energy off, else None.
    The one rule read by models.energy.save, the general and multiphase saves and Generate."""
    try:
        if cmd is None:
            from foamflow.openfoam.solver import findSolver
            cmd = findSolver()
        return ENERGY_OFF_REFUSED_MODULES.get(getattr(cmd, 'solver_module', '') or '')
    except Exception as exc:  # noqa: BLE001 - recorded; an unresolvable solver is judged by the writers
        from foamflow.openfoam.generation_report import writer_fault
        writer_fault('solved_equations.energy_off_refusal', exc)
        return None


def energy_off_unrunnable_compressible_vof(cmd=None) -> bool:
    """True when the case runs a compressible VoF module, which cannot run with energy off."""
    return energy_off_refusal(cmd) is not None
