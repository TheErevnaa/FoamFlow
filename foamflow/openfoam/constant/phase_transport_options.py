# -*- coding: utf-8 -*-
"""Optional per-phase transport options (multiphaseEuler), R2-fix5 GMOD2.

MA-027  Cmub / alphaInversion for the per-phase LES models
        (NicenoKEqn.C:66-68, SmagorinskyZhang.C:64, continuousGasKEqn.C:63).
MA-029  Per-phase thermophysicalTransport model choice and Sct
        (phaseFluidMulticomponentThermophysicalTransportModels.C; Sct is a
        bare lookup in FickianEddyDiffusivity.C:52).

A dispersed phase keeps each option as a child of its pair element; the
continuous (primary) phase, which has no pair, keeps it as
``eulerEuler/primary<Key>``. A blank or absent option means "not written", so
the v13 default applies and existing cases are byte-identical.
"""
from foamflow.coredb.coredb import CoreDB
from foamflow.coredb.region_db import RegionDB

#: key -> (label, kind, choices)
PHASE_TRANSPORT_OPTIONS = {
    'momentumTransportCmub': ('Cmub (LES)', 'number', ()),
    'momentumTransportAlphaInversion': ('alphaInversion (LES)', 'number', ()),
    'thermoTransportSct': ('Sct', 'number', ()),
    'thermoTransportLaminarModel': (
        'Laminar thermo transport', 'choice',
        ('Fourier', 'unityLewisFourier', 'FickianFourier', 'MaxwellStefanFourier')),
    'thermoTransportTurbulentModel': (
        'Turbulent thermo transport', 'choice',
        ('eddyDiffusivity', 'unityLewisEddyDiffusivity',
         'nonUnityLewisEddyDiffusivity', 'FickianEddyDiffusivity')),
}


#: models v13 registers only for a multicomponent phase
#: (phaseFluidMulticomponentThermophysicalTransportModels.C); the single-component
#: table phaseFluidThermophysicalTransportModels.C:43-68 has none of them (AUD-020).
MULTICOMPONENT_ONLY_MODELS = frozenset((
    'FickianFourier', 'MaxwellStefanFourier',
    'nonUnityLewisEddyDiffusivity', 'FickianEddyDiffusivity'))


def primaryKey(key: str) -> str:
    return 'primary' + key[0].upper() + key[1:]


def eulerBase(rname: str) -> str:
    return RegionDB.getXPath(rname) + '/phaseInteractions/interactionModels/eulerEuler'


def phaseOption(rname: str, mid, key: str) -> str:
    """The option text for phase ``mid`` ('' when unset)."""
    if mid is None:
        return ''
    import foamflow.coredb.libdb as xml
    from foamflow.openfoam.constant.euler_pairs import primary_first_elements
    db = CoreDB()
    euler = eulerBase(rname)
    primary = RegionDB.getMaterial(rname)
    if str(mid) == str(primary):
        xp = euler + '/' + primaryKey(key)
        return (db.getValue(xp) or '').strip() if db.exists(xp) else ''
    if not db.exists(euler + '/pairs'):
        return ''
    for pair in primary_first_elements(db.getElements(euler + '/pairs/pair'), primary):
        if xml.getText(pair, 'dispersed') != str(mid):
            continue
        el = xml.getElement(pair, key)
        return (el.text or '').strip() if el is not None else ''
    return ''


def phaseNumber(rname: str, mid, key: str):
    """The option as a float, or None when unset / not numeric."""
    text = phaseOption(rname, mid, key)
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def setPhaseOption(db, rname: str, mid, key: str, value: str) -> None:
    """Write (or delete, when blank) one option for phase ``mid``."""
    from foamflow.openfoam.constant.euler_pairs import primary_first_elements
    import foamflow.coredb.libdb as xml
    euler = eulerBase(rname)
    primary = RegionDB.getMaterial(rname)
    if str(mid) == str(primary):
        parent, tag = euler, primaryKey(key)
    else:
        parent, tag = None, key
        for pair in primary_first_elements(db.getElements(euler + '/pairs/pair'), primary):
            if xml.getText(pair, 'dispersed') == str(mid):
                parent = (euler + '/pairs/pair[continuous="%s"][dispersed="%s"]'
                          % (xml.getText(pair, 'continuous'), mid))
                break
        if parent is None:
            return
    xp = '%s/%s' % (parent, tag)
    value = (value or '').strip()
    if value:
        if db.exists(xp):
            db.setValue(xp, value)
        else:
            db.addElementFromString(
                parent, '<%s xmlns="https://foamflow.org">%s</%s>' % (tag, value, tag))
    elif db.exists(xp):
        db.removeElement(xp)


def phaseIsMulticomponent(rname: str, mid) -> bool:
    """Whether phase ``mid`` carries multiple species (AUD-020b): the question
    ``ThermophysicalTransportPhase._is_multicomponent`` answers for the writer, asked
    here for the dialogs so both agree. It reads only the phase name, so it is called
    unbound with a stand-in rather than constructing the file writer."""
    import types
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.constant.thermophysical_transport_phase import ThermophysicalTransportPhase
    if mid is None:
        return False
    stand_in = types.SimpleNamespace(_phase_name=MaterialDB.getOpenfoamName(mid))
    try:
        return bool(ThermophysicalTransportPhase._is_multicomponent(stand_in, CoreDB(), eulerBase(rname)))
    except (LookupError, TypeError, AttributeError):
        return False


def offeredChoices(key: str, multicomponent: bool, stored: str = '', les: bool = False) -> tuple:
    """The choices the dialogs list for option ``key``: the multicomponent-only thermo
    transport models only for a multicomponent phase (AUD-020b). A value already stored
    stays listed, so loading and saving a project never drops it."""
    choices = PHASE_TRANSPORT_OPTIONS[key][2]
    return tuple(c for c in choices
                 if (multicomponent or c not in MULTICOMPONENT_ONLY_MODELS or c == stored)
                 and not (les and c in LES_EXCLUDED_MODELS and c != stored))  # FA-A20-2


def refreshChoiceCombo(combo, key: str, multicomponent: bool, stored: str = '', les: bool = False) -> None:
    """Rebuild a choice combo's items after its '(default)' entry (index 0)."""
    while combo.count() > 1:
        combo.removeItem(combo.count() - 1)
    for c in offeredChoices(key, multicomponent, stored, les):
        combo.addItem(c, c)


#: FA-A20-2. Turbulent thermo transport models the v13 phase LES tables do not
#: hold (phaseFluidMulticomponentThermophysicalTransportModels.C:77-83 has
#: eddyDiffusivity, unityLewisEddyDiffusivity, nonUnityLewisEddyDiffusivity).
LES_EXCLUDED_MODELS = frozenset(('FickianEddyDiffusivity',))


def phaseRunsLES(model: str) -> bool:
    from foamflow.openfoam.constant.momentum_transport_phase import PHASE_LES_MODELS
    return (model or '').strip() in PHASE_LES_MODELS


# AB1.C2-FIX L13 / NEW-L13-3 (owner yes 2026-12-06: "Yes, add remedy"). The ONE text of the Sct refusal, shared
# by the euler_pair command (pair dialog and API) and the Multiphase dialog's continuous-phase row, so it states
# the reason and what makes it accepted (owner rule: a conditional refusal states both).
# v13: FickianEddyDiffusivity and nonUnityLewisEddyDiffusivity read Sct with no default
# (fluid/turbulence/FickianEddyDiffusivity/FickianEddyDiffusivity.C:52,
# nonUnityLewisEddyDiffusivity/nonUnityLewisEddyDiffusivity.C:58: `Sct_("Sct", dimless, coeffDict())`) and
# enforce NO bound on it, so none is stated here. 0.7 is only an example: the value both v13 tutorials that use
# the models carry (multicomponentFluid/membrane, multiRegion/CHT/reverseBurner thermophysicalTransport:22).
SCT_MODELS = ('FickianEddyDiffusivity', 'nonUnityLewisEddyDiffusivity')
SCT_SOURCE = {'FickianEddyDiffusivity': 'FickianEddyDiffusivity.C:52',
              'nonUnityLewisEddyDiffusivity': 'nonUnityLewisEddyDiffusivity.C:58'}


def sctRefusal(model: str, sct_text: str, phase: str = '') -> str:
    """'' when Sct is not needed or is given; else the refusal line for `model` (on `phase`, e.g. 'continuous
    phase')."""
    if (model or '').strip() not in SCT_MODELS or (sct_text or '').strip():
        return ''
    where = f' on the {phase}' if phase else ''
    return (f'Sct (turbulent Schmidt number) is required by {model.strip()}{where}: v13 reads it with no default '
            f'({SCT_SOURCE[model.strip()]}). Enter a value in the Sct field, e.g. 0.7 (the v13 tutorials use 0.7).')


# AB1.C2-FIX round 2 F2 / NEW-L9-3 (owner yes 2026-12-06: remove Fourier on a multicomponent Euler phase).
# OpenFOAM 13 registers Fourier and eddyDiffusivity in the multicomponent phase table too
# (phaseFluidMulticomponentThermophysicalTransportModels.C:43,60,77), but both stop the run on a phase that carries
# species: their j(Yi) / DEff(Yi) / divj(Yi) are FatalErrors "supports single component systems only"
# (fluid/laminar/Fourier/Fourier.C:64-194, fluid/turbulence/eddyDiffusivity/eddyDiffusivity.C:104-234), and
# MulticomponentPhaseModel.C:91 calls divj(Yi) in every species equation. So neither is offered on a multicomponent
# phase (a value already stored stays listed so the panel shows it, and the save and Generate refuse it with the
# reason and what is accepted; it is never changed in silence). A single-component phase keeps both.
SINGLE_COMPONENT_ONLY_MODELS = {
    'Fourier': ('Fourier.C:64-194', 'unityLewisFourier (the v13 default for a multicomponent phase, '
                                    'laminarThermophysicalTransportModel.C:105-118), FickianFourier or '
                                    'MaxwellStefanFourier'),
    'eddyDiffusivity': ('eddyDiffusivity.C:104-234',
                        'unityLewisEddyDiffusivity (the v13 default for a multicomponent phase, '
                        'RASThermophysicalTransportModel.C:116-134), nonUnityLewisEddyDiffusivity or '
                        'FickianEddyDiffusivity (not under a per-phase LES model)'),
}


def multicomponentRefusal(model: str, phase: str = '') -> str:
    """'' unless ``model`` stops OpenFOAM 13 on a multicomponent phase; else the refusal line (reason + remedy)."""
    model = (model or '').strip()
    if model not in SINGLE_COMPONENT_ONLY_MODELS:
        return ''
    source, accepted = SINGLE_COMPONENT_ONLY_MODELS[model]
    where = f' {phase}' if phase else ''
    return (f'Phase{where} carries species (a multicomponent phase), and the thermophysical transport model {model} '
            f'supports single component systems only in OpenFOAM 13: it stops the run in the species equation '
            f'({source}, called from MulticomponentPhaseModel.C:91). Accepted with: {accepted}, or the default '
            f'(blank), or a single-component phase.')


_offeredChoices_before_l9_3 = offeredChoices


def offeredChoices(key: str, multicomponent: bool, stored: str = '', les: bool = False) -> tuple:  # noqa: F811
    """As before, without Fourier / eddyDiffusivity on a multicomponent phase (unless stored, so the panel keeps
    showing a stored value, which the save then refuses with the reason)."""
    return tuple(c for c in _offeredChoices_before_l9_3(key, multicomponent, stored, les)
                 if not (multicomponent and c in SINGLE_COMPONENT_ONLY_MODELS and c != stored))


offeredChoices.__wrapped__ = _offeredChoices_before_l9_3
