#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Which density a function object may name on the current case (W1-A).

OpenFOAM 13 solver modules split on pressure: on the KINEMATIC-pressure modules
below `p` is p/rho and there is no `rho` field registered at all, so

  * forcesBase must be told `rho rhoInf;` plus a `rhoInf` value -- any other
    name is looked up as a field and aborts "Could not find rho"
    (forcesBase.C), for `forces` and `forceCoeffs` alike (GFX-006, FU-012);
  * a volFieldValue `weightField rho;` aborts the same way (D-19).

Every other module carries a `rho` field and keeps `rho rho`.

The producers call these helpers with NO `db` argument: the case is read
through `CoreDBReader()` directly (FF-0114's batch_parameter_leak_scan binds
only that receiver).  Everything case-dependent is imported lazily so this
module imports nothing from the case machinery at load time -- the function
object producers stay importable from anywhere, cycle-free.
"""

KINEMATIC_PRESSURE_MODULES = ('incompressibleFluid', 'incompressibleDenseParticleFluid')

#: sentinel: "resolve the solver module from the loaded case"
CASE = object()


class UnsupportedWeighting(ValueError):
    """A report/monitor whose weighting has no equivalent on this case.

    Raised instead of emitting a dictionary OpenFOAM would abort on (or, worse,
    one that runs and reports a different quantity)."""


def caseSolverModule(rname=None):
    """The loaded case's OpenFOAM 13 solver module, or None when no case is
    loaded / the solver cannot be resolved."""
    try:
        from foamflow.openfoam.solver import findSolver
        return findSolver(rname).solver_module
    except Exception as exc:
        from foamflow.openfoam.generation_report import writer_fault; writer_fault('case_density.caseSolverModule', exc); return None


def _module(solverModule):
    return caseSolverModule() if solverModule is CASE else solverModule


def isKinematicPressureModule(solverModule=CASE) -> bool:
    return _module(solverModule) in KINEMATIC_PRESSURE_MODULES


def caseReferenceDensity() -> float:
    """Reference density (`rhoInf`) of the loaded case."""
    from foamflow.coredb.coredb_reader import CoreDBReader
    from foamflow.coredb.reference_values_db import ReferenceValuesDB
    return float(CoreDBReader().getValue(ReferenceValuesDB.REFERENCE_VALUES_XPATH + '/density'))


def forcesRhoEntries(solverModule=CASE, rhoInf=None) -> dict:
    """`rho` (and, when kinematic, `rhoInf`) entries for a forces/forceCoeffs FO.

    An unknown module keeps `rho rho` (the compressible default).  A kinematic
    module whose reference density cannot be read is REFUSED rather than
    emitted as `rho rho`, which would abort "Could not find rho" (FU-012)."""
    module = _module(solverModule)
    if module not in KINEMATIC_PRESSURE_MODULES:
        return {'rho': 'rho'}
    if rhoInf is None:
        try:
            rhoInf = caseReferenceDensity()
        except Exception as exc:
            raise UnsupportedWeighting(
                f'forces on {module}: p is kinematic and there is no rho field, so the FO needs '
                f'`rho rhoInf` and a reference density, which could not be read ({exc!r})') from exc
    return {'rho': 'rhoInf', 'rhoInf': float(rhoInf)}


def densityWeightField(solverModule=CASE):
    """The density field a weighted volFieldValue may name: 'rho', or None
    when the module registers no rho field (D-19)."""
    return None if isKinematicPressureModule(solverModule) else 'rho'


def pressureIsAbsolute(rname: str | None = None, solverModule=CASE) -> bool:
    """True when the case's `p` field carries the operating pressure (REP-01).

    Mirrors the pressure writer (boundary_conditions/p.py): the operating
    pressure is added to `p` only on a compressible case, or on a thermo fluid
    module whose density follows absolute p (perfectGas/PengRobinsonGas).  A
    kinematic-pressure module never carries it (p is the gauge p/rho).  When the
    case cannot be read the answer is True, the previous behaviour."""
    if isKinematicPressureModule(solverModule):
        return False
    try:
        from foamflow.coredb.general_db import GeneralDB
        if GeneralDB.isCompressible():
            return True
        from types import SimpleNamespace
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.openfoam.boundary_conditions.p import _densityFollowsAbsolutePressure
        bc = SimpleNamespace(_region=SimpleNamespace(rname=rname or ''), _db=CoreDBReader(), _field='p')
        return bool(_densityFollowsAbsolutePressure(bc))
    except Exception as exc:
        from foamflow.openfoam.generation_report import writer_fault; writer_fault('case_density.pressureIsAbsolute', exc); return True


def forcesPRef(referencePressure: float, operatingPressure: float,
               rname: str | None = None, solverModule=CASE) -> float:
    """`pRef` [Pa] for a forces/forceCoeffs FO on the loaded case (REP-01).

    forcesBase integrates (p - pRef/rho(p)) * Sf.  On a kinematic module p is the
    gauge p/rho, so reference + operating (101325) made the pressure force the
    offset times the patch area: pRef is 0 there.  Elsewhere it is the reference
    pressure, plus the operating pressure only when `p` is absolute (the p
    writer's rule), so p - pRef is the gauge pressure on every case."""
    if isKinematicPressureModule(solverModule):
        return 0.0
    if pressureIsAbsolute(rname, solverModule):
        return float(referencePressure) + float(operatingPressure)
    return float(referencePressure)


# --------------------------------------------------------------------------- #
# REP-13: modules with no MIXTURE flow fields.  multiphaseEuler registers U, rho
# (and the momentum transport) once per phase -- U.air, rho.particles -- and no
# mixture U or rho, so a forces FO aborts "Could not find U, p", a
# `weightField rho` volFieldValue aborts "Field rho not found", and the
# single-phase collateral fields (Q, vorticity, y+, ...) abort.  These are
# refused up front with the reason instead of the raw OpenFOAM text; the
# per-phase collateral fields (PhaseCollateralField) remain the route.
# --------------------------------------------------------------------------- #
NO_MIXTURE_FIELD_MODULES = ('multiphaseEuler',)

_FORCES_FO_TYPES = ('forces', 'forceCoeffs')

#: collateral keys (results_api._quantity.COLLATERAL_KEYS) that need the mixture U/rho/turbulence
MIXTURE_COLLATERAL_KEYS = ('heatTransferCoefficient', 'machNumber', 'Q', 'totalPressure', 'vorticity',
                           'wallHeatFlux', 'wallShearStress', 'wallYPlus')


def hasMixtureFlowFields(solverModule=CASE) -> bool:
    return _module(solverModule) not in NO_MIXTURE_FIELD_MODULES


def _noMixtureReason(module, what: str) -> str:
    return (f'{what} needs the mixture velocity U and density rho, but {module} solves U and rho '
            f'per phase (e.g. U.<phase>) and has no mixture field')


def refuseMixtureFields(name: str, fo: dict, solverModule=CASE) -> None:
    """Raise UnsupportedWeighting when `fo` needs a mixture field the case lacks."""
    module = _module(solverModule)
    if module not in NO_MIXTURE_FIELD_MODULES or not isinstance(fo, dict):
        return
    foType = fo.get('type')
    if foType in _FORCES_FO_TYPES and not fo.get('phase'):
        raise UnsupportedWeighting(_noMixtureReason(module, f'{name}: a force report'))
    weights = [fo.get('weightField')] + list(fo.get('weightFields') or [])
    if foType == 'volFieldValue' and 'rho' in [str(w) for w in weights if w]:
        raise UnsupportedWeighting(
            _noMixtureReason(module, f'{name}: a density-weighted {fo.get("operation")}')
            + '; use the unweighted operation')


def mixtureCollateralRefusals(solverModule=CASE) -> dict:
    """{collateral key: why it is unavailable} on a module with no mixture fields."""
    module = _module(solverModule)
    if module not in NO_MIXTURE_FIELD_MODULES:
        return {}
    reason = f'{module} has no mixture U or rho; use the per-phase field'
    return {key: reason for key in MIXTURE_COLLATERAL_KEYS}


# --------------------------------------------------------------------------- #
# FA-A58-13 / FA-A55-11: the density that turns the kinematic p of the loaded
# case into Pa.  incompressibleDenseParticleFluid stores p as p/rhoc with
# rhoc = rho.<continuousPhaseName> read from physicalProperties
# (incompressibleDenseParticleFluid.C:142-152), which FoamFlow writes from the
# material density (physical_properties.py, case_density); incompressibleFluid
# has no density of its own, so the reference density is the convention there.
# --------------------------------------------------------------------------- #
def kinematicPressureDensity(solverModule=CASE) -> float:
    """Density [kg/m³] that multiplies the case's kinematic p to give Pa."""
    if _module(solverModule) == 'incompressibleDenseParticleFluid':
        from foamflow.coredb.coredb_reader import CoreDBReader
        from foamflow.coredb.region_db import RegionDB
        from foamflow.openfoam.constant.case_density import case_density
        db = CoreDBReader()
        regions = list(db.getRegions()) or ['']
        rname = regions[0]
        return float(case_density(db, rname, RegionDB.getMaterial(rname)))
    return caseReferenceDensity()


def pressureRhoEntries(solverModule=CASE) -> dict:
    """`rho rhoInf; rhoInf <density>;` for a `pressure` FO on a kinematic module.

    v13 pressure.C:66-78 scales a kinematic p by rhoInf, which is read only when
    `rho rhoInf` is given (pressure.C:223-226) and is 1 otherwise (:203); the
    result is written with pressure dimensions either way.  Without these
    entries totalPressure was the kinematic number labelled Pa.  {} on a module
    whose p is already a pressure, or when the density cannot be read."""
    if not isKinematicPressureModule(solverModule):
        return {}
    try:
        rhoInf = kinematicPressureDensity(solverModule)
    except Exception:   # noqa: BLE001 - no case loaded: keep v13's default
        return {}
    if not rhoInf > 0:
        return {}
    return {'rho': 'rhoInf', 'rhoInf': float(rhoInf)}
