# -*- coding: utf-8 -*-
"""T9-P2b (owner, 2026-11-24): the save-time rules of the per-phase Phase type (Euler-Euler).

The type is stored by models.multiphase.save (multiphase.py, the one path of the Multiphase dialog and the
API) and read by the writers through foamflow/openfoam/constant/euler_phase_type.py. A choice OpenFOAM 13
cannot build is refused at the OK with the reason and what is accepted; an empty choice is the automatic type
(the rule the writer applied before the control existed) and is never judged here.
"""
from __future__ import annotations

from foamflow.openfoam.constant import euler_phase_type as ept

#: rule ids of multiphase_rules.refuse_new
RULE = 'euler_phase_type'

_RHO_FLUID_THERMOS = 'src/thermophysicalModels/basic/rhoFluidThermo/rhoFluidThermos.C:40-41'


def value_refusal(text) -> str:
    """'' or why ``text`` is no Phase type the control offers ('' = automatic)."""
    if text is None or text == '' or text in ept.PHASE_TYPES:
        return ''
    legacy = (' multiComponentPhaseModel is the legacy alias of multicomponentPhaseModel (phaseModels.C:191-199) '
              'and is not offered.' if text == 'multiComponentPhaseModel' else '')
    return (f'{text!r} is not an OpenFOAM 13 phase model type.{legacy} Accepted with: automatic (empty) or one '
            f'of {", ".join(ept.TYPE_ORDER)} (phaseModels.C:51-247).')


def _region_isothermal(db, rname) -> bool:
    from foamflow.coredb.models_db import ModelsDB
    base = ept.euler_base(rname)
    try:
        if db.exists(base + '/isothermal'):
            return (db.getValue(base + '/isothermal') or '').strip().lower() == 'true'
        return not ModelsDB.isEnergyModelOn(db)
    except (LookupError, ValueError, TypeError, AttributeError):
        return False


def _has_entry(db, rname, phase, tags) -> bool:
    base = ept.euler_base(rname)
    for tag in tags:
        try:
            if db.exists(base + '/' + tag) and any(el.get('phase') == phase
                                                   for el in db.getElements(base + '/' + tag)):
                return True
        except (LookupError, ValueError, TypeError, AttributeError):
            continue
    return False


_COMBUSTION_TAGS = ('phaseCombustion', 'rawPhaseCombustionProperties')
_SOURCE_TAGS = _COMBUSTION_TAGS + ('phaseChemistry', 'rawPhaseChemistryProperties')


def phase_refusals(db, rname, mid, is_primary) -> list:
    """[(message)] for the chosen type of the phase of material ``mid``; [] when none is chosen."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.constant.phase_properties_euler import is_solid_material, phaseIsMulticomponent
    from foamflow.openfoam.constant.phase_combustion_properties import (
        model_combustion_key, model_mixture, phase_of_material)
    chosen = ept.chosen_type_by_mid(rname, mid, db)
    if not chosen:
        return []
    name = MaterialDB.getOpenfoamName(mid)
    label = f'Phase {name}: the Phase type {chosen}'
    thermo = ept.PHASE_TYPES[chosen][0]
    out = []
    solid = is_solid_material(mid)
    if chosen in ept.STATIONARY:
        if not solid:
            out.append(f'{label} is built on solidThermo ({ept.cite(chosen)}) and the material '
                       f'{MaterialDB.getName(mid)} is a fluid. Accepted with: a solid material for this phase, '
                       f'or a moving type (purePhaseModel, pureIsothermalPhaseModel, ...).')
        elif is_primary:
            out.append(f'{label} is stationary, and FoamFlow writes the primary phase as the continuous phase of '
                       f'every Euler-Euler pair. Accepted with: the solid as a secondary (dispersed) phase, as in '
                       f'the OpenFOAM 13 tutorial multiphaseEuler/bed (phases air water solid).')
    elif solid:
        out.append(f'{label} is built on {thermo} ({ept.cite(chosen)}) and the material {MaterialDB.getName(mid)} '
                   f'is a solid, whose heSolidThermo only a stationary type builds. Accepted with: '
                   f'pureStationaryPhaseModel or pureStationaryIsothermalPhaseModel, or the automatic type.')
    if chosen in ept.MULTICOMPONENT and not solid and not phaseIsMulticomponent(db, rname, mid):
        out.append(f'{label} is built on rhoFluidMulticomponentThermo ({ept.cite(chosen)}) and the material '
                   f'{MaterialDB.getName(mid)} is a pure fluid (pureMixture thermo, built only by rhoFluidThermo, '
                   f'{_RHO_FLUID_THERMOS}). Accepted with: a mixture material for this phase (Setup > Materials), '
                   f'or a pure type (purePhaseModel, pureIsothermalPhaseModel).')
    if chosen not in ept.ISOTHERMAL and _region_isothermal(db, rname):
        if chosen in ept.REACTING:
            out.append(f'{label} solves energy, and the region is isothermal; OpenFOAM 13 has no isothermal '
                       f'reacting phase type (reactingPhaseModel is built on ThermalPhaseModel, '
                       f'{ept.cite(chosen)}). Accepted with: the Multiphase isothermal option off and energy on.')
        else:
            out.append(f'{label} solves energy ({ept.cite(chosen)}), and the region is isothermal (the Multiphase '
                       f'isothermal option, or energy off). Accepted with: the isothermal option off and energy '
                       f'on, or an isothermal type (pureIsothermalPhaseModel, pureStationaryIsothermalPhaseModel, '
                       f'multicomponentIsothermalPhaseModel).')
    model_phase = phase_of_material(rname, model_mixture(db)) if model_combustion_key(db) else ''
    # AB1.C2-FIX L1 (C040): a reactingPhaseModel phase with no combustion model is accepted. OpenFOAM 13
    # ReactingPhaseModel.C:44 calls combustionModel::New, which selects noCombustion when
    # constant/combustionProperties.<phase> is absent (combustionModelNew.C:50-61); no file is written for it.
    if chosen not in ept.REACTING:
        if _has_entry(db, rname, name, _SOURCE_TAGS):
            out.append(f'{label} reacts in no way, and a Per-Phase Sources combustion/chemistry entry is set for '
                       f'{name}; only reactingPhaseModel builds a combustion model (ReactingPhaseModel.C:44). '
                       f'Accepted with: reactingPhaseModel or the automatic type, or the entry removed.')
        if name == model_phase:
            out.append(f'{label} reacts in no way, and {name} is the phase of the Species & Combustion mixture, '
                       f'where its combustion model runs; only reactingPhaseModel builds one '
                       f'(ReactingPhaseModel.C:44). Accepted with: reactingPhaseModel or the automatic type, or the '
                       f'reacting workflow off.')
    return out


def region_refusals(db, rname=None) -> list:
    """[(field, message, rule)] for every chosen Phase type of the Euler-Euler regions OpenFOAM 13 cannot build."""
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    out = []
    try:
        if not db.getRegions() or not ModelsDB.anyEulerEulerRegion(db):
            return out
    except (LookupError, ValueError, TypeError, AttributeError):
        return out
    for name in ([rname] if rname is not None else db.getRegions()):
        try:
            primary = RegionDB.getMaterial(name)
            mids = [primary] + list(RegionDB.getSecondaryMaterials(name))
        except Exception:  # noqa: BLE001 - a region without a fluid
            continue
        for mid in mids:
            if not mid:
                continue
            field = 'values.euler.primary.phaseType' if str(mid) == str(primary) else 'values.euler.phases[].phaseType'
            for text in phase_refusals(db, name, mid, str(mid) == str(primary)):
                out.append((field, text, RULE))
    return out


# ---- AB1.C2-FIX round 2 F2, item 2 / C040 (owner 2026-12-06): the notice for a reacting phase with no model ---------
# A reactingPhaseModel phase with neither a Per-Phase Sources combustion entry nor the Species & Combustion mixture
# is accepted (AB1.C2-FIX L1): OpenFOAM 13 combustionModel::New selects noCombustion when
# constant/combustionProperties.<phase> is absent (combustionModelNew.C:50-61), so the phase runs with reactions off.
# The user is told so: the Multiphase dialog shows the line under the phase table while the choice stands, and
# models.multiphase.save returns it in notices.no_combustion. Not a refusal.
NO_COMBUSTION_NOTICE = ('No combustion model is set for phase {name}. v13 runs it with reactions off '
                        '(no heat release).')


def no_combustion_notice(db, rname, name, chosen) -> str:
    """The notice for phase ``name`` (OpenFOAM name) with Phase type ``chosen``, '' when it does not apply."""
    from foamflow.openfoam.constant.phase_combustion_properties import (
        model_combustion_key, model_mixture, phase_of_material)
    if chosen not in ept.REACTING:
        return ''
    model_phase = phase_of_material(rname, model_mixture(db)) if model_combustion_key(db) else ''
    if name == model_phase or _has_entry(db, rname, name, _COMBUSTION_TAGS):
        return ''
    return NO_COMBUSTION_NOTICE.format(name=name)


def region_no_combustion_notices(db, rname) -> list:
    """The notices for the stored phases of ``rname`` (phase_combustion_properties.unfed_reacting_phases)."""
    from foamflow.openfoam.constant.phase_combustion_properties import unfed_reacting_phases
    try:
        return [NO_COMBUSTION_NOTICE.format(name=n) for n in unfed_reacting_phases(rname, db)]
    except (LookupError, ValueError, TypeError, AttributeError):
        return []
