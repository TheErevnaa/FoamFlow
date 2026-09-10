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


def is_multiphase_euler(cmd=None) -> bool:
    """True when the active solver is the Euler-Euler (multiphaseEuler) family."""
    try:
        from foamflow.openfoam.solver import findSolver
        if cmd is None:
            cmd = findSolver()
        if cmd is None:
            return False
        if getattr(cmd, 'solver_module', None) == 'multiphaseEuler':
            return True
        return getattr(cmd, 'physics_family', None) == 'euler_euler'
    except Exception:
        return False


def is_dense_particle_carrier(cmd=None) -> bool:
    """True when the active solver is the dense Lagrangian particle family
    (incompressibleDenseParticleFluid). Its carrier-phase inlet (a fluidised-bed
    gas distributor) may use interstitialInletVelocity — the superficial inlet
    velocity divided by the local carrier fraction alpha.<phase>."""
    try:
        from foamflow.openfoam.solver import findSolver
        if cmd is None:
            cmd = findSolver()
        if cmd is None:
            return False
        if getattr(cmd, 'solver_module', None) == 'incompressibleDenseParticleFluid':
            return True
        return getattr(cmd, 'physics_family', None) in ('dpm_dense_mppic', 'dpm_dense_colliding')
    except Exception:
        return False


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
    except Exception:
        return None
    return None


def is_continuous(rname, mid) -> bool:
    try:
        from foamflow.coredb.region_db import RegionDB
        return str(mid) == str(RegionDB.getMaterial(rname))
    except Exception:
        return False


def granular_config(rname, mid):
    """GranularPhaseConfig for a dispersed phase with kinetic theory enabled, else None."""
    try:
        from foamflow.openfoam.constant.granular_phase import GranularPhaseConfig
        return GranularPhaseConfig.forDispersedPhase(rname, mid)
    except Exception:
        return None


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
    except Exception:
        return None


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
