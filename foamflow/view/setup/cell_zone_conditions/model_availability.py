#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Conservative availability policy for cell-zone controls (Phase 5 track A).

Pure, GUI-free functions that decide which zone types and advanced
``constant/fvModels`` controls to OFFER for a given region and solver family.

Guiding rule: FAIL OPEN. On any uncertainty (solver detection raises, unknown
physics family, region lookup fails) everything stays visible, so this policy can
only ever hide controls we are CONFIDENT are invalid. A control is hidden only
when a positive negative-signal is available (e.g. the region is definitely a
solid). The dialog layers a "show all" escape hatch and a "show if already
enabled" rule on top, so gating never makes an existing case uneditable.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Availability:
    """Whether a control should be offered, and why."""
    visible: bool
    reason: str = ''


def _safe_bool(fn):
    """Call a 0-arg predicate; return its bool, or None if it raises/None.

    None means "could not determine" and is treated as fail-open by callers."""
    try:
        result = fn()
    except Exception:
        return None
    return None if result is None else bool(result)


def _region_is_solid(rname):
    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        return bool(CoreDBReader().getRegionProperties(rname).isSolid())
    except Exception:
        return None  # unknown -> fail open


def _solver_predicate(name):
    """Safely evaluate a named predicate from foamflow.openfoam.solver."""
    def call():
        from foamflow.openfoam import solver
        return getattr(solver, name)()
    return _safe_bool(call)


def _models_predicate(name):
    def call():
        from foamflow.coredb.models_db import ModelsDB
        return getattr(ModelsDB, name)()
    return _safe_bool(call)


def _hide_if(condition, reason):
    """Hide only on a confident True; any None/False keeps it visible."""
    return Availability(visible=not (condition is True), reason=reason if condition is True else '')


@dataclass(frozen=True)
class CellZoneAvailability:
    zone_types: dict          # 'none'|'mrf'|'porous'|'actuatorDisk' -> Availability
    advanced_models: dict     # advanced constant/fvModels controls -> Availability


def availability_for(rname) -> CellZoneAvailability:
    """Compute the conservative availability policy for a region's cell zones."""
    solid = _region_is_solid(rname)                       # True/False/None
    energy = _models_predicate('isEnergyModelOn')         # True/False/None
    multiphase = _models_predicate('isMultiphaseModelOn')
    species = _models_predicate('isSpeciesModelOn')
    structural = _solver_predicate('is_structural_solid')
    film = _solver_predicate('is_film_region_solver')
    dpm = _solver_predicate('is_dense_particle_solver')

    is_solid = (solid is True)
    # Solvers for which fluid zone types make no sense.
    non_fluid_solver = (structural is True) or (film is True) or (dpm is True)

    zone_types = {
        'none': Availability(True),
        'mrf': _hide_if(is_solid or non_fluid_solver,
                        'MRF applies to rotating fluid regions'),
        'porous': _hide_if(is_solid, 'Porous zones apply to fluid regions'),
        'actuatorDisk': _hide_if(is_solid, 'Actuation disks apply to fluid regions'),
    }

    # massSource is valid for multiphase (multiphaseEuler) AND multicomponent /
    # species cases (e.g. multicomponentFluid/filter, with no phase key). Hide
    # only when we are confident neither applies.
    mass_hidden = (multiphase is False) and (species is False)

    advanced_models = {
        'volumeBlockage': _hide_if(is_solid, 'Volume blockage applies to fluid regions'),
        'solidBlockage': _hide_if(is_solid, 'Volume blockage applies to fluid regions'),
        'volumeSource': _hide_if(is_solid, 'Volume source applies to fluid regions'),
        'solidThermalEquilibrium': _hide_if(energy is False,
                                            'Requires the energy model'),
        'massSource': Availability(
            visible=not mass_hidden,
            reason='' if not mass_hidden else 'massSource applies to multiphase / multicomponent cases'),
    }

    return CellZoneAvailability(zone_types=zone_types, advanced_models=advanced_models)
