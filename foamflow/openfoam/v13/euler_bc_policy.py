#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Euler-Euler (multiphaseEuler) boundary-condition policy helpers.

A small read-only layer so every per-phase field writer (``p_rgh``,
``T.<phase>``, ``U.<phase>``, ``alpha.<phase>``, ``Theta.<phase>``) makes the
same multiphase-appropriate BC choices instead of falling back to the
single-phase / VoF logic that produces solver-incompatible fields
(``totalPressure``/``inletOutletTotalTemperature``/``pressureInletOutletVelocity``).

Every consumer gates its Euler-specific behaviour on :func:`is_multiphase_euler`
so no other solver family is affected.
"""
from __future__ import annotations

_EPS = 1e-9


def is_multiphase_euler(cmd=None, rname=None) -> bool:
    """True when region ``rname`` (None: the case command) runs multiphaseEuler."""
    try:
        from foamflow.openfoam.solver import findSolver
        if cmd is None:
            cmd = findSolver(rname)
        if cmd is None:
            return False
        if getattr(cmd, 'solver_module', None) == 'multiphaseEuler':
            return True
        return getattr(cmd, 'physics_family', None) == 'euler_euler'
    except Exception as exc:
        from foamflow.openfoam.generation_report import writer_fault; writer_fault('euler_bc_policy.is_multiphase_euler', exc); return False


def is_dense_particle_carrier(cmd=None, rname=None) -> bool:
    """True when the active solver is the dense Lagrangian particle family
    (incompressibleDenseParticleFluid). Its carrier-phase inlet (a fluidised-bed
    gas distributor) may use interstitialInletVelocity — the superficial inlet
    velocity divided by the local carrier fraction alpha.<phase>."""
    try:
        from foamflow.openfoam.solver import findSolver
        if cmd is None:
            cmd = findSolver(rname)
        if cmd is None:
            return False
        if getattr(cmd, 'solver_module', None) == 'incompressibleDenseParticleFluid':
            return True
        return getattr(cmd, 'physics_family', None) in ('dpm_dense_mppic', 'dpm_dense_colliding')
    except Exception as exc:
        from foamflow.openfoam.generation_report import writer_fault; writer_fault('euler_bc_policy.is_dense_particle_carrier', exc); return False


def phase_name(field_object) -> str | None:
    """Phase suffix of a phase-qualified field object (``particles`` for ``T.particles``)."""
    try:
        obj = field_object._header.get('object', '')
    except Exception:
        return None
    return obj.split('.', 1)[1] if obj and '.' in obj else None


def phase_mid(rname, name):
    """Reverse-map an OpenFOAM phase name back to its material id."""
    if not name:
        return None
    try:
        from foamflow.coredb.region_db import RegionDB
        from foamflow.coredb.material_db import MaterialDB
        primary = RegionDB.getMaterial(rname)
        for mid in [primary] + list(RegionDB.getSecondaryMaterials(rname)):
            if MaterialDB.getOpenfoamName(mid) == name:
                return mid
    except Exception as exc:
        from foamflow.openfoam.generation_report import writer_fault; writer_fault('euler_bc_policy.phase_mid', exc); return None
    return None


def is_continuous(rname, mid) -> bool:
    try:
        from foamflow.coredb.region_db import RegionDB
        return str(mid) == str(RegionDB.getMaterial(rname))
    except Exception as exc:
        from foamflow.openfoam.generation_report import writer_fault; writer_fault('euler_bc_policy.is_continuous', exc); return False


def granular_config(rname, mid):
    """GranularPhaseConfig for a dispersed phase with kinetic theory enabled, else None."""
    try:
        from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
        return GranularPhaseConfig.forDispersedPhase(rname, mid)
    except Exception as exc:
        from foamflow.openfoam.generation_report import writer_fault; writer_fault('euler_bc_policy.granular_config', exc); return None


def is_kinetic_theory(rname, mid) -> bool:
    """FA-A19-3: a granular phase whose model is kinetic theory (JohnsonJackson wall laws, Theta)."""
    cfg = granular_config(rname, mid)
    return cfg is not None and cfg.model == 'kineticTheory'


def phase_role(rname, mid) -> str:
    """``continuous`` (primary), ``granular`` (dispersed + kinetic theory), or ``dispersed``."""
    if is_continuous(rname, mid):
        return 'continuous'
    if granular_config(rname, mid) is not None:
        return 'granular'
    return 'dispersed'


def _boundary_fraction(rname, mid, bcid):
    """Configured per-phase inlet volume fraction at a patch, or None if unset."""
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        from foamflow.coredb.coredb_reader import CoreDBReader
        db = CoreDBReader()
        v = db.getValue(
            BoundaryDB.getXPath(bcid) + f'/volumeFractions/volumeFraction[material="{mid}"]/fraction')
        return float(v)
    except Exception as exc:
        from foamflow.openfoam.generation_report import writer_fault; writer_fault('euler_bc_policy._boundary_fraction', exc); return None


def phase_participates(rname, mid) -> bool:
    """True if the phase crosses flowing boundaries at all.

    Every phase of the mixture does. This used to require the phase to be
    continuous or injected somewhere (fraction > eps), on the reasoning that a
    dispersed phase never injected -- a fluidised-bed solid -- does not leave.
    That is too strong: a phase can be CREATED inside the domain and still flow
    out. wallBoiling's vapour starts at alpha 0 and is never injected, yet its
    outlet is `inletOutlet` in the tutorial.

    Measured over every OpenFOAM 13 tutorial, on outlet-like patches: 247
    `alpha.<phase>` entries are `inletOutlet` and 52 are `zeroGradient`. So
    zeroGradient is the minority case, and it is already expressible -- the
    per-patch "Calculated backflow" control decides the form for T and alpha
    alike. Gating on injection here silently OVERRODE that control, so a user
    who asked for backflow at an outlet did not get it for these phases.

    The inlet side keeps its gate: :func:`phase_enters_patch` is a genuine
    per-patch signal (how much of each phase is injected there) and is verified
    against the tutorials.
    """
    return True


def phase_enters_patch(rname, mid, bcid) -> bool:
    """True if the phase is injected at THIS inlet patch (configured fraction > eps).

    This is the per-patch inlet signal (use it for inlet BC choices). For outlet
    BC choices use :func:`phase_participates` instead — an outlet's configured
    fraction is 0/absent even for a phase that flows out, so it must not be read
    as "does not participate". No per-phase inlet velocity signal exists today.
    """
    if is_continuous(rname, mid):
        return True
    f = _boundary_fraction(rname, mid, bcid)
    return f is not None and f > _EPS


# --------------------------------------------------------------------------- #
# MRMP (FF-0841): the temperature condition of a coupled region interface.
#
# v13 truth (tag 20260212):
# - multiphaseEuler registers no mixture T, only T.<phase>; every T.<phase> on a coupled interface is
#   multiphaseCoupledTemperature (multiRegion/CHT/wallBoiling 0/fluid/T.liquid, T.gas; the class is in the
#   multiphaseEuler thermophysicalTransport library, ...FvPatchScalarField.H:97). A plain coupledTemperature
#   there aborts: the region has no single thermophysicalTransport object to take kappa from.
# - the side facing a multiphaseEuler region names that region's temperature in Tnbr, which exists only per
#   phase: `Tnbr T.<primary phase>` (wallBoiling 0/solid/T:25 `Tnbr T.liquid`; multiphaseCoolingCylinder2D
#   0/solid/T:25 `Tnbr T.water`). multiphaseCoupledTemperature sums over the phases, so which phase is named
#   does not change the coupling (...FvPatchScalarField.C:104-124).
# - every other region (fluid, compressibleVoF mixture T, solid) keeps coupledTemperature with `Tnbr T`
#   (VoFcoolingCylinder2D 0/fluid/T; its T.<phase> fields are `calculated`, written by the VoF adapter).
# --------------------------------------------------------------------------- #
def temperature_field_name(rname) -> str:
    """The temperature field region ``rname`` registers for a neighbour's Tnbr: 'T', or 'T.<primary phase>'
    in a multiphaseEuler region (it has no mixture T)."""
    if rname is None or not is_multiphase_euler(rname=rname):
        return 'T'
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    return 'T.' + MaterialDB.getOpenfoamName(RegionDB.getMaterial(rname))


def coupled_temperature_type(rname) -> str:
    """'multiphaseCoupledTemperature' in a multiphaseEuler region, else 'coupledTemperature'."""
    return 'multiphaseCoupledTemperature' if is_multiphase_euler(rname=rname) else 'coupledTemperature'


def neighbour_region(db, xpath):
    """The region of the boundary coupled to the boundary at ``xpath`` (its coupledBoundary), or None."""
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        if not db.exists(xpath + '/coupledBoundary'):
            return None
        nbcid = db.getValue(xpath + '/coupledBoundary')
        return BoundaryDB.getBoundaryRegion(nbcid) if nbcid else None
    except Exception as exc:  # noqa: BLE001 - no neighbour: Tnbr keeps the v13 default T
        from foamflow.openfoam.generation_report import writer_fault; writer_fault('euler_bc_policy.neighbour_region', exc); return None


def interface_temperature(rname, nbr_rname) -> tuple:
    """(type, Tnbr) of a coupled-interface temperature patch of region ``rname`` facing ``nbr_rname``."""
    return coupled_temperature_type(rname), temperature_field_name(nbr_rname)


# AB1.C2-FIX2 F1 (owner decision 1, 2026-12-06): a free-stream patch on a multiphaseEuler region. v13
# freestreamPressure reads the velocity by name, default "U" (freestreamPressureFvPatchScalarField.C:41,
# :104-108), and multiphaseEuler registers only U.<phase> (MovingPhaseModel.C:129): without "U U.<phase>" the
# first p_rgh update stops with "request for volVectorField U ... failed" (v13 test runs, c2fix2/F1/summary_base.txt
# Cn). The boundary picks the phase (freeStream/velocityPhase, a material id); empty = the continuous phase.
FREE_STREAM_VELOCITY_PHASE = '/freeStream/velocityPhase'


def free_stream_velocity_phases(rname, db=None) -> list:
    """Material ids of the phases of ``rname`` that carry a velocity field (the stationary ones have none), the
    continuous phase first."""
    from foamflow.coredb.stress_model_db import StressModelDB
    from foamflow.openfoam.v13.adapters.multiphase_euler import _stationaryPhase
    mids = [str(m) for m in StressModelDB.phaseMaterials(rname)]   # fx12 (T9 C2, D10): primary first, then secondaries
    return [m for m in mids if not _stationaryPhase(rname, m)]


def free_stream_velocity_phase(rname, stored) -> str:
    """The material id whose U.<phase> a free-stream p_rgh follows: ``stored`` when it is a moving phase of the
    region, the continuous phase when ``stored`` is empty. ValueError (the reason and what makes it accepted) for a
    stored id that is not a moving phase of the region; never silently replaced."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.coredb.region_db import RegionDB
    stored = str(stored or '').strip()
    phases = free_stream_velocity_phases(rname)
    if not stored:
        return str(RegionDB.getMaterial(rname))
    if stored in phases:
        return stored
    names = ', '.join(f'"{MaterialDB.getName(m)}"' for m in phases)
    raise ValueError(f'the free-stream velocity phase (material {stored}) is not a moving phase of region "{rname}"; '
                     f'freestreamPressure follows the velocity of one phase (U U.<phase>). Accepted once one of '
                     f'{names} is chosen, or the choice is left empty (the continuous phase).')
