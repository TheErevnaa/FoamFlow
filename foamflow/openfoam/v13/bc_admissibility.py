#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Can OpenFOAM v13 run this boundary condition on this case?

Two patch types the GUI offers depend on objects only some solver modules
create. This module holds one predicate for each. The dialog uses it to grey
the choice out with the reason, and the writer uses it to refuse. A case that
v13 would abort on is never written.

waveTransmissive (FF-P006 b9-2 F1)
    `waveTransmissiveFvPatchField::advectionSpeed` looks up the volScalarField
    `psi` (waveTransmissiveFvPatchField.C:85-87). Only `fluidThermo`
    registers `psi` (fluidThermo.C:52, as `phasePropertyName("psi", phase)`).
    Single-phase modules built on it have one: isothermalFluid, fluid,
    multicomponentFluid, XiFluid, shockFluid. incompressibleFluid has no thermo,
    and VoF and Euler name it per phase (`psi.water`), so the lookup of `psi` is
    a FatalError. The base `advective` updateCoeffs accepts only Euler,
    CrankNicolson, backward and localEuler ddt schemes
    (advectiveFvPatchField.C:236-242, :283-289). Any other scheme, including
    the steadyState a steady single-phase case writes, is a FatalError.

prghTotalHydrostaticPressure (FF-P006 b9-2 F2)
    The type reads `ph_rgh` (prghTotalHydrostaticPressureFvPatchScalarField.C
    :95-96). v13 creates `ph_rgh` only inside `hydrostaticInitialisation`
    (hydrostaticInitialisation.C:51-61). Of the solver modules, only
    `isothermalFluid` calls it (isothermalFluid.C:195). `fluid`,
    `multicomponentFluid` and `XiFluid` derive from isothermalFluid. shockFluid
    includes the header but never calls it. No VoF or Euler module has
    `ph_rgh`. Supplying the field inside the family is FF-0097's job
    (hydrostatic_pressure.py). This predicate only answers whether the module
    can have `ph_rgh` at all.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Solver modules whose (single-phase) thermo registers `psi`.
PSI_MODULES = frozenset({
    'isothermalFluid', 'fluid', 'multicomponentFluid', 'XiFluid', 'shockFluid',
    # CHT: every fluid region runs a fluid/multicomponentFluid solver.
    'multiRegion',
})

# Modules derived from isothermalFluid, the only caller of
# hydrostaticInitialisation and so the only ones that can have ph_rgh.
PH_RGH_MODULES = frozenset({
    'isothermalFluid', 'fluid', 'multicomponentFluid', 'XiFluid', 'multiRegion',
})

# The ddt schemes advectiveFvPatchField::updateCoeffs accepts.
ADVECTIVE_DDT_SCHEMES = frozenset({'Euler', 'CrankNicolson', 'backward', 'localEuler'})


def _solverModule(rname=None) -> str:
    from foamflow.openfoam.solver import findSolver
    return findSolver(rname).solver_module or ''


def _caseDdtScheme(db) -> str:
    """The default ddt scheme fv_schemes.py writes for this case.

    Mirrors FvSchemes._constructDdtSchemes and _generateShockFluid.
    """
    from foamflow.coredb.general_db import GeneralDB
    from foamflow.coredb.numerical_db import NumericalDB
    from foamflow.openfoam.solver import allRoundSolver, is_density_based
    try:
        time = db.getValue('/numericalConditions/discretizationSchemes/time')
    except (LookupError, ValueError, TypeError):
        time = ''
    if time == 'localEuler' or _effectiveDdt(db) != time:  # an override row wins
        return _effectiveDdt(db)
    transient = GeneralDB.isTimeTransient()
    if is_density_based():
        return 'Euler' if transient else 'localEuler'
    if transient:
        return NumericalDB.TIME_CHOICE_TO_DDT_SCHEME.get(time, 'Euler')
    return 'localEuler' if allRoundSolver() else 'steadyState'


def waveTransmissiveBlocker(db=None) -> Optional[str]:
    """None when v13 can run waveTransmissive on this case, else the reason."""
    from foamflow.coredb import coredb
    if db is None:
        db = coredb.CoreDB()
    try:
        module = _solverModule()
    except Exception:
        logger.debug('solver lookup failed', exc_info=True)
        module = ''
    if module not in PSI_MODULES:
        return ('Non-reflecting (waveTransmissive) needs a single-phase compressible '
                'case: OpenFOAM v13 reads the compressibility field psi, which the '
                f'"{module or "current"}" solver does not create.')
    try:
        ddt = _caseDdtScheme(db)
    except Exception:
        logger.debug('ddt scheme lookup failed', exc_info=True)
        ddt = 'steadyState'
    if ddt not in ADVECTIVE_DDT_SCHEMES:
        return ('Non-reflecting (waveTransmissive) needs a transient or '
                'local-time-stepping run: OpenFOAM v13 rejects it under the '
                f'{ddt} time scheme.')
    return None


def totalHydrostaticBlocker() -> Optional[str]:
    """None when the solver module can have ph_rgh, else the reason."""
    try:
        module = _solverModule()
    except Exception:
        logger.debug('solver lookup failed', exc_info=True)
        module = ''
    if module not in PH_RGH_MODULES:
        return ('Total hydrostatic (prghTotalHydrostaticPressure) needs ph_rgh, '
                'which OpenFOAM v13 creates only in the isothermalFluid solver family '
                f'(fluid, multicomponentFluid, XiFluid), not in "{module or "current"}".')
    return None


def _effectiveDdt(db) -> str:
    """The ddt default fvSchemes writes when a Scheme Overrides row sets it.

    FF-0162 follow-up: FvSchemes applies the override rows last, so a
    `ddt / default` row is the word advectiveFvPatchField reads. Without it a
    transient case with a steadyState row passed this gate and v13 stopped
    with "steadyState on patch outlet" (test_52_angledDuct). Head words never
    collide with the combo's own values except localEuler, which reads the same
    either way, so `!= time` means an override row decided it.
    """
    from foamflow.openfoam.system.writers.fv_solution_writers import _effective_ddt_default
    return _effective_ddt_default(db)


# T8-S6 (A5-3, A6-1): the default ddt scheme is the one rule fvSchemes and fvSolution read
# (fv_solution_writers._effective_ddt_default, override rows included), not a third mirror.
def _caseDdtScheme(db) -> str:  # noqa: F811 -- T8-S6 end-of-file override
    from foamflow.openfoam.system.writers.fv_solution_writers import _effective_ddt_default
    return _effective_ddt_default(db) or 'Euler'


# OD-x2 (FF-H1361, owner answer Q2 2026-11-27): the potential free surface is an explicit outlet form
# (pressureOutlet/prghForm = freeSurface), never the automatic form of a pressure inlet or outlet. A plain
# isothermalFluid pressure outlet with gravity is prghPressure carrying the stated pressure, as on every other
# buoyant p_rgh module (tutorials/fluid/hotRoomComfort/0/p_rgh outlet: prghPressure p $internalField;
# PrghPressureFvPatchScalarField.C:103-106, p_rgh = p - rho*(g.Cf - ghRef)). The free surface is the pair
# waveSurfacePressure (p_rgh = -rho*g.zeta, waveSurfacePressureFvPatchScalarField.C:205) and
# pressureInletOutletParSlipVelocity, as tutorials/isothermalFluid/potentialFreeSurfaceOscillatingBox/0/p_rgh:23-27
# and 0/U:23-27 write it. It is offered only where v13 runs it:
#  - the isothermalFluid module (the only potentialFreeSurface tutorials, applications/modules/isothermalFluid);
#  - gravity on (waveSurfacePressureFvPatchScalarField.C:202 looks up g);
#  - a transient Euler, CrankNicolson or backward ddt scheme (C:38-49 ddtSchemeTypeNames_; any other scheme is
#    a FatalError, C:192-197);
#  - a liquid: the equation of state has psi = 0 (rhoConst in the tutorial's constant/physicalProperties), the
#    rule of Q2-B FF-H1327 (boundary_conditions/p.py potentialFreeSurface).
FREE_SURFACE_FORM = 'freeSurface'
FREE_SURFACE_DDT = ('Euler', 'CrankNicolson', 'backward')
FREE_SURFACE_ACCEPTED = ('Accepted on an isothermalFluid case (compressible flow, energy off) with gravity on, a '
                         'transient Euler, CrankNicolson or backward time scheme and a liquid of constant density; '
                         'otherwise use the Automatic form, which writes the stated outlet pressure.')


def freeSurfaceBlocker(rname: str = '') -> Optional[str]:
    """None when the free-surface outlet form can run on this case (region ``rname``), else the reason."""
    from foamflow.coredb import coredb
    from foamflow.coredb.general_db import GeneralDB
    head = 'The free-surface outlet (waveSurfacePressure with pressureInletOutletParSlipVelocity)'
    try:
        module = _solverModule(rname or None)
    except Exception:
        logger.debug('solver lookup failed', exc_info=True)
        module = ''
    if module != 'isothermalFluid':
        return (f'{head} is a condition of the OpenFOAM 13 isothermalFluid module '
                f'(tutorials/isothermalFluid/potentialFreeSurfaceOscillatingBox); this case runs '
                f'"{module or "another module"}". {FREE_SURFACE_ACCEPTED}')
    try:  # the one D7 rule (v13/pressure_formulation.py): is 0/p_rgh written?
        from foamflow.openfoam.v13 import pressure_formulation as _pf
        buoyant = _pf.solves_p_rgh()
    except Exception:
        logger.debug('pressure formulation probe failed', exc_info=True)
        buoyant = False
    if not buoyant:
        return (f'{head} is a p_rgh condition that reads g (waveSurfacePressureFvPatchScalarField.C:202, :205); '
                f'this case solves p, not p_rgh (gravity off). {FREE_SURFACE_ACCEPTED}')
    ddt = ''
    if GeneralDB.isTimeTransient():
        try:
            ddt = (str(_caseDdtScheme(coredb.CoreDB()) or '').split() or [''])[0]
        except Exception:
            logger.debug('ddt probe failed', exc_info=True)
            ddt = ''
    if ddt not in FREE_SURFACE_DDT:
        return (f'{head} integrates the surface height in time with an Euler, CrankNicolson or backward ddt '
                f'scheme only (waveSurfacePressureFvPatchScalarField.C:38-49, :192-197); this case uses '
                f'"{ddt or "steadyState"}". {FREE_SURFACE_ACCEPTED}')
    from foamflow.openfoam.boundary_conditions.p import potentialFreeSurface
    if not potentialFreeSurface(rname):
        return (f'{head} is the free surface of a liquid (psi = 0: rhoConst in the tutorial\'s '
                f'constant/physicalProperties); this region\'s equation of state is compressible. '
                f'{FREE_SURFACE_ACCEPTED}')
    return None


def isFreeSurfaceOutlet(db, xpath) -> bool:
    """The boundary at ``xpath`` is a pressure outlet whose form is the explicit free surface."""
    if not xpath:
        return False
    leaf = xpath + '/pressureOutlet/prghForm'
    try:
        return db.exists(leaf) and (db.getValue(leaf) or '') == FREE_SURFACE_FORM
    except (LookupError, ValueError, TypeError):
        return False
