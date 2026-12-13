# -*- coding: utf-8 -*-
"""T8-S4: the multiphase combinations OpenFOAM 13 cannot run, as one rule set.

Every path that can create one of these combinations asks the same functions:
``models.multiphase.save`` (the Multiphase dialog's OK), ``cell_zones.condition.set``
(the region's secondary materials) and ``models.euler_pair.save`` / ``.check``
(the Euler pair dialog's OK). A save is refused only for a problem it would
introduce (a problem already stored before the save does not block an unrelated
OK); the refusal names the reason and what makes the setting accepted.

v13 sources (OpenFOAM-13, tag 20260212):

* M1 cavitation: the ``VoFCavitation`` fvModel exists only in
  applications/modules/incompressibleVoF/fvModels/VoFCavitation and
  applications/modules/compressibleVoF/fvModels/VoFCavitation and looks up the
  two-phase VoF mixture (VoFCavitation.C:64-66 ``incompressibleTwoPhaseVoFMixture``).
  incompressibleMultiphaseVoF, compressibleMultiphaseVoF and
  incompressibleDriftFlux have no fvModels directory (the drift-flux mixture is
  not an incompressibleTwoPhaseVoFMixture: incompressibleDriftFluxMixture.H:52-56).
  multiphaseEuler has its own multiphaseEulerCavitation
  (applications/modules/multiphaseEuler/fvModels/multiphaseEulerCavitation).
* M2 liquidProperties sigma: liquidPropertiesSurfaceTension.C:73 is
  ``lookupObject<liquidThermo>`` on physicalProperties.<phase>; the model is in
  libcompressibleInterfaceProperties (compressibleVoF only) and the n-phase VoF
  ``sigmas`` list takes numbers only.
* M3 drift flux: incompressibleDriftFlux is a twoPhaseSolver
  (incompressibleDriftFlux.H:75-77), two phases only (tutorial dahl
  ``phases (sludge water)``).
* M4 sigma: phaseSystem::sigma returns 0 for an interface without a surface
  tension model (phaseSystem.C:507-520), so v13 has no non-zero default; the
  models below divide by it through dispersedPhaseInterface::Eo / EoH / Mo / Ta
  (dispersedPhaseInterface.C:158-190).
"""
from __future__ import annotations

VOF_MODELS = ('volumeOfFluid', 'compressibleVoF')
DRIFT_MODEL = 'driftFlux'
EULER_MODEL = 'eulerEuler'
#: the families whose v13 solver module is incompressible (no energy, no thermo)
INCOMPRESSIBLE_FAMILIES = ('incompressibleVoF', 'incompressibleMultiphaseVoF', 'incompressibleDriftFlux')
LIQUID_SIGMA_FAMILY = 'compressibleVoF'

#: concept -> (pair element, v13 TypeNames whose interface sigma is a divisor)
SIGMA_MODELS = {
    'drag': ('dragModel', ('IshiiZuber', 'TomiyamaAnalytic', 'TomiyamaCorrelated',
                           'TomiyamaKataokaZunSakaguchi')),
    'lift': ('liftModel', ('Tomiyama',)),
    'wall_lubrication': ('wallLubricationModel', ('Tomiyama', 'Frank')),
}

#: T9-W1: what the settings are, and what makes cavitation accepted; the v13 fact (which
#: module runs a cavitation model) is the v13 support table's reason, appended to these.
CAVITATION_DRIFT_TEXT = (
    'Cavitation is not available with Drift Flux (solver module {module}). Set Cavitation to none, or '
    'choose Volume of Fluid with two phases or Euler-Euler.')
CAVITATION_NPHASE_TEXT = (
    'Cavitation is not available with Volume of Fluid and {n} phases (solver module {module}). It is '
    'accepted with exactly two phases (one secondary material); otherwise set Cavitation to none.')
DRIFT_NPHASE_TEXT = (
    'Drift Flux takes exactly two phases (one secondary material), but the region has {n}: OpenFOAM 13 '
    'incompressibleDriftFlux is a two-phase solver. Remove the extra secondary materials, or choose Volume '
    'of Fluid or Euler-Euler for more than two phases.')
LIQUID_SIGMA_FAMILY_TEXT = (
    'The liquidProperties surface tension of {pair} is available only with the Compressible VoF (two-phase) '
    'family: OpenFOAM 13 registers it in libcompressibleInterfaceProperties, which only compressibleVoF '
    'links, and the n-phase VoF sigmas take numbers only. Choose Constant or Temperature dependent, or the '
    'Compressible VoF family with two phases.')
LIQUID_SIGMA_THERMO_TEXT = (
    'The liquidProperties surface tension of {pair} reads sigma from the liquidThermo of {liquid} '
    '(liquidPropertiesSurfaceTension.C:73), but {liquid} is not written as one. It is accepted when '
    '{liquid} has Thermo Properties "liquid" with a built-in chemical formula (for example H2O) or stored '
    'liquid properties; otherwise choose Constant or Temperature dependent.')
SIGMA_TEXT = (
    'The {concept} model {model} of the pair {pair} divides by the surface tension of that pair (OpenFOAM 13 '
    'dispersedPhaseInterface Eotvos/Morton number), but the pair has no surface tension above 0 (OpenFOAM 13 '
    'has no default: an interface without one has sigma 0). Enter a surface tension above 0 for {pair} '
    'in Multiphase > Surface Tension first, or choose a {concept} model that does not use it.')


# ---------------------------------------------------------------------------- pure rules
def cavitation_module(model: str, n_secondaries: int, family: str = '') -> str:
    """The v13 solver module a multiphase model and phase count run (the cavitation
    reader's module; ``family``: the stored solver family, when known)."""
    if model == DRIFT_MODEL:
        return 'incompressibleDriftFlux'
    if model == EULER_MODEL:
        return 'multiphaseEuler'
    if model not in VOF_MODELS:
        return family or ''
    compressible = model == 'compressibleVoF' or family.startswith('compressible')
    if n_secondaries > 1:
        return 'compressibleMultiphaseVoF' if compressible else 'incompressibleMultiphaseVoF'
    return 'compressibleVoF' if compressible else 'incompressibleVoF'


def cavitation_refusal(model: str, n_secondaries: int, cavitation: str, family: str = '') -> str:
    """'' when the cavitation model can be written for this multiphase model and phase count,
    else what the settings are, then the v13 support table's reason (T9-W1: the table decides)."""
    if not cavitation or cavitation == 'none':
        return ''
    from foamflow.openfoam import v13_support
    module = cavitation_module(model, n_secondaries, family)
    reason = v13_support.refusal_reason('model', module, f'cavitation:{cavitation}')
    if not reason:
        return ''
    lead = CAVITATION_DRIFT_TEXT if model == DRIFT_MODEL else CAVITATION_NPHASE_TEXT
    return lead.format(n=n_secondaries + 1, module=module) + ' ' + reason


def cavitation_offered(model: str, n_secondaries: int) -> bool:
    return not cavitation_refusal(model, n_secondaries, 'schnerrSauer')


def drift_refusal(model: str, n_secondaries: int) -> str:
    if model == DRIFT_MODEL and n_secondaries > 1:
        return DRIFT_NPHASE_TEXT.format(n=n_secondaries + 1)
    return ''


def liquid_sigma_refusal(family: str, n_secondaries: int, liquid_mid, pair: str, db=None) -> str:
    if family != LIQUID_SIGMA_FAMILY or n_secondaries > 1:
        return LIQUID_SIGMA_FAMILY_TEXT.format(pair=pair)
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.constant.thermophysical_properties import writesLiquidThermo
    try:
        ok = bool(liquid_mid) and writesLiquidThermo(str(liquid_mid), db)
    except Exception:  # noqa: BLE001 - an unknown material is not a liquidThermo
        ok = False
    if ok:
        return ''
    try:
        liquid = MaterialDB.getName(str(liquid_mid))
    except Exception:  # noqa: BLE001
        liquid = str(liquid_mid)
    return LIQUID_SIGMA_THERMO_TEXT.format(pair=pair, liquid=liquid)


def _positive(text) -> bool:
    """A number above 0, or a batch parameter ($name, its value is the run's)."""
    text = str(text if text is not None else '').strip()
    if text.startswith('$'):
        return True
    try:
        return float(text) > 0
    except (TypeError, ValueError):
        return False


def pair_has_sigma(db, rname: str, mid1, mid2) -> bool:
    """True when the pair's stored surface tension is not v13's zero."""
    from foamflow.coredb.surface_tension_db import SurfaceTensionDB
    xp = SurfaceTensionDB.xpath(rname, mid1, mid2)
    if not db.exists(xp):
        xp = SurfaceTensionDB.xpath(rname, mid2, mid1)
        if not db.exists(xp):
            return False
        mid1, mid2 = mid2, mid1
    model = SurfaceTensionDB.getModel(rname, mid1, mid2, db)
    if model == SurfaceTensionDB.MODEL_CONSTANT:
        return _positive(SurfaceTensionDB.getConstant(rname, mid1, mid2, db))
    if model == SurfaceTensionDB.MODEL_TEMPERATURE_DEPENDENT:
        fn = SurfaceTensionDB.getTemperatureDependent(rname, mid1, mid2, db)
        if str(getattr(fn.type, 'value', fn.type)) == 'constant':
            return _positive(getattr(fn.constant, 'text', fn.constant))
        return True   # a table or a correlation: its values are the user's
    return True       # liquidProperties: sigma(T) from the liquid


def _pair_label(mid1, mid2) -> str:
    from foamflow.coredb.material_db import MaterialDB
    names = []
    for mid in (mid1, mid2):
        try:
            names.append(MaterialDB.getName(str(mid)))
        except Exception:  # noqa: BLE001
            names.append(str(mid))
    return '/'.join(names)


def sigma_refusal(db, rname: str, continuous, dispersed, models: dict) -> tuple:
    """('', '') or (field, message): the first model of ``models`` ({concept: model})
    that divides by a pair sigma the pair does not have."""
    for concept, (_tag, names) in SIGMA_MODELS.items():
        model = models.get(concept)
        if model in names and not pair_has_sigma(db, rname, continuous, dispersed):
            return (f'models.{concept}',
                    SIGMA_TEXT.format(concept=concept.replace('_', ' '), model=model,
                                      pair=_pair_label(continuous, dispersed)))
    return '', ''


# ---------------------------------------------------------------------------- the stored region
def _stored(db, xpath, default=''):
    try:
        return db.getValue(xpath) if db.exists(xpath) else default
    except Exception:  # noqa: BLE001
        return default


def region_refusals(db, rname: str = None) -> list:
    """Every (field, message, rule) the stored case breaks, in a fixed order."""
    from foamflow.coredb.models_db import ModelsDB
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.surface_tension_db import SurfaceTensionDB
    out = []
    regions = db.getRegions()
    if not regions:
        return out
    for name in ([rname] if rname is not None else regions):   # MRMP: each region's own model and family
        model = _stored(db, RegionDB.multiphaseXPath(name) + '/model', 'off')
        family = _stored(db, RegionDB.multiphaseXPath(name) + '/solverFamily', '')
        if model in ('', 'off'):
            continue
        try:
            secondaries = list(RegionDB.getSecondaryMaterials(name))
        except Exception:  # noqa: BLE001 - a region without a fluid
            continue
        n = len(secondaries)
        base = RegionDB.getXPath(name)
        cav = _stored(db, base + '/phaseInteractions/massTransfers/massTransfer[mechanism="cavitation"]'
                                 '/cavitation/model', 'none')
        text = cavitation_refusal(model, n, cav, family)
        if text:
            out.append(('cavitation.model', text, 'cavitation_needs_two_phase_vof_or_euler'))
        text = drift_refusal(model, n)
        if text:
            out.append(('model', text, 'drift_flux_two_phases'))
        if model in VOF_MODELS:
            for mid1, mid2, _value in db.getSurfaceTensions(name):
                if SurfaceTensionDB.getModel(name, mid1, mid2, db) != SurfaceTensionDB.MODEL_LIQUID_PROPERTIES:
                    continue
                text = liquid_sigma_refusal(family, n, SurfaceTensionDB.getLiquidPhase(name, mid1, mid2, db),
                                            _pair_label(mid1, mid2), db)
                if text:
                    out.append(('surfaces.model', text, 'liquid_sigma_needs_liquid_thermo'))
        if model == EULER_MODEL:
            pairs = base + '/phaseInteractions/interactionModels/eulerEuler/pairs/pair'
            try:
                elements = db.getElements(pairs) or []
            except Exception:  # noqa: BLE001
                elements = []
            for el in elements:
                def child(tag):
                    found = [c for c in el if c.tag.rsplit('}', 1)[-1] == tag]
                    return (found[0].text or '').strip() if found else ''
                c, d = child('continuous'), child('dispersed')
                if not c or not d:
                    continue
                models = {concept: child(tag) for concept, (tag, _n) in SIGMA_MODELS.items()}
                field, text = sigma_refusal(db, name, c, d, models)
                if text:
                    out.append((field, text, 'model_needs_pair_sigma'))
    return out


def refuse_new(before: list, after: list) -> None:
    """Raise validation_failed (code cross_field, the rule named) for every problem
    of ``after`` not in ``before``."""
    from ..errors import ValidationFailed, cross_field_error
    new = [p for p in after if p not in before]
    if not new:
        return
    message = '\n'.join(text for _field, text, _rule in new)
    raise ValidationFailed(message, errors=[cross_field_error(field, text, rule=rule) for field, text, rule in new],
                           reason='multiphase_combination')


# HS-1: a multiphase or phase-list save that turns a High-speed case into a module without a transonic
# pressure formulation (compressibleMultiphaseVoF) is refused like the rules above (cross_field, rule
# named), by models.multiphase.save and cell_zones.condition.set, which both compare region_refusals
# before and after; a stored state is not blamed on an unrelated edit. The rule is general.rules
# high_speed_refusal, which the General save asks for the other direction.
_region_refusals_before_high_speed = region_refusals


def region_refusals(db, rname: str = None) -> list:  # noqa: F811
    out = _region_refusals_before_high_speed(db, rname)
    if db.getRegions():
        from ..general.rules import stored_high_speed_refusal
        why = stored_high_speed_refusal()
        if why:
            out.append(('model', f'High-speed flow is on (General): {why} Or turn High-speed flow off on the '
                                 f'General page first.', 'high_speed_needs_transonic_module'))
    return out


# FF-0776: OpenFOAM 13 multiphaseEuler builds its interface surface tension from
# applications/modules/multiphaseEuler/phaseSystem/surfaceTensionCoefficientModels, which holds
# constantSurfaceTensionCoefficient alone; temperatureDependent and liquidProperties live in
# src/twoPhaseModels/interfaceProperties/surfaceTensionModels (the VoF table only). A stored
# non-constant sigma on an Euler region is refused (the FF-0072 writer map to constant stays as
# the last guard). The Multiphase dialog offers Constant only on Euler surface rows.
EULER_SIGMA_TEXT = (
    'The surface tension of {pair} is {model}, but OpenFOAM 13 multiphaseEuler builds only a constant '
    'surface tension coefficient (constantSurfaceTensionCoefficient is the only model in its '
    'surfaceTensionCoefficientModels table). Choose Constant for {pair} in Multiphase > Surface Tension, or '
    'a VoF family for a temperature-dependent surface tension.')

_region_refusals_before_euler_sigma = region_refusals


def euler_sigma_refusals(db, rname: str = None) -> list:
    """(field, message, rule) for every Euler-region pair whose stored sigma model is not constant."""
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.surface_tension_db import SurfaceTensionDB
    out = []
    regions = db.getRegions()
    if not regions:   # MRMP: judged per region below (each region's own model)
        return out
    labels = {SurfaceTensionDB.MODEL_TEMPERATURE_DEPENDENT: 'Temperature dependent',
              SurfaceTensionDB.MODEL_LIQUID_PROPERTIES: 'Liquid properties'}
    for name in ([rname] if rname is not None else regions):
        try:
            tensions = list(db.getSurfaceTensions(name)) if _stored(db, RegionDB.multiphaseXPath(name) + '/model', 'off') == EULER_MODEL else []  # noqa: E501 - MRMP
        except Exception:  # noqa: BLE001 - a region without a fluid
            continue
        for mid1, mid2, _value in tensions:
            model = SurfaceTensionDB.getModel(name, mid1, mid2, db)
            if model == SurfaceTensionDB.MODEL_CONSTANT:
                continue
            out.append(('surfaces.model',
                        EULER_SIGMA_TEXT.format(pair=_pair_label(mid1, mid2), model=labels.get(model, model)),
                        'euler_sigma_constant_only'))
    return out


def region_refusals(db, rname: str = None) -> list:  # noqa: F811
    return _region_refusals_before_euler_sigma(db, rname) + euler_sigma_refusals(db, rname)
