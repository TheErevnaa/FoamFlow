# -*- coding: utf-8 -*-
"""T9-P2b (owner, 2026-11-24): the per-phase Phase type of an Euler-Euler (multiphaseEuler) phase.

OpenFOAM 13 registers seven phase model types (applications/modules/multiphaseEuler/phaseSystem/phaseModels/
phaseModels.C:51-247). The legacy spelling ``multiComponentPhaseModel`` (phaseModels.C:191-199, an alias of
multicomponentPhaseModel) is never offered. A phase with no choice keeps the automatic rule of
phase_properties_euler.PhasePropertiesEuler._build_phase_dict (energy, stationary flag, mixture material,
Per-Phase Sources entry, the Species & Combustion mixture phase), so cases without a choice do not change.

Stored on the phase's own element: the primary (continuous) phase on ``eulerEuler/primaryPhaseType``, a
dispersed phase on its pair with the primary, ``pairs/pair[continuous=primary][dispersed=mid]/phaseType``.
Written by models.multiphase.save (commands/models/multiphase.py), the one path of the dialog and the API.
"""
from __future__ import annotations

from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.region_db import RegionDB

_PHASE_MODELS_C = 'applications/modules/multiphaseEuler/phaseSystem/phaseModels/phaseModels.C'

#: type -> (thermo the type is built on, lines of its typedef in phaseModels.C)
PHASE_TYPES = {
    'purePhaseModel': ('rhoFluidThermo', '51-69'),
    'pureIsothermalPhaseModel': ('rhoFluidThermo', '107-125'),
    'pureStationaryPhaseModel': ('solidThermo', '79-97'),
    'pureStationaryIsothermalPhaseModel': ('solidThermo', '135-153'),
    'multicomponentPhaseModel': ('rhoFluidMulticomponentThermo', '163-181'),
    'multicomponentIsothermalPhaseModel': ('rhoFluidMulticomponentThermo', '201-219'),
    'reactingPhaseModel': ('rhoFluidMulticomponentThermo', '229-247'),
}
TYPE_ORDER = tuple(PHASE_TYPES)
STATIONARY = frozenset({'pureStationaryPhaseModel', 'pureStationaryIsothermalPhaseModel'})
ISOTHERMAL = frozenset({'pureIsothermalPhaseModel', 'pureStationaryIsothermalPhaseModel',
                        'multicomponentIsothermalPhaseModel'})
MULTICOMPONENT = frozenset({'multicomponentPhaseModel', 'multicomponentIsothermalPhaseModel',
                            'reactingPhaseModel'})
REACTING = frozenset({'reactingPhaseModel'})

PRIMARY_TAG = 'primaryPhaseType'
PAIR_TAG = 'phaseType'


def cite(phase_type: str) -> str:
    """'phaseModels.C:<lines>' of a type's typedef (OpenFOAM 13)."""
    return f'{_PHASE_MODELS_C}:{PHASE_TYPES[phase_type][1]}'


def euler_base(rname: str) -> str:
    return RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler'


def _valid(text) -> str:
    text = (text or '').strip()
    return text if text in PHASE_TYPES else ''


def _child_text(element, tag):
    for child in element:
        if child.tag.split('}', 1)[-1] == tag:
            return (child.text or '').strip()
    return ''


def chosen_type_by_mid(rname: str, mid, db=None) -> str:
    """The Phase type chosen for the phase of material ``mid``; '' when none is chosen (automatic)."""
    db = db or CoreDB()
    if mid is None or str(mid) == '':
        return ''
    try:
        base = euler_base(rname)
        primary = str(RegionDB.getMaterial(rname))
        if str(mid) == primary:
            xp = base + '/' + PRIMARY_TAG
            return _valid(db.getValue(xp)) if db.exists(xp) else ''
        if not db.exists(base + '/pairs'):
            return ''
        for pair in db.getElements(base + '/pairs/pair'):
            if _child_text(pair, 'continuous') == primary and _child_text(pair, 'dispersed') == str(mid):
                return _valid(_child_text(pair, PAIR_TAG))
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''
    return ''


def chosen_phase_type(rname: str, phase_name: str, db=None) -> str:
    """The Phase type chosen for the phase named ``phase_name`` (its material's OpenFOAM name); ''."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.v13.vof_clouds import vof_phases      # the region's phases, primary first
    if not phase_name:
        return ''
    db = db or CoreDB()
    try:
        names = [n for n, _p in vof_phases(rname)]
        if phase_name not in names:
            return ''
        primary = RegionDB.getMaterial(rname)
        if MaterialDB.getOpenfoamName(primary) == phase_name:
            return chosen_type_by_mid(rname, primary, db)
        base = euler_base(rname)
        if not db.exists(base + '/pairs'):
            return ''
        for pair in db.getElements(base + '/pairs/pair'):
            if _child_text(pair, 'continuous') != str(primary):
                continue
            dispersed = _child_text(pair, 'dispersed')
            if dispersed and MaterialDB.getOpenfoamName(dispersed) == phase_name:
                return _valid(_child_text(pair, PAIR_TAG))
    except (LookupError, ValueError, TypeError, AttributeError):
        return ''
    return ''


def region_of_euler_xpath(euler: str, db=None) -> str | None:
    """The region whose eulerEuler element is ``euler`` (stand-ins that carry only the xpath)."""
    db = db or CoreDB()
    try:
        for rname in db.getRegions():
            if euler_base(rname) == euler:
                return rname
    except (LookupError, ValueError, TypeError, AttributeError):
        return None
    return None
