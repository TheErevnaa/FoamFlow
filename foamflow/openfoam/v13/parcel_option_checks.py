# -*- coding: utf-8 -*-
"""Save-time and Generate-time checks of a parcel cloud's options (T8-S10).

One check, two callers: ``models.dpm.save`` refuses with these reasons (the
owning operation, one code path for the dialog and the API) and
``CaseGenerator._validate`` repeats them as a backstop, because a carrier
mixture can be edited after the clouds were saved.

RX2-008  A legacy parcel cloud's sub-model values (``lagrangian_models``) are
         written into ``<cloud>Properties`` verbatim as OpenFOAM v13
         runtime-selection names, so a value v13 never registered stops the
         solver at start ("Unknown devolatilisation model type singleRate",
         DevolatilisationModelNew.C:48). Only the values the registry
         (resources/configurations/openfoam_v13_lagrangian_options.yaml)
         offers, plus ``none`` where v13 registers a ``none`` type, are
         accepted.

RX2-009  FoamFlow writes a parcel liquid into the carrier's
         ``physicalProperties`` ``liquids`` dictionary under the name of the
         carrier specie with the same chemical formula
         (thermophysical_properties._constructSLGThermo); a liquid with no
         such specie is left out, and v13 then stops in
         phaseProperties::reorder ("Could not find specie waterLiquid in list
         0() for phase liquid", phaseProperties.C:85-91). An evaporating liquid
         must in any case be a carrier specie: LiquidEvaporation.C maps each
         active liquid with CompositionModel::carrierId, which aborts when the
         name is not a carrier specie (CompositionModel.C:199-205).
"""
from __future__ import annotations

V13_FRAMEWORK = 'v13Lagrangian'

# lagrangian_models key -> (registry family, v13 registers a `none` type)
# none: NoHeatTransfer.H:54, NoDevolatilisation.H:55, NoSurfaceReaction.H:54,
# NoPhaseChange.H:54 (TypeName("none")); no `none` particle force exists
# (makeParcelForces.H:54-67).
CHECKED_FAMILIES = {
    'heatTransfer': ('heatTransfer', True),
    'devolatilisation': ('devolatilisation', True),
    'surfaceReaction': ('surfaceReaction', True),
    'phaseChange': ('phaseChange', True),
    'dragForce': ('drag', False),
}

# Cloud types whose parcel thermo reads the carrier `liquids` (parcelThermo.C:37-44).
LIQUID_CLOUD_TYPES = ('reactingParcel', 'reactingMulticomponentParcel', 'sprayParcel')


def offeredKeywords(family: str, allowNone: bool) -> list[str]:
    from foamflow.openfoam.v13.lagrangian_registry import LagrangianRegistry
    words = [o['keyword'] for o in LagrangianRegistry().get_model_options(family)
             if o.get('keyword') and not o.get('hidden')]
    if allowNone and 'none' not in words:
        words.append('none')
    return words


def unofferedModels(properties) -> list[dict]:
    """One entry per cloud sub-model value OpenFOAM v13 does not offer."""
    out = []
    for i, cloud in enumerate(getattr(properties, 'clouds', None) or []):
        if getattr(cloud, 'framework', '') == V13_FRAMEWORK:
            continue
        lm = getattr(cloud, 'lagrangian_models', None) or {}
        for key, (family, allowNone) in CHECKED_FAMILIES.items():
            value = lm.get(key)
            if value is None or (isinstance(value, str) and value.strip() == ''):
                continue
            offered = offeredKeywords(family, allowNone)
            if value not in offered:
                out.append({
                    'cloud': cloud.name, 'index': i, 'key': key, 'value': value,
                    'offered': offered,
                    'message': (f"Cloud '{cloud.name}': {key} '{value}' is not an OpenFOAM v13 "
                                f"model; v13 offers {', '.join(offered)}."),
                })
    return out


def _carrierMixtureFormulas(cloud):
    """(region name, {formula: specie}) of the cloud's carrier mixture, or None
    while the carrier region or its mixture is not set."""
    from foamflow.coredb import coredb
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.base.material.material import MaterialType
    from foamflow.coredb.region_db import RegionDB
    from foamflow.commands.models.dpm import carrier_region_name
    rname = carrier_region_name(coredb.CoreDB(), getattr(cloud, 'carrier_region', ''))
    if rname is None:
        return None
    try:
        mix = __import__('foamflow.openfoam.v13.vof_clouds', fromlist=['x']).cloud_carrier_mid(rname)  # FF-0875: VoFClouds carrier
        if MaterialDB.getType(mix) != MaterialType.MIXTURE:
            return None
        formulas = {}
        for specie, name in MaterialDB.getSpecies(mix).items():
            try:
                formulas[_formula(specie)] = name
            except (LookupError, ValueError, TypeError):
                continue
        return rname, MaterialDB.getName(mix), formulas
    except (LookupError, ValueError, TypeError):
        return None


def _cloudLiquids(cloud) -> list[str]:
    """Material ids of the cloud's liquids: its composition liquids, or (none
    there) a liquid Material Ref, as the writer resolves them
    (cloud_properties._compositionSpecies / _cloudRefLiquids)."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.base.material.material import Phase
    mids = []
    for entry in getattr(cloud, 'composition', None) or []:
        try:
            if entry.mid and MaterialDB.getPhase(entry.mid) == Phase.LIQUID and entry.mid not in mids:
                mids.append(entry.mid)
        except (LookupError, ValueError, TypeError):
            continue
    if mids:
        return mids
    ref = getattr(cloud, 'material_ref', None)
    if ref and ref != '0':
        from foamflow.openfoam.constant.cloud_properties import _cloudMaterialMid
        try:
            mid = _cloudMaterialMid(ref)
            if MaterialDB.getPhase(mid) == Phase.LIQUID:
                return [mid]
        except (LookupError, ValueError, TypeError):
            pass
    return []


def liquidsWithoutCarrierSpecie(properties) -> list[dict]:
    """One entry per parcel liquid whose chemical formula has no specie in the
    cloud's carrier mixture (checked only once the carrier mixture is set)."""
    from foamflow.coredb.material_db import MaterialDB
    out = []
    if not getattr(properties, 'enabled', True):
        return out
    for i, cloud in enumerate(getattr(properties, 'clouds', None) or []):
        if getattr(cloud, 'framework', '') == V13_FRAMEWORK or cloud.cloud_type not in LIQUID_CLOUD_TYPES:
            continue
        carrier = None
        for mid in _cloudLiquids(cloud):
            if carrier is None:
                carrier = _carrierMixtureFormulas(cloud) or False
            if carrier is False:
                break
            rname, mixName, formulas = carrier
            try:
                formula = _formula(mid)
            except (LookupError, ValueError, TypeError):
                formula = ''
            if formula and formula in formulas:
                continue
            name = MaterialDB.getName(mid)
            region = rname or 'region0'
            what = f"formula {formula}" if formula else "no chemical formula"
            out.append({
                'cloud': cloud.name, 'index': i, 'material': mid, 'region': region, 'formula': formula,
                'message': (f"Cloud '{cloud.name}': the parcel liquid '{name}' ({what}) has no specie "
                            f"of the same chemical formula in the carrier mixture '{mixName}' of region "
                            f"'{region}'. OpenFOAM v13 needs every parcel liquid in the carrier's liquids "
                            f"list (phaseProperties.C:85) and an evaporating liquid as a carrier specie "
                            f"(CompositionModel.C:199); FoamFlow writes the liquid under the name of that "
                            f"specie. Add a specie with formula {formula or '<the liquid formula>'} to "
                            f"'{mixName}', or remove '{name}' from the cloud's composition and Material Ref."),
            })
    return out


def parcelOptionErrors(properties=None) -> list[str]:
    """Generate-time backstop: the messages of both checks for the stored model."""
    if properties is None:
        from foamflow.base.model.DPM_model import DPMModelManager
        properties = DPMModelManager.properties()
    if not getattr(properties, 'enabled', False):
        return []
    return [e['message'] for e in unofferedModels(properties) + liquidsWithoutCarrierSpecie(properties)]


def _formula(mid) -> str:
    from foamflow.coredb.material_db import MaterialDB
    text = str(MaterialDB.getChemicalFormula(mid) or '').strip()
    return '' if text == 'None' else text
