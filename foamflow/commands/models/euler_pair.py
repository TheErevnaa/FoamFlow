# -*- coding: utf-8 -*-
"""Euler-Euler pair interfacial models (sub-stream S1c): the Interfacial
Models dialog of one continuous / dispersed pair
(``foamflow/view/setup/models/euler_pair_dialog.py``).

``models.euler_pair.get``   what the dialog shows for the pair: the model of
                            each interfacial concept with its coefficients or
                            its nested (wrapper) tree, the reverse-direction
                            models, swarm correction, IATE, diameter and
                            phase-transport options, the granular phase, and
                            the choices each of them offers.
``models.euler_pair.check`` the OK's three checks without writing:
                            ``{ok, reason, title, message}``.
``models.euler_pair.save``  the dialog's OK in one transaction. A key left
                            out keeps the value the dialog would show; a
                            concept whose model changes takes the new model's
                            stored-or-default coefficients, as the dialog's
                            form does.

The pair options live under
``<region>/phaseInteractions/interactionModels/eulerEuler/pairs/pair[continuous=..][dispersed=..]``.
Writes go in the dialog's order (an absent option is appended, so the order is
part of the stored document).
"""
from __future__ import annotations

from ..errors import FieldError, NotFound, ValidationFailed

# concept: (registry key, pair option of the model, default model)
CONCEPTS = {
    'drag': ('dragModels', 'dragModel', 'SchillerNaumann'),
    'virtual_mass': ('virtualMassModels', 'virtualMassModel', 'none'),
    'lift': ('liftModels', 'liftModel', 'none'),
    'wall_lubrication': ('wallLubricationModels', 'wallLubricationModel', 'none'),
    'turbulent_dispersion': ('turbulentDispersionModels', 'turbulentDispersionModel', 'none'),
}
# GG-813 / LWB-093: '' = no reverse entry; 'none' = an explicit `type none` entry.
REVERSE_KEYS = {'drag': 'dragReverseModel', 'virtual_mass': 'virtualMassReverseModel'}
# MOD-020: '' = not written (v13 then uses noSwarm). GAP-V05-29: 'TomiyamaSwarm' loads as 'Tomiyama'.
SWARM_TYPES = ('', 'noSwarm', 'Tomiyama')
SWARM_KEYS = {'l': 'dragSwarmL', 'residual_alpha': 'dragSwarmResidualAlpha'}
# GG-995: IATECoeffs, in the dialog's order.
IATE_KEYS = ('iateDMax', 'iateDMin', 'iateResidualAlpha', 'iateCwe', 'iateCrc', 'iateC', 'iateAlphaMax',
             'iateCti', 'iateWeCr')
# MOD-023 / ml-wsat: the Diameter tab, in the dialog's order.
DIAMETER_KEYS = ('avbyAlpha', 'linearTsubLiquidPhase', 'linearTsubD1', 'linearTsubTsub1', 'linearTsubD2',
                 'linearTsubTsub2', 'linearTsubSaturationTemperature', 'linearTsubSaturationType',
                 'linearTsubSaturationA', 'linearTsubSaturationB', 'linearTsubSaturationC',
                 'linearTsubSaturationCoefficients')
SATURATION_TYPES = ('', 'Antoine', 'polynomial')
# The granular packing rows, in the dialog's order (MA-026 continuousPhase, AUD-115 L).
GRANULAR_SCALARS = ('alphaMax', 'e', 'alphaMinFriction', 'residualAlpha', 'specularityCoefficient',
                    'continuousPhase', 'L')
GRANULAR_MODEL_KEYS = ('granularViscosityModel', 'granularConductivityModel', 'granularPressureModel',
                       'radialModel')
GRANULAR_MODELS = ('kineticTheory', 'phasePressure')       # FA-A19-3
WRITER_CONCEPT = {'virtual_mass': 'virtualMass', 'wall_lubrication': 'wallLubrication',
                  'turbulent_dispersion': 'turbulentDispersion'}
# The coefficients that also keep their pre-v13 option name.
LEGACY_COEFFICIENTS = {('drag', 'residualRe'): 'dragResidualRe', ('virtual_mass', 'Cvm'): 'virtualMassCoefficient',
                       ('lift', 'Cl'): 'liftCoefficient'}

REQUIRED_TEXT = 'These coefficients are required (v13 has no default):'
AVBYALPHA_TEXT = ('The fixedInterfacialArea diameter model needs AvbyAlpha (1/m); '
                  'v13 has no default. Enter it on the Diameter tab.')


# ---------------------------------------------------------------------------- small helpers
def pair_xpath(region: str, continuous, dispersed) -> str:
    from foamflow.coredb.region_db import RegionDB
    base = RegionDB.getXPath(region) + '/phaseInteractions/interactionModels/eulerEuler/pairs'
    return f'{base}/pair[continuous="{continuous}"][dispersed="{dispersed}"]'


def _stored(db, xpath, default=None):
    return db.getValue(xpath) if db.exists(xpath) else default


def _stored_text(db, xpath) -> str:
    return (db.getValue(xpath) or '').strip() if db.exists(xpath) else ''


def set_option(db, parent_xpath, tag_name, value) -> None:
    """The dialog's ``set_db_value``: set the option, or append it."""
    target = f'{parent_xpath}/{tag_name}'
    if db.exists(target):
        db.setValue(target, str(value))
    else:
        db.addElementFromString(parent_xpath, f'<{tag_name} xmlns="https://foamflow.org">{value}</{tag_name}>')


def _registry():
    from foamflow.openfoam.v13.services.runtime_registry import OpenFoamRuntimeModelRegistry
    return OpenFoamRuntimeModelRegistry.instance()


def granular_options() -> dict:
    from foamflow.openfoam.v13.multiphase_options import MultiphaseOptionsRegistry
    return MultiphaseOptionsRegistry.instance().euler_options().get('granular', {}) or {}


def model_choices(concept: str) -> list:
    """The model combo of a concept: the registry's models, then the nested wrappers it lacks."""
    from .euler_nested_specs import NESTED_MODELS
    keys = list(_registry().get_models(concept))
    for _label, nested_model, _spec in NESTED_MODELS.get(concept, ()):
        if nested_model not in keys:
            keys.append(nested_model)
    return keys


def reverse_choices(concept: str) -> list:
    models_info = _registry().get_models(concept)
    return [''] + ([] if 'none' in models_info else ['none']) + list(models_info)


def model_coefficients(concept: str, model: str) -> dict:
    """{name: default} of a flat model (the registry's)."""
    return dict((_registry().get_models(concept).get(model, {}) or {}).get('coefficients', {}) or {})


def nested_values(spec, values) -> dict:
    """What a NestedModelForm built from ``spec`` and loaded with ``values``
    hands back (``getValues``): every coefficient as text (the value or the
    default), every sub-model role as ``{'_model': chosen, ...its values}``."""
    spec = spec or {}
    values = values or {}
    out = {name: str(values.get(name, default)) for name, default in (spec.get('coefficients') or {}).items()}
    for role, info in (spec.get('submodels') or {}).items():
        allowed = list(info.get('allowed') or [])
        value = values.get(role)
        selected = value.get('_model') if isinstance(value, dict) else None
        selected = selected or info.get('default') or (allowed[0] if allowed else None)
        chosen = selected if selected in allowed else (allowed[0] if allowed else None)
        if chosen is None:
            sub = {}
        else:
            child = (info.get('models') or {}).get(chosen, {})
            sub = nested_values(child, value if selected in allowed and isinstance(value, dict) else {})
        sub['_model'] = chosen
        out[role] = sub
    return out


def stored_tree(db, pair: str, concept: str) -> dict:
    import yaml
    raw = _stored(db, f'{pair}/{concept}Tree')
    if raw and raw.strip():
        parsed = yaml.safe_load(raw)
        if isinstance(parsed, dict):
            return parsed
    return {}


def shown_coefficients(db, pair: str, concept: str, model: str) -> dict:
    """The coefficient form of ``model``: the stored value (the legacy option
    name for drag residualRe, virtual mass Cvm, lift Cl) or the default."""
    out = {}
    for name, default in model_coefficients(concept, model).items():
        key = LEGACY_COEFFICIENTS.get((concept, name), f'{concept}_{name}')
        value = _stored(db, f'{pair}/{key}')
        out[name] = str(default if value is None else value)
    return out


def reverse_allowed(region: str, dispersed) -> bool:
    """FA-A28-14: v13 reads `<continuous>_dispersedIn_<dispersed>` only when the
    blending lets the dispersed phase be continuous (blendingMethod::canBeContinuous)."""
    try:
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.coredb.region_db import RegionDB
        from foamflow.openfoam.constant.momentum_transfer import MomentumTransfer
        mt = MomentumTransfer(region)
        primary = RegionDB.getMaterial(region)
        mt._phase_names = [MaterialDB.getOpenfoamName(m) for m in
                           [primary] + list(RegionDB.getSecondaryMaterials(region))]
        mt._pair_options = mt._load_pair_options()
        return mt._blendingScope().canBeContinuous(MaterialDB.getOpenfoamName(dispersed))
    except Exception:
        return True


def _transport_facts(db, region, dispersed, pair):
    from foamflow.openfoam.constant.phase_transport_options import phaseIsMulticomponent, phaseRunsLES
    multi = phaseIsMulticomponent(region, dispersed)
    les = phaseRunsLES(_stored(db, pair + '/momentumTransportModel', ''))
    return multi, les


def transport_choices(db, region, dispersed, pair) -> dict:
    """{key: [choices]} of the choice options (AUD-020b, FA-A20-2); '' = (default)."""
    from foamflow.openfoam.constant.phase_transport_options import PHASE_TRANSPORT_OPTIONS, offeredChoices
    multi, les = _transport_facts(db, region, dispersed, pair)
    return {key: [''] + list(offeredChoices(key, multi, _stored_text(db, f'{pair}/{key}'), les))
            for key, (_label, kind, _c) in PHASE_TRANSPORT_OPTIONS.items() if kind == 'choice'}


# ---------------------------------------------------------------------------- granular
def granular_choices() -> dict:
    opts = granular_options()
    out = {key: list((opts.get(key + 's', {}) or {})) for key in GRANULAR_MODEL_KEYS}
    out['frictional_model'] = list(opts.get('frictionalStressModels', {}) or {})
    out['model'] = list(GRANULAR_MODELS)
    out['equilibrium'] = ['off', 'on']
    return out


def frictional_coefficients(model) -> dict:
    spec = (granular_options().get('frictionalStressModels', {}) or {}).get(model, {})
    return dict(spec.get('coefficients', {}) if isinstance(spec, dict) else {})


def _first_or(stored, choices):
    return stored if stored in choices else (choices[0] if choices else None)


def granular_shown(db, pair: str) -> dict:
    opts = granular_options()
    base = pair + '/granular'

    def gv(key, default=''):
        value = _stored(db, f'{base}/{key}', default)
        return '' if value is None else value

    defaults = opts.get('coefficients', {}) or {}
    scalars = {}
    for key in GRANULAR_SCALARS:
        value = gv(key)
        scalars[key] = value if value != '' else str(defaults.get(key, ''))
    choices = granular_choices()
    frictional_model = _first_or(gv('frictionalStressModel'), choices['frictional_model'])
    frictional = {}
    for name, default in frictional_coefficients(frictional_model).items():
        value = _stored(db, f'{base}/frictional/{name}')
        frictional[name] = str(default if value is None else value)
    phase_pressure = {}
    for key, default in (opts.get('phasePressureCoeffs', {}) or {}).items():
        value = _stored(db, f'{base}/phasePressure/{key}')
        phase_pressure[key] = str(default) if value is None else value
    eq = gv('equilibrium', 'off')
    model = gv('model', 'kineticTheory')
    return {'enabled': gv('enabled') == 'true',
            'model': model if model in GRANULAR_MODELS else GRANULAR_MODELS[0],
            'equilibrium': eq if eq in ('on', 'off') else 'off',
            'scalars': scalars,
            'models': {key: _first_or(gv(key), choices[key]) for key in GRANULAR_MODEL_KEYS},
            'frictional_model': frictional_model,
            'frictional': frictional,
            'phase_pressure': phase_pressure}


# ---------------------------------------------------------------------------- get
def shown(db, region: str, continuous, dispersed) -> dict:
    """Every value the dialog shows for the pair, as plain data."""
    from .euler_nested_specs import NESTED_MODELS, nested_spec
    pair = pair_xpath(region, continuous, dispersed)
    models, coefficients, nested = {}, {}, {}
    for concept, (_reg, option, default_model) in CONCEPTS.items():
        choices = model_choices(concept)
        stored = _stored(db, f'{pair}/{option}', default_model)
        model = stored if stored in choices else (default_model if default_model in choices else choices[0])
        models[concept] = model
        spec = nested_spec(concept, model) if concept in NESTED_MODELS else None
        if spec is not None:
            nested[concept] = nested_values(spec, stored_tree(db, pair, concept))
        else:
            coefficients[concept] = shown_coefficients(db, pair, concept, model)
    allowed = reverse_allowed(region, dispersed)
    reverse = {}
    for concept, key in REVERSE_KEYS.items():
        stored = _stored_text(db, f'{pair}/{key}')
        reverse[concept] = stored if allowed and stored in reverse_choices(concept) else ''
    swarm_type = _stored_text(db, f'{pair}/dragSwarmCorrection')
    swarm_type = 'Tomiyama' if swarm_type == 'TomiyamaSwarm' else swarm_type
    swarm = {'type': swarm_type if swarm_type in SWARM_TYPES else ''}
    swarm.update({name: _stored_text(db, f'{pair}/{key}') for name, key in SWARM_KEYS.items()})
    diameter = {key: _stored_text(db, f'{pair}/{key}') for key in DIAMETER_KEYS}
    if diameter['linearTsubSaturationType'] == 'constant':
        diameter['linearTsubSaturationType'] = ''
    from foamflow.openfoam.constant.phase_transport_options import PHASE_TRANSPORT_OPTIONS
    t_choices = transport_choices(db, region, dispersed, pair)
    transport = {}
    for key in PHASE_TRANSPORT_OPTIONS:
        stored = _stored_text(db, f'{pair}/{key}')
        transport[key] = (stored if stored in t_choices[key] else '') if key in t_choices else stored
    return {'models': models, 'coefficients': coefficients, 'nested': nested, 'reverse': reverse,
            'swarm': swarm, 'iate': {key: _stored_text(db, f'{pair}/{key}') for key in IATE_KEYS},
            'diameter': diameter, 'transport': transport, 'granular': granular_shown(db, pair)}


def _require_pair(db, region, continuous, dispersed) -> str:
    pair = pair_xpath(region, continuous, dispersed)
    if not db.exists(pair):
        raise NotFound(f'no Euler-Euler pair continuous={continuous} dispersed={dispersed} in region {region!r}',
                       field='dispersed')
    return pair


def get(region: str, continuous: str, dispersed: str) -> dict:
    from foamflow.coredb.region_db import RegionDB
    from ..transaction import require_case
    db = require_case()
    pair = _require_pair(db, region, continuous, dispersed)
    out = shown(db, region, continuous, dispersed)
    multi, les = _transport_facts(db, region, dispersed, pair)
    out['choices'] = {'models': {c: model_choices(c) for c in CONCEPTS},
                      'reverse': {c: reverse_choices(c) for c in REVERSE_KEYS},
                      'swarm_type': list(SWARM_TYPES),
                      'saturation_type': list(SATURATION_TYPES),
                      'transport': transport_choices(db, region, dispersed, pair),
                      'granular': granular_choices()}
    out['coefficient_defaults'] = {c: {m: model_coefficients(c, m) for m in model_choices(c)} for c in CONCEPTS}
    out['reverse_allowed'] = reverse_allowed(region, dispersed)
    out['primary_pair'] = str(RegionDB.getMaterial(region)) == str(continuous)   # AUD-127: Diameter / Phase Transport offered
    out['multicomponent'] = multi                  # FA-RC2-5: Sct shown for a multicomponent phase only
    out['les'] = les
    out['diameter_model'] = _stored_text(db, pair + '/diameterModel')
    return out


# ---------------------------------------------------------------------------- merge + checks
def _refuse(field, code, message, **extra):
    raise ValidationFailed(f'{field}: {message}', errors=[FieldError(field, code, message, **extra)])


def _texts(field, values, names, *, nullable=False):
    if values is None:
        return {}
    if not isinstance(values, dict):
        _refuse(field, 'wrong_type', 'an object is expected')
    errors = []
    for name, value in values.items():
        if name not in names:
            errors.append(FieldError(f'{field}.{name}', 'unknown_field', f'no {field} entry {name!r}'))
        elif not (isinstance(value, str) or (nullable and value is None)):
            errors.append(FieldError(f'{field}.{name}', 'wrong_type', 'a text is expected'))
    if errors:
        raise ValidationFailed(errors=errors)
    return dict(values)


def _choice(field, value, choices):
    if value not in choices:
        _refuse(field, 'not_a_choice', f'{value!r} is not one of {list(choices)}', reason='choice_refused')


def merged(db, region, continuous, dispersed, params: dict) -> dict:
    """The values the OK saves: what the dialog shows, with ``params`` on top,
    checked against the dialog's choices."""
    from .euler_nested_specs import NESTED_MODELS, nested_spec
    pair = pair_xpath(region, continuous, dispersed)
    now = shown(db, region, continuous, dispersed)
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in now.items()}
    models = _texts('models', params.get('models'), CONCEPTS)
    for concept, model in models.items():
        _choice(f'models.{concept}', model, model_choices(concept))
    out['models'].update(models)
    coefficients = params.get('coefficients') or {}
    if not isinstance(coefficients, dict):
        _refuse('coefficients', 'wrong_type', 'an object is expected')
    _texts('coefficients', {k: '' for k in coefficients}, CONCEPTS)     # the concept names only
    nested_in = params.get('nested') or {}
    if not isinstance(nested_in, dict):
        _refuse('nested', 'wrong_type', 'an object is expected')
    _texts('nested', {k: '' for k in nested_in}, NESTED_MODELS)
    out['coefficients'], out['nested'] = {}, {}
    for concept in CONCEPTS:
        model = out['models'][concept]
        spec = nested_spec(concept, model) if concept in NESTED_MODELS else None
        if spec is not None:
            if concept in coefficients:
                _refuse(f'coefficients.{concept}', 'not_applicable', f'{model} is set through `nested`')
            given = nested_in.get(concept)
            if given is not None and not isinstance(given, dict):
                _refuse(f'nested.{concept}', 'wrong_type', 'an object is expected')
            out['nested'][concept] = nested_values(spec, given if given is not None
                                                   else stored_tree(db, pair, concept))
            continue
        if nested_in.get(concept) is not None:
            _refuse(f'nested.{concept}', 'not_applicable', f'{model} is not a nested model')
        base = (now['coefficients'][concept] if model == now['models'][concept]
                else shown_coefficients(db, pair, concept, model))
        base.update(_texts(f'coefficients.{concept}', coefficients.get(concept), base))
        out['coefficients'][concept] = base
    reverse = _texts('reverse', params.get('reverse'), REVERSE_KEYS)
    allowed = reverse_allowed(region, dispersed)
    for concept, value in reverse.items():
        _choice(f'reverse.{concept}', value, reverse_choices(concept))
        if value and not allowed:
            _refuse(f'reverse.{concept}', 'not_applicable',
                    'the blending does not let the dispersed phase be continuous (FA-A28-14)', reason='not_offered')
    out['reverse'].update(reverse)
    swarm = _texts('swarm', params.get('swarm'), ('type',) + tuple(SWARM_KEYS))
    if 'type' in swarm:
        _choice('swarm.type', swarm['type'], SWARM_TYPES)
    out['swarm'].update(swarm)
    out['iate'].update(_texts('iate', params.get('iate'), IATE_KEYS))
    diameter = _texts('diameter', params.get('diameter'), DIAMETER_KEYS)
    if 'linearTsubSaturationType' in diameter:
        value = 'constant' if diameter['linearTsubSaturationType'] == '' else diameter['linearTsubSaturationType']
        stored = _stored_text(db, pair + '/linearTsubSaturationType')
        _choice('diameter.linearTsubSaturationType', value, ('constant',) + SATURATION_TYPES[1:] +
                ((stored,) if stored else ()))
        diameter['linearTsubSaturationType'] = '' if value == 'constant' else value
    out['diameter'].update(diameter)
    from foamflow.openfoam.constant.phase_transport_options import PHASE_TRANSPORT_OPTIONS
    transport = _texts('transport', params.get('transport'), PHASE_TRANSPORT_OPTIONS)
    t_choices = transport_choices(db, region, dispersed, pair)
    for key, value in transport.items():
        if key in t_choices:
            _choice(f'transport.{key}', value, t_choices[key])
    out['transport'].update(transport)
    out['granular'] = _merge_granular(now['granular'], params.get('granular'))
    return out


def _merge_granular(now: dict, given) -> dict:
    if given is None:
        return now
    if not isinstance(given, dict):
        _refuse('granular', 'wrong_type', 'an object is expected')
    keys = ('enabled', 'model', 'equilibrium', 'scalars', 'models', 'frictional_model', 'frictional',
            'phase_pressure')
    unknown = [k for k in given if k not in keys]
    if unknown:
        raise ValidationFailed(errors=[FieldError(f'granular.{k}', 'unknown_field', f'no granular entry {k!r}')
                                       for k in unknown])
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in now.items()}
    choices = granular_choices()
    if 'enabled' in given:
        if not isinstance(given['enabled'], bool):
            _refuse('granular.enabled', 'wrong_type', 'a boolean is expected')
        out['enabled'] = given['enabled']
    for key in ('model', 'equilibrium', 'frictional_model'):
        if key in given:
            _choice(f'granular.{key}', given[key], choices[key])
            out[key] = given[key]
    out['scalars'].update(_texts('granular.scalars', given.get('scalars'), GRANULAR_SCALARS))
    models = _texts('granular.models', given.get('models'), GRANULAR_MODEL_KEYS, nullable=True)
    for key, value in models.items():
        _choice(f'granular.models.{key}', value, choices[key] or [None])
    out['models'].update(models)
    if out['frictional_model'] != now['frictional_model']:     # a new model's form shows its defaults
        out['frictional'] = {n: str(v) for n, v in frictional_coefficients(out['frictional_model']).items()}
    out['frictional'].update(_texts('granular.frictional', given.get('frictional'), out['frictional']))
    out['phase_pressure'].update(_texts('granular.phase_pressure', given.get('phase_pressure'),
                                        out['phase_pressure']))
    return out


def problem(db, pair: str, values: dict):
    """The OK's checks in the dialog's order: None, or ``(reason, title, message)``."""
    from .euler_nested_specs import NESTED_MODELS, nested_spec
    from foamflow.openfoam.constant.momentum_transfer import REQUIRED_COEFFICIENTS
    gaps = []
    for concept in CONCEPTS:            # AUD-113
        model = values['models'][concept]
        if concept in NESTED_MODELS and nested_spec(concept, model) is not None:
            continue
        need = REQUIRED_COEFFICIENTS.get((WRITER_CONCEPT.get(concept, concept), model), ())
        given = values['coefficients'].get(concept, {})
        gaps += ['%s %s: %s' % (concept.replace('_', ' '), model, n)
                 for n in need if n in given and not str(given[n]).strip()]
    transport = values['transport']
    turbulent = transport.get('thermoTransportTurbulentModel') or ''
    if turbulent in ('FickianEddyDiffusivity', 'nonUnityLewisEddyDiffusivity') \
            and not (transport.get('thermoTransportSct') or '').strip():
        gaps.append('phase transport %s: Sct' % turbulent)
    if gaps:
        return 'required_coefficients', 'Coefficients', REQUIRED_TEXT + '\n  ' + '\n  '.join(gaps)
    diameter = values['diameter']
    diameter_model = _stored_text(db, pair + '/diameterModel')
    if not diameter['avbyAlpha'].strip() and diameter_model == 'fixedInterfacialArea':   # AUD-012
        return 'avby_alpha', 'Diameter', AVBYALPHA_TEXT
    kind = diameter['linearTsubSaturationType']
    if kind and diameter_model == 'linearTsub':
        from foamflow.base.saturation_models import SaturationModelError, saturation_temperature_dict
        try:
            saturation_temperature_dict(kind, coeffs={
                'A': diameter['linearTsubSaturationA'], 'B': diameter['linearTsubSaturationB'],
                'C': diameter['linearTsubSaturationC'],
                'coefficients': diameter['linearTsubSaturationCoefficients']})
        except SaturationModelError as error:
            return 'saturation', 'Diameter', str(error)
    return None


def _params(models=None, coefficients=None, nested=None, reverse=None, swarm=None, iate=None, diameter=None,
            transport=None, granular=None) -> dict:
    return {k: v for k, v in dict(models=models, coefficients=coefficients, nested=nested, reverse=reverse,
                                  swarm=swarm, iate=iate, diameter=diameter, transport=transport,
                                  granular=granular).items() if v is not None}


def check(region: str, continuous: str, dispersed: str, **values) -> dict:
    from ..transaction import require_case
    db = require_case()
    pair = _require_pair(db, region, continuous, dispersed)
    found = problem(db, pair, merged(db, region, continuous, dispersed, _params(**values)))
    if found is None:
        return {'ok': True, 'reason': '', 'title': '', 'message': ''}
    reason, title, message = found
    return {'ok': False, 'reason': reason, 'title': title, 'message': message}


# ---------------------------------------------------------------------------- save
def write(db, pair: str, values: dict) -> None:
    """EulerPairDialog.accept's writes, in its order."""
    import yaml
    from foamflow.openfoam.constant.granular_phase import applyGranular, removeGranular
    from foamflow.openfoam.constant.phase_transport_options import PHASE_TRANSPORT_OPTIONS
    from .euler_nested_specs import NESTED_MODELS, nested_spec

    def put_if(key, text):
        if text or db.exists(f'{pair}/{key}'):
            set_option(db, pair, key, text)

    g = values['granular']
    if not g['enabled']:
        removeGranular(db, pair)
    else:
        out = {'enabled': 'true', 'equilibrium': g['equilibrium']}
        out.update({k: (v or '').strip() for k, v in g['scalars'].items()})
        out.update(g['models'])
        out['frictionalStressModel'] = g['frictional_model']
        out['frictional'] = dict(g['frictional'])
        out['model'] = g['model'] or 'kineticTheory'
        if out['model'] == 'phasePressure':           # FA-A19-3
            out['phasePressure'] = {k: (v or '').strip() for k, v in g['phase_pressure'].items()}
        applyGranular(db, pair, out)
    for concept, key in REVERSE_KEYS.items():
        put_if(key, values['reverse'][concept] or '')
    for key in IATE_KEYS:
        put_if(key, values['iate'][key].strip())
    for key in DIAMETER_KEYS:
        put_if(key, values['diameter'][key].strip())
    for key in PHASE_TRANSPORT_OPTIONS:
        put_if(key, (values['transport'][key] or '').strip())
    put_if('dragSwarmCorrection', values['swarm']['type'] or '')
    for name, key in SWARM_KEYS.items():
        put_if(key, values['swarm'][name].strip())
    for concept, (_reg, option, _default) in CONCEPTS.items():
        model = values['models'][concept]
        set_option(db, pair, option, model)
        if concept in NESTED_MODELS:
            if nested_spec(concept, model) is not None:
                set_option(db, pair, f'{concept}Tree',
                           yaml.safe_dump({'_model': model, **values['nested'][concept]}))
                continue
            set_option(db, pair, f'{concept}Tree', '')   # a flat selection clears any prior tree
        for name, text in values['coefficients'][concept].items():
            set_option(db, pair, f'{concept}_{name}', text)
            legacy = LEGACY_COEFFICIENTS.get((concept, name))
            if legacy:
                set_option(db, pair, legacy, text)


def save(region: str, continuous: str, dispersed: str, **values) -> dict:
    """EulerPairDialog.accept: the three checks (validation_failed with
    ``details.reason`` required_coefficients / avby_alpha / saturation and the
    dialog's ``title``), then every write in one transaction."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    pair = _require_pair(db, region, continuous, dispersed)
    full = merged(db, region, continuous, dispersed, _params(**values))
    found = problem(db, pair, full)
    if found is not None:
        reason, title, message = found
        raise ValidationFailed(message, reason=reason, title=title)
    write(db, pair, full)
    return {'models': full['models'], 'granular': full['granular']['enabled']}


# ---------------------------------------------------------------------------- registration
def _obj(names=None, value=None) -> dict:
    value = value or {'type': 'string'}
    if names:
        return {'type': 'object', 'properties': {n: value for n in names}, 'additionalProperties': False}
    return {'type': 'object', 'additionalProperties': value}


_TREE = {'type': 'object', 'description': "a NestedModelForm value: {coefficient: text, role: {'_model': name, "
                                          '...}}', 'additionalProperties': True}


def _value_params() -> tuple:
    from foamflow.openfoam.constant.phase_transport_options import PHASE_TRANSPORT_OPTIONS
    from ..operations import Param
    granular = {'type': 'object', 'additionalProperties': False, 'properties': {
        'enabled': {'type': 'boolean'}, 'model': {'type': 'string', 'enum': list(GRANULAR_MODELS)},
        'equilibrium': {'type': 'string', 'enum': ['off', 'on']}, 'scalars': _obj(GRANULAR_SCALARS),
        'models': _obj(GRANULAR_MODEL_KEYS, {'type': ['string', 'null']}), 'frictional_model': {'type': 'string'},
        'frictional': _obj(), 'phase_pressure': _obj()}}
    return (
        Param('models', 'object', required=False, nullable=True, schema=_obj(CONCEPTS),
              description="{concept: model}: get's choices.models; left out keeps the shown model"),
        Param('coefficients', 'object', required=False, nullable=True, schema=_obj(CONCEPTS, _obj()),
              description='{concept: {name: text}} of a flat model; a name left out keeps the shown '
                          "value (a changed model starts from its stored-or-default values)"),
        Param('nested', 'object', required=False, nullable=True, schema=_obj(('drag', 'virtual_mass', 'lift'), _TREE),
              description='{concept: tree} of a nested (wrapper) model; blanks take the spec defaults'),
        Param('reverse', 'object', required=False, nullable=True, schema=_obj(REVERSE_KEYS),
              description="{drag, virtual_mass}: the reverse-direction model; '' = not written"),
        Param('swarm', 'object', required=False, nullable=True, schema=_obj(('type',) + tuple(SWARM_KEYS)),
              description="drag swarmCorrection {type: ''|none|Tomiyama, l, residual_alpha}"),
        Param('iate', 'object', required=False, nullable=True, schema=_obj(IATE_KEYS),
              description='IATECoeffs texts; blank = the default'),
        Param('diameter', 'object', required=False, nullable=True, schema=_obj(DIAMETER_KEYS),
              description="fixedInterfacialArea / linearTsub texts; linearTsubSaturationType '' (constant), "
                          'Antoine or polynomial'),
        Param('transport', 'object', required=False, nullable=True, schema=_obj(PHASE_TRANSPORT_OPTIONS),
              description='phase transport options; blank = the v13 default'),
        Param('granular', 'object', required=False, nullable=True, schema=granular,
              description='the granular (kinetic theory / phase pressure) phase; enabled false removes it'),
    )


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/models/euler_pair_dialog.py EulerPairDialog.'
    where = (Param('region', 'string', description="region name ('' on a single-region case)"),
             Param('continuous', 'string', description='material id of the continuous phase'),
             Param('dispersed', 'string', description='material id of the dispersed phase'))
    return [
        Operation('models.euler_pair.get', 'models', get, where, result='object',
                  errors=('not_found', 'no_case'),
                  description='{models, coefficients, nested, reverse, swarm, iate, diameter, transport, granular, '
                              'choices, coefficient_defaults, reverse_allowed, primary_pair, multicomponent, les, '
                              'diameter_model}: the Interfacial Models dialog of a pair as it opens',
                  source=src + '_load'),
        Operation('models.euler_pair.check', 'models', check, where + _value_params(), result='object',
                  errors=('validation_failed', 'not_found', 'no_case'),
                  description="{ok, reason, title, message}: the OK's checks (required coefficients, AvbyAlpha, "
                              'the linearTsub saturation model) without writing',
                  source=src + '_coefficientInputMissing/_diameterInputMissing/_saturationInputMissing'),
        Operation('models.euler_pair.save', 'models', save, where + _value_params(), result='object',
                  errors=('validation_failed', 'not_found', 'no_case', 'persistence_failed'),
                  description="{models, granular}: the dialog's OK in one transaction; a key left out keeps the "
                              'shown value',
                  writes=True, transaction='command', source=src + 'accept'),
    ]


__all__ = ['get', 'check', 'save', 'operations', 'shown', 'merged', 'problem', 'write', 'nested_values',
           'pair_xpath', 'set_option', 'reverse_allowed', 'CONCEPTS']


# ---------------------------------------------------------------------------- defect stage (tail, so cited lines keep their place)
NUMBER_TEXT = 'These coefficients must be numbers:'


def _number_refusal(text) -> str:
    """'' when ``text`` is a number (or a resolvable ``$`` parameter), else why not (FF-0434)."""
    import math
    from foamflow_core.pfloat import PFloat
    try:
        PFloat(text, 'value')
    except ValueError as error:
        return str(error).split(' - ', 1)[-1]
    if not text.strip().startswith('$') and not math.isfinite(float(text)):
        return 'not a finite number'
    return ''


def _numeric_default(default) -> bool:
    """A coefficient is a number unless its default is a word (AttouFerschneider gas/liquid/solid)."""
    text = str(default).strip()
    if not text:
        return True
    try:
        float(text)
        return True
    except ValueError:
        return False


def _number_gaps(values: dict) -> list:
    out = []
    for concept in CONCEPTS:
        model = values['models'][concept]
        defaults = model_coefficients(concept, model)
        for name, text in (values['coefficients'].get(concept) or {}).items():
            if not str(text).strip() or not _numeric_default(defaults.get(name, '')):
                continue
            why = _number_refusal(str(text))
            if why:
                out.append('%s %s: %s = %r (%s)' % (concept.replace('_', ' '), model, name, text, why))
    return out


_problem_before_numbers = problem


def problem(db, pair: str, values: dict):     # noqa: F811  FF-0434: the coefficients' number check
    found = _problem_before_numbers(db, pair, values)
    if found is not None and found[0] == 'required_coefficients':
        return found
    gaps = _number_gaps(values)
    if gaps:
        return 'not_a_number', 'Coefficients', NUMBER_TEXT + '\n  ' + '\n  '.join(gaps)
    return found


problem.__wrapped__ = _problem_before_numbers
_save_always = save


def save(region: str, continuous: str, dispersed: str, **values) -> dict:     # noqa: F811
    """FF-0431: an OK with nothing changed (the values equal what the dialog
    shows) writes nothing; otherwise the save as before."""
    from foamflow.coredb import coredb
    db = coredb.CoreDB()
    _require_pair(db, region, continuous, dispersed)
    full = merged(db, region, continuous, dispersed, _params(**values))
    if full == shown(db, region, continuous, dispersed) and problem(
            db, pair_xpath(region, continuous, dispersed), full) is None:
        return {'models': full['models'], 'granular': full['granular']['enabled']}
    return _save_always(region, continuous, dispersed, **values)


save.__wrapped__ = _save_always


_merged_any_inner = merged


def _refuse_unknown_inner(spec, given, field):
    """Every sub-model named in ``given`` is one ``spec`` offers; otherwise the
    set is refused (nested_values would quietly put the default in its place)."""
    if not isinstance(given, dict):
        return
    for role, info in ((spec or {}).get('submodels') or {}).items():
        value = given.get(role)
        if not isinstance(value, dict):
            continue
        allowed = list(info.get('allowed') or [])
        chosen = value.get('_model')
        if chosen is not None and chosen not in allowed:
            _refuse(f'{field}.{role}._model', 'not_a_choice', f'{chosen!r} is not one of {allowed}', reason='choice_refused')
        if chosen is not None:
            _refuse_unknown_inner((info.get('models') or {}).get(chosen), value, f'{field}.{role}')


def merged(db, region, continuous, dispersed, params: dict) -> dict:     # noqa: F811
    """The timeScaleFiltered inner drag model is checked like the outer one: a
    name outside the v13 list is refused, never replaced (FF-0433, owner 2026-11-18)."""
    from .euler_nested_specs import nested_spec
    out = _merged_any_inner(db, region, continuous, dispersed, params)
    given = (params.get('nested') or {}).get('drag')
    spec = nested_spec('drag', out['models']['drag'])
    if spec is not None:
        _refuse_unknown_inner(spec, given, 'nested.drag')
    return out


merged.__wrapped__ = _merged_any_inner


# The other nested concepts get the same inner-name check as drag (owner 2026-11-18).
_INNER_CHECKED = ('lift', 'virtual_mass')
_merged_drag_inner = merged


def merged(db, region, continuous, dispersed, params: dict) -> dict:     # noqa: F811
    from .euler_nested_specs import nested_spec
    out = _merged_drag_inner(db, region, continuous, dispersed, params)
    for concept in _INNER_CHECKED:
        spec = nested_spec(concept, out['models'][concept])
        if spec is not None:
            _refuse_unknown_inner(spec, (params.get('nested') or {}).get(concept), f'nested.{concept}')
    return out


merged.__wrapped__ = _merged_drag_inner


# Owner 2026-11-18: the swarm correction list holds the v13 TypeNames; `none` is
# noSwarm.H:60 TypeName("none"). Old projects storing `noSwarm` are read as `none`
# (coredb/migrate.py _renameNoSwarm).
SWARM_TYPES = ('', 'none', 'Tomiyama')


# ---------------------------------------------------------------------------- reverse direction, nested (owner 2026-11-18)
# The reverse entry `<continuous>_dispersedIn_<dispersed>` is an ordinary v13
# interfacial model on the swapped interface, so its list is the forward list:
# the wrappers that need an inner model (drag TomiyamaAnalytic and
# timeScaleFiltered, virtual mass Lamb: Lamb.C:57 subDict("aspectRatio")) are
# authored through the same nested spec, stored as the pair option
# `<reverse option>Tree`.
REVERSE_TREE = {'drag': 'dragReverseModelTree', 'virtual_mass': 'virtualMassReverseModelTree'}
_reverse_choices_flat = reverse_choices


def reverse_choices(concept: str) -> list:     # noqa: F811
    from .euler_nested_specs import NESTED_MODELS
    out = list(_reverse_choices_flat(concept))
    for _label, name, _spec in NESTED_MODELS.get(concept, ()):
        if name not in out:
            out.append(name)
    return out


reverse_choices.__wrapped__ = _reverse_choices_flat


def stored_reverse_tree(db, pair: str, concept: str) -> dict:
    import yaml
    raw = _stored(db, f'{pair}/{REVERSE_TREE[concept]}')
    if raw and raw.strip():
        parsed = yaml.safe_load(raw)
        if isinstance(parsed, dict):
            return parsed
    return {}


def _reverse_spec(concept, model):
    from .euler_nested_specs import NESTED_MODELS, nested_spec
    return nested_spec(concept, model) if model and concept in NESTED_MODELS else None


_shown_before_reverse_nested = shown


def shown(db, region: str, continuous, dispersed) -> dict:     # noqa: F811
    out = _shown_before_reverse_nested(db, region, continuous, dispersed)
    pair = pair_xpath(region, continuous, dispersed)
    out['reverse_nested'] = {}
    for concept, model in out['reverse'].items():
        spec = _reverse_spec(concept, model)
        if spec is not None:
            out['reverse_nested'][concept] = nested_values(spec, stored_reverse_tree(db, pair, concept))
    return out


shown.__wrapped__ = _shown_before_reverse_nested
_merged_before_reverse_nested = merged


def merged(db, region, continuous, dispersed, params: dict) -> dict:     # noqa: F811
    given_all = params.get('reverse_nested') or {}
    if not isinstance(given_all, dict):
        _refuse('reverse_nested', 'wrong_type', 'an object is expected')
    _texts('reverse_nested', {k: '' for k in given_all}, REVERSE_KEYS)
    out = _merged_before_reverse_nested(db, region, continuous, dispersed, params)
    pair = pair_xpath(region, continuous, dispersed)
    nested_out = {}
    for concept in REVERSE_KEYS:
        model = out['reverse'][concept]
        spec = _reverse_spec(concept, model)
        given = given_all.get(concept)
        if spec is None:
            if given is not None:
                _refuse(f'reverse_nested.{concept}', 'not_applicable', f'{model or "(not written)"} is not a nested model')
            continue
        if given is not None and not isinstance(given, dict):
            _refuse(f'reverse_nested.{concept}', 'wrong_type', 'an object is expected')
        _refuse_unknown_inner(spec, given, f'reverse_nested.{concept}')
        nested_out[concept] = nested_values(spec, given if given is not None
                                            else stored_reverse_tree(db, pair, concept))
    out['reverse_nested'] = nested_out
    return out


merged.__wrapped__ = _merged_before_reverse_nested
_write_before_reverse_nested = write


def write(db, pair: str, values: dict) -> None:     # noqa: F811
    import yaml
    _write_before_reverse_nested(db, pair, values)
    for concept, key in REVERSE_TREE.items():
        model = values['reverse'][concept]
        tree = (values.get('reverse_nested') or {}).get(concept)
        if tree is not None and _reverse_spec(concept, model) is not None:
            set_option(db, pair, key, yaml.safe_dump({'_model': model, **tree}))
        elif db.exists(f'{pair}/{key}'):
            set_option(db, pair, key, '')        # a flat or blank reverse clears any prior tree


write.__wrapped__ = _write_before_reverse_nested
_params_before_reverse_nested = _params


def _params(reverse_nested=None, **values) -> dict:     # noqa: F811
    out = _params_before_reverse_nested(**values)
    if reverse_nested is not None:
        out['reverse_nested'] = reverse_nested
    return out


_params.__wrapped__ = _params_before_reverse_nested
_value_params_before_reverse_nested = _value_params


def _value_params() -> tuple:     # noqa: F811
    from ..operations import Param
    return _value_params_before_reverse_nested() + (
        Param('reverse_nested', 'object', required=False, nullable=True, schema=_obj(REVERSE_KEYS, _TREE),
              description='{drag, virtual_mass}: the tree of a nested reverse-direction model '
                          '(TomiyamaAnalytic, timeScaleFiltered, Lamb); blanks take the spec defaults'),)


_value_params.__wrapped__ = _value_params_before_reverse_nested


# FF-0432: with the granular model phasePressure the dialog hides the kinetic-theory
# rows (EulerPairDialog._sync_granular_model: the "Kinetic theory models" and
# "Frictional stress" groups and _KINETIC_ONLY_SCALARS); v13 phasePressureModel reads
# only alphaMax, preAlphaExp, expMax and g0 (phasePressureModel.C:54-60), so those
# hidden rows are not written. alphaMax is read by both models and stays.
KINETIC_ONLY_SCALARS = ('e', 'alphaMinFriction', 'residualAlpha', 'specularityCoefficient',
                        'continuousPhase', 'L')
_write_hidden_granular_rows = write


def write(db, pair: str, values: dict) -> None:     # noqa: F811
    g = values.get('granular') or {}
    if g.get('enabled') and (g.get('model') or 'kineticTheory') == 'phasePressure':
        g = dict(g, equilibrium='', frictional_model='', frictional={}, models={},
                 scalars={k: v for k, v in (g.get('scalars') or {}).items() if k not in KINETIC_ONLY_SCALARS})
        values = dict(values, granular=g)
    _write_hidden_granular_rows(db, pair, values)


write.__wrapped__ = _write_hidden_granular_rows


# local API review G-S1: a refused check names its field. The OK's three checks (and FF-0434's
# number check) raised validation_failed with no errors list and no field.
_PROBLEM_FIELD = {'required_coefficients': ('coefficients', 'empty'),
                  'not_a_number': ('coefficients', 'not_a_number'),
                  'avby_alpha': ('diameter.avbyAlpha', 'empty'),
                  'saturation': ('diameter.linearTsubSaturationType', 'schema_refused')}
_save_without_field = save


def save(region: str, continuous: str, dispersed: str, **values) -> dict:     # noqa: F811
    try:
        return _save_without_field(region, continuous, dispersed, **values)
    except ValidationFailed as ex:
        reason = ex.details.get('reason')
        if ex.errors or reason not in _PROBLEM_FIELD:
            raise
        field, code = _PROBLEM_FIELD[reason]
        raise ValidationFailed(ex.message, errors=[FieldError(field, code, ex.message, rule=reason)],
                               reason=reason, title=ex.details.get('title', '')) from ex


save.__wrapped__ = _save_without_field


# ---------------------------------------------------------------------------- FF-0433
# A stored drag model the list does not offer is no longer replaced by the default: the
# shown values keep it as stored, and the OK (models.euler_pair.save / .check) refuses it
# until another model is chosen. OpenFOAM 13 stops on it: dragModelNew.C:42-57
# (FatalIOError "Unknown dragModel type"). The list holds every drag model v13 registers
# (applications/modules/multiphaseEuler/phaseSystem/interfacialModels/dragModels: the 18
# TypeName()s, all in model_choices('drag')), so no v13 model is missing from it. The same
# rule as the linear solvers' stored names (LS-3): kept, flagged, refused at OK.
UNKNOWN_DRAG_TEXT = ('The stored drag model {0!r} is not an OpenFOAM 13 drag model: OpenFOAM 13 stops on it '
                     '("Unknown dragModel type"). Choose a drag model from the list, for example SchillerNaumann.')


def stored_unknown_drag(db, pair: str):
    """The stored drag model when the list does not offer it, else None."""
    option, default_model = CONCEPTS['drag'][1], CONCEPTS['drag'][2]
    stored = _stored(db, f'{pair}/{option}', default_model)
    stored = (stored or '').strip()
    return stored if stored and stored not in model_choices('drag') else None


_shown_replacing_unknown_drag = shown


def shown(db, region: str, continuous, dispersed) -> dict:     # noqa: F811
    out = _shown_replacing_unknown_drag(db, region, continuous, dispersed)
    unknown = stored_unknown_drag(db, pair_xpath(region, continuous, dispersed))
    if unknown is not None:
        out['models']['drag'] = unknown
        out['coefficients']['drag'] = {}
        out.get('nested', {}).pop('drag', None)
    return out


shown.__wrapped__ = _shown_replacing_unknown_drag
_merged_refusing_kept_drag = merged


def merged(db, region, continuous, dispersed, params: dict) -> dict:     # noqa: F811
    unknown = stored_unknown_drag(db, pair_xpath(region, continuous, dispersed))
    models = params.get('models') if isinstance(params, dict) else None
    if unknown is not None and isinstance(models, dict) and models.get('drag') == unknown:
        # the shown (stored) value handed back: kept as stored, refused by the OK's check below
        params = dict(params, models={k: v for k, v in models.items() if k != 'drag'})
        if isinstance(params.get('coefficients'), dict):
            params['coefficients'] = {k: v for k, v in params['coefficients'].items() if k != 'drag'}
    return _merged_refusing_kept_drag(db, region, continuous, dispersed, params)


merged.__wrapped__ = _merged_refusing_kept_drag
_problem_before_unknown_drag = problem


def problem(db, pair: str, values: dict):     # noqa: F811
    model = values['models'].get('drag')
    if model is not None and model not in model_choices('drag'):
        return 'unknown_model', 'Drag', UNKNOWN_DRAG_TEXT.format(model)
    return _problem_before_unknown_drag(db, pair, values)


problem.__wrapped__ = _problem_before_unknown_drag
_PROBLEM_FIELD['unknown_model'] = ('models.drag', 'not_offered')


# ---------------------------------------------------------------------------- FF-0433, the other pair models
# Owner's standing v13 rule (2026-11-20): every pair model v13 stops on gets the drag rule above
# (kept as stored, flagged, refused at OK). Each New() ends in FatalIOError "Unknown <model> type"
# (applications/modules/multiphaseEuler/phaseSystem/interfacialModels/):
#   virtualMassModels/virtualMassModel/virtualMassModelNew.C:50-57
#   liftModels/liftModel/liftModelNew.C:49-56
#   wallLubricationModels/wallLubricationModel/wallLubricationModelNew.C:49-56
#   turbulentDispersionModels/turbulentDispersionModel/turbulentDispersionModelNew.C:50-57
# Every concrete TypeName() under those folders is in model_choices(concept), so none is missing.
UNKNOWN_MODEL_CONCEPTS = {
    'virtual_mass': ('Virtual Mass', 'virtualMassModel'),
    'lift': ('Lift', 'liftModel'),
    'wall_lubrication': ('Wall Lubrication', 'wallLubricationModel'),
    'turbulent_dispersion': ('Turbulent Dispersion', 'turbulentDispersionModel'),
}
UNKNOWN_MODEL_TEXT = ('The stored {label} model {name!r} is not an OpenFOAM 13 {lower} model: OpenFOAM 13 stops '
                      'on it ("Unknown {typename} type"). Choose a {lower} model from the list, for example none.')


def unknown_model_text(concept: str, name) -> str:
    if concept == 'drag':
        return UNKNOWN_DRAG_TEXT.format(name)
    label, typename = UNKNOWN_MODEL_CONCEPTS[concept]
    return UNKNOWN_MODEL_TEXT.format(label=label, name=name, lower=label.lower(), typename=typename)


def stored_unknown_model(db, pair: str, concept: str):
    """The stored model of ``concept`` when its list does not offer it, else None."""
    if concept == 'drag':
        return stored_unknown_drag(db, pair)
    option, default_model = CONCEPTS[concept][1], CONCEPTS[concept][2]
    stored = (_stored(db, f'{pair}/{option}', default_model) or '').strip()
    return stored if stored and stored not in model_choices(concept) else None


_shown_replacing_unknown_models = shown


def shown(db, region: str, continuous, dispersed) -> dict:     # noqa: F811
    out = _shown_replacing_unknown_models(db, region, continuous, dispersed)
    pair = pair_xpath(region, continuous, dispersed)
    for concept in UNKNOWN_MODEL_CONCEPTS:
        unknown = stored_unknown_model(db, pair, concept)
        if unknown is not None:
            out['models'][concept] = unknown
            out['coefficients'][concept] = {}
            out.get('nested', {}).pop(concept, None)
    return out


shown.__wrapped__ = _shown_replacing_unknown_models
_merged_refusing_kept_drag_only = merged


def merged(db, region, continuous, dispersed, params: dict) -> dict:     # noqa: F811
    pair = pair_xpath(region, continuous, dispersed)
    models = params.get('models') if isinstance(params, dict) else None
    if isinstance(models, dict):
        kept = [c for c in UNKNOWN_MODEL_CONCEPTS
                if models.get(c) is not None and models.get(c) == stored_unknown_model(db, pair, c)]
        if kept:
            # the shown (stored) values handed back: kept as stored, refused by the OK's check
            params = dict(params, models={k: v for k, v in models.items() if k not in kept})
            if isinstance(params.get('coefficients'), dict):
                params['coefficients'] = {k: v for k, v in params['coefficients'].items() if k not in kept}
            if isinstance(params.get('nested'), dict):
                params['nested'] = {k: v for k, v in params['nested'].items() if k not in kept}
    return _merged_refusing_kept_drag_only(db, region, continuous, dispersed, params)


merged.__wrapped__ = _merged_refusing_kept_drag_only
_problem_before_unknown_models = problem


def problem(db, pair: str, values: dict):     # noqa: F811
    drag = values['models'].get('drag')
    if drag is not None and drag not in model_choices('drag'):
        return _problem_before_unknown_models(db, pair, values)     # the drag check comes first
    for concept, (label, _typename) in UNKNOWN_MODEL_CONCEPTS.items():
        model = values['models'].get(concept)
        if model is not None and model not in model_choices(concept):
            return f'unknown_model_{concept}', label, unknown_model_text(concept, model)
    return _problem_before_unknown_models(db, pair, values)


problem.__wrapped__ = _problem_before_unknown_models
for _concept in UNKNOWN_MODEL_CONCEPTS:
    _PROBLEM_FIELD[f'unknown_model_{_concept}'] = (f'models.{_concept}', 'not_offered')
del _concept


# ---------------------------------------------------------------------------- T8-S4 M4
# IshiiZuber / Tomiyama* drag, Tomiyama lift and Tomiyama / Frank wall lubrication divide
# by the pair's surface tension (v13 dispersedPhaseInterface::Eo, EoH, Mo:
# dispersedPhaseInterface.C:158-190); an interface without one has sigma 0 in v13
# (phaseSystem.C:507-520), and the first time step stops on sigFpe. The OK (and .check)
# refuses such a model until the pair has a surface tension above 0. The rule is
# multiphase_rules.sigma_refusal, which models.multiphase.save asks too.
_problem_before_sigma = problem


def _pair_where(db, pair: str):
    import re
    from foamflow.coredb.region_db import RegionDB
    found = re.search(r'pair\[continuous="([^"]*)"\]\[dispersed="([^"]*)"\]$', pair)
    if not found:
        return None
    for rname in db.getRegions():
        if pair.startswith(RegionDB.getXPath(rname) + '/'):
            return rname, found.group(1), found.group(2)
    return None


def problem(db, pair: str, values: dict):     # noqa: F811
    found = _problem_before_sigma(db, pair, values)
    if found is not None:
        return found
    where = _pair_where(db, pair)
    if where is None:
        return None
    from .multiphase_rules import sigma_refusal
    # New problems only (as for the region rules): a model the OK keeps as stored is
    # not refused here; models.multiphase.save refuses taking the sigma back to 0.
    changed = {c: m for c, m in (values.get('models') or {}).items()
               if c not in CONCEPTS or m != _stored(db, f'{pair}/{CONCEPTS[c][1]}', CONCEPTS[c][2])}
    field, text = sigma_refusal(db, where[0], where[1], where[2], changed)
    if text:
        concept = field.split('.', 1)[1]
        return f'surface_tension_{concept}', 'Surface Tension', text
    return None


problem.__wrapped__ = _problem_before_sigma
for _concept in ('drag', 'lift', 'wall_lubrication'):
    _PROBLEM_FIELD[f'surface_tension_{_concept}'] = (f'models.{_concept}', 'cross_field')
del _concept


# T9-O2 (step O): models.euler_pair.save refuses at save what the writers of the interfacial transfers (blending scope) refuse at generate
# (foamflow/commands/writer_save_rules.py), with the writer's own text; the store keeps nothing.
from ..save_rules import carries as _carries  # noqa: E402

save = _carries('models.euler_pair.save', 'U-O2-BLENDING-SCOPE')(save)


# AB1.C2-FIX L13 / NEW-L13-3 (owner yes 2026-12-06): the Sct refusal states its reason and remedy. The gap line
# the first `problem` adds ('phase transport <model>: Sct', under REQUIRED_TEXT) is replaced by the shared text
# (phase_transport_options.sctRefusal); any other required coefficient keeps REQUIRED_TEXT. Rebound here so no
# cited line above moves (FF-H712). check() and save() call `problem` at call time, so the pair dialog (which
# calls models.euler_pair.check / .save) and the API get the same text.
_problem_before_sct_remedy = problem


def problem(db, pair: str, values: dict):     # noqa: F811
    from foamflow.openfoam.constant.phase_transport_options import sctRefusal
    found = _problem_before_sct_remedy(db, pair, values)
    if found is None or found[0] != 'required_coefficients':
        return found
    transport = values.get('transport') or {}
    model = transport.get('thermoTransportTurbulentModel') or ''
    sct = sctRefusal(model, transport.get('thermoTransportSct') or '', 'dispersed phase')
    old = 'phase transport %s: Sct' % model
    lines = found[2].split('\n')
    if not sct or not any(line.strip() == old for line in lines):
        return found
    rest = [line for line in lines[1:] if line.strip() and line.strip() != old]
    message = (REQUIRED_TEXT + '\n' + '\n'.join(rest) + '\n' if rest else '') + sct
    return found[0], found[1], message


problem.__wrapped__ = _problem_before_sct_remedy


# AB1.C2-FIX round 2 F2 / NEW-L9-3 (owner yes 2026-12-06): Fourier and eddyDiffusivity are not offered on a
# multicomponent dispersed phase (OpenFOAM 13 stops on them in the species equation, Fourier.C:64-194,
# eddyDiffusivity.C:104-234; phase_transport_options.multicomponentRefusal). The pair OK, which saves the phase
# transport, refuses the model it would leave there -- sent by this call or already stored -- with the reason and
# what is accepted, before the dialog-choice check (which would only say "not one of"), and writes nothing. The
# stored value is never changed in silence. models.euler_pair.check answers it like the OK's other checks.
# Rebound here so no cited line above moves (FF-H712).
_merged_before_l9_3 = merged
MULTICOMPONENT_TRANSPORT = ('multicomponent_transport', 'Phase Transport')   # (details.reason, dialog title)


def multicomponent_transport_refusal(db, region, continuous, dispersed, transport) -> tuple:
    """('transport.<key>', text) for the first phase-transport model this save would leave that stops v13 on the
    multicomponent dispersed phase; ('', '') when none."""
    from foamflow.coredb.material_db import MaterialDB
    from foamflow.openfoam.constant.phase_transport_options import multicomponentRefusal, phaseIsMulticomponent
    given = transport if isinstance(transport, dict) else {}
    pair = pair_xpath(region, continuous, dispersed)
    for key in ('thermoTransportLaminarModel', 'thermoTransportTurbulentModel'):
        value = given[key] if key in given else _stored_text(db, f'{pair}/{key}')
        if isinstance(value, str) and multicomponentRefusal(value) and phaseIsMulticomponent(region, dispersed):
            return f'transport.{key}', multicomponentRefusal(value, MaterialDB.getOpenfoamName(dispersed))
    return '', ''


def merged(db, region, continuous, dispersed, params: dict) -> dict:     # noqa: F811
    field, why = multicomponent_transport_refusal(db, region, continuous, dispersed,
                                                  (params or {}).get('transport'))
    if why:
        reason, title = MULTICOMPONENT_TRANSPORT
        raise ValidationFailed(why, errors=[FieldError(field, 'not_applicable', why, reason='multicomponent_phase')], reason=reason,
                               title=title)
    return _merged_before_l9_3(db, region, continuous, dispersed, params)


merged.__wrapped__ = _merged_before_l9_3
_check_before_l9_3 = check


def check(region: str, continuous: str, dispersed: str, **values) -> dict:     # noqa: F811
    """As before; the multicomponent-transport refusal is answered like the OK's other checks."""
    try:
        return _check_before_l9_3(region, continuous, dispersed, **values)
    except ValidationFailed as error:
        if error.details.get('reason') != MULTICOMPONENT_TRANSPORT[0]:
            raise
        return {'ok': False, 'reason': MULTICOMPONENT_TRANSPORT[0], 'title': MULTICOMPONENT_TRANSPORT[1],
                'message': error.message}


check.__wrapped__ = _check_before_l9_3
